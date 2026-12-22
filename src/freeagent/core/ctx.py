"""呼び出しコンテキスト。Ctx は安定した依存、CallScope は contextvars で呼び出しスコープだけを持つ。"""
from __future__ import annotations

import asyncio
import contextvars
import os
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterator, Mapping


def _default_state_dir() -> str:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "hermes-freeagent-bind")
    xdg = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(xdg, "hermes-freeagent-bind")


@dataclass(frozen=True)
class Settings:
    call_budget_s: float = 240.0
    max_workers: int = 8
    http_timeout_s: float = 60.0
    kb_deadline_s: float = 8.0
    coalesce_wait_s: float = 5.0
    max_prompts_per_call: int = 16
    max_models_per_call: int = 16
    max_map_items: int = 64
    max_calls_per_run: int = 40
    quota_rpd_default: int = 0
    state_dir: str = ""
    trace_enabled: bool = True
    http_connect_timeout_s: float = 5.0
    dead_model_ttl_s: float = 21600.0
    trace_keep_days: float = 30.0
    backup_dir: str = ""
    backup_keep: int = 5
    backup_interval_h: float = 24.0
    http_session_ttl_s: float = 3600.0

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        def f(name: str, default: float, lo: float, hi: float) -> float:
            try:
                v = float(env.get(name) or default)
            except (TypeError, ValueError):
                v = default
            return max(lo, min(hi, v))

        def i(name: str, default: int, lo: int, hi: int) -> int:
            try:
                v = int(float(env.get(name) or default))
            except (TypeError, ValueError):
                v = default
            return max(lo, min(hi, v))

        enabled = str(env.get("FREEAGENT_TRACE_DISABLED", "")).strip().lower() not in ("1", "true", "yes", "on")
        state_dir = str(env.get("FREEAGENT_STATE_DIR") or _default_state_dir())
        return cls(
            call_budget_s=f("FREEAGENT_CALL_BUDGET", 240.0, 0.0, 3600.0),
            max_workers=i("FREEAGENT_MAX_WORKERS", 8, 1, 64),
            http_timeout_s=f("FREEAGENT_HTTP_TIMEOUT", 60.0, 1.0, 600.0),
            kb_deadline_s=f("FREEAGENT_KB_DEADLINE", 8.0, 0.1, 120.0),
            coalesce_wait_s=f("FREEAGENT_COALESCE_WAIT", 5.0, 0.0, 120.0),
            max_prompts_per_call=i("FREEAGENT_MAX_PROMPTS_PER_CALL", 16, 1, 64),
            max_models_per_call=i("FREEAGENT_MAX_MODELS_PER_CALL", 16, 1, 64),
            max_map_items=i("FREEAGENT_MAX_MAP_ITEMS", 64, 1, 256),
            max_calls_per_run=i("FREEAGENT_MAX_CALLS_PER_RUN", 40, 1, 256),
            quota_rpd_default=i("FREEAGENT_QUOTA_RPD", 0, 0, 100000),
            state_dir=state_dir,
            trace_enabled=enabled,
            http_connect_timeout_s=f("FREEAGENT_HTTP_CONNECT_TIMEOUT", 5.0, 0.2, 60.0),
            dead_model_ttl_s=f("FREEAGENT_DEAD_MODEL_TTL", 21600.0, 0.0, 604800.0),
            trace_keep_days=f("FREEAGENT_TRACE_KEEP_DAYS", 30.0, 0.0, 3650.0),
            backup_dir=str(env.get("FREEAGENT_BACKUP_DIR") or os.path.join(state_dir, "backups")),
            backup_keep=i("FREEAGENT_BACKUP_KEEP", 5, 1, 100),
            backup_interval_h=f("FREEAGENT_BACKUP_INTERVAL_H", 24.0, 0.0, 24.0 * 365.0),
            http_session_ttl_s=f("FREEAGENT_HTTP_SESSION_TTL", 3600.0, 0.0, 604800.0),
        )


@dataclass
class Ctx:
    """安定した依存だけを持つ。呼び出しごとの値は CallScope（contextvars）へ。"""

    store: Any  # core.store.Store
    http: Any  # core.httpc.Http
    env: dict[str, str]
    settings: Settings
    clock: Callable[[], float] = time.time


@dataclass
class CallScope:
    run_id: str
    tool: str
    deadline: float | None = None
    progress: Callable[[float, float, str | None], Awaitable[None]] | None = None
    request_id: Any = None
    cancelled: bool = False
    swarm: str = ""
    card: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


_SCOPE: contextvars.ContextVar[CallScope | None] = contextvars.ContextVar("freeagent_call_scope", default=None)


def new_run_id() -> str:
    return "r" + uuid.uuid4().hex[:16]


def current_scope() -> CallScope | None:
    return _SCOPE.get()


@contextmanager
def use_scope(scope: CallScope) -> Iterator[CallScope]:
    token = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(token)


def call_deadline() -> float | None:
    """この呼び出しの期限（イベントループ時計）。未設定なら None。"""
    scope = _SCOPE.get()
    return scope.deadline if scope else None


def remaining_budget() -> float | None:
    scope = _SCOPE.get()
    if not scope or scope.deadline is None:
        return None
    return max(0.0, scope.deadline - asyncio.get_running_loop().time())


def budget_expired() -> bool:
    rem = remaining_budget()
    return rem is not None and rem <= 0.0


async def emit_progress(done: float, total: float, message: str | None = None) -> None:
    scope = _SCOPE.get()
    if not scope or scope.progress is None:
        return
    try:
        await scope.progress(done, total, message)
    except Exception:
        # 進捗の失敗で本体を落とさない
        pass
