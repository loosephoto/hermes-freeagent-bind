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

    def test_migrate_legacy_v1_traces_table(self) -> None:
        import sqlite3
        legacy_path = os.path.join(self.tmp, "legacy.db")
        c = sqlite3.connect(legacy_path)
        c.execute(
            "CREATE TABLE traces (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
            "run TEXT NOT NULL DEFAULT '', tool TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', "
            "provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT '', "
            "error_class TEXT NOT NULL DEFAULT '', finish_reason TEXT NOT NULL DEFAULT '', "
            "tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0, "
            "wall_ms INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '')"
        )
        c.execute("INSERT INTO traces(ts, run, tool, kind, provider, model, status) VALUES(1.0,'r0','t','ask','nous','m','ok')")
        c.commit()
        c.close()
        migrated = Store(legacy_path)
        self.addCleanup(migrated.close)
        migrated.add_trace(run="r1", tool="freeagent_ask", kind="ask", provider="nous", model="m",
                           status="ok", card="t_w1", swarm="t_root")
        self.assertEqual(len(migrated.traces_since(0, swarm="t_root")), 1)
        self.assertEqual(len(migrated.traces_since(0, card="t_w1")), 1)
        self.assertEqual(migrated.meta_get("schema_version"), "2")

    def test_swarm_cards_notes_and_blackboard_conflicts(self) -> None:
        self.store.swarm_register_card("t_root", "t_w1", role="worker", assignee="a", title="API")
        # 空の role で更新しても既存 role は消えない
        self.store.swarm_register_card("t_root", "t_w1", thought_session_id="ts_1")
        cards = self.store.swarm_cards("t_root")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["role"], "worker")
        self.assertEqual(cards[0]["thought_session_id"], "ts_1")
        self.assertEqual(self.store.swarm_for_card("t_w1")["swarm_id"], "t_root")

        self.store.swarm_note_add(swarm_id="t_root", card_id="t_w1", role="worker", author="w1",
                                  key="port", kind="blackboard", body={"value": 8080})
        self.store.swarm_note_add(swarm_id="t_root", card_id="t_w2", role="worker", author="w2",
                                  key="port", kind="blackboard", body={"value": 9090})
        bb = self.store.swarm_blackboard("t_root")
        self.assertEqual(bb["values"]["port"], 9090)
        self.assertEqual(bb["authors"]["port"], "w2")
        self.assertEqual(len(bb["conflicts"]), 1)
        self.assertFalse(bb["conflicts"][0]["resolved"])
        # verifier が決着値を書くと resolved=True になる
        self.store.swarm_note_add(swarm_id="t_root", card_id="t_v", role="verifier", author="rev",
                                  key="port", kind="blackboard", body={"value": 8080})
        bb2 = self.store.swarm_blackboard("t_root")
        self.assertEqual(bb2["values"]["port"], 8080)
        self.assertTrue(bb2["conflicts"][0]["resolved"])
        self.assertEqual(self.store.swarm_list()[0]["swarm_id"], "t_root")


if __name__ == "__main__":
    unittest.main()
