# -*- coding: utf-8 -*-
"""hermes-freeagent-bind の常駐 HTTP サーバーを Windows に登録する（ログオン起動 + 5 分ごとの監視）。

やること（すべて冪等）:
  1. %LOCALAPPDATA%\\hermes\\freeagent-service\\Hermes_Freeagent.vbs を配置（@@REPO@@ を実パスに置換）
  2. 同ディレクトリに freeagent.env を置く（無ければ。値は書かない）
  3. スタートアップ（ログオン時）に委譲ランチャ Hermes_Freeagent.vbs を置く
  4. タスクスケジューラに Hermes_Freeagent_Watchdog（5 分ごと、wscript.exe で同じ VBS）を登録
  5. --start で直ちに起動

使い方:
  python scripts/windows/install_service.py            # 登録のみ
  python scripts/windows/install_service.py --start    # 登録して起動
  python scripts/windows/install_service.py --dry-run  # 何をするか表示だけ
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

TASK_NAME = "Hermes_Freeagent_Watchdog"

ENV_TEMPLATE = """# hermes-freeagent-bind resident server environment (KEY=VALUE).
# Loaded after %LOCALAPPDATA%\\hermes\\.env; existing process env is never overridden.
# FREEAGENT_HTTP_PORT=8791
# FREEAGENT_HTTP_HOST=127.0.0.1
# FREEAGENT_HTTP_TOKEN=
# FREEAGENT_HTTP_ALLOW_HOST=
"""

STARTUP_TEMPLATE = """' Hermes Agent - hermes-freeagent-bind resident HTTP server autostart (logon launcher)
' Delegates to the service script, which itself skips when the server is already
' running. Safe to run at every logon. ASCII only.
Option Explicit
Dim fso, sh, target
target = "@@TARGET@@"
Set fso = CreateObject("Scripting.FileSystemObject")
If Not fso.FileExists(target) Then WScript.Quit 0
Set sh = CreateObject("WScript.Shell")
sh.Run "wscript.exe " & Chr(34) & target & Chr(34), 0, False
"""


def _default_service_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "hermes" / "freeagent-service"


def _default_startup_dir() -> Path:
    return (Path(os.environ.get("APPDATA") or os.path.expanduser("~")) / "Microsoft" / "Windows"
            / "Start Menu" / "Programs" / "Startup")


def install(repo: Path, service_dir: Path, startup_dir: Path, *, create_task: bool = True,
            start: bool = False, dry_run: bool = False) -> dict[str, str]:
    repo = repo.resolve()
    template_path = repo / "scripts" / "windows" / "Hermes_Freeagent.vbs"
    runner = repo / "scripts" / "windows" / "run_server.pyw"
    if not template_path.is_file():
        raise FileNotFoundError(template_path)
    if not runner.is_file():
        raise FileNotFoundError(runner)
    vbs_text = template_path.read_text(encoding="ascii").replace("@@REPO@@", str(repo))
    if "@@REPO@@" in vbs_text or not vbs_text.isascii():
        raise ValueError("VBS テンプレートに未置換のプレースホルダか非 ASCII があります")
    service_vbs = service_dir / "Hermes_Freeagent.vbs"
    env_file = service_dir / "freeagent.env"
    startup_vbs = startup_dir / "Hermes_Freeagent.vbs"
    result: dict[str, str] = {"repo": str(repo), "service_vbs": str(service_vbs), "env_file": str(env_file),
                              "startup_vbs": str(startup_vbs), "task": TASK_NAME, "dry_run": str(dry_run)}
    if dry_run:
        return result
    service_dir.mkdir(parents=True, exist_ok=True)
    startup_dir.mkdir(parents=True, exist_ok=True)
    service_vbs.write_text(vbs_text, encoding="ascii", newline="\r\n")
    if not env_file.exists():
        env_file.write_text(ENV_TEMPLATE, encoding="utf-8")
    startup_vbs.write_text(STARTUP_TEMPLATE.replace("@@TARGET@@", str(service_vbs)), encoding="ascii", newline="\r\n")
    if create_task:
        tr = f'wscript.exe "{service_vbs}"'
        proc = subprocess.run(["schtasks", "/Create", "/TN", TASK_NAME, "/TR", tr, "/SC", "MINUTE", "/MO", "5",
                               "/RL", "LIMITED", "/F"], capture_output=True, text=True, encoding="oem", errors="replace")
        result["task_rc"] = str(proc.returncode)
        if proc.returncode != 0:
            result["task_error"] = (proc.stderr or proc.stdout or "").strip()[:300]
    if start:
        subprocess.Popen(["wscript.exe", str(service_vbs)], close_fds=True)
        result["started"] = "yes"
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="hermes-freeagent-bind Windows service installer")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--service-dir", default=str(_default_service_dir()))
    ap.add_argument("--startup-dir", default=str(_default_startup_dir()))
    ap.add_argument("--no-task", action="store_true", help="タスクスケジューラに登録しない")
    ap.add_argument("--start", action="store_true", help="登録後にすぐ起動する")
    ap.add_argument("--dry-run", action="store_true", help="表示だけ（書き込まない）")
    args = ap.parse_args(argv)
    if os.name != "nt":
        print("このインストーラは Windows 専用です")
        return 2
    res = install(Path(args.repo), Path(args.service_dir), Path(args.startup_dir),
                  create_task=not args.no_task, start=args.start, dry_run=args.dry_run)
    for k, v in res.items():
        print(f"{k}: {v}")
    if res.get("task_rc") not in (None, "0"):
        print("タスク登録に失敗しました:", res.get("task_error"))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
