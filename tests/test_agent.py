"""freeagent_agent: lookup を自分で呼ぶループ・引用の照合・打ち切り。"""
from __future__ import annotations

import json
import unittest

from freeagent.tools.agent import cited_numbers, parse_agent_reply, tool_agent
from tests.helpers import CATALOG, cleanup, make_ctx, openai_ok

WIKI = ("GET", "wikipedia.org", 200, {"query": {"search": [
    {"title": "Transformer", "snippet": "deep learning model", "pageid": 1}]}})


class ParseTest(unittest.TestCase):
    def test_parse_code_fence_and_plain(self) -> None:
        self.assertEqual(parse_agent_reply('```json\n{"answer": "x"}\n```'), {"answer": "x"})
        self.assertEqual(parse_agent_reply('前置き {"tool": "lookup", "query": "q"} 後置'),
                         {"tool": "lookup", "query": "q"})
        self.assertEqual(parse_agent_reply("ただの文章"), {})

    def test_cited_numbers(self) -> None:
        cited, bad = cited_numbers("答えは [1] と [3] です [9]", injected={1, 2}, total=2)
        self.assertEqual(cited, [1])
        self.assertEqual(bad, [3, 9])


class AgentTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.body = None
        routes = [("GET", "/models", 200, CATALOG), WIKI,
                  ("POST", "/chat/completions", 200,
                   lambda payload: openai_ok(self.body(payload), model=payload.get("model", "")))]
        self.ctx, self.store, self.http, self.tmp = make_ctx(routes=routes)
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))

    async def test_agent_calls_lookup_and_cites(self) -> None:
        calls = {"n": 0}

        def body(payload):
            calls["n"] += 1
            user = payload["messages"][-1]["content"]
            if "ツール結果" in user:
                return json.dumps({"answer": "Transformer は深層学習のモデルです [1]"})
            return json.dumps({"tool": "lookup", "query": "transformer", "sources": ["wikipedia"]})
        self.body = body
        r = await tool_agent({"task": "Transformer を調べて", "models": ["nous/m1:free"], "max_steps": 3}, self.ctx)
        self.assertEqual(r["answered"], 1)
        self.assertEqual(r["tool_calls"], 1)
        self.assertEqual(r["citation_count"], 1)
        self.assertEqual(r["answers_with_citations"], 1)
        a = r["agents"][0]
        self.assertEqual(a["cited"], [1])
        self.assertEqual(a["unsupported_citations"], [])
        self.assertIn("[1]", a["answer"])
        self.assertEqual(calls["n"], 2)
        self.assertEqual(r["unsupported_citations"], [])

    async def test_unsupported_citation_is_reported(self) -> None:
        def body(payload):
            user = payload["messages"][-1]["content"]
            if "ツール結果" in user:
                return json.dumps({"answer": "根拠は [2] です"})
            return json.dumps({"tool": "lookup", "query": "transformer", "sources": ["wikipedia"]})
        self.body = body
        r = await tool_agent({"task": "調べて", "models": ["nous/m1:free"], "max_steps": 2}, self.ctx)
        a = r["agents"][0]
        self.assertEqual(a["cited"], [])
        self.assertFalse(a["cited_ok"])
        self.assertEqual(a["unsupported_citations"], [2])
        self.assertEqual(r["unsupported_citations"], [2])
        self.assertEqual(r["answers_with_citations"], 0)

    async def test_final_step_tool_request_is_exhausted(self) -> None:
        def body(payload):
            return json.dumps({"tool": "lookup", "query": "transformer", "sources": ["wikipedia"]})
        self.body = body
        r = await tool_agent({"task": "調べて", "models": ["nous/m1:free"], "max_steps": 1}, self.ctx)
        a = r["agents"][0]
        self.assertTrue(a["steps_exhausted"])
        self.assertEqual(a["answer"], "")
        self.assertEqual(r["tool_calls"], 0)
        self.assertEqual(r["answered"], 1)  # error ではないが回答なし

    async def test_plain_text_answer_is_accepted(self) -> None:
        self.body = lambda payload: "これが最終回答です。"
        r = await tool_agent({"task": "答えて", "models": ["nous/m1:free"], "max_steps": 2}, self.ctx)
        a = r["agents"][0]
        self.assertEqual(a["answer"], "これが最終回答です。")
        self.assertEqual(r["tool_calls"], 0)

    async def test_unknown_tool_is_fed_back(self) -> None:
        calls = {"n": 0}

        def body(payload):
            calls["n"] += 1
            user = payload["messages"][-1]["content"]
            if "未知のツール" in user:
                return json.dumps({"answer": "終わります"})
            return json.dumps({"tool": "browse", "url": "x"})
        self.body = body
        r = await tool_agent({"task": "調べて", "models": ["nous/m1:free"], "max_steps": 3}, self.ctx)
        a = r["agents"][0]
        self.assertEqual(a["answer"], "終わります")
        self.assertEqual(a["trace"][0]["error"], "unknown_tool")
        self.assertEqual(calls["n"], 2)

    async def test_task_required(self) -> None:
        r = await tool_agent({}, self.ctx)
        self.assertIn("task", r["error"])


if __name__ == "__main__":
    unittest.main()
