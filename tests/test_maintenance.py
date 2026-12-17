"""SQLite 保守: バックアップ・VACUUM・traces 剪定・起動時/CLI 保守。"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import redirect_stdout

from freeagent.__main__ import main
from freeagent.maintenance import run_maintenance, summary_line
from tests.helpers import cleanup, make_ctx


class MaintenanceStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))

    def _fill(self, n: int, ts: float | None = None, size: int = 0) -> None:
        for _ in range(n):
            self.store.add_trace(tool="ask", provider="nous", model="m1:free", status="ok",
                                 error="x" * size, ts=ts)

    def test_backup_copies_rows_consistently(self) -> None:
        self._fill(3)
        self.store.kv_set("k", "a", {"v": 1})
        dest = os.path.join(self.tmp, "nested", "b.db")
        self.assertEqual(self.store.backup(dest), dest)
        self.assertTrue(os.path.exists(dest))
        con = sqlite3.connect(dest)
        try:
            n = con.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
            body = con.execute("SELECT body FROM kv WHERE ns='k' AND key='a'").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(n, 3)
        self.assertEqual(json.loads(body), {"v": 1})
        self.assertIsNone(self.store.meta_get("last_backup_ts"))

    def test_prune_traces_days_and_keep_last(self) -> None:
        now = time.time()
        self.store.add_trace(tool="old", ts=now - 100 * 86400)
        self.store.add_trace(tool="mid", ts=now - 5 * 86400)
        self.store.add_trace(tool="new", ts=now)
        self.assertEqual(self.store.prune_traces(days=30, now=now), 1)
        self.assertEqual(sorted(t["tool"] for t in self.store.traces_since(0)), ["mid", "new"])
        self.assertEqual(self.store.prune_traces(keep_last=1, now=now), 1)
        self.assertEqual([t["tool"] for t in self.store.traces_since(0)], ["new"])
        self.assertEqual(self.store.prune_traces(keep_last=0, now=now), 1)
        self.assertEqual(self.store.traces_since(0), [])

    def test_vacuum_shrinks_after_deleting_bloat(self) -> None:
        self._fill(400, size=2000)
        self.store.prune_traces(keep_last=0)
        before = self.store.size_bytes()
        res = self.store.vacuum()
        after = self.store.size_bytes()
        self.assertIn("db_before", res)
        self.assertIn("db_after", res)
        self.assertLess(after["db"] + after["wal"], before["db"] + before["wal"])
        self.assertLess(after["db"] + after["wal"], 200_000)

    def test_active_cooldowns_and_meta(self) -> None:
        now = time.time()
        self.store.set_cooldown("nous", "m1:free", now + 600, "dead:gone")
        self.store.set_cooldown("nous", "old:free", now - 1, "rate_limited")
        active = self.store.active_cooldowns(now)
        self.assertEqual(list(active), ["nous/m1:free"])
        self.assertEqual(active["nous/m1:free"]["reason"], "dead:gone")
        self.store.meta_set("k", "v1")
        self.store.meta_set("k", "v2")
        self.assertEqual(self.store.meta_get("k"), "v2")
        self.assertIsNone(self.store.meta_get("missing"))


class RunMaintenanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))

    def test_prunes_old_traces_and_vacuums_when_rows_deleted(self) -> None:
        now = time.time()
        self.store.add_trace(tool="old", ts=now - 40 * 86400, error="x" * 1000)
        self.store.add_trace(tool="new", ts=now)
        bdir = os.path.join(self.tmp, "bk")
        res = run_maintenance(self.ctx, now=now, backup_dir=bdir, keep_backups=2)
        self.assertEqual(res["traces_pruned"], 1)
        self.assertIsNotNone(res["vacuum"])
        self.assertIsNotNone(res["backup"])
        self.assertTrue(os.path.exists(res["backup"]))
        self.assertEqual([t["tool"] for t in self.store.traces_since(0)], ["new"])
        self.assertEqual(self.store.meta_get("last_backup_ts"), str(now))
        self.assertIn("traces_pruned=1", summary_line(res))

    def test_backup_is_daily_and_rotates(self) -> None:
        bdir = os.path.join(self.tmp, "bk")
        t0 = 1_800_000_000.0
        r1 = run_maintenance(self.ctx, now=t0, backup_dir=bdir, keep_backups=2, prune_days=0)
        self.assertIsNotNone(r1["backup"])
        self.assertIsNone(r1["vacuum"])  # 消した行が無ければ VACUUM しない
        r2 = run_maintenance(self.ctx, now=t0 + 3600, backup_dir=bdir, keep_backups=2, prune_days=0)
        self.assertTrue(r2["backup_skipped"])
        self.assertIsNone(r2["backup"])
        r3 = run_maintenance(self.ctx, now=t0 + 86400, backup_dir=bdir, keep_backups=2, prune_days=0)
        self.assertIsNotNone(r3["backup"])
        r4 = run_maintenance(self.ctx, now=t0 + 2 * 86400, backup_dir=bdir, keep_backups=2, prune_days=0)
        self.assertIsNotNone(r4["backup"])
        files = sorted(f for f in os.listdir(bdir) if f.endswith(".db"))
        self.assertEqual(len(files), 2)
        self.assertEqual(len(r4["removed_backups"]), 1)
        self.assertIn(os.path.basename(r3["backup"]), files)
        self.assertIn(os.path.basename(r4["backup"]), files)

    def test_forced_backup_and_vacuum(self) -> None:
        bdir = os.path.join(self.tmp, "bk")
        t0 = 1_800_000_000.0
        run_maintenance(self.ctx, now=t0, backup_dir=bdir, prune_days=0)
        res = run_maintenance(self.ctx, now=t0 + 60, backup_dir=bdir, backup=True, vacuum=True, prune_days=0)
        self.assertIsNotNone(res["backup"])
        self.assertIsNotNone(res["vacuum"])


class MaintainCliTest(unittest.TestCase):
    def test_cli_maintain_json(self) -> None:
        tmp = tempfile.mkdtemp(prefix="fa2-cli-")
        self.addCleanup(lambda: cleanup(tmp))
        old = os.environ.get("FREEAGENT_STATE_DIR")
        os.environ["FREEAGENT_STATE_DIR"] = tmp
        self.addCleanup(lambda: os.environ.pop("FREEAGENT_STATE_DIR", None) if old is None
                        else os.environ.__setitem__("FREEAGENT_STATE_DIR", old))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["maintain", "--backup", "--vacuum", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertIsNotNone(data["backup"])
        self.assertIsNotNone(data["vacuum"])
        self.assertTrue(os.path.exists(data["backup"]))
        self.assertTrue(os.path.abspath(data["backup"]).startswith(os.path.abspath(tmp)))
        self.assertTrue(os.path.isdir(os.path.join(tmp, "backups")))

    def test_cli_maintain_text(self) -> None:
        tmp = tempfile.mkdtemp(prefix="fa2-cli2-")
        self.addCleanup(lambda: cleanup(tmp))
        old = os.environ.get("FREEAGENT_STATE_DIR")
        os.environ["FREEAGENT_STATE_DIR"] = tmp
        self.addCleanup(lambda: os.environ.pop("FREEAGENT_STATE_DIR", None) if old is None
                        else os.environ.__setitem__("FREEAGENT_STATE_DIR", old))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["maintain", "--keep-last", "0"])
        self.assertEqual(rc, 0)
        self.assertTrue(buf.getvalue().startswith("maintain: traces_pruned="))


if __name__ == "__main__":
    unittest.main()
