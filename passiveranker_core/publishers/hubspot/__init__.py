"""
HubSpot CMS / blog publisher.

Credentials:
  access_token / api_key: Private app token
  meta.content_group_id : optional blog id

If blog write is unavailable on free CRM (Content Hub required), returns a clear
error (paid_wall) so callers can use the webhook platform instead.
"""

import logging
from typing import Dict, Optional, Tuple

import requests

from passiveranker_core.publishers._common import (
    article_fields,
    bearer_token,
    integration_meta,
)
from passiveranker_core.safe_url import safe_request

logger = logging.getLogger(__name__)


def _headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _resolve_content_group(token: str, preferred: Optional[str]) -> Optional[str]:
    if preferred:
        return str(preferred)
    resp = safe_request("GET", "https://api.hubapi.com/cms/v3/blogs", headers=_headers(token), timeout=30)
    if resp.status_code == 403:
        return None
    if resp.status_code != 200:
        logger.warning("HubSpot list blogs: %s %s", resp.status_code, resp.text[:200])
        return None
    results = (resp.json() or {}).get("results") or (resp.json() or {}).get("objects") or []
    if not results:
        # Try legacy
        legacy = safe_request(
            "GET", "https://api.hubapi.com/content/api/v2/blogs", headers=_headers(token), timeout=30
        )
        if legacy.status_code == 200:
            blogs = legacy.json() if isinstance(legacy.json(), list) else legacy.json().get("objects") or []
            if blogs:
                return str(blogs[0].get("id"))
        return None
    return str(results[0].get("id"))


def publish_article(
    integration: Dict,
    article: Dict,
    status: str = "draft",
) -> Tuple[bool, Optional[str], Dict]:
    token = bearer_token(integration)
    if not token:
        return False, None, {"error": "HubSpot requires access_token/api_key"}

    meta = integration_meta(integration)
    fields = article_fields(article)
    content_group_id = _resolve_content_group(token, meta.get("content_group_id") or meta.get("blog_id"))

    published = status in ("publish", "published", "public")
    state = "PUBLISHED" if published else "DRAFT"

    # CMS Blog Posts v3
    payload = {
        "name": fields["title"],
        "slug": fields["slug"] or None,
        "htmlTitle": fields["title"],
        "metaDescription": fields["meta_description"],
        "postBody": fields["content"],
        "state": state,
    }
    if content_group_id:
        payload["contentGroupId"] = content_group_id
    if fields["featured_image_url"]:
        payload["featuredImage"] = fields["featured_image_url"]
        payload["featuredImageAltText"] = fields["featured_image_alt"]

    payload = {k: v for k, v in payload.items() if v is not None}

    resp = safe_request(
        "POST",
        "https://api.hubapi.com/cms/v3/blogs/posts",
        headers=_headers(token),
        json=payload,
        timeout=60,
    )

    if resp.status_code == 403:
        return False, None, {
            "error": "HubSpot blog write denied (Content Hub / CMS scope required). Use the webhook platform instead.",
            "paid_wall": True,
        }

    if resp.status_code == 404:
        # The v3 endpoint does not exist on this account: try the legacy content API.
        # Any other failure is returned as is, since retrying elsewhere could create a duplicate post.
        legacy_payload = {
            "name": fields["title"],
            "html_title": fields["title"],
            "meta_description": fields["meta_description"],
            "post_body": fields["content"],
            "slug": fields["slug"],
            "is_draft": not published,
        }
        if content_group_id:
            legacy_payload["content_group_id"] = content_group_id
        legacy = safe_request(
            "POST",
            "https://api.hubapi.com/content/api/v2/blog-posts",
            headers=_headers(token),
            json=legacy_payload,
            timeout=60,
        )
        if legacy.status_code in (200, 201):
            data = legacy.json()
            post_url = data.get("url") or data.get("published_url") or ""
            return True, post_url, {"id": data.get("id")}
        return False, None, {
            "error": f"HubSpot create post failed: {resp.status_code}",
            "raw": resp.text[:800],
            "legacy_status": legacy.status_code,
            "legacy_raw": legacy.text[:400],
        }

    if resp.status_code not in (200, 201):
        return False, None, {
            "error": f"HubSpot create post failed: {resp.status_code}",
            "raw": resp.text[:800],
        }

    data = resp.json()
    post_url = data.get("url") or data.get("absoluteUrl") or ""
    return True, post_url, {"id": data.get("id")}


def test_connection(integration: Dict) -> Tuple[bool, str]:
    """List one blog post with the token. Nothing is written."""
    token = bearer_token(integration)
    if not token:
        return False, "HubSpot requires access_token/api_key"
    try:
        resp = safe_request(
            "GET", "https://api.hubapi.com/cms/v3/blogs/posts?limit=1", headers=_headers(token), timeout=30
        )
    except (ValueError, requests.RequestException) as exc:
        return False, str(exc)
    if resp.status_code == 200:
        return True, ""
    return False, f"HubSpot returned HTTP {resp.status_code}: check the token and its content scope"
