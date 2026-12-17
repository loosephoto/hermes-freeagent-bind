"""追加 24 ソース（宣言的レジストリ）のパース・ゲート・カスタム経路。"""
from __future__ import annotations

import unittest

from freeagent.source_spec import SourceSpec, literal_search
from freeagent.sources import DEFAULT_SOURCES, SOURCES, knowledge_lookup
import freeagent.sources as S
from tests.helpers import cleanup, make_ctx

ROUTES = [
    ("GET", "cir.nii.ac.jp", 200, {"items": [
        {"title": "日本語の論文", "@id": "https://cir.nii.ac.jp/crid/123",
         "link": {"@id": "https://cir.nii.ac.jp/crid/123"},
         "dc:identifier": [{"@type": "cir:DOI", "@value": "10.1/jp"}],
         "dc:creator": [{"@value": "山田"}], "prism:publicationDate": "2023-01-01",
         "prism:publicationName": "日本語学会誌"}]}),
    ("GET", "crates.io/api/v1/crates", 200, {"crates": [
        {"name": "serde", "description": "Serialization framework", "max_stable_version": "1.0.0",
         "updated_at": "2024-01-01T00:00:00Z", "downloads": 100}]}),
    ("GET", "api.datacite.org/dois", 200, {"data": [
        {"attributes": {"doi": "10.1234/x", "titles": [{"title": "Dataset X"}],
                        "url": "https://example.org/x",
                        "descriptions": [{"description": "abstract text", "descriptionType": "Abstract"}],
                        "publicationYear": 2024}}]}),
    ("GET", "devdocs.io/docs.json", 200, [
        {"name": "Python", "slug": "python~3.14", "version": "3.14", "release": "3.14"},
        {"name": "JavaScript", "slug": "javascript"}]),
    ("GET", "documents.devdocs.io", 200, {"entries": [
        {"name": "str.split", "path": "str.split", "type": "Function"},
        {"name": "dict", "path": "dict", "type": "Basics"}]}),
    ("GET", "doaj.org/api/search/articles", 200, {"results": [
        {"bibjson": {"title": "OA Paper", "identifier": [{"type": "doi", "id": "10.1/oa"}],
                     "abstract": "abs", "year": "2021", "journal": {"title": "J"}}}]}),
    ("GET", "huggingface.co/api/models", 200, [
        {"id": "org/model", "pipeline_tag": "text-generation", "library_name": "transformers",
         "downloads": 5, "likes": 2, "createdAt": "2023-01-01T00:00:00Z"}]),
    ("GET", "tags=comment", 200, {"hits": [
        {"objectID": "222", "title": None, "story_title": "Rust story",
         "comment_text": "<p>Rust is fast</p>", "created_at": "2024-02-01T00:00:00Z"}]}),
    ("GET", "hn.algolia.com", 200, {"hits": [
        {"objectID": "111", "title": "Rust story", "story_text": "", "created_at": "2024-01-01T00:00:00Z",
         "comment_text": None}]}),
    ("GET", "archive.org/advancedsearch.php", 200, {"response": {"docs": [
        {"identifier": "item1", "title": "Item One", "description": ["line1", "line2"], "year": "1999",
         "mediatype": "texts"}]}}),
    ("GET", "datatracker.ietf.org/api/v1/doc/document/", 200, {"objects": [
        {"name": "rfc9110", "title": "HTTP Semantics", "abstract": "The HTTP Semantics", "rfc_number": 9110,
         "time": "2022-06-01T00:00:00Z"}]}),
    ("GET", "inspirehep.net/api/literature", 200, {"hits": {"hits": [
        {"id": "123", "metadata": {"titles": [{"title": "Higgs paper"}], "dois": [{"value": "10.1/ins"}],
                                   "abstracts": [{"value": "abs"}], "earliest_date": "2020-01-01"}}]}}),
    ("GET", "libraries.io/api/search", 200, [
        {"name": "requests", "platform": "Pypi", "description": "HTTP lib", "latest_release_number": "2.0",
         "latest_release_published_at": "2023-01-01T00:00:00Z"}]),
    ("GET", "developer.mozilla.org/api/v1/search", 200, {"documents": [
        {"title": "Array.prototype.map()", "mdn_url": "/en-US/docs/Web/JavaScript/Reference/map",
         "summary": "The map() method"}]}),
    ("GET", "registry.npmjs.org/-/v1/search", 200, {"objects": [
        {"package": {"name": "lodash", "version": "4.17.21", "description": "utils", "date": "2024-01-01",
                     "links": {"npm": "https://www.npmjs.com/package/lodash"}}}]}),
    ("GET", "services.nvd.nist.gov", 200, {"vulnerabilities": [
        {"cve": {"id": "CVE-2021-44228",
                 "descriptions": [{"lang": "es", "value": "no"}, {"lang": "en", "value": "Log4Shell in Log4j"}],
                 "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 10.0, "baseSeverity": "CRITICAL"}}]},
                 "published": "2021-12-10T00:00:00Z"}}]}),
    ("GET", "oeis.org/search", 200, {"results": [
        {"number": 45, "name": "Fibonacci numbers", "comment": ["c1", "c2"], "data": "0,1,1,2"}]}),
    ("GET", "api.openaire.eu", 200, {"results": [
        {"mainTitle": "Open paper", "pids": [{"scheme": "doi", "value": "10.1/x"}],
         "instances": [{"urls": ["https://example.org/p"]}], "descriptions": ["An abstract"],
         "publicationDate": "2023-01-01", "id": "abc"}]}),
    ("GET", "api2.openreview.net", 200, {"notes": [
        {"forum": "abc", "content": {"title": {"value": "Cool Paper"}, "abstract": {"value": "We show..."},
                                     "venue": {"value": "ICLR 2024"},
                                     "venueid": {"value": "ICLR.cc/2024/Conference"},
                                     "authors": {"value": ["A", "B"]}},
         "pdate": 1700000000000}]}),
    ("POST", "api.osv.dev/v1/querybatch", 200, {"results": [{"vulns": [{"id": "GHSA-aaaa-bbbb-cccc"}]}]}),
    ("GET", "api.osv.dev/v1/vulns/GHSA-aaaa-bbbb-cccc", 200, {
        "id": "GHSA-aaaa-bbbb-cccc", "summary": "prototype pollution", "aliases": ["CVE-2020-1234"],
        "affected": [{"package": {"name": "lodash", "ecosystem": "npm"}}],
        "severity": [{"score": "7.5"}], "published": "2020-01-01T00:00:00Z"}),
    ("GET", "api.osv.dev/v1/vulns/CVE-2021-44228", 200, {
        "id": "CVE-2021-44228", "summary": "Log4Shell", "published": "2021-12-10T00:00:00Z"}),
    ("GET", "qiita.com/api/v2/items", 200, [
        {"id": "abc", "title": "Python 入門", "url": "https://qiita.com/u/items/abc",
         "rendered_body": "<p>本文</p><img src='x'>", "created_at": "2024-01-01T00:00:00+09:00",
         "user": {"id": "u"}}]),
    ("GET", "api.ror.org/v2/organizations", 200, {"items": [
        {"id": "https://ror.org/04wxnsj81",
         "names": [{"value": "Example University", "types": ["ror_display", "label"]}],
         "types": ["education"], "locations": [{"geonames_details": {"country_name": "Japan", "name": "Tokyo"}}],
         "status": "active", "established": 1920}]}),
    ("GET", "archive.softwareheritage.org/api/1/origin/search/", 200, [
        {"url": "https://github.com/a/b", "visit_types": ["git", "git_archive"]}]),
    ("GET", "registry.terraform.io/v1/modules/search", 200, {"modules": [
        {"namespace": "terraform-aws-modules", "name": "vpc", "provider": "aws",
         "description": "AWS VPC module", "downloads": 123456, "id": "1"}]}),
    ("GET", "api.zbmath.org/v1/document/_search", 200, {"result": [
        {"title": {"title": "Moduli spaces", "subtitle": "a survey"},
         "zbmath_url": "https://zbmath.org/?q=an:1234", "source": {"source": "J. Math."},
         "keywords": ["moduli"],
         "editorial_contributions": [{"text": "Nice review"},
                                     {"text": "contents unavailable due to conflicting licenses"}],
         "identifier": "1234", "year": "2020"}]}),
    ("GET", "zenodo.org/api/records", 200, {"hits": {"hits": [
        {"metadata": {"title": "Zenodo Item", "description": "desc", "publication_date": "2022-05-01",
                      "creators": [{"name": "Doe"}]},
         "doi": "10.5281/x", "links": {"self_html": "https://zenodo.org/records/1"}}]}}),
]

SINGLE = [
    ("cinii", "日本語", "日本語の論文", "doi.org/10.1/jp"),
    ("crates", "serde", "serde", "crates.io/crates/serde"),
    ("datacite", "dataset", "Dataset X", "example.org/x"),
    ("doaj", "open access", "OA Paper", "doi.org/10.1/oa"),
    ("hfhub", "gpt2", "org/model", "huggingface.co/org/model"),
    ("ia", "transformer", "Item One", "archive.org/details/item1"),
    ("ietf", "RFC 9110", "HTTP Semantics", "datatracker.ietf.org/doc/rfc9110/"),
    ("inspirehep", "higgs", "Higgs paper", "doi.org/10.1/ins"),
    ("librariesio", "requests", "Pypi/requests", "libraries.io/Pypi/requests"),
    ("mdn", "array map", "Array.prototype.map()", "developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/map"),
    ("npm", "lodash", "lodash", "npmjs.com/package/lodash"),
    ("nvd", "log4j", "CVE-2021-44228", "nvd.nist.gov/vuln/detail/CVE-2021-44228"),
    ("oeis", "1 2 3 5 8", "A000045: Fibonacci numbers", "oeis.org/A000045"),
    ("openaire", "open access", "Open paper", "doi.org/10.1/x"),
    ("openreview", "diffusion", "Cool Paper", "openreview.net/forum?id=abc"),
    ("qiita", "Python", "Python 入門", "qiita.com/u/items/abc"),
    ("ror", "university", "Example University", "ror.org/04wxnsj81"),
    ("swh", "github", "https://github.com/a/b", "github.com/a/b"),
    ("terraform", "vpc", "terraform-aws-modules/vpc/aws", "registry.terraform.io/modules/terraform-aws-modules/vpc/aws"),
    ("zbmath", "moduli", "Moduli spaces", "zbmath.org/?q=an:1234"),
    ("zenodo", "dataset", "Zenodo Item", "zenodo.org/records/1"),
]


class ExtraSourcesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        env = {
            "FREEAGENT_CINII_APPID": "test-appid",
            "FREEAGENT_LIBRARIESIO_KEY": "test-key",
            "FREEAGENT_ZBMATH_ACK": "1",
            "FREEAGENT_QIITA_TOKEN": "qiita-tok",
            "FREEAGENT_NVD_INTERVAL": "0",
        }
        self.ctx, self.store, self.http, self.tmp = make_ctx(routes=ROUTES, env_extra=env)
        self.addCleanup(lambda: (self.store.close(), cleanup(self.tmp)))
        S._NEXT_ALLOWED.clear()

    async def test_registry_30_and_specs(self) -> None:
        self.assertEqual(len(SOURCES), 30)
        extras = [n for n in SOURCES if n not in DEFAULT_SOURCES]
        self.assertEqual(len(extras), 24)
        for name in extras:
            spec = SOURCES[name]
            self.assertIsInstance(spec, SourceSpec)
            self.assertTrue(spec.notes, name)
        self.assertEqual(literal_search("a b"), '"a" AND "b"')

    async def test_single_sources_parse(self) -> None:
        for name, query, title_sub, url_sub in SINGLE:
            with self.subTest(source=name):
                data = await knowledge_lookup(self.ctx, query, sources=[name], limit=2, lang="en")
                self.assertEqual(data["errors"], {}, f"{name}: {data['errors']}")
                self.assertGreaterEqual(data["citation_count"], 1)
                c = data["citations"][0]
                self.assertEqual(c["source"], name)
                self.assertIn(title_sub, c["title"])
                self.assertIn(url_sub, c["url"])

    async def test_details(self) -> None:
        d = await knowledge_lookup(self.ctx, "log4j", sources=["nvd"])
        s = d["citations"][0]["summary"]
        self.assertIn("Log4Shell in Log4j", s)
        self.assertNotIn("no", s[:3])
        self.assertIn("CVSS 10.0 (CRITICAL)", s)
        # nvd の CVE 番号クエリは cveId パラメータになる
        d2 = await knowledge_lookup(self.ctx, "CVE-2021-44228", sources=["nvd"])
        self.assertTrue(any("cveId=CVE-2021-44228" in c["url"] for c in self.http.calls))
        # qiita は token を Authorization に載せ、HTML を落とす
        dq = await knowledge_lookup(self.ctx, "Python", sources=["qiita"])
        self.assertEqual(dq["citations"][0]["summary"], "本文")
        qc = [c for c in self.http.calls if "qiita.com" in c["url"]][-1]
        self.assertEqual(qc["headers"].get("Authorization"), "Bearer qiita-tok")
        # oeis は list 応答でも受ける
        doe = await knowledge_lookup(self.ctx, "1 2 3", sources=["oeis"])
        self.assertEqual(doe["citation_count"], 1)
        # zbmath はライセンス上出せないレビュー文を引用しない
        dz = await knowledge_lookup(self.ctx, "moduli", sources=["zbmath"])
        self.assertIn("Nice review", dz["citations"][0]["summary"])
        self.assertNotIn("unavailable", dz["citations"][0]["summary"])
        # ror はチェックディジット不正の ID を採用しない
        self.http.routes.insert(0, ("GET", "api.ror.org", 200, {"items": [
            {"id": "https://ror.org/04wxnsj99", "names": [{"value": "Bad", "types": ["ror_display"]}]}]}))
        dr = await knowledge_lookup(self.ctx, "university", sources=["ror"])
        self.assertEqual(dr["citation_count"], 0)
        self.assertEqual(dr["errors"].get("ror"), "該当なし")

    async def test_ietf_query_forms(self) -> None:
        await knowledge_lookup(self.ctx, "http semantics", sources=["ietf"])
        self.assertTrue(any("title__contains=semantics" in c["url"] for c in self.http.calls))
        await knowledge_lookup(self.ctx, "draft-ietf-quic-http", sources=["ietf"])
        self.assertTrue(any("name__contains=draft-ietf-quic-http" in c["url"] for c in self.http.calls))

    async def test_datacite_kind(self) -> None:
        await knowledge_lookup(self.ctx, "dataset", sources=["datacite"], opts={"datacite_kind": "dataset"})
        self.assertTrue(any("resource-type-id=dataset" in c["url"] for c in self.http.calls))
        await knowledge_lookup(self.ctx, "dataset", sources=["datacite"], opts={"datacite_kind": "arxiv"})
        self.assertTrue(any("client-id=arxiv.content" in c["url"] for c in self.http.calls))
        bad = await knowledge_lookup(self.ctx, "x", sources=["datacite"], opts={"datacite_kind": "nope"})
        self.assertIn("datacite_kind", bad["errors"].get("datacite", ""))

    async def test_devdocs_list_and_doc(self) -> None:
        d = await knowledge_lookup(self.ctx, "python", sources=["devdocs"])
        self.assertEqual(d["citations"][0]["title"], "Python")
        self.assertTrue(d["citations"][0]["url"].startswith("https://devdocs.io/python"))
        d2 = await knowledge_lookup(self.ctx, "str", sources=["devdocs"], opts={"doc": "python~3.14"})
        self.assertEqual(d2["citations"][0]["title"], "str.split")
        self.assertIn("devdocs.io/python~3.14/str.split", d2["citations"][0]["url"])
        # entries に無い語は該当なし
        d3 = await knowledge_lookup(self.ctx, "zzz", sources=["devdocs"], opts={"doc": "python~3.14"})
        self.assertEqual(d3["citation_count"], 0)

    async def test_hn_evidence_prefers_comments(self) -> None:
        d = await knowledge_lookup(self.ctx, "rust", sources=["hn"], opts={"need_evidence": False})
        self.assertEqual(d["citations"][0]["title"], "Rust story")
        self.assertTrue(all("tags=story" in c["url"] for c in self.http.calls))
        self.http.calls.clear()
        d2 = await knowledge_lookup(self.ctx, "rust", sources=["hn"], opts={"need_evidence": True})
        self.assertEqual(d2["citations"][0]["title"], "Rust story")
        self.assertEqual(d2["citations"][0]["url"], "https://news.ycombinator.com/item?id=222")
        self.assertIn("Rust is fast", d2["citations"][0]["summary"])
        self.assertEqual(len(d2["citations"]), 2)

    async def test_osv_package_and_id(self) -> None:
        d = await knowledge_lookup(self.ctx, "lodash", sources=["osv"], limit=2)
        self.assertEqual(d["errors"], {})
        c = d["citations"][0]
        self.assertIn("GHSA-aaaa-bbbb-cccc", c["title"])
        self.assertIn("lodash", c["summary"].lower())
        posts = [x for x in self.http.calls if x["method"] == "POST"]
        self.assertTrue(posts and "queries" in (posts[0]["payload"] or {}))
        d2 = await knowledge_lookup(self.ctx, "CVE-2021-44228", sources=["osv"])
        self.assertEqual(d2["citations"][0]["title"], "CVE-2021-44228: Log4Shell")
        self.assertFalse([x for x in self.http.calls if x["method"] == "POST" and "44228" in str(x["payload"])])

    async def test_gates_block_http(self) -> None:
        cases = [("cinii", "x", "FREEAGENT_CINII_APPID", "FREEAGENT_CINII_APPID"),
                 ("librariesio", "x", "FREEAGENT_LIBRARIESIO_KEY", "FREEAGENT_LIBRARIESIO_KEY"),
                 ("zbmath", "x", "FREEAGENT_ZBMATH_ACK", "規約未同意")]
        for name, query, env_key, expect in cases:
            with self.subTest(source=name):
                saved = self.ctx.env.pop(env_key, None)
                self.http.calls.clear()
                try:
                    d = await knowledge_lookup(self.ctx, query, sources=[name])
                    self.assertIn(expect, d["errors"].get(name, ""))
                    self.assertEqual(self.http.calls, [])
                finally:
                    if saved is not None:
                        self.ctx.env[env_key] = saved

    async def test_prechecks_reject_cjk_without_http(self) -> None:
        for name, query in (("nvd", "脆弱性"), ("openreview", "論文"), ("terraform", "モジュール"),
                            ("ia", "日本語"), ("zbmath", "数学")):
            with self.subTest(source=name):
                self.http.calls.clear()
                d = await knowledge_lookup(self.ctx, query, sources=[name])
                self.assertIn("英語", d["errors"].get(name, ""))
                self.assertEqual(self.http.calls, [])

    async def test_nvd_headers_when_key_set(self) -> None:
        self.ctx.env["FREEAGENT_NVD_API_KEY"] = "nvd-key"
        self.ctx.env["FREEAGENT_NVD_INTERVAL"] = "0"
        await knowledge_lookup(self.ctx, "log4j", sources=["nvd"])
        call = [c for c in self.http.calls if "nvd.nist.gov" in c["url"]][-1]
        self.assertEqual(call["headers"].get("apiKey"), "nvd-key")

    async def test_default_lookup_does_not_touch_extras(self) -> None:
        routes = [("GET", "wikipedia.org", 200, {"query": {"search": []}})]
        ctx2, store2, http2, tmp2 = make_ctx(routes=routes)
        self.addCleanup(lambda: (store2.close(), cleanup(tmp2)))
        await knowledge_lookup(ctx2, "x", sources=["wikipedia"])
        self.assertTrue(all("wikipedia.org" in c["url"] for c in http2.calls))


if __name__ == "__main__":
    unittest.main()
