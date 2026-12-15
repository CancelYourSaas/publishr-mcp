"""
Write a scored, SEO-optimized article with one LLM call plus at most one optimize pass.

Works with any OpenAI-compatible endpoint (OpenAI, DeepSeek, ...). Ported from
PassiveRanker's ArticleWriter minus the SaaS-only parts (sitemap, media, DB).
"""

import html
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
from passiveranker_core.scoring.ai_check import humanize_targets, to_text
from passiveranker_core.scoring.quality import strip_ai_dashes
from passiveranker_core.scoring.seo_scorer import (
    analyze_seo,
    as_dict,
    count_links,
    fit_meta_length,
    fit_title_length,
    word_count,
)
from passiveranker_core.writer.link_check import verify_links
from passiveranker_core.writer.prompt import build_article_prompt, calculate_link_targets

# Below this score one optimize pass runs (the accept floor is 90, aim is 100)
SOFT_OPTIMIZE_BELOW = 90

SYSTEM_PROMPT = """You are a senior writer who has done the work you write about. You write accurate, specific
articles that help the reader decide or act, and that rank because they are the most useful page on the topic.
You never invent facts: no made-up statistics, studies, quotes, customers, case studies or claims about the
business beyond what you are told. Plain words, varied sentence length, no filler, no hype.
Never use em dashes (\u2014) or en dashes (\u2013).
Always return valid JSON with the requested structure."""

HUMANIZE_SYSTEM = """You are an editor who makes AI-sounding sentences read like a skilled human wrote them.
You change wording and rhythm, never facts, numbers, links or meaning. Return valid JSON only."""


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
    """Remove banned words and phrases (case-insensitive, whole words) left by the model."""
    if not text or not banned:
        return text
    out = text
    for phrase in banned:
        if phrase:
            # Whole words only: "cheap" must not eat the start of "cheaper" (left "is er than").
            out = re.sub(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", "", out, flags=re.IGNORECASE)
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
- Body MUST be at least {word_min} words (if short, expand thin sections with steps, hypothetical worked examples framed as such, trade-offs and answers to real questions; never filler, never invented statistics, studies or claims about the business)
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
Expand existing H2 sections with steps, hypothetical worked examples (framed as such), trade-offs and explanations.
Never add invented statistics, studies, quotes or claims about the business.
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


_BLOCK_OPEN = re.compile(r"<(?:h[1-6]|p|li|td|th|dt|dd|blockquote|figcaption)\b[^>]*>$", re.I)


def _text_index(content: str, text: str) -> int:
    """Where text sits in the HTML as a whole sentence or a whole element's text, never inside a tag
    (alt, href, shortcode) or mid-sentence. -1 when there is no such place."""
    start = 0
    while (i := content.find(text, start)) >= 0:
        j = i + len(text)
        start = i + 1
        if content.rfind("<", 0, i) > content.rfind(">", 0, i):
            continue  # inside a tag's attributes
        if "{" in content[content.rfind("}", 0, i) + 1:i]:
            continue  # inside an {image:...} shortcode
        before, after = content[i - 1:i], content[j:j + 1]
        block_open = before == ">" and bool(_BLOCK_OPEN.search(content, content.rfind("<", 0, i), i))
        if block_open and after == "<":
            return i  # the whole text of a block (heading, list item, paragraph); not link text
        sentence_start = block_open or (before.isspace() and content[:i].rstrip()[-1:] in (".", "!", "?"))
        ends = (lambda k: k >= len(content) or content[k] == "<" or content[k].isspace())
        # Either the text carries its own full stop, or the HTML supplies it right after.
        sentence_end = ends(j) if text[-1:] in (".", "!", "?") else (after in (".", "!", "?") and ends(j + 1))
        if sentence_start and sentence_end and text[:1].isupper():
            return i
    return -1


def humanize_pass(
    client, model: str, content: str, *, language: str = "en", max_sentences: int = 20, keyword: str = ""
) -> Dict:
    """
    Rewrite only the sentences the AI checklist flags, then splice them back into the HTML.

    Returns {"content", "rewritten": n, "reasons": [...]}. Sentences are swapped by exact text, so
    links, headings and image shortcodes elsewhere are untouched; a sentence that can't be found
    verbatim (it spans inline tags) is left as it was. Sentences holding the primary keyword are
    skipped, so keyword placement (title, H1, intro, an H2) can't get worse.
    """
    if not str(language or "en").lower().startswith("en"):
        # ponytail: the tell lists and patterns are English; other languages skip the pass.
        return {"content": content, "rewritten": 0, "reasons": []}
    targets = humanize_targets(to_text(content), max_sentences=max_sentences * 2)
    candidates = []
    for t in targets["sentences"]:
        if keyword and keyword.lower() in t["text"].lower():
            continue
        # to_text ends headings and list items with ".", which the HTML doesn't have.
        for form in (t["text"], t["text"].rstrip(".")):
            if form and _text_index(content, form) >= 0:
                candidates.append({**t, "text": form})
                break
    candidates = candidates[:max_sentences]
    if not targets["needed"] or not candidates:
        return {"content": content, "rewritten": 0, "reasons": targets["reasons"]}
    listing = "\n".join(
        f'{i}. "{t["text"]}"  (problem: {", ".join(t["flags"])})' for i, t in enumerate(candidates, 1)
    )
    prompt = f"""These sentences from an article read as AI-written. Rewrite each one so it sounds like a
knowledgeable person wrote it. Keep the language ({language}), facts, numbers and meaning. Fix the named problem:
- tell word or phrase: use a plain, specific word instead, or cut it
- list of three for rhythm: keep only the items that matter, or split into two sentences
- "not X but Y": state the point directly
- "Let's ..." and other filler: cut it, start with the substance
- headings (short sentences without a verb) stay headings: make them specific and plain
Keep roughly the same length. No em or en dashes.

{listing}

Return JSON: {{"rewrites": [{{"n": 1, "text": "rewritten sentence"}}, ...]}}"""
    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": HUMANIZE_SYSTEM}, {"role": "user", "content": prompt}],
        temperature=0.6,
        max_tokens=3000,
        response_format={"type": "json_object"},
    )
    data = _loads(response.choices[0].message.content or "")
    out, done = content, 0
    for item in data.get("rewrites") or []:
        try:
            n = int(item.get("n"))
            original = candidates[n - 1]["text"] if n >= 1 else None
        except (AttributeError, TypeError, ValueError, IndexError):
            continue
        new = html.escape(strip_ai_dashes(str(item.get("text") or "").strip()), quote=False)
        i = _text_index(out, original) if original else -1
        if i < 0 or not new or new == original or len(new.split()) < 2:
            continue
        j = i + len(original)
        if out[j:j + 1] in (".", "!", "?") or (original[-1:] not in (".", "!", "?") and out[j:j + 1] == "<"):
            new = new.rstrip(".!?")  # the HTML already ends the sentence, or it's a heading
        out = out[:i] + new + out[j:]
        done += 1
    return {"content": out, "rewritten": done, "reasons": targets["reasons"]}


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
    research: Optional[Dict] = None,
    site_url: Optional[str] = None,
    check_links: bool = True,
    humanize: bool = True,
) -> Dict:
    """
    Write one article with an OpenAI-compatible LLM and score it.

    keyword may be comma-separated: the first is primary, the rest are secondary.
    api_key / base_url / model fall back to PUBLISHR_LLM_API_KEY,
    PUBLISHR_LLM_BASE_URL and PUBLISHR_LLM_MODEL (the older PASSIVERANKER_LLM_* names
    still work; default model:
    deepseek-chat for a DeepSeek base_url, else gpt-4o). A writing_style
    "bad_words" list is scrubbed from the output. research (writer.research.build_research) grounds the
    article in live search results. After the SEO pass, flagged AI-sounding sentences get one rewrite
    (humanize) and dead outbound links are removed (check_links).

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
        research=research,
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

    humanized = 0
    if humanize:
        try:
            h = humanize_pass(client, model, content, language=language, keyword=primary_keyword)
            if h["rewritten"]:
                after = analyze_seo(title=title, content=h["content"], meta_description=meta, **score_kwargs)
                # Rewording must not cost SEO points (e.g. by dropping the keyword from a heading).
                if after.overall_score >= breakdown.overall_score:
                    content, breakdown, humanized = h["content"], after, h["rewritten"]
        except Exception as exc:
            warnings.append(f"Humanize pass failed: {exc}")

    if check_links:
        try:
            content, sources, dead = verify_links(content, sources, site_url=site_url)
            if dead:
                warnings.append(f"Removed {len(dead)} dead link(s): {', '.join(dead)}")
                breakdown = analyze_seo(title=title, content=content, meta_description=meta, **score_kwargs)
        except Exception as exc:
            warnings.append(f"Link check failed: {exc}")

    ai = humanize_targets(to_text(content))["report"]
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
        "ai_check": ai,
        "humanized_sentences": humanized,
        "warnings": warnings,
    }
