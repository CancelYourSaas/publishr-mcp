"""
Generic webhook publisher for Webflow, Framer, Wix, Squarespace, Next.js and custom CMSes.

POSTs the article as JSON to a user-provided endpoint (their own backend or Zapier/Make/n8n).
The receiver decides what "draft" means: the status is sent in the payload.
"""

from typing import Dict, List, Optional, Tuple
import json
import logging
import re
from html import unescape
from urllib.parse import urlparse
import requests

from passiveranker_core.safe_url import assert_public_http_url, safe_request
from passiveranker_core.scoring.citation_module import extract_faq_from_html

logger = logging.getLogger(__name__)

CUSTOM_CMS_NORMALIZED_SLUGS = {'customcms', 'nextjs', 'next', 'next.js'}


def _redact(text: str, endpoint: str) -> str:
    """Hide the endpoint's path and query (Zapier/Make/n8n URLs embed the secret) in text we return or log."""
    parsed = urlparse(endpoint)
    text = text.replace(endpoint, f'{parsed.scheme}://{parsed.hostname}/***')
    secret_part = parsed.path + (f'?{parsed.query}' if parsed.query else '')
    return text.replace(secret_part, '/***') if len(secret_part) > 1 else text


def _extract_webhook_url(integration: Dict) -> Optional[str]:
    meta = integration.get('meta') or {}
    if isinstance(meta, dict):
        webhook_url = meta.get('webhook_url') or meta.get('publish_webhook_url')
        if webhook_url:
            return str(webhook_url).strip()

    url = integration.get('url')
    if url:
        return str(url).strip()

    return None


def _build_headers(integration: Dict) -> Dict[str, str]:
    headers = {
        'Content-Type': 'application/json',
        'User-Agent': 'passiveranker-mcp',
    }

    api_key = integration.get('api_key')
    if api_key:
        token = str(api_key).strip()
        headers['Authorization'] = f'Bearer {token}'
        headers['X-API-Key'] = token

    return headers


def _normalize_slug(value: Optional[str]) -> str:
    raw = str(value or '').strip().lower()
    return re.sub(r'[^a-z0-9]', '', raw)


def _coerce_to_string_list(value) -> List[str]:
    if value is None:
        return []

    if isinstance(value, (list, tuple, set)):
        items = list(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return []

        parsed = None
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None

        if isinstance(parsed, list):
            items = parsed
        else:
            items = [part.strip() for part in text.split(',')]
    else:
        items = [value]

    result: List[str] = []
    seen = set()
    for item in items:
        if item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _slugify(value: str) -> str:
    slug = re.sub(r'[^a-z0-9\s-]', '', value.lower())
    slug = re.sub(r'[\s_]+', '-', slug)
    slug = re.sub(r'-+', '-', slug)
    return slug.strip('-')


def _strip_html(value: str) -> str:
    text = re.sub(r'<[^>]+>', ' ', value)
    text = unescape(text)
    return re.sub(r'\s+', ' ', text).strip()


def _build_excerpt(article: Dict) -> str:
    excerpt = str(article.get('excerpt') or '').strip()
    if excerpt:
        return excerpt

    content = str(article.get('content') or '')
    plain_text = _strip_html(content)
    if len(plain_text) <= 220:
        return plain_text
    return f"{plain_text[:217].rstrip()}..."


def _normalize_status(status: str, publish_at: Optional[str]) -> str:
    normalized = str(status or '').strip().lower()

    if normalized in {'publish', 'published', 'live'}:
        return 'published'
    if normalized in {'scheduled', 'schedule', 'future'}:
        return 'scheduled'
    if publish_at:
        return 'scheduled'
    if normalized in {'draft', 'pending', 'private', ''}:
        return 'draft'

    return 'draft'


def _build_custom_cms_payload(article: Dict, status: str) -> Dict:
    title = str(article.get('title') or '').strip()
    slug = str(article.get('slug') or '').strip() or _slugify(title)
    external_id = str(
        article.get('external_id')
        or article.get('id')
        or slug
        or _slugify(title)
        or title
    ).strip()

    excerpt = _build_excerpt(article)
    publish_at = article.get('publish_at') or article.get('scheduled_at')
    normalized_status = _normalize_status(status, publish_at)

    categories = _coerce_to_string_list(article.get('categories'))
    if not categories:
        category = str(article.get('category') or '').strip()
        if category:
            categories = [category]
    if not categories:
        keyword = str(article.get('target_keyword') or article.get('keyword') or '').strip()
        if keyword:
            categories = [keyword]

    tags = _coerce_to_string_list(article.get('tags'))
    if not tags:
        tags = _coerce_to_string_list(article.get('related_keywords'))
    if not tags:
        tags = _coerce_to_string_list(article.get('focus_keywords'))

    keywords = _coerce_to_string_list(article.get('keywords'))
    if not keywords:
        keywords = _coerce_to_string_list(article.get('related_keywords'))

    payload = {
        'external_id': external_id,
        'title': title,
        'slug': slug,
        'content': {
            'html': article.get('content') or '',
        },
        'excerpt': excerpt,
        'status': normalized_status,
        'categories': categories,
        'tags': tags,
        'seo': {
            'meta_title': str(article.get('meta_title') or title).strip(),
            'meta_description': str(article.get('meta_description') or excerpt).strip(),
        },
        'source': str(article.get('source') or 'passiveranker').strip() or 'passiveranker',
    }

    if normalized_status == 'scheduled' and publish_at:
        payload['publish_at'] = str(publish_at)

    featured_image_url = str(article.get('featured_image_url') or '').strip()
    if featured_image_url:
        payload['featured_image'] = {
            'url': featured_image_url,
            'alt': str(article.get('featured_image_alt') or title).strip(),
        }

    if keywords:
        payload['seo']['keywords'] = keywords

    # Pass through dashboard SEO scorer so the landing blog can show X/100 + factors
    seo_score = article.get('seo_score')
    if seo_score is not None:
        try:
            payload['seo']['score'] = int(round(float(seo_score)))
            payload['seo_score'] = payload['seo']['score']
        except (TypeError, ValueError):
            pass
    factor_scores = article.get('seo_factors') or article.get('factor_scores')
    if isinstance(factor_scores, dict) and factor_scores:
        payload['seo']['factor_scores'] = factor_scores
    issues = article.get('seo_issues') or article.get('issues')
    if isinstance(issues, list) and issues:
        payload['seo']['issues'] = [str(i) for i in issues if i is not None]

    faq = article.get('faq')
    if not isinstance(faq, list) or not faq:
        try:
            faq = extract_faq_from_html(str(article.get('content') or ''))
        except Exception:
            faq = []
    if isinstance(faq, list) and faq:
        payload['faq'] = [
            {
                'question': str(item.get('question') or '').strip(),
                'answer': str(item.get('answer') or '').strip(),
            }
            for item in faq
            if isinstance(item, dict)
            and str(item.get('question') or '').strip()
            and str(item.get('answer') or '').strip()
        ]

    sources = article.get('sources')
    if isinstance(sources, list) and sources:
        payload['sources'] = [
            {
                'name': str(item.get('name') or '').strip(),
                'url': str(item.get('url') or '').strip(),
            }
            for item in sources
            if isinstance(item, dict)
            and str(item.get('name') or '').strip()
            and str(item.get('url') or '').startswith('http')
        ]

    return payload


def publish_article(
    integration: Dict,
    article: Dict,
    status: str = 'draft'
) -> Tuple[bool, Optional[str], Dict]:
    """
    Publish an article by POSTing payload JSON to a configured webhook URL.

    Returns:
        Tuple(success, post_url, response_data)
    """
    endpoint = _extract_webhook_url(integration)
    if not endpoint:
        return False, None, {'error': 'Missing webhook endpoint in integration URL or meta.webhook_url'}

    try:
        endpoint = assert_public_http_url(endpoint)
    except ValueError as exc:
        return False, None, {'error': str(exc)}

    integration_type_slug = _normalize_slug(integration.get('integration_type'))
    if integration_type_slug in CUSTOM_CMS_NORMALIZED_SLUGS:
        payload = _build_custom_cms_payload(article=article, status=status)
    else:
        article_id = article.get('id') or article.get('article_id')
        payload = {
            'title': article.get('title'),
            'content': article.get('content'),
            'excerpt': article.get('excerpt'),
            'slug': article.get('slug'),
            'meta_title': article.get('meta_title'),
            'meta_description': article.get('meta_description'),
            'featured_image_url': article.get('featured_image_url'),
            'featured_image_alt': article.get('featured_image_alt'),
            'images': article.get('images'),
            'auto_images': article.get('auto_images'),
            'auto_internal_links': article.get('auto_internal_links'),
            'internal_links_count': article.get('internal_links_count'),
            'external_links_count': article.get('external_links_count'),
            'target_keyword': article.get('target_keyword'),
            'focus_keywords': article.get('focus_keywords'),
            'related_keywords': article.get('related_keywords'),
            'keywords': article.get('keywords'),
            'categories': article.get('categories'),
            'tags': article.get('tags'),
            'image_attributions': article.get('image_attributions'),
            'publish_at': article.get('publish_at') or article.get('scheduled_at'),
            'source': article.get('source'),
            'status': status,
            'article_id': str(article_id or ''),
            'integration_type': integration.get('integration_type'),
            'integration_name': integration.get('name'),
        }

    username = integration.get('username')
    password = integration.get('password')
    auth = (username, password) if username and password else None

    try:
        response = safe_request(
            'POST',
            endpoint,
            json=payload,
            headers=_build_headers(integration),
            auth=auth,
            timeout=30,
        )
    except requests.RequestException as exc:
        message = _redact(str(exc), endpoint)
        logger.error(f"Webhook publish request failed: {message}")
        return False, None, {'error': f'Webhook request failed: {message}'}
    except ValueError as exc:
        return False, None, {'error': _redact(str(exc), endpoint)}

    response_data: Dict = {}
    try:
        parsed_body = response.json()
        response_data = parsed_body if isinstance(parsed_body, dict) else {'raw_response': str(parsed_body)[:1000]}
    except ValueError:
        text = response.text.strip()
        if text:
            response_data = {'raw_response': text[:1000]}

    if response.status_code < 200 or response.status_code >= 300:
        error_message = response_data.get('error') or f'Webhook responded with status {response.status_code}'
        return False, None, {'error': _redact(str(error_message), endpoint), 'status_code': response.status_code}

    post_url = (
        response_data.get('post_url')
        or response_data.get('url')
        or response_data.get('permalink')
        or response_data.get('link')
    )

    # Never fall back to the endpoint itself: webhook URLs often embed a secret.
    if not post_url:
        location = response.headers.get('Location') or ''
        post_url = location if endpoint not in location else None

    return True, post_url, response_data


def test_connection(integration: Dict) -> Tuple[bool, str]:
    """Check the endpoint is a public http(s) URL. Nothing is sent: a webhook cannot be probed without publishing."""
    endpoint = _extract_webhook_url(integration)
    if not endpoint:
        return False, 'Missing webhook endpoint in integration URL or meta.webhook_url'
    try:
        assert_public_http_url(endpoint)
    except ValueError as exc:
        return False, str(exc)
    return True, ''
