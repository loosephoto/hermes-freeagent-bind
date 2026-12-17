from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from typing import Any

from freeagent.core.ctx import Ctx, Settings
from freeagent.core.store import Store


class FakeHttp:
    """Duck-typed Http. routes: (method, url_substring, status, body_or_callable)。"""

    def __init__(self, routes: list[tuple[str, str, int, Any]] | None = None, delay: float = 0.0) -> None:
        self.routes = list(routes or [])
        self.calls: list[dict[str, Any]] = []
        self.delay = delay

    async def _resolve(self, method: str, url: str, payload: Any = None, headers: Any = None) -> tuple[int, Any]:
        self.calls.append({"method": method, "url": url, "payload": payload, "headers": dict(headers or {})})
        if self.delay:
            await asyncio.sleep(self.delay)
        for r in self.routes:
            m, sub, status, body = r[0], r[1], r[2], r[3]
            if m in ("*", method) and sub in url:
                if callable(body):
                    body = body(payload)
                return status, body
        return 404, {"error": {"message": "FakeHttp: no route for " + url}}

    async def get_json(self, url: str, *, headers=None, timeout=None):
        return await self._resolve("GET", url, headers=headers)

    async def get_text(self, url: str, *, headers=None, timeout=None):
        st, body = await self._resolve("GET", url, headers=headers)
        if isinstance(body, str):
            return st, body
        return st, json.dumps(body, ensure_ascii=False)

    async def post_json(self, url: str, payload: Any, *, headers=None, timeout=None):
        return await self._resolve("POST", url, payload, headers=headers)

    def chat_calls(self) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["method"] == "POST" and c["url"].endswith("/chat/completions")]


def openai_ok(text: str, *, model: str = "m1:free", finish: str = "stop", tin: int = 10, tout: int = 5) -> dict[str, Any]:
    return {
        "id": "gen-test", "object": "chat.completion", "model": model,
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": tin, "completion_tokens": tout, "total_tokens": tin + tout},
    }


CATALOG = {"data": [
    {"id": "m1:free", "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "m2:free", "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "m3-paid", "pricing": {"prompt": "1", "completion": "2"}},
]}


def make_ctx(routes=None, env_extra: dict[str, str] | None = None, *, delay: float = 0.0,
             keep_dir: list[str] | None = None) -> tuple[Ctx, Store, FakeHttp, str]:
    tmp = tempfile.mkdtemp(prefix="fa2-")
    if keep_dir is not None:
        keep_dir.append(tmp)
    env = {
        "FREEAGENT_STATE_DIR": tmp,
        "FREEAGENT_PROVIDER_ORDER": "nous",
        "FREEAGENT_CALL_BUDGET": "30",
        "FREEAGENT_MAX_WORKERS": "8",
        "FREEAGENT_KB_DEADLINE": "5",
    }
    defaults = [("GET", "/models", 200, CATALOG), ("POST", "/chat/completions", 200, openai_ok("pong"))]
    env.update(env_extra or {})
    settings = Settings.from_env(env)
    store = Store(os.path.join(settings.state_dir, "state.db"))
    http = FakeHttp(routes if routes is not None else defaults, delay=delay)
    return Ctx(store=store, http=http, env=env, settings=settings), store, http, tmp


def cleanup(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)
