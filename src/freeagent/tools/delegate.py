"""freeagent_delegate: フルツール付きの Hermes CLI を独立プロセスで走らせる opt-in の重い経路。"""
from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
import time
from typing import Any

from ..core.ctx import Ctx
from ..core.util import as_flag, as_int, as_str, truncate
from .base import B, I, S, Tool, schema

DELEGATE_VERIFY_PREFIX = (
    "## 完了報告の条件（この依頼では必ず守る）\n"
    "- 最終報告に、実行した検証コマンドとその出力（成功/失敗）を必ず含める\n"
    "- 確かめていない項目は「未検証」と明記する（推測で埋めない）\n"
    "- 失敗が 1 つでもあれば「完了」と書かない\n"
    "\n## 依頼\n"
)


def _flag(ctx: Ctx, name: str) -> bool:
    return str(ctx.env.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def _cmd(ctx: Ctx) -> list[str]:
    raw = (ctx.env.get("FREEAGENT_HERMES_BIN") or "hermes").strip()
    if os.path.exists(raw):
        return [raw]
    parts = shlex.split(raw, posix=(os.name != "nt"))
    if os.name == "nt":
        cleaned: list[str] = []
        for p in parts:
            if len(p) >= 2 and p[0] == p[-1] and p[0] in ('"', "'"):
                cleaned.append(p[1:-1])
            else:
                cleaned.append(p)
        return cleaned
    return parts


async def _run_delegate(ctx: Ctx, effective: str, timeout: float) -> dict[str, Any]:
    """Hermes CLI を子プロセスで起動する（テストはここを差し替え／実コマンドで確認できる）。"""
    cmd = _cmd(ctx) + ["chat", "-q", effective]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    t0 = time.time()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=creationflags)
    except FileNotFoundError:
        return {"error": f"Hermes 実行ファイルが見つかりません: {cmd[0]}（FREEAGENT_HERMES_BIN で指定できます）",
                "elapsed_s": round(time.time() - t0, 1)}
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        await proc.wait()
        return {"error": f"タイムアウト（{timeout:g} 秒）", "exit_code": None, "elapsed_s": round(time.time() - t0, 1)}
    return {"exit_code": proc.returncode, "stdout": (out or b"").decode("utf-8", "replace"),
            "stderr": (err or b"").decode("utf-8", "replace"), "elapsed_s": round(time.time() - t0, 1)}


_DESC = (
    "フルツール付きの Hermes 本体を独立プロセス（hermes chat -q）で走らせる重い委譲。"
    "既定では無効（FREEAGENT_ALLOW_AGENT=1 で有効化）。verify_required=true（既定）は完了報告の条件を依頼文に前置きする。"
    "返ってきた報告は freeagent_admit(action=\"report\") で証拠検査できる。"
)
_SCHEMA = schema({
    "task": S("依頼文"),
    "timeout": I("タイムアウト秒（既定 300・30〜1800）"),
    "verify_required": B("完了報告の条件（検証コマンドと出力）を依頼文に前置きする（既定 true）"),
}, required=["task"])


async def tool_delegate(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    if not _flag(ctx, "FREEAGENT_ALLOW_AGENT"):
        return {"error": "この経路は無効です。FREEAGENT_ALLOW_AGENT=1 で有効化してください", "enabled": False}
    task = as_str(args.get("task")).strip()
    if not task:
        return {"error": "task は必須です"}
    timeout = as_int(args.get("timeout"), 300, 30, 1800)
    raw = args.get("verify_required")
    verify_required = True if raw is None else as_flag(raw)
    effective = (DELEGATE_VERIFY_PREFIX + task) if verify_required else task
    result = await _run_delegate(ctx, effective, float(timeout))
    if result.get("error"):
        return {"error": result["error"], "enabled": True, "elapsed_s": result.get("elapsed_s", 0)}
    return {
        "task": truncate(task, 300),
        "verification_enforced": verify_required,
        "task_effective": truncate(effective, 400),
        "exit_code": result.get("exit_code"),
        "stdout": truncate(result.get("stdout", ""), 4000),
        "stderr": truncate(result.get("stderr", ""), 1000),
        "elapsed_s": result.get("elapsed_s", 0),
        "next_step": "返ってきた報告の証拠を freeagent_admit(action=\"report\", report={kind, evidence:{commands:[{cmd,result}]}}) "
                     "に渡すと受理/差し戻しを決定論で判定できます",
    }


TOOL = Tool("freeagent_delegate", _DESC, _SCHEMA, tool_delegate)
