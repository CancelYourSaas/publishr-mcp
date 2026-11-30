"""
PassiveRanker WordPress Plugin Publisher
Publishes content using the PassiveRanker WordPress plugin API
"""

import requests
import logging
import mimetypes
from typing import Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse

from passiveranker_core.publishers.wordpress._common import download_image, image_allowed, verify_ssl
from passiveranker_core.publishers.wordpress.media_ingest import ingest_content_images
from passiveranker_core.safe_url import assert_public_http_url, safe_request

logger = logging.getLogger(__name__)


def _localhost_request_kwargs(site_url: str) -> Dict:
    """Playground CLI auto-login 302s REST unless this cookie is set."""
    host = urlparse(site_url).hostname or ''
    if host in ('127.0.0.1', 'localhost'):
        return {
            'cookies': {'playground_auto_login_already_happened': '1'},
            'allow_redirects': True,
        }
    return {}


class PassiveRankerPublisher:
    """Publisher for PassiveRanker WordPress plugin"""
    
    def __init__(self, site_url: str, api_key: str):
        """
        Initialize publisher
        
        Args:
            site_url: WordPress site URL
            api_key: PassiveRanker API key from plugin
        """
        self.site_url = assert_public_http_url(site_url.rstrip('/'))
        self.api_key = api_key
        self.base_url = urljoin(self.site_url, '/wp-json/passiveranker/v1/')
        logger.info(f"Initialized PassiveRanker publisher for: {self.site_url}")
    
    def verify_connection(self) -> Tuple[bool, Optional[Dict]]:
        """
        Verify connection to WordPress site
        
        Returns:
            Tuple of (success, site_info)
        """
        try:
            url = urljoin(self.base_url, 'verify')
            headers = {
                'X-PassiveRanker-Key': self.api_key,
                'User-Agent': 'PassiveRanker/1.0'
            }
            
            logger.info(f"Verifying connection to: {url}")
            
            # Increase timeout and disable SSL verification
            response = safe_request(
                'GET',
                url,
                headers=headers,
                timeout=30,
                verify=verify_ssl(),
                **_localhost_request_kwargs(self.site_url),
            )
            
            logger.info(f"Response status: {response.status_code}")
            
            if response.status_code == 200:
                data = response.json()
                logger.info(f"Response data: {data}")
                if data.get('success'):
                    return True, {
                        'site_name': data.get('site_name'),
                        'site_url': data.get('site_url'),
                        'wordpress_version': data.get('wordpress_version'),
                        'plugin_version': data.get('plugin_version')
                    }
            
            logger.error(f"Verification failed: {response.status_code} - {response.text}")
            return False, None
        
        except Exception as e:
            logger.error(f"Connection verification error: {str(e)}")
            return False, None
    
    def publish_post(
        self,
        title: str,
        content: str,
        status: str = 'draft',
        excerpt: Optional[str] = None,
        slug: Optional[str] = None,
        category: Optional[str] = None,
        meta_description: Optional[str] = None,
        featured_image_url: Optional[str] = None,
        content_id: Optional[str] = None
    ) -> Tuple[bool, Optional[str], Dict]:
        """
        Publish a post to WordPress
        
        Args:
            title: Post title
            content: Post content (HTML)
            status: Post status (draft, publish, pending, private)
            excerpt: Post excerpt
            slug: Post slug
            category: Category name
            meta_description: SEO meta description
            featured_image_url: URL to featured image
            content_id: PassiveRanker content ID for tracking
        
        Returns:
            Tuple of (success, post_url, response_data)
        """
        try:
            url = urljoin(self.base_url, 'publish')
            headers = {
                'X-PassiveRanker-Key': self.api_key,
                'Content-Type': 'application/json',
                'User-Agent': 'PassiveRanker/1.0'
            }
            
            payload = {
                'title': title,
                'content': content,
                'status': status
            }
            
            # Add optional fields
            if excerpt:
                payload['excerpt'] = excerpt
            if slug:
                payload['slug'] = slug
            if category:
                payload['category'] = category
            if meta_description:
                payload['meta_description'] = meta_description
            if featured_image_url:
                payload['featured_image_url'] = featured_image_url
            if content_id:
                payload['pr_content_id'] = content_id
            
            response = safe_request(
                'POST',
                url,
                json=payload,
                headers=headers,
                timeout=30,
                verify=verify_ssl(),
                **_localhost_request_kwargs(self.site_url),
            )
            
            if response.status_code in [200, 201]:
                data = response.json()
                if data.get('success'):
                    post_url = data.get('post_url')
                    logger.info(f"Successfully published post: {title} to {post_url}")
                    return True, post_url, data
                else:
                    error = data.get('error', 'Unknown error')
                    logger.error(f"Publish failed: {error}")
                    return False, None, {'error': error}
            else:
                error_msg = f"HTTP {response.status_code}: {response.text}"
                logger.error(f"Publish request failed: {error_msg}")
                return False, None, {'error': error_msg}
        
        except requests.exceptions.Timeout:
            error = 'Request timeout - WordPress site took too long to respond'
            logger.error(error)
            return False, None, {'error': error}
        
        except requests.exceptions.ConnectionError:
            error = 'Connection error - Could not reach WordPress site'
            logger.error(error)
            return False, None, {'error': error}
        
        except Exception as e:
            error = f'Unexpected error: {str(e)}'
            logger.error(f"Publish error: {error}")
            return False, None, {'error': error}
    
    def upload_image(
        self,
        image_url: str,
        title: Optional[str] = None,
        alt_text: Optional[str] = None,
        caption: Optional[str] = None,
        image_bytes: Optional[bytes] = None,
        content_type: Optional[str] = None,
        ai_prompt: Optional[str] = None,
    ) -> Tuple[bool, Optional[int], Optional[str]]:
        """
        Upload an image to WordPress media library via PassiveRanker plugin
        
        The plugin automatically checks for duplicates by content hash.
        Extra kwargs match the REST publisher signature for media_ingest.
        
        Returns:
            Tuple of (success, attachment_id, media_url)
        """
        _ = ai_prompt
        try:
            logger.info(f"Uploading image via plugin: {image_url}")
            
            body = image_bytes
            ctype = content_type or 'image/jpeg'
            if body is None:
                # Download image from URL
                downloaded = download_image(image_url, timeout=30)
                if not downloaded:
                    return True, None, image_url  # Fallback to hotlink
                body, ctype = downloaded
            if not image_allowed(body, ctype.split(';')[0].strip()):
                logger.warning("Image rejected (type or size), falling back to hotlink")
                return True, None, image_url
            
            # Determine filename and content type
            content_type = ctype.split(';')[0].strip() if ctype else 'image/jpeg'
            ext = mimetypes.guess_extension(content_type) or '.jpg'
            filename = f"image{ext}"
            
            # Prepare upload request to plugin endpoint
            url = urljoin(self.base_url, 'upload-image')
            headers = {
                'X-PassiveRanker-Key': self.api_key,
                'User-Agent': 'PassiveRanker/1.0'
            }
            
            # Prepare multipart form data
            files = {
                'image': (filename, body, content_type)
            }
            
            data = {}
            if title:
                data['title'] = title
            if alt_text:
                data['alt_text'] = alt_text
            if caption:
                data['caption'] = caption
            
            # Upload to WordPress via plugin (plugin handles deduplication)
            response = safe_request(
                'POST',
                url,
                files=files,
                data=data,
                headers=headers,
                timeout=30,
                verify=verify_ssl(),
                **_localhost_request_kwargs(self.site_url),
            )
            
            if response.status_code in [200, 201]:
                result = response.json()
                if result.get('success'):
                    attachment_id = result.get('attachment_id')
                    media_url = result.get('url')
                    reused = result.get('reused', False)
                    
                    if reused:
                        logger.info(f"Image already exists in WordPress: {media_url}")
                    else:
                        logger.info(f"Image uploaded via plugin: {media_url}")
                    
                    return True, attachment_id, media_url
                else:
                    error = result.get('error', 'Unknown error')
                    logger.warning(f"Plugin upload failed: {error}, falling back to hotlink")
                    return True, None, image_url
            else:
                logger.warning(f"Plugin endpoint returned {response.status_code}, falling back to hotlink")
                return True, None, image_url
        
        except Exception as e:
            logger.warning(f"Plugin upload error: {str(e)}, falling back to hotlink")
            return True, None, image_url
    
    def prepare_content_for_wordpress(
        self,
        content: str,
        title: str,
        show_attribution: bool = True,
        image_attributions: Optional[Dict] = None,
        language: str = 'en',
        warnings: Optional[list] = None,
    ) -> str:
        """
        Prepare content for WordPress:
        - Drop unresolved {image:} shortcodes
        - Rewrite external <img> hotlinks to WP /uploads/
        - Remove duplicate H1
        """
        try:
            updated, count = ingest_content_images(
                content,
                site_url=self.site_url,
                upload_image=self.upload_image,
                title=title,
                language=language,
                warnings=warnings,
            )
            logger.info("Plugin media ingest: %s image(s) uploaded/rewritten", count)
            return updated
        except Exception as e:
            logger.error(f"Error preparing content: {str(e)}")
            if warnings is not None:
                warnings.append(f"Image processing failed, content published unmodified: {e}")
            return content
