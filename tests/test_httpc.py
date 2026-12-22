"""httpc: 接続予算の共有（bounded_connect）と http.client 実装の実サーバ検証。"""
from __future__ import annotations

import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from freeagent.core.httpc import UrllibHttp, bounded_connect, with_query


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass

    def _send(self, status: int, body: bytes, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/json"):
            self._send(200, json.dumps({"ok": True, "q": self.path}).encode())
        elif self.path == "/slow":
            time.sleep(1.2)
            self._send(200, b'{"slow": true}')
        elif self.path == "/redirect":
            self._send(302, b"", extra={"Location": "/json?from=redirect"})
        elif self.path == "/headers":
            self._send(200, json.dumps({
                "ua": self.headers.get("User-Agent"),
                "ae": self.headers.get("Accept-Encoding"),
                "auth": self.headers.get("Authorization"),
                "cookie": self.headers.get("Cookie"),
            }).encode())
        elif self.path.startswith("/redir-to?url="):
            target = self.path.split("/redir-to?url=", 1)[1]
            self._send(302, b"", extra={"Location": target})
        else:
            self._send(404, b'{"error": "nf"}')

    def do_POST(self) -> None:  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(n) or b"{}")
        self._send(200, json.dumps({"echo": payload, "ctype": self.headers.get("Content-Type")}).encode())


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        pass  # タイムアウトしたテストでサーバ側の書き込み失敗を黙らせる


class _Server:
    def __enter__(self) -> "_Server":
        self.httpd = _QuietServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.port}"
        return self

    def __exit__(self, *a) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class UrllibHttpTest(unittest.IsolatedAsyncioTestCase):
    async def test_get_json_post_json_redirect_and_headers(self) -> None:
        with _Server() as srv:
            http = UrllibHttp(connect_timeout=2.0)
            st, body = await http.get_json(srv.url + "/json?a=1")
            self.assertEqual(st, 200)
            self.assertEqual(body, {"ok": True, "q": "/json?a=1"})
            st2, body2 = await http.post_json(srv.url + "/echo", {"x": 1})
            self.assertEqual(st2, 200)
            self.assertEqual(body2["echo"], {"x": 1})
            self.assertEqual(body2["ctype"], "application/json")
            st3, body3 = await http.get_json(srv.url + "/redirect")
            self.assertEqual(st3, 200)
            self.assertEqual(body3["q"], "/json?from=redirect")
            st4, hdrs = await http.get_json(srv.url + "/headers")
            self.assertEqual(st4, 200)
            self.assertTrue(str(hdrs["ua"]).startswith("hermes-freeagent-bind"))
            self.assertEqual(hdrs["ae"], "identity")
            st5, _ = await http.get_text(srv.url + "/missing")
            self.assertEqual(st5, 404)

    async def test_redirect_strips_sensitive_headers_cross_origin_only(self) -> None:
        with _Server() as srv1, _Server() as srv2:
            http = UrllibHttp(connect_timeout=2.0)
            hdr = {"Authorization": "Bearer secret-tok", "Cookie": "sid=abc"}
            # 同一オリジン（同一ホスト・同一ポート）リダイレクトでは保持
            st_same, body_same = await http.get_json(srv1.url + f"/redir-to?url={srv1.url}/headers", headers=hdr)
            self.assertEqual(st_same, 200)
            self.assertEqual(body_same["auth"], "Bearer secret-tok")
            self.assertEqual(body_same["cookie"], "sid=abc")
            # 別オリジン（別ポート / 別ホスト）リダイレクトでは Authorization / Cookie を除去
            st_cross, body_cross = await http.get_json(srv1.url + f"/redir-to?url={srv2.url}/headers", headers=hdr)
            self.assertEqual(st_cross, 200)
            self.assertIsNone(body_cross["auth"])
            self.assertIsNone(body_cross["cookie"])

    async def test_read_timeout_raises_timeout_error(self) -> None:
        with _Server() as srv:
            http = UrllibHttp(connect_timeout=2.0)
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                await http.get_json(srv.url + "/slow", timeout=0.3)
            self.assertLess(time.monotonic() - t0, 1.0)

    async def test_connection_refused_maps_to_connection_error(self) -> None:
        from unittest.mock import patch

        http = UrllibHttp(connect_timeout=2.0)
        with patch("freeagent.core.httpc.bounded_connect", side_effect=ConnectionRefusedError("refused")):
            with self.assertRaises(ConnectionError):
                await http.get_json("http://127.0.0.1:9/x", timeout=2.0)

    async def test_bad_scheme(self) -> None:
        http = UrllibHttp()
        with self.assertRaises(ValueError):
            await http.request("GET", "ftp://example.com/x")

    def test_with_query(self) -> None:
        self.assertEqual(with_query("http://x/a", {"a": 1, "b": "", "c": None}), "http://x/a?a=1")
        self.assertEqual(with_query("http://x/a?z=2", {"a": 1}), "http://x/a?z=2&a=1")


class BoundedConnectTest(unittest.TestCase):
    INFO = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.%d" % i, 443)) for i in range(1, 6)]

    def test_budget_is_shared_across_addresses(self) -> None:
        attempts: list[float] = []

        class FakeSock:
            def __init__(self, *a) -> None:
                pass

            def settimeout(self, t: float) -> None:
                attempts.append(t)

            def connect(self, addr) -> None:
                raise TimeoutError("timed out")

            def close(self) -> None:
                pass

        t0 = time.monotonic()
        with self.assertRaises(TimeoutError):
            bounded_connect("zenodo.example", 443, 0.4, getaddrinfo=lambda *a, **k: self.INFO,
                            socket_factory=FakeSock)
        self.assertLess(time.monotonic() - t0, 0.3)
        self.assertEqual(len(attempts), 5)  # 全アドレスを試す
        self.assertLessEqual(attempts[0], 0.4 + 1e-6)
        for a, b in zip(attempts, attempts[1:]):
            self.assertGreaterEqual(a, b)  # 残り予算は減っていく

    def test_success_on_second_address(self) -> None:
        class FakeSock:
            made = 0

            def __init__(self, *a) -> None:
                FakeSock.made += 1
                self.n = FakeSock.made

            def settimeout(self, t: float) -> None:
                pass

            def connect(self, addr) -> None:
                if self.n == 1:
                    raise ConnectionRefusedError("refused")

            def close(self) -> None:
                pass

        sock = bounded_connect("x", 443, 1.0, getaddrinfo=lambda *a, **k: self.INFO, socket_factory=FakeSock)
        self.assertEqual(sock.n, 2)

    def test_all_refused_raises_last_os_error(self) -> None:
        class FakeSock:
            def __init__(self, *a) -> None:
                pass

            def settimeout(self, t: float) -> None:
                pass

            def connect(self, addr) -> None:
                raise ConnectionRefusedError("refused")

            def close(self) -> None:
                pass

        with self.assertRaises(ConnectionRefusedError):
            bounded_connect("x", 443, 1.0, getaddrinfo=lambda *a, **k: self.INFO, socket_factory=FakeSock)

    def test_exhausted_budget_raises_timeout(self) -> None:
        class FakeSock:
            def __init__(self, *a) -> None:
                pass

            def settimeout(self, t: float) -> None:
                pass

            def connect(self, addr) -> None:
                time.sleep(0.05)
                raise ConnectionRefusedError("refused")

            def close(self) -> None:
                pass

        # 予算 0.02 秒：1 回目の connect で予算を食い切る → 以降は試さず TimeoutError
        t0 = time.monotonic()
        with self.assertRaises(TimeoutError):
            bounded_connect("x", 443, 0.02, getaddrinfo=lambda *a, **k: self.INFO, socket_factory=FakeSock)
        self.assertLess(time.monotonic() - t0, 0.5)


if __name__ == "__main__":
    unittest.main()
