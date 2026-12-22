"""freeagent_swarm: Kanban Swarm 協調・検証・起動・観測・think/diagnose 連携のテスト。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from freeagent.core import kanban_ro as kro
from freeagent.protocol import MCPServer
from freeagent.render import render
from freeagent.tools.models import tool_diagnose
from freeagent.tools.swarm import tool_swarm
from freeagent.tools.think import tool_think
from tests.helpers import CATALOG, cleanup, make_ctx, openai_ok
from tests.test_kanban_ro import _seed_swarm_db

FAKE_SWARM_CLI = """import json, sys
argv = sys.argv[1:]
if "FAIL" in argv:
    sys.stderr.write("boom\\n")
    sys.exit(2)
out = {
    "root_id": "t_root_new",
    "worker_ids": ["t_w1", "t_w2"],
    "verifier_id": "t_ver",
    "synthesizer_id": "t_syn",
    "argv": argv,
}
if "STDERR_JSON" in argv:
    sys.stderr.write(json.dumps(out) + "\\n")
else:
    print(json.dumps(out))
"""


class SwarmToolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        self.script = Path(self.tmp) / "fake_hermes_swarm.py"
        self.script.write_text(FAKE_SWARM_CLI, encoding="utf-8")
        self.cmd = f'"{sys.executable.replace(chr(92), "/")}" "{str(self.script).replace(chr(92), "/")}"'

    async def test_plan_deterministic_and_llm(self) -> None:
        r = await tool_swarm({
            "action": "plan",
            "goal": "マルチリージョン障害対策",
            "profiles": ["researcher", "reviewer"],
        }, self.ctx)
        self.assertEqual(r["action"], "plan")
        self.assertFalse(r["used_llm"])
        self.assertEqual(len(r["workers"]), 3)
        self.assertEqual(r["verifier"], "reviewer")
        self.assertIn("kanban", r["cli_command"])
        self.assertIn("swarm", r["cli_command"])
        self.assertIn("swarm plan", render("freeagent_swarm", r))

        plan_json = json.dumps({
            "workers": [
                {"profile": "researcher", "title": "障害パターン調査", "skills": ["arxiv"]},
                {"profile": "architect", "title": "フェイルオーバー設計", "skills": []},
            ],
            "verifier": "reviewer",
            "synthesizer": "writer",
            "criteria": ["RPO 30秒以内を数値で示す"],
            "blackboard_keys": ["rpo_target"],
        }, ensure_ascii=False)
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 200, openai_ok(plan_json))]
        r2 = await tool_swarm({
            "action": "plan",
            "goal": "マルチリージョン障害対策",
            "profiles": ["researcher", "architect", "reviewer", "writer"],
            "use_llm": True,
        }, self.ctx)
        self.assertTrue(r2["used_llm"])
        self.assertEqual(len(r2["workers"]), 2)
        self.assertEqual(r2["workers"][0]["skills"], ["arxiv"])
        self.assertEqual(r2["verifier"], "reviewer")
        self.assertEqual(r2["synthesizer"], "writer")
        self.assertEqual(r2["blackboard_keys"], ["rpo_target"])

    async def test_launch_dry_run_gate_fence_and_real_cli(self) -> None:
        base_args = {
            "action": "launch",
            "goal": "Swarm 試験",
            "workers": ["default:調査", {"profile": "default", "title": "実装", "skills": ["tdd"]}],
            "verifier": "reviewer",
            "synthesizer": "default",
        }
        # 既定は無効
        r_off = await tool_swarm(base_args, self.ctx)
        self.assertFalse(r_off.get("enabled", True))
        self.assertIn("FREEAGENT_ALLOW", r_off["error"])

        # dry_run は既定無効のままでもコマンド案を返す
        r_dry = await tool_swarm({**base_args, "dry_run": True}, self.ctx)
        self.assertTrue(r_dry["dry_run"])
        self.assertFalse(r_dry["launched"])
        self.assertIn("--worker", r_dry["argv"])
        self.assertIn("dry_run", render("freeagent_swarm", r_dry))

        # フェンス環境では opt-in でも拒否
        self.ctx.env.update({
            "FREEAGENT_ALLOW_SWARM_LAUNCH": "1",
            "FREEAGENT_HERMES_BIN": self.cmd,
            "HERMES_DELEGATED_CHILD_CONTEXT": self.tmp,
        })
        r_fenced = await tool_swarm(base_args, self.ctx)
        self.assertTrue(r_fenced.get("fenced"))
        self.assertIn("フェンス", r_fenced["error"])

        # フェンス解除で起票成功し、swarm_cards に自動登録される
        self.ctx.env.pop("HERMES_DELEGATED_CHILD_CONTEXT", None)
        r_ok = await tool_swarm({**base_args, "board": "ops", "idempotency_key": "k1"}, self.ctx)
        self.assertTrue(r_ok["launched"])
        self.assertEqual(r_ok["root_id"], "t_root_new")
        self.assertEqual(r_ok["worker_ids"], ["t_w1", "t_w2"])
        cards = {c["card_id"]: c for c in self.store.swarm_cards("t_root_new")}
        self.assertEqual(cards["t_root_new"]["role"], "root")
        self.assertEqual(cards["t_w1"]["role"], "worker")
        self.assertEqual(cards["t_ver"]["role"], "verifier")
        self.assertEqual(cards["t_syn"]["role"], "synthesizer")
        self.assertIn("t_root_new", render("freeagent_swarm", r_ok))

        # Windows hermes.exe のように JSON が stderr へ出た場合も取得できる
        r_stderr = await tool_swarm({**base_args, "goal": "STDERR_JSON"}, self.ctx)
        self.assertTrue(r_stderr["launched"])
        self.assertEqual(r_stderr["root_id"], "t_root_new")

    async def test_post_blackboard_conflicts_handoff_and_blocker(self) -> None:
        r1 = await tool_swarm({
            "action": "post", "swarm_id": "t_root", "card": "t_w1", "role": "worker", "author": "w1",
            "kind": "blackboard", "key": "api_ver", "value": "v2",
        }, self.ctx)
        self.assertEqual(r1["kanban_comment_body"], kro.format_blackboard_comment("api_ver", "v2"))
        self.assertEqual(r1["blackboard_conflicts"], [])
        self.assertIn("swarm post", render("freeagent_swarm", r1))

        # 別ワーカーが同キーに別値を書くと競合検出
        r2 = await tool_swarm({
            "action": "post", "swarm_id": "t_root", "card": "t_w2", "role": "worker", "author": "w2",
            "kind": "blackboard", "key": "api_ver", "value": "v3",
        }, self.ctx)
        self.assertEqual(len(r2["blackboard_conflicts"]), 1)

        # 証拠付きハンドオフ
        rh = await tool_swarm({
            "action": "post", "swarm_id": "t_root", "card": "t_w1", "kind": "handoff",
            "summary": "API 調査完了", "evidence": {"commands": [{"cmd": "pytest", "result": "pass"}]},
        }, self.ctx)
        self.assertTrue(rh["evidence_check"]["ok"])

        # ブロッカー記録と解消
        rb = await tool_swarm({
            "action": "post", "swarm_id": "t_root", "card": "t_w2", "kind": "blocker",
            "key": "auth_wall", "reason": "API 権限が不足",
        }, self.ctx)
        self.assertEqual(rb["note"]["kind"], "blocker")
        ctx_before = await tool_swarm({"action": "context", "swarm_id": "t_root"}, self.ctx)
        self.assertEqual(len(ctx_before["open_blockers"]), 1)

        await tool_swarm({
            "action": "post", "swarm_id": "t_root", "card": "t_ver", "role": "verifier",
            "kind": "decision", "summary": "権限付与を確認", "resolved_blocker": "auth_wall",
        }, self.ctx)
        ctx_after = await tool_swarm({"action": "context", "swarm_id": "t_root"}, self.ctx)
        self.assertEqual(ctx_after["open_blockers"], [])

    async def test_context_merges_thoughts_kanban_ro_and_traces(self) -> None:
        db = Path(self.tmp) / "kanban.db"
        _seed_swarm_db(db, worker_statuses=("done", "running"))
        self.ctx.env["FREEAGENT_KANBAN_DB"] = str(db)

        # ワーカー 1 が思考台帳を swarm 紐づけで書く
        th = await tool_think({
            "card": "t_w1", "swarm": "t_root", "question": "障害対策",
            "thought": "結論: Active-Active を採用", "kind": "conclusion", "next_thought_needed": False,
        }, self.ctx)
        self.assertEqual(th["swarm"], "t_root")

        # MCPServer 経由で freeagent_ask を card="t_w1" で呼ぶと swarm が自動解決され traces に載る
        server = MCPServer(self.ctx)
        async def noop(_m):
            return None
        res = await server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "freeagent_ask",
                                              "arguments": {"prompt": "hi", "model": "nous/m1:free", "card": "t_w1"}}},
                                  noop)
        self.assertFalse(res["result"]["isError"])

        # state.db 側にもブラックボード追記（kanban.db 側 rpo_target とマージ＋unsynced 検出）
        await tool_swarm({
            "action": "post", "swarm_id": "t_root", "card": "t_w1", "kind": "blackboard",
            "key": "local_only", "value": True,
        }, self.ctx)

        got = await tool_swarm({"action": "context", "swarm_id": "t_root"}, self.ctx)
        self.assertEqual(got["stage"], "workers_running")
        self.assertEqual(got["blackboard"]["values"]["rpo_target"], "30s")
        self.assertEqual(got["blackboard"]["values"]["local_only"], True)
        self.assertIn("local_only", got["blackboard"]["unsynced_keys"])
        self.assertEqual(len(got["thoughts"]), 1)
        self.assertEqual(got["thoughts"][0]["card_id"], "t_w1")
        self.assertIn("Active-Active", got["thoughts"][0]["conclusions"][0])
        self.assertEqual(got["traces"]["total_calls"], 1)
        self.assertIn("t_w1", got["traces"]["by_card"])

        # diagnose でも swarm / card で絞れる
        diag = await tool_diagnose({"swarm": "t_root"}, self.ctx)
        self.assertEqual(diag["total"], 1)
        self.assertEqual(diag["swarm"], "t_root")
        self.assertIn("t_w1", diag["by_card"])
        self.assertIn("swarm=t_root", render("freeagent_diagnose", diag))

    async def test_verify_gate_deterministic_and_llm_then_synthesize(self) -> None:
        db = Path(self.tmp) / "kanban.db"
        _seed_swarm_db(db, worker_statuses=("done", "done"))
        self.ctx.env["FREEAGENT_KANBAN_DB"] = str(db)

        # まず必須キー欠落と競合で fail になることを確認
        await tool_swarm({"action": "post", "swarm_id": "t_root", "card": "t_w1", "kind": "blackboard", "key": "k", "value": 1}, self.ctx)
        await tool_swarm({"action": "post", "swarm_id": "t_root", "card": "t_w2", "kind": "blackboard", "key": "k", "value": 2}, self.ctx)
        v_fail = await tool_swarm({
            "action": "verify", "swarm_id": "t_root", "card": "t_ver", "required_keys": ["rpo_target", "missing_key"],
        }, self.ctx)
        self.assertFalse(v_fail["passed"])
        self.assertEqual(v_fail["gate"], "fail")
        self.assertTrue(v_fail["caller_authorized"])
        self.assertTrue(v_fail["recorded"])
        kinds = {it["kind"] for it in v_fail["issues"]}
        self.assertIn("missing_blackboard_key", kinds)
        self.assertIn("blackboard_conflict", kinds)
        self.assertTrue(v_fail["block_reason"])
        self.assertIn("gate=fail", render("freeagent_swarm", v_fail))

        # ゲート未通過なので synthesize(use_llm=True) は安全にブロックされる
        s_blocked = await tool_swarm({"action": "synthesize", "swarm_id": "t_root", "use_llm": True}, self.ctx)
        self.assertFalse(s_blocked["gate_passed"])
        self.assertTrue(s_blocked.get("blocked_by_gate"))
        self.assertNotIn("draft", s_blocked)

        # verifier が競合を解決し、必須キーも埋めて再 verify（LLM 査読も併用）
        await tool_swarm({"action": "post", "swarm_id": "t_root", "card": "t_ver", "role": "verifier",
                          "kind": "blackboard", "key": "k", "value": 1}, self.ctx)
        await tool_swarm({"action": "post", "swarm_id": "t_root", "card": "t_ver", "role": "verifier",
                          "kind": "blackboard", "key": "missing_key", "value": "ready"}, self.ctx)
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 200, openai_ok("判定: pass\n全項目に検証コマンドがあり矛盾なし。"))]
        v_pass = await tool_swarm({
            "action": "verify", "swarm_id": "t_root", "card": "t_ver", "required_keys": ["rpo_target", "missing_key"],
            "review_with_llm": True, "size": 1,
        }, self.ctx)
        self.assertTrue(v_pass["passed"])
        self.assertEqual(v_pass["gate"], "pass")
        self.assertTrue(v_pass["caller_authorized"])
        self.assertTrue(v_pass["recorded"])
        self.assertEqual(v_pass["gate_metadata"]["gate"], "pass")
        self.assertEqual(v_pass["llm_review"]["verdict"], "pass")
        self.assertIn("gate=pass", render("freeagent_swarm", v_pass))

        # ゲート通過後に synthesize(use_llm=True) で統合下書きが返る
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 200, openai_ok("# 最終計画\nRPO 30秒を達成します。"))]
        s_ok = await tool_swarm({"action": "synthesize", "swarm_id": "t_root", "use_llm": True}, self.ctx)
        self.assertTrue(s_ok["gate_passed"])
        self.assertEqual(s_ok["gate_source"], "state_gate")
        self.assertIn("RPO 30秒", s_ok["draft"])
        self.assertIn("gate_passed=True", render("freeagent_swarm", s_ok))

    async def test_verify_caller_binding_prevents_worker_forging_gate(self) -> None:
        db = Path(self.tmp) / "kanban.db"
        _seed_swarm_db(db, worker_statuses=("done", "running"))
        self.ctx.env["FREEAGENT_KANBAN_DB"] = str(db)

        # Worker t_w1 が expected_workers を縮小＋require_evidence=False でゲート偽造を試みても拒否される
        forged = await tool_swarm({
            "action": "verify", "swarm_id": "t_root", "card": "t_w1",
            "expected_workers": ["t_w1"], "require_evidence": False,
        }, self.ctx)
        self.assertFalse(forged["caller_authorized"])
        self.assertFalse(forged["recorded"])
        self.assertFalse(forged["passed"])  # t_w2 が強制的に含まれるため未完了で fail
        self.assertEqual({w["card_id"] for w in forged["workers_checked"]}, {"t_w1", "t_w2"})
        self.assertIn("gate_warning", forged)

        # card を省略して Verifier が存在する Swarm のゲート記録を試みても記録されない
        anon = await tool_swarm({"action": "verify", "swarm_id": "t_root"}, self.ctx)
        self.assertFalse(anon["caller_authorized"])
        self.assertFalse(anon["recorded"])

        # synthesize も未承認状態のまま
        syn = await tool_swarm({"action": "synthesize", "swarm_id": "t_root"}, self.ctx)
        self.assertFalse(syn["gate_passed"])

    async def test_verify_llm_japanese_verdict_and_fail_closed(self) -> None:
        from freeagent.tools.swarm import _parse_gate_verdict
        self.assertEqual(_parse_gate_verdict("判定: 不合格です\n根拠不足"), "fail")
        self.assertEqual(_parse_gate_verdict("判定: 失敗しました"), "fail")
        self.assertEqual(_parse_gate_verdict("判定: 合格しません"), "fail")
        self.assertEqual(_parse_gate_verdict("判定: 承認できません"), "fail")
        self.assertEqual(_parse_gate_verdict("判定: 合格です"), "pass")
        self.assertEqual(_parse_gate_verdict("判定: 承認します"), "pass")
        self.assertEqual(_parse_gate_verdict("判定: 未確定です"), "inconclusive")

        db = Path(self.tmp) / "kanban.db"
        _seed_swarm_db(db, worker_statuses=("done", "done"))
        self.ctx.env["FREEAGENT_KANBAN_DB"] = str(db)

        # 日本語の不合格応答は fail になる
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 200, openai_ok("判定: 不合格です\nテスト未確認。"))]
        v_ja = await tool_swarm({
            "action": "verify", "swarm_id": "t_root", "card": "t_ver", "review_with_llm": True, "size": 1,
        }, self.ctx)
        self.assertFalse(v_ja["passed"])
        self.assertEqual(v_ja["llm_review"]["verdict"], "fail")
        self.assertIn("llm_review_fail", {it["kind"] for it in v_ja["issues"]})

        # 全モデル 500 障害時は fail-closed（inconclusive で fail）になる
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 500, {"error": "down"})]
        v_err = await tool_swarm({
            "action": "verify", "swarm_id": "t_root", "card": "t_ver", "review_with_llm": True, "size": 1,
        }, self.ctx)
        self.assertFalse(v_err["passed"])
        self.assertEqual(v_err["llm_review"]["verdict"], "inconclusive")
        self.assertIn("llm_review_inconclusive", {it["kind"] for it in v_err["issues"]})

    async def test_post_role_preserved_workers_done_colon_title_blocker_and_handoff_dict(self) -> None:
        # Low-4: dict worker の title に ':' が含まれると拒否される
        bad_plan = await tool_swarm({
            "action": "plan", "goal": "audit",
            "workers": [{"profile": "default", "title": "Audit C:/repo"}],
        }, self.ctx)
        self.assertIn("error", bad_plan)

        # M-1: verifier ロール登録後に role 省略で post しても verifier が worker に上書きされない
        await tool_swarm({"action": "post", "swarm_id": "t_m1", "card": "t_w1", "role": "worker",
                          "kind": "handoff", "summary": "w1 done",
                          "evidence": {"commands": [{"cmd": "pytest", "result": "pass"}]}}, self.ctx)
        await tool_swarm({"action": "post", "swarm_id": "t_m1", "card": "t_ver", "role": "verifier",
                          "kind": "note", "summary": "init"}, self.ctx)
        await tool_swarm({"action": "post", "swarm_id": "t_m1", "card": "t_ver",
                          "kind": "handoff", "value": {"checked": 1},
                          "evidence": {"commands": [{"cmd": "check", "result": "pass"}]}}, self.ctx)
        cards = {c["card_id"]: c["role"] for c in self.ctx.store.swarm_cards("t_m1")}
        self.assertEqual(cards["t_ver"], "verifier")
        self.ctx.env["HERMES_HOME"] = self.tmp  # state_only
        st = await tool_swarm({"action": "status", "swarm_id": "t_m1"}, self.ctx)
        self.assertEqual(st["progress"]["workers_done"], 1)
        self.assertEqual(st["progress"]["workers_total"], 1)

        # Low-3: summary なし dict value の handoff が JSON 化されて summary に残る
        ctx_out = await tool_swarm({"action": "context", "swarm_id": "t_m1"}, self.ctx)
        ver_ho = [h for h in ctx_out["handoffs"] if h["card_id"] == "t_ver"][-1]
        self.assertIn('"checked": 1', ver_ho["body"]["summary"])
        self.assertEqual(ver_ho["body"]["value"], {"checked": 1})

        # Low-6: 証拠なし handoff では既存ブロッカーが解決扱いにならない
        await tool_swarm({"action": "post", "swarm_id": "t_blk", "card": "t_w1", "kind": "blocker", "reason": "need env"}, self.ctx)
        await tool_swarm({"action": "post", "swarm_id": "t_blk", "card": "t_w1", "kind": "handoff", "summary": "no evidence"}, self.ctx)
        st_b1 = await tool_swarm({"action": "status", "swarm_id": "t_blk"}, self.ctx)
        self.assertEqual(len(st_b1["open_blockers"]), 1)

        # Low-2: 多数の note が積まれても context(limit=5) が古い未解決ブロッカーを落とさない
        for i in range(10):
            await tool_swarm({"action": "post", "swarm_id": "t_blk", "card": "t_w1", "kind": "note", "summary": f"n{i}"}, self.ctx)
        ctx_b = await tool_swarm({"action": "context", "swarm_id": "t_blk", "limit": 5}, self.ctx)
        self.assertEqual(len(ctx_b["open_blockers"]), 1)

        # 証拠付き pass handoff でようやくブロッカーが解消される
        await tool_swarm({"action": "post", "swarm_id": "t_blk", "card": "t_w1", "kind": "handoff",
                          "summary": "verified", "evidence": {"commands": [{"cmd": "ok", "result": "pass"}]}}, self.ctx)
        st_b2 = await tool_swarm({"action": "status", "swarm_id": "t_blk"}, self.ctx)
        self.assertEqual(len(st_b2["open_blockers"]), 0)

    async def test_verify_detects_missing_or_failed_evidence(self) -> None:
        await tool_swarm({
            "action": "post", "swarm_id": "t_s2", "card": "t_w1", "kind": "handoff",
            "summary": "やったつもり",
        }, self.ctx)
        await tool_swarm({
            "action": "post", "swarm_id": "t_s2", "card": "t_w2", "kind": "handoff",
            "summary": "テスト失敗", "evidence": {"commands": [{"cmd": "pytest", "result": "fail"}]},
        }, self.ctx)
        v = await tool_swarm({"action": "verify", "swarm_id": "t_s2", "expected_workers": ["t_w1", "t_w2", "t_w3"]}, self.ctx)
        self.assertFalse(v["passed"])
        by_card = {it.get("card_id"): it["kind"] for it in v["issues"]}
        self.assertEqual(by_card["t_w1"], "evidence_unmet")
        self.assertEqual(by_card["t_w2"], "evidence_unmet")
        self.assertEqual(by_card["t_w3"], "worker_incomplete")

    async def test_status_and_list_graceful_without_kanban_db(self) -> None:
        self.ctx.env["HERMES_HOME"] = self.tmp  # kanban.db 不在
        await tool_swarm({"action": "post", "swarm_id": "t_only_state", "card": "t_w1", "kind": "note", "summary": "memo"}, self.ctx)
        st = await tool_swarm({"action": "status", "swarm_id": "t_only_state"}, self.ctx)
        self.assertFalse(st["kanban_available"])
        self.assertEqual(st["stage"], "state_only")
        self.assertIn("swarm status", render("freeagent_swarm", st))

        # swarm_id 省略の status は list を返す
        lst = await tool_swarm({"action": "status"}, self.ctx)
        self.assertEqual(lst["action"], "list")
        self.assertEqual(lst["count"], 1)
        self.assertEqual(lst["swarms"][0]["swarm_id"], "t_only_state")
        self.assertIn("swarm list", render("freeagent_swarm", lst))


if __name__ == "__main__":
    unittest.main()
