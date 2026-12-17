"""ツールレジストリ。名前 → Tool の辞書（順序は下の並び・13 本）。"""
from __future__ import annotations

from . import admit, agent, ask, consult, delegate, knowledge, models, think
from .base import Tool

_ALL = [think.TOOL, *ask.TOOLS, *knowledge.TOOLS, *models.TOOLS, consult.TOOL, agent.TOOL,
        delegate.TOOL, admit.TOOL]
TOOLS: dict[str, Tool] = {t.name: t for t in _ALL}
