"""scripts/windows/run_server.pyw の環境まわり（env ファイル読み込み・セッション由来 env の除去）。"""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "windows" / "run_server.pyw"


def _load():
    # .pyw は Windows の SourceFileLoader 既定サフィックスにしか無いので、ローダーを明示して
    # Linux の CI でも同じテストが走るようにする。
    from importlib.machinery import SourceFileLoader

    loader = SourceFileLoader("fa2_run_server", str(SCRIPT))
    spec = importlib.util.spec_from_loader("fa2_run_server", loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ServiceScriptTest(unittest.TestCase):
    def test_env_file_parsing_and_protection(self) -> None:
        mod = _load()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "x.env"
            path.write_text(
                "# comment\n"
                "export QUOTED=\"hello # not comment\"\n"
                "PLAIN=value # tail comment\n"
                "EMPTY=\n"
                "PROTECTED=from-file\n"
                "NEG=-1\n", encoding="utf-8")
            import os
            before = dict(os.environ)
            try:
                for k in ("QUOTED", "PLAIN", "EMPTY", "PROTECTED", "NEG"):
                    os.environ.pop(k, None)
                os.environ["PROTECTED"] = "from-env"
                names = mod._load_env_file(path, {"PROTECTED"})
                self.assertEqual(names, ["QUOTED", "PLAIN", "NEG"])
                self.assertEqual(os.environ["QUOTED"], "hello # not comment")
                self.assertEqual(os.environ["PLAIN"], "value")
                self.assertEqual(os.environ["PROTECTED"], "from-env")
                self.assertEqual(os.environ["NEG"], "-1")
                self.assertEqual(mod._env_keys(path)[:2], ["QUOTED", "PLAIN"])
            finally:
                for k in ("QUOTED", "PLAIN", "EMPTY", "PROTECTED", "NEG"):
                    os.environ.pop(k, None)
                os.environ.update(before)

    def test_drop_session_env_only_when_session_markers_present(self) -> None:
        mod = _load()
        env = {"HERMES_SESSION_ID": "s1", "FREEAGENT_STATE_DIR": r"C:\scratch", "FREEAGENT_ENV_FILE": "x.env",
               "TERMINAL_CWD": r"C:\tmp", "TMPDIR": r"C:\tmp", "PATH": r"C:\Windows", "KEEP_ME": "1"}
        dropped = mod._drop_session_env(dict(env), persistent={"PATH", "KEEP_ME"})
        self.assertEqual(dropped, ["FREEAGENT_STATE_DIR", "HERMES_SESSION_ID", "TERMINAL_CWD", "TMPDIR"])
        # ログオン起動（HERMES_* が無い）や、永続化された HERMES_* だけなら何も落とさない
        self.assertEqual(mod._drop_session_env({"HERMES_HOME": "x", "FREEAGENT_X": "1"}, {"HERMES_HOME"}), [])
        self.assertEqual(mod._drop_session_env({"FREEAGENT_X": "1", "HERMES_KEEP": "1"}, {"HERMES_KEEP"}), [])
        # FREEAGENT_KEEP_SESSION_ENV=1 で無効化できる
        self.assertEqual(mod._drop_session_env(dict(env, FREEAGENT_KEEP_SESSION_ENV="1"), {"PATH"}), [])
        # レジストリが読めない環境（persistent=None）では何も落とさない
        self.assertEqual(mod._drop_session_env(dict(env), None), [])


if __name__ == "__main__":
    unittest.main()
