"""freeagent_swarm: Hermes Kanban Swarm v1 向けの協調・検証・起動・観測ツール。

責務の分担（Hermes 境界原則を厳守）:
- 作業状態とスケジューリングの持ち主は常に Hermes KANBAN。
- kanban.db へのアクセスは厳格な read-only（?mode=ro + PRAGMA query_only=ON）のみ。
- Swarm 起票（action=launch）は opt-in（FREEAGENT_ALLOW_AGENT=1 または FREEAGENT_ALLOW_SWARM_LAUNCH=1）かつ
  フェンスされたワーカー/委譲子コンテキストでは拒否する。
- 共有ブラックボード・ハンドオフ・ゲート判定は state.db の追記型テーブルへ衝突なしで記録する。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import subprocess
import time
from typing import Any

from ..core import kanban_ro as kro
from ..core.ctx import Ctx, call_deadline
from ..core.runner import run_parallel
from ..core.util import as_flag, as_int, as_str, as_str_list, percentile, truncate
from ..providers import call_model, resolve_models
from .base import A, B, I, S, Tool, schema
from .delegate import _cmd as _hermes_cmd
from .think import active_steps

ACTIONS = ("plan", "launch", "post", "context", "status", "list", "verify", "synthesize")
NOTE_KINDS = ("blackboard", "finding", "handoff", "decision", "blocker", "note", "gate")
ROLES = ("root", "orchestrator", "worker", "verifier", "synthesizer")
MAX_WORKERS_SPEC = 16
_PASS_TOKENS = frozenset({"pass", "ok", "passed", "success", "succeeded", "成功", "合格"})

_PLAN_PROMPT = """あなたは Hermes Kanban Swarm v1 の設計役です。
次の目標を、責務が重ならない 2〜5 個の並列ワーカーに分解し、JSON だけで返してください（前置き・後置き不要）。

目標: {goal}
利用可能なプロファイル候補: {profiles}

JSON 形式:
{{
  "workers": [
    {{"profile": "<候補から選ぶ>", "title": "<担当タイトル>", "skills": ["<任意スキル>"]}}
  ],
  "verifier": "<検証担当プロファイル>",
  "synthesizer": "<統合担当プロファイル>",
  "criteria": ["<単独で検査できる合格条件1>", "<合格条件2>"],
  "blackboard_keys": ["<ワーカー間で共有するキー名>"]
}}"""

_VERIFY_PROMPT = """あなたは Kanban Swarm の厳格な Verifier です。
各ワーカーの引き継ぎとブラックボードを読み、矛盾・根拠の飛躍・合格条件の抜けを探してください。

目標: {goal}
合格条件:
{criteria}

ブラックボード:
{blackboard}

各ワーカーの報告:
{workers}

最初の行に「判定: pass / fail / inconclusive」のいずれかを書き、続いて理由と不足点を 4 行以内で書いてください。"""

_SYNTH_PROMPT = """あなたは Kanban Swarm の Synthesizer です。
Verifier のゲートを通過した以下のワーカー成果とブラックボードを統合し、重複を除いた最終成果物の下書きを作成してください。
根拠に無い事実を補わないこと。

目標: {goal}

ブラックボード:
{blackboard}

ワーカー成果:
{workers}
"""

_VERDICT_PREFIX_RE = re.compile(r"^(?:判定|verdict)\s*[:：]\s*(.+)$", re.IGNORECASE)
_VERDICT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("inconclusive", re.compile(
        r"^(?:inconclusive(?![a-z])|未確定|判定不能|保留|不明)"
        r"(?!\s*[/／|｜]\s*(?:pass|fail|合格|不合格|承認|差し戻し))",
        re.IGNORECASE,
    )),
    ("fail", re.compile(
        r"^(?:fail(?:ed)?(?![a-z])|block(?:ed)?(?![a-z])|reject(?:ed)?(?![a-z])"
        r"|不合格|不承認|差し戻し|失敗"
        r"|合格(?:しない|できない|できません|しません|ではない|せず|されない|していない)"
        r"|承認(?:しない|できない|できません|しません|ではない|せず|されない|していない))"
        r"(?!\s*[/／|｜]\s*(?:pass|合格|承認|inconclusive|未確定))",
        re.IGNORECASE,
    )),
    ("pass", re.compile(
        r"^(?:pass(?:ed)?(?![a-z])|approve[ds]?(?![a-z])|ok(?![a-z])|合格|承認)"
        r"(?!しない|できない|できません|しません|ではない|せず|されない|していない"
        r"|\s*[/／|｜]\s*(?:fail|不合格|差し戻し|inconclusive|未確定))",
        re.IGNORECASE,
    )),
)


def _flag(ctx: Ctx, name: str) -> bool:
    return str(ctx.env.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def _launch_enabled(ctx: Ctx) -> bool:
    return _flag(ctx, "FREEAGENT_ALLOW_AGENT") or _flag(ctx, "FREEAGENT_ALLOW_SWARM_LAUNCH")


def _is_fenced(ctx: Ctx) -> bool:
    return bool(str(ctx.env.get("HERMES_DELEGATED_CHILD_CONTEXT") or "").strip()
                or str(ctx.env.get("HERMES_KANBAN_TASK") or "").strip())


def _swarm_id(args: dict[str, Any]) -> str:
    return as_str(args.get("swarm_id") or args.get("swarm") or args.get("root_id")).strip()


def _card_id(args: dict[str, Any]) -> str:
    return as_str(args.get("card") or args.get("card_id")).strip()


def _parse_worker_specs(raw: Any) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(raw, list) or not raw:
        return [], "workers は 1 件以上の配列で指定してください"
    if len(raw) > MAX_WORKERS_SPEC:
        return [], f"workers が多すぎます（{len(raw)} > {MAX_WORKERS_SPEC}）"
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw, start=1):
        if isinstance(item, str):
            parts = [p.strip() for p in item.split(":", 2)]
            if len(parts) < 2 or not parts[0] or not parts[1]:
                return [], f"workers[{idx}] は 'profile:title[:skill,skill]' 形式にしてください: {item!r}"
            skills = [s.strip() for s in parts[2].split(",") if s.strip()] if len(parts) == 3 and parts[2] else []
            out.append({"profile": parts[0], "title": parts[1].replace("\n", " "), "skills": skills})
        elif isinstance(item, dict):
            prof = as_str(item.get("profile") or item.get("assignee")).strip()
            raw_title = as_str(item.get("title")).strip()
            if not prof or not raw_title:
                return [], f"workers[{idx}] には profile と title が必須です"
            if ":" in prof or "\n" in prof or "\r" in prof:
                return [], f"workers[{idx}].profile に ':' や改行は使えません: {prof!r}"
            if ":" in raw_title or "\n" in raw_title or "\r" in raw_title:
                return [], f"workers[{idx}].title に ':' や改行は使えません（Hermes CLI の profile:title[:skills] と衝突します）: {raw_title!r}"
            title = raw_title
            raw_sk = item.get("skills")
            if isinstance(raw_sk, str):
                skills = [s.strip() for s in raw_sk.split(",") if s.strip()]
            elif isinstance(raw_sk, list):
                skills = [str(s).strip() for s in raw_sk if str(s).strip()]
            else:
                skills = []
            out.append({"profile": prof, "title": title, "skills": skills})
        else:
            return [], f"workers[{idx}] はオブジェクトまたは文字列にしてください"
    return out, ""


def _worker_cli_token(w: dict[str, Any]) -> str:
    base = f"{w['profile']}:{w['title']}"
    if w.get("skills"):
        return base + ":" + ",".join(w["skills"])
    return base


def _build_swarm_argv(
    ctx: Ctx,
    *,
    goal: str,
    workers: list[dict[str, Any]],
    verifier: str,
    synthesizer: str,
    board: str = "",
    tenant: str = "",
    priority: int | None = None,
    created_by: str = "",
    idempotency_key: str = "",
) -> list[str]:
    argv = [*_hermes_cmd(ctx), "kanban"]
    if board:
        argv += ["--board", board]
    argv += ["swarm", goal]
    for w in workers:
        argv += ["--worker", _worker_cli_token(w)]
    argv += ["--verifier", verifier, "--synthesizer", synthesizer]
    if tenant:
        argv += ["--tenant", tenant]
    if priority is not None:
        argv += ["--priority", str(int(priority))]
    if created_by:
        argv += ["--created-by", created_by]
    if idempotency_key:
        argv += ["--idempotency-key", idempotency_key]
    argv.append("--json")
    return argv


def _format_cli(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)


def _extract_json_obj(text: str) -> dict[str, Any] | None:
    s = (text or "").strip()
    if not s:
        return None
    try:
        v = json.loads(s)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.DOTALL | re.IGNORECASE)
    if m:
        try:
            v = json.loads(m.group(1))
            if isinstance(v, dict):
                return v
        except Exception:
            pass
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        try:
            v = json.loads(s[start: end + 1])
            if isinstance(v, dict):
                return v
        except Exception:
            pass
    return None


def _parse_gate_verdict(text: str) -> str:
    lines = [re.sub(r"[*_`]+", "", ln).strip().lstrip("#>-•・ \t\u3000") for ln in (text or "").splitlines()]
    non_empty = [ln for ln in lines if ln]
    if not non_empty:
        return "inconclusive"
    for line in non_empty[:3]:
        m = _VERDICT_PREFIX_RE.match(line)
        if not m:
            continue
        rhs = m.group(1).lstrip("「『【[（(\"' \t\u3000")
        for label, pat in _VERDICT_PATTERNS:
            if pat.match(rhs):
                return label
        return "inconclusive"
    for label, pat in _VERDICT_PATTERNS:
        if pat.match(non_empty[0].strip("「『【[]（）()\"' \t\u3000")):
            return label
    return "inconclusive"


def _check_evidence(evidence: Any, criteria_rows: Any = None) -> tuple[bool, str, int]:
    """証拠の機械検査。(ok, reason, command_count) を返す。"""
    ev = evidence if isinstance(evidence, dict) else {}
    cmds = [c for c in (ev.get("commands") or []) if isinstance(c, dict) and as_str(c.get("cmd")).strip()]
    if cmds:
        failed = [c for c in cmds if as_str(c.get("result")).strip().lower() not in _PASS_TOKENS]
        if failed:
            return False, f"失敗した検証コマンドがあります（{len(failed)}/{len(cmds)} 件）", len(cmds)
        return True, "commands_passed", len(cmds)
    if isinstance(criteria_rows, list) and criteria_rows:
        valid_rows = [r for r in criteria_rows if isinstance(r, dict) and as_str(r.get("item")).strip()]
        if valid_rows and all(
            as_str(r.get("evidence")).strip()
            and as_str(r.get("result")).strip().lower() in _PASS_TOKENS
            for r in valid_rows
        ):
            return True, "criteria_passed", len(valid_rows)
        return False, "criteria の証拠または合格判定が不足しています", 0
    return False, "検証コマンド（evidence.commands）がありません", 0


def _read_kanban_safe(ctx: Ctx, root_id: str, args: dict[str, Any]) -> dict[str, Any]:
    path, err = kro.resolve_kanban_db(
        ctx.env, db_path=as_str(args.get("db_path")), board=as_str(args.get("board")),
    )
    if err or path is None:
        return {"available": False, "found": False, "reason": err or "kanban.db のパスを解決できません"}
    try:
        snap = kro.read_swarm_snapshot(path, root_id)
    except FileNotFoundError as exc:
        return {"available": False, "found": False, "db_path": str(path), "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "found": False, "db_path": str(path), "reason": f"{type(exc).__name__}: {exc}"}
    snap["available"] = True
    return snap


def _merge_blackboards(kanban_snap: dict[str, Any], state_bb: dict[str, Any]) -> dict[str, Any]:
    k_vals = kanban_snap.get("blackboard") if isinstance(kanban_snap.get("blackboard"), dict) else {}
    k_auth = kanban_snap.get("blackboard_authors") if isinstance(kanban_snap.get("blackboard_authors"), dict) else {}
    s_vals = state_bb.get("values") if isinstance(state_bb.get("values"), dict) else {}
    s_auth = state_bb.get("authors") if isinstance(state_bb.get("authors"), dict) else {}
    merged = dict(k_vals)
    authors = dict(k_auth)
    sources = {k: "kanban" for k in k_vals}
    for k, v in s_vals.items():
        merged[k] = v
        authors[k] = s_auth.get(k, authors.get(k, ""))
        sources[k] = "both" if k in k_vals else "state"
    unsynced = sorted(k for k in s_vals if k not in k_vals or k_vals.get(k) != s_vals.get(k))
    conflicts = list(state_bb.get("conflicts") or [])
    unresolved_conflicts = [c for c in conflicts if not c.get("resolved")]
    return {
        "values": merged,
        "authors": authors,
        "sources": sources,
        "conflicts": conflicts,
        "unresolved_conflicts": unresolved_conflicts,
        "unsynced_keys": unsynced,
    }


def _collect_thought_summaries(ctx: Ctx, card_ids: list[str], registered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_card: dict[str, str] = {}
    for row in registered:
        cid = str(row.get("card_id") or "")
        sid = str(row.get("thought_session_id") or "")
        if cid and sid:
            by_card[cid] = sid
    seen_cards = list(dict.fromkeys([*by_card.keys(), *[c for c in card_ids if c]]))
    out: list[dict[str, Any]] = []
    for cid in seen_cards:
        sid = by_card.get(cid, "")
        if not sid:
            kv = ctx.store.kv_get("cards", cid)
            if isinstance(kv, dict) and kv.get("session_id"):
                sid = str(kv["session_id"])
        if not sid:
            continue
        ledger, _gen = ctx.store.thought_get(sid)
        if not ledger:
            continue
        act = active_steps(ledger)
        plan = ledger.get("plan") or []
        hypos = [
            {"n": s["n"], "status": s.get("hypothesis_status") or "open", "text": truncate(s.get("text", ""), 120)}
            for s in ledger.get("steps") or [] if s.get("kind") == "hypothesis"
        ]
        conclusions = [truncate(s.get("text", ""), 300) for s in act if s.get("kind") == "conclusion"]
        out.append({
            "card_id": cid,
            "session_id": sid,
            "question": truncate(str(ledger.get("question") or ""), 200),
            "steps_recorded": len(ledger.get("steps") or []),
            "plan_progress": {"done": sum(1 for p in plan if p.get("done")), "total": len(plan)},
            "open_hypotheses": [h for h in hypos if h["status"] == "open"],
            "conclusions": conclusions[-2:],
            "latest_step": truncate(str(act[-1].get("text") or ""), 300) if act else "",
        })
    return out


def _open_blockers(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    resolved_ids: set[int] = set()
    resolved_keys: set[str] = set()
    later_handoff_max_id: dict[str, int] = {}
    for n in notes:
        kind = n.get("kind")
        body = n.get("body") if isinstance(n.get("body"), dict) else {}
        ref = body.get("resolved_blocker")
        if ref is not None and str(ref).strip():
            sref = str(ref).strip()
            if sref.isdigit():
                resolved_ids.add(int(sref))
            resolved_keys.add(sref)
        if kind == "handoff" and n.get("card_id"):
            ev_ok, _, _ = _check_evidence(body.get("evidence"), body.get("criteria"))
            if ev_ok:
                cid = str(n["card_id"])
                later_handoff_max_id[cid] = max(later_handoff_max_id.get(cid, 0), int(n["id"]))

    out: list[dict[str, Any]] = []
    for n in notes:
        if n.get("kind") != "blocker":
            continue
        nid = int(n["id"])
        key = str(n.get("key") or "")
        cid = str(n.get("card_id") or "")
        if nid in resolved_ids or (key and key in resolved_keys):
            continue
        if cid and later_handoff_max_id.get(cid, 0) > nid:
            continue
        body = n.get("body") if isinstance(n.get("body"), dict) else {}
        out.append({
            "id": nid,
            "card_id": cid,
            "role": n.get("role") or "worker",
            "author": n.get("author") or "",
            "key": key,
            "reason": as_str(body.get("reason") or body.get("summary") or body.get("value")),
            "created_at": n.get("created_at"),
        })
    return out


def _trace_summary(ctx: Ctx, swarm_id: str) -> dict[str, Any]:
    rows = ctx.store.traces_since(0.0, swarm=swarm_id, limit=2000)
    errors = [r for r in rows if r.get("status") == "error"]
    walls = [float(r.get("wall_ms") or 0) for r in rows if r.get("status") == "ok"]
    by_card: dict[str, dict[str, int]] = {}
    for r in rows:
        cid = str(r.get("card") or "(untagged)")
        st = by_card.setdefault(cid, {"calls": 0, "fails": 0})
        st["calls"] += 1
        if r.get("status") == "error":
            st["fails"] += 1
    return {
        "total_calls": len(rows),
        "errors": len(errors),
        "p50_ms": percentile(walls, 0.5),
        "by_card": by_card,
    }


async def _run_swarm_cli(argv: list[str], timeout: float) -> dict[str, Any]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    t0 = time.time()
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
        )
    except FileNotFoundError:
        return {"error": f"Hermes 実行ファイルが見つかりません: {argv[0]}（FREEAGENT_HERMES_BIN で指定できます）",
                "elapsed_s": round(time.time() - t0, 2)}
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        await proc.wait()
        return {"error": f"hermes kanban swarm がタイムアウトしました（{timeout:g} 秒）",
                "exit_code": None, "elapsed_s": round(time.time() - t0, 2)}
    except BaseException:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            await proc.wait()
        except Exception:  # noqa: BLE001
            pass
        raise
    return {
        "exit_code": proc.returncode,
        "stdout": (out or b"").decode("utf-8", "replace"),
        "stderr": (err or b"").decode("utf-8", "replace"),
        "elapsed_s": round(time.time() - t0, 2),
    }


# ---- アクション実装 -----------------------------------------------------

async def _action_plan(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    goal = as_str(args.get("goal")).strip()
    if not goal:
        return {"error": "plan には goal が必須です", "action": "plan"}
    profiles = as_str_list(args.get("profiles")) or ["default"]
    verifier = as_str(args.get("verifier")).strip() or ("reviewer" if "reviewer" in profiles else profiles[-1])
    synthesizer = as_str(args.get("synthesizer")).strip() or profiles[0]
    criteria = as_str_list(args.get("criteria"))
    board = as_str(args.get("board")).strip()
    if board and kro._validate_slug(board) is None:
        return {"error": f"不正な board 名です: {board!r}", "action": "plan"}

    workers: list[dict[str, Any]] = []
    if args.get("workers"):
        workers, werr = _parse_worker_specs(args.get("workers"))
        if werr:
            return {"error": werr, "action": "plan"}

    used_llm = False
    model_used = ""
    llm_parse_fallback = False
    llm_error = ""
    blackboard_keys = as_str_list(args.get("required_keys"))

    if as_flag(args.get("use_llm")) and not workers:
        models, merr = await resolve_models(ctx, args, default_size=1, max_size=2)
        if not models:
            llm_error = merr or "利用可能なモデルがありません"
        else:
            prompt = _PLAN_PROMPT.format(goal=goal, profiles=", ".join(profiles))
            res = await call_model(
                ctx, models[0], prompt,
                max_tokens=as_int(args.get("max_tokens"), 900, 128, 4000),
                kind="swarm",
            )
            if res.get("ok"):
                used_llm = True
                model_used = str(res.get("served_by") or models[0])
                parsed = _extract_json_obj(res.get("text", ""))
                if parsed and isinstance(parsed.get("workers"), list):
                    cand, cerr = _parse_worker_specs(parsed["workers"])
                    if cand and not cerr:
                        workers = cand
                        if as_str(parsed.get("verifier")).strip():
                            verifier = as_str(parsed.get("verifier")).strip()
                        if as_str(parsed.get("synthesizer")).strip():
                            synthesizer = as_str(parsed.get("synthesizer")).strip()
                        if not criteria:
                            criteria = as_str_list(parsed.get("criteria"))
                        if not blackboard_keys:
                            blackboard_keys = as_str_list(parsed.get("blackboard_keys"))
                    else:
                        llm_parse_fallback = True
                else:
                    llm_parse_fallback = True
            else:
                llm_error = str(res.get("error") or "LLM 呼び出しに失敗しました")

    if not workers:
        default_roles = [
            "一次調査・制約抽出",
            "設計・実装案の作成",
            "リスク・検証項目の洗い出し",
        ]
        workers = [
            {"profile": profiles[i % len(profiles)], "title": f"{title}: {truncate(goal, 48)}", "skills": []}
            for i, title in enumerate(default_roles)
        ]

    argv = _build_swarm_argv(
        ctx, goal=goal, workers=workers, verifier=verifier, synthesizer=synthesizer,
        board=board, tenant=as_str(args.get("tenant")).strip(),
        priority=as_int(args.get("priority"), 0, -100, 100) if args.get("priority") is not None else None,
        created_by=as_str(args.get("created_by")).strip(),
        idempotency_key=as_str(args.get("idempotency_key")).strip(),
    )
    launch_args: dict[str, Any] = {
        "action": "launch",
        "goal": goal,
        "workers": workers,
        "verifier": verifier,
        "synthesizer": synthesizer,
    }
    if board:
        launch_args["board"] = board
    if as_str(args.get("tenant")).strip():
        launch_args["tenant"] = as_str(args.get("tenant")).strip()
    if as_str(args.get("idempotency_key")).strip():
        launch_args["idempotency_key"] = as_str(args.get("idempotency_key")).strip()

    out: dict[str, Any] = {
        "action": "plan",
        "goal": goal,
        "workers": workers,
        "verifier": verifier,
        "synthesizer": synthesizer,
        "criteria": criteria,
        "blackboard_keys": blackboard_keys,
        "cli_command": _format_cli(argv),
        "launch_args": launch_args,
        "used_llm": used_llm,
        "model": model_used,
    }
    if llm_parse_fallback:
        out["llm_parse_fallback"] = True
    if llm_error:
        out["llm_error"] = llm_error
    return out


async def _action_launch(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    goal = as_str(args.get("goal")).strip()
    if not goal:
        return {"error": "launch には goal が必須です", "action": "launch"}
    workers, werr = _parse_worker_specs(args.get("workers"))
    if werr:
        return {"error": werr, "action": "launch"}
    verifier = as_str(args.get("verifier")).strip()
    synthesizer = as_str(args.get("synthesizer")).strip()
    if not verifier or not synthesizer:
        return {"error": "launch には verifier と synthesizer のプロファイル指定が必須です", "action": "launch"}
    board = as_str(args.get("board")).strip()
    if board and kro._validate_slug(board) is None:
        return {"error": f"不正な board 名です: {board!r}", "action": "launch"}

    tenant = as_str(args.get("tenant")).strip()
    priority = as_int(args.get("priority"), 0, -100, 100) if args.get("priority") is not None else None
    created_by = as_str(args.get("created_by")).strip()
    idempotency_key = as_str(args.get("idempotency_key")).strip()
    argv = _build_swarm_argv(
        ctx, goal=goal, workers=workers, verifier=verifier, synthesizer=synthesizer,
        board=board, tenant=tenant, priority=priority, created_by=created_by,
        idempotency_key=idempotency_key,
    )
    cli_command = _format_cli(argv)
    if as_flag(args.get("dry_run")):
        return {
            "action": "launch",
            "dry_run": True,
            "launched": False,
            "goal": goal,
            "workers": workers,
            "verifier": verifier,
            "synthesizer": synthesizer,
            "argv": argv,
            "cli_command": cli_command,
        }
    if _is_fenced(ctx):
        return {
            "error": "フェンスされたワーカーまたは委譲子コンテキストからは Swarm を起票できません",
            "action": "launch",
            "fenced": True,
            "cli_command": cli_command,
        }
    if not _launch_enabled(ctx):
        return {
            "error": "Swarm 起票は無効です。FREEAGENT_ALLOW_AGENT=1 または FREEAGENT_ALLOW_SWARM_LAUNCH=1 で有効化してください（事前確認は dry_run=true）",
            "action": "launch",
            "enabled": False,
            "cli_command": cli_command,
        }

    timeout = float(as_int(args.get("timeout"), 60, 5, 300))
    res = await _run_swarm_cli(argv, timeout)
    if res.get("error"):
        return {"error": res["error"], "action": "launch", "elapsed_s": res.get("elapsed_s", 0),
                "cli_command": cli_command}
    if res.get("exit_code") != 0:
        return {
            "error": f"hermes kanban swarm が終了コード {res.get('exit_code')} で失敗しました",
            "action": "launch",
            "exit_code": res.get("exit_code"),
            "stdout": truncate(res.get("stdout", ""), 2000),
            "stderr": truncate(res.get("stderr", ""), 1000),
            "elapsed_s": res.get("elapsed_s", 0),
            "cli_command": cli_command,
        }
    parsed = _extract_json_obj(res.get("stdout", "")) or _extract_json_obj(res.get("stderr", ""))
    if not parsed or not parsed.get("root_id"):
        return {
            "error": "hermes kanban swarm の JSON 出力から root_id を取得できませんでした",
            "action": "launch",
            "stdout": truncate(res.get("stdout", ""), 2000),
            "stderr": truncate(res.get("stderr", ""), 1000),
            "elapsed_s": res.get("elapsed_s", 0),
        }

    root_id = str(parsed["root_id"])
    worker_ids = [str(x) for x in (parsed.get("worker_ids") or []) if x]
    verifier_id = str(parsed.get("verifier_id") or "")
    synthesizer_id = str(parsed.get("synthesizer_id") or "")

    ctx.store.swarm_register_card(root_id, root_id, role="root", assignee=created_by, title=f"Swarm: {truncate(goal, 80)}")
    for wid, spec in zip(worker_ids, workers):
        ctx.store.swarm_register_card(root_id, wid, role="worker", assignee=spec["profile"], title=spec["title"])
    if verifier_id:
        ctx.store.swarm_register_card(root_id, verifier_id, role="verifier", assignee=verifier, title="Verify swarm outputs")
    if synthesizer_id:
        ctx.store.swarm_register_card(root_id, synthesizer_id, role="synthesizer", assignee=synthesizer, title="Synthesize swarm outputs")
    ctx.store.swarm_note_add(
        swarm_id=root_id, card_id=root_id, role="orchestrator", author=created_by or "freeagent_swarm",
        key="launched", kind="note",
        body={"goal": goal, "worker_ids": worker_ids, "verifier_id": verifier_id, "synthesizer_id": synthesizer_id},
    )

    return {
        "action": "launch",
        "dry_run": False,
        "launched": True,
        "swarm_id": root_id,
        "root_id": root_id,
        "worker_ids": worker_ids,
        "verifier_id": verifier_id,
        "synthesizer_id": synthesizer_id,
        "goal": goal,
        "cli_command": cli_command,
        "elapsed_s": res.get("elapsed_s", 0),
        "next_step": (
            f"各ワーカーは freeagent_think(card=<担当ID>, swarm={root_id!r}) と "
            f"freeagent_swarm(action='post', swarm_id={root_id!r}, kind='blackboard'|'handoff') で協調し、"
            f"Verifier は freeagent_swarm(action='verify', swarm_id={root_id!r}) でゲート判定できます"
        ),
    }


async def _action_post(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    sid = _swarm_id(args)
    if not sid:
        return {"error": "post には swarm_id（root_id）が必須です", "action": "post"}
    kind = as_str(args.get("kind"), "note").strip().lower() or "note"
    if kind not in NOTE_KINDS:
        return {"error": f"kind は {', '.join(NOTE_KINDS)} のいずれかです: {kind!r}", "action": "post"}
    raw_role = as_str(args.get("role")).strip().lower()
    if raw_role and raw_role not in ROLES:
        return {"error": f"role は {', '.join(ROLES)} のいずれかです: {raw_role!r}", "action": "post"}
    cid = _card_id(args)
    if raw_role:
        role = raw_role
    else:
        existing_card = ctx.store.swarm_for_card(cid) if cid else None
        if existing_card and existing_card.get("swarm_id") == sid and existing_card.get("role"):
            role = str(existing_card["role"])
        else:
            role = "worker"
    author = as_str(args.get("author")).strip()
    key = as_str(args.get("key")).strip()
    summary = as_str(args.get("summary")).strip()
    reason = as_str(args.get("reason")).strip()
    resolved_blocker = as_str(args.get("resolved_blocker")).strip()

    body: dict[str, Any] = {}
    kanban_comment_body = ""
    evidence_info: dict[str, Any] | None = None

    if kind == "blackboard":
        if not key:
            return {"error": "kind=blackboard では key が必須です", "action": "post"}
        val = args["value"] if "value" in args else summary
        body = {"key": key, "value": val}
        if summary and "value" in args:
            body["summary"] = summary
        kanban_comment_body = kro.format_blackboard_comment(key, val)
    elif kind == "handoff":
        if not summary and "value" not in args:
            return {"error": "kind=handoff では summary（または value）が必須です", "action": "post"}
        if summary:
            sum_text = summary
        else:
            val = args.get("value")
            sum_text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, sort_keys=True)
        body = {"summary": sum_text}
        if isinstance(args.get("evidence"), dict):
            body["evidence"] = args["evidence"]
        if isinstance(args.get("criteria"), list):
            body["criteria"] = args["criteria"]
        if "value" in args:
            body["value"] = args["value"]
        if body.get("evidence") or body.get("criteria"):
            ev_ok, ev_why, ev_n = _check_evidence(body.get("evidence"), body.get("criteria"))
            evidence_info = {"ok": ev_ok, "why": ev_why, "count": ev_n}
            body["evidence_check"] = evidence_info
    elif kind == "blocker":
        msg = reason or summary or as_str(args.get("value")).strip()
        if not msg:
            return {"error": "kind=blocker では reason または summary が必須です", "action": "post"}
        body = {"reason": msg}
    else:
        if not summary and "value" not in args and not reason:
            return {"error": f"kind={kind} では summary または value が必須です", "action": "post"}
        if summary:
            body["summary"] = summary
        if "value" in args:
            body["value"] = args["value"]
        if reason:
            body["reason"] = reason

    if resolved_blocker:
        body["resolved_blocker"] = resolved_blocker

    if cid:
        ctx.store.swarm_register_card(sid, cid, role=raw_role, assignee=author)
    note = ctx.store.swarm_note_add(
        swarm_id=sid, card_id=cid, role=role, author=author, key=key, kind=kind, body=body,
    )
    out: dict[str, Any] = {
        "action": "post",
        "swarm_id": sid,
        "note": note,
    }
    if kind == "blackboard":
        bb = ctx.store.swarm_blackboard(sid)
        out["kanban_comment_body"] = kanban_comment_body
        out["blackboard_conflicts"] = [c for c in bb["conflicts"] if not c.get("resolved")]
        out["sync_hint"] = f"Hermes 側の root カードと同期するには kanban_comment(task_id={sid!r}, body=kanban_comment_body) を呼んでください"
    if evidence_info is not None:
        out["evidence_check"] = evidence_info
    return out


async def _action_context(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    sid = _swarm_id(args)
    if not sid:
        return {"error": "context には swarm_id（root_id）が必須です", "action": "context"}
    limit = as_int(args.get("limit"), 50, 1, 500)
    include_thoughts = True if args.get("include_thoughts") is None else as_flag(args.get("include_thoughts"))

    kanban_snap = _read_kanban_safe(ctx, sid, args)
    registered = ctx.store.swarm_cards(sid)
    state_bb = ctx.store.swarm_blackboard(sid)
    merged_bb = _merge_blackboards(kanban_snap if kanban_snap.get("found") else {}, state_bb)
    notes = ctx.store.swarm_notes(sid, limit=limit)
    all_notes = ctx.store.swarm_notes(sid, limit=1000) if limit < 1000 else notes
    by_kind: dict[str, list[dict[str, Any]]] = {
        "handoffs": [], "findings": [], "decisions": [], "blockers": [], "gates": [], "notes": [],
    }
    kind_map = {
        "handoff": "handoffs", "finding": "findings", "decision": "decisions",
        "blocker": "blockers", "gate": "gates", "note": "notes",
    }
    for n in notes:
        bucket = kind_map.get(str(n.get("kind") or ""))
        if bucket:
            by_kind[bucket].append(n)
    all_handoffs = [n for n in all_notes if n.get("kind") == "handoff"]

    k_cards: list[str] = []
    if kanban_snap.get("found"):
        topo = kanban_snap.get("topology") or {}
        k_cards = [*topo.get("worker_ids", []), topo.get("verifier_id", ""), topo.get("synthesizer_id", ""), sid]
    thoughts = _collect_thought_summaries(ctx, k_cards, registered) if include_thoughts else []

    return {
        "action": "context",
        "swarm_id": sid,
        "goal": kanban_snap.get("goal") if kanban_snap.get("found") else "",
        "stage": kanban_snap.get("stage") if kanban_snap.get("found") else "state_only",
        "kanban": kanban_snap,
        "registered_cards": registered,
        "blackboard": merged_bb,
        "handoffs": all_handoffs,
        "findings": by_kind["findings"],
        "decisions": by_kind["decisions"],
        "open_blockers": _open_blockers(all_notes),
        "gates": by_kind["gates"],
        "notes": by_kind["notes"],
        "thoughts": thoughts,
        "traces": _trace_summary(ctx, sid),
    }


async def _action_list(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    limit = as_int(args.get("limit"), 20, 1, 100)
    by_id: dict[str, dict[str, Any]] = {}
    kanban_info: dict[str, Any] = {"available": False}
    path, err = kro.resolve_kanban_db(
        ctx.env, db_path=as_str(args.get("db_path")), board=as_str(args.get("board")),
    )
    if not err and path is not None:
        try:
            k_rows = kro.list_swarms(path, limit=limit)
            kanban_info = {"available": True, "db_path": str(path.resolve()), "count": len(k_rows)}
            for r in k_rows:
                by_id[r["swarm_id"]] = dict(r)
        except FileNotFoundError as exc:
            kanban_info = {"available": False, "db_path": str(path), "reason": str(exc)}
        except Exception as exc:  # noqa: BLE001
            kanban_info = {"available": False, "db_path": str(path), "reason": f"{type(exc).__name__}: {exc}"}
    elif err:
        kanban_info = {"available": False, "reason": err}

    for s in ctx.store.swarm_list(limit=limit):
        sid = s["swarm_id"]
        if sid in by_id:
            by_id[sid]["state_cards"] = s["cards"]
            by_id[sid]["state_notes"] = s["notes"]
            by_id[sid]["last_state_updated"] = s["last_updated"]
            by_id[sid]["source"] = "both"
        else:
            by_id[sid] = {
                "swarm_id": sid,
                "title": "",
                "goal": "",
                "stage": "state_only",
                "state_cards": s["cards"],
                "state_notes": s["notes"],
                "last_state_updated": s["last_updated"],
                "source": "state",
            }
    items = sorted(
        by_id.values(),
        key=lambda r: float(r.get("last_state_updated") or r.get("created_at") or 0.0),
        reverse=True,
    )[:limit]
    return {"action": "list", "count": len(items), "swarms": items, "kanban": kanban_info}


async def _action_status(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    sid = _swarm_id(args)
    if not sid:
        return await _action_list(args, ctx)
    kanban_snap = _read_kanban_safe(ctx, sid, args)
    registered = ctx.store.swarm_cards(sid)
    notes = ctx.store.swarm_notes(sid, limit=500)
    state_bb = ctx.store.swarm_blackboard(sid)
    merged_bb = _merge_blackboards(kanban_snap if kanban_snap.get("found") else {}, state_bb)
    blockers = _open_blockers(notes)
    handoffs = [n for n in notes if n.get("kind") == "handoff"]
    gates = [n for n in notes if n.get("kind") == "gate"]
    latest_gate = gates[-1]["body"] if gates else None

    if kanban_snap.get("found"):
        stage = kanban_snap["stage"]
        progress = kanban_snap["progress"]
        workers_brief = [
            {
                "id": w["id"], "title": w["title"], "assignee": w["assignee"], "status": w["status"],
                "outcome": (w.get("latest_run") or {}).get("outcome") or "",
            }
            for w in kanban_snap.get("workers") or []
        ]
        verifier_status = (kanban_snap.get("verifier") or {}).get("status") or ""
        synthesizer_status = (kanban_snap.get("synthesizer") or {}).get("status") or ""
    else:
        worker_cards = [c for c in registered if c.get("role") == "worker"]
        worker_id_set = {str(c["card_id"]) for c in worker_cards}
        handoff_cards = {
            str(h.get("card_id")) for h in handoffs
            if h.get("card_id") and (not worker_id_set or str(h.get("card_id")) in worker_id_set)
        }
        stage = (
            "blocked" if blockers
            else ("verified" if isinstance(latest_gate, dict) and latest_gate.get("gate") == "pass" and latest_gate.get("authorized", True)
                  else ("verifying" if worker_cards and all(c["card_id"] in handoff_cards for c in worker_cards)
                        else "state_only"))
        )
        progress = {"workers_done": len(handoff_cards), "workers_total": len(worker_cards), "counts": {}}
        workers_brief = [
            {"id": c["card_id"], "title": c["title"], "assignee": c["assignee"],
             "status": "handoff" if c["card_id"] in handoff_cards else "registered", "outcome": ""}
            for c in worker_cards
        ]
        verifier_status = ""
        synthesizer_status = ""

    return {
        "action": "status",
        "swarm_id": sid,
        "goal": kanban_snap.get("goal") if kanban_snap.get("found") else "",
        "stage": stage,
        "progress": progress,
        "workers": workers_brief,
        "verifier_status": verifier_status,
        "synthesizer_status": synthesizer_status,
        "handoffs_count": len(handoffs),
        "open_blockers": blockers,
        "unresolved_conflicts": merged_bb["unresolved_conflicts"],
        "unsynced_blackboard_keys": merged_bb["unsynced_keys"],
        "latest_gate": latest_gate,
        "traces": _trace_summary(ctx, sid),
        "kanban_available": bool(kanban_snap.get("available")),
        "kanban_found": bool(kanban_snap.get("found")),
    }


async def _action_verify(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    sid = _swarm_id(args)
    if not sid:
        return {"error": "verify には swarm_id（root_id）が必須です", "action": "verify"}

    require_evidence = True if args.get("require_evidence") is None else as_flag(args.get("require_evidence"))
    fail_on_conflicts = True if args.get("fail_on_conflicts") is None else as_flag(args.get("fail_on_conflicts"))
    record = True if args.get("record") is None else as_flag(args.get("record"))
    required_keys = as_str_list(args.get("required_keys"))
    criteria = as_str_list(args.get("criteria"))

    kanban_snap = _read_kanban_safe(ctx, sid, args)
    registered = ctx.store.swarm_cards(sid)
    notes = ctx.store.swarm_notes(sid, limit=1000)
    state_bb = ctx.store.swarm_blackboard(sid)
    merged_bb = _merge_blackboards(kanban_snap if kanban_snap.get("found") else {}, state_bb)
    blockers = _open_blockers(notes)

    # 最新 handoff をカード別に整理
    handoff_by_card: dict[str, dict[str, Any]] = {}
    for n in notes:
        if n.get("kind") == "handoff" and n.get("card_id"):
            handoff_by_card[str(n["card_id"])] = n
    kanban_workers: dict[str, dict[str, Any]] = {}
    if kanban_snap.get("found"):
        for w in kanban_snap.get("workers") or []:
            kanban_workers[str(w["id"])] = w

    # 既知の Verifier / Worker 集合を解決し、呼び出し元権限と縮小禁止を強制する
    known_verifiers: set[str] = set()
    if kanban_snap.get("found"):
        vid = as_str((kanban_snap.get("topology") or {}).get("verifier_id")).strip()
        if vid:
            known_verifiers.add(vid)
    for c in registered:
        if c.get("role") == "verifier" and c.get("card_id"):
            known_verifiers.add(str(c["card_id"]))

    known_workers = list(dict.fromkeys([
        *kanban_workers.keys(),
        *(str(c["card_id"]) for c in registered if c.get("role") == "worker" and c.get("card_id")),
    ]))
    caller_card = _card_id(args) or as_str(ctx.env.get("HERMES_KANBAN_TASK")).strip()
    caller_role = as_str(args.get("role")).strip().lower()
    if known_verifiers:
        caller_authorized = bool(caller_card and caller_card in known_verifiers)
    else:
        caller_authorized = (
            (not caller_card or caller_card not in known_workers)
            and caller_role in ("", "verifier", "orchestrator")
        )
    gate_warning = ""
    if not caller_authorized:
        require_evidence = True
        record = False
        gate_warning = (
            f"Verifier 以外の呼び出し（card={caller_card or '(未指定)'}）のためゲート記録をスキップしました"
            "（Verifier の card を指定して実行してください）"
        )

    explicit_expected = as_str_list(args.get("expected_workers"))
    base_workers = known_workers or list(handoff_by_card.keys())
    expected = list(dict.fromkeys([*base_workers, *explicit_expected]))

    issues: list[dict[str, Any]] = []
    worker_checks: list[dict[str, Any]] = []
    if not expected:
        issues.append({"kind": "no_workers", "detail": "検査対象のワーカーが見つかりません（expected_workers または kanban.db / post が必要）"})

    for wid in expected:
        kw = kanban_workers.get(wid)
        hn = handoff_by_card.get(wid)
        hbody = hn["body"] if isinstance(hn, dict) and isinstance(hn.get("body"), dict) else {}
        krun = (kw or {}).get("latest_run") if isinstance(kw, dict) else None
        kmeta = (krun or {}).get("metadata") if isinstance(krun, dict) else {}
        kstatus = str((kw or {}).get("status") or "")

        completed = (kstatus == "done") if kw is not None else (hn is not None)
        summary = as_str(hbody.get("summary")) or as_str((krun or {}).get("summary"))
        row: dict[str, Any] = {
            "card_id": wid,
            "kanban_status": kstatus,
            "has_handoff": hn is not None,
            "completed": completed,
            "summary": truncate(summary, 300),
            "evidence_ok": None,
            "evidence_why": "",
        }
        if not completed:
            issues.append({"kind": "worker_incomplete", "card_id": wid,
                           "detail": f"ワーカー {wid} が未完了です（status={kstatus or 'missing'}）"})
        elif require_evidence:
            ev = hbody.get("evidence") or (kmeta.get("evidence") if isinstance(kmeta, dict) else None)
            crit = hbody.get("criteria") or (kmeta.get("criteria") if isinstance(kmeta, dict) else None)
            ev_ok, ev_why, ev_n = _check_evidence(ev, crit)
            row["evidence_ok"] = ev_ok
            row["evidence_why"] = ev_why
            row["evidence_count"] = ev_n
            if not ev_ok:
                issues.append({"kind": "evidence_unmet", "card_id": wid,
                               "detail": f"ワーカー {wid}: {ev_why}"})
        worker_checks.append(row)

    for b in blockers:
        issues.append({"kind": "open_blocker", "card_id": b.get("card_id") or "",
                       "detail": f"未解決ブロッカー #{b['id']}: {truncate(b.get('reason', ''), 160)}"})

    missing_keys = [k for k in required_keys if k not in merged_bb["values"]]
    for mk in missing_keys:
        issues.append({"kind": "missing_blackboard_key", "key": mk,
                       "detail": f"必須ブラックボードキーが欠落しています: {mk}"})

    if fail_on_conflicts:
        for c in merged_bb["unresolved_conflicts"]:
            issues.append({"kind": "blackboard_conflict", "key": c["key"],
                           "detail": f"ブラックボードキー {c['key']!r} に異なるワーカーからの競合値があります（未解決）"})

    llm_review: dict[str, Any] | None = None
    if as_flag(args.get("review_with_llm")):
        models, merr = await resolve_models(ctx, args, default_size=2, max_size=4)
        if not models:
            llm_review = {
                "verdict": "inconclusive",
                "error": merr or "利用可能なモデルがありません",
                "participants": {"requested": 0, "answered": 0},
            }
            issues.append({
                "kind": "llm_review_unavailable",
                "detail": f"サブモデル査読を実行できませんでした: {merr or '利用可能なモデルがありません'}",
            })
        else:
            goal_text = as_str(args.get("goal")) or (kanban_snap.get("goal") if kanban_snap.get("found") else sid)
            crit_text = "\n".join(f"- {c}" for c in criteria) or "（明示なし）"
            bb_text = truncate(json.dumps(merged_bb["values"], ensure_ascii=False, sort_keys=True), 1500)
            w_text = "\n".join(
                f"- {w['card_id']} (done={w['completed']}, evidence={w['evidence_ok']}): {w['summary']}"
                for w in worker_checks
            ) or "（なし）"
            prompt = _VERIFY_PROMPT.format(goal=goal_text, criteria=crit_text, blackboard=bb_text, workers=w_text)
            max_tok = as_int(args.get("max_tokens"), 500, 64, 2000)
            rows = await run_parallel(
                models,
                lambda m: call_model(ctx, m, prompt, max_tokens=max_tok, kind="swarm"),
                max_workers=min(len(models), 4), deadline=call_deadline(),
            )
            votes = []
            counts = {"pass": 0, "fail": 0, "inconclusive": 0}
            for m, r in zip(models, rows):
                if r.get("ok"):
                    v = _parse_gate_verdict(r["text"])
                    counts[v] += 1
                    votes.append({"model": r.get("served_by") or m, "verdict": v,
                                  "text": truncate(r["text"], 600), "error": ""})
                else:
                    votes.append({"model": m, "verdict": "", "text": "", "error": r.get("error", "")})
            answered = sum(1 for v in votes if v["verdict"])
            if counts["fail"] > 0 and counts["fail"] >= counts["pass"]:
                lv = "fail"
            elif counts["pass"] > counts["fail"] and counts["pass"] >= counts["inconclusive"] and answered > 0:
                lv = "pass"
            else:
                lv = "inconclusive"
            llm_review = {
                "verdict": lv,
                "counts": counts,
                "participants": {"requested": len(models), "answered": answered},
                "votes": votes,
            }
            if lv == "fail":
                issues.append({"kind": "llm_review_fail", "detail": "サブモデル査読が fail を返しました（llm_review.votes を確認）"})
            elif lv != "pass":
                issues.append({
                    "kind": "llm_review_inconclusive",
                    "detail": f"サブモデル査読が pass に達しませんでした（verdict={lv}, answered={answered}/{len(models)}）",
                })

    passed = len(issues) == 0
    gate = "pass" if passed else "fail"
    gate_metadata = {
        "gate": gate,
        "swarm_id": sid,
        "workers_checked": len(worker_checks),
        "issues_count": len(issues),
        "require_evidence": require_evidence,
    }
    block_reason = ""
    if not passed:
        lines = [f"Swarm gate failed ({len(issues)} issue(s)):"]
        for idx, it in enumerate(issues[:10], start=1):
            lines.append(f"{idx}. [{it['kind']}] {it['detail']}")
        block_reason = "\n".join(lines)

    recorded = False
    if record and caller_authorized:
        ctx.store.swarm_note_add(
            swarm_id=sid,
            card_id=caller_card,
            role="verifier",
            author=as_str(args.get("author")) or "verifier",
            key="gate",
            kind="gate",
            body={
                "gate": gate,
                "authorized": True,
                "verifier_card": caller_card,
                "workers_checked": len(worker_checks),
                "issues": issues,
                "llm_verdict": (llm_review or {}).get("verdict") if isinstance(llm_review, dict) else None,
            },
        )
        recorded = True

    out: dict[str, Any] = {
        "action": "verify",
        "swarm_id": sid,
        "gate": gate,
        "passed": passed,
        "caller_authorized": caller_authorized,
        "recorded": recorded,
        "workers_checked": worker_checks,
        "missing_keys": missing_keys,
        "unresolved_conflicts": merged_bb["unresolved_conflicts"],
        "open_blockers": blockers,
        "issues": issues,
        "gate_metadata": gate_metadata,
        "block_reason": block_reason,
        "next_step": (
            "kanban_complete(summary=..., metadata=gate_metadata) でゲート通過を記録してください"
            if passed
            else "kanban_block(reason=block_reason) で不足作業を明示して停止してください"
        ),
    }
    if gate_warning:
        out["gate_warning"] = gate_warning
    if llm_review is not None:
        out["llm_review"] = llm_review
    return out


async def _action_synthesize(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    sid = _swarm_id(args)
    if not sid:
        return {"error": "synthesize には swarm_id（root_id）が必須です", "action": "synthesize"}
    allow_unverified = as_flag(args.get("allow_unverified"))

    kanban_snap = _read_kanban_safe(ctx, sid, args)
    registered = ctx.store.swarm_cards(sid)
    notes = ctx.store.swarm_notes(sid, limit=1000)
    state_bb = ctx.store.swarm_blackboard(sid)
    merged_bb = _merge_blackboards(kanban_snap if kanban_snap.get("found") else {}, state_bb)
    blockers = _open_blockers(notes)

    known_verifiers: set[str] = set()
    if kanban_snap.get("found"):
        vid = as_str((kanban_snap.get("topology") or {}).get("verifier_id")).strip()
        if vid:
            known_verifiers.add(vid)
    for c in registered:
        if c.get("role") == "verifier" and c.get("card_id"):
            known_verifiers.add(str(c["card_id"]))

    gate_passed = False
    gate_source = "none"
    if kanban_snap.get("found"):
        ver = kanban_snap.get("verifier") or {}
        vrun = ver.get("latest_run") or {}
        vmeta = vrun.get("metadata") if isinstance(vrun.get("metadata"), dict) else {}
        if ver.get("status") == "done" and str(vmeta.get("gate") or "").lower() == "pass":
            gate_passed = True
            gate_source = "kanban_verifier"
    trusted_gates = [
        n for n in notes
        if n.get("kind") == "gate"
        and (n.get("body") or {}).get("authorized", True) is not False
        and (not known_verifiers or str(n.get("card_id") or "") in known_verifiers)
    ]
    if not gate_passed and trusted_gates:
        last_g = trusted_gates[-1].get("body") or {}
        if str(last_g.get("gate") or "").lower() == "pass":
            gate_passed = True
            gate_source = "state_gate"

    handoff_by_card: dict[str, dict[str, Any]] = {}
    for n in notes:
        if n.get("kind") == "handoff" and n.get("card_id"):
            handoff_by_card[str(n["card_id"])] = n

    k_workers = {str(w["id"]): w for w in (kanban_snap.get("workers") or [])} if kanban_snap.get("found") else {}
    all_wids = list(dict.fromkeys([
        *k_workers.keys(),
        *[str(c["card_id"]) for c in registered if c.get("role") == "worker"],
        *handoff_by_card.keys(),
    ]))
    thoughts = {t["card_id"]: t for t in _collect_thought_summaries(ctx, all_wids, registered)}

    worker_outputs: list[dict[str, Any]] = []
    for wid in all_wids:
        kw = k_workers.get(wid) or {}
        krun = kw.get("latest_run") or {}
        hn = handoff_by_card.get(wid)
        hbody = hn["body"] if isinstance(hn, dict) and isinstance(hn.get("body"), dict) else {}
        th = thoughts.get(wid)
        worker_outputs.append({
            "card_id": wid,
            "title": kw.get("title") or "",
            "assignee": kw.get("assignee") or (hn.get("author") if hn else ""),
            "status": kw.get("status") or ("handoff" if hn else "unknown"),
            "summary": as_str(hbody.get("summary")) or as_str(krun.get("summary")),
            "metadata": krun.get("metadata") if isinstance(krun.get("metadata"), dict) else {},
            "thought_conclusions": (th or {}).get("conclusions") or [],
            "thought_latest": (th or {}).get("latest_step") or "",
        })

    goal = as_str(args.get("goal")) or (kanban_snap.get("goal") if kanban_snap.get("found") else "")
    findings = [n["body"] for n in notes if n.get("kind") == "finding"]
    decisions = [n["body"] for n in notes if n.get("kind") == "decision"]

    out: dict[str, Any] = {
        "action": "synthesize",
        "swarm_id": sid,
        "goal": goal,
        "gate_passed": gate_passed,
        "gate_source": gate_source,
        "blackboard": merged_bb["values"],
        "unresolved_conflicts": merged_bb["unresolved_conflicts"],
        "open_blockers": blockers,
        "worker_outputs": worker_outputs,
        "findings": findings,
        "decisions": decisions,
    }
    if not gate_passed:
        out["warning"] = "Verifier ゲートの pass が確認できていません。先に freeagent_swarm(action='verify') を通すか、意図的なら allow_unverified=true を指定してください"

    if as_flag(args.get("use_llm")):
        if not gate_passed and not allow_unverified:
            out["blocked_by_gate"] = True
            return out
        models, merr = await resolve_models(ctx, args, default_size=1, max_size=2)
        if not models:
            out["draft_error"] = merr or "利用可能なモデルがありません"
        else:
            bb_text = truncate(json.dumps(merged_bb["values"], ensure_ascii=False, sort_keys=True), 1800)
            w_text = "\n\n".join(
                f"### {w['card_id']} ({w['title'] or w['assignee']})\n{w['summary'] or w['thought_latest']}"
                for w in worker_outputs
            ) or "（なし）"
            prompt = _SYNTH_PROMPT.format(goal=goal or sid, blackboard=bb_text, workers=truncate(w_text, 6000))
            res = await call_model(
                ctx, models[0], prompt,
                max_tokens=as_int(args.get("max_tokens"), 1200, 128, 4000),
                kind="swarm",
            )
            if res.get("ok"):
                out["draft"] = res["text"]
                out["draft_model"] = str(res.get("served_by") or models[0])
            else:
                out["draft_error"] = str(res.get("error") or "統合下書きの生成に失敗しました")
    return out


# ---- ツール定義 ---------------------------------------------------------

_DESC = (
    "Hermes Kanban Swarm v1 の協調・検証・起動・観測ツール。"
    "action: plan（構成案）/ launch（opt-in で hermes kanban swarm 起票・dry_run可）/ "
    "post（衝突なし共有ブラックボード・handoff・blocker 記録）/ context（全ワーカー台帳・ノート・kanban.db ro の横断取得）/ "
    "status / list / verify（決定論の Verifier ゲート判定＋任意 LLM 査読）/ synthesize（統合バンドル＋任意下書き）。"
    "kanban.db は常に read-only のみ。"
)

_SCHEMA = schema({
    "action": S("plan / launch / post / context / status（既定）/ list / verify / synthesize"),
    "swarm_id": S("Swarm の root カード ID（別名 swarm / root_id）"),
    "card": S("呼び出し元の KANBAN カード ID（post / verify の記録や traces 相関に使用）"),
    "role": S("post 時の役割: root / orchestrator / worker（既定）/ verifier / synthesizer"),
    "author": S("post / verify 時の記入者（プロファイル名など）"),
    "kind": S("post の種別: blackboard / finding / handoff / decision / blocker / note（既定）/ gate"),
    "key": S("post(blackboard) のキー名"),
    "value": {"description": "post の値（任意の JSON 値）"},
    "summary": S("post(handoff/finding 等) の要約"),
    "reason": S("post(blocker) の理由"),
    "resolved_blocker": S("解消した blocker の ID または key"),
    "evidence": {"type": "object", "description": "post(handoff) の検証証拠 {commands:[{cmd,result}]}"},
    "criteria": {"description": "合格条件の文字列配列（plan / verify）または検査行配列（post handoff）"},
    "goal": S("plan / launch / synthesize の目標"),
    "workers": {"type": "array", "description": "plan / launch の並列ワーカー定義（'profile:title[:skills]' または {profile,title,skills}）"},
    "profiles": A("plan の候補プロファイル一覧"),
    "verifier": S("launch / plan の Verifier プロファイル"),
    "synthesizer": S("launch / plan の Synthesizer プロファイル"),
    "tenant": S("launch の tenant"),
    "priority": I("launch の priority"),
    "created_by": S("launch の created_by"),
    "idempotency_key": S("launch の冪等キー"),
    "dry_run": B("launch で実行せず CLI コマンド案だけ確認する"),
    "board": S("対象の Kanban ボード slug（既定は現在のボード）"),
    "db_path": S("kanban.db の明示パス（read-only 参照用）"),
    "expected_workers": A("verify で完了を求めるワーカーカード ID 一覧（省略時は自動解決）"),
    "required_keys": A("verify で必須とするブラックボードキー一覧"),
    "require_evidence": B("verify で各ワーカーの検証証拠を必須にする（既定 true）"),
    "fail_on_conflicts": B("verify で未解決ブラックボード競合を fail にする（既定 true）"),
    "review_with_llm": B("verify でサブモデルによる矛盾・見落とし査読を追加する（既定 false）"),
    "use_llm": B("plan / synthesize でサブモデルを使う（既定 false）"),
    "allow_unverified": B("synthesize(use_llm=true) でゲート未通過でも下書き生成を許可する（既定 false）"),
    "include_thoughts": B("context に各ワーカーの freeagent_think 台帳要約を含める（既定 true）"),
    "record": B("verify の判定結果を state.db の gate ノートに残す（既定 true）"),
    "limit": I("list / context の件数上限"),
    "timeout": I("launch の CLI タイムアウト秒（既定 60・5〜300）"),
    "models": A("LLM 使用時の明示モデル（provider/model）"),
    "size": I("review_with_llm の査読モデル数（既定 2・最大 4）"),
    "prefer": A("優先するモデル"),
    "exclude": A("除外するモデル"),
    "max_tokens": I("LLM 応答の上限トークン"),
}, required=[])


async def tool_swarm(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    action = (as_str(args.get("action"), "status").strip().lower() or "status")
    dispatch = {
        "plan": _action_plan,
        "launch": _action_launch,
        "post": _action_post,
        "context": _action_context,
        "status": _action_status,
        "list": _action_list,
        "verify": _action_verify,
        "synthesize": _action_synthesize,
    }
    fn = dispatch.get(action)
    if fn is None:
        return {"error": f"action は {', '.join(ACTIONS)} のいずれかです: {action!r}"}
    return await fn(args, ctx)


TOOL = Tool("freeagent_swarm", _DESC, _SCHEMA, tool_swarm)
