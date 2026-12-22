"""MCP の JSON-RPC ハンドラ（トランスポート非依存）。"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from . import __version__
from .core.ctx import CallScope, Ctx, new_run_id, use_scope
from .core.runner import Coalescer
from .core.util import dumps, truncate
from .render import render
from .tools import TOOLS

Emit = Callable[[dict[str, Any]], Awaitable[None]]

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "hermes-freeagent-bind: 推論・知識検索・思考台帳のための MCP サーバー。"
    "ツールの description に使い分けを書いてあります。"
)


def _error(mid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


class MCPServer:
    def __init__(self, ctx: Ctx, name: str = "hermes-freeagent-bind", version: str = __version__) -> None:
        self.ctx = ctx
        self.name = name
        self.version = version
        self._active: dict[tuple[str, Any], asyncio.Task[Any]] = {}

    def cancel_session(self, session_id: str) -> int:
        """指定セッションに紐づく実行中リクエストだけをキャンセルする。"""
        count = 0
        for (sid, _mid), task in list(self._active.items()):
            if sid == session_id and not task.done():
                task.cancel()
                count += 1
        return count

    # -- tools/list -----------------------------------------------------
    def tools_list(self) -> dict[str, Any]:
        return {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                          for t in TOOLS.values()]}

    # -- tools/call -----------------------------------------------------
    async def _call_tool(self, params: dict[str, Any], emit: Emit) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        tool = TOOLS.get(name) if isinstance(name, str) else None
        if tool is None:
            data = {"error": f"未知のツール: {name}", "unknown_tool": True,
                    "next_action": {"kind": "error", "advice": "tools/list でツール名を確認してください"}}
            return {"content": [{"type": "text", "text": f"未知のツール: {name}"}],
                    "structuredContent": data, "isError": True}

        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        token = meta.get("progressToken")
        sink = None
        if token is not None:
            async def sink(done: float, total: float, message: str | None = None) -> None:  # type: ignore[misc]
                p: dict[str, Any] = {"progressToken": token, "progress": done, "total": total}
                if message:
                    p["message"] = message
                await emit({"jsonrpc": "2.0", "method": "notifications/progress", "params": p})

        loop = asyncio.get_running_loop()
        budget = self.ctx.settings.call_budget_s
        deadline = (loop.time() + budget) if budget > 0 else None
        card = str(args.get("card") or args.get("card_id") or "").strip()
        swarm = str(args.get("swarm") or args.get("swarm_id") or args.get("root_id") or "").strip()
        if card and not swarm:
            try:
                hit = self.ctx.store.swarm_for_card(card)
                if hit and hit.get("swarm_id"):
                    swarm = str(hit["swarm_id"])
            except Exception:  # noqa: BLE001
                pass
        scope = CallScope(run_id=new_run_id(), tool=tool.name, deadline=deadline, progress=sink,
                          swarm=swarm, card=card, extra={"coalescer": Coalescer()})
        with use_scope(scope):
            try:
                if deadline is not None:
                    async with asyncio.timeout_at(deadline):
                        data = await tool.handler(args, self.ctx)
                else:
                    data = await tool.handler(args, self.ctx)
            except TimeoutError:
                data = {"error": f"呼び出しの予算 {budget:g} 秒を超過しました", "timed_out": True}
            except asyncio.CancelledError:
                data = {"error": "キャンセルされました", "cancelled": True}
                raise
            except Exception as exc:  # noqa: BLE001 - ツールは例外を漏らさない
                data = {"error": f"internal error: {type(exc).__name__}: {exc}"}
        if not isinstance(data, dict):
            data = {"error": f"internal error: handler returned {type(data).__name__}"}
        is_error = bool(data.get("error"))
        render_failed = False
        try:
            text = render(tool.name, data)
        except Exception as exc:  # noqa: BLE001
            data["render_error"] = f"{type(exc).__name__}: {exc}"
            is_error = True
            render_failed = True
            text = (f"⚠️ 表示の生成に失敗しました（{type(exc).__name__}: {exc}）。"
                    "結果は structuredContent に入っています。\n" + truncate(dumps(data), 2000))
        if data.get("coalesced_calls") and not render_failed:
            text += f"\n※ 同じ呼び出しが {data['coalesced_calls']} 件あり、上流へは 1 回だけ流しました（同じ結果を配っています）"
        return {"content": [{"type": "text", "text": text}], "structuredContent": data, "isError": is_error}

    # -- メッセージ全体 --------------------------------------------------
    async def handle(self, msg: Any, emit: Emit, session_id: str = "") -> dict[str, Any] | None:
        if not isinstance(msg, dict):
            return _error(None, -32600, "Invalid Request")
        method = msg.get("method")
        mid = msg.get("id")
        has_id = "id" in msg and mid is not None
        if not isinstance(method, str):
            return _error(mid, -32600, "Invalid Request") if has_id else None
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        if not has_id:
            if method == "notifications/cancelled":
                rid = params.get("requestId")
                task = self._active.get((session_id, rid))
                if task is not None and not task.done():
                    task.cancel()
            return None

        if method == "initialize":
            offered = params.get("protocolVersion")
            pv = offered if offered in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": pv,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version},
                "instructions": INSTRUCTIONS,
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": self.tools_list()}
        if method == "tools/call":
            result = await self._call_tool(params, emit)
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"resources": []}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"prompts": []}}
        return _error(mid, -32601, f"Method not found: {method}")

    async def handle_request(self, msg: dict[str, Any], emit: Emit, session_id: str = "") -> dict[str, Any] | None:
        """リクエストをセッション単位で登録し、notifications/cancelled で他セッションと衝突せず止められるようにする。"""
        mid = msg.get("id") if isinstance(msg, dict) else None
        if mid is None:
            return await self.handle(msg, emit, session_id=session_id)
        key = (session_id, mid)
        task = asyncio.current_task()
        if task is not None:
            self._active[key] = task
        try:
            return await self.handle(msg, emit, session_id=session_id)
        finally:
            if self._active.get(key) is task:
                self._active.pop(key, None)
