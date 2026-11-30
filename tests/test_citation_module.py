"""Unit tests for citation_module FAQ mode, citing mode, and HTML helpers."""

from passiveranker_core.scoring.citation_module import (
    citation_prompt_section,
    extract_faq_from_html,
    has_faq_heading,
    normalize_citing_mode,
    normalize_faq_mode,
    resolve_include_sources,
    should_include_citing,
    should_include_faq,
    strip_fingerprint_attrs,
)


def test_faq_mode_normalize():
    assert normalize_faq_mode("AUTO") == "auto"
    assert normalize_faq_mode("weird") == "auto"
    assert normalize_faq_mode("never") == "never"


def test_should_include_faq_modes():
    assert should_include_faq("always", "buy cheap widgets") is True
    assert should_include_faq("never", "how to rank") is False
    assert should_include_faq("auto", "how to improve SEO") is True
    assert should_include_faq("auto", "buy coupon discount") is False


def test_citing_mode_normalize_and_resolve():
    assert normalize_citing_mode("ALWAYS") == "always"
    assert normalize_citing_mode("weird") == "auto"
    assert normalize_citing_mode("random") == "auto"
    assert should_include_citing("always", "buy cheap widgets") is True
    assert should_include_citing("never", "how to rank") is False
    assert should_include_citing("auto", "how to write meta descriptions") is True
    assert should_include_citing("auto", "buy coupon discount") is False
    assert resolve_include_sources({"citing_mode": "never"}) is False
    assert resolve_include_sources({"citing_mode": "always"}) is True
    assert resolve_include_sources(
        {"citing_mode": "auto"}, keyword="how to improve SEO"
    ) is True
    assert resolve_include_sources(
        {"citing_mode": "auto"}, keyword="buy cheap widgets"
    ) is False
    assert resolve_include_sources({"include_sources": False}) is False
    assert resolve_include_sources({}) is True


def test_citation_prompt_skips_sources_when_disabled():
    text = citation_prompt_section(include_faq=False, include_sources=False)
    assert "SOURCES: SKIP" in text or "SKIP for this article" in text
    assert 'Return "sources": []' in text
    assert "SOURCES SECTION (required)" not in text


def test_strip_fingerprint_attrs():
    html = '<p class="cite" id="x" data-pr="1">Hi</p><a href="https://a.com" class="link">A</a>'
    out = strip_fingerprint_attrs(html)
    assert "class=" not in out
    assert "id=" not in out
    assert "data-pr" not in out
    assert 'href="https://a.com"' in out


def test_faq_heading_and_extract():
    html = """
    <h2>Frequently asked questions</h2>
    <h3>What is SEO?</h3>
    <p>Search engine optimization helps pages rank.</p>
    <h2>Sources</h2>
    <ul><li><a href="https://example.com">Example</a></li></ul>
    """
    assert has_faq_heading(html)
    faq = extract_faq_from_html(html)
    assert len(faq) == 1
    assert faq[0]["question"] == "What is SEO?"
