"""stdio トランスポート: 1 行 1 JSON-RPC。遅い呼び出しは並列に、終了時は回収してから抜ける。"""
from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from .protocol import MCPServer


async def serve_stdio(server: MCPServer) -> None:
    write_lock = asyncio.Lock()
    pending: set[asyncio.Task[Any]] = set()

    async def emit(msg: dict[str, Any]) -> None:
        line = json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n"
        async with write_lock:
            sys.stdout.write(line)
            sys.stdout.flush()

    async def dispatch(msg: Any) -> None:
        if isinstance(msg, list):
            replies = []
            for item in msg:
                replies.append(await server.handle_request(item, emit) if isinstance(item, dict) else
                               await server.handle(item, emit))
            rep = [r for r in replies if r is not None]
            if rep:
                await emit(rep if len(msg) > 1 else rep[0])
            return
        if not isinstance(msg, dict):
            await emit({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            return
        reply = await server.handle_request(msg, emit)
        if reply is not None:
            await emit(reply)

    while True:
        line = await asyncio.to_thread(sys.stdin.buffer.readline)
        if not line:
            break
        if not line.strip():
            continue
        try:
            msg = json.loads(line.decode("utf-8", "replace"))
        except Exception:
            await emit({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        task = asyncio.create_task(dispatch(msg))
        pending.add(task)
        task.add_done_callback(pending.discard)

    if pending:
        await asyncio.gather(*list(pending), return_exceptions=True)
