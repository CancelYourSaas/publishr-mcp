"""Image ingest limits for untrusted HTML (size, type, count) and publisher defaults."""

from unittest.mock import patch

from passiveranker_core.publishers.wordpress import _common
from passiveranker_core.publishers.wordpress.media_ingest import ingest_content_images
from passiveranker_core.publishers.wordpress.rest_api_publisher import WordPressPost
from passiveranker_core.writer.prompt import build_article_prompt


class FakeResp:
    def __init__(self, ctype="image/png", chunks=(b"x" * 10,), length=None, status=200):
        self.status_code = status
        self.headers = {"content-type": ctype}
        if length is not None:
            self.headers["content-length"] = str(length)
        self._chunks = chunks
        self.closed = False
        self.read = 0

    def iter_content(self, chunk_size=0):
        for c in self._chunks:
            self.read += len(c)
            yield c

    def close(self):
        self.closed = True


def _download(resp):
    with patch.object(_common, "safe_request", return_value=resp) as req:
        out = _common.download_image("https://img.example/a.png")
    assert req.call_args.kwargs["stream"] is True
    assert resp.closed
    return out


def test_download_accepts_small_image():
    assert _download(FakeResp()) == (b"x" * 10, "image/png")


def test_download_rejects_non_image_type():
    assert _download(FakeResp(ctype="text/html")) is None
    assert _download(FakeResp(ctype="image/svg+xml")) is None


def test_download_rejects_declared_oversize():
    assert _download(FakeResp(length=_common.MAX_IMAGE_BYTES + 1)) is None


def test_download_aborts_streaming_oversize():
    big = [b"x" * (4 * 1024 * 1024)] * 10
    resp = FakeResp(chunks=big)
    assert _download(resp) is None
    assert resp.read < 40 * 1024 * 1024 and resp.read <= 12 * 1024 * 1024


def test_image_allowed_checks_type_and_size():
    assert _common.image_allowed(b"x", "image/webp")
    assert not _common.image_allowed(b"x", "application/pdf")
    assert not _common.image_allowed(b"", "image/png")
    assert not _common.image_allowed(b"x" * (_common.MAX_IMAGE_BYTES + 1), "image/png")


def test_ingest_caps_images_and_warns():
    html = "".join(f'<p><img src="https://cdn.example/{i}.jpg" alt="a{i}"></p>' for i in range(25))
    uploads = []

    def upload(image_url, **kw):
        uploads.append(image_url)
        return True, 1, f"https://site.test/wp-content/uploads/{len(uploads)}.jpg"

    warnings = []
    out, count = ingest_content_images(
        html, site_url="https://site.test", upload_image=upload, warnings=warnings
    )
    assert len(uploads) == 20 and count == 20
    assert out.count("cdn.example") == 5
    assert warnings and "5 image(s)" in warnings[0]


def test_shortcodes_without_resolver_are_dropped():
    out, count = ingest_content_images(
        "<p>a</p>{image:cat}<p>b</p>", site_url="https://site.test", upload_image=lambda **kw: (False, None, None)
    )
    assert "{image:" not in out and count == 0


def test_verify_ssl_off_disables_warnings_only_at_call_time(monkeypatch):
    monkeypatch.setenv("WORDPRESS_VERIFY_SSL", "1")
    assert _common.verify_ssl() is True
    monkeypatch.setenv("WORDPRESS_VERIFY_SSL", "0")
    assert _common.verify_ssl() is False


def test_post_defaults_to_draft():
    assert WordPressPost(title="t", content="c").status == "draft"


def test_bad_words_from_writing_style_reach_prompt():
    p = build_article_prompt("seo", writing_style={"bad_words": ["synergy", "leverage"]})
    assert "HARD BAN" in p and "synergy, leverage" in p
    both = build_article_prompt(
        "seo", business_intelligence={"bad_words": ["cheap", "synergy"]}, writing_style={"bad_words": ["synergy"]}
    )
    assert "cheap, synergy" in both and both.count("synergy") == 1


def test_non_numeric_style_levels_do_not_crash():
    p = build_article_prompt("seo", writing_style={"humor_level": "high", "cockiness": None, "swear_words": "3"})
    assert "Swear Words: 3/10" in p and "Humor Level" not in p
