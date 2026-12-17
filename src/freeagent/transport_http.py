"""Streamable HTTP トランスポート（asyncio.start_server の最小実装）。

- POST /mcp  : JSON-RPC（単体・batch）。initialize で Mcp-Session-Id を発行。
- GET  /mcp  : セッションの SSE 通知ストリーム（notifications/progress を流す）。
- DELETE /mcp: セッション終了。
- GET  /healthz: 死活確認の JSON（Host ガードのみ・Bearer 不要。認証情報は返さない）。
- ガード: Host / Origin（loopback のみ）と任意の Bearer トークン。
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

from .core.ctx import Ctx
from .protocol import MCPServer

_REASON = {200: "OK", 202: "Accepted", 204: "No Content", 400: "Bad Request", 401: "Unauthorized",
           403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed", 500: "Internal Server Error"}


class HttpTransport:
    def __init__(self, server: MCPServer, ctx: Ctx, host: str = "127.0.0.1", port: int = 8790) -> None:
        self.server = server
        self.ctx = ctx
        self.host = host
        self.port = port
        self.token = (ctx.env.get("FREEAGENT_HTTP_TOKEN") or "").strip()
        self.sessions: dict[str, asyncio.Queue[dict[str, Any]]] = {}
        self._srv: asyncio.AbstractServer | None = None
        self.bound_port = 0
        self._started = time.time()

    async def start(self) -> None:
        self._srv = await asyncio.start_server(self._handle_conn, self.host, self.port)
        addrs = self._srv.sockets or []
        self.bound_port = addrs[0].getsockname()[1] if addrs else self.port

    async def close(self) -> None:
        if self._srv is not None:
            self._srv.close()
            await self._srv.wait_closed()

    async def serve_forever(self) -> None:
        await self.start()
        assert self._srv is not None
        async with self._srv:
            await self._srv.serve_forever()

    # -- HTTP ヘルパー ---------------------------------------------------
    @staticmethod
    async def _read_request(reader: asyncio.StreamReader):
        line = await reader.readline()
        if not line:
            return None
        parts = line.decode("latin1").split()
        if len(parts) < 2:
            return None
        method, target = parts[0].upper(), parts[1]
        headers: dict[str, str] = {}
        while True:
            raw = await reader.readline()
            if raw in (b"\r\n", b"\n", b""):
                break
            k, _, v = raw.decode("latin1").partition(":")
            headers[k.strip().lower()] = v.strip()
        try:
            n = int(headers.get("content-length") or 0)
        except ValueError:
            n = 0
        body = await reader.readexactly(n) if n > 0 else b""
        return method, target, headers, body

    async def _write(self, writer: asyncio.StreamWriter, status: int, body: bytes = b"",
                     content_type: str = "application/json", extra: dict[str, str] | None = None) -> None:
        head = [f"HTTP/1.1 {status} {_REASON.get(status, 'OK')}",
                f"Content-Type: {content_type}", f"Content-Length: {len(body)}", "Connection: close"]
        for k, v in (extra or {}).items():
            head.append(f"{k}: {v}")
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin1") + body)
        try:
            await writer.drain()
        except (ConnectionError, OSError):
            pass

    def _allowed_hosts(self) -> set[str]:
        allowed = {"127.0.0.1", "localhost", "::1", "[::1]"}
        extra = (self.ctx.env.get("FREEAGENT_HTTP_ALLOW_HOST") or "").strip()
        if extra:
            allowed.add(extra.lower())
        return allowed

    def _host_ok(self, headers: dict[str, str]) -> bool:
        host = (headers.get("host") or "").strip().lower()
        hostname = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        return hostname in self._allowed_hosts()

    def health(self) -> dict[str, Any]:
        """死活確認用の最小情報（秘密・パス・在庫は含めない）。"""
        try:
            tools = len(self.server.tools_list().get("tools") or [])
        except Exception:  # noqa: BLE001
            tools = 0
        return {"ok": True, "name": self.server.name, "version": self.server.version, "tools": tools,
                "pid": os.getpid(), "uptime_s": round(time.time() - self._started, 1),
                "host": self.host, "port": self.bound_port or self.port, "sessions": len(self.sessions)}

    def _guard(self, headers: dict[str, str], path: str) -> int | None:
        if path != "/mcp":
            return 404
        allowed_hosts = self._allowed_hosts()
        if not self._host_ok(headers):
            return 403
        origin = (headers.get("origin") or "").strip()
        if origin:
            o = urlsplit(origin)
            if o.scheme not in ("http", "https") or (o.hostname or "").lower() not in allowed_hosts:
                return 403
        if self.token:
            if (headers.get("authorization") or "") != f"Bearer {self.token}":
                return 401
        return None

    # -- 接続処理 --------------------------------------------------------
    async def _handle_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            req = await asyncio.wait_for(self._read_request(reader), timeout=30.0)
            if req is None:
                return
            method, target, headers, body = req
            path = urlsplit(target).path
            if path == "/healthz":
                await self._handle_healthz(writer, method, headers)
                return
            bad = self._guard(headers, path)
            if bad is not None:
                await self._write(writer, bad, json.dumps({"error": _REASON.get(bad, "error")}).encode())
                return
            if method == "OPTIONS":
                await self._write(writer, 204, extra={"Allow": "POST, GET, DELETE, OPTIONS"})
                return
            if method == "DELETE":
                sid = headers.get("mcp-session-id") or ""
                self.sessions.pop(sid, None)
                await self._write(writer, 204)
                return
            if method == "GET":
                await self._serve_sse(reader, writer, headers)
                return
            if method != "POST":
                await self._write(writer, 405, b"")
                return
            await self._handle_post(writer, headers, body)
        except (asyncio.TimeoutError, ConnectionError, asyncio.IncompleteReadError):
            return
        except Exception as exc:  # noqa: BLE001
            try:
                await self._write(writer, 500, json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode())
            except Exception:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _handle_healthz(self, writer: asyncio.StreamWriter, method: str, headers: dict[str, str]) -> None:
        if not self._host_ok(headers):
            await self._write(writer, 403, b'{"error":"Forbidden"}')
            return
        if method not in ("GET", "HEAD"):
            await self._write(writer, 405, b"", extra={"Allow": "GET, HEAD"})
            return
        payload = json.dumps(self.health(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        await self._write(writer, 200, b"" if method == "HEAD" else payload)

    async def _handle_post(self, writer: asyncio.StreamWriter, headers: dict[str, str], body: bytes) -> None:
        try:
            msg = json.loads(body.decode("utf-8", "replace"))
        except Exception:
            await self._write(writer, 400, b'{"error":"invalid JSON"}')
            return
        sid = (headers.get("mcp-session-id") or "").strip()
        is_init = isinstance(msg, dict) and msg.get("method") == "initialize"
        if is_init:
            sid = uuid.uuid4().hex
            self.sessions[sid] = asyncio.Queue()
        elif sid and sid not in self.sessions:
            # サーバ再起動でクライアントが古い Mcp-Session-Id を握ったままでも、そのまま引き継ぐ。
            # 再初期化しないクライアント（Hermes gateway 等）でも再起動後に復帰できる。
            # loopback + Host/Origin ガード済みなので同じマシンのクライアントだけが到達する。
            self.sessions[sid] = asyncio.Queue()
        elif not sid:
            # stdio 互換のセッションなし POST は許可する（ステートレス呼び出し）
            sid = ""

        queue = self.sessions.get(sid)

        async def emit(note: dict[str, Any]) -> None:
            if queue is not None:
                await queue.put(note)

        if isinstance(msg, list):
            replies: list[Any] = []
            for item in msg:
                if isinstance(item, dict):
                    replies.append(await self.server.handle_request(item, emit))
                else:
                    replies.append(_invalid())
            out = [r for r in replies if r is not None]
            payload: Any = out if out else None
        elif isinstance(msg, dict):
            payload = await self.server.handle_request(msg, emit)
        else:
            payload = _invalid()
        if payload is None:
            await self._write(writer, 202, b"", extra={"Mcp-Session-Id": sid} if sid else None)
            return
        extra = {"Mcp-Session-Id": sid} if sid else None
        await self._write(writer, 200, json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                          extra=extra)

    async def _serve_sse(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                         headers: dict[str, str]) -> None:
        sid = (headers.get("mcp-session-id") or "").strip()
        if not sid:
            await self._write(writer, 400, b'{"error":"unknown session"}')
            return
        queue = self.sessions.setdefault(sid, asyncio.Queue())
        head = ("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\n"
                "Connection: close\r\nMcp-Session-Id: " + sid + "\r\n\r\n")
        writer.write(head.encode("latin1"))
        await writer.drain()
        try:
            while True:
                note = await queue.get()
                data = json.dumps(note, ensure_ascii=False, separators=(",", ":"))
                writer.write(("event: message\ndata: " + data + "\n\n").encode("utf-8"))
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError, OSError):
            return


def _invalid() -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
