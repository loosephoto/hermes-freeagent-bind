"""freeagent_delegate: opt-in・検証条件の前置き・タイムアウト・実行ファイル不在。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from freeagent.tools.delegate import DELEGATE_VERIFY_PREFIX, _run_delegate, tool_delegate
from tests.helpers import cleanup, make_ctx

FAKE = """import json, sys, time
if "SLEEP" in sys.argv:
    time.sleep(5)
print(json.dumps({"argv": sys.argv[1:]}))
"""


class DelegateTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        self.script = Path(self.tmp) / "fake_hermes.py"
        self.script.write_text(FAKE, encoding="utf-8")
        self.cmd = f'"{sys.executable.replace(chr(92), "/")}" "{str(self.script).replace(chr(92), "/")}"'

    async def test_disabled_by_default(self) -> None:
        r = await tool_delegate({"task": "x"}, self.ctx)
        self.assertFalse(r.get("enabled", True))
        self.assertIn("FREEAGENT_ALLOW_AGENT", r["error"])

    async def test_task_required_when_enabled(self) -> None:
        self.ctx.env["FREEAGENT_ALLOW_AGENT"] = "1"
        r = await tool_delegate({}, self.ctx)
        self.assertIn("task", r["error"])

    async def test_verify_prefix_is_prepended_and_argv_is_chat_q(self) -> None:
        self.ctx.env.update({"FREEAGENT_ALLOW_AGENT": "1", "FREEAGENT_HERMES_BIN": self.cmd})
        r = await tool_delegate({"task": "README を直して"}, self.ctx)
        self.assertTrue(r["verification_enforced"])
        self.assertEqual(r["exit_code"], 0)
        argv = json.loads(r["stdout"])["argv"]
        self.assertEqual(argv[:2], ["chat", "-q"])
        self.assertTrue(argv[2].startswith(DELEGATE_VERIFY_PREFIX))
        self.assertTrue(argv[2].endswith("README を直して"))
        self.assertIn("next_step", r)

    async def test_verify_required_false_passes_raw_task(self) -> None:
        self.ctx.env.update({"FREEAGENT_ALLOW_AGENT": "1", "FREEAGENT_HERMES_BIN": self.cmd})
        r = await tool_delegate({"task": "素の依頼", "verify_required": False}, self.ctx)
        self.assertFalse(r["verification_enforced"])
        self.assertEqual(json.loads(r["stdout"])["argv"], ["chat", "-q", "素の依頼"])

    async def test_timeout_kills_and_reports(self) -> None:
        self.ctx.env.update({"FREEAGENT_ALLOW_AGENT": "1", "FREEAGENT_HERMES_BIN": self.cmd})
        res = await _run_delegate(self.ctx, "SLEEP", 0.3)
        self.assertIn("タイムアウト", res["error"])

    async def test_missing_binary_reports_clearly(self) -> None:
        self.ctx.env.update({"FREEAGENT_ALLOW_AGENT": "1",
                             "FREEAGENT_HERMES_BIN": "C:/nonexistent/hermes-nope.exe"})
        r = await tool_delegate({"task": "x"}, self.ctx)
        self.assertIn("見つかりません", r["error"])


if __name__ == "__main__":
    unittest.main()
