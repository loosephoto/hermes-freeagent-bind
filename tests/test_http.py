"""HTTP トランスポート: セッション・ガード（Origin/Host/トークン）・tools/list。"""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import unittest
import urllib.error
import urllib.request

from freeagent.protocol import MCPServer
from freeagent.transport_http import HttpTransport
from tests.helpers import cleanup, make_ctx


def _get(port: int, path: str, headers: dict | None = None, method: str = "GET"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, headers=headers or {})
    resp = conn.getresponse()
    data = resp.read().decode("utf-8", "replace")
    out = (resp.status, dict(resp.getheaders()), data)
    conn.close()
    return out


def _post(port: int, body, headers: dict | None = None):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    h.update(headers or {})
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=json.dumps(body).encode(), headers=h,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers.get("Mcp-Session-Id"), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.headers.get("Mcp-Session-Id"), exc.read().decode("utf-8", "replace")
        finally:
            exc.close()


class HttpTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        self.server = MCPServer(self.ctx)
        self.transport = HttpTransport(self.server, self.ctx, host="127.0.0.1", port=0)
        await self.transport.start()
        self.port = self.transport.bound_port
        self.addCleanup(lambda: asyncio.get_event_loop().create_task(self.transport.close()))

    async def test_initialize_session_and_tools_list(self) -> None:
        status, sid, body = await asyncio.to_thread(_post, self.port, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
        })
        self.assertEqual(status, 200)
        self.assertTrue(sid)
        data = json.loads(body)
        self.assertEqual(data["result"]["serverInfo"]["name"], "hermes-freeagent-bind")
        status2, _, body2 = await asyncio.to_thread(_post, self.port,
                                                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                                                    {"Mcp-Session-Id": sid})
        self.assertEqual(status2, 200)
        self.assertEqual(len(json.loads(body2)["result"]["tools"]), 14)

    async def test_notification_gets_202(self) -> None:
        status, sid, _ = await asyncio.to_thread(_post, self.port, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        status2, _, body = await asyncio.to_thread(_post, self.port,
                                                   {"jsonrpc": "2.0", "method": "notifications/initialized"},
                                                   {"Mcp-Session-Id": sid})
        self.assertEqual(status2, 202)
        self.assertEqual(body, "")

    async def test_stale_session_id_is_adopted_after_restart(self) -> None:
        # サーバ再起動後、クライアントが古い Mcp-Session-Id のまま tools/list を送っても
        # 400 にせず、そのセッション ID を引き継いで応答する（Hermes gateway は再初期化しない）。
        status, resp_sid, body = await asyncio.to_thread(
            _post, self.port, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {"Mcp-Session-Id": "stale-session-abc"})
        self.assertEqual(status, 200)
        self.assertEqual(resp_sid, "stale-session-abc")
        self.assertEqual(len(json.loads(body)["result"]["tools"]), 14)
        self.assertIn("stale-session-abc", self.transport.sessions)

    async def test_origin_and_host_guard(self) -> None:
        body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
        st, _, _ = await asyncio.to_thread(_post, self.port, body, {"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        st2, _, _ = await asyncio.to_thread(_post, self.port, body, {"Origin": "http://localhost:9120"})
        self.assertEqual(st2, 200)

        def bad_host() -> int:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("POST", "/mcp", body=json.dumps(body), headers={"Host": "evil.example", "Content-Type": "application/json"})
            resp = conn.getresponse()
            out = resp.status
            conn.close()
            return out

        self.assertEqual(await asyncio.to_thread(bad_host), 403)

    async def test_unknown_path_404(self) -> None:
        def req() -> int:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", "/nope")
            resp = conn.getresponse()
            out = resp.status
            conn.close()
            return out

        self.assertEqual(await asyncio.to_thread(req), 404)

    async def test_healthz_ok_and_guards(self) -> None:
        status, headers, body = await asyncio.to_thread(_get, self.port, "/healthz")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers.get("Content-Type", headers.get("content-type", "")))
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertEqual(data["name"], "hermes-freeagent-bind")
        self.assertEqual(data["tools"], 14)
        self.assertIsInstance(data["pid"], int)
        self.assertEqual(data["port"], self.port)
        self.assertGreaterEqual(data["uptime_s"], 0)
        # Host ガードは /healthz にも効く
        st2, _, _ = await asyncio.to_thread(_get, self.port, "/healthz", {"Host": "evil.example"})
        self.assertEqual(st2, 403)
        # GET / HEAD 以外は 405
        st3, _, _ = await asyncio.to_thread(_get, self.port, "/healthz", None, "POST")
        self.assertEqual(st3, 405)
        st4, _, body4 = await asyncio.to_thread(_get, self.port, "/healthz", None, "HEAD")
        self.assertEqual(st4, 200)
        self.assertEqual(body4, "")

    async def test_session_scoped_cancel_does_not_hit_other_session(self) -> None:
        from freeagent.tools import TOOLS
        tool = TOOLS["freeagent_diagnose"]
        started = {"s1": asyncio.Event(), "s2": asyncio.Event()}
        release = asyncio.Event()
        orig = tool.handler

        async def slow(args, ctx):
            tag = args.get("run", "")
            if tag in started:
                started[tag].set()
            await release.wait()
            return {"window_days": 7, "filters": {}, "total": 0, "errors": 0, "by_error_class": {},
                    "by_model": {}, "latency_ms": {"p50": None, "p90": None, "max": None},
                    "recent_failures": [], "advice": {"kind": "no_data", "advice": "ok"}}

        object.__setattr__(tool, "handler", slow)
        try:
            async def noop(_m):
                return None

            t1 = asyncio.create_task(self.server.handle_request(
                {"jsonrpc": "2.0", "id": 99, "method": "tools/call",
                 "params": {"name": "freeagent_diagnose", "arguments": {"run": "s1"}}},
                noop, session_id="sess-A"))
            t2 = asyncio.create_task(self.server.handle_request(
                {"jsonrpc": "2.0", "id": 99, "method": "tools/call",
                 "params": {"name": "freeagent_diagnose", "arguments": {"run": "s2"}}},
                noop, session_id="sess-B"))
            await asyncio.wait_for(asyncio.gather(started["s1"].wait(), started["s2"].wait()), 3.0)
            # sess-A の id=99 だけキャンセルしても sess-B の id=99 は生き残る
            await self.server.handle_request(
                {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}},
                noop, session_id="sess-A")
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(t1, 3.0)
            release.set()
            r2 = await asyncio.wait_for(t2, 3.0)
            self.assertFalse(r2["result"]["isError"])
        finally:
            object.__setattr__(tool, "handler", orig)

    async def test_delete_closes_sse_and_removes_session(self) -> None:
        _, sid, _ = await asyncio.to_thread(_post, self.port, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.addCleanup(writer.close)
        crlf = "\x0d\x0a"
        writer.write((f"GET /mcp HTTP/1.1{crlf}Host: 127.0.0.1:{self.port}{crlf}Mcp-Session-Id: {sid}{crlf}{crlf}").encode())
        await writer.drain()
        header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3.0)
        self.assertIn(b"200 OK", header)
        st, _, _ = await asyncio.to_thread(_get, self.port, "/mcp", {"Mcp-Session-Id": sid}, "DELETE")
        self.assertEqual(st, 204)
        self.assertNotIn(sid, self.transport.sessions)
        eof = await asyncio.wait_for(reader.read(64), 3.0)
        self.assertEqual(eof, b"")

    async def test_session_ttl_sweep(self) -> None:
        now = [1000.0]
        self.ctx.clock = lambda: now[0]
        _, sid, _ = await asyncio.to_thread(_post, self.port, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertIn(sid, self.transport.sessions)
        now[0] = 1000.0 + self.ctx.settings.http_session_ttl_s + 5.0
        swept = self.transport.sweep_sessions()
        self.assertEqual(swept, 1)
        self.assertNotIn(sid, self.transport.sessions)

    async def test_ipv6_host_guard_and_sse_handshake_failure_no_leak(self) -> None:
        # M-7: [::1]:port は許可し、不正 Host は 403
        self.assertTrue(self.transport._host_ok({"host": "[::1]:8791"}))
        self.assertTrue(self.transport._host_ok({"host": "[::1]"}))
        self.assertTrue(self.transport._host_ok({"host": "127.0.0.1:8791"}))
        self.assertFalse(self.transport._host_ok({"host": "[::1]:evil"}))
        self.assertFalse(self.transport._host_ok({"host": "[::1"}))
        self.assertFalse(self.transport._host_ok({"host": "evil.example:8791"}))

        # M-6: SSE ハンドシェイク書き込み失敗でも _session_sse がリークせず TTL 回収できる
        class FailingWriter:
            def write(self, _data: bytes) -> None:
                pass

            async def drain(self) -> None:
                raise ConnectionResetError("handshake drop")

        now = [2000.0]
        self.ctx.clock = lambda: now[0]
        await self.transport._serve_sse(None, FailingWriter(), {"mcp-session-id": "s-drop"})  # type: ignore[arg-type]
        self.assertNotIn("s-drop", self.transport._session_sse)
        now[0] = 2000.0 + self.ctx.settings.http_session_ttl_s + 5.0
        self.assertGreaterEqual(self.transport.sweep_sessions(), 1)
        self.assertNotIn("s-drop", self.transport.sessions)


class HttpTokenTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx(env_extra={"FREEAGENT_HTTP_TOKEN": "s3cret"})
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        self.server = MCPServer(self.ctx)
        self.transport = HttpTransport(self.server, self.ctx, host="127.0.0.1", port=0)
        await self.transport.start()
        self.port = self.transport.bound_port
        self.addCleanup(lambda: asyncio.get_event_loop().create_task(self.transport.close()))

    async def test_token_required(self) -> None:
        body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
        st, _, _ = await asyncio.to_thread(_post, self.port, body)
        self.assertEqual(st, 401)
        st2, _, _ = await asyncio.to_thread(_post, self.port, body, {"Authorization": "Bearer s3cret"})
        self.assertEqual(st2, 200)

    async def test_healthz_does_not_require_token(self) -> None:
        st, _, body = await asyncio.to_thread(_get, self.port, "/healthz")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["ok"])


if __name__ == "__main__":
    unittest.main()
