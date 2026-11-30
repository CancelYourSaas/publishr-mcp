"""Shared WordPress publisher helpers."""

import logging
import os
from typing import Optional, Tuple

import urllib3

from passiveranker_core.safe_url import safe_request

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES_PER_PUBLISH = 20
# Content types allowed for ingest (extensions: jpg, jpeg, png, gif, webp, avif)
IMAGE_TYPES = ("image/jpeg", "image/jpg", "image/png", "image/gif", "image/webp", "image/avif")


def verify_ssl() -> bool:
    """TLS verification is on unless WORDPRESS_VERIFY_SSL=0 (local WordPress Playground)."""
    verify = os.getenv('WORDPRESS_VERIFY_SSL', '1').strip() != '0'
    if not verify:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    return verify


def image_allowed(body: bytes, ctype: str) -> bool:
    """True for a non-empty image of an allowlisted type within the size cap."""
    return bool(body) and len(body) <= MAX_IMAGE_BYTES and (ctype or "").lower() in IMAGE_TYPES


def download_image(url: str, timeout: int = 60) -> Optional[Tuple[bytes, str]]:
    """Fetch an image from untrusted HTML: streamed, size capped, image content types only."""
    response = safe_request('GET', url, timeout=timeout, verify=verify_ssl(), stream=True)
    try:
        if response.status_code != 200:
            logger.error(f"Failed to download image: {response.status_code}")
            return None
        ctype = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype not in IMAGE_TYPES:
            logger.error(f"Refusing non-image content type: {ctype or 'none'}")
            return None
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_IMAGE_BYTES:
            logger.error("Refusing image over %s bytes", MAX_IMAGE_BYTES)
            return None
        body = b""
        for chunk in response.iter_content(chunk_size=65536):
            body += chunk
            if len(body) > MAX_IMAGE_BYTES:
                logger.error("Aborting image download over %s bytes", MAX_IMAGE_BYTES)
                return None
        return body, ctype
    finally:
        response.close()
