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
    host = (urlparse(site_origin(url)).hostname or "").lower()
    if host.endswith(".myshopify.com"):
        return host
    # Allow bare shop name
    if host and "." not in host:
        return f"{host}.myshopify.com"
    return ""


def _headers(token: str) -> Dict[str, str]:
    return {
        "X-Shopify-Access-Token": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _get_or_create_blog(base: str, token: str, preferred_id: Optional[str] = None) -> Dict:
    """The blog to publish to ({'id', 'handle'}). Raises ValueError with a readable reason."""
    if preferred_id:
        try:
            blog_id = int(str(preferred_id).split("/")[-1])
        except ValueError:
            raise ValueError("Shopify blog id must be a number or a gid ending in one")
        resp = safe_request('GET', f"{base}/blogs/{blog_id}.json", headers=_headers(token), timeout=30)
        _check_auth(resp)
        if resp.status_code != 200:
            raise ValueError(f"Could not read Shopify blog {blog_id}: HTTP {resp.status_code}")
        return (resp.json() or {}).get("blog") or {"id": blog_id}

    resp = safe_request('GET', f"{base}/blogs.json", headers=_headers(token), timeout=30)
    _check_auth(resp)
    if resp.status_code != 200:
        raise ValueError(f"Could not list Shopify blogs: HTTP {resp.status_code}")
    blogs = (resp.json() or {}).get("blogs") or []
    if blogs:
        return blogs[0]

    # Create a default blog
    create = safe_request(
        'POST', f"{base}/blogs.json", headers=_headers(token), json={"blog": {"title": "News"}}, timeout=30
    )
    if create.status_code in (200, 201):
        return create.json()["blog"]
    raise ValueError(f"Could not create a Shopify blog: HTTP {create.status_code}")


def _check_auth(resp) -> None:
    if resp.status_code in (401, 403):
        raise ValueError(f"Shopify rejected the access token (HTTP {resp.status_code}): check the token and its blog scopes")


def publish_article(
    integration: Dict,
    article: Dict,
    status: str = "draft",
) -> Tuple[bool, Optional[str], Dict]:
    token = bearer_token(integration)
    shop = _shop_domain(integration.get("url") or "")
    if not token or not shop:
        return False, None, {"error": "Shopify requires a .myshopify.com shop domain and access_token/api_key"}

    fields = article_fields(article)
    meta = integration_meta(integration)
    base = f"https://{shop}/admin/api/2024-10"
    try:
        blog = _get_or_create_blog(base, token, meta.get("blog_id"))
    except ValueError as exc:
        return False, None, {"error": str(exc)}
    blog_id = int(blog["id"])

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
    # The Admin API returns no URL: build it from the blog handle (a custom storefront domain may differ)
    post_url = f"https://{shop}/blogs/{blog.get('handle') or blog_id}/{handle}"
    return True, post_url, {"id": data.get("id"), "blog_id": blog_id, "handle": handle}


def test_connection(integration: Dict) -> Tuple[bool, str]:
    """Read the shop record with the token. Nothing is written."""
    token = bearer_token(integration)
    shop = _shop_domain(integration.get("url") or "")
    if not token or not shop:
        return False, "Shopify requires a .myshopify.com shop domain and access_token/api_key"
    try:
        resp = safe_request('GET', f"https://{shop}/admin/api/2024-10/shop.json", headers=_headers(token), timeout=30)
    except (ValueError, requests.RequestException) as exc:
        return False, str(exc)
    return (True, "") if resp.status_code == 200 else (False, f"Shopify returned HTTP {resp.status_code}")
