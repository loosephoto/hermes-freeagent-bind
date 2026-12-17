"""ゲート: compileall → 全テスト。"""
from __future__ import annotations

import compileall
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    if not compileall.compile_dir(str(ROOT / "src" / "freeagent"), quiet=1):
        print("compileall: FAILED")
        return 1
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), str(ROOT)])
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=str(ROOT), env=env)
    print("gates:", "OK" if proc.returncode == 0 else "FAILED")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
