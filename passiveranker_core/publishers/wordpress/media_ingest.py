"""
WordPress media ingest - upload article images into the WP media library.

Used by both REST API and plugin publishers.

Handles:
1. Remaining `{image:query}` shortcodes (resolved by an optional callback, else dropped)
2. External `<img src="...">` already injected at generation time (rewrite to /wp-content/uploads/)
3. Featured image upload to attachment ID for `featured_media`
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from passiveranker_core.publishers.wordpress._common import MAX_IMAGES_PER_PUBLISH

logger = logging.getLogger(__name__)

SHORTCODE_RE = re.compile(r"\{image:([^}]+)\}")

UploadFn = Callable[..., Tuple[bool, Optional[int], Optional[str]]]


def _is_same_site(url: str, site_url: str) -> bool:
    try:
        u = urlparse(url)
        s = urlparse(site_url if "://" in site_url else f"https://{site_url}")
        if not u.netloc:
            return True  # relative
        return u.netloc.lower().replace("www.", "") == s.netloc.lower().replace("www.", "")
    except Exception:
        return False


def _looks_like_wp_upload(url: str) -> bool:
    return "/wp-content/uploads/" in (url or "")


def ingest_content_images(
    content: str,
    *,
    site_url: str,
    upload_image: UploadFn,
    resolve_shortcode_image: Optional[Callable[[str], Any]] = None,
    title: str = "",
    language: str = "en",
    warnings: Optional[list] = None,
) -> Tuple[str, int]:
    """
    Ensure every image in content lives in the WordPress media library.

    Returns (updated_html, images_uploaded_or_rewritten_count).
    """
    if not content:
        return content, 0

    changed = 0
    attempts = 0

    # 1) Shortcodes first (without a resolver they are simply removed)
    matches = list(SHORTCODE_RE.finditer(content))
    for match in reversed(matches):
        query = match.group(1).strip()
        img = resolve_shortcode_image(query) if resolve_shortcode_image else None
        if not img:
            content = content[: match.start()] + content[match.end() :]
            continue
        attempts += 1
        src = getattr(img, "thumbnail_url", None) or getattr(img, "url", None)
        alt = getattr(img, "alt_text", None) or query
        ok, _aid, wp_url = upload_image(
            image_url=src,
            title=query,
            alt_text=alt,
            ai_prompt=getattr(img, "prompt", None) if getattr(img, "source", "") == "pollinations" else None,
            image_bytes=getattr(img, "image_bytes", None),
            content_type=getattr(img, "content_type", None),
        )
        if ok and wp_url:
            figure = f'\n<figure><img src="{wp_url}" alt="{alt}" /></figure>\n'
            content = content[: match.start()] + figure + content[match.end() :]
            changed += 1
        else:
            content = content[: match.start()] + content[match.end() :]

    # 2) Rewrite external <img> to WP media
    soup = BeautifulSoup(content, "html.parser")
    skipped = 0
    for img_tag in soup.find_all("img"):
        src = (img_tag.get("src") or "").strip()
        if not src:
            continue
        if _is_same_site(src, site_url) or _looks_like_wp_upload(src):
            continue

        if attempts >= MAX_IMAGES_PER_PUBLISH:
            skipped += 1
            continue
        attempts += 1

        # Prefer data-full-src when present (higher-res stock/AI)
        full = (img_tag.get("data-full-src") or src).strip()
        alt = (img_tag.get("alt") or title or "Article image").strip()
        ai_prompt = (img_tag.get("data-ai-prompt") or "").strip() or None
        ok, _aid, wp_url = upload_image(
            image_url=full,
            title=alt[:80] or "Article image",
            alt_text=alt,
            ai_prompt=ai_prompt,
        )
        if ok and wp_url:
            img_tag["src"] = wp_url
            # Drop remote-only attrs that confuse themes
            for attr in ("data-full-src", "data-source", "data-hotlink-only",
                         "data-needs-attribution", "data-photographer"):
                if img_tag.has_attr(attr):
                    del img_tag[attr]
            changed += 1
            logger.info("Rewrote external image to WP media: %s", wp_url)
        else:
            logger.warning("Failed to ingest external image: %s", src[:120])

    if skipped and warnings is not None:
        warnings.append(
            f"Image limit of {MAX_IMAGES_PER_PUBLISH} per publish reached: {skipped} image(s) left as external links"
        )

    # 3) Drop first H1 (WP uses post title as H1)
    h1_tags = soup.find_all("h1")
    if h1_tags:
        h1_tags[0].decompose()
        for h1 in h1_tags[1:]:
            h1.name = "h2"

    return str(soup), changed


def ingest_featured_image(
    featured: Optional[Dict],
    *,
    upload_image: UploadFn,
    fallback_url: Optional[str] = None,
    fallback_alt: str = "",
) -> Tuple[Optional[int], Optional[str]]:
    """
    Upload featured image to media library.

    Returns (attachment_id, wp_media_url).
    """
    url = None
    alt = fallback_alt
    if featured and isinstance(featured, dict):
        url = featured.get("url") or featured.get("thumbnail_url")
        alt = featured.get("alt_text") or alt
    if not url:
        url = fallback_url
    if not url:
        return None, None

    ok, attachment_id, wp_url = upload_image(
        image_url=url,
        title=alt[:80] or "Featured image",
        alt_text=alt,
        ai_prompt=(
            featured.get("query") or featured.get("prompt")
            if featured and featured.get("source") == "pollinations"
            else None
        ),
        image_bytes=featured.get("image_bytes") if featured else None,
        content_type=featured.get("content_type") if featured else None,
    )
    if ok:
        return attachment_id, wp_url
    return None, None
