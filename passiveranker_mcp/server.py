"""Publishr MCP server (stdio): write, score and publish SEO articles."""

import os
import re
from importlib.metadata import version
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from passiveranker_core.publishers import dispatch
from passiveranker_core.publishers.wordpress.rest_api_publisher import (
    WordPressCredentials,
    WordPressPost,
    WordPressPublisher,
)
from passiveranker_core.scoring import ai_check as ai_check_mod
from passiveranker_core.scoring.citation_module import should_include_faq
from passiveranker_core.scoring.seo_scorer import analyze_seo, as_dict, keyword_occurrence_count
from passiveranker_core.writer import writer
from passiveranker_core.writer.research import build_research
from passiveranker_core.writer.prompt import build_article_prompt

mcp = FastMCP("publishr")
mcp._mcp_server.version = version("passiveranker-mcp")  # FastMCP has no version argument


WP_STATUSES = ("draft", "publish", "pending", "private")
STATUSES = ("draft", "publish")

# platform: (url env var, secret env var, target id env var, meta key for the target id, required parts)
CREDS = {
    "ghost": ("GHOST_ADMIN_URL", "GHOST_ADMIN_API_KEY", None, None, ("url", "secret")),
    "notion": (None, "NOTION_TOKEN", "NOTION_DATABASE_ID", "database_id", ("secret", "target")),
    "shopify": ("SHOPIFY_STORE_DOMAIN", "SHOPIFY_ACCESS_TOKEN", "SHOPIFY_BLOG_ID", "blog_id", ("url", "secret")),
    "hubspot": (None, "HUBSPOT_ACCESS_TOKEN", "HUBSPOT_CONTENT_GROUP_ID", "content_group_id", ("secret",)),
    "webhook": ("PUBLISH_WEBHOOK_URL", "PUBLISH_WEBHOOK_SECRET", None, None, ("url",)),
}
# Platforms whose publish has no draft state, with what happens instead.
NO_DRAFT = {
    "notion": "Notion has no draft state: the page was created in the database.",
    "webhook": "The status was sent in the payload: your endpoint decides whether it is a draft.",
}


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


def _integration(platform: str, site_url: Optional[str], secret: Optional[str], target_id: Optional[str]):
    """Credentials for a non-WordPress platform: all from args, or all from env vars, never mixed."""
    url_env, secret_env, target_env, meta_key, required = CREDS[platform]
    if any((site_url, secret, target_id)):
        url, key, target = site_url, secret, target_id
    else:
        url, key, target = (os.getenv(env or "", "") for env in (url_env, secret_env, target_env))
    given = {"url": url, "secret": key, "target": target}
    if any(not given[part] for part in required):
        envs = ", ".join(env for env in (url_env, secret_env, target_env) if env)
        raise ValueError(
            f"{platform} credentials missing or incomplete: pass site_url, secret and target_id as needed "
            f"(arguments and environment variables are not mixed), or set {envs}."
        )
    meta = {meta_key: target} if meta_key and target else {}
    return {"url": url, "api_key": key, "meta": meta}, key or ""


def _error(exc: Exception, secret: str = "") -> Dict[str, Any]:
    """Error result that never echoes the secret back."""
    message = str(exc)
    secret = (secret or "").strip()
    if len(secret) >= 4:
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
    the listed issues, run ai_check and rewrite AI tells, then optionally publish_article.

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
        "3. Only if the user asked to publish, call publish_article (it saves a draft by default).\n\n"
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

    Needs PUBLISHR_LLM_API_KEY in the server environment, plus PUBLISHR_LLM_BASE_URL for
    non-OpenAI providers (e.g. https://api.deepseek.com) and optionally PUBLISHR_LLM_MODEL.
    Without a key this returns an error: use article_brief instead and write the article yourself.

    With PUBLISHR_DATAFORSEO_LOGIN and PUBLISHR_DATAFORSEO_PASSWORD set, the article is grounded in
    live Google results (top pages, their sections, "People also ask"); about $0.002 per article.

    Returns title, slug, meta_description, content (HTML), seo_score, seo (score breakdown with
    issues), faq, sources, related_keywords, ai_check and warnings. Arguments are the same as article_brief.
    """
    research, research_warning = None, None
    dfs_login, dfs_password = os.getenv("PUBLISHR_DATAFORSEO_LOGIN"), os.getenv("PUBLISHR_DATAFORSEO_PASSWORD")
    if dfs_login and dfs_password:
        try:
            research = build_research(keyword.split(",")[0].strip(), login=dfs_login, password=dfs_password,
                                      language_code=language)
        except Exception as exc:  # research is optional: write from memory and say so
            research_warning = f"Research skipped: {exc}"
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
            research=research,
        )
    except Exception as exc:
        return _error(exc, writer._llm_env("API_KEY") or "")  # the key actually used, new or legacy name
    if research_warning:
        result["warnings"] = [research_warning] + list(result.get("warnings") or [])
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
    extra: setting PUBLISHR_DETECT=1 in the server environment (large download on first start); without it the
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


def _wp_test(site_url: Optional[str], username: Optional[str], app_password: Optional[str]) -> Dict[str, Any]:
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
def wordpress_test_connection(
    site_url: Optional[str] = None,
    username: Optional[str] = None,
    app_password: Optional[str] = None,
) -> Dict[str, Any]:
    """Check that a WordPress site accepts your Application Password. Nothing is written.

    Alias of test_connection(platform="wordpress").
    Arguments fall back to the environment variables WP_SITE_URL, WP_USERNAME and WP_APP_PASSWORD.
    Create an Application Password in WordPress under Users, Profile. Private and local network
    addresses are refused.
    """
    return _wp_test(site_url, username, app_password)


def _wp_publish(
    title: str,
    html: str,
    meta_description: str,
    status: str,
    categories: Optional[List[str]],
    tags: Optional[List[str]],
    slug: Optional[str],
    site_url: Optional[str],
    username: Optional[str],
    app_password: Optional[str],
) -> Dict[str, Any]:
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

    Alias of publish_article(platform="wordpress").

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
    return _wp_publish(title, html, meta_description, status, categories, tags, slug, site_url, username, app_password)


@mcp.tool()
def publish_article(
    platform: str,
    title: str,
    html: str,
    meta_description: str = "",
    status: str = "draft",
    slug: Optional[str] = None,
    tags: Optional[List[str]] = None,
    categories: Optional[List[str]] = None,
    featured_image_url: Optional[str] = None,
    site_url: Optional[str] = None,
    username: Optional[str] = None,
    secret: Optional[str] = None,
    target_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Publish an article to a blog platform. Saves a DRAFT unless you say otherwise.

    platform: wordpress, ghost, notion, shopify, hubspot or webhook. The webhook platform also
    accepts webflow, framer, wix, squarespace, nextjs and customcms (same endpoint, nextjs and
    customcms get the custom CMS payload).
    title, html: the article. meta_description becomes the excerpt. slug, tags and categories are optional
    (WordPress takes names for categories and tags; Ghost and Shopify use tags; categories reach WordPress and webhooks).
    featured_image_url: optional public image (Ghost, Notion, Shopify, HubSpot, webhook).
    status: draft (default) or publish. WordPress also accepts pending and private.
    Draft support: WordPress, Ghost, Shopify and HubSpot save real drafts. Notion has no draft state
    (a page is created in the database). A webhook receives the status and decides.

    Credentials come from arguments or environment variables, never mixed (if you pass any, no variable is read).
    site_url / secret / target_id (username is WordPress only; its secret is the Application Password):
    wordpress: WP_SITE_URL, WP_USERNAME, WP_APP_PASSWORD.
    ghost: GHOST_ADMIN_URL, GHOST_ADMIN_API_KEY (id:secret).
    notion: NOTION_TOKEN, NOTION_DATABASE_ID (target_id).
    shopify: SHOPIFY_STORE_DOMAIN, SHOPIFY_ACCESS_TOKEN, SHOPIFY_BLOG_ID (optional target_id).
    hubspot: HUBSPOT_ACCESS_TOKEN, HUBSPOT_CONTENT_GROUP_ID (optional target_id).
    webhook: PUBLISH_WEBHOOK_URL, PUBLISH_WEBHOOK_SECRET (optional, sent as a Bearer and X-API-Key header).
    Prefer environment variables: tool arguments land in the conversation transcript.

    Returns ok, platform, status, url and id, plus a note when the platform has no draft state.
    """
    platform = platform.strip().lower()
    if platform == "wordpress":
        return {"platform": platform, **_wp_publish(title, html, meta_description, status, categories, tags, slug, site_url, username, secret)}
    key = "webhook" if platform in dispatch.WEBHOOK_PLATFORM_SLUGS else platform
    if key not in CREDS:
        return {"ok": False, "error": f"platform must be one of wordpress, {', '.join(CREDS)}"}
    if status not in STATUSES:
        return {"ok": False, "error": f"status must be one of {', '.join(STATUSES)} for {platform}"}
    try:
        integration, secret = _integration(key, site_url, secret, target_id)
        article = {
            "title": title,
            "content": html,
            "meta_description": meta_description,
            "slug": slug or "",
            "tags": tags or [],
            "categories": categories or [],
            "featured_image_url": featured_image_url or "",
        }
        published = dispatch.publish(platform, article, integration, status)
    except Exception as exc:
        return _error(exc, secret or "")
    result = {"ok": True, "platform": platform, "status": status, "url": published["url"], "id": published["post_id"]}
    if key in NO_DRAFT:
        result["note"] = NO_DRAFT[key]
    if published.get("warnings"):
        result["warnings"] = published["warnings"]
    return result


@mcp.tool()
def test_connection(
    platform: str,
    site_url: Optional[str] = None,
    username: Optional[str] = None,
    secret: Optional[str] = None,
    target_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Check that your credentials for a platform work, without publishing anything.

    platform and credentials: same as publish_article (arguments or environment variables).
    The webhook platform cannot be probed without posting, so it only checks that the URL is a public http(s) address.
    """
    platform = platform.strip().lower()
    if platform == "wordpress":
        return {"platform": platform, **_wp_test(site_url, username, secret)}
    key = "webhook" if platform in dispatch.WEBHOOK_PLATFORM_SLUGS else platform
    if key not in CREDS:
        return {"ok": False, "error": f"platform must be one of wordpress, {', '.join(CREDS)}"}
    try:
        integration, secret = _integration(key, site_url, secret, target_id)
        ok, error = dispatch.check(platform, integration)
    except Exception as exc:
        return _error(exc, secret or "")
    return {"ok": True, "platform": platform} if ok else {**_error(ValueError(error), secret), "platform": platform}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
