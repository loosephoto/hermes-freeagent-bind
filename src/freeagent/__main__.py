"""CLI 入口: `freeagent`（stdio 既定） / `freeagent http --port 8791` / `freeagent maintain`。"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from . import __version__
from .core.ctx import Ctx, Settings
from .core.httpc import UrllibHttp
from .core.store import Store
from .protocol import MCPServer
from .transport_http import HttpTransport
from .transport_stdio import serve_stdio


def build_ctx(env: dict[str, str] | os._Environ[str] | None = None) -> tuple[Ctx, Store]:
    e = dict(os.environ if env is None else env)
    settings = Settings.from_env(e)
    store = Store(os.path.join(settings.state_dir, "state.db"))
    http = UrllibHttp(default_timeout=settings.http_timeout_s, connect_timeout=settings.http_connect_timeout_s)
    return Ctx(store=store, http=http, env=e, settings=settings), store


def _startup_maintenance(ctx: Ctx) -> None:
    """起動時の保守（失敗してもサーバは止めない）。FREEAGENT_MAINTENANCE=0 で無効。"""
    if str(ctx.env.get("FREEAGENT_MAINTENANCE", "1")).strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        from .maintenance import run_maintenance, summary_line

        res = run_maintenance(ctx)
        if res.get("traces_pruned") or res.get("backup") or res.get("vacuum"):
            print(f"[maintain] {summary_line(res)}", file=sys.stderr, flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[maintain] skipped: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="freeagent", description="hermes-freeagent-bind MCP server")
    ap.add_argument("mode", nargs="?", choices=["stdio", "http", "maintain"], default="stdio")
    ap.add_argument("--stdio", action="store_true", help="stdio トランスポート（既定）")
    ap.add_argument("--http", action="store_true", help="HTTP トランスポート")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--version", action="store_true")
    # maintain 用
    ap.add_argument("--backup", action="store_true", help="maintain: 間隔に関係なく今すぐバックアップ")
    ap.add_argument("--vacuum", action="store_true", help="maintain: 常に VACUUM する")
    ap.add_argument("--prune-days", type=float, default=None, help="maintain: traces の保持日数（上書き）")
    ap.add_argument("--keep-last", type=int, default=None, help="maintain: traces を新しい N 件だけ残す")
    ap.add_argument("--backup-dir", default=None, help="maintain: バックアップ先（上書き）")
    ap.add_argument("--keep-backups", type=int, default=None, help="maintain: 残すバックアップ世代数（上書き）")
    ap.add_argument("--json", action="store_true", help="maintain: 結果を JSON で出力")
    args = ap.parse_args(argv)
    if args.version:
        print(f"hermes-freeagent-bind {__version__}")
        return 0
    if args.mode == "maintain":
        from .maintenance import run_maintenance, summary_line

        ctx, store = build_ctx()
        try:
            res = run_maintenance(
                ctx,
                backup=True if args.backup else None,
                vacuum=True if args.vacuum or args.backup else None,
                prune_days=args.prune_days,
                keep_last=args.keep_last,
                backup_dir=args.backup_dir,
                keep_backups=args.keep_backups,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False))
            else:
                print("maintain: " + summary_line(res))
            return 0
        finally:
            store.close()
    use_http = args.http or args.mode == "http"
    ctx, store = build_ctx()
    _startup_maintenance(ctx)
    server = MCPServer(ctx)
    try:
        if use_http:
            transport = HttpTransport(server, ctx, host=args.host, port=args.port)
            print(f"hermes-freeagent-bind {__version__} http://{args.host}:{args.port}/mcp", file=sys.stderr, flush=True)
            asyncio.run(transport.serve_forever())
        else:
            asyncio.run(serve_stdio(server))
    except KeyboardInterrupt:
        pass
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
