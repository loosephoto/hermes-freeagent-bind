"""structuredContent → 人間向けテキスト（content）の描画。

描画の失敗で構造化データを捨てない（protocol 側が render_error を足して結果を残す）。
"""
from __future__ import annotations

from typing import Any

from .core.util import as_int, as_str, truncate


def _err(data: dict[str, Any]) -> str:
    return f"⚠️ {data.get('error')}" if data.get("error") else ""


def _think(d: dict[str, Any]) -> str:
    if d.get("error") and not d.get("step") and not d.get("latest"):
        return _err(d)
    if "latest" in d and "step" not in d:  # view
        lines = [f"思考台帳 {d.get('session_id', '')}（{len(d.get('latest') or [])} 件表示）"]
        if d.get("question"):
            lines.append(f"問い: {d['question']}")
        plan = (d.get("ledger") or {}).get("plan") or []
        prog = (d.get("ledger") or {}).get("plan_progress") or {}
        if plan:
            lines.append(f"計画 {prog.get('done', 0)}/{prog.get('total', len(plan))}:")
            for p in plan:
                lines.append(f"  {'[x]' if p.get('done') else '[ ]'} {p['id']}. {p['text']}")
        for s in d.get("latest") or []:
            tags = []
            if s.get("branch_id"):
                tags.append(f"分岐 {s['branch_id']}")
            if s.get("is_revision"):
                tags.append(f"#{s.get('revises_thought')} の修正")
            if s.get("hypothesis_status"):
                tags.append(f"仮説・{s['hypothesis_status']}")
            if s.get("tests_hypothesis"):
                tags.append(f"仮説 #{s['tests_hypothesis']} の検証")
            lines.append(f"  • #{s['n']}: {s['text']}" + (f"（{', '.join(tags)}）" if tags else ""))
        if d.get("omitted"):
            lines.append(f"（古い {d['omitted']} 件は省略）")
        return "\n".join(lines)

    step = d.get("step") or {}
    led = d.get("ledger") or {}
    prog = led.get("plan_progress") or {}
    lines = [f"思考 #{step.get('n')}（記録 {led.get('steps_recorded', 0)} 件 / 分岐 {len(led.get('branches') or [])} 件）"]
    lines.append(f"  • #{step.get('n')}: {truncate(step.get('text', ''), 400)}")
    if led.get("plan"):
        lines.append(f"計画 {prog.get('done', 0)}/{prog.get('total', 0)}")
        for p in led["plan"]:
            mark = "[x]" if p.get("done") else "[ ]"
            lines.append(f"  {mark} {p['id']}. {p['text']}")
    if led.get("branches"):
        bs = ", ".join(f"{b['id']}({b.get('status')})" for b in led["branches"])
        lines.append(f"分岐: {bs}")
    ver = d.get("verification")
    if isinstance(ver, dict) and not ver.get("error"):
        lines.append(f"検証: 判定={ver.get('verdict')} / 票={ver.get('counts')}")
        for v in ver.get("votes") or []:
            if v.get("verdict"):
                lines.append(f"  - {v.get('model')}: {v.get('verdict')} — {truncate(v.get('text', ''), 200)}")
    elif isinstance(ver, dict) and ver.get("error"):
        lines.append(f"検証: 失敗 {ver['error']}")
    alts = d.get("alternatives")
    if isinstance(alts, dict):
        for it in alts.get("items") or []:
            for a in it.get("alternatives") or []:
                lines.append(f"  別案({it.get('model')}): {truncate(a, 200)}")
    if d.get("error"):
        lines.append(_err(d))
    for s in d.get("suggestions") or []:
        lines.append(f"  ℹ️ {s}")
    return "\n".join(lines)


def _ask(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    tok = d.get("tokens") or {}
    tail = f"[{d.get('model')}・{tok.get('out', 0)} tok・{d.get('wall_ms', 0)} ms]"
    return f"{d.get('answer', '')}\n{tail}"


def _panel(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    lines = [f"パネル（{d.get('participants', {}).get('answered', 0)}/{d.get('participants', {}).get('requested', 0)} が回答）"
             f" 合意度 {d.get('agreement', {}).get('score')}（{d.get('agreement', {}).get('method')}）"]
    for a in d.get("answers") or []:
        if a.get("error"):
            lines.append(f"✗ {a.get('model')}: {truncate(a['error'], 120)}")
        else:
            lines.append(f"• {a.get('served_by') or a.get('model')}: {truncate(a.get('answer', ''), 500)}")
    if d.get("coalesced_calls"):
        lines.append(f"※ 同じ呼び出しが {d['coalesced_calls']} 件あり、上流へは 1 回だけ流しました")
    ref = d.get("refined")
    if isinstance(ref, dict):
        if ref.get("error"):
            lines.append(f"統合: 失敗 {ref['error']}")
        else:
            lines.append(f"統合（{ref.get('model')}）: {truncate(ref.get('text', ''), 1200)}")
    return "\n".join(lines)


def _map(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    lines = [f"map: {d.get('items_run')} 件を {d.get('model')} で処理（{d.get('wall_s')} 秒）"]
    if d.get("items_dropped"):
        lines.append(f"⚠️ 上限のため {d['items_dropped']} 件は実行しませんでした（items_dropped）")
    for r in d.get("results") or []:
        lines.append(f"[{r.get('index')}] {truncate(str(r.get('item')), 60)} → "
                     + (f"✗ {r['error']}" if r.get("error") else truncate(r.get("output", ""), 300)))
    if d.get("coalesced_calls"):
        lines.append(f"※ 同じ呼び出しが {d['coalesced_calls']} 件あり、上流へは 1 回だけ流しました")
    red = d.get("reduced")
    if isinstance(red, dict):
        lines.append(f"統合: {red.get('text') if not red.get('error') else '失敗 ' + str(red.get('error'))}")
    return "\n".join(lines)


def _fanout(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    lines = [f"fanout: {d.get('prompts')} 問 × {len(d.get('models') or [])} モデル = {len(d.get('results') or [])} 呼び出し"
             f"（壁 {d.get('wall_s')} 秒 / 推定直列 {d.get('sequential_estimate_s')} 秒 / {d.get('speedup')}x）"]
    if d.get("prompts_dropped"):
        lines.append(f"⚠️ prompts を上限のため {d['prompts_dropped']} 件切り捨てました")
    for r in d.get("results") or []:
        lines.append(f"[{r.get('prompt_index')}] {r.get('model')}: "
                     + (f"✗ {truncate(r.get('error', ''), 120)}" if r.get("error") else truncate(r.get("output", ""), 300)))
    if d.get("coalesced_calls"):
        lines.append(f"※ 同じ呼び出しが {d['coalesced_calls']} 件あり、上流へは 1 回だけ流しました")
    return "\n".join(lines)


def _lookup(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    lines = [f"lookup: {d.get('query')!r} → 引用 {d.get('citation_count', 0)} 件（{d.get('wall_ms', 0)} ms）"]
    for c in d.get("citations") or []:
        lines.append(f"[{c.get('source')}] {c.get('title')}\n  {c.get('url')}"
                     + (f"\n  {truncate(c.get('summary', ''), 200)}" if c.get("summary") else ""))
    for name, err in (d.get("errors") or {}).items():
        lines.append(f"✗ {name}: {err}")
    if d.get("sources_unknown"):
        lines.append(f"⚠️ 未知のソース: {', '.join(d['sources_unknown'])}")
    return "\n".join(lines)


def _grounded(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    ev = d.get("evidence") or {}
    lines = [f"grounded: {d.get('question')}",
             f"検索語: {d.get('search_query')} / 引用 {ev.get('citation_count', 0)} 件"]
    for i, c in enumerate((ev.get("citations") or [])[:8]):
        lines.append(f"  [{i + 1}] {c.get('title')} — {c.get('url')}")
    for a in d.get("answers") or []:
        if a.get("error"):
            lines.append(f"✗ {a.get('model')}: {truncate(a['error'], 120)}")
        else:
            lines.append(f"• {a.get('served_by') or a.get('model')}: {truncate(a.get('answer', ''), 900)}")
    return "\n".join(lines)


def _models(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    lines = [f"プロバイダ {len(d.get('providers') or [])} 件 / モデル {d.get('total', 0)} 件（表示 {d.get('returned', 0)}）"]
    for p in d.get("providers") or []:
        mark = "✓" if p.get("ready") else "✗"
        lines.append(f"{mark} {p.get('name')}: {'ready' if p.get('ready') else ', '.join(p.get('missing_settings') or [])}")
    for m in d.get("models") or []:
        lines.append(f"  - {m.get('ref')}{'（Free）' if m.get('free') else ''}")
    if d.get("probe"):
        lines.append(f"probe: {sum(1 for p in d['probe'] if p.get('alive'))}/{len(d['probe'])} 生存")
    return "\n".join(lines)


def _diagnose(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    scope_tags = [f"{k}={d[k]}" for k in ("swarm", "card", "run") if d.get(k)]
    tag_s = (" / " + " ".join(scope_tags)) if scope_tags else ""
    lines = [f"diagnose（{d.get('window_days')} 日{tag_s}）: 呼び出し {d.get('total')} / 失敗 {d.get('errors')}"
             f" / p50 {d.get('latency_ms', {}).get('p50')} ms / p90 {d.get('latency_ms', {}).get('p90')} ms"]
    if d.get("by_error_class"):
        lines.append("エラー内訳: " + ", ".join(f"{k}={v}" for k, v in d["by_error_class"].items()))
    if d.get("by_card"):
        lines.append("カード別: " + ", ".join(f"{k}({v['calls']}回/失敗{v['fails']})" for k, v in list(d["by_card"].items())[:8]))
    best = d.get("advice") or {}
    lines.append(f"助言[{best.get('kind')}]: {best.get('advice')}")
    for f in d.get("recent_failures") or []:
        lines.append(f"  ✗ {f.get('kind')} {f.get('ref')} [{f.get('error_class')}] {truncate(f.get('error', ''), 120)}")
    return "\n".join(lines)


def _consult(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    lines = [f"相談 {d.get('session_id')} / mode={d.get('mode')} / ラウンド{d.get('rounds_run')} / stage={d.get('stage')}",
             f"合意度 {d.get('agreement')}（{d.get('agreement_source')}）"]
    for row in d.get("consensus") or []:
        q = row.get("question")
        lines.append(f"  • {row.get('model')}: {truncate(row.get('conclusion') or row.get('text') or '', 300)}"
                     + (f" ／ 確認点: {truncate(q, 120)}" if q else ""))
    for f in d.get("failed") or []:
        lines.append(f"  ✗ {f.get('model')}: {truncate(f.get('error', ''), 120)}")
    fs = d.get("findings_summary")
    if isinstance(fs, dict):
        lines.append(f"査読: blocking={fs.get('blocking')} / 件数={fs.get('counts')} / unknown={fs.get('unknown')}")
    cs = d.get("compliance_summary")
    if isinstance(cs, dict):
        lines.append(f"仕様適合: blocking={cs.get('blocking')} / 件数={cs.get('counts')}")
    for r in d.get("review") or []:
        for f in r.get("findings") or []:
            lines.append(f"  [{f.get('severity')}] {f.get('axis') or '-'}: {truncate(f.get('text', ''), 200)}")
    ds = d.get("debate_summary")
    if isinstance(ds, dict):
        if ds.get("error"):
            lines.append(f"討論: {ds['error']}")
        else:
            for p in ds.get("participants") or []:
                lines.append(f"  討論 {p.get('model')}: 立場変更={'はい' if p.get('changed') else 'いいえ'}"
                             f" / 未解決: {truncate(str(p.get('unresolved') or 'なし'), 80)}")
    for q in d.get("open_questions_for_main") or []:
        lines.append(f"  質問: {truncate(q, 200)}")
    for s in d.get("suggestions") or []:
        lines.append(f"  ℹ️ {s}")
    return "\n".join(lines)


def _agent(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    lines = [f"agent: {d.get('answered', 0)}/{len(d.get('models') or [])} が回答 / ツール呼び出し {d.get('tool_calls', 0)} 回"
             f" / 引用 {d.get('citation_count', 0)} 件 / 合意度 {d.get('agreement')}"]
    for a in d.get("agents") or []:
        if a.get("error"):
            lines.append(f"  ✗ {a.get('model')}: {truncate(a.get('error', ''), 120)}")
            continue
        lines.append(f"  • {a.get('served_by') or a.get('model')}（{a.get('steps')} 歩・引用一致={bool(a.get('cited_ok'))}）: "
                     f"{truncate(a.get('answer', '') or '（回答に到達せず）', 400)}")
    if d.get("unsupported_citations"):
        lines.append(f"  ⚠️ 根拠に無い番号: {d['unsupported_citations']}")
    return "\n".join(lines)


def _delegate(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    return "\n".join([
        f"delegate（exit={d.get('exit_code')}・{d.get('elapsed_s')} 秒・検証条件={d.get('verification_enforced')}）",
        truncate(d.get("stdout", ""), 1500),
        (f"[stderr] {truncate(d.get('stderr', ''), 300)}" if d.get("stderr") else ""),
        f"ℹ️ {d.get('next_step', '')}",
    ]).strip()


def _admit(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    if "accepted" in d and "decisions" not in d:
        lines = [f"報告の検査: {'受理' if d.get('accepted') else '差し戻し'}"
                 f"（kind={d.get('kind') or '—'} / 証拠 {d.get('evidence_commands', 0)} 件）", f"理由: {d.get('why')}"]
        if d.get("ask"):
            lines.append(f"→ {d['ask']}")
        return "\n".join(lines)
    if d.get("action") == "list_recent":
        lines = [f"記録の読み戻し: {d.get('count', 0)} 件（mode={d.get('accept_mode')} / ポリシー {d.get('policy_version')}）"]
        marks = {"accept": "✓", "would_accept": "◎", "ignored": "・"}
        for row in (d.get("decisions") or [])[:20]:
            when = as_str(row.get("at"))[5:16].replace("T", " ")
            lines.append(f"  {marks.get(row.get('disposition'), '?')} {when} {row.get('trigger_id') or '—'}"
                         f"（{row.get('source', '')}） {row.get('disposition')}/{row.get('strength')}"
                         + ("（再実行）" if row.get("replayed") else ""))
        return "\n".join(lines)
    counts = d.get("counts") or {}
    lines = [f"受付 {d.get('action')} / ポリシー {d.get('policy_version')} / mode={d.get('accept_mode')}",
             f"裁定: 受付 {counts.get('accept', 0)} / 記録のみ {counts.get('would_accept', 0)}"
             f" / 却下 {counts.get('ignored', 0)} / 再実行 {counts.get('replayed', 0)}"
             + (f" / エラー {counts['errors']}" if counts.get("errors") else "")]
    marks = {"accept": "✓", "would_accept": "◎", "ignored": "・"}
    for row in (d.get("decisions") or [])[:10]:
        if row.get("error"):
            lines.append(f"  ✗ {row.get('trigger_id') or '—'}: {row['error']}")
            continue
        lines.append(f"  {marks.get(row.get('disposition'), '?')} {row.get('trigger_id')}: {row.get('disposition')}"
                     f"/{row.get('strength')}（{row.get('basis')}）" + ("（再実行）" if row.get("replayed") else ""))
    if d.get("needs_assessment"):
        lines.append("査読が要る候補: " + ", ".join(d["needs_assessment"][:5]))
    return "\n".join(lines)


def _swarm(d: dict[str, Any]) -> str:
    if d.get("error"):
        return _err(d)
    act = d.get("action") or "status"
    if act == "plan":
        lines = [f"swarm plan: {truncate(as_str(d.get('goal')), 120)}（ワーカー {len(d.get('workers') or [])} / verifier={d.get('verifier')} / synthesizer={d.get('synthesizer')}）"]
        for w in d.get("workers") or []:
            sk = f" [{','.join(w['skills'])}]" if w.get("skills") else ""
            lines.append(f"  • {w.get('profile')}: {w.get('title')}{sk}")
        lines.append(f"CLI: {truncate(as_str(d.get('cli_command')), 300)}")
        return "\n".join(lines)
    if act == "launch":
        if d.get("dry_run"):
            return f"swarm launch (dry_run): {truncate(as_str(d.get('cli_command')), 300)}"
        lines = [
            f"swarm launch: root={d.get('root_id')}（{d.get('elapsed_s', 0)} 秒）",
            f"  workers: {', '.join(d.get('worker_ids') or [])}",
            f"  verifier: {d.get('verifier_id')} / synthesizer: {d.get('synthesizer_id')}",
        ]
        if d.get("next_step"):
            lines.append(f"  ℹ️ {d['next_step']}")
        return "\n".join(lines)
    if act == "post":
        n = d.get("note") or {}
        lines = [f"swarm post [{d.get('swarm_id')}]: #{n.get('id')} {n.get('kind')} ({n.get('role')}/{n.get('card_id') or '-'})"]
        if n.get("key"):
            lines.append(f"  key={n['key']}")
        if d.get("kanban_comment_body"):
            lines.append(f"  comment: {truncate(as_str(d['kanban_comment_body']), 240)}")
        if d.get("blackboard_conflicts"):
            lines.append(f"  ⚠️ 未解決ブラックボード競合: {len(d['blackboard_conflicts'])} 件")
        return "\n".join(lines)
    if act == "list":
        lines = [f"swarm list: {d.get('count', 0)} 件"]
        for s in (d.get("swarms") or [])[:15]:
            prog = f"{s.get('workers_done', 0)}/{s.get('workers_total', 0)}" if "workers_total" in s else "-"
            lines.append(f"  • {s.get('swarm_id')} [{s.get('stage')}] workers={prog} {truncate(as_str(s.get('goal') or s.get('title')), 80)}")
        return "\n".join(lines)
    if act == "verify":
        lines = [f"swarm verify [{d.get('swarm_id')}]: gate={d.get('gate')}（検査ワーカー {len(d.get('workers_checked') or [])} 件 / 指摘 {len(d.get('issues') or [])} 件）"]
        for it in (d.get("issues") or [])[:10]:
            lines.append(f"  ✗ [{it.get('kind')}] {truncate(as_str(it.get('detail')), 180)}")
        lr = d.get("llm_review")
        if isinstance(lr, dict):
            if lr.get("error"):
                lines.append(f"  LLM 査読: 失敗 {lr['error']}")
            else:
                p = lr.get("participants") or {}
                lines.append(f"  LLM 査読: verdict={lr.get('verdict')}（回答 {p.get('answered', 0)}/{p.get('requested', 0)}）")
        if d.get("next_step"):
            lines.append(f"  ℹ️ {d['next_step']}")
        return "\n".join(lines)
    if act == "synthesize":
        lines = [f"swarm synthesize [{d.get('swarm_id')}]: gate_passed={d.get('gate_passed')} ({d.get('gate_source')}) / ワーカー {len(d.get('worker_outputs') or [])} 件"]
        if d.get("warning"):
            lines.append(f"  ⚠️ {d['warning']}")
        if d.get("draft"):
            lines.append(truncate(as_str(d["draft"]), 1500))
        elif d.get("draft_error"):
            lines.append(f"  ✗ 下書き生成失敗: {d['draft_error']}")
        return "\n".join(lines)
    # status / context
    prog = d.get("progress") or (d.get("kanban") or {}).get("progress") or {}
    lines = [f"swarm {act} [{d.get('swarm_id')}]: stage={d.get('stage')} / workers={prog.get('workers_done', 0)}/{prog.get('workers_total', 0)}"]
    if d.get("open_blockers"):
        lines.append(f"  ⚠️ 未解決ブロッカー: {len(d['open_blockers'])} 件")
    conflicts = d.get("unresolved_conflicts") or (d.get("blackboard") or {}).get("unresolved_conflicts") or []
    if conflicts:
        lines.append(f"  ⚠️ 未解決ブラックボード競合: {len(conflicts)} 件")
    tr = d.get("traces") or {}
    if tr.get("total_calls"):
        lines.append(f"  traces: {tr['total_calls']} 回 / 失敗 {tr.get('errors', 0)} 回")
    return "\n".join(lines)


_RENDERERS = {
    "freeagent_think": _think, "freeagent_ask": _ask, "freeagent_panel": _panel, "freeagent_map": _map,
    "freeagent_fanout": _fanout, "freeagent_lookup": _lookup, "freeagent_grounded": _grounded,
    "freeagent_models": _models, "freeagent_diagnose": _diagnose,
    "freeagent_consult": _consult, "freeagent_agent": _agent, "freeagent_delegate": _delegate,
    "freeagent_admit": _admit, "freeagent_swarm": _swarm,
}


def render(name: str, data: dict[str, Any]) -> str:
    fn = _RENDERERS.get(name)
    if fn is None:
        return str(data)
    return fn(data)
