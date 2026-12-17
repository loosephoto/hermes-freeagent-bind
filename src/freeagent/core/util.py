"""小さな値変換ヘルパー（stdlib のみ）。"""
from __future__ import annotations

import json
import math
import time
from typing import Any


def dumps(obj: Any) -> str:
    """JSON 文字列。失敗時は str() に退避して例外を漏らさない。"""
    try:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    except Exception:
        return json.dumps(str(obj), ensure_ascii=False)


def as_str(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        return value
    return default


def as_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        if isinstance(value, bool):
            out = int(value)
        elif isinstance(value, (int, float)):
            out = int(value)
        elif isinstance(value, str) and value.strip():
            out = int(float(value.strip()))
        else:
            out = default
    except (TypeError, ValueError, OverflowError):
        out = default
    return max(lo, min(hi, out))


def as_float(value: Any, default: float) -> float:
    try:
        if isinstance(value, bool):
            return default
        if isinstance(value, (int, float)):
            out = float(value)
        elif isinstance(value, str) and value.strip():
            out = float(value.strip())
        else:
            return default
        return out if math.isfinite(out) else default
    except (TypeError, ValueError, OverflowError):
        return default


def as_flag(value: Any, default: bool = False) -> bool:
    """bool / 文字列の真偽を読む。None は default を返す（呼び出し側で未指定を区別する）。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "はい", "有効")
    return default


def as_str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif item is not None and not isinstance(item, (dict, list)):
                out.append(str(item))
        return out
    return []


def truncate(text: Any, limit: int) -> str:
    s = text if isinstance(text, str) else ("" if text is None else str(text))
    if limit <= 0 or len(s) <= limit:
        return s
    return s[: max(0, limit - 1)] + "…"


def now_ts() -> float:
    return time.time()


def iso_utc(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ts() if ts is None else ts))


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    pos = q * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)
