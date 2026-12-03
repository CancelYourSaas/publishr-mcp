"""
Ghost Admin API publisher.

Credentials:
  url     : https://blog.example.com
  api_key : Admin API key as `{id}:{secret}` (Ghost Integrations)
  or meta.admin_api_key
"""

import logging
import time
from typing import Dict, Optional, Tuple

import jwt
import requests

from passiveranker_core.publishers._common import (
    article_fields,
    bearer_token,
    download_bytes,
    integration_meta,
    site_origin,
)
from passiveranker_core.safe_url import assert_public_http_url, safe_request

logger = logging.getLogger(__name__)


def _ghost_token(admin_key: str) -> Optional[str]:
    """Build short-lived JWT from Ghost Admin API key id:secret."""
    try:
        key_id, secret = admin_key.split(":", 1)
    except ValueError:
        logger.error("Ghost admin key must be id:secret")
        return None
    try:
        secret_bytes = bytes.fromhex(secret)
    except ValueError:
        logger.error("Ghost admin secret is not valid hex")
        return None

    now = int(time.time())
    payload = {
        "iat": now,
        "exp": now + 5 * 60,
        "aud": "/admin/",
    }
    return jwt.encode(
        payload,
        secret_bytes,
        algorithm="HS256",
        headers={"alg": "HS256", "typ": "JWT", "kid": key_id},
    )


def _admin_key(integration: Dict) -> str:
    meta = integration_meta(integration)
    key = (
        meta.get("admin_api_key")
        or meta.get("api_key")
        or integration.get("api_key")
        or bearer_token(integration)
    )
    return str(key or "").strip()


def _upload_image(origin: str, token: str, image_url: str) -> Optional[str]:
    downloaded = download_bytes(image_url)
    if not downloaded:
        return None
    body, ctype = downloaded
    ext = "jpg" if "jpeg" in ctype or "jpg" in ctype else "png"
    files = {"file": (f"feature.{ext}", body, ctype)}
    try:
        resp = safe_request(
            'POST',
            f"{origin}/ghost/api/admin/images/upload/",
            headers={"Authorization": f"Ghost {token}"},
            files=files,
            timeout=60,
        )
    except ValueError as exc:
        logger.warning("Ghost image upload blocked: %s", exc)
        return None
    if resp.status_code not in (200, 201):
        logger.warning("Ghost image upload failed: %s %s", resp.status_code, resp.text[:200])
        return None
    data = resp.json()
    images = data.get("images") or data.get("image") or []
    if isinstance(images, list) and images:
        return images[0].get("url")
    if isinstance(images, dict):
        return images.get("url")
    return None


def publish_article(
    integration: Dict,
    article: Dict,
    status: str = "draft",
) -> Tuple[bool, Optional[str], Dict]:
    origin = site_origin(integration.get("url") or "")
    admin_key = _admin_key(integration)
    if not origin or not admin_key:
        return False, None, {"error": "Ghost requires site URL and Admin API key (id:secret)"}
    try:
        origin = assert_public_http_url(origin)
    except ValueError as exc:
        return False, None, {"error": str(exc)}

    token = _ghost_token(admin_key)
    if not token:
        return False, None, {"error": "Invalid Ghost Admin API key"}

    fields = article_fields(article)
    published = status in ("publish", "published", "public")

    feature_image = None
    if fields["featured_image_url"]:
        feature_image = _upload_image(origin, token, fields["featured_image_url"])
        if not feature_image:
            feature_image = fields["featured_image_url"]

    post = {
        "title": fields["title"],
        "html": fields["content"],
        "status": "published" if published else "draft",
        "custom_excerpt": fields["excerpt"][:300] if fields["excerpt"] else None,
        "meta_title": fields["title"][:60],
        "meta_description": fields["meta_description"][:300] if fields["meta_description"] else None,
    }
    if fields["slug"]:
        post["slug"] = fields["slug"]
    if feature_image:
        post["feature_image"] = feature_image
    tag_names = [str(t) for t in fields["tags"]] if isinstance(fields["tags"], list) else []
    if fields["target_keyword"] and fields["target_keyword"] not in tag_names:
        tag_names.append(fields["target_keyword"])
    if tag_names:
        post["tags"] = [{"name": name} for name in tag_names]

    # Drop Nones
    post = {k: v for k, v in post.items() if v is not None}

    try:
        resp = safe_request(
            'POST',
            f"{origin}/ghost/api/admin/posts/?source=html",
            headers={
                "Authorization": f"Ghost {token}",
                "Content-Type": "application/json",
                "Accept-Version": "v5.0",
            },
            json={"posts": [post]},
            timeout=60,
        )
    except ValueError as exc:
        return False, None, {"error": str(exc)}
    if resp.status_code not in (200, 201):
        return False, None, {
            "error": f"Ghost create post failed: {resp.status_code}",
            "raw": resp.text[:800],
        }

    posts = (resp.json() or {}).get("posts") or []
    if not posts:
        return False, None, {"error": "Ghost response missing posts"}
    created = posts[0]
    post_url = created.get("url") or f"{origin}/{created.get('slug', '')}/"
    return True, post_url, {"id": created.get("id"), "uuid": created.get("uuid")}


def test_connection(integration: Dict) -> Tuple[bool, str]:
    """Read the site record with the Admin API key. Nothing is written."""
    origin = site_origin(integration.get("url") or "")
    admin_key = _admin_key(integration)
    if not origin or not admin_key:
        return False, "Ghost requires site URL and Admin API key (id:secret)"
    token = _ghost_token(admin_key)
    if not token:
        return False, "Invalid Ghost Admin API key"
    try:
        resp = safe_request(
            'GET',
            f"{origin}/ghost/api/admin/posts/?limit=1",
            headers={"Authorization": f"Ghost {token}", "Accept-Version": "v5.0"},
            timeout=30,
        )
    except (ValueError, requests.RequestException) as exc:
        return False, str(exc)
    return (True, "") if resp.status_code == 200 else (False, f"Ghost returned HTTP {resp.status_code}")
