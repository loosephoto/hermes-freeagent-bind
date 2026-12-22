"""freeagent_think: 構造つき思考台帳（計画・改訂・分岐・仮説・検証）。

保存は SQLite の 1 行（body JSON）＋世代番号の楽観ロック。
"""
from __future__ import annotations

import copy
import re
import time
import uuid
from typing import Any

from ..core.ctx import Ctx, call_deadline
from ..core.runner import run_parallel
from ..core.store import ConflictError
from ..core.util import as_flag, as_int, as_str, as_str_list, truncate
from ..providers import call_model, resolve_models
from .base import A, B, I, S, Tool, schema

MAX_PLAN = 12
KINDS = ("step", "hypothesis", "test", "conclusion")
BRANCH_STATUS = ("open", "adopted", "abandoned", "merged")
HYPOTHESIS_STATUS = ("open", "supported", "refuted", "inconclusive")


class ThinkError(ValueError):
    pass


def _new_ledger(sid: str, question: str) -> dict[str, Any]:
    return {
        "id": sid, "question": question, "created_at": time.time(), "steps": [], "branches": [],
        "plan": [], "plan_retired": [], "total_thoughts": None, "next_thought_needed": True,
    }


def _max_n(ledger: dict[str, Any]) -> int:
    return max([int(s.get("n") or 0) for s in ledger.get("steps") or []] + [0])


def _abandoned(ledger: dict[str, Any]) -> set[str]:
    return {str(b.get("id")) for b in ledger.get("branches") or [] if b.get("status") == "abandoned"}


def active_steps(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    dead = _abandoned(ledger)
    out = []
    for s in ledger.get("steps") or []:
        if s.get("superseded_by"):
            continue
        if s.get("branch_id") and str(s["branch_id"]) in dead:
            continue
        out.append(s)
    return out


def _find_step(ledger: dict[str, Any], n: int) -> dict[str, Any] | None:
    for s in ledger.get("steps") or []:
        if int(s.get("n") or 0) == n:
            return s
    return None


def _merge_plan(ledger: dict[str, Any], texts: list[str]) -> None:
    old = list(ledger.get("plan") or [])
    by_text: dict[str, dict[str, Any]] = {}
    for it in old:
        by_text.setdefault(it["text"], it)
    used: set[int] = set()
    next_id = max([int(it["id"]) for it in old] + [0]) + 1
    new_plan: list[dict[str, Any]] = []
    for t in texts:
        hit = by_text.get(t)
        if hit is not None and hit["id"] not in used:
            row = dict(hit)
            row["text"] = t
            new_plan.append(row)
            used.add(hit["id"])
        else:
            new_plan.append({"id": next_id, "text": t, "done": False})
            next_id += 1
    retired = [it for it in old if it["id"] not in used]
    if retired:
        ledger.setdefault("plan_retired", []).extend(dict(it) for it in retired)
    ledger["plan"] = new_plan


def _apply(ledger: dict[str, Any], args: dict[str, Any], thought: str) -> dict[str, Any]:
    """args を台帳へ適用し、追加した step を返す（不正なら ThinkError）。"""
    last = _max_n(ledger)
    n = as_int(args.get("thought_number"), last + 1, 0, 99999)
    if n <= last:
        raise ThinkError(f"thought_number は末尾より大きい番号にしてください（末尾 {last}・指定 {n}）")
    if n == 0:
        n = last + 1

    if args.get("plan") is not None:
        raw = args.get("plan")
        if not isinstance(raw, list):
            raise ThinkError("plan は文字列のリストで指定してください")
        texts = [str(x).strip() for x in raw if str(x).strip()]
        if len(texts) > MAX_PLAN:
            raise ThinkError(f"plan は最大 {MAX_PLAN} 項目です（指定 {len(texts)}）。切り捨てずに分割してください")
        if texts:
            _merge_plan(ledger, texts)

    kind = as_str(args.get("kind")).strip() or "step"
    if args.get("tests_hypothesis") is not None:
        kind = "test"
    if kind not in KINDS:
        raise ThinkError(f"kind は {', '.join(KINDS)} のいずれかです: {kind!r}")

    q = as_str(args.get("question")).strip()
    if q:
        ledger["question"] = q

    # --- 改訂 ---
    is_revision = as_flag(args.get("is_revision"))
    rev = args.get("revises_thought")
    rev_n: int | None = None
    if is_revision or rev is not None:
        rev_n = as_int(rev, 0, 0, 99999)
        target = _find_step(ledger, rev_n) if rev_n else None
        if target is None:
            raise ThinkError(f"revises_thought={rev!r} が見つかりません（自分自身は改訂できません）")
        if int(target.get("n") or 0) == n:
            raise ThinkError("自分自身は改訂できません")
        is_revision = True

    # --- 分岐 ---
    branch_from = args.get("branch_from_thought")
    branch_id = as_str(args.get("branch_id")).strip()
    bf_n: int | None = None
    if branch_from is not None:
        bf_n = as_int(branch_from, 0, 0, 99999)
        if not _find_step(ledger, bf_n):
            raise ThinkError(f"branch_from_thought={branch_from!r} が見つかりません")
        branches = ledger.setdefault("branches", [])
        ids = {str(b.get("id")) for b in branches}
        if branch_id:
            if len(branch_id) > 40:
                raise ThinkError("branch_id は 40 文字以内")
            if branch_id not in ids:
                branches.append({"id": branch_id, "from": bf_n, "status": "open"})
        else:
            i = len(branches) + 1
            while f"b{i}" in ids:
                i += 1
            branch_id = f"b{i}"
            branches.append({"id": branch_id, "from": bf_n, "status": "open"})

    # --- 分岐の決着 ---
    resolve = as_str(args.get("resolve_branch")).strip()
    if resolve:
        status = as_str(args.get("branch_status")).strip() or "adopted"
        if status not in BRANCH_STATUS:
            raise ThinkError(f"branch_status は {', '.join(BRANCH_STATUS)} のいずれか")
        hit = next((b for b in ledger.get("branches") or [] if str(b.get("id")) == resolve), None)
        if hit is None:
            raise ThinkError(f"resolve_branch={resolve!r} が見つかりません")
        hit["status"] = status

    # --- 計画の進捗 ---
    subgoal = args.get("subgoal")
    sg_id: int | None = None
    if subgoal is not None:
        sg_id = as_int(subgoal, -1, 0, 99999)
        plan = ledger.get("plan") or []
        item = next((p for p in plan if int(p["id"]) == sg_id), None)
        if item is None and 1 <= sg_id <= len(plan):
            item = plan[sg_id - 1]
            sg_id = int(item["id"])
        if item is None:
            raise ThinkError(f"subgoal={subgoal} は計画にありません（計画 {len(plan)} 項目）")
    subgoal_done = as_flag(args.get("subgoal_done"))
    if subgoal_done:
        if sg_id is None:
            raise ThinkError("subgoal_done には subgoal が必要です")
        item = next((p for p in ledger.get("plan") or [] if int(p["id"]) == sg_id), None)
        if item is not None:
            item["done"] = True

    # --- 仮説の検証 ---
    tests = args.get("tests_hypothesis")
    tests_n: int | None = None
    h_status = as_str(args.get("hypothesis_status")).strip()
    if tests is not None:
        tests_n = as_int(tests, 0, 0, 99999)
        hypo = _find_step(ledger, tests_n) if tests_n else None
        if hypo is None or hypo.get("kind") != "hypothesis":
            raise ThinkError(f"tests_hypothesis={tests!r} は kind=hypothesis の思考ではありません")
    if h_status:
        if h_status not in HYPOTHESIS_STATUS:
            raise ThinkError(f"hypothesis_status は {', '.join(HYPOTHESIS_STATUS)} のいずれか")
        if tests_n is not None:
            hypo = _find_step(ledger, tests_n)
            if hypo is not None:
                hypo["hypothesis_status"] = h_status

    next_needed = args.get("next_thought_needed")
    if next_needed is None:
        next_needed = args.get("needs_more_thoughts")
    if next_needed is not None:
        ledger["next_thought_needed"] = as_flag(next_needed, True)

    total = args.get("total_thoughts")
    auto_adjust = False
    if total is not None:
        ledger["total_thoughts"] = as_int(total, n, 1, 9999)
    cur_total = ledger.get("total_thoughts")
    if cur_total is not None and n > int(cur_total):
        ledger["total_thoughts"] = n
        auto_adjust = True

    step: dict[str, Any] = {
        "n": n, "text": thought, "kind": kind, "ts": time.time(), "branch_id": branch_id,
        "branch_from_thought": bf_n, "is_revision": is_revision, "revises_thought": rev_n if is_revision else None,
        "superseded_by": None, "tests_hypothesis": tests_n, "hypothesis_status": h_status or None,
        "subgoal": sg_id, "subgoal_done": bool(subgoal_done), "total_auto_adjusted": auto_adjust,
    }
    if h_status and kind == "hypothesis":
        step["hypothesis_status"] = h_status
    ledger.setdefault("steps", []).append(step)
    if is_revision and rev_n is not None:
        target = _find_step(ledger, rev_n)
        if target is not None:
            target["superseded_by"] = n
    return step


def _ledger_summary(ledger: dict[str, Any]) -> dict[str, Any]:
    steps = ledger.get("steps") or []
    act = active_steps(ledger)
    plan = ledger.get("plan") or []
    return {
        "steps_recorded": len(steps),
        "active_path": [int(s["n"]) for s in act],
        "branches": ledger.get("branches") or [],
        "plan": plan,
        "plan_progress": {"done": sum(1 for p in plan if p.get("done")), "total": len(plan)},
        "plan_retired": ledger.get("plan_retired") or [],
        "hypotheses": [{"n": s["n"], "status": s.get("hypothesis_status") or "open", "text": truncate(s["text"], 120)}
                       for s in steps if s.get("kind") == "hypothesis"],
        "total_thoughts": ledger.get("total_thoughts"),
        "next_thought_needed": bool(ledger.get("next_thought_needed", True)),
    }


def _view(ledger: dict[str, Any], brief: bool = False) -> dict[str, Any]:
    act = active_steps(ledger)
    keep = 12 if brief else 8
    omitted = max(0, len(act) - keep)
    shown = act[-keep:]
    rows = [{"n": s["n"], "kind": s.get("kind"), "branch_id": s.get("branch_id") or "",
             "is_revision": bool(s.get("is_revision")), "revises_thought": s.get("revises_thought"),
             "hypothesis_status": s.get("hypothesis_status"), "tests_hypothesis": s.get("tests_hypothesis"),
             "subgoal": s.get("subgoal"), "text": s["text"]} for s in shown]
    return {
        "question": ledger.get("question") or "",
        "ledger": _ledger_summary(ledger),
        "latest": rows,
        "omitted": omitted,
        "brief": bool(brief),
        "total_history": [{"n": s["n"], "superseded_by": s.get("superseded_by")} for s in ledger.get("steps") or []],
    }


def _suggestions(ledger: dict[str, Any], step: dict[str, Any] | None) -> list[str]:
    out: list[str] = []
    plan = ledger.get("plan") or []
    summary = _ledger_summary(ledger)
    if not plan and (len(ledger.get("steps") or []) >= 2 or step is not None):
        out.append("計画がありません。複数段の問題なら plan でステップ（サブ目標）に分解してください（1 問 1 答で済むなら不要です）。")
    if plan and summary["plan_progress"]["done"] < len(plan) and ledger.get("next_thought_needed", True):
        out.append(f"計画の進捗 {summary['plan_progress']['done']}/{len(plan)}。subgoal / subgoal_done で紐づけてください。")
    hypos = [s for s in ledger.get("steps") or [] if s.get("kind") == "hypothesis"]
    if hypos and any((s.get("hypothesis_status") or "open") == "open" for s in hypos):
        out.append("未検証の仮説があります。kind=test + tests_hypothesis + hypothesis_status で結果を記録してください。")
    if not ledger.get("next_thought_needed", True):
        out.append("結論フェーズです。view=true で読み戻せます。")
    return out


_VERIFY_PROMPT = """あなたは思考の反証者です。以下の問い・現行の道筋・今回の思考を読み、誤り・見落とし・根拠のない断定を探してください。

問い: {question}

現行の道筋:
{path}

今回の思考:
{thought}

最初の行に「判定: 支持 / 反証 / 未確定」のいずれかを書き、次に理由を 3 行以内で書いてください。"""

_ALT_PROMPT = """以下の問いへの「別の進め方」を 2 つ、1 行ずつ箇条書きで提案してください。既存の案を繰り返さないこと。

問い: {question}

現行の道筋:
{path}
"""


_VERDICT_PREFIX_RE = re.compile(r"^(?:判定|verdict)\s*[:：]\s*(.+)$", re.IGNORECASE)
_VERDICT_TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("inconclusive", re.compile(
        r"^(?:未確定|判定不能|不明|保留|inconclusive\b)(?!\s*[/／|｜]\s*(?:支持|反証|不支持|supported\b|refuted\b))",
        re.IGNORECASE,
    )),
    ("refuted", re.compile(
        r"^(?:反証|不支持|否定|矛盾|支持しない|支持できない|支持できません|支持しません|支持されない|支持されず|支持していない|支持してない|支持ではない|refuted\b|unsupported\b)"
        r"(?!\s*[/／|｜]\s*(?:支持|未確定|supported\b|inconclusive\b))",
        re.IGNORECASE,
    )),
    ("supported", re.compile(
        r"^(?:支持|肯定|supported\b)"
        r"(?!しない|できない|できません|しません|されない|されず|していない|してない|ではない|じゃない|せず|し得|し難|\s*[/／|｜]\s*(?:反証|不支持|未確定|refuted\b|unsupported\b|inconclusive\b))",
        re.IGNORECASE,
    )),
)
_BARE_VERDICT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("inconclusive", re.compile(r"^(?:未確定|inconclusive)[。.\s]*$", re.IGNORECASE)),
    ("refuted", re.compile(r"^(?:反証|不支持|refuted|unsupported)[。.\s]*$", re.IGNORECASE)),
    ("supported", re.compile(r"^(?:支持|supported)[。.\s]*$", re.IGNORECASE)),
)


def _clean_verdict_line(line: str) -> str:
    s = re.sub(r"[*_`]+", "", line).strip()
    return s.lstrip("#>-•・ \t\u3000")


def _parse_verdict(text: str) -> str:
    lines = [_clean_verdict_line(ln) for ln in (text or "").splitlines()]
    non_empty = [ln for ln in lines if ln]
    if not non_empty:
        return "inconclusive"
    for line in non_empty[:3]:
        m = _VERDICT_PREFIX_RE.match(line)
        if not m:
            continue
        rhs = m.group(1).lstrip("「『【[（(\"' \t\u3000")
        for label, pat in _VERDICT_TOKEN_PATTERNS:
            if pat.match(rhs):
                return label
        return "inconclusive"
    first = non_empty[0].strip("「『【[]（）()\"' \t\u3000")
    for label, pat in _BARE_VERDICT_PATTERNS:
        if pat.match(first):
            return label
    return "inconclusive"


async def _verify_and_alternatives(
    ctx: Ctx, ledger: dict[str, Any], step: dict[str, Any], args: dict[str, Any]
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    models, err = await resolve_models(ctx, args, default_size=2, max_size=4)
    if not models:
        return ({"error": err} if as_flag(args.get("verify")) else None), (
            {"error": err} if as_flag(args.get("propose_alternatives")) else None)
    act = [s for s in active_steps(ledger) if s["n"] != step["n"]]
    path = "\n".join(f"#{s['n']}: {truncate(s['text'], 240)}" for s in act[-8:]) or "（なし）"
    question = ledger.get("question") or "（未設定）"
    max_tokens = as_int(args.get("max_tokens"), 400, 64, 2000)
    out: tuple[dict[str, Any] | None, dict[str, Any] | None] = (None, None)

    if as_flag(args.get("verify")):
        prompt = _VERIFY_PROMPT.format(question=question, path=path, thought=step["text"])
        rows = await run_parallel(
            models,
            lambda m: call_model(ctx, m, prompt, max_tokens=max_tokens, kind="think"),
            max_workers=min(len(models), 4), deadline=call_deadline(),
        )
        votes = []
        for m, row in zip(models, rows):
            if row.get("ok"):
                votes.append({"model": row.get("served_by") or m, "verdict": _parse_verdict(row["text"]),
                              "text": truncate(row["text"], 600), "error": ""})
            else:
                votes.append({"model": m, "verdict": "", "text": "", "error": row.get("error", "")})
        counts = {"supported": 0, "refuted": 0, "inconclusive": 0}
        for v in votes:
            if v["verdict"] in counts:
                counts[v["verdict"]] += 1
        if counts["refuted"] > counts["supported"] and counts["refuted"] >= counts["inconclusive"]:
            verdict = "refuted"
        elif counts["supported"] > counts["refuted"] and counts["supported"] >= counts["inconclusive"]:
            verdict = "supported"
        else:
            verdict = "inconclusive"
        out = ({"verdict": verdict, "counts": counts, "votes": votes, "requested_models": models}, out[1])

    if as_flag(args.get("propose_alternatives")):
        prompt = _ALT_PROMPT.format(question=question, path=path)
        rows = await run_parallel(
            models,
            lambda m: call_model(ctx, m, prompt, max_tokens=max_tokens, kind="think"),
            max_workers=min(len(models), 4), deadline=call_deadline(),
        )
        alts = []
        for m, row in zip(models, rows):
            if row.get("ok"):
                lines = [ln.strip(" -*•\t") for ln in row["text"].splitlines() if ln.strip()]
                alts.append({"model": row.get("served_by") or m, "alternatives": lines[:4], "error": ""})
            else:
                alts.append({"model": m, "alternatives": [], "error": row.get("error", "")})
        out = (out[0], {"models": models, "items": alts})
    return out


_DESC = (
    "【常用】構造つき思考台帳。plan でサブ目標に分解し、subgoal/subgoal_done で進捗、"
    "revises_thought で改訂、branch_from_thought/resolve_branch で分岐、"
    "kind=hypothesis＋tests_hypothesis＋hypothesis_status で仮説検証、view=true で読み戻し。"
    "verify / propose_alternatives は別モデルに反証・別案を出させる（既定 false）。"
)

_SCHEMA = schema({
    "thought": S("今回の思考ステップ（view=true 以外は必須）"),
    "session_id": S("継続する台帳のID（返り値の next_call に同梱。省略で新規）"),
    "view": B("台帳を読むだけ（書かない）。session_id か card が必要"),
    "card": S("KANBAN のカード ID。同じ card で呼び続けると同じ台帳を継続する"),
    "swarm": S("KANBAN Swarm の root_id。card と併用すると Swarm へ紐づけ、traces にも記録する"),
    "brief": B("view と併用。現行の道筋だけを返す"),
    "question": S("解こうとしている問い"),
    "kind": S("思考の種類: step / hypothesis / test / conclusion"),
    "plan": A("サブ目標への分解（最大 12・再送で改訂）"),
    "subgoal": I("この思考が扱う plan 項目の id"),
    "subgoal_done": B("subgoal を達成済みにする"),
    "thought_number": I("思考番号（省略時は末尾+1）"),
    "total_thoughts": I("見積り総数（増減してよい）"),
    "next_thought_needed": B("続けるか（省略時 true）"),
    "needs_more_thoughts": B("next_thought_needed の別名"),
    "is_revision": B("前の思考を改訂する（revises_thought 必須）"),
    "revises_thought": I("改訂対象の思考番号"),
    "branch_from_thought": I("分岐元の思考番号"),
    "branch_id": S("分岐 ID（省略時は自動割当）"),
    "resolve_branch": S("決着させる分岐 ID"),
    "branch_status": S("open / adopted / abandoned / merged"),
    "tests_hypothesis": I("検証する仮説の思考番号"),
    "hypothesis_status": S("open / supported / refuted / inconclusive"),
    "verify": B("独立モデルに反証させる（既定 false）"),
    "propose_alternatives": B("別モデルに代替案を出させる（既定 false）"),
    "models": A("検証者を明示（provider/model）"),
    "size": I("検証者・提案者の数（既定 2・最大 4）"),
    "prefer": A("優先するモデル"),
    "exclude": A("除外するモデル"),
    "max_tokens": I("検証者の上限トークン（既定 400）"),
}, required=[])


async def tool_think(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    sid = as_str(args.get("session_id")).strip()
    card = as_str(args.get("card")).strip()
    swarm = as_str(args.get("swarm") or args.get("swarm_id") or args.get("root_id")).strip()
    if card and not swarm:
        hit = ctx.store.swarm_for_card(card)
        if hit and hit.get("swarm_id"):
            swarm = str(hit["swarm_id"])
    if card and not sid:
        row = ctx.store.kv_get("cards", card)
        if isinstance(row, dict) and row.get("session_id"):
            sid = str(row["session_id"])
    if as_flag(args.get("view")):
        if not sid:
            return {"error": "view には session_id か card が必要です"}
        ledger, _gen = ctx.store.thought_get(sid)
        if ledger is None:
            return {"error": f"台帳が見つかりません: {sid}"}
        data = _view(ledger, bool(as_flag(args.get("brief"))))
        data["session_id"] = sid
        if swarm:
            data["swarm"] = swarm
        return data

    thought = as_str(args.get("thought")).strip()
    if not thought:
        return {"error": "thought が必要です（view=true 以外）"}

    verification = None
    alternatives = None
    step: dict[str, Any] | None = None
    work: dict[str, Any] = {}
    for _attempt in range(3):
        if sid:
            ledger, gen = ctx.store.thought_get(sid)
            if ledger is None:
                return {"error": f"台帳が見つかりません: {sid}（新規は session_id を省略してください）"}
        else:
            sid = "t" + uuid.uuid4().hex[:16]
            ledger = _new_ledger(sid, as_str(args.get("question")).strip())
            gen = 0
        work = copy.deepcopy(ledger)
        try:
            step = _apply(work, args, thought)
        except ThinkError as exc:
            return {"error": str(exc), "session_id": sid}
        if as_flag(args.get("verify")) or as_flag(args.get("propose_alternatives")):
            verification, alternatives = await _verify_and_alternatives(ctx, work, step, args)
        try:
            ctx.store.thought_put(sid, work, gen)
        except ConflictError:
            sid = sid  # 再読込して再適用
            continue
        if card:
            ctx.store.kv_set("cards", card, {"session_id": sid})
            if swarm:
                ctx.store.swarm_register_card(swarm, card, thought_session_id=sid)
        break
    else:
        return {"error": "台帳が並行更新されました。view で読み直してから再送してください", "session_id": sid}

    needed = bool(work.get("next_thought_needed", True))
    nxt = {"tool": "freeagent_think",
           "args": {"session_id": sid, "thought": "<次の思考>", "thought_number": int(step["n"]) + 1, "verify": False}} if needed else None
    out: dict[str, Any] = {
        "session_id": sid,
        "step": step,
        "ledger": _ledger_summary(work),
        "next_thought_needed": needed,
        "next_call": nxt,
        "suggestions": _suggestions(work, step),
        "verification": verification,
        "alternatives": alternatives,
    }
    if swarm:
        out["swarm"] = swarm
    return out


TOOL = Tool(name="freeagent_think", description=_DESC, input_schema=_SCHEMA, handler=tool_think)
