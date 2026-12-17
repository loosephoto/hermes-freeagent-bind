"""ask / panel / map / fanout — 推論ツール群。"""
from __future__ import annotations

import asyncio
import difflib
import re
from collections import Counter
from typing import Any

from ..core.ctx import Ctx, call_deadline
from ..core.runner import Coalescer, count_coalesced, run_parallel
from ..core.util import as_flag, as_int, as_float, as_str, truncate
from ..providers import call_model, free_model_refs, diverse_order, resolve_models, select_models
from .base import A, B, I, S, Tool, schema


# ---- 合意度 ------------------------------------------------------------

def agreement(texts: list[str]) -> dict[str, Any]:
    valid = [t for t in texts if isinstance(t, str) and t.strip()]
    if len(valid) < 2:
        return {"score": 1.0 if valid else 0.0, "method": "single", "votes": {}}
    if all(len(t) <= 40 for t in valid):
        norms = [re.sub(r"\s+", "", t).lower().strip("。．.!！?？") for t in valid]
        counter = Counter(norms)
        top = counter.most_common(1)[0]
        return {"score": round(top[1] / len(norms), 3), "method": "exact", "votes": dict(counter)}
    ratios = []
    for i in range(len(valid)):
        for j in range(i + 1, len(valid)):
            ratios.append(difflib.SequenceMatcher(None, valid[i], valid[j]).ratio())
    score = sum(ratios) / len(ratios) if ratios else 0.0
    return {"score": round(score, 3), "method": "similarity", "votes": {}}


def _call_key(model: str, prompt: str, system: str, max_tokens: int, kind: str) -> tuple[Any, ...]:
    return (kind, model, prompt, system, max_tokens)


async def _coalesced_call(ctx: Ctx, key: Any, factory: Any) -> dict[str, Any]:
    scope = None
    try:
        from ..core.ctx import current_scope

        scope = current_scope()
    except Exception:  # noqa: BLE001
        scope = None
    co = scope.extra.get("coalescer") if scope is not None else None
    if isinstance(co, Coalescer):
        return await co.run(key, factory)
    return await factory()


def _norm_error(res: dict[str, Any]) -> str:
    return str(res.get("error") or "")


# ---- ask ---------------------------------------------------------------

_ASK_DESC = (
    "単発の問いを 1 モデルに投げる。model 省略時は品質統計から Free モデルを 1 体選ぶ。"
    "複数モデルの比較は panel、並列処理は map/fanout を使う。"
)
_ASK_SCHEMA = schema({
    "prompt": S("依頼文"),
    "model": S("provider/model。省略時は品質統計で選抜した Free モデル"),
    "system": S("システム指示（任意）"),
    "max_tokens": I("上限トークン（既定 800）"),
    "temperature": {"type": "number"},
}, required=["prompt"])


async def tool_ask(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    prompt = as_str(args.get("prompt")).strip()
    if not prompt:
        return {"error": "prompt が必要です"}
    model = as_str(args.get("model")).strip()
    if not model:
        picks = await select_models(ctx, 1)
        if not picks:
            return {"error": "利用可能な Free モデルがありません（プロバイダの設定か model の明示が必要です）"}
        model = picks[0]
    system = as_str(args.get("system"))
    max_tokens = as_int(args.get("max_tokens"), 800, 1, 16000)
    temp = as_float(args.get("temperature"), -1.0)
    res = await _coalesced_call(
        ctx, _call_key(model, prompt, system, max_tokens, "ask"),
        lambda: call_model(ctx, model, prompt, system=system, max_tokens=max_tokens,
                           temperature=None if temp < 0 else temp, kind="ask"),
    )
    if not res.get("ok"):
        return {"error": _norm_error(res), "error_class": res.get("error_class", ""), "model": model}
    return {
        "model": res.get("served_by") or model,
        "requested": model,
        "answer": res["text"],
        "tokens": res.get("tokens") or {},
        "finish_reason": res.get("finish_reason", ""),
        "truncated": bool(res.get("truncated")),
        "wall_ms": res.get("wall_ms", 0),
        "coalesced": bool(res.get("coalesced")),
    }


# ---- panel -------------------------------------------------------------

_PANEL_DESC = (
    "同じ問いを複数モデルに並列で聞き、回答・合意度・脱落を返す。refine=true で MoA 集約。"
    "モデルは models か size（既定 3・最大 8）で指定。"
)
_PANEL_SCHEMA = schema({
    "question": S("問い"),
    "prompt": S("question の別名"),
    "system": S("各参加モデルへ渡すシステム指示"),
    "models": A("明示するモデル（provider/model）。[\"all\"] で在庫の Free 全部"),
    "size": I("参加モデル数（既定 3・最大 8）"),
    "prefer": A("優先するモデル"),
    "exclude": A("除外するモデル"),
    "refine": B("true で回答を 1 つに統合する（1 回余分に呼ぶ）"),
    "refine_model": S("統合役のモデル"),
    "max_tokens": I("上限トークン（既定 800）"),
}, required=["question"])


async def _pick_refiner(ctx: Ctx, participants: set[str], explicit: str) -> tuple[str, str]:
    if explicit:
        return explicit, "refine_model の明示"
    refs = await free_model_refs(ctx, free_only=True)
    others = [r for r in diverse_order(refs) if r not in participants]
    if others:
        return others[0], "参加していないモデルの最上位"
    picks = await select_models(ctx, 1)
    return (picks[0] if picks else ""), "全員参加のため最上位が兼務"


async def tool_panel(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    question = as_str(args.get("question")).strip() or as_str(args.get("prompt")).strip()
    if not question:
        return {"error": "question が必要です"}
    models, err = await resolve_models(ctx, args, default_size=3, max_size=8)
    if not models:
        return {"error": err}
    system = as_str(args.get("system"))
    max_tokens = as_int(args.get("max_tokens"), 800, 1, 16000)
    t0 = asyncio.get_running_loop().time()

    async def worker(model: str) -> dict[str, Any]:
        res = await _coalesced_call(
            ctx, _call_key(model, question, system, max_tokens, "panel"),
            lambda: call_model(ctx, model, question, system=system, max_tokens=max_tokens, kind="panel"),
        )
        row = {"model": model, "served_by": res.get("served_by") or model, "answer": res.get("text", ""),
               "error": _norm_error(res), "tokens": res.get("tokens") or {}, "wall_ms": res.get("wall_ms", 0)}
        if res.get("coalesced"):
            row["coalesced"] = True
        return row

    answers = await run_parallel(models, worker, max_workers=min(len(models), ctx.settings.max_workers),
                                 deadline=call_deadline())
    ok = [a for a in answers if a.get("answer") and not a.get("error")]
    dropped = [{"model": a["model"], "reason": truncate(a.get("error", ""), 120)} for a in answers if a.get("error")]
    agree = agreement([a["answer"] for a in ok])

    refined: dict[str, Any] | None = None
    if as_flag(args.get("refine")):
        participants = {a["model"] for a in answers} | {a["served_by"] for a in answers}
        refiner, reason = await _pick_refiner(ctx, participants, as_str(args.get("refine_model")).strip())
        if not refiner:
            refined = {"error": "統合役に使えるモデルがありません", "reason": reason}
        else:
            joined = "\n\n".join(
                f"[{i + 1}] {a['model']}:\n{truncate(a['answer'], 2500)}" for i, a in enumerate(ok)
            )
            prompt = ("以下は同じ問いへの複数モデルの回答です。共通点と相違点を整理し、"
                      "最終回答を 1 つに統合してください。\n\n問い: " + question + "\n\n" + joined)
            r = await call_model(ctx, refiner, prompt, max_tokens=max_tokens, kind="panel")
            refined = {"model": refiner, "reason": reason, "text": r.get("text", ""),
                       "error": _norm_error(r), "wall_ms": r.get("wall_ms", 0)}

    return {
        "question": question,
        "models": models,
        "answers": answers,
        "agreement": agree,
        "participants": {"requested": len(models), "answered": len(ok), "dropped": dropped},
        "refined": refined,
        "coalesced_calls": count_coalesced(answers),
        "wall_ms": int((asyncio.get_running_loop().time() - t0) * 1000),
    }


# ---- map ---------------------------------------------------------------

_MAP_DESC = (
    "配列の各要素へ同じ指示を並列適用する（最大 64 件・超過分は items_dropped で返す）。"
    "reduce=true で全出力を 1 つに統合。1〜2 件なら ask を直接使う。"
)
_MAP_SCHEMA = schema({
    "items": {"type": "array", "description": "処理する要素の配列（最大 64 件。超過分は実行しない）"},
    "prompts": {"type": "array", "description": "items の別名"},
    "instruction": S("各要素へ適用する指示"),
    "model": S("使用するモデル（省略時は選抜）"),
    "reduce": B("true なら全出力を統合する"),
    "reduce_model": S("統合段のモデル"),
    "reduce_max_tokens": I("統合段の上限トークン"),
    "system": S("instruction の別名"),
    "max_tokens": I("上限トークン（既定 600）"),
}, required=["items", "instruction"])


async def tool_map(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    raw_items = args.get("items") if args.get("items") is not None else args.get("prompts")
    if not isinstance(raw_items, list) or not raw_items:
        return {"error": "items（配列）が必要です"}
    instruction = as_str(args.get("instruction")).strip() or as_str(args.get("system")).strip()
    if not instruction:
        return {"error": "instruction が必要です"}
    total_in = len(raw_items)
    cap = ctx.settings.max_map_items
    items = raw_items[:cap]
    dropped = max(0, total_in - len(items))
    model = as_str(args.get("model")).strip()
    if not model:
        picks = await select_models(ctx, 1)
        if not picks:
            return {"error": "利用可能な Free モデルがありません"}
        model = picks[0]
    max_tokens = as_int(args.get("max_tokens"), 600, 1, 8000)
    t0 = asyncio.get_running_loop().time()

    async def worker(item: Any) -> dict[str, Any]:
        prompt = f"{instruction}\n\n---\n{item if isinstance(item, str) else str(item)}"
        res = await _coalesced_call(
            ctx, _call_key(model, prompt, "", max_tokens, "map"),
            lambda: call_model(ctx, model, prompt, max_tokens=max_tokens, kind="map"),
        )
        return {"output": res.get("text", ""), "error": _norm_error(res), "served_by": res.get("served_by") or model,
                "wall_ms": res.get("wall_ms", 0), **({"coalesced": True} if res.get("coalesced") else {})}

    rows = await run_parallel(items, worker, max_workers=min(ctx.settings.max_workers, len(items)),
                              deadline=call_deadline())
    results = []
    for i, (item, row) in enumerate(zip(items, rows)):
        results.append({"index": i, "item": item if isinstance(item, (str, int, float)) else truncate(str(item), 80),
                        "output": row.get("output", ""), "error": row.get("error", ""),
                        "model": row.get("served_by") or model, "wall_ms": row.get("wall_ms", 0),
                        **({"coalesced": True} if row.get("coalesced") else {})})

    reduced: dict[str, Any] | None = None
    if as_flag(args.get("reduce")):
        rmodel = as_str(args.get("reduce_model")).strip() or model
        rmax = as_int(args.get("reduce_max_tokens"), max_tokens, 1, 8000)
        blob = "\n\n".join(f"[{i + 1}] {r.get('output', '')}" for i, r in enumerate(results) if r.get("output"))
        prompt = f"次の {len(results)} 件の出力を統合し、簡潔な 1 つの結果にまとめてください。\n\n{truncate(blob, 12000)}"
        r = await call_model(ctx, rmodel, prompt, max_tokens=rmax, kind="map")
        reduced = {"model": rmodel, "text": r.get("text", ""), "error": _norm_error(r), "wall_ms": r.get("wall_ms", 0)}

    return {
        "instruction": instruction,
        "model": model,
        "items_total": total_in,
        "items_run": len(items),
        "items_dropped": dropped,
        "results": results,
        "coalesced_calls": count_coalesced(results),
        "reduced": reduced,
        "wall_s": max(0.0001, round(asyncio.get_running_loop().time() - t0, 4)),
    }


# ---- fanout ------------------------------------------------------------

_FANOUT_DESC = (
    "複数の依頼文 × 複数モデルを並列に当てる（prompts 最大 16、合計呼び出しは上限 40）。"
    "単一依頼の多数決は panel、要素への一括処理は map を使う。"
)
_FANOUT_SCHEMA = schema({
    "prompts": A("依頼文の配列（最大 16 件。超過分は prompts_dropped）"),
    "prompt": S("単一の依頼文（prompts の代わり）"),
    "items": A("prompts の別名"),
    "models": A('明示するモデル。["all"] で在庫の Free 全部'),
    "size": I("自動選択するモデル数（既定 2・最大 8）"),
    "system": S("システム指示"),
    "max_tokens": I("上限トークン（既定 600）"),
}, required=[])


async def tool_fanout(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    raw_prompts = args.get("prompts") if args.get("prompts") is not None else args.get("items")
    prompts = [str(p) for p in raw_prompts if str(p).strip()] if isinstance(raw_prompts, list) else []
    if not prompts and as_str(args.get("prompt")).strip():
        prompts = [as_str(args["prompt"]).strip()]
    if not prompts:
        return {"error": "prompts（配列）か prompt が必要です"}
    total_prompts = len(prompts)
    prompts = prompts[: ctx.settings.max_prompts_per_call]
    prompts_dropped = max(0, total_prompts - len(prompts))

    models, err = await resolve_models(ctx, args, default_size=2, max_size=8)
    if not models:
        return {"error": err}
    if len(models) > ctx.settings.max_models_per_call:
        dropped_models = len(models) - ctx.settings.max_models_per_call
        models = models[: ctx.settings.max_models_per_call]
    else:
        dropped_models = 0
    total_calls = len(prompts) * len(models)
    if total_calls > ctx.settings.max_calls_per_run:
        return {"error": f"呼び出し数 {total_calls}（{len(prompts)} 問 × {len(models)} モデル）が"
                         f"上限 {ctx.settings.max_calls_per_run} を超えます。分割して呼び直してください",
                "prompts": len(prompts), "models": len(models), "max_calls": ctx.settings.max_calls_per_run}
    system = as_str(args.get("system"))
    max_tokens = as_int(args.get("max_tokens"), 600, 1, 8000)
    t0 = asyncio.get_running_loop().time()
    jobs = [(i, p, m) for i, p in enumerate(prompts) for m in models]

    async def worker(job: tuple[int, str, str]) -> dict[str, Any]:
        i, prompt, model = job
        res = await _coalesced_call(
            ctx, _call_key(model, prompt, system, max_tokens, "fanout"),
            lambda: call_model(ctx, model, prompt, system=system, max_tokens=max_tokens, kind="fanout"),
        )
        return {"prompt_index": i, "prompt": truncate(prompt, 80), "model": model,
                "served_by": res.get("served_by") or model, "output": res.get("text", ""),
                "error": _norm_error(res), "wall_ms": res.get("wall_ms", 0),
                **({"coalesced": True} if res.get("coalesced") else {})}

    results = await run_parallel(jobs, worker, max_workers=min(ctx.settings.max_workers, len(jobs)),
                                 deadline=call_deadline())
    wall_s = max(0.0001, round(asyncio.get_running_loop().time() - t0, 4))
    seq = round(sum(int(r.get("wall_ms") or 0) for r in results) / 1000.0, 3)
    return {
        "prompts": len(prompts),
        "prompts_dropped": prompts_dropped,
        "models": models,
        "models_dropped": dropped_models,
        "results": results,
        "coalesced_calls": count_coalesced(results),
        "wall_s": wall_s,
        "sequential_estimate_s": seq,
        "speedup": round(seq / wall_s, 2) if wall_s > 0 else None,
    }


TOOLS = [
    Tool("freeagent_ask", _ASK_DESC, _ASK_SCHEMA, tool_ask),
    Tool("freeagent_panel", _PANEL_DESC, _PANEL_SCHEMA, tool_panel),
    Tool("freeagent_map", _MAP_DESC, _MAP_SCHEMA, tool_map),
    Tool("freeagent_fanout", _FANOUT_DESC, _FANOUT_SCHEMA, tool_fanout),
]
