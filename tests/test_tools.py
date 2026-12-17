"""ツール群: ask / panel / map / fanout / grounded / models / diagnose / 合流。"""
from __future__ import annotations

import time
import unittest

from freeagent import sources as S
from freeagent.core.ctx import CallScope, use_scope
from freeagent.core.runner import Coalescer
from freeagent.tools.ask import tool_ask, tool_fanout, tool_map, tool_panel
from freeagent.tools.knowledge import tool_grounded, tool_lookup
from freeagent.tools.models import tool_diagnose, tool_models
from tests.helpers import CATALOG, FakeHttp, cleanup, make_ctx, openai_ok


def _echo_chat(text_map: dict[str, str] | None = None) -> tuple:
    def body(payload):
        model = payload.get("model", "")
        text = (text_map or {}).get(model, "pong")
        return openai_ok(text, model=model)
    return ("POST", "/chat/completions", 200, body)


ROUTES_BASE = [("GET", "/models", 200, CATALOG), _echo_chat()]


class ToolsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx(routes=list(ROUTES_BASE))
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        S._NEXT_ALLOWED.clear()

    # -- ask ------------------------------------------------------------
    async def test_ask_explicit_model(self) -> None:
        r = await tool_ask({"prompt": "say hi", "model": "nous/m1:free"}, self.ctx)
        self.assertEqual(r["answer"], "pong")
        self.assertEqual(r["model"], "nous/m1:free")
        self.assertEqual(r["tokens"], {"in": 10, "out": 5})
        self.assertFalse(r["error"] if "error" in r else False)

    async def test_ask_selects_model_when_omitted(self) -> None:
        r = await tool_ask({"prompt": "hi"}, self.ctx)
        self.assertIn("answer", r)
        self.assertEqual(r["requested"], "nous/m1:free")

    async def test_ask_requires_prompt(self) -> None:
        r = await tool_ask({}, self.ctx)
        self.assertIn("prompt", r["error"])

    # -- panel ----------------------------------------------------------
    async def test_panel_answers_agreement(self) -> None:
        self.http.routes = [("GET", "/models", 200, CATALOG), _echo_chat({"m1:free": "42", "m2:free": "42"})]
        r = await tool_panel({"question": "answer?", "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        self.assertEqual(len(r["answers"]), 2)
        self.assertEqual(r["participants"]["answered"], 2)
        self.assertEqual(r["agreement"]["method"], "exact")
        self.assertEqual(r["agreement"]["score"], 1.0)
        self.assertEqual(r["coalesced_calls"], 0)

    async def test_panel_reports_dropped(self) -> None:
        def body(payload):
            if payload.get("model") == "m2:free":
                return {"choices": []}
            return openai_ok("42", model=payload.get("model", ""))
        self.http.routes = [("GET", "/models", 200, CATALOG), ("POST", "/chat/completions", 200, body)]
        r = await tool_panel({"question": "q", "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        self.assertEqual(r["participants"]["answered"], 1)
        self.assertEqual(len(r["participants"]["dropped"]), 1)
        self.assertTrue(r["answers"][1]["error"])

    async def test_panel_refine_adds_call(self) -> None:
        self.http.routes = [("GET", "/models", 200, CATALOG), _echo_chat()]
        r = await tool_panel({"question": "q", "models": ["nous/m1:free"], "refine": True,
                              "refine_model": "nous/m2:free"}, self.ctx)
        self.assertIsNotNone(r["refined"])
        self.assertEqual(r["refined"]["model"], "nous/m2:free")
        self.assertEqual(r["refined"]["text"], "pong")
        self.assertEqual(len(self.http.chat_calls()), 2)

    # -- map ------------------------------------------------------------
    async def test_map_caps_items_and_reports_dropped(self) -> None:
        r = await tool_map({"items": [f"i{i}" for i in range(70)], "instruction": "do", "model": "nous/m1:free"},
                           self.ctx)
        self.assertEqual(r["items_total"], 70)
        self.assertEqual(r["items_run"], 64)
        self.assertEqual(r["items_dropped"], 6)
        self.assertEqual(len(r["results"]), 64)
        self.assertEqual(len(self.http.chat_calls()), 64)

    async def test_map_reduce(self) -> None:
        r = await tool_map({"items": ["a", "b"], "instruction": "do", "model": "nous/m1:free",
                            "reduce": True, "reduce_model": "nous/m2:free"}, self.ctx)
        self.assertEqual(r["reduced"]["model"], "nous/m2:free")
        self.assertTrue(r["reduced"]["text"])
        self.assertEqual(len(self.http.chat_calls()), 3)

    async def test_map_coalesces_identical_items(self) -> None:
        self.http.delay = 0.02  # 実 HTTP のように await で手を離す
        scope = CallScope(run_id="r1", tool="freeagent_map", extra={"coalescer": Coalescer()})
        with use_scope(scope):
            r = await tool_map({"items": ["x", "x"], "instruction": "do", "model": "nous/m1:free"}, self.ctx)
        self.assertEqual(len(r["results"]), 2)
        self.assertEqual(len(self.http.chat_calls()), 1)
        self.assertEqual(r["coalesced_calls"], 1)
        self.assertEqual([x["output"] for x in r["results"]], ["pong", "pong"])

    # -- fanout ---------------------------------------------------------
    async def test_fanout_prompts_times_models(self) -> None:
        r = await tool_fanout({"prompts": ["a", "b"], "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        self.assertEqual(len(r["results"]), 4)
        self.assertEqual(r["prompts_dropped"], 0)
        self.assertGreater(r["wall_s"], 0)
        self.assertEqual(r["speedup"] is not None, True)

    async def test_fanout_caps_prompts(self) -> None:
        r = await tool_fanout({"prompts": [f"p{i}" for i in range(20)], "models": ["nous/m1:free"]}, self.ctx)
        self.assertEqual(r["prompts"], 16)
        self.assertEqual(r["prompts_dropped"], 4)

    async def test_fanout_max_calls_error(self) -> None:
        r = await tool_fanout({"prompts": [f"p{i}" for i in range(16)],
                               "models": ["nous/m1:free", "nous/m2:free", "nous/m3-paid"]}, self.ctx)
        self.assertIn("上限", r["error"])

    # -- lookup / grounded ------------------------------------------------
    async def test_lookup_tool(self) -> None:
        self.http.routes = [("GET", "wikipedia.org", 200, {"query": {"search": [
            {"title": "T", "snippet": "s", "pageid": 1}]}})]
        r = await tool_lookup({"query": "投資信託", "sources": ["wikipedia"]}, self.ctx)
        self.assertEqual(r["citation_count"], 1)
        self.assertEqual(r["sources"], ["wikipedia"])
        r2 = await tool_lookup({"sources": ["wikipedia"]}, self.ctx)
        self.assertIn("query", r2["error"])

    async def test_grounded_composes_evidence_and_answers(self) -> None:
        self.http.routes = [
            ("GET", "wikipedia.org", 200, {"query": {"search": [
                {"title": "Transformer", "snippet": "deep learning model", "pageid": 1}]}}),
            _echo_chat({"m1:free": "回答です [1]", "m2:free": "回答です [1]"}),
            ("GET", "/models", 200, CATALOG),
        ]
        r = await tool_grounded({"question": "Transformer とは?",
                                 "sources": ["wikipedia"],
                                 "models": ["nous/m1:free", "nous/m2:free"]}, self.ctx)
        self.assertEqual(r["evidence"]["citation_count"], 1)
        self.assertEqual(len(r["answers"]), 2)
        self.assertEqual(r["answer"], "回答です [1]")
        prompt = self.http.chat_calls()[0]["payload"]["messages"][-1]["content"]
        self.assertIn("根拠", prompt)
        self.assertIn("http", prompt)

    # -- models ---------------------------------------------------------
    async def test_models_shape_and_filters(self) -> None:
        r = await tool_models({}, self.ctx)
        for key in ("providers", "models", "free_models", "total", "returned"):
            self.assertIn(key, r)
        self.assertEqual(r["total"], 3)
        self.assertEqual(len(r["free_models"]), 2)
        # query フィルタ
        r2 = await tool_models({"query": "m2"}, self.ctx)
        self.assertEqual([m["ref"] for m in r2["models"]], ["nous/m2:free"])
        # free_only
        r3 = await tool_models({"free_only": True}, self.ctx)
        self.assertEqual(len(r3["models"]), 2)
        # 未知の provider
        r4 = await tool_models({"provider": "nope"}, self.ctx)
        self.assertIn("未知の provider", r4["error"])

    async def test_models_probe_filters_dead(self) -> None:
        def body(payload):
            if payload.get("model") == "m2:free":
                return {"choices": []}
            return openai_ok("pong", model=payload.get("model", ""))
        self.http.routes = [("GET", "/models", 200, CATALOG), ("POST", "/chat/completions", 200, body)]
        r = await tool_models({"probe": True, "probe_limit": 3}, self.ctx)
        self.assertEqual([m["ref"] for m in r["models"]], ["nous/m1:free", "nous/m3-paid"])
        self.assertEqual(sum(1 for p in r["probe"] if p["alive"]), 2)

    # -- diagnose -------------------------------------------------------
    async def test_diagnose_aggregates_and_advises(self) -> None:
        now = time.time()
        for _ in range(5):
            self.store.add_trace(kind="ask", provider="nous", model="m1:free", status="ok", wall_ms=100, ts=now)
        for _ in range(3):
            self.store.add_trace(kind="ask", provider="nous", model="m1:free", status="error",
                                 error_class="no_output", wall_ms=50, error="空応答", ts=now)
        r = await tool_diagnose({}, self.ctx)
        self.assertEqual(r["total"], 8)
        self.assertEqual(r["errors"], 3)
        self.assertEqual(r["by_error_class"], {"no_output": 3})
        self.assertEqual(r["advice"]["kind"], "no_output")
        self.assertEqual(r["latency_ms"]["p50"], 100.0)
        self.assertEqual(len(r["recent_failures"]), 3)
        r2 = await tool_diagnose({"kind": "panel"}, self.ctx)
        self.assertEqual(r2["total"], 0)
        self.assertEqual(r2["advice"]["kind"], "no_data")


if __name__ == "__main__":
    unittest.main()
