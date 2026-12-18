"""知識ソースの宣言的仕様（SourceSpec）と共通ヘルパー。

1 ソース = SourceSpec 1 行 + パーサ。GET は url（文字列 or ビルダー）、POST は payload、
複数呼び出しやバイナリ依存は custom フックで表現する。レート制御と取得はここに集約する。
"""
from __future__ import annotations

import asyncio
import html
import json
import re
import urllib.parse
import weakref
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping

from .core.util import as_str, truncate

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")


@dataclass(frozen=True)
class SourceSpec:
    name: str
    url: str | Callable[[str, int, str, dict[str, Any]], str] = ""
    parse: Callable[[Any, int, str, dict[str, Any]], list[dict[str, Any]]] | None = None
    interval_s: float | Callable[[Any], float] = 1.0
    kind: str = "json"  # json | text
    budget_key: str = ""
    notes: str = ""
    headers: Callable[[Any], "Mapping[str, str]"] | None = None
    payload: Callable[[str, int, str, dict[str, Any]], Any] | None = None
    gate: Callable[[Any], str | None] | None = None
    precheck: Callable[[str], str | None] | None = None
    custom: Callable[[Any, "SourceSpec", str, int, str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None


# ---- 文字列・値 -----------------------------------------------------------

def strip_html(text: Any) -> str:
    s = text if isinstance(text, str) else ("" if text is None else str(text))
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def valid_url(url: Any) -> bool:
    return isinstance(url, str) and (url.startswith("http://") or url.startswith("https://"))


def literal_search(query: str) -> str:
    """自然語の各語を引用して AND 結合する（提供元の演算子として解釈させない）。"""
    return " AND ".join(json.dumps(w, ensure_ascii=False) for w in (query or "").split())


def cjk_only(query: str) -> bool:
    return bool(_CJK.search(query or "")) and not re.search(r"[A-Za-z]", query or "")


def quote(value: str, safe: str = "") -> str:
    return urllib.parse.quote(value or "", safe=safe)


def cite(source: str, title: str, url: str, summary: str = "", **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"source": source, "title": truncate((title or "").strip(), 300), "url": url}
    s = truncate(strip_html(summary), 400)
    if s:
        row["summary"] = s
    for k, v in extra.items():
        if v not in (None, "", [], {}):
            row[k] = v
    return row


def env_str(ctx: Any, *names: str) -> str:
    for n in names:
        v = str((ctx.env or {}).get(n) or "").strip()
        if v:
            return v
    return ""


def env_on(ctx: Any, name: str, default: bool = False) -> bool:
    raw = (ctx.env or {}).get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def env_of(opts: dict[str, Any] | None, *names: str) -> str:
    """url / parse ビルダーは ctx を持たないので、search_source が opts['_env'] に入れた env を読む。"""
    env = (opts or {}).get("_env") or {}
    for n in names:
        v = str(env.get(n) or "").strip()
        if v:
            return v
    return ""


def env_float(ctx: Any, name: str, default: float) -> float:
    try:
        return max(0.0, float((ctx.env or {}).get(name) or default))
    except (TypeError, ValueError):
        return default


def obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def arr(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def first_str(values: Any) -> str:
    for v in arr(values):
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def round_robin_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    return {k: v for k, v in (headers or {}).items() if v}


# ---- レート制御と取得 ------------------------------------------------------

_NEXT_ALLOWED: dict[str, float] = {}
_THROTTLE_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)


def _throttle_lock(loop: asyncio.AbstractEventLoop, key: str) -> asyncio.Lock:
    locks = _THROTTLE_LOCKS.get(loop)
    if locks is None:
        locks = {}
        _THROTTLE_LOCKS[loop] = locks
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


async def throttle(ctx: Any, spec: SourceSpec, budget_key: str | None = None) -> None:
    iv = float(spec.interval_s(ctx) if callable(spec.interval_s) else spec.interval_s)
    if iv <= 0:
        return
    loop = asyncio.get_running_loop()
    key = budget_key or spec.budget_key or spec.name
    async with _throttle_lock(loop, key):
        while True:
            now = loop.time()
            wait = _NEXT_ALLOWED.get(key, 0.0) - now
            if wait <= 0:
                break
            await asyncio.sleep(wait)
            # テスト等で asyncio.sleep がモックされ時刻が進まない場合のスピンを防ぐ
            if loop.time() - now < min(wait * 0.5, 0.005):
                break
        _NEXT_ALLOWED[key] = loop.time() + iv


async def fetch(
    ctx: Any,
    spec: SourceSpec,
    url: str,
    *,
    payload: Any = None,
    headers: Mapping[str, str] | None = None,
    budget_key: str | None = None,
    timeout: float | None = None,
) -> tuple[int, Any]:
    """レート制御つき HTTP。GET は JSON を返し、spec.kind == "text" は生テキスト。"""
    await throttle(ctx, spec, budget_key)
    h = round_robin_headers(headers)
    t = timeout if timeout is not None else ctx.settings.http_timeout_s
    if payload is not None:
        return await ctx.http.post_json(url, payload, headers=h, timeout=t)
    if spec.kind == "text":
        return await ctx.http.get_text(url, headers=h, timeout=t)
    return await ctx.http.get_json(url, headers=h, timeout=t)


async def fetch_text(ctx: Any, spec: SourceSpec, url: str, *, headers: Mapping[str, str] | None = None,
                     budget_key: str | None = None) -> tuple[int, str]:
    await throttle(ctx, spec, budget_key)
    return await ctx.http.get_text(url, headers=round_robin_headers(headers), timeout=ctx.settings.http_timeout_s)


def with_query(url: str, params: Mapping[str, Any]) -> str:
    clean = {k: v for k, v in params.items() if v not in (None, "")}
    if not clean:
        return url
    sep = "&" if "?" in url else "?"
    return url + sep + urllib.parse.urlencode(clean, doseq=True)


def plain(value: Any) -> str:
    return strip_html(as_str(value))
