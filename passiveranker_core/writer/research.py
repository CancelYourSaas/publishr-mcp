"""
Live search research for one keyword, fed to the writing prompt (prompt.research_prompt_section).

fetch_serp_dataforseo: Google top results, "People also ask" and related searches (one API call,
about $0.002). fetch_headings: the H2/H3 outline of the top pages, so the article covers what
ranks and adds what is missing. Credentials are arguments: the core never reads billing state.
"""

import concurrent.futures as cf
import logging
import re
from typing import Dict, List, Optional

import requests
from urllib.parse import urlparse
from bs4 import BeautifulSoup

from passiveranker_core.safe_url import safe_request

logger = logging.getLogger(__name__)

DATAFORSEO_SERP_URL = "https://api.dataforseo.com/v3/serp/google/organic/live/advanced"
# Sites whose pages are user content or walled, so their headings say nothing about the topic.
# Sites whose pages have no useful outline (or block bots). Matched against host labels, so amazon.co.uk counts.
SKIP_OUTLINE_SITES = {"reddit", "quora", "youtube", "facebook", "instagram", "tiktok", "pinterest", "x", "twitter",
                      "linkedin", "amazon"}


def parse_dataforseo_serp(body: Dict) -> Dict:
    """Pull top results, questions and related searches out of a DataForSEO advanced SERP response."""
    results: List[Dict] = []
    questions: List[str] = []
    related: List[str] = []
    tasks = body.get("tasks") or []
    items = []
    for task in tasks:
        for res in task.get("result") or []:
            items.extend(res.get("items") or [])
    for item in items:
        kind = item.get("type")
        if kind == "organic" and item.get("url"):
            results.append({
                "title": (item.get("title") or "").strip(),
                "url": item["url"],
                "snippet": (item.get("description") or "").strip(),
            })
        elif kind == "people_also_ask":
            for q in item.get("items") or []:
                title = (q.get("title") or "").strip()
                if title:
                    questions.append(title)
        elif kind == "related_searches":
            related.extend(str(x).strip() for x in item.get("items") or [] if str(x).strip())
    cost = sum(float(t.get("cost") or 0) for t in tasks)
    return {
        "results": results[:10],
        "questions": list(dict.fromkeys(questions))[:8],
        "related": list(dict.fromkeys(related))[:10],
        "cost_usd": round(cost, 5),
    }


def fetch_serp_dataforseo(
    keyword: str,
    *,
    login: str,
    password: str,
    location_name: str = "United States",
    language_code: str = "en",
    depth: int = 10,
    timeout: int = 30,
    tag: str = "",
) -> Dict:
    """One live Google SERP call. Raises on HTTP or API errors so the caller can log the spend."""
    task = {
        "keyword": keyword,
        "location_name": location_name,
        "language_code": language_code,
        "depth": depth,
        "device": "desktop",
    }
    if tag:  # DataForSEO echoes it back; lets several products share one key and still split the spend
        task["tag"] = tag
    resp = requests.post(
        DATAFORSEO_SERP_URL,
        auth=(login, password),
        json=[task],
        timeout=timeout,
    )
    resp.raise_for_status()
    body = resp.json()
    task = (body.get("tasks") or [{}])[0]
    if task.get("status_code") and int(task["status_code"]) >= 40000:
        raise RuntimeError(f"DataForSEO error {task.get('status_code')}: {task.get('status_message')}")
    return parse_dataforseo_serp(body)


def extract_headings(html: str, limit: int = 15) -> List[str]:
    """H2/H3 texts of the main content, minus navigation, footer and boilerplate headings."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["nav", "footer", "header", "aside", "script", "style", "form"]):
        tag.decompose()
    out: List[str] = []
    for h in soup.find_all(["h2", "h3"]):
        text = re.sub(r"\s+", " ", h.get_text(" ", strip=True)).strip()
        if 3 <= len(text) <= 120 and not re.search(
            r"(?i)^(related|share|comments?|leave a reply|subscribe|newsletter|you may also like|recent posts|"
            r"popular|categories|tags|about the author|table of contents|contents)\b", text
        ):
            out.append(text)
    return list(dict.fromkeys(out))[:limit]


def _headings_for(url: str, timeout: int) -> List[str]:
    resp = safe_request("GET", url, timeout=timeout, stream=True, headers={
        "User-Agent": "Mozilla/5.0 (compatible; PassiveRankerResearch/1.0)",
        "Accept": "text/html",
    })
    try:
        if resp.status_code != 200 or "html" not in resp.headers.get("Content-Type", ""):
            return []
        body = resp.raw.read(2_000_000, decode_content=True) or b""
        return extract_headings(body.decode(resp.encoding or "utf-8", errors="replace"))
    finally:
        resp.close()


def fetch_headings(urls: List[str], max_pages: int = 5, timeout: int = 8) -> Dict[str, List[str]]:
    """Outline of up to max_pages top results. Failures are skipped: research is best effort."""
    def skip(u: str) -> bool:
        return bool(SKIP_OUTLINE_SITES & set((urlparse(u).hostname or "").lower().split(".")[:-1]))

    picked = [u for u in urls if not skip(u)][:max_pages]
    out: Dict[str, List[str]] = {}
    ex = cf.ThreadPoolExecutor(max_workers=max(1, len(picked)))
    futures = {ex.submit(_headings_for, u, timeout): u for u in picked}
    try:
        done = list(cf.as_completed(futures, timeout=timeout * 3))
    except cf.TimeoutError:  # slow pages: use what finished, don't wait for the rest
        done = [f for f in futures if f.done()]
    ex.shutdown(wait=False, cancel_futures=True)
    for fut in done:
        try:
            headings = fut.result()
        except Exception as exc:  # blocked, timeout, SSRF refusal: skip that page
            logger.info("research: no outline for %s (%s)", futures[fut], exc)
            continue
        if headings:
            out[futures[fut]] = headings
    return out


def build_research(
    keyword: str,
    *,
    login: str,
    password: str,
    location_name: str = "United States",
    language_code: str = "en",
    with_headings: bool = True,
    tag: str = "",
) -> Dict:
    """SERP data plus page outlines, in the shape research_prompt_section expects."""
    research = fetch_serp_dataforseo(
        keyword, login=login, password=password, location_name=location_name, language_code=language_code, tag=tag
    )
    if with_headings and research["results"]:
        outlines = fetch_headings([r["url"] for r in research["results"]])
        for r in research["results"]:
            if r["url"] in outlines:
                r["headings"] = outlines[r["url"]]
    return research
