"""freeagent_admit: 受付の裁定（決定論・モデル呼び出し 0 回）と、完了報告の証拠検査。

- action=evaluate: triggers を裁定し、認可（Mandate）を返す。同じ (source, thread, trigger_id) は replay。
- action=report:  実行役の報告に証拠があるかを形だけで検査する。
- action=list_recent: 記録の読み戻し（新しい順）。
既定は observe（推測候補は would_accept として記録だけ）。
"""
from __future__ import annotations

import hashlib
import time
from typing import Any

from ..core.ctx import Ctx
from ..core.util import as_flag, as_int, as_str, truncate
from .base import A, B, I, S, Tool, schema

MODES = ("off", "observe", "auto")
REPORT_KINDS = ("progress", "waiting", "ready", "blocked", "failed", "dropped")
MAX_TRIGGERS = 16
DEFAULT_POLICY: dict[str, Any] = {"accept_mode": "observe", "sources": {}, "rules": []}


def _flag_on(env: dict[str, str], name: str) -> bool:
    return str(env.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def admit_policy(ctx: Ctx) -> dict[str, Any]:
    """kv('admit','policy') と env FREEAGENT_ADMIT_MODE からポリシーを組み立てる。版は内容の sha1。"""
    policy = {"accept_mode": "observe", "sources": {}, "rules": []}
    stored = ctx.store.kv_get("admit", "policy")
    if isinstance(stored, dict):
        for key in ("accept_mode", "sources", "rules"):
            if key in stored:
                policy[key] = stored[key]
    env_mode = str(ctx.env.get("FREEAGENT_ADMIT_MODE", "")).strip().lower()
    if env_mode in MODES:
        policy["accept_mode"] = env_mode
    mode = as_str(policy.get("accept_mode"), "observe").strip().lower()
    policy["accept_mode"] = mode if mode in MODES else "observe"
    if not isinstance(policy.get("sources"), dict):
        policy["sources"] = {}
    if not isinstance(policy.get("rules"), list):
        policy["rules"] = []
    canonical = "\x1f".join([
        policy["accept_mode"],
        "|".join(sorted(policy["sources"])),
        "|".join(sorted(str(r.get("id")) for r in policy["rules"] if isinstance(r, dict))),
    ])
    policy["version"] = "p" + hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:8]
    return policy


def admit_gate(policy: dict[str, Any], trig: dict[str, Any]) -> dict[str, str]:
    """1 件の Trigger を裁定する（決定論）。"""
    source = as_str(trig.get("source")).strip()
    actor = as_str(trig.get("actor")).strip()
    kind = as_str(trig.get("kind"), "mention").strip().lower()
    scope = as_str(trig.get("scope"), "default").strip()
    is_bot = as_flag(trig.get("is_bot"))
    ticket = as_str(trig.get("ticket")).strip()
    scope_all = as_flag(trig.get("scope_all"))
    addressed = kind in ("mention", "direct", "dm", "addressed")

    src = (policy.get("sources") or {}).get(source) or {}
    allow = {as_str(x).strip() for x in (src.get("allow") or []) if as_str(x).strip()}
    bots = {as_str(x).strip() for x in (src.get("bots") or []) if as_str(x).strip()}
    table = src.get("admission") or {}
    row = table.get(scope) if isinstance(table.get(scope), dict) else {}
    cells = {
        "listed_silent": as_str(row.get("listed_silent"), "inferred").strip().lower(),
        "unlisted_addressed": as_str(row.get("unlisted_addressed"), "ignore").strip().lower(),
        "unlisted_silent": as_str(row.get("unlisted_silent"), "ignore").strip().lower(),
    }

    if is_bot:
        if actor in bots and (addressed or scope_all):
            return {"strength": "inferred", "basis": "bot_list"}
        return {"strength": "not_admitted", "basis": "bot_not_listed"}
    if addressed and actor in allow:
        return {"strength": "explicit", "basis": "listed+addressed"}
    if ticket:
        if addressed and cells["unlisted_addressed"] == "explicit":
            return {"strength": "explicit", "basis": "table_unlisted_explicit"}
        if actor in allow:
            return {"strength": "explicit", "basis": "followup+listed"}
        return {"strength": "inferred", "basis": "followup+unlisted"}
    if addressed:
        cell = cells["unlisted_addressed"]
    elif actor in allow:
        cell = cells["listed_silent"]
    else:
        cell = cells["unlisted_silent"]
    if cell == "explicit":
        return {"strength": "explicit", "basis": "table_explicit"}
    if cell == "inferred":
        return {"strength": "inferred", "basis": "table_inferred"}
    return {"strength": "not_admitted", "basis": "table_ignore"}


def admit_disposition(strength: str, mode: str) -> tuple[str, str]:
    if strength == "explicit":
        return "accept", "explicit"
    if strength == "inferred":
        if mode == "off":
            return "ignored", "mode_off"
        if mode == "observe":
            return "would_accept", "observe"
        return "accept", "auto"
    return "ignored", "not_admitted"


def admit_mandate(policy: dict[str, Any], trig: dict[str, Any], strength: str) -> dict[str, Any]:
    rules = [as_str(r.get("id")) for r in (policy.get("rules") or []) if isinstance(r, dict) and r.get("enabled")]
    assumptions = [{"question": truncate(as_str(a.get("question")), 200), "default": truncate(as_str(a.get("default")), 120)}
                   for a in (trig.get("assumptions") or []) if isinstance(a, dict)]
    return {"policy_version": policy["version"], "strength": strength, "rules": [r for r in rules if r],
            "source": as_str(trig.get("source")), "actor": as_str(trig.get("actor")),
            "scope": as_str(trig.get("scope"), "default"), "card": as_str(trig.get("card")),
            "assumptions": assumptions}


def _report(args: dict[str, Any]) -> dict[str, Any]:
    report = args.get("report")
    if not isinstance(report, dict):
        report = {"kind": args.get("kind"), "reason": args.get("reason"), "ticket": args.get("ticket"),
                  "evidence": args.get("evidence")}
    kind = as_str(report.get("kind")).strip().lower()
    reason = as_str(report.get("reason")).strip()
    evidence = report.get("evidence") if isinstance(report.get("evidence"), dict) else {}
    commands = [c for c in (evidence.get("commands") or []) if isinstance(c, dict)]
    commands = [c for c in commands if as_str(c.get("cmd")).strip()]
    all_pass = bool(commands) and all(
        as_str(c.get("result")).strip().lower() in ("pass", "ok", "success", "成功") for c in commands)

    def out(accepted: bool, why: str, ask: str = "") -> dict[str, Any]:
        data: dict[str, Any] = {"action": "report", "accepted": accepted, "kind": kind or None, "why": why,
                                "evidence_commands": len(commands), "ticket": as_str(report.get("ticket"))}
        if not accepted:
            data["ask"] = ask
            data["next_action"] = {"kind": "report_rejected", "advice": ask, "fallback_tools": ["freeagent_consult"]}
        return data

    if kind not in REPORT_KINDS:
        return out(False, "unknown_kind", f"kind を {', '.join(REPORT_KINDS)} から選んでください")
    if kind == "ready":
        if not commands:
            return out(False, "no_evidence",
                       "実行した検証コマンドと結果を evidence.commands に入れてください（確かめていないなら waiting で報告してください）")
        if not all_pass:
            return out(False, "evidence_failed", "失敗した検証があります。failed で報告するか、直してから ready にしてください")
        return out(True, "ready_with_evidence")
    if kind in ("blocked", "failed", "dropped"):
        if not reason:
            return out(False, "no_reason", "何が止めたか（または何も無かった理由）を reason に書いてください")
        return out(True, f"{kind}_with_reason")
    return out(True, kind)


def _recent(args: dict[str, Any], policy: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    limit = as_int(args.get("limit"), 20, 1, 200)
    only = as_str(args.get("disposition")).strip().lower()
    rows = ctx.store.admission_recent(limit=limit, disposition=only)
    return {"action": "list_recent", "policy_version": policy["version"], "accept_mode": policy["accept_mode"],
            "count": len(rows), "decisions": rows,
            "note": "observe では「受け入れるはずだった」判断が would_accept として残ります"}


_DESC = (
    "決定論の受付ゲート（モデル呼び出し 0 回）。action=evaluate は外部から来た出来事を誰が・どの強度で頼めるか裁定し、"
    "認可（Mandate）を返す。既定は observe（推測候補は would_accept で記録だけ）。同じ source/thread/trigger_id は replay。"
    "action=report は完了報告に検証コマンドの証拠があるかを検査する。action=list_recent は記録の読み戻し。"
)
_SCHEMA = schema({
    "action": S("evaluate（裁定・既定）/ report（報告の検査）/ list_recent（記録の読み戻し）"),
    "triggers": {"type": "array", "description": "裁定する出来事（最大 16 件）。各要素: source / thread / trigger_id（必須）/ "
                                               "actor / kind（mention・direct・comment・ci）/ scope / is_bot / ticket / card",
                 "items": {"type": "object"}},
    "report": {"type": "object", "description": "action=report のときの報告 {kind, evidence:{commands:[{cmd,result}]}, reason, ticket}"},
    "disposition": S("list_recent の絞り込み（accept / would_accept / ignored）"),
    "limit": I("list_recent の件数（既定 20・最大 200）"),
    "kind": S("report の別名"),
    "reason": S("report の別名"),
    "evidence": {"type": "object", "description": "report の別名"},
    "ticket": S("report の別名"),
}, required=[])


async def tool_admit(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    action = (as_str(args.get("action"), "evaluate").strip().lower() or "evaluate")
    policy = admit_policy(ctx)
    if action == "report":
        return _report(args)
    if action in ("list_recent", "recent", "list"):
        return _recent(args, policy, ctx)
    if action != "evaluate":
        return {"error": f"action は evaluate / report / list_recent のいずれかです（{action}）",
                "policy_version": policy["version"]}

    raw = args.get("triggers")
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        return {"error": "triggers は配列（または 1 個のオブジェクト）で必須です", "policy_version": policy["version"]}
    if len(raw) > MAX_TRIGGERS:
        return {"error": f"triggers が多すぎます（{len(raw)} > {MAX_TRIGGERS}）。分割して呼んでください",
                "policy_version": policy["version"]}

    decisions: list[dict[str, Any]] = []
    counts = {"accept": 0, "would_accept": 0, "ignored": 0, "replayed": 0, "errors": 0}
    needs: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            counts["errors"] += 1
            decisions.append({"error": "trigger はオブジェクトである必要があります"})
            continue
        trigger_id = as_str(item.get("trigger_id")).strip()
        source = as_str(item.get("source")).strip()
        if not trigger_id or not source:
            counts["errors"] += 1
            decisions.append({"trigger_id": trigger_id, "source": source,
                              "error": "source と trigger_id は必須です（冪等性の手がかりになる）"})
            continue
        thread = as_str(item.get("thread")).strip()
        previous = ctx.store.admission_find(source, thread, trigger_id)
        if previous:
            counts["replayed"] += 1
            decisions.append({**{k: previous.get(k) for k in ("trigger_id", "source", "thread", "actor",
                                                              "disposition", "strength", "basis")},
                              "replayed": True, "needs_assessment": False, "mandate": previous.get("mandate")})
            continue
        gate = admit_gate(policy, item)
        disposition, why = admit_disposition(gate["strength"], policy["accept_mode"])
        mandate = admit_mandate(policy, item, gate["strength"])
        row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "ts": time.time(), "trigger_id": trigger_id,
               "source": source, "thread": thread, "actor": as_str(item.get("actor")),
               "kind": as_str(item.get("kind"), "mention"), "disposition": disposition,
               "strength": gate["strength"], "basis": gate["basis"], "why": why,
               "policy_version": policy["version"], "mandate": mandate}
        ctx.store.admission_add(row)
        counts[disposition] += 1
        if disposition == "would_accept":
            needs.append(trigger_id)
        decisions.append(row)

    return {"action": "evaluate", "policy_version": policy["version"], "accept_mode": policy["accept_mode"],
            "counts": counts, "decisions": decisions, "needs_assessment": needs,
            "note": "作業の状態（作業中／完了）は KANBAN が持ち主です。ここは受付の裁定だけを返します。"}


TOOL = Tool("freeagent_admit", _DESC, _SCHEMA, tool_admit)
