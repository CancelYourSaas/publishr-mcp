"""
Write a scored, SEO-optimized article with one LLM call plus at most one optimize pass.

Works with any OpenAI-compatible endpoint (OpenAI, DeepSeek, ...). Ported from
PassiveRanker's ArticleWriter minus the SaaS-only parts (sitemap, media, DB).
"""

import json
import os
import re
from typing import Dict, List, Optional

import openai

from passiveranker_core.scoring.citation_module import (
    normalize_faq_list,
    normalize_sources_list,
    should_include_faq,
    strip_fingerprint_attrs,
)
from passiveranker_core.scoring.quality import strip_ai_dashes
from passiveranker_core.scoring.seo_scorer import (
    analyze_seo,
    as_dict,
    count_links,
    fit_meta_length,
    fit_title_length,
    word_count,
)
from passiveranker_core.writer.prompt import build_article_prompt, calculate_link_targets

# Below this score one optimize pass runs (the accept floor is 90, aim is 100)
SOFT_OPTIMIZE_BELOW = 90

SYSTEM_PROMPT = """You are an expert SEO content writer who writes like a skilled human journalist.
Create comprehensive, engaging, SEO-optimized articles that rank well and read naturally.
Never use em dashes (\u2014) or en dashes (\u2013). Use commas, periods, colons, or regular hyphens (-) instead.
Avoid AI tells: no "In today's digital landscape", "delve", "landscape", "moreover", "furthermore", "it's important to note", "in conclusion".
Vary sentence length. Be concrete. Prefer specific examples over vague claims.
Always return valid JSON with the requested structure."""


def _llm_env(name: str) -> Optional[str]:
    return os.getenv(f"PUBLISHR_LLM_{name}") or os.getenv(f"PASSIVERANKER_LLM_{name}")


def _normalize_title(title: str) -> str:
    """Normalize a generated title: drop date suffixes, unicode dashes and trailing separators."""
    normalized = str(title or "").replace("\u00a0", " ").strip()
    if not normalized:
        return ""
    normalized = re.sub(r"\s*\(\d{4}-\d{2}-\d{2}\)\s*$", "", normalized)
    normalized = re.sub("\\s*[\u2013\u2014]\\s*", " - ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return re.sub(r"\s*[-:|]+\s*$", "", normalized).strip()


def _slugify(title: str) -> str:
    slug = title.lower()
    slug = re.sub(r"[^a-z0-9\s-]", "", slug)
    slug = re.sub(r"\s+", "-", slug)
    slug = re.sub(r"-+", "-", slug)
    return slug.strip("-")


def _scrub_banned_phrases(text: str, banned: List[str]) -> str:
    """Remove exact banned phrases (case-insensitive) left by the model."""
    if not text or not banned:
        return text
    out = text
    for phrase in banned:
        if phrase:
            out = re.sub(re.escape(phrase), "", out, flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", out)


def _loads(raw: str) -> Dict:
    """Parse the model's JSON, falling back to a fenced ```json block."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"```json\n(.*?)\n```", raw, re.DOTALL)
        if not match:
            raise ValueError("Could not parse JSON response from AI")
        return json.loads(match.group(1))


def optimize_seo_pass(
    client,
    model: str,
    *,
    title: str,
    content: str,
    meta_description: str,
    keyword: str,
    issues: List[str],
    factor_scores: Optional[Dict[str, int]] = None,
    word_min: int = 1200,
    word_max: int = 1800,
) -> Dict[str, str]:
    """One surgical SEO fix pass guided by seo_scorer issues. At most two LLM calls (fix, then expand if thin)."""
    issue_lines = "\n".join(f"- {item}" for item in (issues or [])[:8]) or "- Raise overall on-page SEO to 100"
    weak = []
    for name, score in (factor_scores or {}).items():
        if isinstance(score, (int, float)) and score < 100:
            weak.append(f"- {name}: {int(score)}/100")
    weak_block = "\n".join(weak[:10]) or "- (see issues above)"

    prompt = f"""Improve this HTML article for classic SEO and AI answer engines. Aim for 100/100 on our checklist (90+ is the accept floor).
Primary keyword: "{keyword}"
HARD requirements:
- Title MUST be {30}-{60} characters (count them), keyword at the start
- Meta MUST be {120}-{160} characters with the keyword
- Body MUST be at least {word_min} words (expand thin sections with concrete examples if short; current draft may be under)
- Keep keyword density roughly 0.5-1.2%
- Prefer a direct answer in the opening, at least one scannable list, and question-style H2s when flagged

Fix ONLY what the scanner flagged. Keep the same meaning, structure, and existing <img> tags / {{image:...}} shortcodes.
Do not invent new stock image URLs. Do not use em dashes or en dashes.

Scanner issues:
{issue_lines}

Weak factors:
{weak_block}

Current title:
{title}

Current meta_description:
{meta_description}

Current HTML content:
{content}

Return ONLY valid JSON:
{{
  "title": "improved title with keyword at start, 45-60 chars exact",
  "meta_description": "improved meta with keyword, 120-160 chars",
  "content": "full improved HTML body with >= {word_min} words"
}}
"""
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are an SEO editor. Apply precise fixes from a scorer checklist. "
                    "Never use em dashes (\u2014) or en dashes (\u2013). Return valid JSON only."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        temperature=0.3,
        max_tokens=8000,
        response_format={"type": "json_object"},
    )
    try:
        data = _loads(response.choices[0].message.content or "")
    except ValueError:
        raise ValueError("SEO optimize pass returned invalid JSON")

    out_title = strip_ai_dashes(str(data.get("title") or title).strip())
    out_meta = strip_ai_dashes(str(data.get("meta_description") or meta_description).strip())
    out_content = strip_ai_dashes(str(data.get("content") or content).strip())
    if not out_content:
        raise ValueError("SEO optimize pass returned empty content")

    out_title = fit_title_length(out_title, keyword)
    out_meta = fit_meta_length(out_meta, keyword)

    # If still thin, one expand-only follow-up (same optimize budget)
    if word_count(out_content) < word_min:
        expand_prompt = f"""The article is only {word_count(out_content)} words; it MUST reach at least {word_min} words.
Expand existing H2 sections with concrete examples, steps, and explanations.
Keep the same title, meta, keyword "{keyword}", links, and image shortcodes/tags.
Do not use em/en dashes. Return JSON: {{"title","meta_description","content"}}
Title: {out_title}
Meta: {out_meta}
HTML:
{out_content}
"""
        expand = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "Expand SEO article body to the required word count. Return valid JSON only.",
                },
                {"role": "user", "content": expand_prompt},
            ],
            temperature=0.4,
            max_tokens=10000,
            response_format={"type": "json_object"},
        )
        try:
            data2 = _loads(expand.choices[0].message.content or "")
        except ValueError:
            data2 = {}
        if data2.get("content"):
            out_content = strip_ai_dashes(str(data2["content"]).strip()) or out_content
            if data2.get("title"):
                out_title = fit_title_length(strip_ai_dashes(str(data2["title"]).strip()), keyword)
            if data2.get("meta_description"):
                out_meta = fit_meta_length(strip_ai_dashes(str(data2["meta_description"]).strip()), keyword)

    return {"title": out_title, "meta_description": out_meta, "content": out_content}


def write_article(
    keyword: str,
    secondary_keywords: Optional[List[str]] = None,
    language: str = "en",
    length_min: int = 1200,
    length_max: int = 1800,
    business_context: Optional[str] = None,
    writing_style: Optional[Dict] = None,
    internal_links: Optional[List[Dict]] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict:
    """
    Write one article with an OpenAI-compatible LLM and score it.

    keyword may be comma-separated: the first is primary, the rest are secondary.
    api_key / base_url / model fall back to PUBLISHR_LLM_API_KEY,
    PUBLISHR_LLM_BASE_URL and PUBLISHR_LLM_MODEL (the older PASSIVERANKER_LLM_* names
    still work; default model:
    deepseek-chat for a DeepSeek base_url, else gpt-4o). A writing_style
    "bad_words" list is scrubbed from the output.

    Returns title, slug, meta_description, content (HTML), seo_score, seo (full
    score breakdown), faq, sources, related_keywords and warnings.
    """
    api_key = api_key or _llm_env("API_KEY")
    base_url = base_url or _llm_env("BASE_URL") or None
    if not api_key:
        raise ValueError(
            "No LLM API key configured. Set the PUBLISHR_LLM_API_KEY environment variable (and PUBLISHR_LLM_BASE_URL "
            "for non-OpenAI providers such as https://api.deepseek.com)."
        )
    model = model or _llm_env("MODEL") or (
        "deepseek-chat" if base_url and "deepseek" in base_url.lower() else "gpt-4o"
    )
    client = openai.OpenAI(api_key=api_key, base_url=base_url)

    keywords = [k.strip() for k in keyword.split(",") if k.strip()]
    if not keywords:
        raise ValueError("keyword is required")
    primary_keyword = keywords[0]
    secondary = list(secondary_keywords or []) + keywords[1:]

    include_faq = should_include_faq("auto", primary_keyword)
    link_targets = calculate_link_targets((length_min + length_max) // 2)
    prompt = build_article_prompt(
        primary_keyword,
        secondary_keywords=secondary,
        language=language,
        length_min=length_min,
        length_max=length_max,
        business_context=business_context,
        internal_links=internal_links,
        link_targets=link_targets,
        writing_style=writing_style,
        include_faq=include_faq,
        include_sources=True,
    )

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        temperature=0.7,
        max_tokens=10000,
        response_format={"type": "json_object"},
    )
    if response.choices[0].finish_reason == "length":
        raise ValueError(
            "AI response was truncated - article content exceeded max token limit. Try reducing length_max."
        )
    data = _loads(response.choices[0].message.content)

    title = strip_ai_dashes(_normalize_title(data.get("title", "")))
    meta = strip_ai_dashes(data.get("meta_description", ""))
    content = strip_fingerprint_attrs(strip_ai_dashes(data.get("content", "")))
    faq = normalize_faq_list(data.get("faq")) if include_faq else []
    sources = normalize_sources_list(data.get("sources"))

    banned = [str(b).strip() for b in ((writing_style or {}).get("bad_words") or []) if str(b).strip()]
    if banned:
        title = _scrub_banned_phrases(title, banned)
        meta = _scrub_banned_phrases(meta, banned)
        content = _scrub_banned_phrases(content, banned)

    title = fit_title_length(title, primary_keyword)
    meta = fit_meta_length(meta, primary_keyword)

    # No images are generated here, so they are not scored; link bands only apply when links exist.
    internal_n, _ = count_links(content)
    score_kwargs = dict(
        keyword=primary_keyword,
        word_min=length_min,
        word_max=length_max,
        require_internal_links=internal_n > 0,
        require_external_links=link_targets["external_target"] > 0,
        require_images=False,
        expect_faq=include_faq,
    )
    breakdown = analyze_seo(title=title, content=content, meta_description=meta, **score_kwargs)
    warnings: List[str] = []

    if breakdown.overall_score < SOFT_OPTIMIZE_BELOW:
        try:
            optimized = optimize_seo_pass(
                client,
                model,
                title=title,
                content=content,
                meta_description=meta,
                keyword=primary_keyword,
                issues=list(breakdown.issues),
                factor_scores=dict(breakdown.factor_scores),
                word_min=length_min,
                word_max=length_max,
            )
            after = analyze_seo(
                title=optimized["title"],
                content=optimized["content"],
                meta_description=optimized["meta_description"],
                **score_kwargs,
            )
            # Keep the better draft (optimize can occasionally regress)
            if after.overall_score >= breakdown.overall_score:
                title, meta, content = optimized["title"], optimized["meta_description"], optimized["content"]
                breakdown = after
        except Exception as exc:
            # The pre-optimize draft is still a valid result; report why it was not improved.
            warnings.append(f"SEO optimize pass failed: {exc}")

    return {
        "title": title,
        "slug": _slugify(title),
        "meta_description": meta,
        "content": content,
        "seo_score": breakdown.overall_score,
        "seo": as_dict(breakdown),
        "faq": faq,
        "sources": sources,
        "related_keywords": data.get("related_keywords", []),
        "warnings": warnings,
    }
