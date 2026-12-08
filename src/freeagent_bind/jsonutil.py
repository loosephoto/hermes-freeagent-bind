"""JSON の入出力を 1 か所に寄せたヘルパー（標準ライブラリのみ・server に依存しない）。

実測で見つかった 3 つの穴を塞ぐのが目的:

* `json.dumps` は既定で `NaN` / `Infinity` を**そのまま出す**。JSON として不正なので、厳格なクライアントは
  応答行ごと捨てる（接続が固まる）。→ `dumps` は `allow_nan=False` で試し、落ちたら `null` に直す。
* 上流の JSON に孤立サロゲート（`"\\ud83d"` 単独）が混ざると、`ensure_ascii=False` の文字列は
  UTF-8 に符号化できず `UnicodeEncodeError` になる。stdio では応答が黙って失われる。
  → `dumps` は U+FFFD に置き換える（速い経路は正規表現 1 回の走査だけ）。
* モデルの返答から JSON を取り出すとき、貪欲な `\\{.*\\}` は「`{...}` のあとに別の `{`」で全体が
  不正になる。→ `extract_object` は各 `{` から `raw_decode` を試し、最初の dict を返す。
"""
from __future__ import annotations

import json
import math
import re
from typing import Any

_SURROGATE = re.compile("[\ud800-\udfff]")
_DECODER = json.JSONDecoder(strict=False)
_FENCE_JSON_RE = re.compile(r"```(?:json|jsonc)?\s*(.*?)```", re.I | re.S)


def _clean(value: Any, _seen: set[int] | None = None) -> Any:
    """NaN / ±Infinity → None、孤立サロゲート → U+FFFD（新しい構造を返す。入力は変えない）。"""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _SURROGATE.sub("\ufffd", value)
    if isinstance(value, (dict, list, tuple)):
        seen = set() if _seen is None else _seen
        oid = id(value)
        if oid in seen:
            raise ValueError("Circular reference detected")
        seen.add(oid)
        try:
            if isinstance(value, dict):
                return {(_SURROGATE.sub("\ufffd", k) if isinstance(k, str) else k): _clean(v, seen)
                        for k, v in value.items()}
            return [_clean(v, seen) for v in value]
        finally:
            seen.discard(oid)
    return value


def dumps(obj: Any, **kwargs: Any) -> str:
    """厳密な JSON 文字列を返す（既定 `ensure_ascii=False`・UTF-8 に必ず符号化できる）。

    速い経路は `json.dumps(..., allow_nan=False)` 1 回＋非 ASCII のときだけサロゲート走査 1 回。
    不正値（NaN・孤立サロゲート）があったときだけ全体を走査して直す。
    """
    kwargs.setdefault("ensure_ascii", False)
    try:
        text = json.dumps(obj, allow_nan=False, **kwargs)
    except ValueError:                      # NaN / Infinity（`allow_nan=False` が投げる）
        return json.dumps(_clean(obj), allow_nan=False, **kwargs)
    if not kwargs["ensure_ascii"] and not text.isascii() and _SURROGATE.search(text):
        return json.dumps(_clean(obj), allow_nan=False, **kwargs)
    return text


def deep_copy(value: Any) -> Any:
    """JSON で表せる値の複製（`json.loads(json.dumps(x))` の置き換え）。

    文字列・数値・真偽・None は不変なので共有し、dict / list だけを作り直す。往復のシリアライズより
    速く、NaN・サロゲートでも落ちない（`json` を通さないので値は変わらない）。
    """
    if isinstance(value, dict):
        return {k: deep_copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [deep_copy(v) for v in value]
    return value


def _strip_trailing_commas(text: str) -> str:
    """文字列リテラル外の末尾カンマ（`,}` / `,]`）だけを安全に取り除く。"""
    out: list[str] = []
    in_str = False
    escaped = False
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _slice_balanced_object(source: str, start: int) -> str | None:
    """`start` の `{` から対応する `}` までの部分文字列を返す（文字列リテラル内の括弧は無視）。"""
    depth = 0
    in_str = False
    escaped = False
    for idx in range(start, len(source)):
        ch = source[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start:idx + 1]
    return None


def _scan_objects(source: str, expected_low: set[str] | None, *, max_attempts: int = 64) -> tuple[dict | None, dict | None]:
    """`source` 内の `{` から順に JSON オブジェクトを走査し、(期待キー一致, 最初の非空 dict) を返す。"""
    first_non_empty: dict | None = None
    pos = source.find("{")
    attempts = 0
    while pos != -1 and attempts < max_attempts:
        attempts += 1
        obj = None
        try:
            obj, _end = _DECODER.raw_decode(source, pos)
        except (ValueError, RecursionError):
            candidate = _slice_balanced_object(source, pos)
            if candidate and "," in candidate:
                repaired = _strip_trailing_commas(candidate)
                if repaired != candidate:
                    try:
                        obj = _DECODER.decode(repaired)
                    except (ValueError, RecursionError):
                        obj = None
        if isinstance(obj, dict) and obj:
            if expected_low is not None:
                if any(isinstance(k, str) and k.lower() in expected_low for k in obj):
                    return obj, first_non_empty or obj
                if first_non_empty is None:
                    first_non_empty = obj
            else:
                return obj, obj
        pos = source.find("{", pos + 1)
    return None, first_non_empty


def extract_object(text: str | None, *, expected_keys: tuple[str, ...] | set[str] | list[str] | None = None) -> dict:
    """文章に埋まった JSON オブジェクト（dict）を返す。無ければ `{}`。

    コードフェンス・前置き・末尾の補足に `{` `}` が混ざっても、**各 `{` から順に** `raw_decode` を
    試す。文字列内の生改行（`strict=False`）と末尾カンマ（`,}` / `,]`）も救済する。
    `expected_keys` を渡すと、該当キーを 1 つ以上持つオブジェクトを優先し、コードフェンス内の
    JSON を先に探索する。配列や文字列だけの JSON は dict ではないので飛ばす。
    """
    if not isinstance(text, str) or "{" not in text:
        return {}
    expected_low = {k.lower() for k in expected_keys if isinstance(k, str)} if expected_keys else None
    fallback: dict | None = None
    if "```" in text:
        for match in _FENCE_JSON_RE.finditer(text):
            block = match.group(1)
            if "{" not in block:
                continue
            matched, first = _scan_objects(block, expected_low)
            if matched is not None:
                return matched
            if fallback is None and first is not None:
                fallback = first
    matched, first = _scan_objects(text, expected_low)
    if matched is not None:
        return matched
    return fallback if fallback is not None else (first if first is not None else {})


def loads_safe(raw: str | bytes | None, default: Any = None) -> Any:
    """不正・空・BOM 付き・深すぎる入れ子（`RecursionError`）でも例外を出さず `default` を返す。"""
    if raw is None or not raw:
        return default
    try:
        if isinstance(raw, bytes):
            if raw.startswith(b"\xef\xbb\xbf"):
                raw = raw[3:]
            return json.loads(raw)
        if isinstance(raw, str) and raw.startswith("\ufeff"):
            raw = raw[1:]
        return json.loads(raw)
    except (ValueError, RecursionError, TypeError):
        return default
