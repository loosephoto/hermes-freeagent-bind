"""freeagent_consult: discuss / review / compliance / deep / resume。"""
from __future__ import annotations

import json
import time
import unittest

from freeagent.tools.consult import (
    parse_compliance, parse_labeled, parse_review, summarize_compliance, summarize_review, tool_consult,
)
from tests.helpers import CATALOG, cleanup, make_ctx, openai_ok


def _sys(payload: dict) -> str:
    msgs = payload.get("messages") or []
    return next((m.get("content", "") for m in msgs if m.get("role") == "system"), "")


def _user(payload: dict) -> str:
    msgs = payload.get("messages") or []
    return msgs[-1].get("content", "") if msgs else ""


class ParseTest(unittest.TestCase):
    def test_parse_labeled(self) -> None:
        p = parse_labeled("結論: 賛成です\n確信度: 85\nメインに確認したい点: 対象は個人？（既定: 個人）")
        self.assertEqual(p["conclusion"], "賛成です")
        self.assertEqual(p["confidence"], 85)
        self.assertEqual(p["question"], "対象は個人？（既定: 個人）")
        self.assertEqual(p["question_default"], "個人")
        none = parse_labeled("結論: 完了\n確信度: 90\nメインに確認したい点: なし")
        self.assertEqual(none["question"], "")

    def test_parse_review_and_unknown(self) -> None:
        p = parse_review("結論: 条件付き承認\n重要度: required\n指摘:\n"
                         "- [required] security: 検証が足りない\n- [nit] readability: 名前を直す")
        self.assertEqual(p["severity"], "required")
        self.assertEqual([f["severity"] for f in p["findings"]], ["required", "nit"])
        self.assertEqual(p["findings"][0]["axis"], "security")
        self.assertIn("readability", p["axes"])
        unknown = parse_review("結論: たぶん大丈夫\n指摘: - [気になる] correctness: 微妙")
        self.assertEqual(unknown["severity"], "unknown")
        self.assertEqual(unknown["findings"], [])

    def test_summaries_block_on_unknown_and_noncompliant(self) -> None:
        rows = [{"model": "m1", "severity": "required", "findings": [{"severity": "required"}]}]
        s = summarize_review(rows)
        self.assertTrue(s["blocking"])
        self.assertEqual(s["counts"]["required"], 1)
        rows2 = [{"model": "m1", "severity": "", "findings": []}]
        s2 = summarize_review(rows2)
        self.assertTrue(s2["blocking"])  # 重要度を名乗らない回答は unknown として blocking
        self.assertEqual(s2["unknown"], 1)
        c = summarize_compliance([{"model": "a", "verdict": "compliant"}, {"model": "b", "verdict": "partial"}])
        self.assertTrue(c["blocking"])
        c2 = summarize_compliance([{"model": "a", "verdict": "compliant"}])
        self.assertFalse(c2["blocking"])

    def test_parse_compliance(self) -> None:
        self.assertEqual(parse_compliance("判定: compliant\n理由: 問題なし")["verdict"], "compliant")
        self.assertEqual(parse_compliance("判定: 不適合\n理由: 要件 3 が無い")["verdict"], "noncompliant")
        self.assertEqual(parse_compliance("よくわかりません")["verdict"], "unknown")


class ConsultTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.body = None
        routes = [("GET", "/models", 200, CATALOG),
                  ("POST", "/chat/completions", 200, lambda payload: openai_ok(self.body(payload), model=payload.get("model", "")))]
        self.ctx, self.store, self.http, self.tmp = make_ctx(routes=routes)
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))

    async def test_discuss_round1_questions_and_resume(self) -> None:
        def body(payload):
            if "メインからの回答" in _user(payload):
                return "結論: 了解しました\n確信度: 90\nメインに確認したい点: なし"
            return "結論: 賛成です\n確信度: 80\nメインに確認したい点: 対象は個人利用ですか？（既定: 個人）"
        self.body = body
        r = await tool_consult({"question": "A を採用すべき?", "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        self.assertTrue(r["session_id"].startswith("c"))
        self.assertEqual(r["stage"], "awaiting_main")
        self.assertEqual(len(r["consensus"]), 2)
        self.assertEqual(r["consensus"][0]["conclusion"], "賛成です")
        self.assertEqual(len(r["open_questions_for_main"]), 1)  # 同一質問は 1 件に畳まれる
        self.assertEqual(r["open_questions"][0]["default"], "個人")
        self.assertEqual(r["coverage"]["outstanding"], 1)
        self.assertEqual(r["question_budget"]["cap"], 5)
        self.assertEqual(r["next_call"]["args"]["session_id"], r["session_id"])
        self.assertIn("main_reply", r["next_call"]["args"])
        self.assertEqual(r["rounds_run"], 1)

        # 再開: main_reply で前提を更新し、確認点が解消する
        sid = r["session_id"]
        r2 = await tool_consult({"session_id": sid, "main_reply": "個人利用です"}, self.ctx)
        self.assertEqual(r2["session_id"], sid)
        self.assertEqual(r2["stage"], "complete")
        self.assertEqual(r2["open_questions_for_main"], [])
        self.assertEqual(r2["rounds_run"], 2)
        self.assertEqual(r2["coverage"]["status"], "clear")
        self.assertEqual(len(r2["coverage"]["resolved"]), 1)
        self.assertIsNone(r2["next_call"])
        self.assertEqual(r2["consensus"][0]["confidence"], 90)

        # main_reply も question も無い再開はエラー
        bad = await tool_consult({"session_id": sid}, self.ctx)
        self.assertIn("main_reply", bad["error"])
        # ストアにセッションが残っている
        saved = self.store.kv_get("consult", sid)
        self.assertEqual(saved["question"], "A を採用すべき?")
        self.assertEqual(saved["models"], ["nous/m1:free", "nous/m2:free"])

    async def test_question_required(self) -> None:
        r = await tool_consult({}, self.ctx)
        self.assertIn("question", r["error"])

    async def test_review_findings_and_blocking(self) -> None:
        def body(payload):
            if "仕様適合" in _sys(payload):
                return "判定: compliant\n理由: 仕様どおり"
            return ("結論: 条件付き承認\n重要度: required\n指摘:\n"
                    "- [required] security: 入力検証が足りない\n- [nit] readability: 変数名を直す\n"
                    "メインに確認したい点: なし")
        self.body = body
        r = await tool_consult({"question": "この設計を査読", "mode": "review", "draft": "draft 本文",
                                "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        self.assertEqual(r["mode"], "review")
        self.assertEqual(r["stages"], ["quality"])
        self.assertTrue(r["findings_summary"]["blocking"])
        self.assertEqual(r["findings_summary"]["counts"]["required"], 2)
        self.assertEqual(r["findings_summary"]["counts"]["nit"], 2)
        self.assertEqual(len(r["review"]), 2)
        self.assertEqual(r["review"][0]["findings"][0]["axis"], "security")
        self.assertIsNone(r["compliance_summary"])

    async def test_review_unknown_severity_counts_blocking(self) -> None:
        self.body = lambda payload: "結論: たぶん大丈夫\n指摘: 特に問題ない気がする\nメインに確認したい点: なし"
        r = await tool_consult({"question": "査読", "mode": "review", "draft": "d",
                                "models": ["nous/m1:free"]}, self.ctx)
        self.assertTrue(r["findings_summary"]["blocking"])
        self.assertEqual(r["findings_summary"]["unknown"], 1)

    async def test_review_with_basis_runs_compliance_then_quality(self) -> None:
        def body(payload):
            if "仕様適合" in _sys(payload):
                return "判定: noncompliant\n理由: 要件 2 が抜けている"
            return "結論: 承認\n重要度: nit\n指摘:\n- [nit] readability: 誤字\nメインに確認したい点: なし"
        self.body = body
        r = await tool_consult({"question": "査読", "mode": "review", "draft": "d", "basis": "要件 1,2,3",
                                "models": ["nous/m1:free"]}, self.ctx)
        self.assertEqual(r["stages"], ["compliance", "quality"])
        self.assertEqual(r["compliance_summary"]["counts"]["noncompliant"], 1)
        self.assertTrue(r["compliance_summary"]["blocking"])
        self.assertTrue(r["findings_summary"]["blocking"])
        self.assertTrue(r["findings_summary"]["compliance_blocking"])
        self.assertEqual(r["rounds_run"], 2)

    async def test_deep_debate_summary(self) -> None:
        seen = {"debate": 0}

        def body(payload):
            s = _sys(payload)
            if "討論の参加者" in s:
                seen["debate"] += 1
                if payload.get("model") == "m1:free":
                    return "立場: A\n最も強い反論: B の根拠\n応答: それでも A\n未解決: なし"
                return "立場: A に同意する\n最も強い反論: A\n応答: なるほど\n未解決: コスト"
            if payload.get("model") == "m1:free":
                return "結論: A\n確信度: 70\nメインに確認したい点: なし"
            return "結論: B\n確信度: 60\nメインに確認したい点: なし"
        self.body = body
        r = await tool_consult({"question": "A か B か", "debate_depth": "deep",
                                "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        d = r["debate_summary"]
        self.assertIsNotNone(d)
        self.assertEqual(seen["debate"], 2)
        self.assertEqual(len(d["participants"]), 2)
        by = {p["model"]: p for p in d["participants"]}
        self.assertFalse(by["nous/m1:free"]["changed"])
        self.assertTrue(by["nous/m2:free"]["changed"])
        self.assertEqual(by["nous/m2:free"]["final_position"], "A に同意する")
        self.assertTrue(d["unresolved_dissent"])
        self.assertEqual(r["consensus"][1]["conclusion"], "A に同意する")

    async def test_resume_drops_cooling_models(self) -> None:
        def body(payload):
            if "メインからの回答" in _user(payload):
                return "結論: 了解です\n確信度: 90\nメインに確認したい点: なし"
            return "結論: 賛成\n確信度: 80\nメインに確認したい点: 対象は？（既定: 個人）"
        self.body = body
        r1 = await tool_consult({"question": "A を採用?", "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        sid = r1["session_id"]
        self.assertEqual(r1["stage"], "awaiting_main")
        self.store.set_cooldown("nous", "m1:free", time.time() + 600, "rate_limited")
        r2 = await tool_consult({"session_id": sid, "main_reply": "対象は個人です"}, self.ctx)
        self.assertEqual(r2["selection"]["dropped_cooling"], ["nous/m1:free"])
        self.assertEqual(r2["selection"]["models"], ["nous/m2:free"])
        self.assertEqual([c["model"] for c in r2["consensus"]], ["nous/m2:free"])
        # 保存済みセッションのモデルも絞られる（以降の再開でも冷却中を呼ばない）
        saved = self.store.kv_get("consult", sid) or {}
        self.assertEqual(saved["models"], ["nous/m2:free"])

    async def test_resume_all_cooling_returns_error_without_http(self) -> None:
        def body(payload):
            if "メインからの回答" in _user(payload):
                return "結論: 了解\n確信度: 90\nメインに確認したい点: なし"
            return "結論: 賛成\n確信度: 80\nメインに確認したい点: 対象は？（既定: 個人）"
        self.body = body
        r1 = await tool_consult({"question": "A?", "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        sid = r1["session_id"]
        now = time.time()
        for m in ("m1:free", "m2:free"):
            self.store.set_cooldown("nous", m, now + 600, "rate_limited")
        before = len(self.http.chat_calls())
        r2 = await tool_consult({"session_id": sid, "main_reply": "はい"}, self.ctx)
        self.assertIn("クールダウン", r2["error"])
        self.assertEqual(sorted(r2["cooling_models"]), ["nous/m1:free", "nous/m2:free"])
        self.assertIn("nous/m1:free", r2["cooldown_until"])
        self.assertEqual(len(self.http.chat_calls()), before)
        # 保存済みセッションは壊さない
        saved = self.store.kv_get("consult", sid) or {}
        self.assertEqual(saved["models"], ["nous/m1:free", "nous/m2:free"])

    async def test_review_basis_resume_keeps_cooling_models(self) -> None:
        def body(payload):
            if "仕様適合" in _sys(payload):
                return "判定: compliant\n理由: 要件を満たす"
            return "結論: 承認\n重要度: nit\n指摘:\n- [nit] readability: 誤字\nメインに確認したい点: なし"
        self.body = body
        r1 = await tool_consult({"question": "査読", "mode": "review", "draft": "d", "basis": "要件 1",
                                 "models": ["nous/m1:free"]}, self.ctx)
        sid = r1["session_id"]
        self.store.set_cooldown("nous", "m1:free", time.time() + 600, "rate_limited")
        before = len(self.http.chat_calls())
        r2 = await tool_consult({"session_id": sid, "question": "もう一度査読"}, self.ctx)
        self.assertNotIn("error", r2)
        self.assertEqual(r2["selection"]["kept_cooling"], ["nous/m1:free"])
        self.assertGreater(len(self.http.chat_calls()), before)
        self.assertEqual(r2["review"][0]["model"], "nous/m1:free")


if __name__ == "__main__":
    unittest.main()
