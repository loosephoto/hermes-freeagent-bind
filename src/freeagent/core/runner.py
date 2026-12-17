"""並列実行・期限・合流（asyncio）。スレッドは使わず、タスクは本当にキャンセルできる。"""
from __future__ import annotations

import asyncio
import copy
from typing import Any, Awaitable, Callable

from .ctx import emit_progress


def _dropped(reason: str = "期限切れ") -> dict[str, Any]:
    return {"error": reason, "timed_out": True, "dropped": True}


async def run_parallel(
    jobs: list[Any],
    worker: Callable[[Any], Awaitable[dict[str, Any]]],
    *,
    max_workers: int = 8,
    deadline: float | None = None,
) -> list[dict[str, Any]]:
    """jobs を並列に処理し、順序どおりの結果リストを返す。例外は結果に畳む（外へ漏らさない）。

    deadline はイベントループ時計（loop.time()）。期限後に始まった/終わらなかった仕事は
    {error, timed_out, dropped} になる。ContextVar の呼び出しスコープはタスクへ自動伝播する。
    """
    if not jobs:
        return []
    loop = asyncio.get_running_loop()
    sem = asyncio.Semaphore(max(1, min(int(max_workers), len(jobs))))
    total = len(jobs)
    done = 0
    lock = asyncio.Lock()

    async def one(job: Any) -> dict[str, Any]:
        nonlocal done
        async with sem:
            if deadline is not None and deadline - loop.time() <= 0:
                res: dict[str, Any] = _dropped()
            else:
                try:
                    if deadline is not None:
                        async with asyncio.timeout_at(deadline):
                            res = await worker(job)
                    else:
                        res = await worker(job)
                except TimeoutError:
                    res = _dropped()
                except asyncio.CancelledError:
                    res = _dropped("キャンセル")
                except Exception as exc:  # noqa: BLE001 - ツールは例外を漏らさない
                    res = {"error": f"{type(exc).__name__}: {exc}"}
                if not isinstance(res, dict):
                    res = {"error": f"worker returned {type(res).__name__}"}
        async with lock:
            done += 1
            n = done
        await emit_progress(float(n), float(total))
        return res

    tasks = [asyncio.create_task(one(job)) for job in jobs]
    try:
        return list(await asyncio.gather(*tasks))
    except asyncio.CancelledError:
        for t in tasks:
            if not t.done():
                t.cancel()
        # 回収できるものだけ回収し、残りは dropped にする
        await asyncio.gather(*tasks, return_exceptions=True)
        out: list[dict[str, Any]] = []
        for t in tasks:
            if t.done() and not t.cancelled() and t.exception() is None:
                val = t.result()
                out.append(val if isinstance(val, dict) else _dropped("キャンセル"))
            else:
                out.append(_dropped("キャンセル"))
        raise
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()


class Coalescer:
    """同一キーの同時実行を 1 本に畳む in-flight map。

    単一イベントループなのでロック不要。待ち側には deepcopy を配り、コピーに coalesced=True を足す。
    先頭が失敗した場合は同じ失敗を待ち側にも配る（例外は Future に載せず dict で運ぶ）。
    """

    def __init__(self) -> None:
        self._inflight: dict[Any, asyncio.Future] = {}
        self.join_count = 0

    async def run(self, key: Any, factory: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        fut = self._inflight.get(key)
        if fut is not None:
            value = await asyncio.shield(fut)
            out = copy.deepcopy(value)
            if isinstance(out, dict):
                out["coalesced"] = True
            self.join_count += 1
            return out
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._inflight[key] = fut
        try:
            result = await factory()
            if not isinstance(result, dict):
                result = {"error": f"coalesced worker returned {type(result).__name__}"}
        except BaseException as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
            if fut is not None and not fut.done():
                fut.set_result(result)
            raise
        else:
            if fut is not None and not fut.done():
                fut.set_result(result)
            return result
        finally:
            self._inflight.pop(key, None)

    @property
    def inflight(self) -> int:
        return len(self._inflight)


def count_coalesced(rows: list[dict[str, Any]]) -> int:
    return sum(1 for r in rows if isinstance(r, dict) and r.get("coalesced"))
