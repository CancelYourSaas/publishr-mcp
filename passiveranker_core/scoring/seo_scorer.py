"""
Canonical SEO scorer for PassiveRanker articles.

Single source of truth for on-page quality checks. Fast (pure regex / string ops).

This is an **on-page hygiene + CTR + AI-answer extractability checklist**, not a claim
that every factor is a Google ranking signal. Grounded in:

- Google Search Central - Creating helpful, people-first content
  (https://developers.google.com/search/docs/fundamentals/creating-helpful-content)
  Explicitly: do NOT write to a preferred word count; Google has none.
- Google - title links & meta snippets (descriptive titles; meta is CTR, often rewritten)
- Ahrefs on-page SEO - keyword in title/H1/intro; one H1; heading structure;
  internal links; descriptive image alt text; useful outbound citations
- AI answer / overview surfaces - clear early answer, lists, question headings, citations

What we score (and why):

| Factor | Why it is here |
|--------|----------------|
| Keyword placement (title/H1/intro/H2) | Relevance fundamentals (Ahrefs + Google topic clarity) |
| Title quality | SERP title link / CTR; keyword near start |
| Headings (1× H1, structured H2/H3) | Crawlability + UX; Google: clear main heading |
| Internal links | Discovery + authority distribution (strong on-page signal) |
| External citations | Trust / sourcing (E-E-A-T-adjacent; AI engines cite sources) |
| Meta description | CTR pitch (not a ranking factor; length for display) |
| Image alt text | Accessibility + how Google understands images |
| Images | On-page media; easy fix when missing; helps multimodal / rich results |
| AI extractability | Lists + question H2s + early answer shape for AI Overviews |
| Keyword density | **Anti-stuffing + presence only** - density is NOT a ranking factor |
| Word count band | Product depth floor vs thin content - NOT a Google preferred length |
| Readability | UX / engagement hygiene, lightly weighted |

Accept floor for publish: typically **≥90** (settings like short word caps or images-off
can keep a draft under 100; issues must explain why). Aim for 100 when settings allow.

Rules of thumb (product targets):
- Keyword appears naturally in title, H1, first ~100 words, ≥1 H2
- Density soft band ~0.3-1.5% (punish stuffing >2%; do not chase a magic %)
- Title ~30-60 chars with keyword; meta ~120-160 chars
- Exactly 1 H1; several H2s; some H3s
- Internal links ~3-5 per 1000 words; a few authoritative external links
- Descriptive alts on images; word count within campaign band (thin-content floor)
- At least one scannable list; 1+ question-style H2 when natural
"""

from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional


# --- Rule constants (canonical) ---
# Density: soft natural band + anti-stuff ceiling (NOT a Google ranking target)
KEYWORD_DENSITY_MIN = 0.3
KEYWORD_DENSITY_OPTIMAL_MAX = 1.5
KEYWORD_DENSITY_SOFT_MAX = 2.0

TITLE_LEN_MIN = 30
TITLE_LEN_MAX = 60
META_LEN_MIN = 120
META_LEN_MAX = 160

DEFAULT_WORD_MIN = 1200
DEFAULT_WORD_MAX = 1800

IMAGES_PER_1000_MIN = 1
IMAGES_PER_1000_MAX = 4
# Ahrefs-style: ~3-5 internal links per 1000 words
INTERNAL_PER_1000_MIN = 3
INTERNAL_PER_1000_MAX = 5
EXTERNAL_PER_1000_MIN = 1
EXTERNAL_PER_1000_MAX = 5


@dataclass
class SEOScoreBreakdown:
    word_count: int
    keyword_density: float
    title_optimization: int
    meta_description_score: int
    heading_structure_score: int
    keyword_placement_score: int
    internal_links_count: int
    external_links_count: int
    image_count: int
    image_alt_tags_score: int
    readability_score: int
    overall_score: int
    factor_scores: Dict[str, int]
    issues: List[str]


def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", text or "")


def word_count(text: str) -> int:
    return len(re.findall(r"\b\w+\b", strip_html(text)))


def keyword_occurrence_count(text: str, keyword: str) -> int:
    if not keyword:
        return 0
    return len(re.findall(re.escape(keyword.lower()), (text or "").lower()))


def keyword_density(text: str, keyword: str) -> float:
    wc = word_count(text)
    if wc <= 0 or not keyword:
        return 0.0
    return (keyword_occurrence_count(text, keyword) / wc) * 100


def count_images(content: str) -> int:
    imgs = len(re.findall(r"<img\b", content or "", re.I))
    shortcodes = len(re.findall(r"\{image:[^}]+\}", content or ""))
    return imgs + shortcodes


def _host_from_url(url: str) -> str:
    try:
        from urllib.parse import urlparse

        host = (urlparse(url if "://" in url else f"https://{url}").hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def count_links(content: str, site_url: Optional[str] = None) -> tuple[int, int]:
    tags = re.findall(r"<a[^>]*href=[\"'][^\"']+[\"'][^>]*>", content or "", re.I)
    site_host = _host_from_url(site_url or "")
    internal = 0
    external = 0
    for tag in tags:
        lower = tag.lower()
        href_m = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
        href = href_m.group(1) if href_m else ""
        if 'class="internal-link"' in lower or "class='internal-link'" in lower:
            internal += 1
        elif href.startswith("/") or href.startswith("#") or href.startswith("?"):
            internal += 1
        elif re.search(r"^https?://", href, re.I):
            link_host = _host_from_url(href)
            if site_host and (link_host == site_host or link_host.endswith("." + site_host)):
                internal += 1
            else:
                external += 1
        else:
            internal += 1
    return internal, external


def _score_density(density: float) -> int:
    """Presence + anti-stuffing. Exact % is not a ranking factor."""
    if KEYWORD_DENSITY_MIN <= density <= KEYWORD_DENSITY_OPTIMAL_MAX:
        return 100
    if 0.1 <= density < KEYWORD_DENSITY_MIN:
        return int(70 + (density - 0.1) / (KEYWORD_DENSITY_MIN - 0.1) * 30)
    if KEYWORD_DENSITY_OPTIMAL_MAX < density <= KEYWORD_DENSITY_SOFT_MAX:
        return int(100 - (density - KEYWORD_DENSITY_OPTIMAL_MAX) / 0.5 * 40)
    if density > KEYWORD_DENSITY_SOFT_MAX:
        # Stuffing - hard penalty
        return max(0, int(60 - (density - KEYWORD_DENSITY_SOFT_MAX) * 30))
    # Near-zero presence
    return 35


def _score_word_count(wc: int, word_min: int, word_max: int) -> int:
    """Thin-content floor only. Google has no preferred word count."""
    if word_min <= wc <= word_max:
        return 100
    if wc < word_min:
        if wc < word_min * 0.5:
            return max(0, int((wc / (word_min * 0.5)) * 40))
        return int(40 + ((wc - word_min * 0.5) / (word_min * 0.5)) * 60)
    over = wc - word_max
    return max(70, 100 - int(over / 300) * 5)


def _score_title(title: str, keyword: str) -> int:
    """Descriptive title with topic near the front (SERP title-link / CTR)."""
    score = 0
    t = title or ""
    k = (keyword or "").lower()
    if k and k in t.lower():
        score += 50
        if t.lower().startswith(k) or t.lower().startswith(k.split()[0] if k else ""):
            score += 20
        elif t.lower().find(k) <= max(0, len(t) // 3):
            score += 10
    length = len(t)
    if TITLE_LEN_MIN <= length <= TITLE_LEN_MAX:
        score += 30
    elif 20 <= length < TITLE_LEN_MIN or TITLE_LEN_MAX < length <= 70:
        score += 20
    else:
        score += 5
    return min(100, score)


def _score_meta(meta: str, keyword: str) -> int:
    """CTR snippet hygiene - not a ranking factor (Google may rewrite)."""
    score = 0
    m = meta or ""
    if not m.strip():
        return 20
    if keyword and keyword.lower() in m.lower():
        score += 40
    length = len(m)
    if META_LEN_MIN <= length <= META_LEN_MAX:
        score += 60
    elif 70 <= length < META_LEN_MIN or META_LEN_MAX < length <= 180:
        score += 40
    else:
        score += 15
    return min(100, score)


def _score_headings(content: str) -> int:
    """One clear H1 + hierarchical H2/H3 (Google + Ahrefs)."""
    h1 = len(re.findall(r"<h1\b", content or "", re.I))
    h2 = len(re.findall(r"<h2\b", content or "", re.I))
    h3 = len(re.findall(r"<h3\b", content or "", re.I))
    score = 0
    if h1 == 1:
        score += 40
    elif h1 == 0:
        score += 0
    else:
        score += 15  # multiple H1s confuse main-title detection
    if h2 >= 3:
        score += 35
    elif h2 >= 2:
        score += 28
    elif h2 == 1:
        score += 12
    if h3 >= 1:
        score += 25
    else:
        score += 10
    return min(100, score)


def _score_keyword_placement(content: str, title: str, keyword: str) -> int:
    """
    Relevance fundamentals: topic in title, H1, intro, and at least one H2.
    (Ahrefs on-page checklist; Google topic clarity - not density chasing.)
    """
    if not keyword:
        return 50
    score = 0
    k = keyword.lower()
    if k in (title or "").lower():
        score += 20
    h1_texts = re.findall(r"<h1[^>]*>(.*?)</h1>", content or "", re.I | re.S)
    if any(k in strip_html(h).lower() for h in h1_texts):
        score += 25
    plain = strip_html(content)
    words = re.findall(r"\b\w+\b", plain)
    intro = " ".join(words[:100]).lower()
    if k in intro:
        score += 30
    h2_texts = re.findall(r"<h2[^>]*>(.*?)</h2>", content or "", re.I | re.S)
    if any(k in strip_html(h).lower() for h in h2_texts):
        score += 25
    return min(100, score)


def _score_images(image_count: int, wc: int) -> int:
    """On-page media. Zero images is an easy fix and is scored honestly."""
    if image_count == 0:
        return 25
    if wc <= 0:
        return 50
    per_1000 = image_count / (wc / 1000)
    if IMAGES_PER_1000_MIN <= per_1000 <= IMAGES_PER_1000_MAX:
        return 100
    if 0.5 <= per_1000 < IMAGES_PER_1000_MIN:
        return 75
    if IMAGES_PER_1000_MAX < per_1000 <= 6:
        return 65
    return 50


def _score_ai_extractability(
    content: str,
    title: str,
    keyword: str,
    *,
    expect_faq: bool = False,
) -> int:
    """
    Light checklist for AI Overviews / answer engines: early topic clarity,
    scannable lists, question-shaped headings, sources, optional FAQ.
    """
    from passiveranker_core.scoring.citation_module import score_citation_extractability

    score, _issues = score_citation_extractability(
        content, title, keyword, expect_faq=expect_faq
    )
    return score


def _score_link_band(count: int, wc: int, lo: float, hi: float) -> int:
    """
    Link counts scale with length but are capped to practical blog ranges.
    (Ahrefs: a handful of useful internal links - not unbounded link stuffing.)
    """
    if wc <= 0:
        return 50
    expected_lo = max(1, min(6, int(round((wc / 1000.0) * lo))))
    expected_hi = max(expected_lo, min(10, int(round((wc / 1000.0) * hi))))
    if expected_lo <= count <= expected_hi:
        return 100
    if count < expected_lo:
        return max(20, int(100 * count / expected_lo))
    over = count - expected_hi
    return max(40, 100 - over * 15)


def _score_readability(content: str, wc: int) -> int:
    """Light UX heuristic - not a Google ranking factor."""
    sentences = max(1, len(re.findall(r"[.!?]+", strip_html(content))))
    avg = wc / sentences
    if 10 <= avg <= 25:
        return 100
    if 7 <= avg < 10 or 25 < avg <= 32:
        return 85
    if avg < 7 or avg <= 40:
        return 65
    return 45


def _score_alt_tags(content: str) -> int:
    """Google uses alt text to understand images; required for accessibility."""
    imgs = re.findall(r"<img[^>]*>", content or "", re.I)
    if not imgs:
        if re.search(r"\{image:[^}]+\}", content or ""):
            return 90
        return 100
    with_alt = sum(1 for img in imgs if re.search(r'\balt\s*=\s*["\'][^"\']+["\']', img, re.I))
    return int((with_alt / len(imgs)) * 100)


def fit_title_length(title: str, keyword: str = "", *, min_len: int = TITLE_LEN_MIN, max_len: int = TITLE_LEN_MAX) -> str:
    """Trim/pad titles into the SERP length band while keeping the keyword when possible."""
    t = re.sub(r"\s+", " ", (title or "").strip())
    if not t:
        return t
    if min_len <= len(t) <= max_len:
        return t
    if len(t) > max_len:
        cut = t[:max_len].rsplit(" ", 1)[0].rstrip(" :,-")
        if len(cut) >= min_len and (not keyword or keyword.lower() in cut.lower()):
            return cut
        # Last resort: hard cut
        return t[:max_len].rstrip()
    # Too short: light, keyword-aware pad
    k = (keyword or "").strip()
    if k and k.lower() not in t.lower():
        candidate = f"{k.title()}: {t}"
        if len(candidate) <= max_len:
            return candidate
    suffix = " Guide"
    if len(t) + len(suffix) <= max_len:
        return t + suffix
    return t


def fit_meta_length(meta: str, keyword: str = "", *, min_len: int = META_LEN_MIN, max_len: int = META_LEN_MAX) -> str:
    """Trim/pad meta descriptions into the snippet length band."""
    m = re.sub(r"\s+", " ", (meta or "").strip())
    if not m:
        seed = (keyword or "this topic").strip()
        m = f"Learn practical tips about {seed}. Clear steps, examples, and what to do next."
    if min_len <= len(m) <= max_len:
        return m
    if len(m) > max_len:
        cut = m[:max_len].rsplit(" ", 1)[0].rstrip(" .,;:")
        return cut[:max_len]
    # Pad with a short CTA if under
    pad = " Read the full guide."
    while len(m) < min_len and len(m) + len(pad) <= max_len:
        m = m.rstrip(".") + pad
        pad = " Learn more."
        if pad == " Learn more." and "Learn more" in m:
            break
    if len(m) < min_len:
        m = (m + " " + ("Details inside." * 5)).strip()[:max_len]
    return m[:max_len] if len(m) > max_len else m


def analyze_seo(
    *,
    title: str,
    content: str,
    meta_description: str,
    keyword: str,
    word_min: int = DEFAULT_WORD_MIN,
    word_max: int = DEFAULT_WORD_MAX,
    linking_enabled: bool = True,
    require_internal_links: Optional[bool] = None,
    require_external_links: Optional[bool] = None,
    require_images: Optional[bool] = None,
    site_url: Optional[str] = None,
    expect_faq: bool = False,
) -> SEOScoreBreakdown:
    """Score an article against factual on-page SEO hygiene. O(n) string/regex only."""
    if require_internal_links is None:
        require_internal_links = linking_enabled
    if require_external_links is None:
        require_external_links = linking_enabled
    if require_images is None:
        require_images = True

    issues: List[str] = []
    wc = word_count(content)
    density = round(keyword_density(content, keyword), 2)
    internal, external = count_links(content, site_url=site_url)
    images = count_images(content)

    from passiveranker_core.scoring.citation_module import score_citation_extractability

    ai_score, ai_issues = score_citation_extractability(
        content, title, keyword, expect_faq=expect_faq
    )

    factors = {
        "word_count": _score_word_count(wc, word_min, word_max),
        "keyword_density": _score_density(density),
        "title": _score_title(title, keyword),
        "meta": _score_meta(meta_description, keyword),
        "headings": _score_headings(content),
        "keyword_placement": _score_keyword_placement(content, title, keyword),
        "images": _score_images(images, wc) if require_images else 100,
        "internal_links": (
            _score_link_band(internal, wc, INTERNAL_PER_1000_MIN, INTERNAL_PER_1000_MAX)
            if require_internal_links
            else 100
        ),
        "external_links": (
            _score_link_band(external, wc, EXTERNAL_PER_1000_MIN, EXTERNAL_PER_1000_MAX)
            if require_external_links
            else 100
        ),
        "readability": _score_readability(content, wc),
        "image_alts": (
            25
            if require_images and images == 0
            else (_score_alt_tags(content) if require_images else 100)
        ),
        "ai_extractability": ai_score,
    }

    # Weights favor relevance, linking, media, and AI-answer extractability
    weights = {
        "keyword_placement": 0.15,
        "title": 0.13,
        "headings": 0.11,
        "internal_links": 0.11,
        "meta": 0.07,
        "image_alts": 0.08,
        "external_links": 0.07,
        "keyword_density": 0.07,
        "word_count": 0.05,
        "images": 0.06,
        "readability": 0.04,
        "ai_extractability": 0.06,
    }
    overall = int(round(sum(factors[k] * weights[k] for k in weights)))
    overall = max(0, min(100, overall))

    if density < KEYWORD_DENSITY_MIN:
        issues.append(
            f"Keyword appears rarely (density {density}%) - ensure topic is clear in copy"
        )
    elif density > KEYWORD_DENSITY_SOFT_MAX:
        issues.append(
            f"Keyword density {density}% looks like stuffing (keep natural, under ~{KEYWORD_DENSITY_SOFT_MAX}%)"
        )
    if not (TITLE_LEN_MIN <= len(title or "") <= TITLE_LEN_MAX):
        issues.append(
            f"Title length {len(title or '')} outside typical SERP display ~{TITLE_LEN_MIN}-{TITLE_LEN_MAX}"
        )
    if meta_description and not (META_LEN_MIN <= len(meta_description) <= META_LEN_MAX):
        issues.append(
            f"Meta length {len(meta_description)} outside typical snippet ~{META_LEN_MIN}-{META_LEN_MAX}"
        )
    elif not (meta_description or "").strip():
        issues.append("Missing meta description (hurts SERP CTR control)")
    if factors["keyword_placement"] < 100:
        issues.append("Put the topic in title, H1, intro (~first 100 words), and at least one H2")
    if wc < word_min:
        issues.append(f"Word count {wc} below campaign depth floor {word_min} (thin-content risk)")
    if require_images and images == 0:
        issues.append(
            "No images - add illustrative media with descriptive alt text "
            "(easy SEO fix; also helps AI/multimodal understanding)"
        )
    elif require_images and factors["image_alts"] < 100:
        issues.append("Some images are missing descriptive alt text")
    if require_internal_links and factors["internal_links"] < 100:
        issues.append(
            f"Internal links {internal} outside ~{INTERNAL_PER_1000_MIN}-{INTERNAL_PER_1000_MAX} per 1000 words"
        )
    if require_external_links and factors["external_links"] < 100:
        issues.append(
            f"External citations {external} outside ~{EXTERNAL_PER_1000_MIN}-{EXTERNAL_PER_1000_MAX} per 1000 words"
        )
    if factors["ai_extractability"] < 80:
        for msg in ai_issues[:3]:
            issues.append(msg)
        if not ai_issues:
            issues.append(
                "AI-search extractability is weak: add a clear early answer, a scannable list, "
                "and at least one How/What/Why H2 when natural"
            )
    return SEOScoreBreakdown(
        word_count=wc,
        keyword_density=density,
        title_optimization=factors["title"],
        meta_description_score=factors["meta"],
        heading_structure_score=factors["headings"],
        keyword_placement_score=factors["keyword_placement"],
        internal_links_count=internal,
        external_links_count=external,
        image_count=images,
        image_alt_tags_score=factors["image_alts"],
        readability_score=factors["readability"],
        overall_score=overall,
        factor_scores=factors,
        issues=issues,
    )


def as_dict(breakdown: SEOScoreBreakdown) -> Dict:
    return asdict(breakdown)
