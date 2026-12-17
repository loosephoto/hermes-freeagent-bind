"""SQLite の保守: バックアップ（日次・世代管理）・traces の剪定・VACUUM。

- 起動時（stdio / http）に run_maintenance(ctx) を 1 回呼ぶ。失敗してもサーバは止めない。
- 手動・スケジュール実行用に `freeagent maintain [--backup] [--vacuum] [--prune-days N] [--keep-last N]` がある。
"""
from __future__ import annotations

import os
import time
from typing import Any

from .core.ctx import Ctx


def _rotate(backup_dir: str, keep: int) -> list[str]:
    try:
        names = [f for f in os.listdir(backup_dir) if f.startswith("state-") and f.endswith(".db")]
    except OSError:
        return []
    paths = [os.path.join(backup_dir, f) for f in names]
    paths.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    removed: list[str] = []
    for old in paths[max(1, int(keep)):]:
        try:
            os.remove(old)
            removed.append(old)
        except OSError:
            pass
    return removed


def run_maintenance(
    ctx: Ctx,
    *,
    now: float | None = None,
    backup: bool | None = None,
    vacuum: bool | None = None,
    prune_days: float | None = None,
    keep_last: int | None = None,
    backup_dir: str | None = None,
    keep_backups: int | None = None,
) -> dict[str, Any]:
    """保守を 1 回実行して結果を返す。

    backup=True/False で強制/抑止、None なら前回から backup_interval_h 経過で実施。
    vacuum=True/False で強制/抑止、None なら traces を消したときだけ VACUUM。
    """
    st = ctx.store
    settings = ctx.settings
    t = time.time() if now is None else float(now)
    result: dict[str, Any] = {"at": t, "traces_pruned": 0, "vacuum": None, "backup": None,
                              "backup_skipped": False, "removed_backups": []}

    days = settings.trace_keep_days if prune_days is None else float(prune_days)
    if (days and days > 0) or keep_last is not None:
        result["traces_pruned"] = st.prune_traces(days=days if (days and days > 0) else None,
                                                  keep_last=keep_last, now=t)

    bdir = backup_dir or settings.backup_dir or os.path.join(settings.state_dir, "backups")
    keep = settings.backup_keep if keep_backups is None else int(keep_backups)
    last_raw = st.meta_get("last_backup_ts")
    try:
        last = float(last_raw) if last_raw else None
    except ValueError:
        last = None
    try:
        existing = [f for f in os.listdir(bdir) if f.startswith("state-") and f.endswith(".db")]
    except OSError:
        existing = []
    interval_s = float(settings.backup_interval_h) * 3600.0
    due = (last is None or not existing or interval_s <= 0.0 or (t - last) >= interval_s)
    if backup is True or (backup is None and due):
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(t))
        dest = os.path.join(bdir, f"state-{stamp}.db")
        n = 1
        while os.path.exists(dest):
            dest = os.path.join(bdir, f"state-{stamp}-{n}.db")
            n += 1
        st.backup(dest)
        st.meta_set("last_backup_ts", str(t))
        result["backup"] = dest
        try:
            result["backup_bytes"] = os.path.getsize(dest)
        except OSError:
            result["backup_bytes"] = 0
        result["removed_backups"] = _rotate(bdir, keep)
    elif backup is None:
        result["backup_skipped"] = True

    if vacuum is True or (vacuum is None and result["traces_pruned"] > 0):
        result["vacuum"] = st.vacuum()
    return result


def summary_line(result: dict[str, Any]) -> str:
    vac = result.get("vacuum")
    return (f"traces_pruned={result.get('traces_pruned', 0)} "
            f"backup={result.get('backup') or ('skipped' if result.get('backup_skipped') else '-')} "
            f"vacuum={'yes' if vac else 'no'}")
