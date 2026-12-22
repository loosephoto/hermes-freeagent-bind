"""HTTP はブロッキング実装（http.client）を asyncio.to_thread で包む。

async HTTP クライアントを stdlib だけで自作しない（TLS の再発明になる）。to_thread は contextvars を
コピーして実行するので、呼び出しスコープは保たれる。

接続は解決した全アドレスで **1 つの予算を共有**する（bounded_connect）。urllib の urlopen は
アドレスごとに timeout を待つため、複数 IP の一部が沈黙するホストでは「IP 数 × timeout」待たされ、
知識検索の締め切り（既定 8 秒）を超える（zenodo で実測）。ここでは connect_timeout を全体で分け合う。
"""
from __future__ import annotations

import asyncio
import http.client
import json
import socket
import ssl
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .. import __version__

_DEFAULT_UA = f"hermes-freeagent-bind/{__version__}"
_REDIRECTS = (301, 302, 303, 307, 308)
_SENSITIVE_REDIRECT_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})


@dataclass
class HttpResponse:
    status: int
    text: str
    headers: dict[str, str]

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except Exception:
            return None


def bounded_connect(
    host: str,
    port: int,
    timeout: float,
    *,
    getaddrinfo: Callable[..., Any] = socket.getaddrinfo,
    socket_factory: Callable[..., Any] = socket.socket,
) -> Any:
    """host の全アドレスへ timeout 秒の予算を共有して接続する。成功した socket を返す。

    予算を全アドレス合計で使うので、沈黙する IP が混じっても待ち時間は timeout で頭打ちになる。
    """
    infos = getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    deadline = time.monotonic() + max(0.001, float(timeout))
    last_err: OSError | None = None
    for family, socktype, proto, _canon, sockaddr in infos:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sock = socket_factory(family, socktype, proto)
        try:
            sock.settimeout(remaining)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_err = exc
            try:
                sock.close()
            except OSError:
                pass
    if last_err is not None and time.monotonic() < deadline:
        raise last_err
    raise TimeoutError(f"connect timeout: {host}:{port}")


class _BoundedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, *, timeout: float, connect_timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._connect_timeout = connect_timeout

    def connect(self) -> None:
        sock = bounded_connect(self.host, self.port, self._connect_timeout)
        sock.settimeout(self.timeout)
        self.sock = sock


class _BoundedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, *, timeout: float, connect_timeout: float,
                 context: ssl.SSLContext | None = None) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._connect_timeout = connect_timeout
        self._ssl_ctx = context if context is not None else ssl.create_default_context()

    def connect(self) -> None:
        sock = bounded_connect(self.host, self.port, self._connect_timeout)
        sock.settimeout(self.timeout)
        self.sock = self._ssl_ctx.wrap_socket(sock, server_hostname=self.host)


class UrllibHttp:
    """既定の Http 実装（名前は経緯で残す）。テストでは同じ Duck 型の Fake を差し込む。"""

    def __init__(self, default_timeout: float = 60.0, user_agent: str = _DEFAULT_UA,
                 connect_timeout: float = 5.0) -> None:
        self.default_timeout = default_timeout
        self.user_agent = user_agent
        self.connect_timeout = connect_timeout
        self._ssl_context = ssl.create_default_context()

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        payload: Any = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        return await asyncio.to_thread(self._request_sync, method, url, dict(headers or {}), payload, timeout)

    def _request_sync(
        self, method: str, url: str, headers: dict[str, str], payload: Any, timeout: float | None
    ) -> HttpResponse:
        h = {"User-Agent": self.user_agent}
        h.update({k: v for k, v in headers.items() if v is not None})
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        t = float(self.default_timeout if timeout is None else timeout)
        cur_url = url
        cur_method = method.upper()
        for hop in range(4):
            parts = urllib.parse.urlsplit(cur_url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError(f"unsupported URL: {cur_url!r}")
            port = parts.port or (443 if parts.scheme == "https" else 80)
            path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
            if parts.scheme == "https":
                conn: http.client.HTTPConnection = _BoundedHTTPSConnection(
                    parts.hostname, port, timeout=t, connect_timeout=self.connect_timeout,
                    context=self._ssl_context)
            else:
                conn = _BoundedHTTPConnection(parts.hostname, port, timeout=t,
                                              connect_timeout=self.connect_timeout)
            try:
                conn.request(cur_method, path, body=data, headers=h)
                resp = conn.getresponse()
                body = resp.read()
                status = int(resp.status)
                resp_headers = {k: v for k, v in resp.getheaders()}
                location = resp.getheader("Location") or ""
            except (socket.timeout, TimeoutError) as exc:
                raise TimeoutError(f"HTTP timeout: {cur_url}") from exc
            except OSError as exc:
                raise ConnectionError(f"HTTP error: {cur_url}: {exc}") from exc
            finally:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
            if status in _REDIRECTS and location and cur_method in ("GET", "HEAD") and hop < 3:
                next_url = urllib.parse.urljoin(cur_url, location)
                nparts = urllib.parse.urlsplit(next_url)
                nport = nparts.port or (443 if nparts.scheme == "https" else 80)
                same_origin = (
                    (nparts.hostname or "").lower() == (parts.hostname or "").lower()
                    and nport == port
                    and not (parts.scheme == "https" and nparts.scheme == "http")
                )
                if not same_origin:
                    h = {k: v for k, v in h.items() if k.lower() not in _SENSITIVE_REDIRECT_HEADERS}
                cur_url = next_url
                continue
            return HttpResponse(status, body.decode("utf-8", "replace"), resp_headers)
        raise ConnectionError(f"HTTP redirect loop: {url}")

    async def get_json(
        self, url: str, *, headers: Mapping[str, str] | None = None, timeout: float | None = None
    ) -> tuple[int, Any]:
        resp = await self.request("GET", url, headers=headers, timeout=timeout)
        return resp.status, resp.json()

    async def get_text(
        self, url: str, *, headers: Mapping[str, str] | None = None, timeout: float | None = None
    ) -> tuple[int, str]:
        resp = await self.request("GET", url, headers=headers, timeout=timeout)
        return resp.status, resp.text

    async def post_json(
        self, url: str, payload: Any, *, headers: Mapping[str, str] | None = None, timeout: float | None = None
    ) -> tuple[int, Any]:
        resp = await self.request("POST", url, headers=headers, payload=payload, timeout=timeout)
        return resp.status, resp.json()


def with_query(url: str, params: Mapping[str, Any]) -> str:
    clean = {k: v for k, v in params.items() if v not in (None, "")}
    if not clean:
        return url
    sep = "&" if "?" in url else "?"
    return url + sep + urllib.parse.urlencode(clean, doseq=True)
