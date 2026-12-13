"""
Remove outbound links that point at pages that don't exist.

The model writes citation URLs from memory, and about one in five deep links 404s. Each external
URL gets one request through the SSRF guard. Only clear failures count as dead (404 or 410 on GET,
a host that doesn't resolve twice, refused): 401/403/429, resets and redirect loops usually mean bot
blocking, so those links stay. If most links fail and a known-good site fails too, the network is down and all stay.
"""

import concurrent.futures as cf
import html
import logging
import re
import time
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from passiveranker_core.safe_url import safe_request

logger = logging.getLogger(__name__)

DEAD_STATUS = {404, 410}
CANARY_URL = "https://www.wikipedia.org/"
_UA = {"User-Agent": "Mozilla/5.0 (compatible; PassiveRankerLinkCheck/1.0)"}


def _host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


# safe_request refusals that mean the URL must never be published, whatever the network says.
_NEVER_PUBLISH = ("disallowed address", "host is not allowed", "must use http", "must include a hostname")


def _status(url: str, timeout: int) -> int:
    resp = safe_request("HEAD", url, timeout=timeout, headers=_UA, max_redirects=6)
    if resp.status_code in DEAD_STATUS or resp.status_code in (400, 403, 405, 501) or resp.status_code >= 500:
        # Many servers mishandle HEAD (some even 404 it); a GET has the final say.
        resp = safe_request("GET", url, timeout=timeout, headers=_UA, stream=True, max_redirects=6)
        resp.close()
    return resp.status_code


def is_dead(url: str, timeout: int = 8, _retry: bool = True) -> bool:
    """True only when the page clearly doesn't exist. Unknown outcomes keep the link."""
    url = html.unescape(url)  # hrefs come HTML-escaped (&amp;)
    try:
        return _status(url, timeout) in DEAD_STATUS
    except ValueError as exc:
        msg = str(exc)
        if any(m in msg for m in _NEVER_PUBLISH):
            return True
        if msg.startswith("Could not resolve host"):
            if _retry:  # one retry so a DNS hiccup doesn't count as a missing site
                time.sleep(1)
                return is_dead(url, timeout, _retry=False)
            return True
        return False  # redirect loop etc.: often a cookie wall, not a dead page
    except Exception as exc:
        return "refused" in str(exc).lower()  # nothing listens there; resets and timeouts stay


def external_urls(content: str, site_url: Optional[str] = None) -> List[str]:
    own = _host(site_url) if site_url else ""
    urls = re.findall(r'<a\b[^>]*\bhref="(https?://[^"]+)"', content or "", re.I)
    return list(dict.fromkeys(u for u in urls if not own or _host(u) != own))


def _remove_dead_from_sources_section(content: str, dead: set) -> str:
    """Inside the Sources section, drop list items that cite a dead URL; drop the section if empty."""
    m = re.search(r"(<h2[^>]*>\s*(?:sources|references|källor|quellen|fuentes|sources et références)\s*</h2>)(.*?)(?=<h2\b|\Z)",
                  content, re.I | re.S)
    if not m:
        return content
    body = m.group(2)
    for url in dead:
        body = re.sub(r"<li\b[^>]*>(?:(?!</li>).)*?[\"']" + re.escape(url) + r"[\"'](?:(?!</li>).)*?</li>\s*", "", body,
                      flags=re.I | re.S)
    if not re.search(r"<li\b", body, re.I):
        return content[:m.start()] + content[m.end():]
    return content[:m.start(2)] + body + content[m.end(2):]


def unwrap_links(content: str, dead: set) -> str:
    for url in dead:
        content = re.sub(r'<a\b[^>]*\bhref="' + re.escape(url) + r'"[^>]*>(.*?)</a>', r"\1", content, flags=re.I | re.S)
    return content


def verify_links(
    content: str,
    sources: Optional[List[Dict]] = None,
    *,
    site_url: Optional[str] = None,
    timeout: int = 8,
    checker: Callable[[str], bool] = None,
) -> Tuple[str, List[Dict], List[str]]:
    """Check every external link and source. Returns (content, sources, dead_urls)."""
    sources = list(sources or [])
    urls = list(dict.fromkeys(external_urls(content, site_url) + [s["url"] for s in sources if s.get("url")]))
    if not urls:
        return content, sources, []
    check = checker or (lambda u: is_dead(u, timeout))
    with cf.ThreadPoolExecutor(max_workers=min(8, len(urls))) as ex:
        verdicts = dict(zip(urls, ex.map(check, urls)))
    dead = {u for u, d in verdicts.items() if d}
    if not dead:
        return content, sources, []
    if len(dead) * 2 > len(urls) and check(CANARY_URL):
        # A network outage looks like "everything is dead": if a known-good site fails too, keep all links.
        logger.warning("link check: %d of %d links and the canary failed; keeping all", len(dead), len(urls))
        return content, sources, []
    logger.info("link check: removing %d dead link(s): %s", len(dead), sorted(dead))
    content = unwrap_links(_remove_dead_from_sources_section(content, dead), dead)
    sources = [s for s in sources if s.get("url") not in dead]
    return content, sources, sorted(dead)
