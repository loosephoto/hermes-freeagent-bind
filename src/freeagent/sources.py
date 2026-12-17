"""知識ソースのレジストリと検索の入口（既定 6 + 追加 24 = 30 ソース）。

各ソースは SourceSpec（source_spec.py）1 行 + パーサ（sources_builtin.py / sources_extra.py）。
ここはレート制御・取得・引用の組み立て・並列検索だけを持つ。
"""
from __future__ import annotations

import asyncio
from typing import Any

from .core.ctx import Ctx, call_deadline
from .core.runner import run_parallel
from .core.util import as_int, as_str, as_str_list
from .source_spec import SourceSpec, _NEXT_ALLOWED, cite, fetch, strip_html, valid_url  # noqa: F401
from .sources_builtin import BUILTIN_SOURCES
from .sources_extra import EXTRA_SOURCES

DEFAULT_SOURCES = ("wikipedia", "wikidata", "arxiv", "crossref", "openalex", "github")

SOURCES: dict[str, SourceSpec] = {s.name: s for s in (*BUILTIN_SOURCES, *EXTRA_SOURCES)}

_cite = cite
_strip_html = strip_html
_valid_url = valid_url


def _citations(name: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for it in items:
        out.append(cite(name, str(it.get("title") or ""), str(it.get("url") or ""), str(it.get("summary") or ""),
                        **({"year": it["year"]} if it.get("year") else {}),
                        **({"id": it["id"]} if it.get("id") else {})))
    return out


async def search_source(ctx: Ctx, name: str, query: str, limit: int = 3, lang: str = "",
                        opts: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = SOURCES.get(name)
    base: dict[str, Any] = {"source": name, "items": [], "citations": [], "error": ""}
    if spec is None:
        return {**base, "error": f"未知のソース: {name}"}
    query = as_str(query).strip()
    limit = as_int(limit, 3, 1, 20)
    lang = as_str(lang).strip()
    options: dict[str, Any] = dict(opts or {})
    options.setdefault("_env", ctx.env)
    if not query and not (name == "devdocs" and options.get("doc")):
        return {**base, "error": "query は必須です"}
    if spec.gate is not None:
        gate_err = spec.gate(ctx)
        if gate_err:
            return {**base, "error": gate_err}
    if spec.precheck is not None:
        pre_err = spec.precheck(query)
        if pre_err:
            return {**base, "error": pre_err}
    try:
        if spec.custom is not None:
            res = await spec.custom(ctx, spec, query, limit, lang, options)
            items = res.get("items") or []
            err = str(res.get("error") or "")
        else:
            url = str(spec.url(query, limit, lang, options)) if callable(spec.url) else str(spec.url)
            headers = spec.headers(ctx) if spec.headers is not None else None
            payload = spec.payload(query, limit, lang, options) if spec.payload is not None else None
            status, body = await fetch(ctx, spec, url, payload=payload, headers=headers,
                                       timeout=ctx.settings.http_timeout_s)
            if status != 200:
                return {**base, "error": f"HTTP {status}"}
            if spec.parse is None:
                return {**base, "error": "パーサが未定義です"}
            items = spec.parse(body, limit, lang, options)
            err = ""
    except Exception as exc:  # noqa: BLE001 — 上流の壊れた応答で全体を落とさない
        return {**base, "error": f"応答解析失敗: {type(exc).__name__}: {exc}"}
    clean = [it for it in (items or []) if isinstance(it, dict)][:limit]
    cites = _citations(name, clean)
    return {"source": name, "items": clean, "citations": cites,
            "error": err or ("" if clean else "該当なし"),
            "metadata_only": all(not c.get("summary") for c in cites) if cites else True}


async def knowledge_lookup(
    ctx: Ctx,
    query: str,
    *,
    sources: list[str] | None = None,
    limit: int = 3,
    lang: str = "",
    opts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """複数ソースを並列に引き、引用を 1 本の配列にまとめる。"""
    requested = as_str_list(sources) or list(DEFAULT_SOURCES)
    if requested == ["auto"]:
        requested = list(DEFAULT_SOURCES)
    unknown = [s for s in requested if s not in SOURCES]
    known = list(dict.fromkeys(s for s in requested if s in SOURCES))
    t0 = asyncio.get_running_loop().time()
    scope_deadline = call_deadline()
    kb_deadline = t0 + ctx.settings.kb_deadline_s
    deadline = min(scope_deadline, kb_deadline) if scope_deadline is not None else kb_deadline

    rows = await run_parallel(
        known,
        lambda name: search_source(ctx, name, query, limit, lang, opts),
        max_workers=min(len(known) or 1, 8),
        deadline=deadline,
    )
    results: dict[str, dict[str, Any]] = {}
    citations: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    timed_out: list[str] = []
    for name, row in zip(known, rows):
        if row.get("timed_out"):
            timed_out.append(name)
            errors[name] = str(row.get("error") or "期限切れ")
            results[name] = {"source": name, "items": [], "error": "期限切れ", "timed_out": True}
            continue
        if row.get("error") and not row.get("items"):
            errors[name] = str(row.get("error"))
        results[name] = {"source": name, "items": row.get("items") or [], "error": row.get("error") or "",
                         "metadata_only": bool(row.get("metadata_only"))}
        citations.extend(row.get("citations") or [])
    return {
        "query": query,
        "sources": known,
        "sources_unknown": unknown,
        "results": results,
        "citations": citations,
        "citation_count": len(citations),
        "errors": errors,
        "timed_out": timed_out,
        "wall_ms": int((asyncio.get_running_loop().time() - t0) * 1000),
        "citations_in_results": False,
    }
