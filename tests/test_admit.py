"""freeagent_admit: 決定論の受付裁定・replay・report 検査・list_recent。"""
from __future__ import annotations

import unittest

from freeagent.tools.admit import admit_gate, admit_policy, tool_admit
from tests.helpers import cleanup, make_ctx

POLICY = {
    "accept_mode": "observe",
    "sources": {"github": {
        "allow": ["alice"],
        "bots": ["ci-bot"],
        "admission": {"default": {"listed_silent": "inferred", "unlisted_addressed": "explicit",
                                  "unlisted_silent": "ignore"}},
    }},
    "rules": [{"id": "r1", "enabled": True}, {"id": "r2", "enabled": False}],
}


class AdmitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))

    def _trig(self, **kw):
        base = {"source": "github", "thread": "th-1", "trigger_id": "t1", "actor": "alice", "kind": "mention"}
        base.update(kw)
        return base

    async def test_default_policy_is_observe_and_ignores_unlisted(self) -> None:
        pol = admit_policy(self.ctx)
        self.assertEqual(pol["accept_mode"], "observe")
        self.assertTrue(pol["version"].startswith("p"))
        r = await tool_admit({"triggers": [self._trig()]}, self.ctx)
        self.assertEqual(r["accept_mode"], "observe")
        self.assertEqual(r["decisions"][0]["disposition"], "ignored")
        self.assertEqual(r["decisions"][0]["basis"], "table_ignore")
        self.assertEqual(r["counts"]["ignored"], 1)

    async def test_policy_rules(self) -> None:
        self.store.kv_set("admit", "policy", POLICY)
        r = await tool_admit({"triggers": [
            self._trig(trigger_id="a1", actor="alice"),                      # listed + addressed → explicit accept
            self._trig(trigger_id="a2", actor="bob", kind="comment"),        # unlisted silent → ignore
            self._trig(trigger_id="a3", actor="bob"),                        # unlisted addressed → explicit accept
            self._trig(trigger_id="a4", actor="alice", kind="comment"),      # listed silent → inferred → would_accept
            self._trig(trigger_id="a5", actor="ci-bot", is_bot=True),        # bot noted → inferred → would_accept
            self._trig(trigger_id="a6", actor="other-bot", is_bot=True),     # unlisted bot → ignore
        ]}, self.ctx)
        d = {x["trigger_id"]: x for x in r["decisions"]}
        self.assertEqual(d["a1"]["disposition"], "accept")
        self.assertEqual(d["a1"]["strength"], "explicit")
        self.assertEqual(d["a1"]["basis"], "listed+addressed")
        self.assertEqual(d["a1"]["mandate"]["rules"], ["r1"])  # enabled のみ
        self.assertEqual(d["a1"]["mandate"]["policy_version"], r["policy_version"])
        self.assertEqual(d["a2"]["disposition"], "ignored")
        self.assertEqual(d["a3"]["strength"], "explicit")
        self.assertEqual(d["a3"]["basis"], "table_explicit")
        self.assertEqual(d["a4"]["disposition"], "would_accept")
        self.assertEqual(d["a4"]["basis"], "table_inferred")
        self.assertEqual(d["a5"]["disposition"], "would_accept")
        self.assertEqual(d["a5"]["strength"], "inferred")
        self.assertEqual(d["a6"]["disposition"], "ignored")
        self.assertEqual(d["a6"]["basis"], "bot_not_listed")
        self.assertEqual(r["counts"], {"accept": 2, "would_accept": 2, "ignored": 2, "replayed": 0, "errors": 0})
        self.assertEqual(r["needs_assessment"], ["a4", "a5"])

    async def test_auto_mode_and_env_override(self) -> None:
        self.store.kv_set("admit", "policy", {**POLICY, "accept_mode": "auto"})
        r = await tool_admit({"triggers": [self._trig(actor="alice", kind="comment")]}, self.ctx)
        self.assertEqual(r["decisions"][0]["disposition"], "accept")
        self.assertEqual(r["decisions"][0]["why"], "auto")
        # env で上書きすると off になる
        self.ctx.env["FREEAGENT_ADMIT_MODE"] = "off"
        r2 = await tool_admit({"triggers": [self._trig(trigger_id="t2", actor="alice", kind="comment")]}, self.ctx)
        self.assertEqual(r2["accept_mode"], "off")
        self.assertEqual(r2["decisions"][0]["disposition"], "ignored")
        self.assertEqual(r2["decisions"][0]["why"], "mode_off")

    async def test_replay_same_key(self) -> None:
        self.store.kv_set("admit", "policy", POLICY)
        t = self._trig(trigger_id="dup", actor="alice")
        r1 = await tool_admit({"triggers": [t]}, self.ctx)
        r2 = await tool_admit({"triggers": [t]}, self.ctx)
        self.assertEqual(r1["counts"]["accept"], 1)
        self.assertEqual(r2["counts"]["replayed"], 1)
        self.assertTrue(r2["decisions"][0]["replayed"])
        self.assertEqual(r2["decisions"][0]["disposition"], "accept")
        self.assertEqual(r2["decisions"][0]["mandate"], r1["decisions"][0]["mandate"])
        # 同じ trigger_id でも thread が違えば別
        r3 = await tool_admit({"triggers": [{**t, "thread": "th-2"}]}, self.ctx)
        self.assertEqual(r3["counts"]["accept"], 1)

    async def test_validation_errors(self) -> None:
        r = await tool_admit({"triggers": []}, self.ctx)
        self.assertIn("triggers", r["error"])
        r2 = await tool_admit({"triggers": [self._trig(trigger_id="")]}, self.ctx)
        self.assertEqual(r2["counts"]["errors"], 1)
        self.assertIn("trigger_id", r2["decisions"][0]["error"])
        r3 = await tool_admit({"triggers": [self._trig(trigger_id=f"x{i}") for i in range(17)]}, self.ctx)
        self.assertIn("多すぎます", r3["error"])
        r4 = await tool_admit({"action": "nope"}, self.ctx)
        self.assertIn("action", r4["error"])

    async def test_list_recent_filters_newest_first(self) -> None:
        self.store.kv_set("admit", "policy", POLICY)
        await tool_admit({"triggers": [self._trig(trigger_id="r1", actor="alice")]}, self.ctx)
        await tool_admit({"triggers": [self._trig(trigger_id="r2", actor="bob", kind="comment")]}, self.ctx)
        await tool_admit({"triggers": [self._trig(trigger_id="r3", actor="alice", kind="comment")]}, self.ctx)
        r = await tool_admit({"action": "list_recent"}, self.ctx)
        self.assertEqual([d["trigger_id"] for d in r["decisions"]], ["r3", "r2", "r1"])
        r2 = await tool_admit({"action": "list_recent", "disposition": "would_accept"}, self.ctx)
        self.assertEqual([d["trigger_id"] for d in r2["decisions"]], ["r3"])
        r3 = await tool_admit({"action": "list_recent", "limit": 1}, self.ctx)
        self.assertEqual(r3["count"], 1)

    async def test_report_checks(self) -> None:
        ok = await tool_admit({"action": "report", "report": {
            "kind": "ready", "evidence": {"commands": [{"cmd": "pytest", "result": "pass"}]}}}, self.ctx)
        self.assertTrue(ok["accepted"])
        self.assertEqual(ok["why"], "ready_with_evidence")
        no_ev = await tool_admit({"action": "report", "report": {"kind": "ready"}}, self.ctx)
        self.assertFalse(no_ev["accepted"])
        self.assertEqual(no_ev["why"], "no_evidence")
        failed = await tool_admit({"action": "report", "report": {
            "kind": "ready", "evidence": {"commands": [{"cmd": "pytest", "result": "fail"}]}}}, self.ctx)
        self.assertFalse(failed["accepted"])
        self.assertEqual(failed["why"], "evidence_failed")
        blocked = await tool_admit({"action": "report", "report": {"kind": "blocked"}}, self.ctx)
        self.assertFalse(blocked["accepted"])
        self.assertEqual(blocked["why"], "no_reason")
        blocked2 = await tool_admit({"action": "report", "report": {"kind": "blocked", "reason": "権限待ち"}},
                                    self.ctx)
        self.assertTrue(blocked2["accepted"])
        progress = await tool_admit({"action": "report", "report": {"kind": "progress"}}, self.ctx)
        self.assertTrue(progress["accepted"])
        bad = await tool_admit({"action": "report", "report": {"kind": "done"}}, self.ctx)
        self.assertFalse(bad["accepted"])
        self.assertEqual(bad["why"], "unknown_kind")

    def test_gate_followup_rules(self) -> None:
        pol = {"accept_mode": "observe", "sources": POLICY["sources"], "rules": [], "version": "p0"}
        # チケットのあるスレッドへの追記
        g = admit_gate(pol, {"source": "github", "actor": "bob", "kind": "comment", "ticket": "t_1"})
        self.assertEqual(g["strength"], "inferred")
        self.assertEqual(g["basis"], "followup+unlisted")
        g2 = admit_gate(pol, {"source": "github", "actor": "alice", "kind": "comment", "ticket": "t_1"})
        self.assertEqual(g2["basis"], "followup+listed")


if __name__ == "__main__":
    unittest.main()
