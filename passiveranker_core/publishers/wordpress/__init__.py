"""
WordPress Integration Module

Handles publishing articles to WordPress sites using either:
- PassiveRanker plugin (API key authentication)
- WordPress REST API (Application Password authentication)

Images are always ingested into the WP media library (shortcodes + external hotlinks).
"""

import logging
from typing import Dict, Optional, Tuple

from .plugin_publisher import PassiveRankerPublisher
from .rest_api_publisher import WordPressPublisher, WordPressCredentials, WordPressPost
from .media_ingest import ingest_featured_image

logger = logging.getLogger(__name__)


def publish_article(
    integration: Dict,
    article: Dict,
    status: str = 'draft'
) -> Tuple[bool, Optional[str], Dict]:
    """
    Publish article to WordPress using the appropriate method
    
    Args:
        integration: Integration dict with credentials
        article: Article dict with content and metadata
        status: Post status (draft, publish, pending, private)
        
    Returns:
        Tuple of (success, post_url, response_data)
    """
    # Determine which authentication method to use
    if integration.get('api_key'):
        return _publish_via_plugin(integration, article, status)
    elif integration.get('username') and integration.get('password'):
        return _publish_via_rest_api(integration, article, status)
    else:
        error = f"No valid credentials for {integration['name']}"
        logger.error(error)
        return False, None, {'error': error}


def _featured_payload(article: Dict) -> Optional[Dict]:
    featured = article.get('featured_image')
    if isinstance(featured, dict) and featured.get('url'):
        return featured
    url = article.get('featured_image_url')
    if url:
        return {
            'url': url,
            'alt_text': article.get('featured_image_alt', ''),
        }
    return None


def _publish_via_plugin(
    integration: Dict,
    article: Dict,
    status: str
) -> Tuple[bool, Optional[str], Dict]:
    """Publish using PassiveRanker plugin"""
    logger.info(f"Publishing to {integration['name']} via PassiveRanker plugin...")
    
    publisher = PassiveRankerPublisher(
        site_url=integration['url'],
        api_key=integration['api_key']
    )
    
    # Verify connection
    success, site_info = publisher.verify_connection()
    if not success:
        logger.error(f"Connection verification failed for {integration['name']}")
        return False, None, {'error': 'Connection verification failed'}
    
    logger.info(f"Connected to {site_info.get('site_name', 'WordPress site')}")
    
    # Prepare content - ingest all images into WP media
    content = publisher.prepare_content_for_wordpress(
        content=article['content'],
        title=article['title'],
        show_attribution=True,
        image_attributions=article.get('image_attributions', {}),
        language=article.get('language', 'en')
    )
    
    featured_image_url = None
    attachment_id, wp_url = ingest_featured_image(
        _featured_payload(article),
        upload_image=publisher.upload_image,
        fallback_alt=article.get('featured_image_alt', ''),
    )
    if wp_url:
        featured_image_url = wp_url
        logger.info(f"Featured image uploaded: {wp_url} (id={attachment_id})")
    
    # Publish
    success, post_url, response_data = publisher.publish_post(
        title=article['title'],
        content=content,
        status=status,
        excerpt=article.get('excerpt'),
        slug=article.get('slug'),
        meta_description=article.get('meta_description'),
        featured_image_url=featured_image_url,
        content_id=str(article.get('id', '')),
    )
    
    return success, post_url, response_data


def _publish_via_rest_api(
    integration: Dict,
    article: Dict,
    status: str
) -> Tuple[bool, Optional[str], Dict]:
    """Publish using WordPress REST API"""
    logger.info(f"Publishing to {integration['name']} via REST API...")
    
    credentials = WordPressCredentials(
        site_url=integration['url'],
        username=integration['username'],
        app_password=integration['password']
    )
    
    publisher = WordPressPublisher(credentials)
    
    # Test connection
    if not publisher.test_connection():
        logger.error(f"Connection test failed for {integration['name']}")
        return False, None, {'error': 'Connection test failed'}
    
    logger.info(f"Connected to {integration['name']}")
    
    # Ingest shortcodes + external imgs into media library
    content = publisher.prepare_content_for_wordpress(
        content=article['content'],
        title=article['title'],
        show_attribution=True,
        image_attributions=article.get('image_attributions', {}),
        language=article.get('language', 'en')
    )
    
    attachment_id, wp_url = ingest_featured_image(
        _featured_payload(article),
        upload_image=publisher.upload_image,
        fallback_alt=article.get('featured_image_alt', ''),
    )
    if wp_url:
        logger.info(f"Featured image uploaded: {wp_url} (id={attachment_id})")
    
    post = WordPressPost(
        title=article['title'],
        content=content,
        status=status,
        excerpt=article.get('excerpt', '') or article.get('meta_description', ''),
        slug=article.get('slug', ''),
        featured_media=attachment_id,
        meta_description=article.get('meta_description', ''),
    )
    
    success, post_url, response_data = publisher.publish_post(post)
    if success and isinstance(response_data, dict):
        response_data['featured_media'] = attachment_id
        response_data['featured_media_url'] = wp_url
    
    return success, post_url, response_data
