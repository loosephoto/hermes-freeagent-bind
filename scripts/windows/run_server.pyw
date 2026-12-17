# -*- coding: utf-8 -*-
"""hermes-freeagent-bind の常駐 HTTP サーバーを**コンソール無しで**起動する（pythonw から呼ぶ）。

`Hermes_Freeagent.vbs` が `pythonw.exe` から呼ぶ。pythonw は GUI サブシステムなので黒い窓を作らない。

- リポジトリ: このファイルの 2 つ上（<repo>/scripts/windows/run_server.pyw）
- 環境: %LOCALAPPDATA%\\hermes\\.env → %LOCALAPPDATA%\\hermes\\freeagent-service\\freeagent.env の順に読み、
  起動時点で存在する環境変数は上書きしない（後から読むファイルが前のファイルより優先）。
- Hermes の子プロセスから起動し直されたときは、レジストリに無い FREEAGENT_* / HERMES_* / TERMINAL_* / TMPDIR を
  落として、ログオン起動と同じ環境に揃える。
- ポート・ホスト: 環境変数 FREEAGENT_HTTP_PORT（既定 8791）/ FREEAGENT_HTTP_HOST（既定 127.0.0.1）。
"""
import os
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HOME = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "hermes"
SERVICE_DIR = HOME / "freeagent-service"
LOG = HOME / "logs" / "freeagent-autostart.log"
DEFAULT_PORT = 8791
DEFAULT_HOST = "127.0.0.1"
ENV_FILES = [Path(os.environ.get("FREEAGENT_ENV_FILE") or (HOME / ".env")), SERVICE_DIR / "freeagent.env"]
SESSION_KEEP = ("FREEAGENT_ENV_FILE", "FREEAGENT_KEEP_SESSION_ENV")
SESSION_PREFIXES = ("FREEAGENT_", "HERMES_", "TERMINAL_")
SESSION_EXACT = ("TMPDIR",)


def _persistent_env_names():
    """レジストリ（ユーザー／システム）に登録された環境変数名（大文字）。読めなければ None。"""
    try:
        import winreg
    except ImportError:
        return None
    names = set()
    found = False
    for root, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE,
                       r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, sub) as key:
                found = True
                index = 0
                while True:
                    try:
                        names.add(winreg.EnumValue(key, index)[0].upper())
                    except OSError:
                        break
                    index += 1
        except OSError:
            continue
    return names if found else None


def _drop_session_env(environ, persistent, also=()):
    """セッション由来の変数を落とし、落とした名前（昇順）を返す。値は返さない。"""
    also_upper = {str(name).upper() for name in also}
    if (environ.get("FREEAGENT_KEEP_SESSION_ENV") or "").strip().lower() in ("1", "true", "yes", "on"):
        return []
    if persistent is None:
        return []
    managed = False
    for name in environ:
        upper = name.upper()
        if (upper.startswith("HERMES_") and upper not in SESSION_KEEP
                and upper not in persistent and environ.get(name)):
            managed = True
            break
    if not managed:
        return []
    dropped = []
    for name in list(environ):
        upper = name.upper()
        if upper in SESSION_KEEP or upper in persistent:
            continue
        if upper in SESSION_EXACT or upper in also_upper or upper.startswith(SESSION_PREFIXES):
            environ.pop(name, None)
            dropped.append(name)
    return sorted(dropped)


def _env_keys(path):
    keys = []
    try:
        if not path.is_file():
            return keys
        for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("export "):
                line = line[7:].lstrip()
            key, sep, _value = line.partition("=")
            if sep and key.strip():
                keys.append(key.strip())
    except OSError:
        pass
    return keys


def _load_env_file(path, protected):
    """KEY=VALUE を os.environ へ入れる（protected にある名前は対象外）。値はログへ出さない。"""
    names = []
    try:
        if not path.is_file():
            return names
        for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("export "):
                line = line[7:].lstrip()
            key, sep, value = line.partition("=")
            key = key.strip()
            if not sep or not key or key in protected:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] in ('"', "'"):
                q = value[0]
                end = value.find(q, 1)
                if end != -1:
                    tail = value[end + 1:].strip()
                    if not tail or tail.startswith("#"):
                        value = value[1:end]
            else:
                value = value.split(" #", 1)[0].strip()
                if value.startswith("#"):
                    value = ""
            if not value:
                continue
            os.environ[key] = value
            names.append(key)
    except OSError:
        pass
    return names


def main() -> None:
    os.chdir(REPO)
    sys.path.insert(0, str(REPO / "src"))
    LOG.parent.mkdir(parents=True, exist_ok=True)
    stream = open(LOG, "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = stream
    sys.stderr = stream

    initial = set(os.environ)
    file_keys = [key for path in ENV_FILES for key in _env_keys(path)]
    dropped = _drop_session_env(os.environ, _persistent_env_names(), file_keys)
    if dropped:
        print("[env] dropped %d session-inherited vars: %s" % (len(dropped), ", ".join(dropped)))
    loaded = []
    for path in ENV_FILES:
        for name in _load_env_file(path, initial):
            if name not in loaded:
                loaded.append(name)
    print("[env] loaded %d vars: %s" % (len(loaded), ", ".join(loaded) or "none"))

    port = int(os.environ.get("FREEAGENT_HTTP_PORT") or DEFAULT_PORT)
    host = os.environ.get("FREEAGENT_HTTP_HOST") or DEFAULT_HOST
    try:
        from freeagent import __version__
        from freeagent.__main__ import main as server_main
    except Exception:
        traceback.print_exc()
        raise
    print("[boot] hermes-freeagent-bind service pid=%d version=%s repo=%s -> http://%s:%d/mcp"
          % (os.getpid(), __version__, REPO, host, port))
    try:
        rc = server_main(["http", "--host", host, "--port", str(port)])
        print("[exit] rc=%s" % rc)
    except BaseException:
        traceback.print_exc()
        raise


if __name__ == "__main__":
    main()
