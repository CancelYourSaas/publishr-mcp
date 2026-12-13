"""
Citation helpers for AI-search extractability.

Plain HTML only (h2/h3/p/ul/a). No class/id/data-* fingerprints.
FAQ inclusion is controlled by content_settings.faq_mode.
Citing (Sources + early takeaway) is controlled by content_settings.citing_mode.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

FAQ_MODES = ("auto", "always", "never")
CITING_MODES = ("auto", "always", "never")

# Informational cues to FAQ / citing under auto
_INFO_CUES = re.compile(
    r"\b("
    r"how to|how do|what is|what are|why |when to|where to|"
    r"guide|explained|explanation|meaning|difference|vs\.?|versus|"
    r"tips|checklist|tutorial|beginner|overview|definition|"
    r"should i|can i|does |is it|educational|learn|explained"
    r")\b",
    re.I,
)

# Commercial-only cues (without info cues) to skip FAQ / citing under auto
_COMMERCIAL_CUES = re.compile(
    r"\b(buy|pricing|price|coupon|discount|cheap|deal|order now|shop)\b",
    re.I,
)


def normalize_faq_mode(raw: Any) -> str:
    mode = str(raw or "auto").strip().lower()
    return mode if mode in FAQ_MODES else "auto"


def should_include_faq(
    faq_mode: str,
    keyword: str = "",
    title: str = "",
) -> bool:
    mode = normalize_faq_mode(faq_mode)
    if mode == "always":
        return True
    if mode == "never":
        return False
    text = f"{keyword or ''} {title or ''}".strip()
    if not text:
        return True
    if _INFO_CUES.search(text):
        return True
    if _COMMERCIAL_CUES.search(text) and not _INFO_CUES.search(text):
        return False
    # Neutral keywords: slight lean toward FAQ (informational SEO content default)
    return True


def normalize_citing_mode(raw: Any) -> str:
    mode = str(raw or "auto").strip().lower()
    # Legacy "random" maps to auto (intent-based instead of coin flip)
    if mode == "random":
        return "auto"
    return mode if mode in CITING_MODES else "auto"


def should_include_citing(
    citing_mode: str,
    keyword: str = "",
    title: str = "",
) -> bool:
    """Resolve citing_mode for this article (Sources + early takeaway)."""
    mode = normalize_citing_mode(citing_mode)
    if mode == "always":
        return True
    if mode == "never":
        return False
    # auto: same intent heuristics as FAQ
    text = f"{keyword or ''} {title or ''}".strip()
    if not text:
        return True
    if _INFO_CUES.search(text):
        return True
    if _COMMERCIAL_CUES.search(text) and not _INFO_CUES.search(text):
        return False
    return True


def resolve_include_sources(
    campaign_settings: Optional[Dict[str, Any]],
    *,
    keyword: str = "",
    title: str = "",
) -> bool:
    """Prefer citing_mode; fall back to legacy include_sources bool."""
    settings = campaign_settings or {}
    if "citing_mode" in settings and settings.get("citing_mode") is not None:
        return should_include_citing(
            settings.get("citing_mode"),
            keyword=keyword,
            title=title,
        )
    return bool(settings.get("include_sources", True))


def strip_fingerprint_attrs(html: str) -> str:
    """Remove class/id/data-* from tags so body stays fingerprint-free."""
    if not html:
        return html

    def scrub_tag(match: re.Match) -> str:
        tag = match.group(0)
        tag = re.sub(r'\s+class\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', "", tag, flags=re.I)
        tag = re.sub(r'\s+id\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', "", tag, flags=re.I)
        tag = re.sub(r"\s+data-[\w:-]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", tag, flags=re.I)
        return tag

    return re.sub(r"<[^>]+>", scrub_tag, html)


def citation_prompt_section(*, include_faq: bool, include_sources: bool = True) -> str:
    parts: List[str] = []
    if include_sources:
        parts.append(
            """
CITATION / AI-SEARCH STRUCTURE (plain HTML only):
- Never use class, id, or data-* attributes on any tag.
- Never invent statistics or studies. Prefer verifiable sources or qualitative guidance.
- In the first 1\u20132 paragraphs, give a clear, standalone answer to the main query.

SOURCES SECTION:
- End the article with an H2 titled "Sources" (or the language equivalent) listing only sources the text actually
  relies on: a ul of 2\u20135 li items, each an <a href="https://...">Named source</a>.
- Use exact page URLs from RESEARCH when given; otherwise only pages you are certain exist (official homepages,
  long-standing official pages). Links are checked after writing and dead ones are removed.
- If the article uses no outside facts, leave the Sources section out and return "sources": [].
- Also return JSON "sources": [{"name": "...", "url": "https://..."}, ...] matching those links.
"""
        )
    else:
        parts.append(
            """
CITATION / SOURCES: SKIP for this article.
- Do NOT add a "Sources" / "Key takeaways" citation block.
- Return "sources": [] (empty array).
- Still use plain HTML only (no class, id, or data-* attributes).
"""
        )
    if include_faq:
        parts.append(
            """
FAQ SECTION (required for this article):
- Before Sources (if any), add an H2 such as "Frequently asked questions" (or language equivalent).
- 4\u20136 questions as H3 headings (prefer the "People also ask" questions from RESEARCH), each followed by a short p answer (about 40\u201380 words).
- First sentence of each answer must directly answer the question.
- Do not invent numbers. Do not copy H2 titles word-for-word unless the FAQ answer is a tighter summary.
- Also return JSON "faq": [{"question": "...", "answer": "..."}, ...] matching the HTML.
"""
        )
    else:
        parts.append(
            """
FAQ SECTION: SKIP for this article.
- Do NOT add a Frequently asked questions section.
- Return "faq": [] (empty array).
"""
        )
    return "".join(parts)


def normalize_faq_list(raw: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        q = str(item.get("question") or "").strip()
        a = str(item.get("answer") or "").strip()
        if q and a:
            out.append({"question": q, "answer": a})
    return out


def normalize_sources_list(raw: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if name and url.startswith("http"):
            out.append({"name": name, "url": url})
    return out


def has_faq_heading(content: str) -> bool:
    for h in re.findall(r"<h2[^>]*>(.*?)</h2>", content or "", re.I | re.S):
        plain = re.sub(r"<[^>]+>", "", h).strip().lower()
        if "faq" in plain or "frequently asked" in plain:
            return True
    return False


def has_sources_heading(content: str) -> bool:
    for h in re.findall(r"<h2[^>]*>(.*?)</h2>", content or "", re.I | re.S):
        plain = re.sub(r"<[^>]+>", "", h).strip().lower()
        if plain in ("sources", "source", "references", "källor", "quellen") or plain.startswith(
            "sources"
        ):
            return True
    return False


def score_citation_extractability(
    content: str,
    title: str,
    keyword: str,
    *,
    expect_faq: bool = False,
) -> Tuple[int, List[str]]:
    """
    Extend AI extractability with takeaway/sources/optional FAQ checks.
    Returns (0-100 score contribution blend base, soft issues).
    """
    issues: List[str] = []
    score = 30
    plain_intro = " ".join(re.findall(r"\b\w+\b", re.sub(r"<[^>]+>", " ", content or ""))[:80]).lower()
    k = (keyword or "").lower().strip()
    if k and k in plain_intro:
        score += 15
    else:
        issues.append("Put a clear early answer that includes the topic in the first paragraphs")

    if re.search(r"<(ul|ol)\b", content or "", re.I):
        score += 15
    else:
        issues.append("Add at least one scannable list")

    h2_texts = [
        re.sub(r"<[^>]+>", "", h).strip()
        for h in re.findall(r"<h2[^>]*>(.*?)</h2>", content or "", re.I | re.S)
    ]
    questionish = sum(
        1
        for h in h2_texts
        if "?" in h or re.match(r"^(what|how|why|when|where|who|which)\b", h.lower())
    )
    if questionish >= 1:
        score += 10
    elif len(h2_texts) >= 4:
        score += 5

    if has_sources_heading(content):
        score += 15
    else:
        issues.append("Add a Sources section with real outbound links")

    if expect_faq:
        if has_faq_heading(content):
            score += 15
        else:
            issues.append("Add a Frequently asked questions section with short Q&As")
    else:
        score += 10  # neutral credit when FAQ not expected

    return min(100, score), issues


def extract_faq_from_html(content: str) -> List[Dict[str, str]]:
    """Best-effort parse of H2 FAQ + H3/p pairs for publish payloads."""
    if not content or not has_faq_heading(content):
        return []
    # Slice from FAQ h2 to next h2 or end
    m = re.search(
        r"<h2[^>]*>\s*(?:Frequently asked questions|FAQ|Vanliga frågor)[^<]*</h2>(.*?)(?=<h2\b|$)",
        content,
        re.I | re.S,
    )
    if not m:
        return []
    block = m.group(1)
    pairs = re.findall(
        r"<h3[^>]*>(.*?)</h3>\s*<p[^>]*>(.*?)</p>",
        block,
        re.I | re.S,
    )
    out = []
    for q, a in pairs:
        qq = re.sub(r"<[^>]+>", "", q).strip()
        aa = re.sub(r"<[^>]+>", "", a).strip()
        if qq and aa:
            out.append({"question": qq, "answer": aa})
    return out
