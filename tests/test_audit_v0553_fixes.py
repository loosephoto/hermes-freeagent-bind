"""v0.55.3 修正の回帰テスト（Issue #14 / #15 / #16・オフライン・依存ゼロ）。

監査で実測した「台帳が矛盾した状態を返す」3 型を、そのままアサーションにしている。
"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tmpstate import isolated_state  # noqa: E402  # type: ignore[import-not-found]

isolated_state("fa-v0553-")

from freeagent_bind import server as S  # noqa: E402


def think(**kwargs):
    return S.tool_think(kwargs)


def view(sid):
    return S.tool_think({"session_id": sid, "view": True})


class TestPlanMergeDuplicates(unittest.TestCase):
    """#14: 同じ文面を 2 つ持つ計画の再送で ID が重複し、未完了まで達成扱いになる。"""

    def test_resend_of_duplicate_texts_keeps_ids_and_done(self):
        first = think(thought="1", plan=["A", "A"], subgoal=1, subgoal_done=True)
        sid = first["session_id"]
        self.assertEqual([p["id"] for p in first["ledger"]["plan"]], [1, 2])
        self.assertEqual(first["ledger"]["plan_progress"], {"done": 1, "total": 2})

        second = think(thought="2", session_id=sid, plan=["A", "A"])
        plan = second["ledger"]["plan"]
        self.assertEqual([p["id"] for p in plan], [1, 2], "同じ計画の再送で ID が変わっている")
        self.assertEqual(second["ledger"]["plan_progress"], {"done": 1, "total": 2},
                         "完了を指示していない再送で完了数が増えた")
        self.assertTrue(plan[0]["done"])
        self.assertFalse(plan[1]["done"], "未完了の重複項目まで達成扱いになっている")
        self.assertEqual(second["ledger"]["plan_retired"], [])

    def test_duplicate_expansion_after_completion_assigns_fresh_id(self):
        first = think(thought="1", plan=["A", "B"], subgoal=1, subgoal_done=True)
        sid = first["session_id"]
        second = think(thought="2", session_id=sid, plan=["A", "A"])
        plan = second["ledger"]["plan"]
        ids = [p["id"] for p in plan]
        self.assertEqual(len(set(ids)), len(ids), f"ID が重複している: {ids}")
        self.assertEqual(ids[0], 1, "先行の同一文面が元の ID を引き継いでいない")
        self.assertNotIn(ids[1], (1, 2), "新しい項目に使用中の ID を再利用している")
        self.assertEqual(second["ledger"]["plan_progress"], {"done": 1, "total": 2})


class TestStepOverwriteWithdrawsMarks(unittest.TestCase):
    """#15: 検証・改訂ステップを同じ番号で上書きすると古い印が残る。"""

    def test_overwriting_revision_clears_superseded_mark(self):
        first = think(thought="1")
        sid = first["session_id"]
        think(thought="2", session_id=sid, revises_thought=1)
        # 同じ番号 2 を改訂でないステップとして置き換える。
        third = think(thought="3", session_id=sid, thought_number=2)
        latest = {s["n"]: s for s in third["ledger"]["latest"]}
        self.assertFalse(latest[2]["is_revision"])
        self.assertIsNone(latest[2]["superseded_by"])
        self.assertIn("is_revision", latest[2])
        self.assertIsNone(latest[1]["superseded_by"], "#1 に古い「改訂済み」の印が残っている")
        self.assertEqual(third["ledger"]["active_path"], [1, 2], "#1 が現行の道筋から外れたまま")

    def test_overwriting_test_returns_hypothesis_to_open(self):
        first = think(thought="1", kind="hypothesis")
        sid = first["session_id"]
        second = think(thought="2", session_id=sid, tests_hypothesis=1, hypothesis_status="supported")
        self.assertEqual(second["ledger"]["hypotheses"][0]["status"], "supported")

        third = think(thought="3", session_id=sid, thought_number=2)
        hyp = third["ledger"]["hypotheses"][0]
        self.assertEqual(hyp["tested_by"], [], "検証していない #2 が tested_by に残っている")
        self.assertEqual(hyp["status"], "open", "検証が消えたのに判定が supported のまま")
        self.assertIsNone(hyp.get("status_at"))
        self.assertTrue(any("未解決" in note for note in third["notes"]),
                        "判定を戻したことが notes に出ていない")

    def test_kept_revision_and_test_are_not_withdrawn(self):
        first = think(thought="1", kind="hypothesis")
        sid = first["session_id"]
        think(thought="2", session_id=sid, tests_hypothesis=1)
        # 同じ関係のまま本文だけ書き直す（判定は失わない）。
        again = think(thought="2b", session_id=sid, thought_number=2, tests_hypothesis=1)
        hyp = again["ledger"]["hypotheses"][0]
        self.assertEqual(hyp["tested_by"], [2])
        self.assertEqual(hyp["status"], "open")


class TestBranchIdLength(unittest.TestCase):
    """#16: 先頭 40 文字が同じ別 ID が 1 つの分岐に統合される。"""

    def test_over_limit_branch_ids_are_rejected_before_saving(self):
        first = think(thought="1")
        sid = first["session_id"]
        long_a = "x" * 40 + "A"
        long_b = "x" * 40 + "B"
        bad = think(thought="2", session_id=sid, branch_from_thought=1, branch_id=long_a)
        self.assertIn("error", bad)
        self.assertEqual(bad["steps_recorded"], 1, "拒否したのに台帳が進んでいる")

        good = think(thought="2", session_id=sid, branch_from_thought=1, branch_id="x" * 40)
        self.assertEqual(good["branch_id"], "x" * 40)
        bad_resolve = think(thought="3", session_id=sid, resolve_branch=long_b, branch_status="abandoned")
        self.assertIn("error", bad_resolve)
        ledger = view(sid)["ledger"]
        self.assertEqual([b["branch_id"] for b in ledger["branches"]], ["x" * 40])
        self.assertEqual(ledger["branches"][0]["status"], "open")

    def test_schema_declares_branch_id_limit(self):
        spec = next(t for t in S.TOOLS if t["name"] == "freeagent_think")
        props = spec["inputSchema"]["properties"]
        self.assertEqual(props["branch_id"]["maxLength"], S.THOUGHT_BRANCH_ID_MAX)
        self.assertEqual(props["resolve_branch"]["maxLength"], S.THOUGHT_BRANCH_ID_MAX)


if __name__ == "__main__":
    unittest.main()
