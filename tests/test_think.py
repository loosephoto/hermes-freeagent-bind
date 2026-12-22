"""freeagent_think: 計画・進捗・改訂・分岐・仮説・view・楽観ロック。"""
from __future__ import annotations

import unittest

from freeagent.tools.think import MAX_PLAN, _parse_verdict, tool_think
from tests.helpers import CATALOG, cleanup, make_ctx, openai_ok


class ThinkTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))

    async def call(self, **args):
        return await tool_think(args, self.ctx)

    async def test_new_session_and_next_call(self) -> None:
        r = await self.call(thought="最初の思考", question="Q")
        self.assertTrue(r["session_id"].startswith("t"))
        self.assertEqual(r["step"]["n"], 1)
        self.assertEqual(r["ledger"]["steps_recorded"], 1)
        self.assertEqual(r["next_call"]["args"]["session_id"], r["session_id"])
        self.assertEqual(r["next_call"]["args"]["thought_number"], 2)
        self.assertTrue(r["next_thought_needed"])

    async def test_missing_thought_is_error(self) -> None:
        r = await self.call(thought="  ")
        self.assertIn("thought", r["error"])

    async def test_unknown_session_is_error(self) -> None:
        r = await self.call(thought="x", session_id="t_notexist")
        self.assertIn("見つかりません", r["error"])

    async def test_plan_merge_progress_and_retire(self) -> None:
        r = await self.call(thought="分解", plan=["A を調べる", "B を実装する"])
        sid = r["session_id"]
        self.assertEqual([p["id"] for p in r["ledger"]["plan"]], [1, 2])
        r = await self.call(thought="A 完了", session_id=sid, subgoal=1, subgoal_done=True)
        self.assertEqual(r["ledger"]["plan_progress"], {"done": 1, "total": 2})
        # 再送: 同じ文面は id と done を継承、新規は新 id、抜けた A は retired へ
        r = await self.call(thought="計画改訂", session_id=sid, plan=["B を実装する", "C を確認する"])
        self.assertEqual(r["ledger"]["plan"], [
            {"id": 2, "text": "B を実装する", "done": False},
            {"id": 3, "text": "C を確認する", "done": False},
        ])
        self.assertEqual([p["text"] for p in r["ledger"]["plan_retired"]], ["A を調べる"])

    async def test_plan_over_limit_is_error(self) -> None:
        r = await self.call(thought="x", plan=[f"item {i}" for i in range(MAX_PLAN + 1)])
        self.assertIn("最大", r["error"])

    async def test_subgoal_must_exist_in_plan(self) -> None:
        r = await self.call(thought="x", subgoal=99)
        self.assertIn("subgoal=99", r["error"])
        r = await self.call(thought="x", subgoal_done=True)
        self.assertIn("subgoal", r["error"])

    async def test_revision_supersedes_and_active_path(self) -> None:
        r = await self.call(thought="案 1")
        sid = r["session_id"]
        r = await self.call(thought="案 1 を修正", session_id=sid, is_revision=True, revises_thought=1)
        self.assertTrue(r["step"]["is_revision"])
        self.assertEqual(r["ledger"]["active_path"], [2])
        # 存在しない対象は改訂できない
        r2 = await self.call(thought="x", session_id=sid, is_revision=True, revises_thought=99)
        self.assertIn("見つかりません", r2["error"])

    async def test_branch_and_abandon(self) -> None:
        r = await self.call(thought="起点")
        sid = r["session_id"]
        r = await self.call(thought="分岐案", session_id=sid, branch_from_thought=1)
        self.assertEqual(r["step"]["branch_id"], "b1")
        self.assertEqual(r["ledger"]["branches"][0]["status"], "open")
        r = await self.call(thought="別案を採用しない", session_id=sid, branch_from_thought=1, branch_id="b2")
        self.assertEqual(r["step"]["branch_id"], "b2")
        r = await self.call(thought="b2 を捨てる", session_id=sid, resolve_branch="b2", branch_status="abandoned")
        self.assertEqual([b["id"] for b in r["ledger"]["branches"]], ["b1", "b2"])
        self.assertEqual([b["status"] for b in r["ledger"]["branches"]], ["open", "abandoned"])
        # b2 のヒントは active_path から外れるが、その後の step は残る
        self.assertEqual(r["ledger"]["active_path"], [1, 2, 4])
        bad = await self.call(thought="x", session_id=sid, resolve_branch="nope", branch_status="adopted")
        self.assertIn("見つかりません", bad["error"])

    async def test_hypothesis_and_test(self) -> None:
        r = await self.call(thought="仮説: キャッシュが効く", kind="hypothesis")
        sid = r["session_id"]
        self.assertEqual(r["step"]["kind"], "hypothesis")
        self.assertEqual(r["ledger"]["hypotheses"][0]["status"], "open")
        r = await self.call(thought="計測で確認", session_id=sid, tests_hypothesis=1, hypothesis_status="supported")
        self.assertEqual(r["step"]["kind"], "test")
        self.assertEqual(r["step"]["tests_hypothesis"], 1)
        self.assertEqual(r["ledger"]["hypotheses"][0]["status"], "supported")
        bad = await self.call(thought="x", session_id=sid, tests_hypothesis=2)
        self.assertIn("hypothesis", bad["error"])

    async def test_view_and_brief(self) -> None:
        r = await self.call(thought="残す結論")
        sid = r["session_id"]
        await self.call(thought="一方の分岐", session_id=sid, branch_from_thought=1, branch_id="b1")
        await self.call(thought="捨てる分岐", session_id=sid, branch_from_thought=1, branch_id="b2")
        await self.call(thought="b2 を棄却", session_id=sid, resolve_branch="b2", branch_status="abandoned")
        v = await self.call(view=True, session_id=sid)
        self.assertEqual([s["n"] for s in v["latest"]], [1, 2, 4])  # 棄却分岐(b2)の step は出ない
        vb = await self.call(view=True, session_id=sid, brief=True)
        self.assertTrue(vb["brief"])
        self.assertEqual(vb["question"], "")
        missing = await self.call(view=True)
        self.assertIn("session_id", missing["error"])
        none = await self.call(view=True, session_id="t_nope")
        self.assertIn("見つかりません", none["error"])

    async def test_card_binds_ledger(self) -> None:
        r = await self.call(thought="カードの思考", card="t_card1")
        sid = r["session_id"]
        r2 = await self.call(thought="続き", card="t_card1")
        self.assertEqual(r2["session_id"], sid)
        self.assertEqual(r2["step"]["n"], 2)

    async def test_next_thought_needed_false(self) -> None:
        r = await self.call(thought="結論", kind="conclusion", next_thought_needed=False)
        self.assertFalse(r["next_thought_needed"])
        self.assertIsNone(r["next_call"])

    async def test_conclusion_phase_keeps_ledger_readable(self) -> None:
        r = await self.call(thought="done", kind="conclusion", next_thought_needed=False)
        sid = r["session_id"]
        v = await self.call(view=True, session_id=sid)
        self.assertEqual(v["latest"][0]["kind"], "conclusion")

    async def test_parse_verdict_uses_header_line_not_reason_body(self) -> None:
        cases = [
            ("判定: 支持\n反証なし", "supported"),
            ("判定: 未確定\n支持する証拠が不足", "inconclusive"),
            ("判定: 支持", "supported"),
            ("判定: 反証\n支持できる部分はあるが前提が誤り", "refuted"),
            ("判定：支持（反証なし）", "supported"),
            ("**判定**: **反証**\n矛盾あり", "refuted"),
            ("判定: 支持しない\n根拠が弱い", "refuted"),
            ("判定: 支持しません\n根拠が弱い", "refuted"),
            ("判定: 支持されない\n根拠が弱い", "refuted"),
            ("判定: 支持していない\n根拠が弱い", "refuted"),
            ("判定: 支持します\n妥当", "supported"),
            ("判定: 支持 / 反証 / 未確定", "inconclusive"),
            ("判定: 様子見\n支持できる", "inconclusive"),
            ("この思考には反証なし。支持します。", "inconclusive"),
            ("", "inconclusive"),
            ("Verdict: supported\nNo refutation found.", "supported"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(_parse_verdict(text), expected)

    async def test_verify_vote_tallies_header_verdict(self) -> None:
        self.http.routes = [
            ("GET", "/models", 200, CATALOG),
            ("POST", "/chat/completions", 200, openai_ok("判定: 支持\n反証なし。手順は妥当。")),
        ]
        r = await self.call(thought="手順は妥当", question="Q", verify=True, models=["nous/m1:free"])
        self.assertEqual(r["verification"]["verdict"], "supported")
        self.assertEqual(r["verification"]["counts"], {"supported": 1, "refuted": 0, "inconclusive": 0})
        self.assertEqual(r["verification"]["votes"][0]["verdict"], "supported")


if __name__ == "__main__":
    unittest.main()
