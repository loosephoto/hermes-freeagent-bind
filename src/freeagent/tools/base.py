"""ツール定義の共通型。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from ..core.ctx import Ctx

Handler = Callable[[dict[str, Any], Ctx], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Handler


def schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        out["required"] = required
    return out


def S(desc: str = "", **extra: Any) -> dict[str, Any]:
    """string プロパティの短縮。"""
    d: dict[str, Any] = {"type": "string"}
    if desc:
        d["description"] = desc
    d.update(extra)
    return d


def I(desc: str = "", **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"type": "integer"}
    if desc:
        d["description"] = desc
    d.update(extra)
    return d


def B(desc: str = "", **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"type": "boolean"}
    if desc:
        d["description"] = desc
    d.update(extra)
    return d


def A(desc: str = "", **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"type": "array", "items": {"type": "string"}}
    if desc:
        d["description"] = desc
    d.update(extra)
    return d
