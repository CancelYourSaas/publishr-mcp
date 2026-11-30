"""WordPress REST API Publishing Service"""

import requests
import logging
from typing import Dict, Optional, Tuple
from dataclasses import dataclass, field
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

from passiveranker_core.publishers.wordpress._common import (
    download_image,
    image_allowed,
    verify_ssl as _env_verify_ssl,
)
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


@dataclass
class WordPressCredentials:
    """WordPress site credentials"""
    site_url: str
    username: str
    app_password: str  # WordPress Application Password


@dataclass
class WordPressPost:
    """WordPress post data"""
    title: str
    content: str
    status: str = 'draft'  # draft, publish, pending
    excerpt: str = ''
    slug: str = ''
    featured_media: Optional[int] = None  # WP attachment ID
    meta_description: str = ''
    categories: list = field(default_factory=list)  # WP term IDs
    tags: list = field(default_factory=list)  # WP term IDs


class WordPressPublisher:
    """Handles publishing to WordPress via REST API"""
    
    def __init__(self, credentials: WordPressCredentials, verify_ssl: Optional[bool] = None):
        self.credentials = credentials
        self.site_url = assert_public_http_url(credentials.site_url.rstrip('/'))
        self.api_base = f"{self.site_url}/wp-json/wp/v2"
        self.auth = (credentials.username, credentials.app_password)
        self.verify_ssl = _env_verify_ssl() if verify_ssl is None else verify_ssl
        self.last_error = ''
        logger.info(f"Initialized REST API publisher for: {credentials.site_url}")
    
    def publish_post(self, post: WordPressPost) -> Tuple[bool, Optional[str], Optional[Dict]]:
        """
        Publish a post to WordPress
        
        Args:
            post: WordPressPost object containing post data
        
        Returns:
            Tuple of (success, published_url, response_data or error_dict)
        """
        try:
            # Prepare post data
            post_data = {
                'title': post.title,
                'content': post.content,
                'status': post.status,
                'excerpt': post.excerpt,
            }
            
            if post.slug:
                post_data['slug'] = post.slug
            if post.featured_media:
                post_data['featured_media'] = post.featured_media
            if post.categories:
                post_data['categories'] = post.categories
            if post.tags:
                post_data['tags'] = post.tags
            if post.meta_description and not post.excerpt:
                post_data['excerpt'] = post.meta_description
            
            # Make API request
            response = safe_request(
                'POST',
                f"{self.api_base}/posts",
                json=post_data,
                auth=self.auth,
                headers={'Content-Type': 'application/json'},
                timeout=60,
                verify=self.verify_ssl,
                **_localhost_request_kwargs(self.site_url),
            )
            
            # Handle response
            if response.status_code == 201:
                data = response.json()
                published_url = data.get('link', '')
                post_id = data.get('id', '')
                
                logger.info(f"Published to WordPress: {published_url}")
                return True, published_url, {'id': post_id, 'link': published_url}
            
            elif response.status_code == 401:
                logger.error("WordPress authentication failed")
                return False, None, {'error': 'Authentication failed', 'status': 401}
            
            elif response.status_code == 429:
                logger.error("WordPress rate limit exceeded")
                retry_after = response.headers.get('Retry-After', '60')
                return False, None, {'error': 'Rate limit exceeded', 'status': 429, 'retry_after': retry_after}
            
            elif response.status_code >= 500:
                error_msg = response.json().get('message', 'Server error') if response.text else 'Server error'
                logger.error(f"WordPress server error: {error_msg}")
                return False, None, {'error': error_msg, 'status': response.status_code}
            
            else:
                error_msg = response.json().get('message', 'Unknown error') if response.text else 'Unknown error'
                logger.error(f"WordPress API error: {error_msg}")
                return False, None, {'error': error_msg, 'status': response.status_code}
        
        except requests.exceptions.Timeout:
            logger.error("WordPress API timeout")
            return False, None, {'error': 'Request timeout'}
        
        except requests.exceptions.ConnectionError:
            logger.error("WordPress connection error")
            return False, None, {'error': 'Connection failed'}
        
        except Exception as e:
            logger.error(f"WordPress publishing exception: {str(e)}")
            return False, None, {'error': str(e)}
    
    def resolve_term_ids(self, taxonomy: str, names: list) -> list:
        """Map category/tag names to WP term IDs (exact name match, else create). Unresolvable names are skipped."""
        ids = []
        for name in names or []:
            name = str(name).strip()
            if not name:
                continue
            try:
                found = safe_request(
                    'GET',
                    f"{self.api_base}/{taxonomy}",
                    params={'search': name, 'per_page': 20},
                    auth=self.auth,
                    timeout=30,
                    verify=self.verify_ssl,
                )
                match = next(
                    (t for t in (found.json() if found.status_code == 200 else [])
                     if str(t.get('name', '')).strip().lower() == name.lower()),
                    None,
                )
                if match is None:
                    created = safe_request(
                        'POST',
                        f"{self.api_base}/{taxonomy}",
                        json={'name': name},
                        auth=self.auth,
                        timeout=30,
                        verify=self.verify_ssl,
                    )
                    match = created.json() if created.status_code == 201 else None
                if match and match.get('id'):
                    ids.append(int(match['id']))
                else:
                    logger.warning(f"Could not resolve {taxonomy} term '{name}'")
            except Exception as e:
                logger.warning(f"Could not resolve {taxonomy} term '{name}': {str(e)}")
        return ids

    def test_connection(self) -> bool:
        self.last_error = ''
        """
        Test WordPress API connection and credentials
        
        Returns:
            bool: True if connection successful, False otherwise
        """
        try:
            logger.info(f"Testing connection to: {self.api_base}/users/me")
            
            response = safe_request(
                'GET',
                f"{self.api_base}/users/me",
                auth=self.auth,
                timeout=30,
                verify=self.verify_ssl,
                **_localhost_request_kwargs(self.site_url),
            )
            
            logger.info(f"Response status: {response.status_code}")
            
            if response.status_code == 200:
                logger.info("WordPress connection test successful")
                return True
            else:
                logger.error(f"WordPress connection test failed: {response.status_code} - {response.text}")
                self.last_error = f"HTTP {response.status_code}"
                return False
                
        except requests.exceptions.Timeout:
            logger.error("WordPress connection test timeout")
            self.last_error = 'timeout'
            return False
            
        except requests.exceptions.ConnectionError:
            logger.error("WordPress connection test failed: Connection error")
            self.last_error = 'connection error'
            return False
            
        except Exception as e:
            logger.error(f"WordPress connection test failed: {str(e)}")
            self.last_error = str(e)
            return False
    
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
        Upload an image to WordPress media library via REST API.

        For Pollinations URLs (often 401/403 on anonymous GET), pass ai_prompt
        or image_bytes so we can fetch via authenticated API.
        """
        try:
            logger.info(f"Uploading image to WordPress: {(image_url or '')[:120]}")

            body = image_bytes
            ctype = content_type or 'image/jpeg'

            if body is None:
                body, ctype = self._download_image_bytes(
                    image_url,
                    ai_prompt=ai_prompt,
                )
            if not body:
                logger.error("Failed to obtain image bytes for upload")
                return False, None, None
            if not image_allowed(body, ctype):
                logger.error("Image rejected (type or size)")
                return False, None, None

            # Skip broken hash dedup - WP REST does not filter custom meta by default,
            # so meta_key queries falsely return the first media item.
            import hashlib
            image_hash = hashlib.md5(body).hexdigest()

            ext = mimetypes.guess_extension(ctype) or '.jpg'
            if ext == '.jpe':
                ext = '.jpg'
            safe_title = (title or alt_text or 'image').strip()[:60] or 'image'
            safe_title = "".join(c if c.isalnum() or c in '-_' else '-' for c in safe_title)
            filename = f"{safe_title}{ext}"

            headers = {
                'Content-Type': ctype,
                'Content-Disposition': f'attachment; filename="{filename}"'
            }

            response = safe_request(
                'POST',
                f"{self.api_base}/media",
                data=body,
                headers=headers,
                auth=self.auth,
                timeout=120,
                verify=self.verify_ssl
            )

            if response.status_code == 201:
                data = response.json()
                attachment_id = data.get('id')
                media_url = data.get('source_url')

                if title or alt_text or caption:
                    meta_data = {}
                    if title:
                        meta_data['title'] = title
                    if alt_text:
                        meta_data['alt_text'] = alt_text
                    if caption:
                        meta_data['caption'] = caption

                    safe_request(
                        'POST',
                        f"{self.api_base}/media/{attachment_id}",
                        json=meta_data,
                        auth=self.auth,
                        timeout=30,
                        verify=self.verify_ssl
                    )

                self._store_image_hash(attachment_id, image_hash)

                logger.info(f"Image uploaded successfully: {media_url}")
                return True, attachment_id, media_url
            else:
                logger.error(f"Image upload failed: {response.status_code} - {response.text}")
                return False, None, None

        except Exception as e:
            logger.error(f"Image upload error: {str(e)}")
            return False, None, None

    def _download_image_bytes(
        self,
        image_url: str,
        ai_prompt: Optional[str] = None,
    ) -> Tuple[Optional[bytes], str]:
        """Download image bytes from a public URL (ai_prompt is accepted but unused here)."""
        _ = ai_prompt
        if not image_url or image_url.startswith("data:"):
            return None, "image/jpeg"

        downloaded = download_image(image_url, timeout=120)
        return downloaded if downloaded else (None, "image/jpeg")

    def _find_existing_image_by_hash(self, image_hash: str) -> Optional[Dict]:
        """Disabled: WP REST meta_key filter is unreliable without register_meta."""
        return None
    
    def _store_image_hash(self, attachment_id: int, image_hash: str):
        """
        Store image hash as WordPress post meta via REST API
        
        Args:
            attachment_id: WordPress attachment ID
            image_hash: MD5 hash of image content
        """
        try:
            safe_request(
                'POST',
                f"{self.api_base}/media/{attachment_id}",
                json={
                    'meta': {
                        '_pr_image_hash': image_hash
                    }
                },
                auth=self.auth,
                timeout=10,
                verify=self.verify_ssl
            )
        
        except Exception as e:
            logger.debug(f"Could not store image hash: {str(e)}")
    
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
            logger.info("WordPress media ingest: %s image(s) uploaded/rewritten", count)
            return updated
        except Exception as e:
            logger.error(f"Error preparing content: {str(e)}")
            if warnings is not None:
                warnings.append(f"Image processing failed, content published unmodified: {e}")
            return content
