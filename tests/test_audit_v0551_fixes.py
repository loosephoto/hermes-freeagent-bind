"""v0.55.1 監査修正の回帰テスト（オフライン・依存ゼロ）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tmpstate import isolated_state  # noqa: E402  # type: ignore[import-not-found]

isolated_state("fa-v0551-")

from freeagent_bind import grading as G  # noqa: E402
from freeagent_bind import jsonutil as J  # noqa: E402
from freeagent_bind import server as S  # noqa: E402
from freeagent_bind import tools_core as TC  # noqa: E402


class TestStep2Fixes(unittest.TestCase):
    def setUp(self):
        S._KB_CACHE.clear()

    def test_wikipedia_preserves_plain_text_angles_and_script_word(self):
        body = "In C++, std::vector<int> stores ints.\nThe <script> tag embeds JS. It executes in browsers."
        page = {"query": {"pages": {"1": {"title": "CppAndHtml", "index": 1, "extract": body}}}}
        with mock.patch.object(S, "kb_json", return_value=(page, "")):
            got = S.kb_wikipedia("CppAndHtml", limit=1)
        summary = got["items"][0]["summary"]
        self.assertIn("std::vector<int>", summary)
        self.assertIn("The <script> tag embeds JS. It executes in browsers.", summary)

    def test_wikipedia_exact_hit_rescues_search_failure_and_skips_pipe(self):
        exact = {"query": {"pages": {"9": {"title": "ExactPage", "index": 1, "extract": "Useful summary"}}}}

        def fake(url, **kwargs):
            if "titles=" in url:
                return exact, ""
            return None, "HTTP 500: search failed"

        with mock.patch.object(S, "kb_json", side_effect=fake):
            got = S.kb_wikipedia("ExactPage", limit=1)
        self.assertEqual(got["error"], "")
        self.assertEqual(got["items"][0]["title"], "ExactPage")

        S._KB_CACHE.clear()
        urls = []

        def fake_pipe(url, **kwargs):
            urls.append(url)
            return {"query": {"pages": {"1": {"title": "A", "index": 1, "extract": "ok"}}}}, ""

        with mock.patch.object(S, "kb_json", side_effect=fake_pipe):
            S.kb_wikipedia("A|B", limit=1)
        self.assertEqual(len(urls), 1)
        self.assertNotIn("titles=", urls[0])

    def test_html_to_markdown_and_open_metadata_text_and_plain_text(self):
        html = (
            "<template><template>hidden</template>LEAKED</template>"
            "<p>Formula H<sub>2</sub>O and <code><span>def</span></code></p>"
            "<ul><li><p>Item 1</p></li><li><p>Item 2</p></li></ul>"
        )
        md = S._html_to_markdown(html, limit=600)
        self.assertNotIn("LEAKED", md)
        self.assertIn("H2O", md)
        self.assertIn("`def`", md)
        self.assertIn("- Item 1", md)
        self.assertNotIn("-\nItem 1", md)

        # 1200 字以降にある未除去 @ も全文検査して空を返す（規約 29）
        long_at_html = "<p>" + ("word " * 300) + "</p><p>@handle</p>"
        self.assertEqual(S._open_metadata_text(long_at_html, markdown=True), "")
        long_email_html = "<p>" + ("word " * 300) + "</p><p>late@example.org</p>"
        self.assertNotIn("late@example.org", S._open_metadata_text(long_email_html, markdown=True))

        plain = S._plain_text("<p>It&#x27;s &quot;fast&quot;</p><script>alert(1)</script>")
        self.assertEqual(plain, 'It\'s "fast"')

    def test_json_extract_and_parsers_edge_cases(self):
        # 先頭 {} スキップ・非 str ガード
        self.assertEqual(J.extract_object('note {} then {"k": "v"}'), {"k": "v"})
        self.assertEqual(J.extract_object(123), {})  # type: ignore[arg-type]

        # _json_confidence: 巨大整数・%付き小数・丸め
        self.assertIsNone(TC._json_confidence(10 ** 400))
        self.assertEqual(TC._json_confidence("0.5%"), 0)
        self.assertEqual(TC._json_confidence(0.29), 29)

        # parse_review: 非英語 axes 時は findings から英語軸を補う
        rev = S.parse_review(json.dumps({
            "severity": "required",
            "axes": ["正確性"],
            "findings": [{"axis": "correctness", "location": 42, "reason": "zero div"},
                         {"axis": "security"}],
        }, ensure_ascii=False))
        self.assertEqual(rev["axes"], ["correctness"])
        self.assertEqual(rev["findings"], ["[correctness] 42 — zero div"])

        # parse_compliance: non-compliant
        self.assertEqual(S.parse_compliance('{"verdict": "non-compliant"}')["verdict"], "noncompliant")
        self.assertEqual(S.parse_compliance("判定: non-compliant")["verdict"], "noncompliant")

        # parse_verdict: needs_evidence / insufficient evidence / list
        v1 = S.parse_verdict('{"verdict": "needs_evidence", "objection": ["反証1"], "oversight": ["抜け1"]}')
        self.assertEqual(v1["verdict"], "根拠不足")
        self.assertEqual(v1["objection"], "反証1")
        self.assertEqual(v1["oversight"], "抜け1")
        self.assertEqual(S.parse_verdict('{"verdict": "insufficient evidence"}')["verdict"], "根拠不足")

        # parse_alternatives: 大文字キー・単一 dict
        self.assertEqual(S.parse_alternatives('{"Alternatives": [{"Text": "案1"}]}'), ["案1"])
        self.assertEqual(S.parse_alternatives('{"alternatives": {"text": "案2"}}'), ["案2"])

    def test_markdown_rendering_completeness_and_safety(self):
        self.assertEqual(S._md_escape_cell(r"a\|b"), r"a\\\|b")
        panel_data = {
            "participants": {"requested": 2, "answered": 1, "dropped": [{"model": "m2", "reason": None}]},
            "independent_sources": 1, "agreement": 1.0,
            "consensus": [{"models": ["m1"], "excerpt": "ok"}],
            "substitutions": {"count": 1, "models": [{"served_by": "m3", "n": 1}]},
            "slot_waited": 1,
            "quota_report_error": "report err",
        }
        # plain でも落ちない（reason=None 耐性）
        plain_panel = S._render_panel(panel_data)
        self.assertIn("不明 1", plain_panel)
        with mock.patch.dict(os.environ, {"FREEAGENT_CONTENT_FORMAT": "markdown"}):
            md_panel = S._render_panel(panel_data)
            self.assertIn("応答しなかった 1 体", md_panel)
            self.assertIn("クォータ報告失敗", md_panel)

        # lookup 非 dict 要素耐性
        self.assertIn("出典 0 件", S._render_lookup({"citation_count": 0, "sources": ["wikipedia"], "results": {"wikipedia": None}}))


class TestStep3Fixes(unittest.TestCase):
    def setUp(self):
        S._KB_CACHE.clear()
        with S._KB_BLOCK_LOCK:
            S._KB_BLOCKED.clear()

    def test_route_sources_japanese_boundaries_and_filters(self):
        self.assertIn("ietf", S.route_sources("RFC 9110の解説")["sources"])
        self.assertIn("mdn", S.route_sources("CSSのpopoverについて")["sources"])
        self.assertIn("npm", S.route_sources("npmの使い方")["sources"])
        self.assertIn("oeis", S.route_sources("A000045とは")["sources"])
        self.assertIn("terraform", S.route_sources("Terraformのモジュール")["sources"])
        self.assertIn("hfhub", S.route_sources("Transformerの仕組み")["sources"])

        # 数字のみの "2024" で arxiv を選ばない
        r_num = S.route_sources("2024年の量子論文")
        self.assertNotIn("arxiv", r_num["sources"])
        self.assertIn("arxiv", r_num["skipped"])

        # "git manual" が ia に誤爆しない
        self.assertNotIn("ia", S.route_sources("git manual")["sources"])

        # CJK 混在で ia は除外、need_evidence で cinii 除外
        r_ia = S.route_sources("FORTRAN manual 歴史")
        self.assertIn("ia", r_ia["skipped"])
        with mock.patch.dict(os.environ, {"FREEAGENT_CINII_APPID": "dummy"}):
            r_cinii = S.route_sources("日本語の学術論文", need_evidence=True)
            self.assertIn("cinii", r_cinii["skipped"])

    def test_rate_reserve_and_inflight_cleanup(self):
        host = "test-reserve.example"
        with S._KB_RATE_LOCK:
            S._KB_RATE_NEXT.pop(host, None)
        t0 = time.monotonic()
        S._kb_rate_reserve(host, 2.0, t0)
        with S._KB_RATE_LOCK:
            self.assertGreaterEqual(S._KB_RATE_NEXT[host], t0 + 1.9)

        # 非 owner が待機タイムアウトしても owner の inflight を消さない
        key = "inflight-race-key"
        owner_started = threading.Event()
        release_owner = threading.Event()

        def slow_producer():
            owner_started.set()
            release_owner.wait(2.0)
            return {"source": "x", "items": [{"title": "ok"}], "citations": [], "error": ""}

        out_a = {}

        def run_a():
            out_a["v"] = S._kb_cached(key, slow_producer)

        th_a = threading.Thread(target=run_a)
        th_a.start()
        self.assertTrue(owner_started.wait(1.0))
        with mock.patch.object(S, "_KB_INFLIGHT_WAIT_MAX_S", 0.02):
            val_b = S._kb_cached(key, lambda: {"source": "x", "items": [{"title": "b"}], "citations": [], "error": ""})
        self.assertEqual(val_b["items"][0]["title"], "b")
        with S._KB_CACHE_LOCK:
            self.assertIn(key, S._KB_INFLIGHT)
        release_owner.set()
        th_a.join(timeout=2.0)
        self.assertEqual(out_a["v"]["items"][0]["title"], "ok")

    def test_individual_sources_fixes(self):
        # swh: 非 http(s) origin は browse_url を使う
        with mock.patch.object(S, "_kb_rate_acquire", return_value=0.0), \
             mock.patch.object(S, "kb_json", return_value=([{"url": "git://example.org/repo.git", "visit_types": ["git"]}], "")):
            swh = S.kb_swh("repo")
        self.assertTrue(swh["items"][0]["url"].startswith("https://archive.softwareheritage.org/browse/origin/"))

        # osv: 自然文混在と小文字 CVE
        with mock.patch.object(S, "_kb_rate_acquire", return_value=0.0), \
             mock.patch.object(S, "kb_json", return_value=({"id": "CVE-2024-3094", "summary": "xz"}, "")) as mock_http:
            osv = S.kb_osv("cve-2024-3094 xz utils")
        self.assertIn("/v1/vulns/CVE-2024-3094", mock_http.call_args[0][0])
        self.assertEqual(osv["items"][0]["identifier"], "CVE-2024-3094")

        # ietf: 表題つき RFC
        with mock.patch.object(S, "_kb_rate_acquire", return_value=0.0), \
             mock.patch.object(S, "kb_json", return_value=({"objects": []}, "")) as mock_ietf:
            S.kb_ietf("RFC 9110 HTTP Semantics")
        self.assertIn("name=rfc9110", mock_ietf.call_args[0][0])

        # nvd: CVE 直引き & bool スコア除外
        with mock.patch.object(S, "_kb_rate_acquire", return_value=0.0), \
             mock.patch.object(S, "kb_json", return_value=({"vulnerabilities": []}, "")) as mock_nvd:
            S.kb_nvd("CVE-2024-3094 xz utils")
        self.assertIn("cveId=CVE-2024-3094", mock_nvd.call_args[0][0])
        self.assertEqual(S._nvd_cvss({"cvssMetricV31": [{"cvssData": {"baseScore": True}}]}), ("", ""))

        # wikidata: 紀元前日付
        wd = {
            "search": [{"id": "Q868", "label": "Aristotle"}],
            "entities": {"Q868": {"claims": {"P569": [{"mainsnak": {"datavalue": {"value": {"time": "-0384-00-00T00:00:00Z"}}}}]}}},
        }
        with mock.patch.object(S, "kb_json_keepalive", side_effect=[({"search": wd["search"]}, ""), ({"entities": wd["entities"]}, ""), ({"entities": {}}, "")]):
            got_wd = S.kb_wikidata("Aristotle", lang="en", limit=1)
        self.assertEqual(got_wd["items"][0]["claims"][0]["value"], "-0384-00-00")

        # crossref: [None] 年号
        with mock.patch.object(S, "_kb_rate_acquire", return_value=0.0), \
             mock.patch.object(S, "kb_json", return_value=({"message": {"items": [{"title": ["T"], "DOI": "10.1/x", "issued": {"date-parts": [[None]]}}]}}, "")):
            cr = S.kb_crossref("q", limit=1)
        self.assertEqual(cr["items"][0]["year"], "")

        # npm: scoped package
        with mock.patch.object(S, "_kb_rate_acquire", return_value=0.0), \
             mock.patch.object(S, "kb_json", return_value=({"objects": [{"package": {"name": "@types/node"}}]}, "")):
            np = S.kb_npm("@types/node", limit=1)
        self.assertEqual(np["items"][0]["url"], "https://www.npmjs.com/package/@types/node")


class TestStep4And5Fixes(unittest.TestCase):
    def test_secrets_debug_env_and_atomic_relative_path(self):
        text = "sk-or-v1-abcdefghijklmnopqrstuvwx hf_abcdefghijklmnopqrstuvwx gsk_abcdefghijklmnopqrstuvwx nvapi-abcdefghijklmnopqrstuvwx gho_abcdefghijklmnopqrstuvwx"
        redacted, count = S.scrub_secrets(text)
        self.assertEqual(count, 5)
        self.assertNotIn("abcdefghijklmnopqrstuvwx", redacted)

        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "nested", "debug.jsonl")
            with mock.patch.object(S, "DEBUG_LOG", log_path):
                S._debug("in", {"secret": "sk-or-v1-abcdefghijklmnopqrstuvwx"})
            with open(log_path, encoding="utf-8") as fh:
                row = json.loads(fh.read().strip())
            self.assertNotIn("abcdefghijklmnopqrstuvwx", json.dumps(row))

            old_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                self.assertTrue(S._atomic_write("rel_state.json", '{"ok": 1}'))
                with open("rel_state.json", encoding="utf-8") as fh:
                    self.assertEqual(json.loads(fh.read()), {"ok": 1})
            finally:
                os.chdir(old_cwd)

        with mock.patch.dict(os.environ, {"TEST_INF": "1e999", "TEST_NAN": "nan"}):
            self.assertEqual(S._env_int("TEST_INF", 42), 42)
            self.assertEqual(S._env_float("TEST_NAN", 1.5), 1.5)

    def test_stats_quota_parallel_provider_specs(self):
        self.assertEqual(S.classify_error("HTTP 500: request 14042"), "server")
        self.assertFalse(S.is_env_failure("HTTP 504: Gateway Timeout"))

        # quota legacy bool guard
        with tempfile.TemporaryDirectory() as tmp:
            qpath = os.path.join(tmp, "quota.json")
            with open(qpath, "w", encoding="utf-8") as fh:
                json.dump({"providers": {"nous": {"day": "2026-12-01", "day_req": 0, "day_tok": 0, "min_req": True}}}, fh)
            with mock.patch.dict(os.environ, {"FREEAGENT_QUOTA_PATH": qpath}), \
                 mock.patch.object(S, "QUOTA_ENABLED", True), \
                 mock.patch.object(S, "_QUOTA_LIMITS", {"nous": {"rpm": 10}}), \
                 mock.patch.object(S, "now_ts", return_value=1796083200.0):
                S.quota_reset()
                msg = S.quota_reserve("nous")
                self.assertIsNotNone(msg)

        # cancel_request pre-registration race
        with S.request_scope("race-id"):
            self.assertFalse(S.cancel_request("race-id"))
            dl = S.Deadline(30.0)
            S._register_active("race-id", dl)
            self.assertTrue(dl.expired)
            S._unregister_active("race-id", dl)

        # provider_specs: empty key omits Authorization, bool pricing rejected
        seen_headers = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"data": []}'

        def fake_open(req, timeout=None):
            seen_headers.update(dict(req.header_items()))
            return FakeResp()

        with mock.patch.object(S, "_urlopen", side_effect=fake_open):
            S.provider_http("/models", provider="openrouter")
        self.assertNotIn("Authorization", seen_headers)
        self.assertFalse(S._is_free("openrouter", {"id": "x", "pricing": {"prompt": False, "completion": False}}))

    def test_http_transport_hardening(self):
        httpd = S._http_build_server({"host": "127.0.0.1", "port": 0})
        self.addCleanup(httpd.server_close)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        url = f"http://127.0.0.1:{port}/mcp"

        # 1. malformed Origin -> 403
        req = urllib.request.Request(url, data=b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
                                     headers={"Content-Type": "application/json", "Origin": "http://[broken"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 403)
        ctx.exception.close()

        # 2. empty batch -> 400
        req2 = urllib.request.Request(url, data=b"[]", headers={"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(req2, timeout=5)
        self.assertEqual(ctx2.exception.code, 400)
        ctx2.exception.close()

        # 3. initialize notification (no id) -> 202 without mcp-session-id
        req3 = urllib.request.Request(url, data=b'{"jsonrpc":"2.0","method":"initialize"}',
                                      headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req3, timeout=5) as resp3:
            self.assertEqual(resp3.status, 202)
            self.assertIsNone(resp3.headers.get("mcp-session-id"))

    def test_tools_and_grading_and_resident_dry_run(self):
        # tool_models probe="false" must not probe
        with mock.patch.object(S, "all_models", return_value=[{"provider": "nous", "id": "m", "free": True}]), \
             mock.patch.object(S, "call_model", side_effect=AssertionError("should not probe")):
            mres_no_query = S.tool_models({"probe": "false"})
            self.assertNotIn("query", mres_no_query)
            mres = S.tool_models({"query": "m", "probe": "false"})
        self.assertFalse(mres["query"]["probed"])

        # tool_diagnose model partial match
        with tempfile.TemporaryDirectory() as tmp:
            tpath = os.path.join(tmp, "traces.jsonl")
            with open(tpath, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"ref": "openrouter/qwen/qwen3-8b:free", "ok": True, "ts": S.now_ts()}) + "\n")
            with mock.patch.dict(os.environ, {"FREEAGENT_TRACE_PATH": tpath}):
                dres = S.tool_diagnose({"model": "qwen"})
            self.assertEqual(dres["totals"]["calls"], 1)

        # tool_admit duplicate in same batch
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"FREEAGENT_STATE_DIR": tmp}):
                trig = {"source": "slack", "thread": "t1", "trigger_id": "id1", "actor": "u1"}
                ares = S.tool_admit({"triggers": [trig, trig]})
            self.assertEqual(ares["counts"]["replayed"], 1)

        # grading fixes
        self.assertTrue(G.grade(r"Final answer: \boxed{42}", {"expect": ["42"]})["ok"])
        self.assertTrue(G.grade(r"Final answer: \frac{1}{2}", {"expect": ["1/2"]})["ok"])
        self.assertTrue(G.grade(r"Result is \boxed{\frac{1}{3}}", {"kind": "exact", "expect": ["1/3"]})["ok"])
        self.assertTrue(G.values_equal("12.5%", "0.125"))
        self.assertEqual(G.extract_final_answer("1,234")[0], "1234")
        self.assertFalse(G.grade("This is not 4913.", {"kind": "numeric", "expect": ["4913"]})["ok"])
        self.assertFalse(G.values_equal("nonempty", "empty"))
        self.assertTrue(G.values_equal(r"\infty", r"\infty", kind="exact"))
        self.assertTrue(G.values_equal("{1/10, 2}", "{0.1, 2}", kind="set"))

        # install_resident --write --dry-run writes nothing
        with tempfile.TemporaryDirectory() as tmp:
            hhome = os.path.join(tmp, "hermes")
            udir = os.path.join(tmp, "units")
            proc = subprocess.run(
                [sys.executable, os.path.join(ROOT, "scripts", "install_resident.py"),
                 "--platform", "linux", "--hermes-home", hhome, "--unit-dir", udir,
                 "--write", "--dry-run"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(os.path.exists(hhome))
            self.assertFalse(os.path.exists(udir))


if __name__ == "__main__":
    unittest.main()
