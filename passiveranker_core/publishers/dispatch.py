"""Dispatch an article to a native publisher or the generic webhook (WordPress has its own publisher)."""

from typing import Dict, Tuple

from passiveranker_core.publishers import ghost, hubspot, notion, shopify, webhook

NATIVE_PUBLISHERS = {
    'shopify': shopify,
    'ghost': ghost,
    'notion': notion,
    'hubspot': hubspot,
}

# Platforms that stay on the generic webhook
WEBHOOK_PLATFORM_SLUGS = {'webhook', 'webflow', 'framer', 'wix', 'squarespace', 'nextjs', 'next', 'next.js', 'customcms'}


def _module(platform: str):
    name = platform.lower()
    if name in NATIVE_PUBLISHERS:
        return NATIVE_PUBLISHERS[name], name
    if name in WEBHOOK_PLATFORM_SLUGS or name.replace('.', '') in WEBHOOK_PLATFORM_SLUGS:
        return webhook, name
    raise ValueError(f"Unsupported platform: {platform}")


def publish(platform: str, article: Dict, integration: Dict, status: str = 'draft') -> Dict:
    """Publish and return {'url', 'post_id'}. Raises RuntimeError with the publisher's message on failure."""
    module, name = _module(platform)
    success, post_url, data = module.publish_article({**integration, 'integration_type': name}, article, status=status)
    if not success:
        raise RuntimeError((data or {}).get('error') or f'{platform} publishing failed')
    result = {'url': post_url or '', 'post_id': str((data or {}).get('id') or (data or {}).get('post_id') or '')}
    if (data or {}).get('warnings'):
        result['warnings'] = data['warnings']
    return result


def check(platform: str, integration: Dict) -> Tuple[bool, str]:
    """Verify credentials without publishing. Returns (ok, error_message)."""
    module, _ = _module(platform)
    return module.test_connection(integration)
