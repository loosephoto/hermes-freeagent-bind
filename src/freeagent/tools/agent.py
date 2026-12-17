"""freeagent_agent: 読み取り専用の知識ツール（lookup）を自分で呼ぶ最小エージェントループ。"""
from __future__ import annotations

import json
import re
from typing import Any

from ..core.ctx import Ctx, call_deadline, budget_expired
from ..core.runner import run_parallel
from ..core.util import as_int, as_str, as_str_list, truncate
from ..providers import call_model, resolve_models
from ..sources import knowledge_lookup
from .ask import agreement
from .base import A, I, S, Tool, schema

AGENT_SYSTEM = (
    "あなたは読み取り専用の調査エージェントです。使えるツールは lookup（Wikipedia / Wikidata / arXiv / "
    "Crossref / OpenAlex / GitHub の検索）だけです。出力は JSON を 1 つだけで、次のどちらかを出してください。\n"
    '{"tool": "lookup", "query": "英語の検索語", "sources": ["wikipedia"]}\n'
    '{"answer": "回答本文。根拠は [1] のように番号で示す"}\n'
    "ツール呼び出しはあと最大 {left} 回できます。根拠が要らない場合は直接 answer を返してよい。"
)
AGENT_SYSTEM_FINAL = (
    "残り時間はありません。ツールは呼べません。"
    '{"answer": "回答本文。根拠は [1] のように番号で示す"} だけを JSON で 1 つ出力してください。'
)
_JSON_RE = re.compile(r"\{.*\}", re.S)


def parse_agent_reply(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[A-Za-z]*\s*", "", s)
        s = re.sub(r"\s*```\s*$", "", s)
    candidates = [s]
    m = _JSON_RE.search(s)
    if m:
        candidates.append(m.group(0))
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict):
            return obj
    return {}


def _evidence_window(added: list[tuple[int, dict[str, Any]]], total_chars: int = 1200) -> str:
    parts: list[str] = []
    used = 0
    for n, c in added:
        summary = truncate(as_str(c.get("summary")).strip(), 300)
        block = f"[{n}] {truncate(as_str(c.get('title')), 160)} — {as_str(c.get('url'))}" + \
                (f"\n    {summary}" if summary else "")
        if used + len(block) > total_chars and parts:
            break
        parts.append(block)
        used += len(block)
    return "\n".join(parts)


def cited_numbers(answer: str, injected: set[int], total: int) -> tuple[list[int], list[int]]:
    nums = {int(m.group(1)) for m in re.finditer(r"\[(\d{1,3})\]", answer or "")}
    ok = sorted(n for n in nums if n in injected and 1 <= n <= total)
    bad = sorted(n for n in nums if n not in injected or n > total)
    return ok, bad


_DESC = (
    "読み取り専用の調査サブエージェント。lookup を自分で呼ぶループ（1 体あたり max_steps 回）で調べ、"
    "回答中の [n] を根拠番号と照合する（cited / unsupported_citations）。書き込み・外部副作用なし。"
    "1 回の問いで足りるなら ask、根拠だけ要るなら lookup。"
)
_SCHEMA = schema({
    "task": S("依頼（調査して答えてほしいこと）"),
    "prompt": S("task の別名"),
    "models": A("サブエージェントのモデル（既定 2 体を選抜）"),
    "size": I("サブエージェント数（既定 2・最大 8）"),
    "max_steps": I("1 体あたりのステップ上限（既定 2・1〜4）"),
    "main_reply": S("メインの補足（最優先の前提として注入）"),
    "exclude": A("除外するモデル"),
    "max_tokens": I("上限トークン（既定 600）"),
}, required=["task"])


async def tool_agent(args: dict[str, Any], ctx: Ctx) -> dict[str, Any]:
    task = as_str(args.get("task")).strip() or as_str(args.get("prompt")).strip()
    if not task:
        return {"error": "task は必須です"}
    refs, err = await resolve_models(ctx, args, default_size=2, max_size=8)
    if not refs:
        return {"error": err}
    max_steps = as_int(args.get("max_steps"), 2, 1, 4)
    main_reply = as_str(args.get("main_reply")).strip()
    max_tokens = as_int(args.get("max_tokens"), 600, 32, 3000)
    base = f"## 依頼\n{task}"
    if main_reply:
        base += f"\n\n## メインからの回答（最優先の前提）\n{truncate(main_reply, 3000)}"

    async def run_one(ref: str) -> dict[str, Any]:
        history = base
        trace: list[dict[str, Any]] = []
        registry: list[dict[str, Any]] = []
        numbers: dict[str, int] = {}
        injected: set[int] = set()
        for step in range(max_steps):
            if budget_expired():
                return {"model": ref, "steps": step, "trace": trace, "answer": "", "steps_exhausted": True,
                        "timed_out": True, "dropped": True, "error": "呼び出しの予算で打ち切りました",
                        "citations": registry, "injected_citations": sorted(injected), "cited": [], "cited_ok": False}
            final_step = step == max_steps - 1
            system = AGENT_SYSTEM_FINAL if final_step else AGENT_SYSTEM.replace("{left}", str(max_steps - step - 1))
            prompt = history + f"\n\n（{step + 1}/{max_steps} ステップ目。JSON を 1 つだけ出力）"
            res = await call_model(ctx, ref, prompt, system=system, max_tokens=max_tokens, kind="agent")
            if not res.get("ok"):
                return {"model": ref, "error": str(res.get("error") or "error"), "steps": step, "trace": trace,
                        "citations": registry, "cited": [], "cited_ok": False}
            parsed = parse_agent_reply(res["text"])
            tool = as_str(parsed.get("tool")).strip().lower()
            if tool and not final_step:
                if tool != "lookup":
                    history += f"\n\n## ツールエラー\n未知のツール: {tool}。使えるのは lookup だけです。"
                    trace.append({"tool": tool, "error": "unknown_tool"})
                    continue
                query = as_str(parsed.get("query")).strip() or as_str(parsed.get("q")).strip()
                if not query:
                    history += "\n\n## ツールエラー\nlookup には query が必要です。"
                    trace.append({"tool": "lookup", "error": "no_query"})
                    continue
                sources = as_str_list(parsed.get("sources")) or None
                got = await knowledge_lookup(ctx, query, sources=sources, limit=3, lang=as_str(parsed.get("lang")))
                added: list[tuple[int, dict[str, Any]]] = []
                for c in got.get("citations") or []:
                    url = as_str(c.get("url"))
                    if not url or url in numbers:
                        continue
                    numbers[url] = len(registry) + 1
                    registry.append(c)
                    added.append((numbers[url], c))
                injected.update(n for n, _ in added)
                window = _evidence_window(added)
                history += (f"\n\n## ツール結果 (lookup: {truncate(query, 80)})\n"
                            + (window or "該当なし（引用できる本文が得られませんでした）"))
                trace.append({"tool": "lookup", "query": truncate(query, 120), "hits": got.get("citation_count", 0),
                              "new_citations": len(added)})
                continue
            answer = as_str(parsed.get("answer")).strip()
            if not answer and not parsed:
                answer = res["text"].strip()  # JSON でない応答は本文を回答として扱う
            if answer:
                cited, unsupported = cited_numbers(answer, injected, len(registry))
                return {"model": ref, "served_by": res.get("served_by") or ref, "steps": step + 1,
                        "answer": truncate(answer, 1500), "trace": trace, "citations": registry,
                        "injected_citations": sorted(injected), "cited": cited, "cited_ok": bool(cited),
                        "unsupported_citations": unsupported, "truncated": bool(res.get("truncated"))}
            return {"model": ref, "served_by": res.get("served_by") or ref, "steps": step + 1, "answer": "",
                    "steps_exhausted": True, "trace": trace, "citations": registry,
                    "injected_citations": sorted(injected), "cited": [], "cited_ok": False}
        return {"model": ref, "steps": max_steps, "answer": "", "steps_exhausted": True, "trace": trace,
                "citations": registry, "injected_citations": sorted(injected), "cited": [], "cited_ok": False}

    results = await run_parallel(refs, run_one, max_workers=min(len(refs), ctx.settings.max_workers),
                                 deadline=call_deadline())
    good = [r for r in results if not r.get("error")]
    citations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in good:
        for c in row.get("citations") or []:
            key = as_str(c.get("url")) or as_str(c.get("title"))
            if key and key not in seen:
                seen.add(key)
                citations.append(c)
    agree = agreement([r.get("answer") or "" for r in good])
    return {
        "task": truncate(task, 300),
        "models": refs,
        "agents": results,
        "answered": len(good),
        "failed": len(results) - len(good),
        "tool_calls": sum(len(r.get("trace") or []) for r in results),
        "citations": citations,
        "citation_count": len(citations),
        "agreement": agree["score"],
        "agreement_source": agree["method"],
        "answers_with_citations": sum(1 for r in good if r.get("cited_ok")),
        "unsupported_citations": sorted({n for r in good for n in (r.get("unsupported_citations") or [])}),
        "usage_note": "読み取り専用の lookup のみ。回答中の [n] は根拠番号と照合し、根拠に無い番号は "
                      "unsupported_citations に出します。",
    }


TOOL = Tool("freeagent_agent", _DESC, _SCHEMA, tool_agent)
