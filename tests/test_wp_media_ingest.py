"""Unit tests for WordPress media ingest rewriter."""

from unittest.mock import MagicMock

from passiveranker_core.publishers.wordpress.media_ingest import ingest_content_images


def test_rewrites_external_img_to_wp_upload():
    content = (
        '<h1>Title</h1><p>Hi</p>'
        '<figure><img src="https://gen.pollinations.ai/image/foo" '
        'alt="foo" data-full-src="https://gen.pollinations.ai/image/foo" '
        'data-source="pollinations" /></figure>'
    )
    uploads = []

    def upload_image(image_url, title=None, alt_text=None, caption=None, **kwargs):
        uploads.append(image_url)
        return True, 99, "http://127.0.0.1:8088/wp-content/uploads/2026/07/foo.jpg"

    out, count = ingest_content_images(
        content,
        site_url="http://127.0.0.1:8088",
        upload_image=upload_image,
        title="Title",
    )
    assert count == 1
    assert "/wp-content/uploads/" in out
    assert "pollinations" not in out
    assert "<h1" not in out  # first H1 removed
    assert uploads


def test_resolves_shortcode_via_upload():
    content = "<p>Before</p>\n{image:mountain lake}\n<p>After</p>"

    fake = MagicMock()
    fake.url = "https://cdn.example/stock.jpg"
    fake.thumbnail_url = "https://cdn.example/stock-thumb.jpg"
    fake.alt_text = "mountain lake"
    fake.source = "pixabay"
    fake.prompt = None
    fake.image_bytes = None
    fake.content_type = "image/jpeg"

    def upload_image(image_url, title=None, alt_text=None, caption=None, **kwargs):
        return True, 7, "http://127.0.0.1:8088/wp-content/uploads/2026/07/lake.jpg"

    out, count = ingest_content_images(
        content,
        site_url="http://127.0.0.1:8088",
        upload_image=upload_image,
        resolve_shortcode_image=lambda q: fake,
    )
    assert count == 1
    assert "{image:" not in out
    assert "/wp-content/uploads/" in out

