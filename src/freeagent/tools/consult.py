"""freeagent_consult: 双方向の協議（discuss）と 5 軸の査読（review）、deep は反論ラウンド付き。

セッションは SQLite の kv（ns="consult"）に保持し、再起動をまたいで main_reply で再開できる。
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
import uuid
from typing import Any

from ..core.ctx import Ctx, call_deadline
from ..core.runner import run_parallel
from ..core.util import as_flag, as_int, as_str, as_str_list, truncate
from ..providers import call_model, resolve_models
from .ask import agreement
from .base import A, I, S, Tool, schema

QUESTION_CAP = 5
REVIEW_AXES = ("correctness", "readability", "architecture", "security", "performance")

CONSULT_SYSTEM = (
    "あなたは相談役です。次の 3 行形式で簡潔に答えてください。\n"
    "結論: <1〜3 文の結論>\n"
    "確信度: <0-100 の整数>\n"
    "メインに確認したい点: <前提が足りなければ 1 つだけ質問。無ければ「なし」>"
)
REVIEW_SYSTEM = (
    "あなたは厳しいが建設的な査読者です。次の 4 行形式で答えてください（指摘は最大 5 行）。\n"
    "結論: <承認 / 条件付き承認 / 差し戻し>\n"
    "重要度: <critical|required|optional|nit の最も重いもの>\n"
    "指摘: <各行 \"- [重要度] 軸: 内容\"。軸は correctness / readability / architecture / security / performance>\n"
    "メインに確認したい点: <無ければ「なし」>"
)
COMPLIANCE_SYSTEM = (
    "あなたは仕様適合の査読者です。次の 2 行形式で答えてください。\n"
    "判定: <compliant|partial|noncompliant>\n"
    "理由: <1〜3 文。仕様に反する点は箇条書きで>"
)
DEBATE_SYSTEM = (
    "あなたは討論の参加者です。他者の主張を読み、次の 4 行形式で答えてください。\n"
    "立場: <反論を踏まえた修正後の結論（変えないなら同じ結論）>\n"
    "最も強い反論: <相手の主張で最も強いもの>\n"
    "応答: <それへの応答>\n"
    "未解決: <残った争点。無ければ「なし」>"
)

_NO_ANSWER = {"", "なし", "無し", "ない", "none", "n/a", "-", "特になし"}
_SEV = {
    "critical": "critical", "重大": "critical", "致命的": "critical", "blocker": "critical",
    "required": "required", "必須": "required", "要修正": "required", "high": "required",
    "optional": "optional", "任意": "optional", "改善": "optional", "medium": "optional", "low": "optional",
    "nit": "nit", "軽微": "nit", "些細": "nit", "nitpick": "nit",
}
_VERDICT = {
    "compliant": "compliant", "適合": "compliant", "ok": "compliant",
    "partial": "partial", "一部": "partial", "一部適合": "partial",
    "noncompliant": "noncompliant", "不適合": "noncompliant", "非適合": "noncompliant",
}


def _lines(text: str) -> list[str]:
    return [ln.strip().lstrip("-*• ").replace("：", ":").strip() for ln in (text or "").splitlines() if ln.strip()]


def _field(text: str, *labels: str) -> str | None:
    for ln in _lines(text):
        low = ln.lower()
        for lab in labels:
            if low.startswith(lab.lower() + ":"):
                return ln.split(":", 1)[1].strip()
    return None


def _clean_question(value: str | None) -> str:
    q = (value or "").strip().strip("-").strip()
    if q.lower().rstrip("。.") in _NO_ANSWER:
        return ""
    return q


def parse_labeled(text: str) -> dict[str, Any]:
    conclusion = _field(text, "結論", "conclusion") or ""
    conf_raw = _field(text, "確信度", "confidence")
    conf: int | None = None
    if conf_raw:
        m = re.search(r"\d{1,3}", conf_raw)
        if m:
            conf = max(0, min(100, int(m.group(0))))
    question = _clean_question(_field(text, "メインに確認したい点", "質問", "question"))
    default = ""
    if question:
        m = re.search(r"[（(]\s*既定\s*[:：]\s*(.+?)\s*[)）]", question)
        if m:
            default = m.group(1).strip()
    return {"conclusion": conclusion, "confidence": conf, "question": question, "question_default": default}


def parse_review(text: str) -> dict[str, Any]:
    sev_raw = _field(text, "重要度", "severity")
    severity = _SEV.get((sev_raw or "").strip().lower(), "unknown") if (sev_raw or "").strip() else "unknown"
    findings: list[dict[str, str]] = []
    axes: set[str] = set()
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s or s[0] not in "-*•":
            continue
        body = s[1:].strip()
        sev = ""
        m = re.search(r"[\[【(（]\s*([A-Za-z]+|重大|致命的|必須|要修正|任意|改善|軽微|些細)\s*[\]】)）]", body)
        if m:
            sev = _SEV.get(m.group(1).strip().lower(), "")
            body = (body[: m.start()] + " " + body[m.end():]).strip()
        if not sev:
            head, _, rest = body.partition(":") if ":" in body else body.partition("：")
            if _SEV.get(head.strip().lower()):
                sev = _SEV[head.strip().lower()]
                body = rest.strip()
        if not sev:
            continue
        axis = ""
        for sep in (":", "："):
            if sep in body:
                head, _, rest = body.partition(sep)
                if head.strip().lower() in REVIEW_AXES:
                    axis = head.strip().lower()
                    body = rest.strip()
                    break
        if not axis:
            for ax in REVIEW_AXES:
                if body.lower().startswith(ax):
                    axis = ax
                    body = body[len(ax):].lstrip(" :：")
                    break
        text_out = body.strip()
        if not text_out:
            continue
        findings.append({"severity": sev, "axis": axis, "text": truncate(text_out, 240)})
        if axis:
            axes.add(axis)
    return {"severity": severity, "findings": findings[:5], "axes": sorted(axes)}


def parse_compliance(text: str) -> dict[str, Any]:
    raw = _field(text, "判定", "verdict") or ""
    token = raw.strip().split()[0].strip("。.,、").lower() if raw.strip() else ""
    verdict = _VERDICT.get(token, "unknown")
    return {"verdict": verdict, "details": truncate((_field(text, "理由", "reason") or text or "").strip(), 600)}


def summarize_review(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """件数と blocking。語彙外・重要度を名乗らない回答は unknown として blocking 側に数える。"""
    counts = {"critical": 0, "required": 0, "optional": 0, "nit": 0, "unknown": 0}
    row_counts = {"critical": 0, "required": 0, "optional": 0, "nit": 0, "unknown": 0}
    per_model = []
    for r in rows:
        sev = r.get("severity") or "unknown"
        if sev not in row_counts:
            sev = "unknown"
        row_counts[sev] += 1
        for f in r.get("findings") or []:
            fs = f.get("severity") or "unknown"
            counts[fs if fs in counts else "unknown"] += 1
        per_model.append({"model": r.get("model"), "severity": sev, "findings": len(r.get("findings") or [])})
    blocking = bool(row_counts["critical"] or row_counts["required"] or row_counts["unknown"] or counts["unknown"])
    return {"counts": counts, "reviews": row_counts, "unknown": row_counts["unknown"], "blocking": blocking,
            "per_model": per_model}


def summarize_compliance(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"compliant": 0, "partial": 0, "noncompliant": 0, "unknown": 0}
    for r in rows:
        v = r.get("verdict") or "unknown"
        counts[v if v in counts else "unknown"] += 1
    return {"counts": counts, "unknown": counts["unknown"],
            "blocking": any(v != "compliant" for v in ((r.get("verdict") or "unknown") for r in rows))}


def _discuss_prompt(question: str, main_reply: str, round_no: int, prior: list[dict[str, Any]]) -> str:
    parts = [f"問い: {question}"]
    if main_reply:
        parts.append("メインからの回答（前回の確認点への返答。最優先の前提として扱う）:\n" + truncate(main_reply, 3000))
    if prior:
        lines = "\n".join(f"- {p['model']}: {truncate(p.get('conclusion') or p.get('text') or '', 400)}"
                          for p in prior if not p.get("error"))
        if lines:
            parts.append("これまでの参加者の結論:\n" + lines)
    parts.append(f"（ラウンド {round_no}）")
    return "\n\n".join(parts)


def _review_prompt(question: str, draft: str, basis: str, main_reply: str) -> str:
    parts = []
    if question:
        parts.append("依頼（観点）: " + question)
    if basis:
        parts.append("## 仕様・基準（これに照らして評価する）\n" + truncate(basis, 6000))
    parts.append("## 査読対象\n" + truncate(draft, 9000))
    if main_reply:
        parts.append("## メインからの補足（最優先の前提）\n" + truncate(main_reply, 2000))
    parts.append("5 軸（correctness / readability / architecture / security / performance）で査読してください。")
    return "\n\n".join(parts)


def _compliance_prompt(question: str, draft: str, basis: str) -> str:
    parts = []
    if question:
        parts.append("依頼（観点）: " + question)
    parts.append("## 仕様・計画（基準）\n" + truncate(basis, 6000))
    parts.append("## 対象\n" + truncate(draft, 9000))
    parts.append("この対象が仕様に適合しているか判定してください（compliant / partial / noncompliant）。")
    return "\n\n".join(parts)


def _debate_prompt(question: str, main_reply: str, peers: list[dict[str, Any]], own: dict[str, Any]) -> str:
    lines = "\n".join(f"- {p['model']}: {truncate(p.get('conclusion') or p.get('text') or '', 500)}"
                      for p in peers if not p.get("error"))
    parts = [f"問い: {question}"]
    if main_reply:
        parts.append("メインからの回答:\n" + truncate(main_reply, 2000))
    parts.append("他の参加者の結論:\n" + (lines or "（なし）"))
    parts.append("あなたの最初の結論: " + truncate(own.get("conclusion") or own.get("text") or "", 600))
    return "\n\n".join(parts)


def _parse_debate(text: str) -> dict[str, Any]:
    return {
        "position": _field(text, "立場", "position") or "",
        "strongest_objection": _field(text, "最も強い反論", "strongest_objection") or "",
        "response": _field(text, "応答", "response") or "",
        "unresolved": _field(text, "未解決", "unresolved") or "",
    }


def _similar(a: str, b: str) -> float:
    import difflib

    return difflib.SequenceMatcher(None, a or "", b or "").ratio()


def _previous_questions(rounds: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for r in rounds:
        if r.get("kind") == "compliance":
            continue
        for a in r.get("answers") or []:
            q = as_str(a.get("question")).strip()
            if q and q not in out:
                out.append(q)
    return out


def _norm_q(q: str) -> str:
    return re.sub(r"\s+", "", (q or "").lower())


_ERR_TEXT = {}


async def _ask_round(ctx: Ctx, refs: list[str], prompt: str, system: str, max_tokens: int, kind: str,
                     ignore_cooldown: bool = False) -> list[dict[str, Any]]:
    async def worker(ref: str) -> dict[str, Any]:
        res = await call_model(ctx, ref, prompt, system=system, max_tokens=max_tokens, kind=kind,
                               ignore_cooldown=ignore_cooldown)
        if not res.get("ok"):
            return {"model": ref, "error": str(res.get("error") or "error"), "error_class": res.get("error_class", "")}
        return {"model": ref, "served_by": res.get("served_by") or ref, "text": res.get("text", ""),
                "truncated": bool(res.get("truncated")), "wall_ms": res.get("wall_ms", 0)}

    return await run_parallel(refs, worker, max_workers=min(len(refs), ctx.settings.max_workers),
                              deadline=call_deadline())


_DESC = (
    "複数モデルとの協議・査読。mode=discuss は結論と「メインに確認したい点」を返し、main_reply で同じ session_id を再開できる。"
    "mode=review + draft は 5 軸の査読（重要度・blocking）、basis を渡すと仕様適合→品質の 2 段。"
    "debate_depth=deep は反論ラウンド付き。"
)
_SCHEMA = schema({
    "question": S("問い（セッション再開時は省略可）"),
    "session_id": S("継続する相談の ID"),
    "main_reply": S("サブの問いへのメインの回答"),
    "mode": S("discuss / review（review は draft を査読）"),
    "draft": S("mode=review のときの査読対象"),
    "basis": S("仕様・計画。渡すと仕様適合 → 品質の 2 段査読"),
    "debate_depth": S("normal / deep"),
    "models": A("明示するモデル（provider/model）。[\"all\"] で在庫の Free 全部"),
    "size": I("参加モデル数（既定 3・最大 8）"),
    "prefer": A("優先するモデル"),
    "exclude": A("除外するモデル"),
    "max_tokens": I("上限トークン（review は既定 800、discuss は 600）"),
}, required=[])


async def tool_consult(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    sid = as_str(args.get("session_id")).strip()
    main_reply = as_str(args.get("main_reply")).strip()
    draft = as_str(args.get("draft")).strip()
    basis = as_str(args.get("basis")).strip()
    mode = as_str(args.get("mode")).strip() or "discuss"
    depth = as_str(args.get("debate_depth")).strip() or "normal"
    stored = ctx.store.kv_get("consult", sid) if sid else None
    if stored:
        mode = as_str(args.get("mode")).strip() or as_str(stored.get("mode")) or mode
        depth = as_str(args.get("debate_depth")).strip() or as_str(stored.get("depth")) or depth
        draft = draft or as_str(stored.get("draft"))
        basis = basis or as_str(stored.get("basis"))
    question = as_str(args.get("question")).strip() or (as_str(stored.get("question")) if stored else "")
    if stored and not args.get("question") and not main_reply and not draft and not args.get("mode"):
        if not question:
            return {"error": f"セッション {sid} が見つかりません", "session_id": sid}
        return {"error": f"セッション {sid} を再開するには main_reply（または question）が必要です",
                "session_id": sid, "stage": stored.get("stage")}
    if not question:
        if draft:
            question = "この下書きを査読してください"
        else:
            return {"error": "question は必須です（session_id を付けると前回の問いを引き継ぎます）"}

    bypass_cooling = False
    if stored and isinstance(stored.get("models"), list) and stored["models"]:
        refs = [str(m) for m in stored["models"]]
        excluded_now = as_str_list(args.get("exclude"))
        from ..providers import _matches, provider_specs, split_ref

        blocked = [r for r in refs if any(_matches(r, ex) for ex in excluded_now)]
        if blocked:
            return {"error": "保存済みセッションに除外対象のモデルがあります: " + ", ".join(blocked),
                    "session_id": sid, "excluded_models": blocked}
        # 再開時はクールダウン中のモデルを外す（待たずに残りで続ける）。
        # 例外は review + draft + basis の仕様適合チェックで、ここだけは冷却中でも残して実行する。
        bypass_cooling = mode == "review" and bool(draft) and bool(basis)
        specs = provider_specs(ctx.env)
        now = ctx.clock()
        cooling_now: list[str] = []
        for r in refs:
            prov, model = split_ref(r, specs)
            until = ctx.store.cooldown_until(prov, model) if prov else 0.0
            if until > now:
                cooling_now.append(r)
        selection: dict[str, Any] = {"requested": True, "resumed_from": sid, "models": refs}
        if cooling_now:
            if bypass_cooling:
                selection["kept_cooling"] = cooling_now
            else:
                keep = [r for r in refs if r not in cooling_now]
                if not keep:
                    return {"error": "保存済みセッションのモデルがすべてクールダウン中です。"
                                     "待つか models を明示して新規に相談してください",
                            "session_id": sid, "cooling_models": cooling_now,
                            "cooldown_until": {r: ctx.store.cooldown_until(*split_ref(r, specs)) for r in cooling_now}}
                selection["dropped_cooling"] = cooling_now
                refs = keep
                selection["models"] = refs
    else:
        refs, err = await resolve_models(ctx, args, default_size=3, max_size=8)
        if not refs:
            return {"error": err}
        selection = {"requested": bool(args.get("models")), "models": refs}

    rounds: list[dict[str, Any]] = list((stored or {}).get("rounds") or [])
    replies: list[str] = list((stored or {}).get("main_replies") or [])
    if main_reply:
        replies.append(main_reply)
    review_mode = mode == "review" and bool(draft)
    max_tokens = as_int(args.get("max_tokens"), 800 if review_mode else 600, 32, 4000)
    round_no = len(rounds) + 1

    compliance_rows: list[dict[str, Any]] = []
    compliance_failures: list[dict[str, Any]] = []
    compliance_summary: dict[str, Any] | None = None
    if review_mode and basis:
        fingerprint = hashlib.sha256(
            "\x1f".join([question, draft, basis, main_reply]).encode("utf-8")).hexdigest()
        prior_round = next((r for r in reversed(rounds) if r.get("kind") == "compliance"
                            and r.get("fingerprint") == fingerprint), None)
        prior = {row.get("model"): row for row in (prior_round or {}).get("answers", [])
                 if isinstance(row, dict) and not row.get("error")}
        missing = [ref for ref in refs if ref not in prior]
        crows = [prior[ref] for ref in refs if ref in prior]
        if missing:
            cprompt = _compliance_prompt(question, draft, basis)
            got = await _ask_round(ctx, missing, cprompt, COMPLIANCE_SYSTEM, max_tokens, "consult",
                                   ignore_cooldown=bypass_cooling)
            for ref, row in zip(missing, got):
                if row.get("error"):
                    crows.append(row)
                    continue
                parsed = parse_compliance(row["text"])
                crows.append({"model": ref, "served_by": row.get("served_by"),
                              "conclusion": truncate(row["text"], 400), "text": truncate(row["text"], 1500),
                              **parsed})
            rounds.append({"round": round_no, "kind": "compliance", "answers": crows, "fingerprint": fingerprint})
            round_no += 1
        compliance_rows = [r for r in crows if not r.get("error")]
        compliance_failures = [r for r in crows if r.get("error")]
        compliance_summary = summarize_compliance(crows)

    prior_quality = [a for r in rounds if r.get("kind") in ("initial", "reconsider") for a in r.get("answers") or []]
    prompt = _review_prompt(question, draft, basis, main_reply) if review_mode else \
        _discuss_prompt(question, main_reply, round_no, prior_quality)
    system = REVIEW_SYSTEM if review_mode else CONSULT_SYSTEM
    got = await _ask_round(ctx, refs, prompt, system, max_tokens, "consult", ignore_cooldown=bypass_cooling)
    round_rows: list[dict[str, Any]] = []
    for ref, row in zip(refs, got):
        if row.get("error"):
            round_rows.append(row)
            continue
        parsed = parse_review(row["text"]) if review_mode else parse_labeled(row["text"])
        out = {"model": ref, "served_by": row.get("served_by"), "text": truncate(row["text"], 1500),
               "truncated": bool(row.get("truncated")), "wall_ms": row.get("wall_ms", 0)}
        if review_mode:
            out.update(parsed)
        else:
            out.update({"conclusion": parsed["conclusion"] or truncate(row["text"], 400),
                        "confidence": parsed["confidence"], "question": parsed["question"]})
        round_rows.append(out)
    has_quality = any(r.get("kind") in ("initial", "reconsider") for r in rounds)
    rounds.append({"round": round_no, "kind": "reconsider" if has_quality else "initial", "answers": round_rows})

    debate_summary: dict[str, Any] | None = None
    debate_rows: list[dict[str, Any]] = []
    if depth == "deep":
        from ..core.ctx import budget_expired

        if budget_expired():
            rounds.append({"round": round_no + 1, "kind": "debate",
                           "answers": [{"model": r, "error": "予算切れのため未実行"} for r in refs]})
            debate_summary = {"error": "予算を使い切ったため討論を実行しませんでした（初回回答は有効です）",
                              "dropped": [{"round": round_no + 1, "kind": "debate", "model": r,
                                           "error": "未実行"} for r in refs]}
        else:
            peers = [r for r in round_rows if not r.get("error")]
            async def debates(ref: str) -> dict[str, Any]:
                own = next((r for r in peers if r["model"] == ref), {})
                res = await call_model(ctx, ref, _debate_prompt(question, main_reply, peers, own),
                                       system=DEBATE_SYSTEM, max_tokens=max_tokens, kind="debate",
                                       ignore_cooldown=bypass_cooling)
                if not res.get("ok"):
                    return {"model": ref, "error": str(res.get("error") or "error")}
                parsed = _parse_debate(res["text"])
                return {"model": ref, "served_by": res.get("served_by") or ref, "text": truncate(res["text"], 1500),
                        **parsed}

            debate_rows = await run_parallel(refs, debates, max_workers=min(len(refs), ctx.settings.max_workers),
                                            deadline=call_deadline())
            rounds.append({"round": round_no + 1, "kind": "debate", "answers": debate_rows})
            initial = {r["model"]: r.get("conclusion") for r in round_rows if not r.get("error")}
            dropped = [{"round": rr.get("round"), "kind": rr.get("kind"), "model": a.get("model"),
                        "error": truncate(a.get("error") or "", 160)}
                       for rr in rounds if rr.get("kind") != "compliance" for a in rr.get("answers") or []
                       if a.get("error")]
            debate_summary = {
                "dropped": dropped,
                "participants": [{
                    "model": row["model"],
                    "initial_position": initial.get(row["model"], ""),
                    "final_position": row.get("position") or truncate(row.get("text", ""), 200),
                    "changed": bool(initial.get(row["model"]) and row.get("position")
                                    and _similar(str(initial[row["model"]]), str(row["position"])) < 0.5),
                    "strongest_objection": row.get("strongest_objection"),
                    "unresolved": row.get("unresolved"),
                } for row in debate_rows if not row.get("error")],
                "unresolved_dissent": any(
                    (row.get("unresolved") or "").strip().rstrip(" .。").lower() not in _NO_ANSWER
                    for row in debate_rows if not row.get("error")),
            }

    if depth == "deep" and debate_rows and any(not d.get("error") for d in debate_rows):
        by_model = {d["model"]: d for d in debate_rows}
        last: list[dict[str, Any]] = []
        for initial in round_rows:
            if initial.get("error"):
                last.append(initial)
                continue
            d = by_model.get(initial["model"], {})
            if d.get("error"):
                last.append(initial)
                continue
            last.append({**initial, "served_by": d.get("served_by") or initial.get("served_by"),
                         "conclusion": d.get("position") or initial.get("conclusion") or "",
                         "text": d.get("text") or initial.get("text") or ""})
    else:
        last = list(round_rows)

    question_rows = list(last)
    ok_rows = [r for r in last if not r.get("error")]
    open_questions: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in question_rows:
        qtext = as_str(row.get("question")).strip()
        if qtext and _norm_q(qtext) not in seen:
            seen.add(_norm_q(qtext))
            open_questions.append({"model": row["model"], "question": qtext})
    reviewed = [{"model": q["model"], "question": q["question"],
                 "default": parse_labeled("メインに確認したい点: " + q["question"])["question_default"]}
                for q in open_questions]
    kept, deferred = reviewed[:QUESTION_CAP], reviewed[QUESTION_CAP:]
    open_questions_for_main = [q["question"] for q in kept]
    prev_questions = _previous_questions(rounds)
    current_norm = {_norm_q(q["question"]) for q in kept}
    resolved = [q for q in prev_questions if _norm_q(q) not in current_norm]
    coverage = {"status": "clear" if not kept else "outstanding", "resolved": resolved,
                "outstanding": len(kept), "deferred": len(deferred),
                "note": "resolved は質問文の表層一致で判定します（言い換えは解消と誤判定しえます）"}

    findings_summary = summarize_review(ok_rows) if review_mode else None
    if findings_summary is not None:
        findings_summary["truncated"] = sum(1 for r in ok_rows if r.get("truncated"))
        if compliance_summary:
            findings_summary["compliance_blocking"] = compliance_summary["blocking"]
            findings_summary["blocking"] = bool(findings_summary["blocking"] or compliance_summary["blocking"])
    review_rows = ([{"model": r.get("model"), "severity": r.get("severity") or "unknown",
                     "findings": r.get("findings") or [], "axes": r.get("axes") or [],
                     "truncated": bool(r.get("truncated"))} for r in ok_rows] if review_mode else [])

    sid = sid or ("c" + uuid.uuid4().hex[:16])
    ctx.store.kv_set("consult", sid, {
        "question": question, "models": refs, "rounds": rounds, "main_replies": replies,
        "mode": mode, "depth": depth, "draft": draft, "basis": basis,
        "stage": "awaiting_main" if open_questions else "complete",
        "created_at": (stored or {}).get("created_at") or time.time(),
    })

    agree = agreement([r.get("conclusion") or r.get("text") or "" for r in ok_rows])
    failed = [{"model": r.get("model"), "error": truncate(r.get("error") or "", 160)}
              for r in (compliance_failures + round_rows if depth == "deep" and not debate_rows
                        else (rounds[-1].get("answers") or [])) if r.get("error")]
    suggestions = []
    if open_questions_for_main:
        suggestions.append(f"open_questions_for_main に {len(open_questions_for_main)} 件あります。"
                           "main_reply と同じ session_id で再開すると前提を更新できます。")
    if review_mode and findings_summary and findings_summary.get("blocking"):
        suggestions.append("blocking=true です。critical/required/unknown の指摘を潰してから再査読してください。")
    if depth == "deep" and debate_summary and not debate_summary.get("error"):
        suggestions.append("deep は 1 問あたりの呼び出しが多いので、票が割れた問題だけに使ってください。")

    return {
        "session_id": sid,
        "mode": mode,
        "depth": depth,
        "stage": "awaiting_main" if open_questions else "complete",
        "rounds_run": len(rounds),
        "question": truncate(question, 400),
        "models": refs,
        "selection": selection,
        "agreement": agree["score"],
        "agreement_source": agree["method"],
        "participants": {"requested": len(refs), "answered": len(ok_rows)},
        "consensus": ok_rows,
        "failed": failed,
        "open_questions_for_main": open_questions_for_main,
        "open_questions": kept,
        "deferred_questions": deferred,
        "coverage": coverage,
        "question_budget": {"cap": QUESTION_CAP, "open": len(kept), "deferred": len(deferred)},
        "findings_summary": findings_summary,
        "review": review_rows,
        "stages": (["compliance", "quality"] if compliance_summary else ["quality"]) if review_mode else ["discuss"],
        "compliance_summary": compliance_summary,
        "compliance": compliance_rows,
        "debate_summary": debate_summary,
        "next_call": ({"tool": "freeagent_consult",
                       "args": {"session_id": sid, "main_reply": "<メインの回答>", "max_tokens": max_tokens}}
                      if open_questions else None),
        "suggestions": suggestions,
    }


TOOL = Tool("freeagent_consult", _DESC, _SCHEMA, tool_consult)
