"""core/store.py: 原子的クォータ・楽観ロック・traces・kv。"""
from __future__ import annotations

import os
import tempfile
import threading
import unittest

from freeagent.core.store import ConflictError, Store


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="fa2-store-")
        self.store = Store(os.path.join(self.tmp, "state.db"))
        self.addCleanup(lambda: (self.store.close(), __import__("shutil").rmtree(self.tmp, ignore_errors=True)))

    def test_quota_reserve_blocks_beyond_limit(self) -> None:
        got = [self.store.quota_reserve("nous", "2026-12-17", 3)[0] for _ in range(5)]
        self.assertEqual(got, [True, True, True, False, False])
        state = self.store.quota_state("nous")
        self.assertEqual(state[0]["req"], 3)

    def test_quota_reserve_is_atomic_across_threads(self) -> None:
        results: list[bool] = []
        lock = threading.Lock()

        def worker() -> None:
            ok, _ = self.store.quota_reserve("nous", "2026-12-17", 5)
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for r in results if r), 5)
        self.assertEqual(self.store.quota_state("nous")[0]["req"], 5)

    def test_quota_add_tokens(self) -> None:
        self.store.quota_reserve("nous", "d", 5)
        self.store.quota_add_tokens("nous", "d", 42)
        self.assertEqual(self.store.quota_state("nous")[0]["tokens"], 42)

    def test_thought_optimistic_lock(self) -> None:
        self.assertEqual(self.store.thought_put("s1", {"steps": []}, 0), 1)
        self.assertEqual(self.store.thought_put("s1", {"steps": [1]}, 1), 2)
        with self.assertRaises(ConflictError):
            self.store.thought_put("s1", {"steps": [2]}, 1)
        body, gen = self.store.thought_get("s1")
        self.assertEqual(gen, 2)
        self.assertEqual(body, {"steps": [1]})

    def test_thought_new_conflict(self) -> None:
        self.store.thought_put("s1", {}, 0)
        with self.assertRaises(ConflictError):
            self.store.thought_put("s1", {}, 0)

    def test_observe_and_score(self) -> None:
        for _ in range(5):
            self.store.observe("nous", "m", "ask", True)
        st = self.store.stats_for("nous", "m")
        self.assertEqual(st, {"ok": 5, "fail": 0})
        score = self.store.model_scores()["nous/m"]["score"]
        self.assertGreater(score, 0.8)
        self.store.observe("nous", "m", "ask", False)
        self.assertEqual(self.store.stats_for("nous", "m")["fail"], 1)
        # 未観測の既定値より高いが、失敗で下がる
        self.assertLess(self.store.model_scores()["nous/m"]["score"], score)

    def test_cooldown(self) -> None:
        self.assertEqual(self.store.cooldown_until("nous", "m"), 0.0)
        self.store.set_cooldown("nous", "m", 1234.0, "rate_limited")
        self.assertEqual(self.store.cooldown_until("nous", "m"), 1234.0)

    def test_traces_filters(self) -> None:
        self.store.add_trace(run="r1", tool="freeagent_ask", kind="ask", provider="nous", model="m1",
                             status="ok", finish_reason="stop", tokens_in=3, tokens_out=4, wall_ms=120)
        self.store.add_trace(run="r1", tool="freeagent_panel", kind="panel", provider="nous", model="m2",
                             status="error", error_class="no_output", wall_ms=90, error="空応答")
        self.store.add_trace(run="r2", tool="freeagent_map", kind="map", provider="nous", model="m1",
                             status="ok", wall_ms=30)
        self.assertEqual(len(self.store.traces_since(0)), 3)
        self.assertEqual(len(self.store.traces_since(0, kind="ask")), 1)
        self.assertEqual(len(self.store.traces_since(0, run="r1")), 2)
        self.assertEqual(len(self.store.traces_since(0, model="m2")), 1)
        self.assertEqual(self.store.traces_since(0)[0]["kind"], "map")  # 新しい順

    def test_kv_roundtrip(self) -> None:
        self.assertIsNone(self.store.kv_get("catalog", "nous"))
        self.store.kv_set("catalog", "nous", {"rows": [1]})
        self.assertEqual(self.store.kv_get("catalog", "nous"), {"rows": [1]})
        self.store.kv_set("catalog", "nous", {"rows": [1, 2]})
        self.assertEqual(self.store.kv_get("catalog", "nous"), {"rows": [1, 2]})
        self.store.kv_delete("catalog", "nous")
        self.assertIsNone(self.store.kv_get("catalog", "nous"))


if __name__ == "__main__":
    unittest.main()
