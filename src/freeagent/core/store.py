"""SQLite(WAL) 単一ストア。

旧実装にあった JSON ファイル + ファイルロック + mtime 再読込 + 併合は持たない。
原子性が要る操作（クォータ加算・思考台帳の楽観ロック）は SQL 1 文かトランザクションで行う。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS model_obs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT '',
    ok INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS cooldowns (
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    until REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (provider, model)
);
CREATE TABLE IF NOT EXISTS quota (
    provider TEXT NOT NULL,
    day TEXT NOT NULL,
    req INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, day)
);
CREATE TABLE IF NOT EXISTS traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    run TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    error_class TEXT NOT NULL DEFAULT '',
    finish_reason TEXT NOT NULL DEFAULT '',
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    wall_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    card TEXT NOT NULL DEFAULT '',
    swarm TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS thoughts (
    session_id TEXT PRIMARY KEY,
    generation INTEGER NOT NULL DEFAULT 1,
    body TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    ns TEXT NOT NULL,
    key TEXT NOT NULL,
    body TEXT NOT NULL,
    updated_at REAL NOT NULL,
    generation INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (ns, key)
);
CREATE TABLE IF NOT EXISTS admissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    source TEXT NOT NULL,
    thread TEXT NOT NULL,
    trigger_id TEXT NOT NULL,
    disposition TEXT NOT NULL DEFAULT '',
    strength TEXT NOT NULL DEFAULT '',
    row_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS swarm_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    swarm_id TEXT NOT NULL,
    card_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'worker',
    author TEXT NOT NULL DEFAULT '',
    key TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'note',
    body_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS swarm_cards (
    swarm_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'worker',
    assignee TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    thought_session_id TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (swarm_id, card_id)
);
CREATE INDEX IF NOT EXISTS idx_adm_key ON admissions(source, thread, trigger_id);
CREATE INDEX IF NOT EXISTS idx_obs_pm ON model_obs(provider, model, kind);
CREATE INDEX IF NOT EXISTS idx_traces_ts ON traces(ts);
CREATE INDEX IF NOT EXISTS idx_traces_run ON traces(run);
CREATE INDEX IF NOT EXISTS idx_swarm_notes_swarm ON swarm_notes(swarm_id, id);
CREATE INDEX IF NOT EXISTS idx_swarm_notes_key ON swarm_notes(swarm_id, key, id);
CREATE INDEX IF NOT EXISTS idx_swarm_cards_card ON swarm_cards(card_id);
"""


class ConflictError(RuntimeError):
    """楽観ロックの衝突（別の書き手が先に更新した）。"""


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._c = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10.0)
        self._c.row_factory = sqlite3.Row
        with self._lock:
            self._c.execute("PRAGMA journal_mode=WAL")
            self._c.execute("PRAGMA synchronous=NORMAL")
            self._c.execute("PRAGMA busy_timeout=10000")
            self._c.executescript(_SCHEMA)
            self._migrate()
            self._c.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version','2') "
                "ON CONFLICT(key) DO UPDATE SET value='2'"
            )

    def _migrate(self) -> None:
        """既存 v1.0.x の DB に追加列とインデックスを安全に足す（冪等）。"""
        cols = {str(r["name"]) for r in self._c.execute("PRAGMA table_info(traces)").fetchall()}
        if "card" not in cols:
            self._c.execute("ALTER TABLE traces ADD COLUMN card TEXT NOT NULL DEFAULT ''")
        if "swarm" not in cols:
            self._c.execute("ALTER TABLE traces ADD COLUMN swarm TEXT NOT NULL DEFAULT ''")
        self._c.execute("CREATE INDEX IF NOT EXISTS idx_traces_swarm ON traces(swarm)")
        self._c.execute("CREATE INDEX IF NOT EXISTS idx_traces_card ON traces(card)")

    def close(self) -> None:
        with self._lock:
            try:
                self._c.close()
            except Exception:
                pass

    # -- 低レベル -------------------------------------------------------
    def _one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._c.execute(sql, params).fetchone()

    def _all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._c.execute(sql, params).fetchall())

    def _exec(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            cur = self._c.execute(sql, params)
            return cur.rowcount

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """BEGIN IMMEDIATE のトランザクション（入れ子は呼び出し側で避ける）。"""
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                yield self._c
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            else:
                self._c.execute("COMMIT")

    # -- モデル観測 -----------------------------------------------------
    def observe(self, provider: str, model: str, kind: str, ok: bool, ts: float | None = None) -> None:
        self._exec(
            "INSERT INTO model_obs(ts, provider, model, kind, ok) VALUES(?,?,?,?,?)",
            (time.time() if ts is None else ts, provider, model, kind or "", 1 if ok else 0),
        )

    def stats_for(self, provider: str, model: str) -> dict[str, int]:
        row = self._one(
            "SELECT COALESCE(SUM(ok),0) AS ok, COALESCE(SUM(1-ok),0) AS fail "
            "FROM model_obs WHERE provider=? AND model=?",
            (provider, model),
        )
        return {"ok": int(row["ok"]) if row else 0, "fail": int(row["fail"]) if row else 0}

    def model_scores(self) -> dict[str, dict[str, Any]]:
        """(provider/model) → {ok, fail, score}。score は Beta 事後 mean + 0.25·sd（決定的）。"""
        rows = self._all(
            "SELECT provider, model, SUM(ok) AS ok, SUM(1-ok) AS fail FROM model_obs GROUP BY provider, model"
        )
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            ok = int(r["ok"] or 0)
            fail = int(r["fail"] or 0)
            a, b = 1.0 + ok, 1.0 + fail
            mean = a / (a + b)
            sd = (a * b / ((a + b) ** 2 * (a + b + 1))) ** 0.5
            out[f"{r['provider']}/{r['model']}"] = {"ok": ok, "fail": fail, "score": mean + 0.25 * sd}
        return out

    # -- クールダウン ---------------------------------------------------
    def set_cooldown(self, provider: str, model: str, until: float, reason: str = "") -> None:
        self._exec(
            "INSERT INTO cooldowns(provider, model, until, reason) VALUES(?,?,?,?) "
            "ON CONFLICT(provider, model) DO UPDATE SET until=excluded.until, reason=excluded.reason",
            (provider, model, until, reason),
        )

    def cooldown_until(self, provider: str, model: str) -> float:
        row = self._one("SELECT until FROM cooldowns WHERE provider=? AND model=?", (provider, model))
        return float(row["until"]) if row else 0.0

    def active_cooldowns(self, now: float | None = None) -> dict[str, dict[str, Any]]:
        """有効なクールダウンを {"provider/model": {until, reason}} で返す。"""
        t = time.time() if now is None else float(now)
        rows = self._all("SELECT provider, model, until, reason FROM cooldowns WHERE until > ?", (t,))
        return {f"{r['provider']}/{r['model']}": {"until": float(r["until"]), "reason": str(r["reason"] or "")}
                for r in rows}

    # -- meta（保守の記録） ---------------------------------------------
    def meta_get(self, key: str) -> str | None:
        row = self._one("SELECT value FROM meta WHERE key=?", (key,))
        return str(row["value"]) if row and row["value"] is not None else None

    def meta_set(self, key: str, value: str) -> None:
        self._exec(
            "INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    # -- クォータ（原子的に「確保してから加算」） -------------------------
    def quota_reserve(self, provider: str, day: str, limit: int) -> tuple[bool, int]:
        """上限内なら 1 加算して True を返す。並列でも上限を超えない。"""
        with self.tx() as c:
            c.execute(
                "INSERT INTO quota(provider, day, req, tokens) VALUES(?,?,0,0) "
                "ON CONFLICT(provider, day) DO NOTHING",
                (provider, day),
            )
            cur = c.execute(
                "UPDATE quota SET req = req + 1 WHERE provider=? AND day=? AND req < ?",
                (provider, day, limit),
            )
            row = c.execute("SELECT req FROM quota WHERE provider=? AND day=?", (provider, day)).fetchone()
            used = int(row["req"]) if row else 0
            return cur.rowcount > 0, used

    def quota_add_tokens(self, provider: str, day: str, tokens: int) -> None:
        self._exec(
            "UPDATE quota SET tokens = tokens + ? WHERE provider=? AND day=?",
            (max(0, int(tokens)), provider, day),
        )

    def quota_state(self, provider: str | None = None) -> list[dict[str, Any]]:
        if provider is None:
            rows = self._all("SELECT provider, day, req, tokens FROM quota ORDER BY day DESC, provider")
        else:
            rows = self._all("SELECT provider, day, req, tokens FROM quota WHERE provider=? ORDER BY day DESC", (provider,))
        return [dict(r) for r in rows]

    # -- traces ---------------------------------------------------------
    def add_trace(
        self,
        *,
        run: str = "",
        tool: str = "",
        kind: str = "",
        provider: str = "",
        model: str = "",
        status: str = "",
        error_class: str = "",
        finish_reason: str = "",
        tokens_in: int = 0,
        tokens_out: int = 0,
        wall_ms: int = 0,
        error: str = "",
        card: str = "",
        swarm: str = "",
        ts: float | None = None,
    ) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO traces(ts, run, tool, kind, provider, model, status, error_class, finish_reason,"
                " tokens_in, tokens_out, wall_ms, error, card, swarm) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    time.time() if ts is None else ts,
                    run, tool, kind, provider, model, status, error_class, finish_reason,
                    int(tokens_in or 0), int(tokens_out or 0), int(wall_ms or 0), error[:1000],
                    str(card or ""), str(swarm or ""),
                ),
            )
            return int(cur.lastrowid or 0)

    def traces_since(
        self,
        since_ts: float,
        *,
        kind: str = "",
        model: str = "",
        run: str = "",
        card: str = "",
        swarm: str = "",
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM traces WHERE ts >= ?"
        params: list[Any] = [since_ts]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if model:
            sql += " AND (provider || '/' || model) LIKE ?"
            params.append(f"%{model}%")
        if run:
            sql += " AND run = ?"
            params.append(run)
        if card:
            sql += " AND card = ?"
            params.append(card)
        if swarm:
            sql += " AND swarm = ?"
            params.append(swarm)
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        params.append(max(1, int(limit)))
        return [dict(r) for r in self._all(sql, tuple(params))]

    def prune_traces(self, *, days: float | None = None, keep_last: int | None = None,
                     now: float | None = None) -> int:
        """古い traces を消す。days より古い行、その後 keep_last 件だけ残す。消した件数を返す。"""
        t = time.time() if now is None else float(now)
        deleted = 0
        if days is not None and days > 0:
            deleted += self._exec("DELETE FROM traces WHERE ts < ?", (t - float(days) * 86400.0,))
        if keep_last is not None and keep_last >= 0:
            row = self._one("SELECT id FROM traces ORDER BY id DESC LIMIT 1 OFFSET ?", (int(keep_last),))
            if row is not None:
                deleted += self._exec("DELETE FROM traces WHERE id <= ?", (int(row["id"]),))
        return deleted

    # -- 保守（バックアップ・VACUUM・サイズ） ---------------------------
    def size_bytes(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for label, path in (("db", self.path), ("wal", self.path + "-wal"), ("shm", self.path + "-shm")):
            try:
                out[label] = os.path.getsize(path)
            except OSError:
                out[label] = 0
        return out

    def backup(self, dest_path: str) -> str:
        """SQLite の backup API で一貫したコピーを作る（WAL 中の変更も含む）。"""
        parent = os.path.dirname(os.path.abspath(dest_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._lock:
            dest = sqlite3.connect(dest_path)
            try:
                self._c.backup(dest)
            finally:
                dest.close()
        return dest_path

    def vacuum(self) -> dict[str, int]:
        before = self.size_bytes()
        with self._lock:
            self._c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._c.execute("VACUUM")
            self._c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        after = self.size_bytes()
        return {"db_before": before["db"], "db_after": after["db"],
                "wal_before": before["wal"], "wal_after": after["wal"],
                "total_before": before["db"] + before["wal"],
                "total_after": after["db"] + after["wal"]}

    # -- 思考台帳（世代つき楽観ロック） ----------------------------------
    def thought_get(self, session_id: str) -> tuple[dict[str, Any] | None, int]:
        row = self._one("SELECT body, generation FROM thoughts WHERE session_id=?", (session_id,))
        if not row:
            return None, 0
        try:
            body = json.loads(row["body"])
        except Exception:
            body = None
        return (body if isinstance(body, dict) else None), int(row["generation"])

    def thought_put(self, session_id: str, body: dict[str, Any], expected_gen: int) -> int:
        """expected_gen==0 は新規作成。競合したら ConflictError。成功時は新世代を返す。"""
        now = time.time()
        raw = json.dumps(body, ensure_ascii=False)
        with self.tx() as c:
            if expected_gen <= 0:
                cur = c.execute(
                    "INSERT INTO thoughts(session_id, generation, body, updated_at) VALUES(?,1,?,?) "
                    "ON CONFLICT(session_id) DO NOTHING",
                    (session_id, raw, now),
                )
                if cur.rowcount != 1:
                    raise ConflictError(f"台帳が既に存在します: {session_id}")
                return 1
            cur = c.execute(
                "UPDATE thoughts SET body=?, generation=generation+1, updated_at=? "
                "WHERE session_id=? AND generation=?",
                (raw, now, session_id, expected_gen),
            )
            if cur.rowcount != 1:
                raise ConflictError(f"台帳が並行更新されました: {session_id}")
            return expected_gen + 1

    # -- 汎用 kv --------------------------------------------------------
    def kv_get(self, ns: str, key: str) -> dict[str, Any] | None:
        row = self._one("SELECT body FROM kv WHERE ns=? AND key=?", (ns, key))
        if not row:
            return None
        try:
            body = json.loads(row["body"])
        except Exception:
            return None
        return body if isinstance(body, dict) else None

    def kv_set(self, ns: str, key: str, body: dict[str, Any]) -> None:
        self._exec(
            "INSERT INTO kv(ns, key, body, updated_at, generation) VALUES(?,?,?,?,1) "
            "ON CONFLICT(ns, key) DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at, "
            "generation=kv.generation+1",
            (ns, key, json.dumps(body, ensure_ascii=False), time.time()),
        )

    def kv_delete(self, ns: str, key: str) -> None:
        self._exec("DELETE FROM kv WHERE ns=? AND key=?", (ns, key))

    # -- 受付の裁定記録（admit） ------------------------------------------
    def admission_find(self, source: str, thread: str, trigger_id: str) -> dict[str, Any] | None:
        row = self._one(
            "SELECT row_json FROM admissions WHERE source=? AND thread=? AND trigger_id=? ORDER BY id DESC LIMIT 1",
            (source, thread, trigger_id),
        )
        if not row:
            return None
        try:
            val = json.loads(row["row_json"])
        except Exception:
            return None
        return val if isinstance(val, dict) else None

    def admission_add(self, row: dict[str, Any]) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO admissions(ts, source, thread, trigger_id, disposition, strength, row_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (float(row.get("ts") or time.time()), str(row.get("source") or ""), str(row.get("thread") or ""),
                 str(row.get("trigger_id") or ""), str(row.get("disposition") or ""),
                 str(row.get("strength") or ""), json.dumps(row, ensure_ascii=False)),
            )
            return int(cur.lastrowid or 0)

    def admission_recent(self, limit: int = 20, disposition: str = "") -> list[dict[str, Any]]:
        """新しい順。disposition で絞れる。"""
        if disposition:
            rows = self._all(
                "SELECT row_json FROM admissions WHERE disposition=? ORDER BY id DESC LIMIT ?",
                (disposition, max(1, int(limit))),
            )
        else:
            rows = self._all("SELECT row_json FROM admissions ORDER BY id DESC LIMIT ?", (max(1, int(limit)),))
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                val = json.loads(r["row_json"])
            except Exception:
                continue
            if isinstance(val, dict):
                out.append(val)
        return out

    # -- Kanban Swarm 協調ストア（追記型ノート・カード対応） -------------
    def swarm_register_card(
        self,
        swarm_id: str,
        card_id: str,
        *,
        role: str = "",
        assignee: str = "",
        title: str = "",
        thought_session_id: str = "",
        ts: float | None = None,
    ) -> None:
        now = time.time() if ts is None else float(ts)
        with self.tx() as c:
            row = c.execute(
                "SELECT role, assignee, title, thought_session_id FROM swarm_cards WHERE swarm_id=? AND card_id=?",
                (swarm_id, card_id),
            ).fetchone()
            if row is None:
                c.execute(
                    "INSERT INTO swarm_cards(swarm_id, card_id, role, assignee, title, thought_session_id, updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (swarm_id, card_id, role or "worker", assignee, title, thought_session_id, now),
                )
            else:
                c.execute(
                    "UPDATE swarm_cards SET role=?, assignee=?, title=?, thought_session_id=?, updated_at=? "
                    "WHERE swarm_id=? AND card_id=?",
                    (
                        role or str(row["role"] or "worker"),
                        assignee or str(row["assignee"] or ""),
                        title or str(row["title"] or ""),
                        thought_session_id or str(row["thought_session_id"] or ""),
                        now,
                        swarm_id,
                        card_id,
                    ),
                )

    def swarm_cards(self, swarm_id: str) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT swarm_id, card_id, role, assignee, title, thought_session_id, updated_at "
            "FROM swarm_cards WHERE swarm_id=? ORDER BY updated_at ASC, card_id ASC",
            (swarm_id,),
        )
        return [dict(r) for r in rows]

    def swarm_for_card(self, card_id: str) -> dict[str, Any] | None:
        row = self._one(
            "SELECT swarm_id, card_id, role, assignee, title, thought_session_id, updated_at "
            "FROM swarm_cards WHERE card_id=? ORDER BY updated_at DESC LIMIT 1",
            (card_id,),
        )
        return dict(row) if row is not None else None

    def swarm_note_add(
        self,
        *,
        swarm_id: str,
        card_id: str = "",
        role: str = "worker",
        author: str = "",
        key: str = "",
        kind: str = "note",
        body: dict[str, Any],
        ts: float | None = None,
    ) -> dict[str, Any]:
        now = time.time() if ts is None else float(ts)
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True)
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO swarm_notes(swarm_id, card_id, role, author, key, kind, body_json, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (swarm_id, card_id, role or "worker", author, key, kind or "note", raw, now),
            )
            nid = int(cur.lastrowid or 0)
        return {
            "id": nid, "swarm_id": swarm_id, "card_id": card_id, "role": role or "worker",
            "author": author, "key": key, "kind": kind or "note", "body": body, "created_at": now,
        }

    def swarm_notes(
        self,
        swarm_id: str,
        *,
        kind: str = "",
        card_id: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        sql = "SELECT id, swarm_id, card_id, role, author, key, kind, body_json, created_at FROM swarm_notes WHERE swarm_id=?"
        params: list[Any] = [swarm_id]
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if card_id:
            sql += " AND card_id=?"
            params.append(card_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, int(limit)))
        rows = list(reversed(self._all(sql, tuple(params))))
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                body = json.loads(r["body_json"])
            except Exception:
                body = {}
            out.append({
                "id": int(r["id"]), "swarm_id": str(r["swarm_id"]), "card_id": str(r["card_id"]),
                "role": str(r["role"]), "author": str(r["author"]), "key": str(r["key"]),
                "kind": str(r["kind"]), "body": body if isinstance(body, dict) else {"value": body},
                "created_at": float(r["created_at"]),
            })
        return out

    def swarm_blackboard(self, swarm_id: str) -> dict[str, Any]:
        """Swarm の blackboard ノートを後勝ちマージし、異著者・異値の衝突も検出する。"""
        notes = self.swarm_notes(swarm_id, kind="blackboard", limit=1000)
        values: dict[str, Any] = {}
        authors: dict[str, str] = {}
        updated_at: dict[str, float] = {}
        history: dict[str, list[dict[str, Any]]] = {}
        for n in notes:
            key = str(n.get("key") or "").strip()
            if not key:
                continue
            val = n["body"].get("value") if isinstance(n.get("body"), dict) else None
            who = str(n.get("author") or n.get("card_id") or n.get("role") or "unknown")
            values[key] = val
            authors[key] = who
            updated_at[key] = float(n.get("created_at") or 0.0)
            history.setdefault(key, []).append({
                "author": who, "card_id": n.get("card_id") or "", "role": n.get("role") or "worker",
                "value": val, "created_at": float(n.get("created_at") or 0.0),
            })
        conflicts: list[dict[str, Any]] = []
        for key, entries in history.items():
            distinct_vals: set[str] = set()
            distinct_writers: set[str] = set()
            for e in entries:
                distinct_vals.add(json.dumps(e["value"], ensure_ascii=False, sort_keys=True))
                distinct_writers.add(e["card_id"] or e["author"])
            if len(distinct_vals) >= 2 and len(distinct_writers) >= 2:
                last_role = str(entries[-1].get("role") or "").lower()
                resolved = last_role in ("verifier", "synthesizer", "orchestrator", "root")
                conflicts.append({"key": key, "entries": entries, "resolved": resolved})
        return {"values": values, "authors": authors, "updated_at": updated_at, "conflicts": conflicts}

    def swarm_list(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT swarm_id, MAX(ts) AS last_ts, SUM(card_cnt) AS cards, SUM(note_cnt) AS notes FROM ("
            "  SELECT swarm_id, MAX(updated_at) AS ts, COUNT(*) AS card_cnt, 0 AS note_cnt FROM swarm_cards GROUP BY swarm_id "
            "  UNION ALL "
            "  SELECT swarm_id, MAX(created_at) AS ts, 0 AS card_cnt, COUNT(*) AS note_cnt FROM swarm_notes GROUP BY swarm_id"
            ") GROUP BY swarm_id ORDER BY last_ts DESC LIMIT ?",
            (max(1, int(limit)),),
        )
        return [
            {"swarm_id": str(r["swarm_id"]), "last_updated": float(r["last_ts"] or 0.0),
             "cards": int(r["cards"] or 0), "notes": int(r["notes"] or 0)}
            for r in rows
        ]
