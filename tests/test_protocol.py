"""protocol: MCP ハンドリング・進捗通知・stdio の実プロセス往復。"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from freeagent import __version__
from freeagent.protocol import MCPServer
from tests.helpers import CATALOG, cleanup, make_ctx, openai_ok

ROOT = Path(__file__).resolve().parent.parent
SRC = str(ROOT / "src")


class ProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        self.server = MCPServer(self.ctx)
        self.emitted: list[dict] = []

    async def emit(self, msg: dict) -> None:
        self.emitted.append(msg)

    async def test_initialize_and_tools_list(self) -> None:
        init = await self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                         "params": {"protocolVersion": "2025-06-18"}}, self.emit)
        res = init["result"]
        self.assertEqual(res["protocolVersion"], "2025-06-18")
        self.assertEqual(res["serverInfo"]["name"], "hermes-freeagent-bind")
        self.assertIn("tools", res["capabilities"])
        # 未知の版は最新に対応付ける
        init2 = await self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "initialize",
                                          "params": {"protocolVersion": "1999-01-01"}}, self.emit)
        self.assertEqual(init2["result"]["protocolVersion"], "2025-06-18")
        tl = await self.server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, self.emit)
        names = [t["name"] for t in tl["result"]["tools"]]
        self.assertEqual(len(names), 14)
        self.assertIn("freeagent_think", names)
        self.assertIn("freeagent_swarm", names)
        self.assertTrue(all(t["description"] and t["inputSchema"]["type"] == "object" for t in tl["result"]["tools"]))

    async def test_unknown_method_and_tool(self) -> None:
        r = await self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "nope"}, self.emit)
        self.assertEqual(r["error"]["code"], -32601)
        r = await self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                      "params": {"name": "freeagent_nope", "arguments": {}}}, self.emit)
        self.assertTrue(r["result"]["isError"])
        self.assertTrue(r["result"]["structuredContent"]["unknown_tool"])

    async def test_tool_call_returns_content_and_structured(self) -> None:
        r = await self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": "freeagent_ask",
                                                 "arguments": {"prompt": "hi", "model": "nous/m1:free"}}}, self.emit)
        self.assertFalse(r["result"]["isError"])
        self.assertEqual(r["result"]["structuredContent"]["answer"], "pong")
        self.assertIn("pong", r["result"]["content"][0]["text"])

    async def test_progress_notifications_only_with_token(self) -> None:
        args = {"items": ["a", "b"], "instruction": "do", "model": "nous/m1:free"}
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 200, openai_ok("ok"))]
        r = await self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": "freeagent_map", "arguments": args,
                                                 "_meta": {"progressToken": "tok-1"}}}, self.emit)
        self.assertFalse(r["result"]["isError"])
        prog = [e for e in self.emitted if e.get("method") == "notifications/progress"]
        self.assertEqual(len(prog), 2)
        self.assertEqual(prog[0]["params"]["progressToken"], "tok-1")
        self.assertEqual(prog[-1]["params"]["total"], 2.0)
        # トークン無しでは 1 件も送らない
        self.emitted.clear()
        await self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                  "params": {"name": "freeagent_map", "arguments": args}}, self.emit)
        self.assertEqual([e for e in self.emitted if e.get("method") == "notifications/progress"], [])

    async def test_handler_exception_is_contained(self) -> None:
        from freeagent.tools import TOOLS
        tool = TOOLS["freeagent_diagnose"]

        async def boom(args, ctx):
            raise RuntimeError("kaboom")

        orig = tool.handler
        object.__setattr__(tool, "handler", boom)
        try:
            r = await self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                          "params": {"name": "freeagent_diagnose", "arguments": {}}}, self.emit)
        finally:
            object.__setattr__(tool, "handler", orig)
        self.assertTrue(r["result"]["isError"])
        self.assertIn("internal error: RuntimeError: kaboom", r["result"]["structuredContent"]["error"])

    async def test_stdio_subprocess_roundtrip(self) -> None:
        tmp = tempfile.mkdtemp(prefix="fa2-stdio-")
        self.addCleanup(lambda: cleanup(tmp))
        env = dict(os.environ)
        env.update({"PYTHONPATH": SRC, "FREEAGENT_STATE_DIR": tmp, "FREEAGENT_PROVIDER_ORDER": "nous",
                    "PYTHONUTF8": "1"})
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "freeagent", "stdio",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
        )

        async def rpc(msg: dict) -> dict:
            assert proc.stdin and proc.stdout
            proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()
            line = await asyncio.wait_for(proc.stdout.readline(), 30)
            return json.loads(line.decode("utf-8"))

        try:
            r1 = await rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "test", "version": "0"}}})
            self.assertEqual(r1["result"]["serverInfo"]["version"], __version__)
            assert proc.stdin
            proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            await proc.stdin.drain()
            r2 = await rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            self.assertEqual(len(r2["result"]["tools"]), 14)
            r3 = await rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "freeagent_diagnose", "arguments": {"days": 1}}})
            self.assertFalse(r3["result"]["isError"])
            self.assertEqual(r3["result"]["structuredContent"]["total"], 0)
        finally:
            if proc.stdin:
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 15)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
