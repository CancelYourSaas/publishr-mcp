"""Ghost, Notion, Shopify, HubSpot and webhook publishers, the dispatcher and the MCP tools (HTTP mocked)."""

import time
from unittest.mock import patch

import jwt

import pytest

from passiveranker_core.publishers import dispatch
from passiveranker_mcp import server

PUBLIC = [(2, 1, 6, "", ("93.184.216.34", 0))]
GHOST_KEY = "abc123:" + "00" * 32
ARTICLE = {"title": "T", "content": "<h1>T</h1><p>Body</p>", "meta_description": "Meta", "slug": "my-slug"}


class Resp:
    def __init__(self, status=200, payload=None):
        self.status_code, self._payload, self.text, self.headers = status, payload if payload is not None else {}, "x", {}

    def json(self):
        return self._payload


@pytest.fixture
def http():
    """Records every outbound request; `routes` maps (method, url suffix) to a Resp."""
    calls, routes = [], {}

    def fake(method, url, **kwargs):
        calls.append((method, url, kwargs))
        for (m, suffix), resp in routes.items():
            if m == method and url.split("?")[0].endswith(suffix):
                return resp
        return Resp(404)

    with patch("socket.getaddrinfo", return_value=PUBLIC), patch("passiveranker_core.safe_url.requests.request", fake):
        yield calls, routes


def _body(calls, method, suffix):
    return [kw["json"] for m, u, kw in calls if m == method and u.split("?")[0].endswith(suffix)][-1]


def test_ghost_payload_is_draft_by_default(http):
    calls, routes = http
    routes[("POST", "/posts/")] = Resp(201, {"posts": [{"id": "g1", "url": "https://blog.example.com/my-slug/"}]})
    out = dispatch.publish("ghost", ARTICLE, {"url": "blog.example.com", "api_key": GHOST_KEY})
    assert out == {"url": "https://blog.example.com/my-slug/", "post_id": "g1"}
    post = _body(calls, "POST", "/posts/")["posts"][0]
    assert post["status"] == "draft" and post["html"] == ARTICLE["content"] and post["slug"] == "my-slug"
    assert calls[0][2]["headers"]["Authorization"].startswith("Ghost ")
    dispatch.publish("ghost", ARTICLE, {"url": "blog.example.com", "api_key": GHOST_KEY}, "publish")
    assert _body(calls, "POST", "/posts/")["posts"][0]["status"] == "published"


def test_ghost_rejects_bad_key(http):
    with pytest.raises(RuntimeError, match="Invalid Ghost Admin API key"):
        dispatch.publish("ghost", ARTICLE, {"url": "https://blog.example.com", "api_key": "nocolon:zz"})


def test_notion_payload(http):
    calls, routes = http
    routes[("GET", "/databases/12345678-1234-1234-1234-123456789012")] = Resp(
        200, {"properties": {"Headline": {"type": "title"}}}
    )
    routes[("POST", "/pages")] = Resp(200, {"id": "p1", "url": "https://notion.so/p1"})
    out = dispatch.publish(
        "notion", ARTICLE, {"api_key": "ntn_secret", "meta": {"database_id": "12345678123412341234123456789012"}}
    )
    assert out == {"url": "https://notion.so/p1", "post_id": "p1"}
    payload = _body(calls, "POST", "/pages")
    assert payload["parent"] == {"database_id": "12345678-1234-1234-1234-123456789012"}
    assert payload["properties"]["Headline"]["title"][0]["text"]["content"] == "T"
    assert [b["type"] for b in payload["children"]] == ["heading_1", "paragraph"]


def test_shopify_payload_is_unpublished_by_default(http):
    calls, routes = http
    routes[("GET", "/blogs.json")] = Resp(200, {"blogs": [{"id": 7, "handle": "journal"}]})
    routes[("POST", "/blogs/7/articles.json")] = Resp(201, {"article": {"id": 9, "handle": "my-slug"}})
    out = dispatch.publish("shopify", {**ARTICLE, "tags": ["a", "b"]}, {"url": "my-shop", "api_key": "shpat_secret"})
    assert out == {"url": "https://my-shop.myshopify.com/blogs/journal/my-slug", "post_id": "9"}
    article = _body(calls, "POST", "/blogs/7/articles.json")["article"]
    assert article["published"] is False and article["tags"] == "a, b" and article["handle"] == "my-slug"
    assert calls[0][1].startswith("https://my-shop.myshopify.com/admin/api/")
    assert calls[0][2]["headers"]["X-Shopify-Access-Token"] == "shpat_secret"


def test_hubspot_payload_and_paid_wall(http):
    calls, routes = http
    routes[("GET", "/cms/v3/blogs")] = Resp(200, {"results": [{"id": "55"}]})
    routes[("POST", "/cms/v3/blogs/posts")] = Resp(201, {"id": "h1", "url": "https://x.example/h1"})
    out = dispatch.publish("hubspot", ARTICLE, {"api_key": "pat-secret", "meta": {}})
    assert out == {"url": "https://x.example/h1", "post_id": "h1"}
    payload = _body(calls, "POST", "/cms/v3/blogs/posts")
    assert payload["state"] == "DRAFT" and payload["contentGroupId"] == "55" and payload["postBody"] == ARTICLE["content"]
    routes[("POST", "/cms/v3/blogs/posts")] = Resp(403)
    with pytest.raises(RuntimeError, match="Content Hub"):
        dispatch.publish("hubspot", ARTICLE, {"api_key": "pat-secret", "meta": {}})


def test_webhook_generic_and_custom_cms_payloads(http):
    calls, routes = http
    routes[("POST", "/hook")] = Resp(200, {"url": "https://site.example/p"})
    integ = {"url": "https://hooks.example.com/hook", "api_key": "whsec-secret"}
    out = dispatch.publish("webflow", ARTICLE, integ)
    assert out["url"] == "https://site.example/p"
    generic = _body(calls, "POST", "/hook")
    assert generic["status"] == "draft" and generic["content"] == ARTICLE["content"]
    assert calls[0][2]["headers"]["Authorization"] == "Bearer whsec-secret"
    dispatch.publish("next.js", ARTICLE, integ, "publish")
    cms = _body(calls, "POST", "/hook")
    assert cms["status"] == "published" and cms["content"] == {"html": ARTICLE["content"]} and cms["seo"]["meta_description"] == "Meta"


def test_dispatch_unknown_platform_and_private_url():
    with pytest.raises(ValueError, match="Unsupported"):
        dispatch.publish("myspace", ARTICLE, {})
    with pytest.raises(RuntimeError, match="not allowed|disallowed"):
        dispatch.publish("webhook", ARTICLE, {"url": "http://127.0.0.1:9/hook"})


def test_publish_failure_surfaces_publisher_error(http):
    _, routes = http
    routes[("POST", "/hook")] = Resp(500, {"error": "boom"})
    with pytest.raises(RuntimeError, match="boom"):
        dispatch.publish("webhook", ARTICLE, {"url": "https://hooks.example.com/hook"})


@pytest.mark.parametrize(
    "platform,route,integration",
    [
        ("ghost", ("GET", "/posts/"), {"url": "https://blog.example.com", "api_key": GHOST_KEY}),
        ("notion", ("GET", "/databases/12345678-1234-1234-1234-123456789012"), {"api_key": "t", "meta": {"database_id": "12345678123412341234123456789012"}}),
        ("shopify", ("GET", "/shop.json"), {"url": "my-shop", "api_key": "t"}),
        ("hubspot", ("GET", "/cms/v3/blogs/posts"), {"api_key": "t"}),
        ("webhook", None, {"url": "https://hooks.example.com/hook"}),
    ],
)
def test_check_never_writes(http, platform, route, integration):
    calls, routes = http
    if route:
        routes[route] = Resp(200, {})
    assert dispatch.check(platform, integration) == (True, "")
    assert all(m == "GET" for m, _, _ in calls)
    if route:
        routes[route] = Resp(401)
        ok, error = dispatch.check(platform, integration)
        assert not ok and "401" in error


def test_mcp_publish_article_from_env_defaults_to_draft(http, monkeypatch):
    calls, routes = http
    monkeypatch.setenv("SHOPIFY_STORE_DOMAIN", "my-shop.myshopify.com")
    monkeypatch.setenv("SHOPIFY_ACCESS_TOKEN", "shpat_env_secret")
    monkeypatch.setenv("SHOPIFY_BLOG_ID", "7")
    routes[("GET", "/blogs/7.json")] = Resp(200, {"blog": {"id": 7, "handle": "journal"}})
    routes[("POST", "/blogs/7/articles.json")] = Resp(201, {"article": {"id": 9, "handle": "h"}})
    out = server.publish_article("Shopify", "T", "<p>x</p>", tags=["a"])
    assert out["ok"] and out["platform"] == "shopify" and out["status"] == "draft" and out["id"] == "9"
    assert _body(calls, "POST", "/blogs/7/articles.json")["article"]["published"] is False
    assert "shpat_env_secret" not in str(out)


def test_mcp_notes_platforms_without_drafts(http, monkeypatch):
    _, routes = http
    monkeypatch.setenv("PUBLISH_WEBHOOK_URL", "https://hooks.example.com/hook")
    routes[("POST", "/hook")] = Resp(200, {})
    assert "endpoint decides" in server.publish_article("webhook", "T", "<p>x</p>")["note"]
    monkeypatch.setenv("NOTION_TOKEN", "ntn_secret_token")
    monkeypatch.setenv("NOTION_DATABASE_ID", "12345678123412341234123456789012")
    routes[("POST", "/pages")] = Resp(200, {"id": "p"})
    assert "no draft state" in server.publish_article("notion", "T", "<p>x</p>")["note"]


def test_mcp_errors_never_echo_secrets(http, monkeypatch):
    _, routes = http
    monkeypatch.setenv("GHOST_ADMIN_URL", "https://blog.example.com")
    monkeypatch.setenv("GHOST_ADMIN_API_KEY", "not-a-valid-key-secret")
    out = server.publish_article("ghost", "T", "<p>x</p>")
    assert out["ok"] is False and "not-a-valid-key-secret" not in str(out)
    out = server.test_connection("hubspot", secret="pat-eu1-very-secret-token", site_url="x")
    assert out["ok"] is False and "very-secret" not in str(out)


def test_mcp_validation(monkeypatch):
    for var in ("GHOST_ADMIN_URL", "GHOST_ADMIN_API_KEY", "NOTION_TOKEN", "NOTION_DATABASE_ID"):
        monkeypatch.delenv(var, raising=False)
    assert "GHOST_ADMIN_URL" in server.publish_article("ghost", "T", "<p>x</p>")["error"]
    assert "NOTION_DATABASE_ID" in server.test_connection("notion")["error"]
    assert server.publish_article("medium", "T", "<p>x</p>")["ok"] is False
    assert server.publish_article("ghost", "T", "<p>x</p>", status="private")["ok"] is False
    monkeypatch.setenv("GHOST_ADMIN_URL", "https://blog.example.com")
    monkeypatch.setenv("GHOST_ADMIN_API_KEY", "env-key-secret")
    with patch.object(server.dispatch, "publish") as publish:
        out = server.publish_article("ghost", "T", "<p>x</p>", site_url="https://other.example", secret="arg-key")
        assert publish.call_args.args[2]["url"] == "https://other.example" and publish.call_args.args[2]["api_key"] == "arg-key"
        assert out["ok"] is True


def test_wordpress_aliases_match_generic_tools(monkeypatch):
    for var in ("WP_SITE_URL", "WP_USERNAME", "WP_APP_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    assert server.test_connection("wordpress")["error"] == server.wordpress_test_connection()["error"]
    assert server.publish_article("wordpress", "t", "<p>x</p>")["ok"] is False


def test_ghost_jwt_is_valid_and_tags_pass_through(http):
    calls, routes = http
    routes[("POST", "/posts/")] = Resp(201, {"posts": [{"id": "g1", "url": "u"}]})
    dispatch.publish("ghost", {**ARTICLE, "tags": ["a", "b"], "target_keyword": "kw"}, {"url": "blog.example.com", "api_key": GHOST_KEY})
    headers = calls[0][2]["headers"]
    token = headers["Authorization"].removeprefix("Ghost ")
    assert jwt.get_unverified_header(token) == {"alg": "HS256", "typ": "JWT", "kid": "abc123"}
    claims = jwt.decode(token, bytes.fromhex("00" * 32), algorithms=["HS256"], audience="/admin/")
    assert 0 < claims["exp"] - time.time() <= 300 and claims["iat"] <= time.time()
    assert [t["name"] for t in _body(calls, "POST", "/posts/")["posts"][0]["tags"]] == ["a", "b", "kw"]


def test_shopify_rejects_foreign_domains_and_surfaces_auth_errors(http):
    calls, routes = http
    for url in ("evil.example.com", "https://my-shop.myshopify.com.evil.com", "https://x@evil.com"):
        with pytest.raises(RuntimeError, match="myshopify.com"):
            dispatch.publish("shopify", ARTICLE, {"url": url, "api_key": "t"})
    assert not calls
    routes[("GET", "/blogs.json")] = Resp(401)
    with pytest.raises(RuntimeError, match="rejected the access token"):
        dispatch.publish("shopify", ARTICLE, {"url": "my-shop", "api_key": "t"})


def test_notion_reports_truncation_and_flattening(http):
    _, routes = http
    routes[("GET", "/databases/12345678-1234-1234-1234-123456789012")] = Resp(200, {})
    routes[("POST", "/pages")] = Resp(200, {"id": "p1", "url": "u"})
    integ = {"api_key": "t", "meta": {"database_id": "12345678123412341234123456789012"}}
    out = dispatch.publish("notion", {**ARTICLE, "content": "<p>short</p>"}, integ)
    assert "warnings" not in out
    big = "<p>" + "y" * 2000 + "</p>" + "".join(f"<p>para {i}</p>" for i in range(100)) + "<ul><li>x</li></ul>"
    out = dispatch.publish("notion", {**ARTICLE, "content": big}, integ)
    assert len(out["warnings"]) == 3 and any("90 blocks" in w for w in out["warnings"])


def test_webhook_never_returns_endpoint_and_redacts_errors(http):
    _, routes = http
    endpoint = "https://hooks.zapier.com/hooks/catch/123/SECRETPATH/"
    routes[("POST", "/SECRETPATH/")] = Resp(200, {})
    out = dispatch.publish("webhook", ARTICLE, {"url": endpoint})
    assert out["url"] == "" and "SECRETPATH" not in str(out)
    routes[("POST", "/SECRETPATH/")] = Resp(500, {"error": f"failed posting to {endpoint}"})
    with pytest.raises(RuntimeError) as exc:
        dispatch.publish("webhook", ARTICLE, {"url": endpoint})
    assert "SECRETPATH" not in str(exc.value)


def test_webhook_request_exception_is_redacted(http):
    import requests

    endpoint = "https://hooks.example.com/hooks/SECRETPATH?token=abc"
    with patch("passiveranker_core.safe_url.requests.request", side_effect=requests.ConnectionError(f"failed {endpoint}")), patch(
        "socket.getaddrinfo", return_value=PUBLIC
    ):
        with pytest.raises(RuntimeError) as exc:
            dispatch.publish("webhook", ARTICLE, {"url": endpoint})
    assert "SECRETPATH" not in str(exc.value) and "token=abc" not in str(exc.value)


def test_webhook_handles_non_dict_json_bodies(http):
    _, routes = http
    routes[("POST", "/hook")] = Resp(200, [1, 2])
    assert dispatch.publish("webhook", ARTICLE, {"url": "https://hooks.example.com/hook"})["url"] == ""
    routes[("POST", "/hook")] = Resp(500, ["nope"])
    with pytest.raises(RuntimeError, match="status 500"):
        dispatch.publish("webhook", ARTICLE, {"url": "https://hooks.example.com/hook"})


def test_hubspot_legacy_fallback_only_on_404(http):
    calls, routes = http
    routes[("GET", "/cms/v3/blogs")] = Resp(200, {"results": [{"id": "55"}]})
    routes[("POST", "/cms/v3/blogs/posts")] = Resp(500)
    routes[("POST", "/content/api/v2/blog-posts")] = Resp(201, {"id": "legacy"})
    with pytest.raises(RuntimeError, match="500"):
        dispatch.publish("hubspot", ARTICLE, {"api_key": "t", "meta": {}})
    assert not any(u.endswith("/blog-posts") for _, u, _ in calls)
    routes[("POST", "/cms/v3/blogs/posts")] = Resp(404)
    assert dispatch.publish("hubspot", ARTICLE, {"api_key": "t", "meta": {}})["post_id"] == "legacy"


def test_download_bytes_is_capped_and_image_only(http):
    from passiveranker_core.publishers._common import download_bytes
    from passiveranker_core.publishers.wordpress._common import MAX_IMAGE_BYTES

    class Img(Resp):
        def __init__(self, ctype, length, body=b"x" * 10):
            super().__init__(200)
            self.headers = {"content-type": ctype, "content-length": str(length)}
            self.body = body

        def iter_content(self, chunk_size):
            yield self.body

        def close(self):
            pass

    _, routes = http
    routes[("GET", "/a.png")] = Img("image/png", 10)
    assert download_bytes("https://img.example.com/a.png") == (b"x" * 10, "image/png")
    routes[("GET", "/a.png")] = Img("text/html", 10)
    assert download_bytes("https://img.example.com/a.png") is None
    routes[("GET", "/a.png")] = Img("image/png", MAX_IMAGE_BYTES + 1)
    assert download_bytes("https://img.example.com/a.png") is None
    routes[("GET", "/a.png")] = Img("image/png", 10, b"x" * (MAX_IMAGE_BYTES + 1))
    assert download_bytes("https://img.example.com/a.png") is None


def test_error_strips_and_redacts_short_secrets_echoed_by_remote(http, monkeypatch):
    _, routes = http
    assert server._error(ValueError("bad abcd here"), "  abcd  ")["error"] == "bad *** here"
    routes[("POST", "/hook")] = Resp(401, {"error": "invalid secret tok-9"})
    out = server.publish_article("webhook", "T", "<p>x</p>", site_url="https://hooks.example.com/hook", secret=" tok-9 ")
    assert out["ok"] is False and "tok-9" not in str(out)
