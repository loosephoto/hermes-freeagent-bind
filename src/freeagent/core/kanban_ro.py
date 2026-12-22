"""Hermes の kanban.db を厳格な読み取り専用（?mode=ro + PRAGMA query_only=ON）で読む。

- 書き込み・DB 作成・マイグレーションは一切行わない（状態の持ち主は常に Hermes KANBAN）。
- Hermes の kanban_swarm.py（v1 トポロジと [swarm:blackboard] コメント規約）に合わせる。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Mapping

BLACKBOARD_PREFIX = "[swarm:blackboard] "
_BOARD_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def format_blackboard_comment(key: str, value: Any) -> str:
    """Hermes kanban_swarm.post_blackboard_update と同じコメント本文を組み立てる。"""
    payload = json.dumps({"key": key, "value": value}, ensure_ascii=False, sort_keys=True)
    return BLACKBOARD_PREFIX + payload


def _hermes_home(env: Mapping[str, str]) -> Path:
    for var in ("HERMES_KANBAN_HOME", "HERMES_HOME"):
        val = str(env.get(var) or "").strip()
        if val:
            return Path(val).expanduser()
    if os.name == "nt":
        la = str(env.get("LOCALAPPDATA") or os.environ.get("LOCALAPPDATA") or "").strip()
        if la:
            cand = Path(la) / "hermes"
            if cand.exists():
                return cand
    return Path.home() / ".hermes"


def _validate_slug(slug: str) -> str | None:
    s = slug.strip().lower()
    if not s:
        return "default"
    if s == "default":
        return "default"
    if _BOARD_SLUG_RE.match(s):
        return s
    return None


def _board_usable(home: Path, slug: str) -> bool:
    """ボードが存在しアーカイブ済みでないかを返す（Hermes get_current_board 互換）。"""
    if slug == "default":
        return True
    bdir = home / "kanban" / "boards" / slug
    meta_path = bdir / "board.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
            if isinstance(meta, dict) and meta.get("archived"):
                return False
            return True
        except Exception:
            return False
    return (bdir / "kanban.db").is_file()


def resolve_kanban_db(
    env: Mapping[str, str],
    *,
    db_path: str = "",
    board: str = "",
) -> tuple[Path | None, str]:
    """Hermes の kanban.db パスを解決する。エラー時は (None, 理由)。"""
    explicit_path = str(db_path or "").strip()
    if explicit_path:
        return Path(explicit_path).expanduser(), ""
    fenced = bool(str(env.get("HERMES_DELEGATED_CHILD_CONTEXT") or "").strip()
                  or str(env.get("HERMES_KANBAN_TASK") or "").strip())
    board_arg = str(board or "").strip()
    if board_arg:
        slug = _validate_slug(board_arg)
        if slug is None:
            return None, f"不正な board 名です: {board_arg!r}（英小文字・数字・ハイフン・アンダースコアのみ）"
    else:
        slug = None

    # FREEAGENT_KANBAN_DB / HERMES_KANBAN_DB のピン（board 未指定またはフェンス下）
    for pin_var in ("FREEAGENT_KANBAN_DB", "HERMES_KANBAN_DB"):
        pin = str(env.get(pin_var) or "").strip()
        if pin and (slug is None or fenced):
            return Path(pin).expanduser(), ""

    home = _hermes_home(env)
    if slug is None:
        env_board = str(env.get("HERMES_KANBAN_BOARD") or "").strip()
        if env_board:
            cand = _validate_slug(env_board)
            if cand and _board_usable(home, cand):
                slug = cand
    if slug is None:
        cur_file = home / "kanban" / "current"
        if cur_file.is_file():
            try:
                raw = cur_file.read_text(encoding="utf-8-sig").strip()
                if raw:
                    cand = _validate_slug(raw)
                    if cand and _board_usable(home, cand):
                        slug = cand
            except OSError:
                slug = None
    if not slug or slug == "default":
        return home / "kanban.db", ""
    return home / "kanban" / "boards" / slug / "kanban.db", ""


def open_ro(path: Path) -> sqlite3.Connection:
    """既存の SQLite DB を厳格な read-only で開く（無ければ FileNotFoundError）。"""
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"kanban.db が見つかりません: {resolved}")
    uri = resolved.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.row_factory = sqlite3.Row
        conn.text_factory = lambda b: b.decode("utf-8", "replace")
    except Exception:
        conn.close()
        raise
    return conn


def _json_dict(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw)
    except Exception:
        return {}
    return val if isinstance(val, dict) else {}


def _json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    try:
        val = json.loads(raw)
    except Exception:
        return []
    return [str(x) for x in val if x] if isinstance(val, list) else []


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", (name,)
    ).fetchone()
    return row is not None


def _table_cols(conn: sqlite3.Connection, name: str) -> set[str]:
    return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({name})").fetchall()}


def _row_get(row: sqlite3.Row, col: str, default: Any = None) -> Any:
    keys = row.keys()
    return row[col] if col in keys else default


def _parse_blackboard_rows(rows: list[sqlite3.Row]) -> tuple[dict[str, Any], dict[str, str]]:
    merged: dict[str, Any] = {}
    authors: dict[str, str] = {}
    for r in rows:
        body = str(r["body"] or "")
        if not body.startswith(BLACKBOARD_PREFIX):
            continue
        try:
            payload = json.loads(body[len(BLACKBOARD_PREFIX):])
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        key = payload.get("key")
        if not isinstance(key, str) or not key:
            continue
        merged[key] = payload.get("value")
        authors[key] = str(r["author"] or "")
    return merged, authors


def _read_task_brief(conn: sqlite3.Connection, task_id: str, has_runs: bool) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if row is None:
        return None
    latest_run: dict[str, Any] | None = None
    if has_runs:
        rrow = conn.execute(
            "SELECT * FROM task_runs WHERE task_id=? ORDER BY id DESC LIMIT 1", (task_id,)
        ).fetchone()
        if rrow is not None:
            latest_run = {
                "id": _row_get(rrow, "id"),
                "profile": _row_get(rrow, "profile") or "",
                "status": _row_get(rrow, "status") or "",
                "outcome": _row_get(rrow, "outcome") or "",
                "summary": _row_get(rrow, "summary") or "",
                "metadata": _json_dict(_row_get(rrow, "metadata")),
                "error": _row_get(rrow, "error") or "",
                "started_at": _row_get(rrow, "started_at"),
                "ended_at": _row_get(rrow, "ended_at"),
            }
    return {
        "id": str(row["id"]),
        "title": str(_row_get(row, "title") or ""),
        "assignee": str(_row_get(row, "assignee") or ""),
        "status": str(_row_get(row, "status") or ""),
        "priority": int(_row_get(row, "priority") or 0),
        "tenant": str(_row_get(row, "tenant") or ""),
        "skills": _json_list(_row_get(row, "skills")),
        "block_kind": str(_row_get(row, "block_kind") or ""),
        "consecutive_failures": int(_row_get(row, "consecutive_failures") or 0),
        "last_failure_error": str(_row_get(row, "last_failure_error") or ""),
        "created_at": _row_get(row, "created_at"),
        "started_at": _row_get(row, "started_at"),
        "completed_at": _row_get(row, "completed_at"),
        "latest_run": latest_run,
    }


def _infer_topology_from_links(conn: sqlite3.Connection, root_id: str) -> tuple[list[str], str, str]:
    if not _has_table(conn, "task_links"):
        return [], "", ""
    workers = [
        str(r["child_id"])
        for r in conn.execute("SELECT child_id FROM task_links WHERE parent_id=? ORDER BY child_id", (root_id,)).fetchall()
    ]
    if not workers:
        return [], "", ""
    placeholders = ",".join("?" for _ in workers)
    verifiers = [
        str(r["child_id"])
        for r in conn.execute(
            f"SELECT DISTINCT child_id FROM task_links WHERE parent_id IN ({placeholders}) ORDER BY child_id",
            tuple(workers),
        ).fetchall()
        if str(r["child_id"]) not in workers and str(r["child_id"]) != root_id
    ]
    verifier_id = verifiers[0] if verifiers else ""
    synthesizer_id = ""
    if verifier_id:
        synths = [
            str(r["child_id"])
            for r in conn.execute(
                "SELECT child_id FROM task_links WHERE parent_id=? ORDER BY child_id", (verifier_id,)
            ).fetchall()
        ]
        synthesizer_id = synths[0] if synths else ""
    return workers, verifier_id, synthesizer_id


def _compute_stage(
    workers: list[dict[str, Any]],
    verifier: dict[str, Any] | None,
    synthesizer: dict[str, Any] | None,
) -> str:
    if synthesizer and synthesizer.get("status") == "done":
        return "completed"
    all_nodes = [*workers, *([verifier] if verifier else []), *([synthesizer] if synthesizer else [])]
    if any(n.get("status") == "blocked" for n in workers):
        return "workers_blocked"
    if any(n.get("status") == "blocked" for n in all_nodes):
        return "blocked"
    if synthesizer and synthesizer.get("status") in ("running", "ready", "review"):
        return "synthesizing"
    if verifier and verifier.get("status") == "done":
        return "synthesizing"
    if verifier and verifier.get("status") in ("running", "ready", "review"):
        return "verifying"
    if workers and all(w.get("status") == "done" for w in workers):
        return "verifying"
    if any(w.get("status") in ("running", "ready", "review") for w in workers):
        return "workers_running"
    return "planning"


def read_swarm_snapshot(path: Path, root_id: str) -> dict[str, Any]:
    """kanban.db から指定 root_id の Swarm トポロジ・進捗・ブラックボード・最新 run を読み取る。"""
    conn = open_ro(path)
    try:
        if not _has_table(conn, "tasks"):
            return {"found": False, "error": f"kanban.db に tasks テーブルがありません: {path}"}
        has_runs = _has_table(conn, "task_runs")
        has_comments = _has_table(conn, "task_comments")
        root = _read_task_brief(conn, root_id, has_runs)
        if root is None:
            return {"found": False, "error": f"kanban.db にタスクが見つかりません: {root_id}", "db_path": str(path)}

        bb_values: dict[str, Any] = {}
        bb_authors: dict[str, str] = {}
        if has_comments:
            crows = conn.execute(
                "SELECT author, body, created_at FROM task_comments WHERE task_id=? ORDER BY id ASC",
                (root_id,),
            ).fetchall()
            bb_values, bb_authors = _parse_blackboard_rows(crows)

        topo = bb_values.get("topology") if isinstance(bb_values.get("topology"), dict) else {}
        worker_ids = [str(x) for x in (topo.get("worker_ids") or []) if x]
        verifier_id = str(topo.get("verifier_id") or "")
        synthesizer_id = str(topo.get("synthesizer_id") or "")
        goal = str(topo.get("goal") or "")
        if not worker_ids:
            worker_ids, inf_v, inf_s = _infer_topology_from_links(conn, root_id)
            verifier_id = verifier_id or inf_v
            synthesizer_id = synthesizer_id or inf_s
        if not goal:
            goal = str(root.get("title") or "")

        workers: list[dict[str, Any]] = []
        for wid in worker_ids:
            w = _read_task_brief(conn, wid, has_runs)
            if w is not None:
                workers.append(w)
        verifier = _read_task_brief(conn, verifier_id, has_runs) if verifier_id else None
        synthesizer = _read_task_brief(conn, synthesizer_id, has_runs) if synthesizer_id else None

        counts: dict[str, int] = {}
        for node in [*workers, *([verifier] if verifier else []), *([synthesizer] if synthesizer else [])]:
            st = str(node.get("status") or "unknown")
            counts[st] = counts.get(st, 0) + 1
        workers_done = sum(1 for w in workers if w.get("status") == "done")
        stage = _compute_stage(workers, verifier, synthesizer)
        user_bb = {k: v for k, v in bb_values.items() if k != "topology"}
        user_authors = {k: v for k, v in bb_authors.items() if k != "topology"}
        return {
            "found": True,
            "db_path": str(path.resolve()),
            "root_id": root_id,
            "goal": goal,
            "stage": stage,
            "root": root,
            "topology": {
                "root_id": root_id,
                "worker_ids": worker_ids,
                "verifier_id": verifier_id,
                "synthesizer_id": synthesizer_id,
            },
            "workers": workers,
            "verifier": verifier,
            "synthesizer": synthesizer,
            "progress": {
                "workers_done": workers_done,
                "workers_total": len(worker_ids),
                "counts": counts,
            },
            "blackboard": user_bb,
            "blackboard_authors": user_authors,
        }
    finally:
        conn.close()


def list_swarms(path: Path, *, limit: int = 20) -> list[dict[str, Any]]:
    """kanban.db にある Kanban Swarm ルート一覧を新しい順で返す。"""
    conn = open_ro(path)
    try:
        if not (_has_table(conn, "tasks") and _has_table(conn, "task_comments")):
            return []
        rows = conn.execute(
            "SELECT c.task_id, MAX(c.created_at) AS last_ts "
            "FROM task_comments c "
            "WHERE c.body LIKE ? "
            "GROUP BY c.task_id "
            "ORDER BY last_ts DESC LIMIT ?",
            (BLACKBOARD_PREFIX + "%", max(1, int(limit))),
        ).fetchall()
        root_ids = [str(r["task_id"]) for r in rows]
    finally:
        conn.close()

    out: list[dict[str, Any]] = []
    for rid in root_ids:
        snap = read_swarm_snapshot(path, rid)
        if not snap.get("found"):
            continue
        out.append({
            "swarm_id": rid,
            "title": (snap.get("root") or {}).get("title") or "",
            "goal": snap.get("goal") or "",
            "stage": snap.get("stage") or "unknown",
            "workers_done": (snap.get("progress") or {}).get("workers_done", 0),
            "workers_total": (snap.get("progress") or {}).get("workers_total", 0),
            "verifier_status": (snap.get("verifier") or {}).get("status") or "",
            "synthesizer_status": (snap.get("synthesizer") or {}).get("status") or "",
            "created_at": (snap.get("root") or {}).get("created_at"),
            "source": "kanban",
        })
    return out
