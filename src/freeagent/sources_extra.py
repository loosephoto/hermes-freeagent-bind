"""既定 외 24 ソース（明示指定のみ）。1 ソース = SourceSpec 1 行 + パーサ。"""
from __future__ import annotations

import re
import time
import urllib.parse
from typing import Any

from .source_spec import (
    SourceSpec, arr, cjk_only, env_float, env_of, env_on, env_str, fetch, first_str, literal_search, obj,
    plain, quote, valid_url, with_query,
)


def _cjk_gate(name: str, hint: str):
    def check(query: str) -> str | None:
        if cjk_only(query):
            return f"{name} の索引は英語です（この問いには英字がありません）。{hint}"
        return None
    return check


# ---- cinii ----------------------------------------------------------------

def _cinii_gate(ctx: Any) -> str | None:
    if not env_str(ctx, "FREEAGENT_CINII_APPID"):
        return ("appid 未設定: CiNii Research は利用登録（アプリケーションID）が必要です。"
                "https://support.nii.ac.jp/ja/cinii/api/developer で取得し、環境変数 FREEAGENT_CINII_APPID に設定してください"
                "（設定するまで HTTP は出しません）")
    return None


def _cinii_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://cir.nii.ac.jp/opensearch/all", {
        "q": literal_search(q), "format": "json", "count": limit,
        "appid": env_of(opts, "FREEAGENT_CINII_APPID")})


def _cinii_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in arr(obj(body).get("items"))[:limit]:
        if not isinstance(row, dict):
            continue
        title = plain(row.get("title"))
        page = str(obj(row.get("link")).get("@id") or row.get("@id") or "")
        ids = arr(row.get("dc:identifier"))
        doi = next((str(x.get("@value")) for x in ids if isinstance(x, dict) and x.get("@type") == "cir:DOI"), "")
        url = f"https://doi.org/{doi}" if doi else page
        if not title or not valid_url(url):
            continue
        creators = [str(c.get("@value")) for c in arr(row.get("dc:creator")) if isinstance(c, dict) and c.get("@value")]
        facts = [x for x in (plain(row.get("prism:publicationName")), ", ".join(creators[:3])) if x]
        out.append({"title": title, "url": url, "summary": " ".join(facts),
                    "year": str(row.get("prism:publicationDate") or "")[:4]})
    return out


# ---- crates ---------------------------------------------------------------

def _crates_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://crates.io/api/v1/crates", {"q": q, "per_page": limit})


def _crates_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in arr(obj(body).get("crates"))[:limit]:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        name = str(c["name"])
        out.append({"title": name, "url": f"https://crates.io/crates/{quote(name)}",
                    "summary": plain(c.get("description")), "year": str(c.get("updated_at") or "")[:4],
                    "version": str(c.get("max_stable_version") or c.get("max_version") or "")})
    return out


# ---- datacite -------------------------------------------------------------

async def _datacite_custom(ctx: Any, spec: SourceSpec, q: str, limit: int, lang: str,
                           opts: dict[str, Any]) -> dict[str, Any]:
    kind = str(opts.get("datacite_kind") or "all").strip().lower()
    if kind not in ("all", "arxiv", "dataset"):
        return {"items": [], "error": "datacite_kind は all / arxiv / dataset のいずれかです"}
    params: dict[str, Any] = {"query": literal_search(q), "sort": "relevance", "page[size]": limit}
    if kind == "arxiv":
        params["client-id"] = "arxiv.content"
    elif kind == "dataset":
        params["resource-type-id"] = "dataset"
    status, body = await fetch(ctx, spec, with_query("https://api.datacite.org/dois", params))
    if status != 200:
        return {"items": [], "error": f"HTTP {status}"}
    data = obj(body).get("data")
    if not isinstance(data, list):
        return {"items": [], "error": "DataCite の応答形式が不正です"}
    out: list[dict[str, Any]] = []
    for row in data[:limit]:
        a = obj(obj(row).get("attributes"))
        title = next((plain(t.get("title")) for t in arr(a.get("titles")) if isinstance(t, dict) and t.get("title")), "")
        doi = str(a.get("doi") or "")
        url = str(a.get("url") or "") or (f"https://doi.org/{doi}" if doi else "")
        if not title or not valid_url(url):
            continue
        summary = next((plain(d.get("description")) for d in arr(a.get("descriptions"))
                        if isinstance(d, dict) and d.get("descriptionType") == "Abstract"), "")
        out.append({"title": title, "url": url, "summary": summary, "doi": doi,
                    "year": str(a.get("publicationYear") or "")})
    return {"items": out}


# ---- devdocs --------------------------------------------------------------

async def _devdocs_custom(ctx: Any, spec: SourceSpec, q: str, limit: int, lang: str,
                          opts: dict[str, Any]) -> dict[str, Any]:
    doc = str(opts.get("doc") or "").strip().lower()
    out: list[dict[str, Any]] = []
    if doc:
        url = f"https://documents.devdocs.io/{quote(doc, safe='/~')}/index.json"
        status, body = await fetch(ctx, spec, url, budget_key="documents.devdocs.io/index")
        if status != 200:
            return {"items": [], "error": f"HTTP {status}"}
        entries = obj(body).get("entries") if isinstance(body, dict) else None
        ql = (q or "").lower()
        for e in arr(entries):
            if not isinstance(e, dict) or not e.get("name"):
                continue
            name = str(e["name"])
            if ql and ql not in name.lower():
                continue
            path = str(e.get("path") or "")
            out.append({"title": name, "url": f"https://devdocs.io/{doc}/{path}" if path else f"https://devdocs.io/{doc}",
                        "summary": str(e.get("type") or "")})
            if len(out) >= limit:
                break
        return {"items": out}
    status, body = await fetch(ctx, spec, "https://devdocs.io/docs.json", budget_key="devdocs.io/docs")
    if status != 200:
        return {"items": [], "error": f"HTTP {status}"}
    if not isinstance(body, list):
        return {"items": [], "error": "DevDocs の応答が JSON ではありません"}
    ql = (q or "").lower()
    for d in body:
        if not isinstance(d, dict) or not d.get("slug") or not d.get("name"):
            continue
        name, slug = str(d["name"]), str(d["slug"])
        if ql and ql not in name.lower() and ql not in slug.lower():
            continue
        version = str(d.get("version") or d.get("release") or "")
        out.append({"title": name, "url": f"https://devdocs.io/{slug}",
                    "summary": f"docset slug: {slug}" + (f"（{version}）" if version else "")})
        if len(out) >= limit:
            break
    return {"items": out}


# ---- doaj -----------------------------------------------------------------

def _doaj_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query(f"https://doaj.org/api/search/articles/{quote(literal_search(q))}", {"pageSize": limit})


def _doaj_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in arr(obj(body).get("results"))[:limit]:
        b = obj(obj(r).get("bibjson"))
        title = plain(b.get("title"))
        doi = next((str(i.get("id")) for i in arr(b.get("identifier"))
                    if isinstance(i, dict) and str(i.get("type") or "").lower() == "doi"), "")
        link = next((str(li.get("url")) for li in arr(b.get("link")) if isinstance(li, dict) and li.get("url")), "")
        url = f"https://doi.org/{doi}" if doi else link
        if not title or not valid_url(url):
            continue
        out.append({"title": title, "url": url, "summary": plain(b.get("abstract")), "year": str(b.get("year") or "")})
    return out


# ---- hfhub ----------------------------------------------------------------

def _hf_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://huggingface.co/api/models", {
        "search": q, "limit": limit, "sort": "downloads", "direction": -1, "full": "false"})


def _hf_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in (body if isinstance(body, list) else [])[:limit]:
        if not isinstance(row, dict):
            continue
        mid = str(row.get("id") or row.get("modelId") or "")
        if not mid:
            continue
        facts = [f"モデル {mid}"]
        if row.get("pipeline_tag"):
            facts.append("タスク " + str(row["pipeline_tag"]))
        if row.get("library_name"):
            facts.append("ライブラリ " + str(row["library_name"]))
        if isinstance(row.get("downloads"), int):
            facts.append(f"ダウンロード {row['downloads']}")
        if isinstance(row.get("likes"), int):
            facts.append(f"likes {row['likes']}")
        out.append({"title": mid, "url": f"https://huggingface.co/{quote(mid, safe='/~')}",
                    "summary": "／".join(facts), "year": str(row.get("createdAt") or "")[:4]})
    return out


# ---- hn -------------------------------------------------------------------

_HN_API = "https://hn.algolia.com/api/v1/search"


async def _hn_custom(ctx: Any, spec: SourceSpec, q: str, limit: int, lang: str,
                     opts: dict[str, Any]) -> dict[str, Any]:
    tags = ["comment", "story"] if opts.get("need_evidence") else ["story"]
    out: list[dict[str, Any]] = []
    errors: list[str] = []
    for tag in tags:
        url = with_query(_HN_API, {"query": q, "tags": tag, "hitsPerPage": limit})
        try:
            status, body = await fetch(ctx, spec, url, budget_key="hn.algolia.com/" + tag)
        except Exception as exc:  # noqa: BLE001 — 片方の失敗で全部落とさない
            errors.append(f"{tag}: {type(exc).__name__}")
            continue
        if status != 200:
            errors.append(f"{tag}: HTTP {status}")
            continue
        for h in arr(obj(body).get("hits")):
            if not isinstance(h, dict) or not h.get("objectID"):
                continue
            oid = str(h["objectID"])
            title = plain(h.get("title")) or plain(h.get("story_title"))
            body_text = plain(h.get("comment_text") or h.get("story_text"))
            if not title and not body_text:
                continue
            out.append({"title": title or body_text[:80], "url": f"https://news.ycombinator.com/item?id={quote(oid)}",
                        "summary": body_text, "identifier": oid,
                        "kind": "hn-comment" if tag == "comment" else "hn-story",
                        "year": str(h.get("created_at") or "")[:4]})
            if len(out) >= limit * 2:
                break
    items = out[:limit]
    return {"items": items, "error": "" if items else ("; ".join(errors) if errors else "")}


# ---- ia -------------------------------------------------------------------

def _ia_query(q: str) -> str:
    words = [w for w in q.split() if w]
    if not words:
        return ""
    return f"title:({words[0]})" if len(words) == 1 else "title:(" + " AND ".join(words) + ")"


def _ia_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    fields = ["identifier", "title", "creator", "year", "mediatype", "description", "downloads", "licenseurl"]
    return with_query("https://archive.org/advancedsearch.php", {
        "q": _ia_query(q), "rows": limit, "page": 1, "output": "json",
        "fl[]": fields, "sort[]": ["downloads desc"]})


def _ia_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    b = obj(body)
    if "response" not in b:
        raise ValueError("Internet Archive の検索が失敗しました: " + (str(b.get("error") or "応答形式が不正です")[:200]))
    out: list[dict[str, Any]] = []
    for d in arr(obj(b.get("response")).get("docs"))[:limit]:
        if not isinstance(d, dict) or not d.get("identifier"):
            continue
        ident = str(d["identifier"])
        desc = d.get("description")
        desc = " ".join(str(x) for x in desc) if isinstance(desc, list) else str(desc or "")
        out.append({"title": plain(d.get("title")) or ident, "url": f"https://archive.org/details/{quote(ident)}",
                    "summary": desc, "year": str(d.get("year") or ""),
                    "kind": str(d.get("mediatype") or "archive-item")})
    return out


# ---- ietf -----------------------------------------------------------------

def _ietf_terms(q: str) -> list[str]:
    return [w for w in re.split(r"[^\w./-]+", q) if len(w) >= 2]


def _ietf_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    stripped = q.strip()
    terms = _ietf_terms(q)
    number = (re.fullmatch(r"(?:rfc[\s-]*)?(\d{3,5})", stripped, re.I)
              or re.search(r"\brfc[\s-]*(\d{3,5})\b", stripped, re.I))
    if number:
        params: dict[str, Any] = {"format": "json", "limit": limit, "name": f"rfc{number.group(1)}"}
    elif re.fullmatch(r"draft-[a-z0-9-]+", stripped, re.I):
        params = {"format": "json", "limit": limit, "name__contains": stripped.lower()}
    else:
        term = max(terms, key=len) if terms else stripped
        params = {"format": "json", "limit": max(limit, min(limit * 5, 25)), "title__contains": term,
                  "type__in": "draft,rfc"}
    return with_query("https://datatracker.ietf.org/api/v1/doc/document/", params)


def _ietf_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in arr(obj(body).get("objects"))[:limit]:
        if not isinstance(r, dict) or not r.get("name") or not r.get("title"):
            continue
        num = r.get("rfc_number") if isinstance(r.get("rfc_number"), int) else 0
        out.append({"title": plain(r.get("title")),
                    "url": (f"https://datatracker.ietf.org/doc/rfc{num}/" if num else
                            f"https://datatracker.ietf.org/doc/{quote(str(r['name']))}/"),
                    "summary": plain(r.get("abstract")),
                    "identifier": f"RFC {num}" if num else str(r["name"]),
                    "kind": "RFC" if num else "Internet-Draft", "year": str(r.get("time") or "")[:4]})
    return out


# ---- inspirehep -----------------------------------------------------------

def _inspire_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://inspirehep.net/api/literature", {
        "q": q, "size": limit,
        "fields": "titles,dois,arxiv_eprints,earliest_date,authors,abstracts,citation_count"})


def _inspire_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for hit in arr(obj(obj(body).get("hits")).get("hits"))[:limit]:
        if not isinstance(hit, dict):
            continue
        meta = obj(hit.get("metadata"))
        title = next((plain(t.get("title")) for t in arr(meta.get("titles")) if isinstance(t, dict) and t.get("title")), "")
        if not title:
            continue
        doi = next((str(d.get("value")) for d in arr(meta.get("dois")) if isinstance(d, dict) and d.get("value")), "")
        rid = str(hit.get("id") or "")
        url = f"https://doi.org/{doi}" if doi else (f"https://inspirehep.net/literature/{quote(rid)}" if rid else "")
        if not valid_url(url):
            continue
        abstract = next((plain(a.get("value")) for a in arr(meta.get("abstracts")) if isinstance(a, dict) and a.get("value")), "")
        out.append({"title": title, "url": url, "summary": abstract, "year": str(meta.get("earliest_date") or "")[:4]})
    return out


# ---- librariesio ----------------------------------------------------------

def _libs_gate(ctx: Any) -> str | None:
    if not env_str(ctx, "FREEAGENT_LIBRARIESIO_KEY"):
        return ("API キー未設定: Libraries.io は無料の登録キーが必要です。https://libraries.io/account で取得し、"
                "環境変数 FREEAGENT_LIBRARIESIO_KEY に設定してください（設定するまで HTTP は出しません）")
    return None


def _libs_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://libraries.io/api/search", {
        "q": q, "per_page": limit, "api_key": env_of(opts, "FREEAGENT_LIBRARIESIO_KEY")})


def _libs_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in (body if isinstance(body, list) else [])[:limit]:
        if not isinstance(row, dict) or not row.get("name") or not row.get("platform"):
            continue
        name, platform = str(row["name"]), str(row["platform"])
        out.append({"title": f"{platform}/{name}",
                    "url": f"https://libraries.io/{quote(platform)}/{quote(name)}",
                    "summary": plain(row.get("description")), "version": str(row.get("latest_release_number") or ""),
                    "year": str(row.get("latest_release_published_at") or "")[:4]})
    return out


# ---- mdn ------------------------------------------------------------------

_MDN_LOCALES = {"en": "en-US", "zh": "zh-CN", "pt": "pt-BR"}


def _mdn_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    locale = (lang or "en-US").strip()
    locale = _MDN_LOCALES.get(locale.lower(), locale)
    return with_query("https://developer.mozilla.org/api/v1/search", {
        "q": q, "locale": locale, "size": limit, "sort": "relevance"})


def _mdn_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(body, dict):
        raise ValueError("MDN の応答が JSON ではありません")
    out: list[dict[str, Any]] = []
    for row in arr(body.get("documents")):
        if not isinstance(row, dict) or not row.get("title") or not row.get("mdn_url"):
            continue
        url = str(row["mdn_url"])
        if not valid_url(url):
            url = urllib.parse.urljoin("https://developer.mozilla.org/", url)
        out.append({"title": str(row["title"]), "url": url, "summary": plain(row.get("summary"))})
        if len(out) >= limit:
            break
    return out


# ---- npm ------------------------------------------------------------------

def _npm_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://registry.npmjs.org/-/v1/search", {"text": q, "size": limit})


def _npm_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in arr(obj(body).get("objects"))[:limit]:
        if not isinstance(row, dict):
            continue
        pkg = obj(row.get("package"))
        name = str(pkg.get("name") or "")
        if not name:
            continue
        links = obj(pkg.get("links"))
        out.append({"title": name,
                    "url": str(links.get("npm") or f"https://www.npmjs.com/package/{quote(name, safe='/@')}"),
                    "summary": plain(pkg.get("description")), "version": str(pkg.get("version") or ""),
                    "year": str(pkg.get("date") or "")[:4]})
    return out


# ---- nvd ------------------------------------------------------------------

def _nvd_interval(ctx: Any) -> float:
    return env_float(ctx, "FREEAGENT_NVD_INTERVAL", 0.6 if env_str(ctx, "FREEAGENT_NVD_API_KEY") else 6.0)


def _nvd_headers(ctx: Any) -> dict[str, str]:
    key = env_str(ctx, "FREEAGENT_NVD_API_KEY")
    return {"apiKey": key} if key else {}


def _nvd_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    m = re.search(r"\b(CVE-\d{4}-\d{4,7})\b", q, re.I)
    params = {"cveId": m.group(1).upper()} if m else {"keywordSearch": " ".join(q.split()), "resultsPerPage": limit}
    return with_query("https://services.nvd.nist.gov/rest/json/cves/2.0", params)


def _nvd_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in arr(obj(body).get("vulnerabilities"))[:limit]:
        cve = obj(obj(row).get("cve"))
        cid = str(cve.get("id") or "")
        if not cid:
            continue
        desc = next((str(d.get("value")) for d in arr(cve.get("descriptions"))
                     if isinstance(d, dict) and d.get("lang") == "en"), "")
        score, severity = "", ""
        metrics = obj(cve.get("metrics"))
        for key in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
            found = False
            for metric in arr(metrics.get(key)):
                data = obj(obj(metric).get("cvssData"))
                raw = data.get("baseScore")
                if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                    score, severity = str(raw), str(data.get("baseSeverity") or obj(metric).get("baseSeverity") or "")
                    found = True
                    break
            if found:
                break
        facts = [plain(desc)] + ([f"CVSS {score} ({severity})" if severity else f"CVSS {score}"] if score else [])
        out.append({"title": cid, "url": f"https://nvd.nist.gov/vuln/detail/{quote(cid)}",
                    "summary": "／".join(f for f in facts if f), "year": str(cve.get("published") or "")[:4]})
    return out


# ---- oeis -----------------------------------------------------------------

def _oeis_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://oeis.org/search", {"q": q, "fmt": "json"})


def _oeis_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = body if isinstance(body, list) else arr(obj(body).get("results"))
    out: list[dict[str, Any]] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        num = row.get("number") if isinstance(row.get("number"), int) else 0
        sid = f"A{num:06d}" if num else ""
        name = plain(row.get("name"))
        if not sid or not name:
            continue
        out.append({"title": f"{sid}: {name}", "url": f"https://oeis.org/{sid}",
                    "summary": plain(" ".join([name] + [str(c) for c in arr(row.get("comment"))[:2]])),
                    "identifier": sid})
    return out


# ---- openaire -------------------------------------------------------------

def _openaire_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://api.openaire.eu/graph/v3/research-products", {
        "search": q, "type": "publication", "pageSize": limit})


def _openaire_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = obj(body).get("results")
    if not isinstance(rows, list):
        raise ValueError("OpenAIRE の応答形式が不正です")
    out: list[dict[str, Any]] = []
    for row in rows[:limit]:
        if not isinstance(row, dict) or not row.get("mainTitle"):
            continue
        doi = next((str(p.get("value")) for p in arr(row.get("pids"))
                    if isinstance(p, dict) and p.get("scheme") == "doi"), "")
        urls = [str(u) for inst in arr(row.get("instances")) if isinstance(inst, dict) for u in arr(inst.get("urls"))
                if valid_url(str(u))]
        rid = str(row.get("id") or "")
        link = f"https://doi.org/{doi}" if doi else (urls[0] if urls else
                                                      (f"https://api.openaire.eu/graph/v3/research-products/{quote(rid)}" if rid else ""))
        if not valid_url(link):
            continue
        summary = " ".join(str(d) for d in arr(row.get("descriptions")) if isinstance(d, str))
        out.append({"title": plain(row["mainTitle"]), "url": link, "summary": summary,
                    "year": str(row.get("publicationDate") or "")[:4]})
    return out


# ---- openreview -----------------------------------------------------------

def _ov_value(content: dict[str, Any], key: str) -> Any:
    v = content.get(key)
    return v.get("value") if isinstance(v, dict) else v


def _openreview_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://api2.openreview.net/notes/search", {
        "term": " ".join(q.split()), "limit": limit, "source": "forum"})


def _openreview_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for note in arr(obj(body).get("notes"))[:limit]:
        if not isinstance(note, dict):
            continue
        content = obj(note.get("content"))
        title = " ".join(str(_ov_value(content, "title") or "").split())
        forum = str(note.get("forum") or note.get("id") or "")
        if not title or not forum:
            continue
        venue = " ".join(str(_ov_value(content, "venue") or "").split())
        ms = note.get("pdate") or note.get("cdate") or 0
        year = str(time.gmtime(ms / 1000).tm_year) if isinstance(ms, (int, float)) and ms else ""
        out.append({"title": title, "url": f"https://openreview.net/forum?id={quote(forum)}",
                    "summary": plain(_ov_value(content, "abstract")), "year": year, "venue": venue})
    return out


# ---- osv ------------------------------------------------------------------

_OSV_ECOSYSTEMS = ("PyPI", "npm", "crates.io", "Go", "Maven", "RubyGems", "NuGet", "Packagist", "Hex", "Pub")
_OSV_ID = re.compile(r"^(?:CVE-\d{4}-\d{4,7}|GHSA-(?:[0-9a-z]{4}-){2}[0-9a-z]{4}|[A-Z]{2,12}-\d{4}-\d{2,6}|[A-Z]{2,12}-\d{3,6})$", re.I)
_OSV_EMBEDDED = re.compile(r"\b(CVE-\d{4}-\d{4,7}|GHSA-(?:[0-9a-z]{4}-){2}[0-9a-z]{4})\b", re.I)


def _osv_extract(q: str) -> str:
    s = q.strip()
    candidate = s if _OSV_ID.match(s) else (m.group(1) if (m := _OSV_EMBEDDED.search(s)) else "")
    if not candidate:
        return ""
    if candidate.upper().startswith("CVE-"):
        return candidate.upper()
    if candidate.upper().startswith("GHSA-"):
        return "GHSA-" + candidate[5:].lower()
    return candidate


def _osv_item(row: dict[str, Any]) -> dict[str, Any] | None:
    vid = str(row.get("id") or "")
    if not vid:
        return None
    summary = plain(row.get("summary") or row.get("details"))
    packages = []
    for affected in arr(row.get("affected")):
        pkg = obj(obj(affected).get("package"))
        if pkg.get("name"):
            packages.append(f"{pkg.get('ecosystem', '')}/{pkg['name']}" if pkg.get("ecosystem") else str(pkg["name"]))
    severity = next((str(s.get("score")) for s in arr(row.get("severity")) if isinstance(s, dict) and s.get("score")), "")
    if not severity:
        severity = str(obj(row.get("database_specific")).get("severity") or "")
    pkgs = sorted(set(packages))[:6]
    full_summary = "／".join(x for x in (summary, ("影響パッケージ: " + ", ".join(pkgs[:4])) if pkgs else "") if x)
    return {"title": f"{vid}: {summary[:160]}" if summary else vid,
            "url": f"https://osv.dev/vulnerability/{quote(vid)}", "summary": full_summary,
            "identifier": vid, "severity": severity, "year": str(row.get("published") or "")[:4],
            "packages": pkgs}


async def _osv_custom(ctx: Any, spec: SourceSpec, q: str, limit: int, lang: str,
                      opts: dict[str, Any]) -> dict[str, Any]:
    vid = _osv_extract(q)
    rows: list[dict[str, Any]] = []
    if vid:
        status, body = await fetch(ctx, spec, f"https://api.osv.dev/v1/vulns/{quote(vid)}",
                                   budget_key="api.osv.dev/v1/vulns")
        if status != 200:
            return {"items": [], "error": f"HTTP {status}"}
        rows = [obj(body)]
    else:
        name = q.strip().split()[0] if q.strip() else ""
        if not name:
            return {"items": [], "error": "query は必須です"}
        payload = {"queries": [{"package": {"name": name, "ecosystem": eco}} for eco in _OSV_ECOSYSTEMS]}
        status, body = await fetch(ctx, spec, "https://api.osv.dev/v1/querybatch", payload=payload,
                                   budget_key="api.osv.dev/v1/querybatch")
        if status != 200:
            return {"items": [], "error": f"HTTP {status}"}
        ids: list[str] = []
        for res in arr(obj(body).get("results")):
            for v in arr(obj(res).get("vulns")):
                if isinstance(v, dict) and v.get("id") and str(v["id"]) not in ids:
                    ids.append(str(v["id"]))
        for one in ids[:limit]:
            st2, detail = await fetch(ctx, spec, f"https://api.osv.dev/v1/vulns/{quote(one)}",
                                      budget_key="api.osv.dev/v1/vulns")
            if st2 == 200:
                rows.append(obj(detail))
    items = [it for it in (_osv_item(r) for r in rows[:limit]) if it]
    return {"items": items}


# ---- qiita ----------------------------------------------------------------

def _qiita_token(ctx: Any) -> str:
    return env_str(ctx, "FREEAGENT_QIITA_TOKEN")


def _qiita_interval(ctx: Any) -> float:
    return 3.6 if _qiita_token(ctx) else 60.0


def _qiita_headers(ctx: Any) -> dict[str, str]:
    token = _qiita_token(ctx)
    return {"Authorization": f"Bearer {token}"} if token else {}


def _qiita_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://qiita.com/api/v2/items", {"query": q, "per_page": limit})


def _qiita_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in arr(body)[:limit]:
        if not isinstance(row, dict):
            continue
        title, url = plain(row.get("title")), str(row.get("url") or "")
        if not title or not valid_url(url):
            continue
        user = obj(row.get("user"))
        out.append({"title": title, "url": url, "summary": plain(row.get("rendered_body")),
                    "identifier": str(row.get("id") or ""), "year": str(row.get("created_at") or "")[:4],
                    "authors": [str(user["id"])] if user.get("id") else []})
    return out


# ---- ror ------------------------------------------------------------------

def _ror_id_valid(value: str) -> bool:
    m = re.fullmatch(r"https://ror[.]org/0([0-9a-hjkmnp-tv-z]{6})([0-9]{2})", value or "")
    if not m:
        return False
    alphabet = "0123456789abcdefghjkmnpqrstvwxyz"
    n = 0
    for ch in m.group(1):
        n = n * 32 + alphabet.index(ch)
    return int(m.group(2)) == 98 - ((n * 100) % 97)


def _ror_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://api.ror.org/v2/organizations", {"query": q})


def _ror_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    items = obj(body).get("items")
    if not isinstance(items, list):
        raise ValueError("ROR items は配列ではありません")
    out: list[dict[str, Any]] = []
    for row in items[:limit]:
        if not isinstance(row, dict):
            continue
        names = [n for n in arr(row.get("names")) if isinstance(n, dict)]
        title = next((plain(n.get("value")) for n in names if "ror_display" in arr(n.get("types"))), "")
        link = str(row.get("id") or "")
        if not title or not _ror_id_valid(link):
            continue
        facts: list[str] = []
        types = [str(v) for v in arr(row.get("types")) if isinstance(v, str)]
        countries = [str(obj(obj(l).get("geonames_details")).get("country_name") or "") for l in arr(row.get("locations"))]
        if types:
            facts.append("機関種別: " + ", ".join(types))
        if any(countries):
            facts.append("国: " + ", ".join(dict.fromkeys(c for c in countries if c)))
        if row.get("status"):
            facts.append("状態: " + str(row["status"]))
        if isinstance(row.get("established"), int):
            facts.append(f"設立年（出版年ではない）: {row['established']}")
        out.append({"title": title, "url": link, "summary": "; ".join(facts), "identifier": link})
    return out


# ---- swh ------------------------------------------------------------------

def _swh_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query(f"https://archive.softwareheritage.org/api/1/origin/search/{quote(q.strip())}/", {"limit": limit})


def _swh_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in arr(body)[:limit]:
        if not isinstance(row, dict) or not row.get("url"):
            continue
        origin = str(row["url"])
        scheme = urllib.parse.urlsplit(origin).scheme.lower()
        url = origin if scheme in ("http", "https") else (
            "https://archive.softwareheritage.org/browse/origin/?origin_url=" + quote(origin))
        visits = [str(v) for v in arr(row.get("visit_types")) if isinstance(v, str)]
        facts = [f"アーカイブ済み origin: {origin}"] + (["取得方式 " + ", ".join(visits[:3])] if visits else [])
        out.append({"title": origin, "url": url, "summary": "／".join(facts)})
    return out


# ---- terraform ------------------------------------------------------------

def _terraform_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://registry.terraform.io/v1/modules/search", {"q": " ".join(q.split()), "limit": limit})


def _terraform_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in arr(obj(body).get("modules"))[:limit]:
        if not isinstance(row, dict):
            continue
        ns, name, provider = str(row.get("namespace") or ""), str(row.get("name") or ""), str(row.get("provider") or "")
        if not (ns and name and provider):
            continue
        facts = [plain(row.get("description"))]
        if isinstance(row.get("downloads"), int):
            facts.append(f"ダウンロード {row['downloads']}")
        out.append({"title": f"{ns}/{name}/{provider}",
                    "url": f"https://registry.terraform.io/modules/{quote(ns)}/{quote(name)}/{quote(provider)}",
                    "summary": "／".join(f for f in facts if f)})
    return out


# ---- zbmath ---------------------------------------------------------------

def _zbmath_gate(ctx: Any) -> str | None:
    if not env_on(ctx, "FREEAGENT_ZBMATH_ACK"):
        return ("規約未同意: zbMATH Open API は利用規約への同意が前提です（FIZ Karlsruhe・データは CC BY-SA 4.0）。"
                "https://static.zbmath.org/legal/api-terms-and-conditions.html を読み、同意する場合だけ "
                "FREEAGENT_ZBMATH_ACK=1 を設定してください（設定するまで HTTP は出しません）")
    return None


def _zbmath_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://api.zbmath.org/v1/document/_search", {
        "search_string": literal_search(q), "results_per_page": limit})


def _zbmath_title(row: dict[str, Any]) -> str:
    t = row.get("title")
    if isinstance(t, dict):
        return " : ".join(str(t.get(k)) for k in ("title", "subtitle", "addition") if t.get(k))
    return str(t or "")


def _zbmath_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in arr(obj(body).get("result"))[:limit]:
        if not isinstance(row, dict):
            continue
        title, url = plain(_zbmath_title(row)), str(row.get("zbmath_url") or "")
        if not title or not valid_url(url):
            continue
        facts: list[str] = []
        src = obj(row.get("source"))
        if src.get("source"):
            facts.append(plain(src["source"]))
        kw = [str(k) for k in arr(row.get("keywords")) if isinstance(k, str)]
        if kw:
            facts.append("キーワード " + ", ".join(kw[:6]))
        review = " ".join(str(e.get("text")) for e in arr(row.get("editorial_contributions"))
                          if isinstance(e, dict) and e.get("text") and "unavailable" not in str(e["text"]).lower())
        if review:
            facts.append("レビュー " + plain(review))
        out.append({"title": title, "url": url, "summary": "／".join(facts),
                    "identifier": str(row.get("identifier") or ""), "year": str(row.get("year") or "")})
    return out


# ---- zenodo ---------------------------------------------------------------

def _zenodo_url(q: str, limit: int, lang: str, opts: dict[str, Any]) -> str:
    return with_query("https://zenodo.org/api/records", {"q": literal_search(q), "size": limit, "sort": "bestmatch"})


def _zenodo_parse(body: Any, limit: int, lang: str, opts: dict[str, Any]) -> list[dict[str, Any]]:
    rows = obj(obj(body).get("hits")).get("hits")
    if not isinstance(rows, list):
        raise ValueError("Zenodo hits.hits は配列ではありません")
    out: list[dict[str, Any]] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        meta = obj(row.get("metadata"))
        title = plain(meta.get("title"))
        if not title:
            continue
        doi = str(row.get("doi") or meta.get("doi") or "")
        link = str(obj(row.get("links")).get("self_html") or "") or (f"https://doi.org/{doi}" if doi else "")
        if not valid_url(link):
            continue
        desc = " ".join(str(meta.get(k)) for k in ("description", "notes") if meta.get(k))
        out.append({"title": title, "url": link, "summary": plain(desc), "doi": doi,
                    "year": str(meta.get("publication_date") or "")[:4]})
    return out


EXTRA_SOURCES: list[SourceSpec] = [
    SourceSpec("cinii", _cinii_url, _cinii_parse, interval_s=2.0, gate=_cinii_gate, notes="CiNii Research（要 FREEAGENT_CINII_APPID）"),
    SourceSpec("crates", _crates_url, _crates_parse, interval_s=1.01, notes="crates.io クレート検索"),
    SourceSpec("datacite", custom=_datacite_custom, interval_s=0.61, notes="DataCite DOI メタデータ（datacite_kind: all/arxiv/dataset）"),
    SourceSpec("devdocs", custom=_devdocs_custom, interval_s=1.0, notes="DevDocs の docset 一覧・API 索引（doc で docset slug）"),
    SourceSpec("doaj", _doaj_url, _doaj_parse, interval_s=0.51, notes="DOAJ オープンアクセス記事（抄録つき）"),
    SourceSpec("hfhub", _hf_url, _hf_parse, interval_s=1.0, notes="Hugging Face Hub のモデル検索"),
    SourceSpec("hn", custom=_hn_custom, interval_s=0.4, notes="Hacker News（Algolia）。grounded ではコメントも検索"),
    SourceSpec("ia", _ia_url, _ia_parse, interval_s=1.0, precheck=lambda q: ("Internet Archive のメタデータ検索は日本語（CJK）クエリを受け付けません。英語の語に直してください" if re.search(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]", q or "") else None), notes="Internet Archive アイテム検索（英語の語）"),
    SourceSpec("ietf", _ietf_url, _ietf_parse, interval_s=1.0, notes="IETF RFC / Internet-Draft（番号・draft 名・タイトル語）"),
    SourceSpec("inspirehep", _inspire_url, _inspire_parse, interval_s=1.0, notes="INSPIRE-HEP 素粒子物理文献"),
    SourceSpec("librariesio", _libs_url, _libs_parse, interval_s=1.0, gate=_libs_gate, notes="Libraries.io パッケージ横断（要 FREEAGENT_LIBRARIESIO_KEY）"),
    SourceSpec("mdn", _mdn_url, _mdn_parse, interval_s=1.0, notes="MDN Web Docs"),
    SourceSpec("npm", _npm_url, _npm_parse, interval_s=1.0, notes="npm レジストリのパッケージ検索"),
    SourceSpec("nvd", _nvd_url, _nvd_parse, interval_s=_nvd_interval, headers=_nvd_headers, precheck=_cjk_gate("nvd", "英語の語か CVE 番号で引いてください"), notes="NVD の CVE（キーワード or CVE 番号。FREEAGENT_NVD_API_KEY）"),
    SourceSpec("oeis", _oeis_url, _oeis_parse, interval_s=1.0, notes="OEIS 整数列"),
    SourceSpec("openaire", _openaire_url, _openaire_parse, interval_s=60.1, notes="OpenAIRE Graph 論文（匿名枠 60/h）"),
    SourceSpec("openreview", _openreview_url, _openreview_parse, interval_s=1.0, precheck=_cjk_gate("openreview", "日本語で調べるなら wikipedia / wikidata / qiita を指定してください"), notes="OpenReview 会議論文"),
    SourceSpec("osv", custom=_osv_custom, interval_s=0.5, notes="OSV.dev 脆弱性（パッケージ名 or CVE/GHSA/PYSEC 等の ID）"),
    SourceSpec("qiita", _qiita_url, _qiita_parse, interval_s=_qiita_interval, headers=_qiita_headers, notes="Qiita 日本語技術記事（未認証は 1 回/分。FREEAGENT_QIITA_TOKEN）"),
    SourceSpec("ror", _ror_url, _ror_parse, interval_s=6.1, notes="ROR 研究機関（ID はチェックディジット検証）"),
    SourceSpec("swh", _swh_url, _swh_parse, interval_s=1.0, notes="Software Heritage の origin（リポジトリ）"),
    SourceSpec("terraform", _terraform_url, _terraform_parse, interval_s=1.0, precheck=_cjk_gate("terraform", "英語の語（aws vpc 等）で引いてください"), notes="Terraform Registry モジュール"),
    SourceSpec("zbmath", _zbmath_url, _zbmath_parse, interval_s=1.0, gate=_zbmath_gate, precheck=_cjk_gate("zbmath", "英語の語で引いてください"), notes="zbMATH Open 数学文献（要 FREEAGENT_ZBMATH_ACK=1）"),
    SourceSpec("zenodo", _zenodo_url, _zenodo_parse, interval_s=2.01, notes="Zenodo レコード（メタデータ）"),
]
