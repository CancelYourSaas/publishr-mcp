"""Shared helpers for the native CMS publishers."""

import logging
import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from passiveranker_core.publishers.wordpress._common import verify_ssl
from passiveranker_core.safe_url import safe_request

logger = logging.getLogger(__name__)


def integration_meta(integration: Dict) -> Dict:
    meta = integration.get("meta") or {}
    return meta if isinstance(meta, dict) else {}


def bearer_token(integration: Dict) -> str:
    """The integration's api_key (or access_token), stripped."""
    for key in ("access_token", "api_key"):
        val = integration.get(key)
        if val and str(val).strip():
            return str(val).strip()
    return ""


def site_origin(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if not raw.startswith("http"):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def html_to_plaintext(html: str, limit: int = 0) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def download_bytes(url: str, timeout: int = 60) -> Optional[Tuple[bytes, str]]:
    if not url:
        return None
    try:
        resp = safe_request('GET', url, timeout=timeout, verify=verify_ssl())
        if resp.status_code != 200:
            logger.warning("Image download failed %s: %s", resp.status_code, url[:120])
            return None
        ctype = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip()
        return resp.content, ctype
    except Exception as exc:
        logger.warning("Image download error: %s", exc)
        return None


def article_fields(article: Dict[str, Any]) -> Dict[str, Any]:
    title = str(article.get("title") or "").strip()
    content = str(article.get("content") or "")
    slug = str(article.get("slug") or "").strip()
    excerpt = str(
        article.get("excerpt")
        or article.get("meta_description")
        or html_to_plaintext(content, 280)
    ).strip()
    meta_description = str(article.get("meta_description") or excerpt).strip()
    featured = article.get("featured_image") if isinstance(article.get("featured_image"), dict) else {}
    featured_url = (
        article.get("featured_image_url")
        or (featured or {}).get("url")
        or (featured or {}).get("thumbnail_url")
        or ""
    )
    featured_alt = (
        article.get("featured_image_alt")
        or (featured or {}).get("alt_text")
        or title
    )
    return {
        "title": title,
        "content": content,
        "slug": slug,
        "excerpt": excerpt,
        "meta_description": meta_description,
        "featured_image_url": str(featured_url).strip(),
        "featured_image_alt": str(featured_alt).strip(),
        "target_keyword": str(article.get("target_keyword") or article.get("keyword") or "").strip(),
        "tags": article.get("tags") or [],
        "categories": article.get("categories") or [],
    }
