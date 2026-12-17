"""providers: レジストリ・カタログキャッシュ・選抜・呼び出し・分類・クールダウン・クォータ。"""
from __future__ import annotations

import time
import unittest

from freeagent.providers import (
    call_model, fetch_catalog, free_model_refs, is_free_row, missing_settings, probe_model, provider_ready,
    provider_specs, select_models,
)
from tests.helpers import CATALOG, cleanup, make_ctx, openai_ok


class ProvidersTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx()
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        self.specs = provider_specs(self.ctx.env)

    async def test_readiness(self) -> None:
        self.assertTrue(provider_ready(self.specs["nous"], self.ctx.env))
        self.assertFalse(provider_ready(self.specs["openrouter"], self.ctx.env))
        miss = missing_settings(self.specs["groq"], self.ctx.env)
        self.assertTrue(any("GROQ_API_KEY" in m for m in miss))
        self.assertTrue(any("FREEAGENT_GROQ_FREE_TIER" in m for m in miss))
        env2 = dict(self.ctx.env, GROQ_API_KEY="k", FREEAGENT_GROQ_FREE_TIER="1")
        self.assertEqual(missing_settings(self.specs["groq"], env2), [])
        # キーだけ入っていても確認フラグが無ければ未 ready
        env3 = dict(self.ctx.env, GROQ_API_KEY="k")
        self.assertEqual(len(missing_settings(self.specs["groq"], env3)), 1)

    async def test_free_row_rules(self) -> None:
        spec = self.specs["groq"]
        self.assertTrue(is_free_row(spec, {"id": "openai/gpt-oss-120b"}))
        self.assertFalse(is_free_row(spec, {"id": "paid/model"}))
        nous = self.specs["nous"]
        self.assertTrue(is_free_row(nous, {"id": "a:free", "pricing": {"prompt": "0", "completion": "0"}}))
        self.assertTrue(is_free_row(nous, {"id": "a", "pricing": {"prompt": "0", "completion": "0"}}))
        self.assertFalse(is_free_row(nous, {"id": "a", "pricing": {"prompt": "1", "completion": "2"}}))

    async def test_catalog_is_cached_in_sqlite(self) -> None:
        spec = self.specs["nous"]
        rows, err = await fetch_catalog(self.ctx, spec)
        self.assertEqual(err, "")
        self.assertEqual(len(rows), 3)
        rows2, err2 = await fetch_catalog(self.ctx, spec)
        self.assertEqual(len(rows2), 3)
        self.assertEqual(err2, "")
        self.assertEqual(len([c for c in self.http.calls if c["method"] == "GET" and c["url"].endswith("/models")]), 1)

    async def test_free_model_refs_filters_paid(self) -> None:
        refs = await free_model_refs(self.ctx)
        self.assertEqual(refs, ["nous/m1:free", "nous/m2:free"])

    async def test_select_exclude_prefer(self) -> None:
        picks = await select_models(self.ctx, 2)
        self.assertEqual(picks, ["nous/m1:free", "nous/m2:free"])
        picks = await select_models(self.ctx, 2, exclude=["nous/m2*"])
        self.assertEqual(picks, ["nous/m1:free"])
        picks = await select_models(self.ctx, 2, prefer=["nous/m2:free"])
        self.assertEqual(picks[0], "nous/m2:free")

    async def test_select_prefers_higher_score(self) -> None:
        for _ in range(3):
            self.store.observe("nous", "m2:free", "ask", True)
        picks = await select_models(self.ctx, 1)
        self.assertEqual(picks, ["nous/m2:free"])

    async def test_select_tie_breaks_by_provider_order(self) -> None:
        routes = [("GET", "openrouter.ai", 200, {"data": [
                      {"id": "vendor/alpha:free", "pricing": {"prompt": "0", "completion": "0"}}]}),
                  ("GET", "/models", 200, CATALOG)]
        ctx, store, http, tmp = make_ctx(routes=routes, env_extra={"OPENROUTER_API_KEY": "k"})
        self.addCleanup(lambda: (store.close(), cleanup(tmp)))
        # 既定順 (nous → openrouter): 同点でも nous が先
        self.assertEqual((await select_models(ctx, 2))[0], "nous/m1:free")
        # 順序を逆にすると openrouter が先（辞書順なら nous が先のままなので、順序が効いている証拠）
        ctx.env["FREEAGENT_PROVIDER_ORDER"] = "openrouter,nous"
        picks = await select_models(ctx, 2)
        self.assertEqual(picks[0], "openrouter/vendor/alpha:free")

    async def test_nous_reads_proxy_token_file_when_localappdata_present(self) -> None:
        import tempfile
        from pathlib import Path
        tmpdir = tempfile.mkdtemp(prefix="fa2-tok-")
        hermes = Path(tmpdir) / "hermes"
        hermes.mkdir()
        (hermes / "proxy_token").write_text("tok-123\n", encoding="utf-8")
        env = {"LOCALAPPDATA": tmpdir}
        spec = provider_specs(env)["nous"]
        self.assertEqual(spec.key, "tok-123")
        # env に LOCALAPPDATA が無ければ読まず、ダミーのまま（テストの隔離を保つ）
        self.assertEqual(provider_specs({})["nous"].key, "proxy-attaches-real-credentials")
        # 明示指定が最優先
        env2 = {"LOCALAPPDATA": tmpdir, "FREEAGENT_API_KEY": "explicit"}
        self.assertEqual(provider_specs(env2)["nous"].key, "explicit")
        cleanup(tmpdir)

    async def test_call_model_success_records_trace_and_observation(self) -> None:
        res = await call_model(self.ctx, "nous/m1:free", "hello", system="sys", max_tokens=123)
        self.assertTrue(res["ok"])
        self.assertEqual(res["text"], "pong")
        self.assertEqual(res["served_by"], "nous/m1:free")
        self.assertEqual(res["tokens"], {"in": 10, "out": 5})
        call = self.http.chat_calls()[0]
        self.assertEqual(call["url"], "http://127.0.0.1:8645/v1/chat/completions")
        self.assertEqual(call["payload"]["model"], "m1:free")
        self.assertEqual(call["payload"]["max_tokens"], 123)
        self.assertEqual([m["role"] for m in call["payload"]["messages"]], ["system", "user"])
        self.assertEqual(call["headers"]["Authorization"], "Bearer proxy-attaches-real-credentials")
        self.assertEqual(self.store.stats_for("nous", "m1:free")["ok"], 2)  # kind と "" の 2 行
        tr = self.store.traces_since(0)
        self.assertEqual(len(tr), 1)
        self.assertEqual((tr[0]["status"], tr[0]["kind"], tr[0]["finish_reason"]), ("ok", "ask", "stop"))

    async def test_call_model_429_sets_cooldown_and_blocks_second_call(self) -> None:
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 429, {"error": {"message": "rate limited"}})]
        res = await call_model(self.ctx, "nous/m1:free", "hi")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_class"], "rate_limited")
        self.assertGreater(self.store.cooldown_until("nous", "m1:free"), time.time())
        self.assertEqual(self.store.stats_for("nous", "m1:free")["fail"], 0)  # 提供元の都合は記録しない
        n_before = len(self.http.chat_calls())
        res2 = await call_model(self.ctx, "nous/m1:free", "hi")
        self.assertEqual(res2["error_class"], "cooldown")
        self.assertEqual(len(self.http.chat_calls()), n_before)

    async def test_call_model_404_records_failure(self) -> None:
        self.http.routes = [("POST", "/chat/completions", 404, {"error": {"message": "model not found"}})]
        res = await call_model(self.ctx, "nous/m1:free", "hi")
        self.assertEqual(res["error_class"], "gone")
        self.assertEqual(self.store.stats_for("nous", "m1:free")["fail"], 2)

    async def test_call_model_empty_content_is_no_output(self) -> None:
        self.http.routes = [("POST", "/chat/completions", 200, openai_ok("   "))]
        res = await call_model(self.ctx, "nous/m1:free", "hi")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_class"], "no_output")

    async def test_call_model_not_ready_and_bad_ref(self) -> None:
        res = await call_model(self.ctx, "groq/whatever", "hi")
        self.assertEqual(res["error_class"], "not_ready")
        self.assertIn("GROQ_API_KEY", res["error"])
        bad = await call_model(self.ctx, "no-slash-ref", "hi")
        self.assertEqual(bad["error_class"], "bad_ref")

    async def test_quota_rpd_blocks_second_call(self) -> None:
        self.ctx.env["FREEAGENT_QUOTA_RPD_NOUS"] = "1"
        r1 = await call_model(self.ctx, "nous/m1:free", "a")
        self.assertTrue(r1["ok"])
        r2 = await call_model(self.ctx, "nous/m2:free", "b")
        self.assertEqual(r2["error_class"], "quota")
        self.assertEqual(len(self.http.chat_calls()), 1)

    async def test_probe_model(self) -> None:
        p = await probe_model(self.ctx, "nous/m1:free")
        self.assertTrue(p["alive"])
        self.assertEqual(p["sample"], "pong")

    async def test_select_skips_cooling_model_and_returns_after_expiry(self) -> None:
        now = time.time()
        self.store.set_cooldown("nous", "m1:free", now + 600, "dead:gone")
        self.assertEqual(await select_models(self.ctx, 2), ["nous/m2:free"])
        self.store.set_cooldown("nous", "m1:free", now - 1, "expired")
        self.assertEqual(await select_models(self.ctx, 2), ["nous/m1:free", "nous/m2:free"])

    async def test_select_falls_back_when_all_cooling(self) -> None:
        now = time.time()
        for m in ("m1:free", "m2:free"):
            self.store.set_cooldown("nous", m, now + 600, "rate_limited")
        # 全滅時は素通し（選抜が空にならない）
        self.assertEqual(await select_models(self.ctx, 2), ["nous/m1:free", "nous/m2:free"])

    async def test_call_model_gone_sets_dead_cooldown_and_select_avoids_it(self) -> None:
        self.http.routes = [("GET", "/models", 200, CATALOG),
                            ("POST", "/chat/completions", 404, {"error": {"message": "model not found"}})]
        res = await call_model(self.ctx, "nous/m1:free", "hi")
        self.assertEqual(res["error_class"], "gone")
        until = self.store.cooldown_until("nous", "m1:free")
        self.assertGreater(until, time.time() + 3600)
        self.assertEqual(self.store.active_cooldowns()["nous/m1:free"]["reason"], "dead:gone")
        self.assertEqual(await select_models(self.ctx, 2), ["nous/m2:free"])
        n = len(self.http.chat_calls())
        res2 = await call_model(self.ctx, "nous/m1:free", "hi")
        self.assertEqual(res2["error_class"], "cooldown")
        self.assertEqual(len(self.http.chat_calls()), n)

    async def test_call_model_422_sets_dead_cooldown(self) -> None:
        self.http.routes = [("POST", "/chat/completions", 422, {"error": {"message": "invalid request"}})]
        res = await call_model(self.ctx, "nous/m1:free", "hi")
        self.assertEqual(res["error_class"], "http_422")
        self.assertGreater(self.store.cooldown_until("nous", "m1:free"), time.time() + 3600)

    async def test_dead_model_cooldown_can_be_disabled(self) -> None:
        ctx, store, http, tmp = make_ctx(env_extra={"FREEAGENT_DEAD_MODEL_TTL": "0"})
        self.addCleanup(lambda: (store.close(), cleanup(tmp)))
        http.routes = [("POST", "/chat/completions", 404, {"error": {"message": "model not found"}})]
        res = await call_model(ctx, "nous/m1:free", "hi")
        self.assertEqual(res["error_class"], "gone")
        self.assertEqual(store.cooldown_until("nous", "m1:free"), 0.0)


if __name__ == "__main__":
    unittest.main()
