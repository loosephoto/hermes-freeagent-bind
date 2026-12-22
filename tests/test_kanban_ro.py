"""core/kanban_ro.py: Hermes kanban.db の厳格 Read-Only リーダーのテスト。"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from freeagent.core import kanban_ro as kro
from tests.helpers import cleanup

_MINI_KANBAN_SCHEMA = """
CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT,
    assignee TEXT,
    status TEXT NOT NULL,
    priority INTEGER DEFAULT 0,
    created_by TEXT,
    created_at INTEGER NOT NULL,
    started_at INTEGER,
    completed_at INTEGER,
    tenant TEXT,
    skills TEXT,
    block_kind TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_failure_error TEXT
);
CREATE TABLE task_links (
    parent_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    PRIMARY KEY (parent_id, child_id)
);
CREATE TABLE task_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE task_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    profile TEXT,
    status TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    outcome TEXT,
    summary TEXT,
    metadata TEXT,
    error TEXT
);
"""


def _seed_swarm_db(path: Path, *, worker_statuses=("done", "running"), verifier_status="todo", synth_status="todo") -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_MINI_KANBAN_SCHEMA)
    conn.execute(
        "INSERT INTO tasks(id, title, assignee, status, created_at) VALUES(?,?,?,?,?)",
        ("t_root", "Swarm: Failover", "default", "done", 1000),
    )
    for i, st in enumerate(worker_statuses, start=1):
        wid = f"t_w{i}"
        conn.execute(
            "INSERT INTO tasks(id, title, assignee, status, created_at) VALUES(?,?,?,?,?)",
            (wid, f"Worker {i}", f"prof{i}", st, 1000 + i),
        )
        conn.execute("INSERT INTO task_links(parent_id, child_id) VALUES('t_root', ?)", (wid,))
        if st == "done":
            conn.execute(
                "INSERT INTO task_runs(task_id, profile, status, started_at, ended_at, outcome, summary, metadata) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (wid, f"prof{i}", "done", 1010, 1020, "completed", f"summary {i}",
                 json.dumps({"evidence": {"commands": [{"cmd": "pytest", "result": "pass"}]}})),
            )
    conn.execute(
        "INSERT INTO tasks(id, title, assignee, status, created_at, skills) VALUES(?,?,?,?,?,?)",
        ("t_ver", "Verify swarm outputs", "reviewer", verifier_status, 1010, json.dumps(["requesting-code-review"])),
    )
    conn.execute(
        "INSERT INTO tasks(id, title, assignee, status, created_at, skills) VALUES(?,?,?,?,?,?)",
        ("t_syn", "Synthesize swarm outputs", "default", synth_status, 1011, json.dumps(["humanizer"])),
    )
    for i in range(1, len(worker_statuses) + 1):
        conn.execute("INSERT INTO task_links(parent_id, child_id) VALUES(?, 't_ver')", (f"t_w{i}",))
    conn.execute("INSERT INTO task_links(parent_id, child_id) VALUES('t_ver', 't_syn')")

    topo = {
        "root_id": "t_root",
        "worker_ids": [f"t_w{i}" for i in range(1, len(worker_statuses) + 1)],
        "verifier_id": "t_ver",
        "synthesizer_id": "t_syn",
        "goal": "Multi-region failover plan",
    }
    conn.execute(
        "INSERT INTO task_comments(task_id, author, body, created_at) VALUES(?,?,?,?)",
        ("t_root", "default", kro.format_blackboard_comment("topology", topo), 1001),
    )
    conn.execute(
        "INSERT INTO task_comments(task_id, author, body, created_at) VALUES(?,?,?,?)",
        ("t_root", "prof1", kro.format_blackboard_comment("rpo_target", "30s"), 1005),
    )
    conn.commit()
    conn.close()


class KanbanRoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="fa-kro-")
        self.addCleanup(lambda: cleanup(self.tmp))

    def test_resolve_path_and_reject_traversal(self) -> None:
        p, err = kro.resolve_kanban_db({"HERMES_HOME": self.tmp})
        self.assertEqual(err, "")
        self.assertEqual(p, Path(self.tmp) / "kanban.db")

        p2, err2 = kro.resolve_kanban_db({"HERMES_HOME": self.tmp}, board="release-ops")
        self.assertEqual(err2, "")
        self.assertEqual(p2, Path(self.tmp) / "kanban" / "boards" / "release-ops" / "kanban.db")

        p3, err3 = kro.resolve_kanban_db({"HERMES_HOME": self.tmp}, board="../escape")
        self.assertIsNone(p3)
        self.assertIn("不正な board", err3)

        # フェンス下では HERMES_KANBAN_DB ピンが board 引数より優先
        pinned = str(Path(self.tmp) / "pinned.db")
        p4, err4 = kro.resolve_kanban_db(
            {"HERMES_HOME": self.tmp, "HERMES_KANBAN_DB": pinned, "HERMES_KANBAN_TASK": "t_1"},
            board="other",
        )
        self.assertEqual(err4, "")
        self.assertEqual(p4, Path(pinned))

        # M-2: stale current / archived board は default へフォールバックし、active board のみ採用
        cur_dir = Path(self.tmp) / "kanban"
        cur_dir.mkdir(parents=True, exist_ok=True)
        (cur_dir / "current").write_text("ghost-board\n", encoding="utf-8")
        p_stale, err_stale = kro.resolve_kanban_db({"HERMES_HOME": self.tmp})
        self.assertEqual(err_stale, "")
        self.assertEqual(p_stale, Path(self.tmp) / "kanban.db")

        arch_dir = cur_dir / "boards" / "old-board"
        arch_dir.mkdir(parents=True, exist_ok=True)
        (arch_dir / "board.json").write_text(json.dumps({"archived": True}), encoding="utf-8")
        (cur_dir / "current").write_text("old-board\n", encoding="utf-8")
        p_arch, err_arch = kro.resolve_kanban_db({"HERMES_HOME": self.tmp, "HERMES_KANBAN_BOARD": "old-board"})
        self.assertEqual(err_arch, "")
        self.assertEqual(p_arch, Path(self.tmp) / "kanban.db")

        live_dir = cur_dir / "boards" / "live-board"
        live_dir.mkdir(parents=True, exist_ok=True)
        (live_dir / "board.json").write_text(json.dumps({"archived": False}), encoding="utf-8")
        (cur_dir / "current").write_text("live-board\n", encoding="utf-8")
        p_live, err_live = kro.resolve_kanban_db({"HERMES_HOME": self.tmp})
        self.assertEqual(err_live, "")
        self.assertEqual(p_live, live_dir / "kanban.db")

    def test_open_ro_refuses_writes_and_missing_files(self) -> None:
        missing = Path(self.tmp) / "nope.db"
        with self.assertRaises(FileNotFoundError):
            kro.open_ro(missing)
        # 不在の DB を絶対に作らない
        self.assertFalse(missing.exists())

        db = Path(self.tmp) / "kanban.db"
        _seed_swarm_db(db)
        conn = kro.open_ro(db)
        self.addCleanup(conn.close)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("UPDATE tasks SET status='blocked' WHERE id='t_root'")

    def test_snapshot_stages_blackboard_and_list(self) -> None:
        db = Path(self.tmp) / "kanban.db"
        _seed_swarm_db(db, worker_statuses=("done", "running"))
        snap = kro.read_swarm_snapshot(db, "t_root")
        self.assertTrue(snap["found"])
        self.assertEqual(snap["stage"], "workers_running")
        self.assertEqual(snap["progress"]["workers_done"], 1)
        self.assertEqual(snap["progress"]["workers_total"], 2)
        self.assertEqual(snap["blackboard"]["rpo_target"], "30s")
        self.assertEqual(snap["blackboard_authors"]["rpo_target"], "prof1")
        self.assertEqual(snap["workers"][0]["latest_run"]["summary"], "summary 1")

        listed = kro.list_swarms(db)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["swarm_id"], "t_root")
        self.assertEqual(listed[0]["stage"], "workers_running")

        # 完了ステージ確認
        db2 = Path(self.tmp) / "done.db"
        _seed_swarm_db(db2, worker_statuses=("done", "done"), verifier_status="done", synth_status="done")
        snap2 = kro.read_swarm_snapshot(db2, "t_root")
        self.assertEqual(snap2["stage"], "completed")


if __name__ == "__main__":
    unittest.main()
