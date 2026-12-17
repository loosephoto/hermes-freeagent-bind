"""core/runner.py: 順序・同時数・期限・例外・contextvars 伝播・合流。"""
from __future__ import annotations

import asyncio
import unittest

from freeagent.core.ctx import CallScope, current_scope, use_scope
from freeagent.core.runner import Coalescer, count_coalesced, run_parallel


class RunnerTest(unittest.IsolatedAsyncioTestCase):
    async def test_order_and_concurrency_cap(self) -> None:
        peak = 0
        active = 0

        async def worker(job: int) -> dict:
            nonlocal peak, active
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return {"value": job}

        out = await run_parallel(list(range(9)), worker, max_workers=3)
        self.assertEqual([r["value"] for r in out], list(range(9)))
        self.assertLessEqual(peak, 3)

    async def test_deadline_marks_unfinished_as_dropped(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 0.1

        async def worker(job: str) -> dict:
            await asyncio.sleep(0.01 if job == "fast" else 1.0)
            return {"value": job}

        out = await run_parallel(["fast", "slow", "fast"], worker, max_workers=3, deadline=deadline)
        self.assertEqual(out[0], {"value": "fast"})
        self.assertTrue(out[1].get("dropped"))
        self.assertTrue(out[1].get("timed_out"))
        self.assertEqual(out[2], {"value": "fast"})

    async def test_deadline_already_passed(self) -> None:
        loop = asyncio.get_running_loop()
        called = False

        async def worker(job: str) -> dict:
            nonlocal called
            called = True
            return {"value": job}

        out = await run_parallel(["a", "b"], worker, deadline=loop.time() - 1)
        self.assertTrue(all(r.get("dropped") for r in out))
        self.assertFalse(called)

    async def test_exception_is_folded_into_result(self) -> None:
        async def worker(job: int) -> dict:
            if job == 2:
                raise ValueError("boom")
            return {"value": job}

        out = await run_parallel([1, 2, 3], worker, max_workers=2)
        self.assertEqual(out[0], {"value": 1})
        self.assertIn("ValueError: boom", out[1]["error"])
        self.assertEqual(out[2], {"value": 3})

    async def test_contextvar_and_progress_are_visible_in_workers(self) -> None:
        seen: list[str] = []
        progress: list[tuple[float, float]] = []

        async def sink(done: float, total: float, message: str | None = None) -> None:
            progress.append((done, total))

        async def worker(job: int) -> dict:
            scope = current_scope()
            seen.append(scope.tool if scope else "none")
            await asyncio.sleep(0.01)
            return {"value": job}

        scope = CallScope(run_id="r-test", tool="freeagent_map", progress=sink)
        with use_scope(scope):
            out = await run_parallel([1, 2, 3], worker, max_workers=2)
        self.assertEqual(len(out), 3)
        self.assertEqual(seen, ["freeagent_map"] * 3)
        self.assertEqual(sorted(p[0] for p in progress), [1.0, 2.0, 3.0])
        self.assertTrue(all(p[1] == 3.0 for p in progress))
        self.assertIsNone(current_scope())

    async def test_coalescer_runs_factory_once(self) -> None:
        co = Coalescer()
        calls = 0

        async def factory() -> dict:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.02)
            return {"text": "same"}

        results = await asyncio.gather(co.run(("k", 1), factory), co.run(("k", 1), factory), co.run(("k", 1), factory))
        self.assertEqual(calls, 1)
        self.assertTrue(all(r["text"] == "same" for r in results))
        self.assertEqual(count_coalesced(results), 2)
        self.assertEqual(co.join_count, 2)
        self.assertEqual(co.inflight, 0)
        # 終わった後は新しい呼び出しが再び走る
        await co.run(("k", 1), factory)
        self.assertEqual(calls, 2)

    async def test_coalescer_distinct_keys_do_not_merge(self) -> None:
        co = Coalescer()
        calls = 0

        async def factory() -> dict:
            nonlocal calls
            calls += 1
            return {"n": calls}

        a, b = await asyncio.gather(co.run("a", factory), co.run("b", factory))
        self.assertEqual(calls, 2)
        self.assertFalse(a.get("coalesced"))
        self.assertFalse(b.get("coalesced"))

    async def test_coalescer_failure_is_shared(self) -> None:
        co = Coalescer()

        async def bad() -> dict:
            await asyncio.sleep(0.01)
            return {"error": "失敗"}

        a, b = await asyncio.gather(co.run("x", bad), co.run("x", bad))
        self.assertEqual(a["error"], "失敗")
        self.assertEqual(b["error"], "失敗")
        self.assertTrue(b.get("coalesced"))


if __name__ == "__main__":
    unittest.main()
