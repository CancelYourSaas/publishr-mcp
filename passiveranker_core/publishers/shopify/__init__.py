"""
Shopify Admin API publisher (custom app access token).

Credentials:
  url          : shop domain, e.g. my-shop.myshopify.com (or just my-shop)
  access_token : Admin API access token (or api_key)
  meta.blog_id : optional blog GID/id (defaults to the first blog, created if none exists)
"""

import logging
import re
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

import requests

from passiveranker_core.publishers._common import (
    article_fields,
    bearer_token,
    integration_meta,
    site_origin,
)
from passiveranker_core.safe_url import safe_request

logger = logging.getLogger(__name__)


def _shop_domain(url: str) -> str:
    host = urlparse(site_origin(url)).netloc.lower()
    if host.endswith(".myshopify.com"):
        return host
    # Allow bare shop name
    if host and "." not in host:
        return f"{host}.myshopify.com"
    return host


def _headers(token: str) -> Dict[str, str]:
    return {
        "X-Shopify-Access-Token": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _get_or_create_blog(base: str, token: str, preferred_id: Optional[str] = None) -> Optional[int]:
    if preferred_id:
        try:
            return int(str(preferred_id).split("/")[-1])
        except ValueError:
            pass

    resp = safe_request('GET', f"{base}/blogs.json", headers=_headers(token), timeout=30)
    if resp.status_code != 200:
        logger.error("Shopify list blogs failed: %s %s", resp.status_code, resp.text[:300])
        return None
    blogs = (resp.json() or {}).get("blogs") or []
    if blogs:
        return int(blogs[0]["id"])

    # Create a default blog
    create = safe_request(
        'POST', f"{base}/blogs.json", headers=_headers(token), json={"blog": {"title": "News"}}, timeout=30
    )
    if create.status_code in (200, 201):
        return int(create.json()["blog"]["id"])
    logger.error("Shopify create blog failed: %s %s", create.status_code, create.text[:300])
    return None


def publish_article(
    integration: Dict,
    article: Dict,
    status: str = "draft",
) -> Tuple[bool, Optional[str], Dict]:
    token = bearer_token(integration)
    shop = _shop_domain(integration.get("url") or "")
    if not token or not shop:
        return False, None, {"error": "Shopify requires shop URL and access_token/api_key"}

    fields = article_fields(article)
    meta = integration_meta(integration)
    base = f"https://{shop}/admin/api/2024-10"
    blog_id = _get_or_create_blog(base, token, meta.get("blog_id"))
    if not blog_id:
        return False, None, {"error": "Could not resolve Shopify blog id"}

    published = status in ("publish", "published", "public")
    article_payload = {
        "title": fields["title"],
        "body_html": fields["content"],
        "summary_html": f"<p>{fields['excerpt']}</p>" if fields["excerpt"] else "",
        "published": published,
        "tags": ", ".join(fields["tags"]) if isinstance(fields["tags"], list) else str(fields["tags"] or ""),
    }
    if fields["slug"]:
        article_payload["handle"] = re.sub(r"[^a-z0-9-]+", "-", fields["slug"].lower()).strip("-")
    if fields["featured_image_url"].startswith("http"):
        article_payload["image"] = {"src": fields["featured_image_url"], "alt": fields["featured_image_alt"]}

    resp = safe_request(
        'POST',
        f"{base}/blogs/{blog_id}/articles.json",
        headers=_headers(token),
        json={"article": article_payload},
        timeout=60,
    )
    if resp.status_code not in (200, 201):
        return False, None, {
            "error": f"Shopify article create failed: {resp.status_code}",
            "raw": resp.text[:800],
        }

    data = resp.json().get("article") or {}
    handle = data.get("handle") or ""
    # Public blog URL shape
    post_url = data.get("url") or f"https://{shop}/blogs/news/{handle}"
    return True, post_url, {"id": data.get("id"), "blog_id": blog_id, "handle": handle}


def test_connection(integration: Dict) -> Tuple[bool, str]:
    """Read the shop record with the token. Nothing is written."""
    token = bearer_token(integration)
    shop = _shop_domain(integration.get("url") or "")
    if not token or not shop:
        return False, "Shopify requires shop URL and access_token/api_key"
    try:
        resp = safe_request('GET', f"https://{shop}/admin/api/2024-10/shop.json", headers=_headers(token), timeout=30)
    except (ValueError, requests.RequestException) as exc:
        return False, str(exc)
    return (True, "") if resp.status_code == 200 else (False, f"Shopify returned HTTP {resp.status_code}")
