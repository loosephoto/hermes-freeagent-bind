"""既定 6 ソース（wikipedia / wikidata / arxiv / crossref / openalex / github）のパーサ。"""
from __future__ import annotations

import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from .source_spec import SourceSpec, first_str, obj, plain, quote, with_query


def _wiki_url(query: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query(f"https://{lang or 'en'}.wikipedia.org/w/api.php", {
        "action": "query", "list": "search", "srsearch": query, "srlimit": limit, "srprop": "snippet",
        "format": "json"})


def _wiki_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = obj(obj(body).get("query")).get("search")
    out: list[dict[str, Any]] = []
    for r in (rows if isinstance(rows, list) else [])[:limit]:
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or "")
        pageid = r.get("pageid")
        url = (f"https://{lang or 'en'}.wikipedia.org/?curid={pageid}" if pageid else
               f"https://{lang or 'en'}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}")
        if title:
            out.append({"title": title, "url": url, "summary": plain(r.get("snippet"))})
    return out


def _wikidata_url(query: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://www.wikidata.org/w/api.php", {
        "action": "wbsearchentities", "search": query, "language": lang or "ja", "uselang": lang or "ja",
        "limit": limit, "format": "json", "type": "item"})


def _wikidata_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = obj(body).get("search")
    out: list[dict[str, Any]] = []
    for r in (rows if isinstance(rows, list) else [])[:limit]:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        qid = str(r["id"])
        out.append({"title": str(r.get("label") or qid), "url": f"https://www.wikidata.org/wiki/{qid}",
                    "summary": str(r.get("description") or ""), "id": qid})
    return out


def _arxiv_url(query: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    q = query.strip().replace('"', " ")
    return with_query("https://export.arxiv.org/api/query", {
        "search_query": f"all:{q}", "start": 0, "max_results": limit})


def _arxiv_parse(text: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(text if isinstance(text, str) else str(text))
    out: list[dict[str, Any]] = []
    for entry in root.findall("a:entry", ns)[:limit]:
        title = " ".join((entry.findtext("a:title", "", ns) or "").split())
        summary = " ".join((entry.findtext("a:summary", "", ns) or "").split())
        link = (entry.findtext("a:id", "", ns) or "").strip()
        published = entry.findtext("a:published", "", ns) or ""
        if title and link.startswith("http"):
            out.append({"title": title, "url": link, "summary": summary, "year": published[:4]})
    return out


def _crossref_url(query: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://api.crossref.org/works", {"query": query, "rows": limit})


def _crossref_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = obj(obj(body).get("message")).get("items")
    out: list[dict[str, Any]] = []
    for r in (rows if isinstance(rows, list) else [])[:limit]:
        if not isinstance(r, dict):
            continue
        title = first_str(r.get("title"))
        doi = str(r.get("DOI") or "")
        if not title or not doi:
            continue
        year = ""
        issued = obj(r.get("issued")).get("date-parts")
        if isinstance(issued, list) and issued and isinstance(issued[0], list) and issued[0]:
            year = str(issued[0][0])
        container = first_str(r.get("container-title"))
        out.append({"title": title, "url": f"https://doi.org/{quote(doi)}",
                    "summary": " / ".join(x for x in (container, year) if x), "year": year})
    return out


def _openalex_url(query: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://api.openalex.org/works", {"search": query, "per-page": limit})


def _openalex_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = obj(body).get("results")
    out: list[dict[str, Any]] = []
    for r in (rows if isinstance(rows, list) else [])[:limit]:
        if not isinstance(r, dict):
            continue
        title = str(r.get("display_name") or "")
        url = str(r.get("doi") or r.get("id") or "")
        if not title or not url.startswith("http"):
            continue
        year = str(r.get("publication_year") or "")
        idx = r.get("abstract_inverted_index")
        abstract = ""
        if isinstance(idx, dict) and idx:
            pairs: list[tuple[int, str]] = []
            for word, positions in idx.items():
                if isinstance(positions, list):
                    pairs.extend((int(p), str(word)) for p in positions if isinstance(p, (int, float)))
            pairs.sort(key=lambda x: x[0])
            abstract = " ".join(w for _, w in pairs[:60])
        out.append({"title": title, "url": url, "summary": abstract or year, "year": year})
    return out


def _github_headers(ctx: Any) -> dict[str, str]:
    h = {"Accept": "application/vnd.github+json"}
    token = str((ctx.env or {}).get("FREEAGENT_GITHUB_TOKEN") or (ctx.env or {}).get("GITHUB_TOKEN") or "").strip()
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _github_url(query: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://api.github.com/search/repositories", {
        "q": query, "per_page": limit, "sort": "stars", "order": "desc"})


def _github_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = obj(body).get("items")
    out: list[dict[str, Any]] = []
    for r in (rows if isinstance(rows, list) else [])[:limit]:
        if not isinstance(r, dict) or not r.get("html_url"):
            continue
        title = str(r.get("full_name") or "")
        desc = str(r.get("description") or "")
        stars = r.get("stargazers_count")
        summary = f"{desc}（★{stars}）" if isinstance(stars, int) and desc else desc
        out.append({"title": title, "url": str(r["html_url"]), "summary": summary})
    return out


BUILTIN_SOURCES: list[SourceSpec] = [
    SourceSpec("wikipedia", _wiki_url, _wiki_parse, interval_s=0.5, budget_key="wikipedia",
               notes="MediaWiki 検索。lang 省略時は問いから自動"),
    SourceSpec("wikidata", _wikidata_url, _wikidata_parse, interval_s=0.5, budget_key="wikidata",
               notes="wbsearchentities（ラベルと説明）"),
    SourceSpec("arxiv", _arxiv_url, _arxiv_parse, interval_s=3.0, kind="text", budget_key="arxiv",
               notes="Atom XML。英語の語で指定（arXiv の作法で 3 秒間隔）"),
    SourceSpec("crossref", _crossref_url, _crossref_parse, interval_s=1.0, budget_key="crossref",
               notes="DOI と書誌メタデータ"),
    SourceSpec("openalex", _openalex_url, _openalex_parse, interval_s=0.2, budget_key="openalex",
               notes="書誌＋abstract（あれば）"),
    SourceSpec("github", _github_url, _github_parse, interval_s=2.0, budget_key="github", headers=_github_headers,
               notes="リポジトリ検索"),
]
