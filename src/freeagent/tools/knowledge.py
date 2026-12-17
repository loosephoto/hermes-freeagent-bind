"""freeagent_lookup / freeagent_grounded — 知識ソースと根拠つき回答。"""
from __future__ import annotations

import asyncio
from typing import Any

from ..core.ctx import Ctx, call_deadline
from ..core.runner import run_parallel
from ..core.util import as_flag, as_int, as_str, as_str_list, truncate
from ..providers import call_model, resolve_models
from ..sources import DEFAULT_SOURCES, SOURCES, knowledge_lookup
from .ask import _call_key, _coalesced_call, agreement
from .base import A, B, I, S, Tool, schema


def _sources_desc() -> str:
    extras = [n for n in SOURCES if n not in DEFAULT_SOURCES]
    return ("対象ソース（配列）。既定: " + " / ".join(DEFAULT_SOURCES)
            + f"。ほかに指定可（{len(extras)}）: " + ", ".join(extras) + "。[\"auto\"] で既定")


_LOOKUP_DESC = (
    "知識ソースを並列に検索して出典付きの結果を返す（推論なし・速い）。"
    "sources で wikipedia/wikidata/arxiv/crossref/openalex/github（既定）や追加 24 ソースを選ぶ。arxiv は英語の語で。"
)
_LOOKUP_SCHEMA = schema({
    "query": S("検索語"),
    "q": S("query の別名"),
    "topic": S("query の別名"),
    "sources": A(_sources_desc()),
    "limit": I("各ソースの件数（既定 3・最大 8）"),
    "lang": S("Wikipedia / Wikidata / MDN の言語（省略時は問いから自動）"),
    "doc": S("devdocs の docset slug（例 python~3.14）。渡すと devdocs はその docset を検索"),
    "github_kind": S("互換引数（github はリポジトリ検索のみ）"),
    "fallback": B("互換引数"),
    "datacite_kind": S("DataCite の絞り込み（all / arxiv / dataset）"),
}, required=["query"])


def _pick_query(args: dict[str, Any]) -> str:
    for k in ("query", "q", "topic"):
        v = as_str(args.get(k)).strip()
        if v:
            return v
    return ""


def _detect_lang(query: str) -> str:
    for ch in query:
        o = ord(ch)
        if 0x3040 <= o <= 0x30FF or 0x4E00 <= o <= 0x9FFF or 0xAC00 <= o <= 0xD7AF:
            return "ja"
    return "en"


async def tool_lookup(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    query = _pick_query(args)
    if not query:
        return {"error": "query が必要です"}
    sources = as_str_list(args.get("sources")) or None
    limit = as_int(args.get("limit"), 3, 1, 8)
    lang = as_str(args.get("lang")).strip()
    if not lang and (sources is None or "wikipedia" in (sources or [])):
        lang = _detect_lang(query)
    opts = {"doc": as_str(args.get("doc")).strip(), "datacite_kind": as_str(args.get("datacite_kind")).strip()}
    data = await knowledge_lookup(ctx, query, sources=sources, limit=limit, lang=lang, opts=opts)
    data["note"] = "citations は results 内の citations と同じ内容を 1 本にまとめたもの（二重持ちしない）"
    if data.get("sources_unknown"):
        data["note"] += f" / 未知のソースは無視: {', '.join(data['sources_unknown'])}"
    return data


_GROUNDED_DESC = (
    "知識ソースで根拠を集めてから、複数モデルに根拠付きで回答させる（出典付き回答）。"
    "日本語の質問では search_query に英語の検索語を渡すと当たる。"
)
_GROUNDED_SCHEMA = schema({
    "question": S("質問"),
    "prompt": S("question の別名"),
    "search_query": S("根拠を引くときの検索語（省略時は question）"),
    "sources": A(_sources_desc()),
    "limit": I("各ソースの件数（既定 3）"),
    "lang": S("Wikipedia / Wikidata の言語"),
    "models": A("明示するモデル"),
    "size": I("参加モデル数（既定 2・最大 8）"),
    "exclude": A("除外するモデル"),
    "max_tokens": I("上限トークン（既定 800）"),
    "doc": S("devdocs の docset slug（例 python~3.14）"),
    "fallback": B("互換引数"),
    "datacite_kind": S("DataCite の絞り込み（all / arxiv / dataset）"),
    "github_kind": S("互換引数"),
}, required=["question"])


def _evidence_block(citations: list[dict[str, Any]], limit: int = 10) -> str:
    lines = []
    for i, c in enumerate(citations[:limit]):
        lines.append(f"[{i + 1}] {c.get('title', '')} — {c.get('url', '')}"
                     + (f"\n    {truncate(c.get('summary', ''), 300)}" if c.get("summary") else ""))
    return "\n".join(lines) or "（根拠は見つかりませんでした）"


async def tool_grounded(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    question = as_str(args.get("question")).strip() or as_str(args.get("prompt")).strip()
    if not question:
        return {"error": "question が必要です"}
    search_query = as_str(args.get("search_query")).strip() or question
    sources = as_str_list(args.get("sources")) or None
    limit = as_int(args.get("limit"), 3, 1, 8)
    lang = as_str(args.get("lang")).strip()
    opts = {"doc": as_str(args.get("doc")).strip(), "datacite_kind": as_str(args.get("datacite_kind")).strip(),
            "need_evidence": True}
    evidence = await knowledge_lookup(ctx, search_query, sources=sources, limit=limit, lang=lang, opts=opts)
    citations = evidence.get("citations") or []
    block = _evidence_block(citations)

    models, err = await resolve_models(ctx, args, default_size=2, max_size=8)
    if not models:
        return {"error": err, "evidence": {"citations": citations, "errors": evidence.get("errors") or {}}}
    system = ("あなたは根拠に基づいて答えるアシスタントです。与えられた根拠だけを使い、"
              "主張の後ろに [番号] を付けてください。根拠で答えられない部分は「根拠なし」と明記してください。")
    prompt = f"質問: {question}\n\n根拠:\n{block}\n\n根拠に基づいて簡潔に答えてください。"
    max_tokens = as_int(args.get("max_tokens"), 800, 1, 16000)

    async def worker(model: str) -> dict[str, Any]:
        res = await _coalesced_call(
            ctx, _call_key(model, prompt, system, max_tokens, "grounded"),
            lambda: call_model(ctx, model, prompt, system=system, max_tokens=max_tokens, kind="grounded"),
        )
        return {"model": model, "served_by": res.get("served_by") or model, "answer": res.get("text", ""),
                "error": str(res.get("error") or ""), "wall_ms": res.get("wall_ms", 0),
                **({"coalesced": True} if res.get("coalesced") else {})}

    answers = await run_parallel(models, worker, max_workers=min(len(models), ctx.settings.max_workers),
                                 deadline=call_deadline())
    ok = [a for a in answers if a.get("answer") and not a.get("error")]
    agree = agreement([a["answer"] for a in ok])
    return {
        "question": question,
        "search_query": search_query,
        "evidence": {"citations": citations, "citation_count": len(citations),
                     "sources": evidence.get("sources"), "errors": evidence.get("errors") or {},
                     "timed_out": evidence.get("timed_out") or []},
        "answers": answers,
        "answer": ok[0]["answer"] if ok else "",
        "agreement": agree,
    }


TOOLS = [
    Tool("freeagent_lookup", _LOOKUP_DESC, _LOOKUP_SCHEMA, tool_lookup),
    Tool("freeagent_grounded", _GROUNDED_DESC, _GROUNDED_SCHEMA, tool_grounded),
]
