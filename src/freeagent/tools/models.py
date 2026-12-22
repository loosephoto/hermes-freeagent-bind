"""freeagent_models / freeagent_diagnose — 在庫と観測。"""
from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

from ..core.ctx import Ctx, call_deadline
from ..core.runner import run_parallel
from ..core.util import as_int, as_str, percentile, truncate
from ..providers import (
    fetch_catalog, is_free_row, normalize_model_id, probe_model, provider_order, provider_specs,
    providers_summary, provider_ready,
)
from .base import A, B, I, S, Tool, schema

_MODELS_DESC = (
    "利用可能なプロバイダとモデルの一覧。query で絞り込み、free_only で Free だけ、probe で実呼び出しの生存確認。"
    "返り値は常に providers / models / free_models を全部持つ。"
)
_MODELS_SCHEMA = schema({
    "query": S("モデル ID の部分一致（例: qwen / :free）"),
    "q": S("query の別名"),
    "provider": S("プロバイダ名で絞る"),
    "limit": I("表示件数（既定 40・最大 200）"),
    "offset": I("読み飛ばす件数"),
    "free_only": B("Free だけに絞る"),
    "all": B("検索モードを強制（引数なしでも全件を見る）"),
    "probe": B("候補を実際に呼んで生存確認し、呼べないモデルを除外する"),
    "probe_limit": I("生存確認する件数（既定 12・最大 40）"),
    "probe_prompt": S("生存確認の短い問い"),
    "probe_max_tokens": I("生存確認の上限トークン（既定 64・最大 512）"),
    "include_gone": B("互換引数（v0.1 では常に一覧に含める）"),
    "stats": B("品質統計を含める"),
}, required=[])


async def tool_models(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    specs = provider_specs(ctx.env)
    summary = providers_summary(ctx)
    wanted_provider = as_str(args.get("provider")).strip()
    if wanted_provider and wanted_provider not in specs:
        return {"error": f"未知の provider: {wanted_provider}。既知: {', '.join(provider_order(ctx.env))}",
                "providers": summary, "models": [], "free_models": []}
    query = (as_str(args.get("query")).strip() or as_str(args.get("q")).strip()).lower()
    limit = as_int(args.get("limit"), 40, 1, 200)
    offset = as_int(args.get("offset"), 0, 0, 100000)
    free_only = bool(args.get("free_only"))
    show_all = bool(args.get("all")) or bool(query) or bool(wanted_provider)

    names = [wanted_provider] if wanted_provider else [n for n in provider_order(ctx.env) if n in specs]
    rows: list[dict[str, Any]] = []
    for name in names:
        spec = specs[name]
        if not provider_ready(spec, ctx.env):
            continue
        catalog, err = await fetch_catalog(ctx, spec)
        by_id = {normalize_model_id(str(r["id"])): r for r in catalog if r.get("id")}
        ids = list(by_id)
        if spec.synthesize_free_ids:
            for mid in spec.free_model_ids:
                if mid not in ids:
                    ids.append(mid)
        for mid in ids:
            free = bool(is_free_row(spec, by_id.get(mid, {"id": mid})))
            rows.append({"ref": f"{name}/{mid}", "provider": name, "id": mid, "free": free,
                         "free_kind": spec.free_kind})
    total = len(rows)
    if free_only:
        rows = [r for r in rows if r["free"]]
    if query:
        rows = [r for r in rows if query in r["ref"].lower()]

    probe_info: list[dict[str, Any]] | None = None
    if args.get("probe"):
        plimit = as_int(args.get("probe_limit"), 12, 1, 40)
        candidates = rows[:plimit]
        pprompt = as_str(args.get("probe_prompt")).strip() or "Reply with the single word: pong"
        pmax = as_int(args.get("probe_max_tokens"), 64, 8, 512)
        probe_info = await run_parallel(
            [c["ref"] for c in candidates],
            lambda ref: probe_model(ctx, ref, prompt=pprompt, max_tokens=pmax),
            max_workers=min(4, ctx.settings.max_workers), deadline=call_deadline(),
        )
        alive = {p["ref"] for p in probe_info if p.get("alive")}
        rows = [r for r in rows if r["ref"] in alive]

    page = rows[offset: offset + limit]
    free_rows = [r for r in page if r["free"]]
    out: dict[str, Any] = {
        "providers": summary,
        "models": page,
        "free_models": free_rows,
        "total": total,
        "returned": len(page),
        "offset": offset,
        "note": "" if show_all else "引数なしの要約です。全件は all=true か query/provider を指定",
    }
    if probe_info is not None:
        out["probe"] = probe_info
    if args.get("stats"):
        scores = ctx.store.model_scores()
        out["stats"] = [{"ref": r["ref"], **scores.get(r["ref"], {"ok": 0, "fail": 0})} for r in page]
    return out


_DIAG_DESC = (
    "観測 traces（SQLite）を集計し、エラー内訳・遅いモデル・直近の失敗と決定論の助言を返す（モデル 0 回）。"
    "窓は days（既定 7）、kind / model / run / swarm / card で絞る。"
)
_DIAG_SCHEMA = schema({
    "days": I("集計する窓（日・既定 7・1〜90）"),
    "kind": S("呼び出し種別で絞る（ask / panel / fanout / map / think / swarm など）"),
    "model": S("provider/model の部分一致で絞る"),
    "run": S("呼び出し単位の ID（r…）で絞る"),
    "swarm": S("KANBAN Swarm の root_id で絞る"),
    "card": S("KANBAN カード ID で絞る"),
    "limit": I("上位の失敗・遅いモデルの件数（既定 5・1〜20）"),
}, required=[])


def _advice(total: int, by_class: dict[str, int], by_model: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if total == 0:
        return {"kind": "no_data", "advice": "窓の内に traces がありません"}
    fails = sum(by_class.values())
    if fails / total < 0.05:
        return {"kind": "ok", "advice": f"失敗率 {fails}/{total} で小さめ。特別な対処は不要"}
    top_cls, top_n = max(by_class.items(), key=lambda kv: (kv[1], kv[0]))
    share = top_n / fails if fails else 0
    if top_cls == "no_output" and share >= 0.3:
        return {"kind": "no_output", "advice": "空応答が最多。max_tokens を上げるか思考モデルを exclude する"}
    if top_cls in ("rate_limited", "quota") and share >= 0.3:
        return {"kind": "rate_limit", "advice": "枠待ち・クォータが最多。並列数を下げるか提供元を分ける"}
    if top_cls == "timeout" and share >= 0.3:
        return {"kind": "timeout", "advice": "時間切れが最多。size を下げるか予算（FREEAGENT_CALL_BUDGET）を見直す"}
    if top_cls == "gone" and share >= 0.2:
        return {"kind": "gone", "advice": "廃止モデルが混じっています。一覧を更新し exclude する"}
    worst = max(by_model.items(), key=lambda kv: (kv[1]["fails"], -kv[1]["calls"])) if by_model else None
    if worst and worst[1]["fails"] / max(1, worst[1]["calls"]) >= 0.6 and worst[1]["fails"] >= 3:
        return {"kind": "one_model", "advice": f"{worst[0]} に失敗が集中（{worst[1]['fails']}/{worst[1]['calls']}）。exclude を検討"}
    return {"kind": "mixed", "advice": f"失敗は {top_cls} が最多（{top_n}/{fails}）。内訳を見て判断"}


async def tool_diagnose(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    days = as_int(args.get("days"), 7, 1, 90)
    kind = as_str(args.get("kind")).strip()
    model = as_str(args.get("model")).strip()
    run = as_str(args.get("run")).strip()
    swarm = as_str(args.get("swarm") or args.get("swarm_id") or args.get("root_id")).strip()
    card = as_str(args.get("card") or args.get("card_id")).strip()
    limit = as_int(args.get("limit"), 5, 1, 20)
    since = ctx.clock() - days * 86400
    rows = ctx.store.traces_since(since, kind=kind, model=model, run=run, card=card, swarm=swarm, limit=5000)
    errors = [r for r in rows if r.get("status") == "error"]
    by_class = Counter(str(r.get("error_class") or "other") for r in errors)
    by_model: dict[str, dict[str, Any]] = {}
    by_card: dict[str, dict[str, Any]] = {}
    for r in rows:
        ref = f"{r.get('provider', '')}/{r.get('model', '')}"
        st = by_model.setdefault(ref, {"calls": 0, "fails": 0, "error_rate": 0.0})
        st["calls"] += 1
        if r.get("status") == "error":
            st["fails"] += 1
        rcard = str(r.get("card") or "")
        if rcard:
            cs = by_card.setdefault(rcard, {"calls": 0, "fails": 0, "error_rate": 0.0})
            cs["calls"] += 1
            if r.get("status") == "error":
                cs["fails"] += 1
    for st in by_model.values():
        st["error_rate"] = round(st["fails"] / max(1, st["calls"]), 3)
    for cs in by_card.values():
        cs["error_rate"] = round(cs["fails"] / max(1, cs["calls"]), 3)
    walls = [float(r.get("wall_ms") or 0) for r in rows if r.get("status") == "ok"]
    slow = sorted(by_model.items(), key=lambda kv: -kv[1]["calls"])[:limit]
    recent = [{"ts": r.get("ts"), "kind": r.get("kind"), "ref": f"{r.get('provider')}/{r.get('model')}",
               "card": r.get("card") or "", "swarm": r.get("swarm") or "",
               "error_class": r.get("error_class"), "error": truncate(r.get("error", ""), 160)} for r in errors[:limit]]
    out: dict[str, Any] = {
        "window_days": days,
        "filters": {"kind": kind, "model": model, "run": run, "swarm": swarm, "card": card},
        "total": len(rows),
        "errors": len(errors),
        "by_error_class": dict(by_class.most_common()),
        "by_model": dict(slow) if limit else by_model,
        "latency_ms": {
            "p50": percentile(walls, 0.5),
            "p90": percentile(walls, 0.9),
            "max": max(walls) if walls else None,
        },
        "recent_failures": recent,
        "advice": _advice(len(rows), dict(by_class), by_model),
    }
    if run:
        out["run"] = run
    if swarm:
        out["swarm"] = swarm
    if card:
        out["card"] = card
    if by_card:
        out["by_card"] = by_card
    return out


TOOLS = [
    Tool("freeagent_models", _MODELS_DESC, _MODELS_SCHEMA, tool_models),
    Tool("freeagent_diagnose", _DIAG_DESC, _DIAG_SCHEMA, tool_diagnose),
]
