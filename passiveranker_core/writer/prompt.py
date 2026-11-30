"""
Article writing prompt, lifted from PassiveRanker's ArticleWriter as plain functions.

The prompt text is the product: change it here first, then let PassiveRanker pick it up.
"""

import random
from typing import Dict, List, Optional

from passiveranker_core.scoring.citation_module import citation_prompt_section


def calculate_link_targets(word_count: int, linking_config: Optional[Dict] = None) -> Dict:
    """
    Calculate probabilistic link targets based on word count and config.
    Returns varied targets per article to avoid patterns.
    """
    # Default linking config following SEO best practices
    default_config = {
        'internal_per_1000_min': 3,
        'internal_per_1000_max': 8,
        'external_per_1000_min': 2,
        'external_per_1000_max': 5,
        'max_links_per_paragraph': 3,
        'min_tokens_between_links': 40,
        'allow_zero_external': True
    }
    
    config = linking_config or default_config
    
    # Calculate per-1000-word multiplier
    multiplier = word_count / 1000.0
    
    # Randomize targets within ranges for natural variation
    internal_min = int(config['internal_per_1000_min'] * multiplier)
    internal_max = int(config['internal_per_1000_max'] * multiplier)
    internal_target = random.randint(internal_min, internal_max)
    
    # External links can be zero for opinion/poster pieces
    if config.get('allow_zero_external') and random.random() < 0.15:  # 15% chance of zero external
        external_target = 0
    else:
        external_min = int(config['external_per_1000_min'] * multiplier)
        external_max = int(config['external_per_1000_max'] * multiplier)
        external_target = random.randint(external_min, external_max)

    return {
        'internal_target': internal_target,
        'external_target': external_target,
        'max_per_paragraph': config['max_links_per_paragraph'],
        'min_tokens_between': config['min_tokens_between_links']
    }


def _level(value) -> int:
    """Personality levels are numbers 0-10; anything unparseable counts as 0."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def build_article_prompt(
    keyword: str,
    secondary_keywords: Optional[List[str]] = None,
    language: str = "en",
    length_min: int = 1200,
    length_max: int = 1800,
    business_context: Optional[str] = None,
    custom_instructions: str = "",
    business_intelligence: Optional[Dict] = None,
    auto_linking: bool = True,
    auto_images_stock: bool = False,
    auto_images_stock_target: int = 3,
    use_featured_image: bool = False,
    auto_internal_images: bool = False,
    outbound_nofollow: bool = True,
    internal_links: Optional[List[Dict]] = None,
    internal_images: Optional[List[Dict]] = None,
    link_targets: Optional[Dict] = None,
    writing_style: Optional[Dict] = None,
    include_faq: bool = True,
    include_sources: bool = True,
) -> str:
    """
    Build the single prompt that makes an LLM write a complete article (JSON out).

    Only `keyword` is required. internal_links is a list of {"title", "url"} dicts of
    real pages the article may link to; internal_images a list of {"url", "alt_text"}.
    writing_style may set tone, formality, humor_level / cockiness / swear_words (numbers 0-10),
    and bad_words (merged with business_intelligence bad_words into the HARD BAN list).
    link_targets (see calculate_link_targets) is derived from the length band when omitted.
    """
    secondary_keywords = secondary_keywords or []
    available_internal_links = internal_links
    available_internal_images = internal_images
    if auto_linking and link_targets is None:
        link_targets = calculate_link_targets((length_min + length_max) // 2)
    
    # Build keyword section
    keyword_section = f'Primary Keyword: "{keyword}"'
    if secondary_keywords:
        secondary_list = ", ".join(f'"{k}"' for k in secondary_keywords)
        keyword_section += f'\nSecondary Keywords: {secondary_list}'
        keyword_section += '\n(Weave secondary keywords naturally throughout the article where relevant)'
    
    context_section = ""
    if business_context:
        context_section = f"\nBusiness Context:\n{business_context}"

    resolved_tone = "neutral"
    if business_intelligence and business_intelligence.get("tone"):
        resolved_tone = str(business_intelligence["tone"]).strip() or "neutral"
    elif business_context:
        for line in str(business_context).splitlines():
            if line.lower().startswith("tone:"):
                resolved_tone = line.split(":", 1)[1].strip() or "neutral"
                break
    
    # Business Intelligence Section
    intelligence_section = ""
    bad_words_list = [
        str(w).strip()
        for source in (business_intelligence, writing_style)
        for w in ((source or {}).get('bad_words') or [])
        if str(w).strip()
    ]
    if business_intelligence or bad_words_list:
        business_intelligence = business_intelligence or {}
        intelligence_parts = []
        
        if business_intelligence.get('name'):
            intelligence_parts.append(f"Business name: {business_intelligence['name']}")

        if business_intelligence.get('tone'):
            intelligence_parts.append(f"Tone: {business_intelligence['tone']}")

        if business_intelligence.get('description'):
            intelligence_parts.append(f"Company description: {business_intelligence['description']}")
        
        if business_intelligence.get('industry'):
            intelligence_parts.append(f"Industry: {business_intelligence['industry']}")
        
        if business_intelligence.get('target_audience'):
            intelligence_parts.append(f"Target Audience: {business_intelligence['target_audience']}")
        
        if business_intelligence.get('brand_voice'):
            intelligence_parts.append(f"Brand Voice: {business_intelligence['brand_voice']}")
        
        if business_intelligence.get('writing_style'):
            intelligence_parts.append(f"Writing Style: {business_intelligence['writing_style']}")
        
        if business_intelligence.get('unique_selling_points'):
            usps = ', '.join(business_intelligence['unique_selling_points'])
            intelligence_parts.append(f"Unique Selling Points: {usps}")
        
        if bad_words_list:
            bad_words = ', '.join(dict.fromkeys(bad_words_list))
            intelligence_parts.append(
                f"HARD BAN (never use these exact words/phrases in title, meta, or body): {bad_words}"
            )
        
        if business_intelligence.get('content_guidelines'):
            intelligence_parts.append(f"Content Guidelines: {business_intelligence['content_guidelines']}")
        
        if intelligence_parts:
            intelligence_section = (
                "\n\nBUSINESS INTELLIGENCE (write for THIS company, not generic keyword filler):\n"
                + "\n".join(f"- {part}" for part in intelligence_parts)
                + "\n- Match the Tone exactly in voice and word choice."
            )
    
    # Writing Style Section - Structured format
    style_section = ""
    has_custom_style = writing_style and any([
        writing_style.get('tone'),
        writing_style.get('formality'),
        _level(writing_style.get('humor_level')) > 0,
        _level(writing_style.get('cockiness')) > 0,
        _level(writing_style.get('swear_words')) > 0,
        writing_style.get('sentence_length'),
        writing_style.get('paragraph_length'),
        writing_style.get('preferred_perspective'),
        writing_style.get('pacing'),
        writing_style.get('use_of_lists'),
        writing_style.get('emoji_usage'),
        writing_style.get('punctuation_style'),
        writing_style.get('common_phrases'),
        writing_style.get('typical_openings'),
        writing_style.get('typical_closings')
    ])
    
    if has_custom_style:
        style_name = writing_style.get('name', 'Custom Style')
        style_parts = []
        
        # Core tone attributes
        if writing_style.get('tone'):
            style_parts.append(f"Tone: {writing_style['tone']}")
        if writing_style.get('formality'):
            style_parts.append(f"Formality: {writing_style['formality']}")
        
        # Personality traits (0-10 scale: 0=none, 5=moderate, 10=extreme)
        humor = _level(writing_style.get('humor_level'))
        if humor > 0:
            style_parts.append(f"Humor Level: {humor}/10 (0=serious, 5=moderately funny, 10=comedy)")
        cockiness = _level(writing_style.get('cockiness'))
        if cockiness > 0:
            style_parts.append(f"Cockiness: {cockiness}/10 (0=humble, 5=confident, 10=extremely bold)")
        swear = _level(writing_style.get('swear_words'))
        if swear > 0:
            style_parts.append(f"Swear Words: {swear}/10 (0=none, 5=occasional mild, 10=frequent strong)")
        
        # Structure preferences
        if writing_style.get('sentence_length'):
            style_parts.append(f"Sentence Length: {writing_style['sentence_length']}")
        if writing_style.get('paragraph_length'):
            style_parts.append(f"Paragraph Length: {writing_style['paragraph_length']}")
        if writing_style.get('pacing'):
            style_parts.append(f"Pacing: {writing_style['pacing']}")
        
        # Writing mechanics
        if writing_style.get('preferred_perspective'):
            style_parts.append(f"Perspective: {writing_style['preferred_perspective']}")
        if writing_style.get('use_of_lists'):
            style_parts.append(f"Use of Lists: {writing_style['use_of_lists']}")
        if writing_style.get('punctuation_style'):
            style_parts.append(f"Punctuation Style: {writing_style['punctuation_style']}")
        
        # Emoji usage (overrides default)
        emoji_usage = writing_style.get('emoji_usage', 'none')
        if emoji_usage and emoji_usage != 'none':
            style_parts.append(f"Emoji Usage: {emoji_usage}")
        else:
            style_parts.append("Emoji Usage: none (NO emojis in content)")
        
        # Voice patterns - only include if they look like actual writing patterns
        if writing_style.get('common_phrases'):
            phrases = ', '.join(writing_style['common_phrases'][:5])
            style_parts.append(f"Common Phrases: {phrases}")
        if writing_style.get('typical_openings'):
            openings = ' | '.join(writing_style['typical_openings'][:3])
            style_parts.append(f"Opening Patterns: {openings}")
        if writing_style.get('typical_closings'):
            closings = ' | '.join(writing_style['typical_closings'][:3])
            style_parts.append(f"Closing Patterns: {closings}")
        
        if style_parts:
            style_section = f"\n\nWRITING STYLE: \"{style_name}\" (Match this voice exactly)\n" + "\n".join(f"  {part}" for part in style_parts)
    else:
        # Default tone when no custom style is provided
        style_section = """

DEFAULT WRITING STYLE:
  Tone: Professional, informative, engaging
  Formality: Neutral to slightly casual
  Emoji Usage: none (NO emojis in content)
  Sentence Length: Varied (mix of short, medium, and long)
  Paragraph Length: Medium (3-5 sentences)
  Perspective: Third person or second person (you/your)
  Pacing: Moderate
  Use of Lists: Often (for readability)
"""
    
    # Internal Links Section - Only when we have REAL URLs from sitemap
    internal_links_section = ""
    if auto_linking and available_internal_links and link_targets:
        internal_target = link_targets.get('internal_target', 0)
        max_per_para = link_targets.get('max_per_paragraph', 3)
        
        links_info = "\n".join([
            f"- {link.get('title', 'N/A')}: {link.get('url', '')}"
            for i, link in enumerate(available_internal_links[:15])
        ])
        internal_links_section = f"""

INTERNAL LINKING:
Target: {internal_target} internal links for this article.
Insert them directly in the HTML content as <a> tags where they naturally fit.

Available pages (use ONLY these exact URLs):
{links_info}

Rules:
- Insert links directly in the article HTML, like a human writer would
- Only link where the context genuinely relates to the target page
- Maximum {max_per_para} links per paragraph
- Use descriptive anchor text (2-5 words) that fits the sentence naturally
- Format: <a href="exact-url-from-above">[natural anchor text]</a>
- If fewer than {internal_target} fit naturally, that's fine - quality over quantity
- NEVER invent URLs - only use the exact URLs listed above
"""
    elif auto_linking and not available_internal_links:
        # No sitemap data available - skip internal links entirely
        internal_links_section = """

INTERNAL LINKING: SKIP
No internal pages available. Do NOT create any internal links or use placeholder URLs.
Return empty array for "internal_link_suggestions".
"""
    
    # Outbound Links Section - AI writes them directly into content
    outbound_links_section = ""
    if outbound_nofollow and link_targets:
        external_target = link_targets.get('external_target', 0)
        
        if external_target == 0:
            outbound_links_section = """

OUTBOUND LINKS: SKIP
No external citations needed. Do NOT add any outbound links.
Return empty array for "outbound_link_suggestions".
"""
        else:
            outbound_links_section = f"""

OUTBOUND LINKS:
Target: {external_target} outbound links embedded naturally in the article content.

Insert outbound links directly in the article HTML as <a> tags.
Every link must cite a specific fact, statistic, organization, or resource mentioned in the text.
Format: <a href="https://real-url.com" rel="nofollow noopener" target="_blank">[source name]</a>

Good examples:
- "According to <a href="https://www.who.int/..." rel="nofollow noopener" target="_blank">WHO</a>..."
- "...managed by <a href="https://www.example-authority.org" rel="nofollow noopener" target="_blank">Authority Name</a>"

Rules:
- Only link when citing a specific source, organization, or authoritative reference
- Use real, verifiable URLs from known organizations (Wikipedia is allowed)
- Government sites (.gov), official boards, WHO, UNESCO, etc. are preferred
- If you can't find {external_target} genuinely useful citations, use fewer - never force links
- Never link random generic words to unrelated sites
- Never use example.com or placeholder URLs
"""
    
    # Internal Images Section
    internal_images_section = ""
    if auto_internal_images and available_internal_images:
        images_info = "\n".join([
            f"- {img.get('url', '')} | {img.get('alt_text', 'No description')}"
            for img in available_internal_images[:15]  # Limit to 15 for prompt size
        ])
        internal_images_section = f"""

INTERNAL IMAGES (use if relevant):
Available internal images:
{images_info}

Rules:
- Use 2-4 images if they genuinely fit the article content
- Consider the alt text to determine relevance
- If none are relevant, return empty array
- Only use the exact URLs provided above
- Copy the exact alt text from the list, don't create new descriptions

Return format in JSON:
"internal_image_selections": [
  {{"url": "exact-url-from-above", "alt": "exact-alt-from-above"}},
  {{"url": "exact-url-from-above", "alt": "exact-alt-from-above"}}
]
"""
    
    # Custom Instructions
    extra_instructions = ""
    if custom_instructions:
        extra_instructions = f"\n\nCUSTOM INSTRUCTIONS:\n{custom_instructions}"
    
    # Language mapping
    language_names = {
        'en': 'English',
        'es': 'Spanish (Español)',
        'fr': 'French (Français)',
        'de': 'German (Deutsch)',
        'it': 'Italian (Italiano)',
        'pt': 'Portuguese (Português)',
        'nl': 'Dutch (Nederlands)',
        'sv': 'Swedish (Svenska)',
        'da': 'Danish (Dansk)',
        'no': 'Norwegian (Norsk)',
        'fi': 'Finnish (Suomi)',
        'pl': 'Polish (Polski)',
        'ru': 'Russian (Русский)',
        'ja': 'Japanese (日本語)',
        'ko': 'Korean (한국어)',
        'zh': 'Chinese (中文)',
        'ar': 'Arabic (العربية)',
        'hi': 'Hindi (हिन्दी)'
    }
    
    language_name = language_names.get(language, 'English')
    language_instruction = f"\n\nIMPORTANT: Write the ENTIRE article in {language_name}. All content, headings, and text must be in {language_name}."
    
    # Build JSON format conditionally
    json_format = """{{
    "title": "Compelling, keyword-optimized title (50-60 characters)",
    "meta_description": "Compelling meta description with keyword and CTA (150-160 characters)",
    "content": "Complete article content in HTML format with proper headings, paragraphs, lists, and structure (images inserted directly if known)",
    "related_keywords": ["semantic keyword 1", "LSI keyword 2", "related term 3", "variation 4", "synonym 5"],
    "key_points": ["Main takeaway 1", "Key insight 2", "Important tip 3"],
    "internal_link_suggestions": [
        {{"anchor_text": "exact phrase from article", "url": "https://site.com/page/", "paragraph_preview": "first 50 chars of paragraph where link should go"}},
        {{"anchor_text": "another phrase", "url": "https://site.com/other/", "paragraph_preview": "first 50 chars..."}}
    ],
    "outbound_link_suggestions": [
        {{"anchor_text": "phrase to link", "url": "https://authority-site.com", "reason": "why this link adds value"}},
        {{"anchor_text": "another phrase", "url": "https://another-authority.com", "reason": "why valuable"}}
    ],
    "faq": [{{"question": "Reader question?", "answer": "Direct 40-80 word answer."}}],
    "sources": [{{"name": "Authority Name", "url": "https://real-authority.example/page"}}]"""
    
    # Only add internal_image_selections if we have internal images available
    if auto_internal_images and available_internal_images:
        json_format += """,
    "internal_image_selections": [
        {{"url": "https://...", "reason": "why this image fits the article"}},
        {{"url": "https://...", "reason": "why this image fits"}}
    ]"""
    
    # Add image attributions if stock images enabled
    if auto_images_stock:
        json_format += """,
    "image_attributions": {{
        "search query 1": "Varied attribution text in article language with [name] and [source] placeholders",
        "search query 2": "Different attribution pattern with [photographer] and [platform]"
    }}"""
    
    # Add featured_image_query if featured image is enabled
    if use_featured_image:
        json_format += """,
    "featured_image_query": "Broad, visually striking search query for hero image in ENGLISH (e.g. 'african sunset savanna panorama' not 'specific village market')"""
    
    json_format += "\n}}"
    
    # Build content restrictions
    content_restrictions = """
CONTENT RESTRICTIONS:
- No YouTube videos, video embeds, iframes, or video sections
- No <img> tags, <figure> tags, or image HTML in the article content
- No fake/example image URLs, no Wikimedia/Wikipedia image URLs
- Only clean HTML: h1, h2, h3, p, ul, ol, li, strong, em, a tags (no class, id, or data-* attributes)
- Outbound links should be written directly in the HTML content
- Images will be injected programmatically after generation"""

    citation_section = citation_prompt_section(
        include_faq=include_faq,
        include_sources=include_sources,
    )

    # Image shortcodes (only when the caller resolves them after writing)
    if auto_images_stock:
        content_restrictions += f"""

IMAGE PLACEHOLDERS:
Place exactly {auto_images_stock_target} image shortcodes in the article where a visual would enhance the content.
Format: {{image:descriptive search query in english}}

Rules:
- You MUST place exactly {auto_images_stock_target} image shortcodes, no more, no less
- Write the search query in ENGLISH regardless of article language
- Be specific and descriptive (2-5 words), e.g. {{image:african safari sunset savanna}} not {{image:africa}}
- Place shortcodes on their own line, between paragraphs (after a </p> tag)
- Spread them evenly through the article, not clustered together
- The query should describe what the reader would expect to see at that point
- Do NOT wrap them in any HTML tags
- Images are generated or fetched programmatically after writing (AI first, then stock)

For each shortcode, also add an entry in "image_attributions" in the JSON response.
The key is the exact search query, the value is a varied photo credit text written in the ARTICLE LANGUAGE.
Each attribution must be worded differently. Use varied patterns like:
- "Photo by [name] via [source]" / "Foto av [name] via [source]"
- "Image: [name] / [source]" / "Bild: [name] / [source]"
- "Credit: [name], [source]" / "Bildkälla: [source], fotograf [name]"
- "[name] | [source]"
Use [name] and [source] as literal placeholders - they will be replaced with real values.

Example placement:
<h2>Heading About Safari</h2>
<p>Some paragraph text...</p>
{{image:elephant herd crossing river}}
<p>Next paragraph...</p>"""

    return f"""Generate a complete, SEO-optimized article with linking and image suggestions.

{keyword_section}
{context_section}{intelligence_section}{style_section}{extra_instructions}{language_instruction}
{content_restrictions}

CONTENT REQUIREMENTS:
- HARD minimum {length_min} words in the HTML body (count words; drafts under {length_min} fail QA). Prefer ~{length_min + 150} words so you clear the floor.
- Soft max around {length_max} words
- Each H2 section needs multiple paragraphs (not one thin paragraph)
- Tone: {resolved_tone} (keep this voice throughout; do not default to generic marketing hype)
- Ground every section in the company description, audience, and brand voice above. Do not write a keyword-only article that could be about any brand.
- Current 2026 trends and insights
- Actionable tips, strategies, and real-world examples
- Optimized for featured snippets and voice search
- Varied sentence lengths and natural language patterns
- Rhetorical questions and direct reader engagement when they fit the Tone

SEO OPTIMIZATION - LONGTAIL KEYWORD STRATEGY:
PRIMARY KEYWORD: "{keyword}"
- Target density: 0.5-1.0% of total words (natural, not forced)
  * For 1200 words: 6-12 exact occurrences
  * For 1500 words: 7-15 exact occurrences  
  * For 1800 words: 9-18 exact occurrences

CRITICAL PLACEMENT (exact match required):
1. Title/H1: Place "{keyword}" at the BEGINNING of title (exact match)
   Example: "{keyword.title()}: Complete Guide 2026"
   IMPORTANT: Use proper title case - capitalize first letter of each major word
2. Introduction: Use exact phrase in first or second sentence
   Example: "Are you looking for {keyword} but unsure where to start?"
3. One H2 heading: Include exact phrase naturally
   Example: "How to Find {keyword.title()}"
4. Image alt text: If relevant to image content
   Example: alt="Couple on safari during {keyword}"
5. Meta description: Include exact phrase with CTA

SECONDARY KEYWORDS (if provided):
- Weave naturally throughout article where contextually relevant
- Use in H2/H3 headings, body paragraphs, and lists
- Don't force - only use where they fit naturally

GENERAL SEO (must match scorer or draft will need a rewrite):
- Title: 45-60 characters, primary keyword at the START (exact phrase). Example length matters: "Startup Directories" alone is TOO SHORT.
- Meta description: 120-160 characters, include primary keyword and a clear CTA
- Exactly one H1 that contains the primary keyword
- At least 4 H2 sections; at least 2 H3 subsections total
- Put primary keyword in the first ~100 words AND in at least one H2
- Keyword density soft target 0.5-1.2% (natural, never stuffing)
- Never append dates like (2026-04-29) to the title
- Never append any parenthesized date, publish date, timestamp, or scheduling note at the end of the title
- If a year is useful, integrate it naturally into the title itself, never as a suffix in parentheses
- 5-8 semantic/LSI keywords related to primary keyword
- Use synonyms and variations after reaching target density

AI SEARCH / ANSWER ENGINES (Google AI Overviews, ChatGPT, Perplexity-style):
- Open with a clear, citable answer to the main query in the first 2 paragraphs (not a long teaser)
- Prefer concrete facts, numbers, steps, and named entities over vague claims
- Include at least one scannable list (ul/ol) of steps, tips, or criteria answer engines can quote
- Use 1-2 H2s phrased as real questions readers ask (How / What / Why / When) when natural
- Cite 1-3 authoritative external sources with real URLs where claims need backing
- Write so a short excerpt stands alone without the rest of the page
{citation_section}

HEADING CAPITALIZATION:
- ALL headings (H1, H2, H3) must use proper title case
- Capitalize the first letter of each major word (nouns, verbs, adjectives, adverbs)
- Keep articles, prepositions, and conjunctions lowercase (unless first word)
- Example: "Billiga Resor Till Afrika: Din Guide Till Episka Äventyr 2025"
- NOT: "billiga resor till afrika: Din Guide till Epic Äventyr 2025"
- Exception: If writing style explicitly specifies lowercase headings, follow that instead

STRUCTURE:
- H1: Main title with primary keyword at the beginning (proper title case)
- 4-6 H2 sections covering different aspects (proper title case)
- 2-3 H3 subsections under each H2 (proper title case)
- Introduction with hook and primary keyword in first 100 words
- Conclusion with primary keyword and call-to-action
- Bullet points and numbered lists for readability

HUMAN-LIKE WRITING:
- Vary sentence structures (short, medium, long)
- Conversational transitions and connectors
- Contractions and informal language where appropriate
- Emotional undertones and personality
- Industry-specific jargon used naturally
- NEVER use em dashes (\u2014) or en dashes (\u2013). Use commas, periods, colons, or a regular hyphen (-) only
- Never write the Unicode characters U+2014 or U+2013
- Write like a knowledgeable human, not an AI
- Avoid stock AI phrases: "delve into", "landscape", "moreover", "furthermore", "in today's world", "it's worth noting", "unlock the potential"
- Prefer concrete numbers, examples, and opinions over generic filler
- Before returning the JSON, self-check the title and rewrite it if it contains any trailing date or parenthesized time marker
- Self-check content and replace any em/en dashes before returning
{internal_links_section}{outbound_links_section}{internal_images_section}
Language: Write ONLY in {language_name}. No English text if the language is not English.

Return ONLY valid JSON in this exact format:
{json_format}
"""
