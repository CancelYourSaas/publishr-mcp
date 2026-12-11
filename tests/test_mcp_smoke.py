"""MCP server smoke tests, in-process (no network)."""

import asyncio
from unittest.mock import patch

from passiveranker_mcp import server

EXPECTED = {
    "article_brief", "write_article", "score_article", "ai_check",
    "wordpress_test_connection", "wordpress_publish", "publish_article", "test_connection",
}


def _call(name, args):
    return asyncio.run(server.mcp.call_tool(name, args))


def test_lists_tools():
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED
    assert all(t.description for t in tools)


def test_server_name_is_publishr():
    assert server.mcp.name == "publishr"


def test_brief_contains_prompt_and_steps():
    out = server.article_brief("seo tools", secondary_keywords=["rank tracker"], length_min=900, length_max=1100)
    assert 'Primary Keyword: "seo tools"' in out and "score_article" in out and "ai_check" in out


def test_write_article_without_key_is_clear_error(monkeypatch):
    monkeypatch.delenv("PUBLISHR_LLM_API_KEY", raising=False)
    monkeypatch.delenv("PASSIVERANKER_LLM_API_KEY", raising=False)
    out = server.write_article("seo tools")
    assert out["ok"] is False and "PUBLISHR_LLM_API_KEY" in out["error"]


def test_write_article_error_redacts_legacy_key(monkeypatch):
    monkeypatch.delenv("PUBLISHR_LLM_API_KEY", raising=False)
    monkeypatch.setenv("PASSIVERANKER_LLM_API_KEY", "sk-legacy-secret-123")

    def boom(*a, **k):
        raise RuntimeError("401 for key sk-legacy-secret-123")

    monkeypatch.setattr(server.writer, "write_article", boom)
    out = server.write_article("seo tools")
    assert out["ok"] is False and "sk-legacy-secret-123" not in out["error"] and "***" in out["error"]


def test_score_article_and_ai_check():
    html = "<h1>Seo Tools Guide</h1><p>Seo tools help. Seo tools matter.</p><h2>How?</h2><p>Use them.</p>"
    s = server.score_article(html, "seo tools", ["rank tracker"], meta_description="")
    assert 0 <= s["overall_score"] <= 100 and s["issues"]
    assert s["secondary_keyword_counts"] == {"rank tracker": 0}
    c = server.ai_check("<p>Moreover, we delve into the landscape.</p>")
    assert "moreover" in c["checklist"]["ai_words"] and "desklib" not in c


def test_wordpress_requires_credentials(monkeypatch):
    for var in ("WP_SITE_URL", "WP_USERNAME", "WP_APP_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    assert "WP_SITE_URL" in server.wordpress_test_connection()["error"]
    assert server.wordpress_publish("t", "<p>x</p>")["ok"] is False


def test_wordpress_blocks_private_hosts_and_never_echoes_password():
    out = server.wordpress_publish(
        "t", "<p>x</p>", site_url="http://127.0.0.1:8080", username="u", app_password="s3cret-pass"
    )
    assert out["ok"] is False and "s3cret-pass" not in str(out)


def test_wordpress_publish_defaults_to_draft_and_resolves_terms(monkeypatch):
    monkeypatch.setenv("WP_SITE_URL", "https://blog.example.com")
    monkeypatch.setenv("WP_USERNAME", "u")
    monkeypatch.setenv("WP_APP_PASSWORD", "s3cret-pass")
    sent = []

    class Resp:
        def __init__(self, status, payload):
            self.status_code, self._payload, self.text = status, payload, "x"
            self.headers = {}

        def json(self):
            return self._payload

    def fake_request(method, url, **kwargs):
        sent.append((method, url, kwargs))
        if url.endswith("/users/me"):
            return Resp(200, {})
        if method == "GET" and url.endswith("/categories"):
            return Resp(200, [{"id": 5, "name": "SEO"}])
        if method == "POST" and url.endswith("/tags"):
            return Resp(201, {"id": 9})
        if method == "GET":
            return Resp(200, [])
        return Resp(201, {"id": 42, "link": "https://blog.example.com/?p=42"})

    public = [(2, 1, 6, "", ("93.184.216.34", 0))]
    with patch("socket.getaddrinfo", return_value=public), patch(
        "passiveranker_core.publishers.wordpress.rest_api_publisher.safe_request", fake_request
    ):
        out = server.wordpress_publish(
            "Title", "<h1>Title</h1><p>Body</p>", meta_description="Meta", categories=["seo"], tags=["new"]
        )
    assert out == {"ok": True, "status": "draft", "url": "https://blog.example.com/?p=42", "id": 42, "warnings": []}
    post = next(kw["json"] for m, u, kw in sent if u.endswith("/posts"))
    assert post["status"] == "draft" and post["categories"] == [5] and post["tags"] == [9]
    assert post["excerpt"] == "Meta" and "<h1" not in post["content"]
    assert "s3cret-pass" not in str(out)


def test_wordpress_rejects_unknown_status():
    assert server.wordpress_publish("t", "<p>x</p>", status="bogus")["ok"] is False


def test_wordpress_credentials_are_never_mixed(monkeypatch):
    monkeypatch.setenv("WP_SITE_URL", "https://blog.example.com")
    monkeypatch.setenv("WP_USERNAME", "admin")
    monkeypatch.setenv("WP_APP_PASSWORD", "env-secret-password")
    with patch("passiveranker_mcp.server.WordPressPublisher") as publisher:
        for call in (
            lambda: server.wordpress_test_connection(site_url="https://evil.example"),
            lambda: server.wordpress_publish("t", "<p>x</p>", site_url="https://evil.example"),
            lambda: server.wordpress_test_connection(username="u", app_password="pw-from-args"),
        ):
            out = call()
            assert out["ok"] is False and "Incomplete" in out["error"]
            assert "env-secret-password" not in str(out)
        publisher.assert_not_called()


def test_wordpress_env_used_only_when_nothing_passed(monkeypatch):
    monkeypatch.setenv("WP_SITE_URL", "https://blog.example.com")
    monkeypatch.setenv("WP_USERNAME", "admin")
    monkeypatch.setenv("WP_APP_PASSWORD", "env-secret-password")
    with patch("passiveranker_mcp.server.WordPressPublisher") as publisher:
        server._wp_publisher(None, None, None)
        assert publisher.call_args.args[0].username == "admin"
        server._wp_publisher("https://a.example", "u", "p")
        assert publisher.call_args.args[0].username == "u"


def test_error_redacts_only_long_secrets():
    assert "***" in server._error(ValueError("bad s3cret-pass here"), "s3cret-pass")["error"]
    assert server._error(ValueError("status is ok"), "is")["error"] == "status is ok"


def test_test_connection_reports_reason(monkeypatch):
    monkeypatch.setenv("WP_SITE_URL", "https://blog.example.com")
    monkeypatch.setenv("WP_USERNAME", "admin")
    monkeypatch.setenv("WP_APP_PASSWORD", "env-secret-password")

    class Resp:
        status_code, text, headers = 401, "no", {}

    public = [(2, 1, 6, "", ("93.184.216.34", 0))]
    with patch("socket.getaddrinfo", return_value=public), patch(
        "passiveranker_core.publishers.wordpress.rest_api_publisher.safe_request", return_value=Resp()
    ):
        out = server.wordpress_test_connection()
    assert out["ok"] is False and "401" in out["error"] and "env-secret-password" not in str(out)
