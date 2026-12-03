"""
Notion publisher: creates a page in a target database.

Credentials:
  api_key / access_token = Notion internal integration token
  meta.database_id       = target database UUID
Notion pages have no draft state: every publish creates a page in the database.
"""

import logging
import re
from typing import Dict, List, Optional, Tuple

import requests

from passiveranker_core.publishers._common import (
    article_fields,
    bearer_token,
    html_to_plaintext,
    integration_meta,
)
from passiveranker_core.safe_url import safe_request

logger = logging.getLogger(__name__)

NOTION_VERSION = "2022-06-28"
API_ROOT = "https://api.notion.com/v1"


def _headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def _html_to_blocks(html: str, limit: int = 90) -> Tuple[List[Dict], List[str]]:
    """Very small HTML to Notion blocks converter (paragraphs + headings)."""
    blocks: List[Dict] = []
    warnings: List[str] = []
    # Split on block tags
    parts = re.split(r"(?i)(</?h[1-3][^>]*>|</?p[^>]*>|</?li[^>]*>)", html or "")
    buffer = ""
    mode = "p"

    def flush():
        nonlocal buffer
        text = html_to_plaintext(buffer).strip()
        buffer = ""
        if not text:
            return
        # Notion rich_text max ~2000
        if len(text) > 1900:
            warnings.append("Some text was cut at 1900 characters per block.")
        text = text[:1900]
        if mode == "h1":
            blocks.append({
                "object": "block",
                "type": "heading_1",
                "heading_1": {"rich_text": [{"type": "text", "text": {"content": text}}]},
            })
        elif mode == "h2":
            blocks.append({
                "object": "block",
                "type": "heading_2",
                "heading_2": {"rich_text": [{"type": "text", "text": {"content": text}}]},
            })
        elif mode == "h3":
            blocks.append({
                "object": "block",
                "type": "heading_3",
                "heading_3": {"rich_text": [{"type": "text", "text": {"content": text}}]},
            })
        else:
            blocks.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {"rich_text": [{"type": "text", "text": {"content": text}}]},
            })

    for i, part in enumerate(parts):
        low = part.lower()
        if low.startswith("<h1"):
            flush()
            mode = "h1"
        elif low.startswith("<h2"):
            flush()
            mode = "h2"
        elif low.startswith("<h3"):
            flush()
            mode = "h3"
        elif low.startswith("<p") or low.startswith("<li"):
            flush()
            mode = "p"
        elif low.startswith("</"):
            flush()
            mode = "p"
        else:
            buffer += part
        if len(blocks) >= limit:
            if html_to_plaintext("".join(parts[i + 1:])):
                warnings.append(f"Content was cut after {limit} blocks.")
            break
    flush()
    if len(blocks) > limit:
        warnings.append(f"Content was cut after {limit} blocks.")
    if re.search(r"<(ul|ol|table|blockquote|pre|img)\b", html or "", re.I):
        warnings.append("Lists, tables, quotes, code and images were flattened to plain paragraphs.")
    return blocks[:limit], sorted(set(warnings))


def _title_property_name(api_root: str, token: str, database_id: str) -> str:
    resp = safe_request('GET', f"{api_root}/databases/{database_id}", headers=_headers(token), timeout=30)
    if resp.status_code != 200:
        return "Name"
    props = (resp.json() or {}).get("properties") or {}
    for name, prop in props.items():
        if prop.get("type") == "title":
            return name
    return "Name"


def _database_id(meta: Dict) -> str:
    database_id = str(meta.get("database_id") or meta.get("databaseId") or "").replace("-", "")
    # Notion accepts UUID with or without dashes: normalize to dashed if 32 hex
    if len(database_id) == 32:
        database_id = (
            f"{database_id[0:8]}-{database_id[8:12]}-{database_id[12:16]}-"
            f"{database_id[16:20]}-{database_id[20:32]}"
        )
    return database_id


def publish_article(
    integration: Dict,
    article: Dict,
    status: str = "draft",
) -> Tuple[bool, Optional[str], Dict]:
    token = bearer_token(integration)
    meta = integration_meta(integration)
    database_id = _database_id(meta)
    if not token or not database_id:
        return False, None, {"error": "Notion requires access_token/api_key and meta.database_id"}

    fields = article_fields(article)
    api_root = API_ROOT
    title_prop = _title_property_name(api_root, token, database_id)
    children, warnings = _html_to_blocks(fields["content"])

    payload = {
        "parent": {"database_id": database_id},
        "properties": {
            title_prop: {
                "title": [{"type": "text", "text": {"content": fields["title"][:2000]}}],
            }
        },
        "children": children,
    }
    if fields["featured_image_url"]:
        payload["cover"] = {"type": "external", "external": {"url": fields["featured_image_url"]}}

    resp = safe_request('POST', f"{api_root}/pages", headers=_headers(token), json=payload, timeout=60)
    if resp.status_code not in (200, 201):
        return False, None, {
            "error": f"Notion create page failed: {resp.status_code}",
            "raw": resp.text[:800],
        }

    data = resp.json()
    page_id = data.get("id")
    post_url = data.get("url") or f"https://www.notion.so/{(page_id or '').replace('-', '')}"
    return True, post_url, {"id": page_id, "status": status, "warnings": warnings}


def test_connection(integration: Dict) -> Tuple[bool, str]:
    """Read the target database with the token. Nothing is written."""
    token = bearer_token(integration)
    database_id = _database_id(integration_meta(integration))
    if not token or not database_id:
        return False, "Notion requires access_token/api_key and meta.database_id"
    try:
        resp = safe_request('GET', f"{API_ROOT}/databases/{database_id}", headers=_headers(token), timeout=30)
    except (ValueError, requests.RequestException) as exc:
        return False, str(exc)
    if resp.status_code == 200:
        return True, ""
    return False, f"Notion returned HTTP {resp.status_code}: check the token and share the database with the integration"
