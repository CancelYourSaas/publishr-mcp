"""
Article writing quality helpers - keep human-looking copy.

Used by ArticleWriter after LLM generation (and available to tests).
"""

from __future__ import annotations

import re

# Characters that make copy look AI-generated
EM_DASH = "\u2014"
EN_DASH = "\u2013"

BANNED_PHRASES = (
    "delve into",
    "in today's digital landscape",
    "in today's world",
    "it's worth noting",
    "unlock the potential",
    "furthermore,",
    "moreover,",
)


def strip_ai_dashes(text: str) -> str:
    """Replace em/en dashes with hyphenated alternatives."""
    if not text:
        return text
    text = text.replace(EM_DASH, " - ")
    text = text.replace(EN_DASH, "-")
    return re.sub(r" {2,}", " ", text)


def find_banned_phrases(text: str) -> list[str]:
    """Return banned AI-tell phrases found in text (lowercase)."""
    lower = (text or "").lower()
    return [p for p in BANNED_PHRASES if p in lower]


def has_em_or_en_dash(text: str) -> bool:
    return bool(text) and (EM_DASH in text or EN_DASH in text)
