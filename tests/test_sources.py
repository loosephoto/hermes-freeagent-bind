"""sources: 宣言的レジストリ・既定 6 ソース・引用の形・未知ソース・期限切れ。"""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

import freeagent.sources as S
from freeagent.source_spec import SourceSpec, throttle
from freeagent.sources import DEFAULT_SOURCES, SOURCES, knowledge_lookup
from tests.helpers import cleanup, make_ctx

ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <title>Attention Is All You Need</title>
    <summary>We propose a new simple network architecture.</summary>
    <published>2017-06-12T17:57:34Z</published>
  </entry>
</feed>"""

ROUTES = [
    ("GET", "wikipedia.org", 200, {"query": {"search": [
        {"title": "Transformer (deep learning)", "snippet": "<span>Transformer</span> model", "pageid": 1}]}}),
    ("GET", "wikidata.org", 200, {"search": [
        {"id": "Q1", "label": "Transformer", "description": "deep learning architecture"}]}),
    ("GET", "export.arxiv.org", 200, ATOM),
    ("GET", "api.crossref.org", 200, {"message": {"items": [
        {"title": ["Attention Is All You Need"], "DOI": "10.1/abc", "issued": {"date-parts": [[2017]]},
         "container-title": ["NeurIPS"]}]}}),
    ("GET", "api.openalex.org", 200, {"results": [
        {"display_name": "Attention", "doi": "https://doi.org/10.1/abc", "publication_year": 2017,
         "abstract_inverted_index": {"hello": [0], "world": [1]}}]}),
    ("GET", "api.github.com/search/repositories", 200, {"items": [
        {"full_name": "a/b", "html_url": "https://github.com/a/b", "description": "desc",
         "stargazers_count": 10}]}),
]


class SourcesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.ctx, self.store, self.http, self.tmp = make_ctx(routes=ROUTES)
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        S._NEXT_ALLOWED.clear()

    async def test_registry_has_default_six(self) -> None:
        self.assertEqual(tuple(SOURCES)[: len(DEFAULT_SOURCES)], DEFAULT_SOURCES)
        self.assertEqual(len(SOURCES), 30)

    async def test_lookup_all_sources_citation_shape(self) -> None:
        data = await knowledge_lookup(self.ctx, "transformer", limit=1)
        self.assertEqual(data["sources"], list(DEFAULT_SOURCES))
        self.assertEqual(data["sources_unknown"], [])
        self.assertEqual(data["citation_count"], 6)
        for c in data["citations"]:
            self.assertIn(c["source"], SOURCES)
            self.assertTrue(c["title"])
            self.assertTrue(c["url"].startswith("http"))
            self.assertIsInstance(c["summary"], str)
        self.assertIn("Transformer", data["results"]["wikipedia"]["items"][0]["title"])
        self.assertIn("Attention", data["results"]["arxiv"]["items"][0]["title"])
        self.assertEqual(data["results"]["github"]["items"][0]["title"], "a/b")
        self.assertEqual(data["timed_out"], [])

    async def test_unknown_source_is_reported_not_dropped(self) -> None:
        data = await knowledge_lookup(self.ctx, "x", sources=["wikipedia", "nope"])
        self.assertEqual(data["sources_unknown"], ["nope"])
        self.assertEqual(list(data["results"]), ["wikipedia"])

    async def test_source_http_error(self) -> None:
        self.http.routes = [("GET", "wikipedia.org", 500, {"error": "boom"})]
        data = await knowledge_lookup(self.ctx, "x", sources=["wikipedia"])
        self.assertIn("HTTP 500", data["errors"]["wikipedia"])
        self.assertEqual(data["results"]["wikipedia"]["items"], [])

    async def test_empty_result_marks_error_and_metadata_only(self) -> None:
        self.http.routes = [("GET", "wikipedia.org", 200, {"query": {"search": []}})]
        data = await knowledge_lookup(self.ctx, "x", sources=["wikipedia"])
        self.assertEqual(data["errors"]["wikipedia"], "該当なし")
        self.assertEqual(data["citations"], [])

    async def test_malformed_arxiv_is_parse_error(self) -> None:
        self.http.routes = [("GET", "export.arxiv.org", 200, "<not-xml")]
        data = await knowledge_lookup(self.ctx, "x", sources=["arxiv"])
        self.assertIn("応答解析失敗", data["errors"]["arxiv"])

    async def test_deadline_drops_slow_sources(self) -> None:
        ctx2, store2, http2, tmp2 = make_ctx(routes=ROUTES, env_extra={"FREEAGENT_KB_DEADLINE": "0.05"}, delay=0.3)
        self.addCleanup(lambda: (store2.close(), cleanup(tmp2)))
        S._NEXT_ALLOWED.clear()
        data = await knowledge_lookup(ctx2, "x", sources=["wikipedia", "github"])
        self.assertEqual(sorted(data["timed_out"]), ["github", "wikipedia"])
        self.assertEqual(data["citations"], [])

    async def test_lang_flows_into_url(self) -> None:
        self.http.routes = [("GET", "ja.wikipedia.org", 200, {"query": {"search": [
            {"title": "強化学習", "snippet": "s", "pageid": 2}]}})]
        data = await knowledge_lookup(self.ctx, "強化学習", sources=["wikipedia"], lang="ja")
        self.assertEqual(data["citation_count"], 1)
        self.assertTrue(any("ja.wikipedia.org" in c["url"] for c in self.http.calls))

    async def test_throttle_serializes_same_key_and_allows_different_keys(self) -> None:
        loop = asyncio.get_running_loop()
        spec_a = SourceSpec("throttle_a", interval_s=0.08)
        spec_b = SourceSpec("throttle_b", interval_s=0.25)

        t0 = loop.time()

        async def hit(sp: SourceSpec) -> float:
            await throttle(self.ctx, sp)
            return loop.time() - t0

        times = sorted(await asyncio.gather(hit(spec_a), hit(spec_a), hit(spec_a)))
        self.assertGreaterEqual(times[1] - times[0], 0.06)
        self.assertGreaterEqual(times[2] - times[1], 0.06)
        self.assertGreaterEqual(times[2] - times[0], 0.14)

        # 別キーは待機中のキーにブロックされず並行に通過する
        spec_slow = SourceSpec("throttle_slow", interval_s=0.25)
        await throttle(self.ctx, spec_slow)
        slow_task = asyncio.create_task(throttle(self.ctx, spec_slow))
        await asyncio.sleep(0.01)
        tb0 = loop.time()
        await throttle(self.ctx, spec_b)
        self.assertLess(loop.time() - tb0, 0.1)
        await slow_task

    async def test_throttle_respects_long_interval_and_rechecks_remaining(self) -> None:
        spec = SourceSpec("throttle_long", interval_s=60.1)
        await throttle(self.ctx, spec)
        with patch("asyncio.sleep") as mock_sleep:
            await throttle(self.ctx, spec)
            self.assertEqual(mock_sleep.await_count, 1)
            assert mock_sleep.await_args is not None
            self.assertGreater(mock_sleep.await_args.args[0], 59.0)

        # sleep が途中で戻った場合は残り時間を再確認して追加待機する
        S._NEXT_ALLOWED.clear()
        now = [1000.0]
        waits: list[float] = []

        class _FakeLoop:
            def time(self) -> float:
                return now[0]

        async def fake_sleep(sec: float) -> None:
            waits.append(sec)
            # 1 回目は 30 秒だけ進めて早起きを模擬、2 回目以降は要求どおり進める
            now[0] += 30.0 if len(waits) == 1 and sec > 30.0 else sec

        fake_loop = _FakeLoop()
        with patch("asyncio.get_running_loop", return_value=fake_loop), patch("asyncio.sleep", side_effect=fake_sleep):
            await throttle(self.ctx, spec)
            t_start = now[0]
            await throttle(self.ctx, spec)
            self.assertEqual(len(waits), 2)
            self.assertAlmostEqual(waits[0], 60.1, places=3)
            self.assertAlmostEqual(waits[1], 30.1, places=3)
            self.assertAlmostEqual(now[0] - t_start, 60.1, places=6)

    async def test_throttle_cancel_while_waiting_releases_lock(self) -> None:
        spec = SourceSpec("throttle_cancel", interval_s=0.1)
        await throttle(self.ctx, spec)
        waiter = asyncio.create_task(throttle(self.ctx, spec))
        await asyncio.sleep(0.01)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        # キャンセルされた待機者がロックを握りっぱなしにしないこと
        await asyncio.wait_for(throttle(self.ctx, spec), timeout=0.5)


if __name__ == "__main__":
    unittest.main()
