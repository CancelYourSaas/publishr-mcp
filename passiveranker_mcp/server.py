"""PassiveRanker MCP server (stdio): write, score and publish SEO articles."""

import os
import re
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from passiveranker_core.publishers.wordpress.rest_api_publisher import (
    WordPressCredentials,
    WordPressPost,
    WordPressPublisher,
)
from passiveranker_core.scoring import ai_check as ai_check_mod
from passiveranker_core.scoring.citation_module import should_include_faq
from passiveranker_core.scoring.seo_scorer import analyze_seo, as_dict, keyword_occurrence_count
from passiveranker_core.writer import writer
from passiveranker_core.writer.prompt import build_article_prompt

mcp = FastMCP("passiveranker")

WP_STATUSES = ("draft", "publish", "pending", "private")


def _wp_publisher(site_url: Optional[str], username: Optional[str], app_password: Optional[str]):
    """All three from args, or all three from WP_SITE_URL / WP_USERNAME / WP_APP_PASSWORD, never mixed."""
    passed = (site_url, username, app_password)
    if any(passed):
        if not all(passed):
            raise ValueError(
                "Incomplete WordPress credentials: pass site_url, username and app_password together "
                "(environment variables are not mixed in), or pass none to use the environment."
            )
        creds = WordPressCredentials(site_url=site_url, username=username, app_password=app_password)
    else:
        creds = WordPressCredentials(
            site_url=os.getenv("WP_SITE_URL", ""),
            username=os.getenv("WP_USERNAME", ""),
            app_password=os.getenv("WP_APP_PASSWORD", ""),
        )
        if not (creds.site_url and creds.username and creds.app_password):
            raise ValueError(
                "WordPress credentials missing: pass site_url, username and app_password, "
                "or set WP_SITE_URL, WP_USERNAME and WP_APP_PASSWORD."
            )
    return WordPressPublisher(creds), creds.app_password


def _error(exc: Exception, secret: str = "") -> Dict[str, Any]:
    """Error result that never echoes the secret back."""
    message = str(exc)
    if len(secret) >= 8:
        message = message.replace(secret, "***")
    return {"ok": False, "error": message}


@mcp.tool()
def article_brief(
    keyword: str,
    secondary_keywords: Optional[List[str]] = None,
    language: str = "en",
    length_min: int = 1200,
    length_max: int = 1800,
    business_context: Optional[str] = None,
    writing_style: Optional[Dict[str, Any]] = None,
    internal_links: Optional[List[Dict[str, str]]] = None,
) -> str:
    """Get the full SEO article writing brief, so YOU (the host model) write the article. No API key needed.

    Returns a complete prompt (keyword placement, structure, linking, FAQ, sources, human-sounding
    style rules) plus the steps to follow afterwards: write the article, run score_article and fix
    the listed issues, run ai_check and rewrite AI tells, then optionally wordpress_publish.

    keyword: primary keyword (the title and H1 start with it).
    secondary_keywords: extra keywords to weave in naturally.
    language: ISO code such as en, sv, de, fr, es.
    length_min / length_max: word count band for the article body.
    business_context: free text about the business, audience and tone to write for.
    writing_style: optional dict, e.g. {"tone": "friendly", "formality": "casual", "bad_words": [...]}.
    internal_links: real pages the article may link to, e.g. [{"title": "Pricing", "url": "https://x.com/pricing"}].
    """
    prompt = build_article_prompt(
        keyword,
        secondary_keywords=secondary_keywords,
        language=language,
        length_min=length_min,
        length_max=length_max,
        business_context=business_context,
        internal_links=internal_links,
        writing_style=writing_style,
        include_faq=should_include_faq("auto", keyword),
    )
    secondary = secondary_keywords or []
    return (
        "You are the writer. Write the article described in the BRIEF below yourself, as the JSON "
        "object it asks for (title, meta_description, content as HTML, faq, sources).\n"
        "Then:\n"
        f"1. Call score_article with html=<content>, primary_keyword={keyword!r}, "
        f"secondary_keywords={secondary!r}, title, meta_description, length_min={length_min}, "
        f"length_max={length_max}. Fix every issue it lists and re-score until the score is 90 or higher.\n"
        "2. Call ai_check with the final html. Rewrite sentences that use the flagged AI words and phrases.\n"
        "3. Only if the user asked to publish, call wordpress_publish (it saves a draft by default).\n\n"
        "BRIEF:\n" + prompt
    )


@mcp.tool()
def write_article(
    keyword: str,
    secondary_keywords: Optional[List[str]] = None,
    language: str = "en",
    length_min: int = 1200,
    length_max: int = 1800,
    business_context: Optional[str] = None,
    writing_style: Optional[Dict[str, Any]] = None,
    internal_links: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Write and score a complete SEO article using your own LLM key (bring your own key).

    Needs PASSIVERANKER_LLM_API_KEY in the server environment, plus PASSIVERANKER_LLM_BASE_URL for
    non-OpenAI providers (e.g. https://api.deepseek.com) and optionally PASSIVERANKER_LLM_MODEL.
    Without a key this returns an error: use article_brief instead and write the article yourself.

    Returns title, slug, meta_description, content (HTML), seo_score, seo (score breakdown with
    issues), faq, sources, related_keywords and warnings. Arguments are the same as article_brief.
    """
    try:
        result = writer.write_article(
            keyword,
            secondary_keywords=secondary_keywords,
            language=language,
            length_min=length_min,
            length_max=length_max,
            business_context=business_context,
            writing_style=writing_style,
            internal_links=internal_links,
        )
    except Exception as exc:
        return _error(exc, os.getenv("PASSIVERANKER_LLM_API_KEY", ""))
    return {"ok": True, **result}


@mcp.tool()
def score_article(
    html: str,
    primary_keyword: str,
    secondary_keywords: Optional[List[str]] = None,
    title: str = "",
    meta_description: str = "",
    length_min: int = 1200,
    length_max: int = 1800,
    require_images: bool = False,
    require_internal_links: bool = False,
) -> Dict[str, Any]:
    """Score an article's on-page SEO from 0 to 100 and list what to fix.

    Checks keyword placement (title, H1, intro, H2), title and meta length, heading structure,
    keyword density (anti-stuffing), word count band, outbound citations, a Sources section, FAQ,
    lists, question headings and readability. 90 or higher is the publish floor.

    html: the article body HTML (one H1, then H2/H3 sections).
    primary_keyword: the exact phrase the article targets.
    secondary_keywords: scored for occurrence counts only.
    title: the SEO title (30-60 chars). Defaults to the H1 text when empty.
    meta_description: the snippet text (120-160 chars).
    length_min / length_max: expected body word count band.
    require_images / require_internal_links: turn on image and internal-link scoring (off by default).

    Returns overall score, factor_scores, word_count, keyword_density, link and image counts, and
    issues (plain-language fixes).
    """
    if not title:
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
        title = re.sub(r"<[^>]+>", "", h1.group(1)).strip() if h1 else ""
    result = as_dict(
        analyze_seo(
            title=title,
            content=html,
            meta_description=meta_description,
            keyword=primary_keyword,
            word_min=length_min,
            word_max=length_max,
            require_internal_links=require_internal_links,
            require_images=require_images,
            expect_faq=should_include_faq("auto", primary_keyword),
        )
    )
    result["secondary_keyword_counts"] = {
        k: keyword_occurrence_count(html, k) for k in (secondary_keywords or [])
    }
    return result


@mcp.tool()
def ai_check(html: str, use_models: bool = False) -> Dict[str, Any]:
    """Check an article for AI-writing tells, free and local.

    Always returns a checklist: AI-favoured words and phrases found, em dashes per 1000 words,
    "not just X but Y" constructions, three-item lists, sentence length variation (a value under
    0.4 reads as machine-written) and the most repeated sentence opener.

    With use_models=True it also runs two local detector models (desklib and fakespot) and returns
    the probability the text is AI-written (0.5 or higher means likely AI). That needs the optional
    extra: pip install 'passiveranker-mcp[detect]' (large download on first use); without it the
    result carries models_error instead.
    """
    text = ai_check_mod.to_text(html)
    result: Dict[str, Any] = {"checklist": ai_check_mod.checklist(text)}
    if use_models:
        try:
            for name, fn in (("desklib", ai_check_mod.model_score), ("fakespot", ai_check_mod.fakespot_score)):
                scores = fn(text)
                result[name] = {"ai_probability": round(sum(scores) / len(scores), 3), "per_chunk": scores}
        except RuntimeError as exc:
            result["models_error"] = str(exc)
    return result


@mcp.tool()
def wordpress_test_connection(
    site_url: Optional[str] = None,
    username: Optional[str] = None,
    app_password: Optional[str] = None,
) -> Dict[str, Any]:
    """Check that a WordPress site accepts your Application Password. Nothing is written.

    Arguments fall back to the environment variables WP_SITE_URL, WP_USERNAME and WP_APP_PASSWORD.
    Create an Application Password in WordPress under Users, Profile. Private and local network
    addresses are refused.
    """
    secret = app_password or os.getenv("WP_APP_PASSWORD", "")
    try:
        publisher, secret = _wp_publisher(site_url, username, app_password)
        ok = publisher.test_connection()
        result: Dict[str, Any] = {"ok": ok, "site_url": publisher.site_url}
        if not ok:
            result["error"] = _error(ValueError(publisher.last_error or "connection failed"), secret)["error"]
        return result
    except Exception as exc:
        return _error(exc, secret)


@mcp.tool()
def wordpress_publish(
    title: str,
    html: str,
    meta_description: str = "",
    status: str = "draft",
    categories: Optional[List[str]] = None,
    tags: Optional[List[str]] = None,
    slug: Optional[str] = None,
    site_url: Optional[str] = None,
    username: Optional[str] = None,
    app_password: Optional[str] = None,
) -> Dict[str, Any]:
    """Publish an article to WordPress through its REST API. Saves a DRAFT unless you say otherwise.

    title: post title. html: article HTML; the first H1 is dropped (WordPress renders the title)
    and external images are copied into the media library. meta_description becomes the excerpt.
    status: draft (default), publish, pending or private.
    categories / tags: names, not IDs; existing ones are matched by name, missing ones are created
    when the account is allowed to.
    slug: optional URL slug.
    site_url / username / app_password: fall back to WP_SITE_URL, WP_USERNAME, WP_APP_PASSWORD.

    Returns ok, status, url and id of the new post, plus warnings (for example images skipped by the
    10 MB / 20 per publish limits). Prefer the WP_* environment variables over passing app_password.
    """
    secret = app_password or os.getenv("WP_APP_PASSWORD", "")
    if status not in WP_STATUSES:
        return {"ok": False, "error": f"status must be one of {', '.join(WP_STATUSES)}"}
    try:
        publisher, secret = _wp_publisher(site_url, username, app_password)
        if not publisher.test_connection():
            return _error(
                ValueError(f"WordPress connection failed ({publisher.last_error}): check site_url, username and Application Password."),
                secret,
            )
        warnings: List[str] = []
        post = WordPressPost(
            title=title,
            content=publisher.prepare_content_for_wordpress(html, title, warnings=warnings),
            status=status,
            excerpt=meta_description,
            slug=slug or "",
            meta_description=meta_description,
            categories=publisher.resolve_term_ids("categories", categories or []),
            tags=publisher.resolve_term_ids("tags", tags or []),
        )
        ok, url, data = publisher.publish_post(post)
        if not ok:
            return _error(ValueError((data or {}).get("error", "Publish failed")), secret)
        return {"ok": True, "status": status, "url": url, "id": (data or {}).get("id"), "warnings": warnings}
    except Exception as exc:
        return _error(exc, secret)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
