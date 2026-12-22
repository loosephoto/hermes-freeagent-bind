"""宣言的プロバイダレジストリと OpenAI 互換クライアント。

旧実装の providers/<name>.py 18 本を 1 つの表（ProviderSpec）に畳んだ。
キーは環境変数からだけ読む（既定値をソースに埋め込まない）。
"""
from __future__ import annotations

import asyncio
import fnmatch
import os
import time
from dataclasses import dataclass, field
from typing import Any, Mapping

from .core.ctx import Ctx, current_scope
from .core.util import as_int, as_str_list, truncate

DEFAULT_ORDER = (
    "nous,openrouter,nvidia,huggingface,groq,cloudflare,gemini,vercel,ollama,zai,"
    "mistral,modelscope,cerebras,sambanova,novita,siliconflow,longcat,opencode"
)


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    key: str
    key_env: str | None
    key_env_aliases: tuple[str, ...] = ()
    free_kind: str = "pricing"  # pricing | allowlist | credit | hf_credits
    free_model_ids: tuple[str, ...] = ()
    required_env_flags: tuple[str, ...] = ()
    required_env_values: tuple[str, ...] = ()
    always_ready: bool = False
    opt_in_env: str | None = None
    note: str = ""
    models_path: str = "/models"
    chat_path: str = "/chat/completions"
    synthesize_free_ids: bool = False


def _on(env: Mapping[str, str], name: str) -> bool:
    return str(env.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def _resolve_key(env: Mapping[str, str], key_env: str | None, aliases: tuple[str, ...] = ()) -> str:
    for name in (key_env, *aliases):
        if not name:
            continue
        val = (env.get(name) or "").strip()
        if val:
            return val
    return ""


def provider_specs(env: Mapping[str, str]) -> dict[str, ProviderSpec]:
    """環境変数を読んでレジストリを組み立てる（毎回新しく作る＝テストで差し替え可能）。"""
    E = env.get

    def spec(
        name: str,
        default_base: str,
        key_env: str | None,
        *,
        key_env_aliases: tuple[str, ...] = (),
        **kw: Any,
    ) -> ProviderSpec:
        up = name.upper()
        base = E(f"FREEAGENT_{up}_BASE_URL") or default_base
        key = _resolve_key(env, key_env, key_env_aliases)
        if name == "nous":
            base = E("FREEAGENT_BASE_URL") or default_base
            key = (E("FREEAGENT_API_KEY") or "").strip()
            if not key:
                # Hermes のローカル proxy は同じユーザーの %LOCALAPPDATA%\hermes\proxy_token に
                # トークンを置く。LOCALAPPDATA が env にあるとき（実プロセス）だけ読む
                # （テストの env は持たないので既定のダミーのまま）。
                local = E("LOCALAPPDATA") or ""
                path = E("FREEAGENT_PROXY_TOKEN_FILE") or (
                    os.path.join(local, "hermes", "proxy_token") if local else "")
                if path:
                    try:
                        with open(path, encoding="utf-8") as fh:
                            key = fh.read().strip()
                    except OSError:
                        key = ""
            key = key or "proxy-attaches-real-credentials"
        if name == "cloudflare":
            acct = E("CLOUDFLARE_ACCOUNT_ID") or ""
            base = base.replace("/accounts//ai", f"/accounts/{acct}/ai")
        return ProviderSpec(
            name=name, base_url=base, key=key, key_env=key_env,
            key_env_aliases=key_env_aliases, **kw,
        )

    rows = [
        spec("nous", "http://127.0.0.1:8645/v1", None, always_ready=True, free_kind="pricing",
             note="hermes proxy（Nous Portal の資格情報を代理付与・キー不要）"),
        spec("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", free_kind="pricing",
             note="OpenRouter の :free SKU"),
        spec("nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", free_kind="credit",
             note="NVIDIA NIM（無料クレジット枠。一覧に廃止が混在 → probe で確認）"),
        spec("huggingface", "https://router.huggingface.co/v1", "HF_TOKEN",
             key_env_aliases=("HUGGINGFACE_API_KEY",), free_kind="hf_credits",
             opt_in_env="FREEAGENT_HF_CREDITS",
             note="HF Inference Providers（既定では在庫に出さない。FREEAGENT_HF_CREDITS=1 のときだけ）"),
        spec("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", free_kind="allowlist",
             free_model_ids=("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"),
             required_env_flags=("FREEAGENT_GROQ_FREE_TIER",),
             note="Free tier 確認が必須（FREEAGENT_GROQ_FREE_TIER=1）。許可モデルだけ"),
        spec("cloudflare", "https://api.cloudflare.com/client/v4/accounts//ai", "CLOUDFLARE_API_TOKEN",
             free_kind="allowlist", free_model_ids=("@cf/openai/gpt-oss-20b", "@cf/zai-org/glm-4.7-flash"),
             required_env_values=("CLOUDFLARE_ACCOUNT_ID",), required_env_flags=("FREEAGENT_CLOUDFLARE_FREE_PLAN",),
             models_path="/models/search?format=openrouter&hide_experimental=true&per_page=100",
             chat_path="/v1/chat/completions", note="Workers Free plan 確認が必須"),
        spec("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY",
             free_kind="allowlist", free_model_ids=("gemini-3.8-flash", "gemini-3.7-flash"),
             required_env_flags=("FREEAGENT_GEMINI_FREE_TIER", "FREEAGENT_GEMINI_UNPAID_DATA_ACK"),
             note="Free tier と非機密データ利用の両確認が必須"),
        spec("vercel", "https://ai-gateway.vercel.sh/v1", "AI_GATEWAY_API_KEY", free_kind="allowlist",
             free_model_ids=(
                 "openai/gpt-oss-120b", "openai/gpt-5-mini", "openai/gpt-5-mini-fast", "openai/gpt-5-nano",
                 "openai/gpt-4o-mini", "google/gemini-2.5-flash-lite", "inclusionai/ling-3.1-flash",
                 "inclusionai/ling-3.1-flash-free", "alibaba/qwen3.7-flash", "stepfun/step-3.7-flash",
                 "poolside/laguna-s-2.1-free", "nvidia/nemotron-3-ultra-550b-a55b", "xiaomi/mimo-v2.5",
                 "xiaomi/mimo-v2.5-pro", "xiaomi/mimo-v2.6-flash"),
             required_env_flags=("FREEAGENT_VERCEL_FREE_TIER",), note="Vercel AI Gateway Free tier 確認が必須"),
        spec("ollama", "https://ollama.com/v1", "OLLAMA_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_OLLAMA_FREE_PLAN",), note="Ollama Cloud Free plan 確認が必須"),
        spec("zai", "https://api.z.ai/api/paas/v4", "GLM_API_KEY", free_kind="allowlist",
             free_model_ids=("glm-4.7-flash", "glm-4.5-flash", "glm-4.6v-flash"), synthesize_free_ids=True,
             required_env_flags=("FREEAGENT_ZAI_FREE_TIER",),
             note="Free tier 確認が必須。一覧に出ない $0 Flash を補完する"),
        spec("mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_MISTRAL_FREE_PLAN",), note="Experiment plan 確認が必須"),
        spec("modelscope", "https://api-inference.modelscope.cn/v1", "MODELSCOPE_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_MODELSCOPE_FREE_PLAN",), note="無料枠確認が必須"),
        spec("cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_CEREBRAS_FREE_TRIAL",), note="Free trial 確認が必須"),
        spec("sambanova", "https://api.sambanova.ai/v1", "SAMBANOVA_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_SAMBANOVA_FREE_TIER",), note="Free tier 確認が必須"),
        spec("novita", "https://api.novita.ai/v3/openai", "NOVITA_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_NOVITA_FREE_CREDITS",), note="無料クレジット確認が必須"),
        spec("siliconflow", "https://api.siliconflow.com/v1", "SILICONFLOW_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_SILICONFLOW_FREE_TIER",), note="無料モデル確認が必須"),
        spec("longcat", "https://api.longcat.chat/openai/v1", "LONGCAT_API_KEY", free_kind="credit",
             required_env_flags=("FREEAGENT_LONGCAT_FREE_PLAN",), note="無料枠確認が必須"),
        spec("opencode", "https://opencode.ai/zen/v1", "OPENCODE_ZEN_API_KEY",
             key_env_aliases=("OPENCODE_GO_API_KEY",), free_kind="allowlist",
             free_model_ids=("deepseek-v4.1-flash-free", "glm-5.3-flash-free", "beam-free", "flint-40b-free",
                             "mimo-v2.6-flash-free", "jev-1.13-free", "nemotron-3.5-lightning-free",
                             "nemotron-3.5-super-vl-free"),
             required_env_flags=("FREEAGENT_OPENCODE_FREE_TIER",), note="opencode Zen の -free のみ許可"),
    ]
    return {s.name: s for s in rows}


def provider_order(env: Mapping[str, str]) -> list[str]:
    raw = env.get("FREEAGENT_PROVIDER_ORDER") or DEFAULT_ORDER
    names = [n.strip() for n in raw.split(",") if n.strip()]
    return names or list(DEFAULT_ORDER.split(","))


def missing_settings(spec: ProviderSpec, env: Mapping[str, str]) -> list[str]:
    if spec.always_ready:
        return []
    out: list[str] = []
    if spec.key_env and not _resolve_key(env, spec.key_env, spec.key_env_aliases):
        names = " / ".join((spec.key_env, *spec.key_env_aliases))
        out.append(f"{names}（APIキー）")
    for flag in spec.required_env_flags:
        if not _on(env, flag):
            out.append(f"{flag}=1（利用条件の確認）")
    for val in spec.required_env_values:
        if not (env.get(val) or "").strip():
            out.append(val)
    if spec.opt_in_env and not _on(env, spec.opt_in_env):
        out.append(f"{spec.opt_in_env}=1（オプトイン）")
    return out


def provider_ready(spec: ProviderSpec, env: Mapping[str, str]) -> bool:
    return not missing_settings(spec, env)


def normalize_model_id(model: str) -> str:
    m = (model or "").strip()
    return m[len("models/"):] if m.startswith("models/") else m


def split_ref(ref: str, specs: Mapping[str, ProviderSpec]) -> tuple[str, str]:
    ref = (ref or "").strip()
    head, _, rest = ref.partition("/")
    if head in specs and rest:
        return head, rest
    return "", ref


def is_free_row(spec: ProviderSpec, row: dict[str, Any]) -> bool:
    mid = normalize_model_id(str(row.get("id") or ""))
    if spec.free_kind == "allowlist":
        allowed = {normalize_model_id(x) for x in spec.free_model_ids}
        return mid in allowed
    if spec.free_kind == "pricing":
        if mid.endswith(":free"):
            return True
        pr = row.get("pricing")
        if isinstance(pr, dict):
            try:
                prompt = float(pr.get("prompt") or 0)
                completion = float(pr.get("completion") or 0)
                return prompt == 0.0 and completion == 0.0
            except (TypeError, ValueError):
                return False
        return bool(row.get("free"))
    # credit / hf_credits: API が Free/paid を返さない → 候補は全件（probe で確認）
    return True


def _catalog_url(spec: ProviderSpec) -> str:
    return spec.base_url.rstrip("/") + "/" + spec.models_path.lstrip("/")


async def fetch_catalog(ctx: Ctx, spec: ProviderSpec, ttl_s: float = 600.0) -> tuple[list[dict[str, Any]], str]:
    """一覧を取得（TTL 付きで SQLite にキャッシュ）。未 ready の提供元は空。"""
    if not provider_ready(spec, ctx.env):
        return [], "プロバイダ未設定"
    now = ctx.clock()
    cached = ctx.store.kv_get("catalog", spec.name)
    if cached and isinstance(cached.get("rows"), list) and now - float(cached.get("ts") or 0) < ttl_s:
        return cached["rows"], ""
    url = _catalog_url(spec)
    headers: dict[str, str] = {}
    if spec.key:
        headers["Authorization"] = f"Bearer {spec.key}"
    try:
        status, body = await ctx.http.get_json(url, headers=headers, timeout=ctx.settings.http_timeout_s)
    except Exception as exc:  # noqa: BLE001
        return [], f"{type(exc).__name__}: {exc}"
    if status != 200:
        return [], f"HTTP {status}"
    rows: list[Any] = []
    if isinstance(body, dict):
        if isinstance(body.get("data"), list):
            rows = body["data"]
        elif isinstance(body.get("models"), list):
            rows = body["models"]
    clean = [r for r in rows if isinstance(r, dict) and r.get("id")]
    if clean:
        ctx.store.kv_set("catalog", spec.name, {"ts": now, "rows": clean})
    return clean, ""


async def free_model_refs(ctx: Ctx, *, free_only: bool = True) -> list[str]:
    specs = provider_specs(ctx.env)
    refs: list[str] = []
    seen: set[str] = set()
    for name in provider_order(ctx.env):
        spec = specs.get(name)
        if spec is None:
            continue
        if spec.free_kind == "hf_credits" and spec.opt_in_env and not _on(ctx.env, spec.opt_in_env):
            continue
        if not provider_ready(spec, ctx.env):
            continue
        rows, _err = await fetch_catalog(ctx, spec)
        ids = [normalize_model_id(str(r["id"])) for r in rows if (is_free_row(spec, r) or not free_only)]
        if spec.synthesize_free_ids:
            for mid in spec.free_model_ids:
                if mid not in ids:
                    ids.append(mid)
        for mid in ids:
            ref = f"{name}/{mid}"
            if ref not in seen:
                seen.add(ref)
                refs.append(ref)
    return refs


def diverse_order(refs: list[str]) -> list[str]:
    """プロバイダ巡回（多様性）。入力の品質順を各プロバイダ内で保つ。"""
    buckets: dict[str, list[str]] = {}
    order: list[str] = []
    for ref in refs:
        prov = ref.split("/", 1)[0]
        if prov not in buckets:
            buckets[prov] = []
            order.append(prov)
        buckets[prov].append(ref)
    out: list[str] = []
    idx = 0
    while len(out) < len(refs):
        added = False
        for prov in order:
            b = buckets[prov]
            if idx < len(b):
                out.append(b[idx])
                added = True
        if not added:
            break
        idx += 1
    return out


DEFAULT_MODEL_SCORE = 0.5625  # Beta(1,1) の mean + 0.25·sd

# 「このモデルはもう呼べない」と判断する失敗分類（提供元の一時障害や入力起因の 400 と分けて長期クールダウンにする）。
# 404/410=廃止、422=チャット以外（nvidia の抽出モデル等）。400 はモデル不存在・廃止などの恒久エラーだけを gone として扱う。
DEAD_MODEL_CLASSES = ("gone", "http_422", "http_404", "http_410")


def _matches(ref: str, pattern: str) -> bool:
    p = (pattern or "").strip()
    if not p:
        return False
    return ref == p or fnmatch.fnmatch(ref.lower(), p.lower()) or ref.lower().startswith(p.lower().rstrip("*"))


async def select_models(
    ctx: Ctx,
    size: int = 1,
    *,
    prefer: list[str] | tuple[str, ...] = (),
    exclude: list[str] | tuple[str, ...] = (),
) -> list[str]:
    refs = await free_model_refs(ctx, free_only=True)
    scored = ctx.store.model_scores()
    pool = [r for r in refs if not any(_matches(r, ex) for ex in exclude)]
    # 有効なクールダウン中のモデルは候補から外す（廃止・不適合はここで自動的に落ちる）。
    # 全部クールダウン中なら素通し（選抜が空になって呼べなくなるのを避ける）。
    cooling = ctx.store.active_cooldowns(ctx.clock())
    fresh = [r for r in pool if r not in cooling]
    pool = fresh or pool
    rank = {name: i for i, name in enumerate(provider_order(ctx.env))}

    # 同点は provider_order の順（既定は nous が先頭）。辞書順だと nvidia の廃止モデルが先に来る。
    def _key(ref: str) -> tuple[float, int, str]:
        prov = ref.split("/", 1)[0]
        return (-(scored.get(ref, {}).get("score", DEFAULT_MODEL_SCORE)), rank.get(prov, len(rank)), ref)

    ranked = sorted(pool, key=_key)
    ordered = diverse_order(ranked)
    if prefer:
        front = [r for r in ordered if any(_matches(r, p) for p in prefer)]
        ordered = front + [r for r in ordered if r not in front]
    if size is not None and size > 0:
        return ordered[:size]
    return ordered


async def resolve_models(
    ctx: Ctx,
    args: Mapping[str, Any],
    *,
    default_size: int = 2,
    max_size: int = 8,
    field_name: str = "models",
) -> tuple[list[str], str]:
    """models / size / prefer / exclude 引数を共通処理で解決する。"""
    specs = provider_specs(ctx.env)
    explicit = args.get(field_name) if isinstance(args.get(field_name), list) else None
    models = [str(x).strip() for x in (explicit or []) if str(x).strip()]
    size = as_int(args.get("size"), default_size, 1, max_size)
    prefer = as_str_list(args.get("prefer")) if isinstance(args.get("prefer"), list) else []
    exclude = as_str_list(args.get("exclude")) if isinstance(args.get("exclude"), list) else []
    if models == ["all"]:
        allrefs = await free_model_refs(ctx, free_only=True)
        cap = min(ctx.settings.max_models_per_call, max_size if size <= max_size else max_size)
        return diverse_order(allrefs)[:cap], ""
    if models:
        out: list[str] = []
        for m in models:
            prov, model = split_ref(m, specs)
            out.append(f"{prov}/{model}" if prov else m)
        return out[: ctx.settings.max_models_per_call], ""
    picks = await select_models(ctx, size, prefer=prefer, exclude=exclude)
    if not picks:
        return [], "利用可能な Free モデルがありません（プロバイダのキーと確認フラグを設定するか、models を明示してください）"
    return picks, ""


# ---- エラー分類 ---------------------------------------------------------

_GONE_400_HINTS = (
    "not found",
    "does not exist",
    "not a valid model",
    "unknown model",
    "invalid model id",
    "invalid model name",
    "model_not_found",
    "model_decommissioned",
    "decommissioned",
    "not a chat model",
)


def classify_error(status: int, body: Any, error_text: str = "") -> str:
    blob = error_text or ""
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            for key in ("message", "code", "type"):
                if err.get(key):
                    blob += " " + str(err[key])
        elif err:
            blob += " " + str(err)
        elif body.get("message"):
            blob += " " + str(body["message"])
    low = blob.lower()
    if status == 429 or "rate limit" in low or "too many requests" in low:
        if any(k in low for k in ("quota", "credit", "insufficient", "balance")):
            return "quota"
        return "rate_limited"
    if any(k in low for k in ("quota", "insufficient balance", "insufficient_quota", "credit balance")):
        return "quota"
    if status in (404, 410):
        return "gone"
    if status in (401, 403):
        return "unauthorized"
    if status >= 500:
        return "upstream"
    if status == 400 and "model" in low and any(h in low for h in _GONE_400_HINTS):
        return "gone"
    return f"http_{status}" if status else "error"


def _extract_content(body: Any) -> tuple[str, str, dict[str, int]]:
    if not isinstance(body, dict):
        return "", "", {"in": 0, "out": 0}
    choices = body.get("choices")
    text, finish = "", ""
    if isinstance(choices, list) and choices:
        ch = choices[0] if isinstance(choices[0], dict) else {}
        finish = str(ch.get("finish_reason") or "")
        msg = ch.get("message") if isinstance(ch.get("message"), dict) else {}
        content = msg.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts = []
            for p in content:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    parts.append(p["text"])
            text = "".join(parts)
        if not text and isinstance(ch.get("text"), str):
            text = ch["text"]
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    tokens = {
        "in": int(usage.get("prompt_tokens") or 0) if isinstance(usage.get("prompt_tokens"), (int, float)) else 0,
        "out": int(usage.get("completion_tokens") or 0) if isinstance(usage.get("completion_tokens"), (int, float)) else 0,
    }
    return text, finish, tokens


def _quota_limit(ctx: Ctx, provider: str) -> int:
    raw = ctx.env.get(f"FREEAGENT_QUOTA_RPD_{provider.upper()}")
    if raw:
        return as_int(raw, 0, 0, 100000)
    return ctx.settings.quota_rpd_default


async def call_model(
    ctx: Ctx,
    ref: str,
    prompt: str,
    *,
    system: str = "",
    max_tokens: int = 800,
    temperature: float | None = None,
    kind: str = "ask",
    ignore_cooldown: bool = False,
) -> dict[str, Any]:
    specs = provider_specs(ctx.env)
    provider, model = split_ref(ref, specs)
    if not provider:
        return {"ok": False, "error": f"provider/model の形で指定してください: {ref!r}", "error_class": "bad_ref", "ref": ref}
    spec = specs[provider]
    missing = missing_settings(spec, ctx.env)
    if missing:
        return {"ok": False, "error": f"プロバイダ未設定（{provider}）: {', '.join(missing)}", "error_class": "not_ready",
                "provider": provider, "model": model, "ref": ref}
    now = ctx.clock()
    until = ctx.store.cooldown_until(provider, model)
    if until > now and not ignore_cooldown:
        return {"ok": False, "error": f"クールダウン中（{provider}/{model}・あと {int(until - now)} 秒）",
                "error_class": "cooldown", "provider": provider, "model": model, "ref": ref}
    limit = _quota_limit(ctx, provider)
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    if limit > 0:
        allowed, used = ctx.store.quota_reserve(provider, day, limit)
        if not allowed:
            return {"ok": False, "error": f"RPD 上限 {limit} に達しました（{provider}・本日 {used} 件）",
                    "error_class": "quota", "provider": provider, "model": model, "ref": ref}

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    payload: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": int(max_tokens)}
    if temperature is not None:
        payload["temperature"] = float(temperature)
    headers = {"Authorization": f"Bearer {spec.key}"} if spec.key else {}
    url = spec.base_url.rstrip("/") + spec.chat_path
    scope = current_scope()
    run_id, tool = (scope.run_id, scope.tool) if scope else ("", "")
    trace_card, trace_swarm = (scope.card, scope.swarm) if scope else ("", "")

    import asyncio

    t0 = asyncio.get_running_loop().time()
    status = 0
    body: Any = None
    err_text = ""
    try:
        status, body = await ctx.http.post_json(url, payload, headers=headers, timeout=ctx.settings.http_timeout_s)
    except TimeoutError as exc:
        err_text = str(exc) or "timeout"
        error_class = "timeout"
    except Exception as exc:  # noqa: BLE001
        err_text = f"{type(exc).__name__}: {exc}"
        error_class = "network"
    else:
        error_class = ""
    wall_ms = int((asyncio.get_running_loop().time() - t0) * 1000)

    if not error_class:
        if status == 200:
            text, finish, tokens = _extract_content(body)
            if not text.strip():
                error_class, err_text = "no_output", "空応答（本文が空）"
            else:
                if ctx.settings.trace_enabled:
                    tid = ctx.store.add_trace(run=run_id, tool=tool, kind=kind, provider=provider, model=model,
                                              status="ok", finish_reason=finish, tokens_in=tokens["in"],
                                              tokens_out=tokens["out"], wall_ms=wall_ms,
                                              card=trace_card, swarm=trace_swarm)
                else:
                    tid = 0
                ctx.store.observe(provider, model, kind, True)
                ctx.store.observe(provider, model, "", True)
                if limit > 0:
                    ctx.store.quota_add_tokens(provider, day, tokens["out"])
                return {"ok": True, "ref": ref, "provider": provider, "model": model, "served_by": ref,
                        "text": text, "finish_reason": finish, "tokens": tokens, "wall_ms": wall_ms,
                        "truncated": finish == "length", "trace_id": tid}
        else:
            error_class = classify_error(status, body, err_text)
            err_text = f"HTTP {status}: {truncate(_error_message(body), 300)}"

    # 失敗の記録とクールダウン
    if error_class in ("rate_limited", "quota"):
        ctx.store.set_cooldown(provider, model, now + (60.0 if error_class == "rate_limited" else 300.0), error_class)
    elif error_class in DEAD_MODEL_CLASSES and ctx.settings.dead_model_ttl_s > 0:
        # 廃止・不適合モデルは長期クールダウン → select_models が候補から外す（再起動後も有効）
        ctx.store.set_cooldown(provider, model, now + ctx.settings.dead_model_ttl_s, "dead:" + error_class)
    if error_class not in ("rate_limited", "quota", "timeout", "cooldown", "not_ready"):
        ctx.store.observe(provider, model, kind, False)
        ctx.store.observe(provider, model, "", False)
    if ctx.settings.trace_enabled:
        ctx.store.add_trace(run=run_id, tool=tool, kind=kind, provider=provider, model=model, status="error",
                            error_class=error_class, wall_ms=wall_ms, error=err_text,
                            card=trace_card, swarm=trace_swarm)
    return {"ok": False, "error": err_text or error_class, "error_class": error_class, "provider": provider,
            "model": model, "ref": ref, "wall_ms": wall_ms, "status": status}


def _error_message(body: Any) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or err)
        if err:
            return str(err)
        return str(body.get("message") or body)[:300]
    if body is None:
        return ""
    return str(body)


async def probe_model(ctx: Ctx, ref: str, prompt: str = "Reply with the single word: pong", max_tokens: int = 32) -> dict[str, Any]:
    res = await call_model(ctx, ref, prompt, max_tokens=max_tokens, kind="probe")
    if res.get("ok"):
        return {"ref": ref, "alive": True, "wall_ms": res["wall_ms"], "sample": truncate(res["text"], 60)}
    return {"ref": ref, "alive": False, "wall_ms": res.get("wall_ms", 0), "error": res.get("error", ""),
            "error_class": res.get("error_class", "")}


def providers_summary(ctx: Ctx) -> list[dict[str, Any]]:
    specs = provider_specs(ctx.env)
    out = []
    for name in provider_order(ctx.env):
        spec = specs.get(name)
        if not spec:
            continue
        miss = missing_settings(spec, ctx.env)
        out.append({"name": name, "ready": not miss, "missing_settings": miss, "free_kind": spec.free_kind,
                    "free_ids_known": len(spec.free_model_ids), "note": spec.note})
    return out
