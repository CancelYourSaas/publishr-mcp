"""Unit tests for canonical SEO scorer rules."""

import re

from passiveranker_core.scoring.seo_scorer import (
    analyze_seo,
    keyword_density,
    KEYWORD_DENSITY_MIN,
    KEYWORD_DENSITY_OPTIMAL_MAX,
)


def _good_article(keyword: str = "passive income blogging") -> dict:
    """~1300-word fixture with placement, links, images, and natural density."""
    kw = keyword
    body_para = (
        "Good content compounds when you publish consistently and measure what readers finish. "
        "Use short paragraphs, clear examples, and links to sources that earn trust. "
        "Keep sentences mixed in length so the page feels human. "
        "Add checklists when a process has more than three steps. "
        "Avoid filler phrases that sound generated. "
        "Track rankings monthly and adjust titles that underperform."
    )
    paras = [
        f"<h1>{kw.title()}: A Practical Guide</h1>",
        (
            f"<p>If you want {kw} that actually works, start with systems you can repeat weekly. "
            f"Readers care about clarity more than buzzwords.</p>"
        ),
    ]
    for i in range(4):
        if i == 0:
            paras.append(f"<h2>How to Start With {kw.title()}</h2>")
        else:
            heading_kw = kw.title() if i == 1 else "Growth"
            paras.append(f"<h2>Section {i+1} About {heading_kw}</h2>")
        for _ in range(3):
            paras.append(f"<p>{body_para}</p>")
        if i == 0:
            paras.append(
                "<ul><li>Publish on a schedule</li><li>Measure finished reads</li>"
                "<li>Improve titles that lag</li></ul>"
            )
        if i % 2 == 0:
            paras.append("{image:desk with laptop coffee}")
        else:
            paras.append(f'<img src="https://example.com/{i}.jpg" alt="{kw} workspace" />')
        paras.append(f"<h3>Detail {i+1}A</h3><p>{body_para}</p>")
        paras.append(f"<h3>Detail {i+1}B</h3><p>{body_para}</p>")
    for _ in range(8):
        paras.append(
            f"<p>People researching {kw} often overlook distribution and measurement.</p>"
        )
    paras.append(
        '<p>See also <a href="/guides/" class="internal-link">our guides</a>, '
        '<a href="/tools/" class="internal-link">our tools</a>, '
        '<a href="/checklist/" class="internal-link">the checklist</a>, '
        '<a href="/examples/" class="internal-link">examples</a>, '
        '<a href="/playbook/" class="internal-link">playbook</a>, '
        '<a href="https://developers.google.com/search" rel="nofollow noopener" target="_blank">Google Search docs</a>, and '
        '<a href="https://ahrefs.com/blog/on-page-seo-checklist/" rel="nofollow noopener" target="_blank">Ahrefs on-page checklist</a>.</p>'
    )
    content = "\n".join(paras)
    title = f"{kw.title()}: Practical Guide 2026"[:60]
    if len(title) < 30:
        title = (title + " For Beginners")[:60]
    meta = (
        f"Learn {kw} with a clear plan, weekly systems, and examples. "
        f"Start today and grow traffic without fluff content or stuffing."
    )
    if len(meta) < 120:
        meta += " Practical steps included for your next publish."
    meta = meta[:160]
    return {"title": title, "content": content, "meta_description": meta, "keyword": kw}


def test_density_optimal_range():
    text = ("passive income blogging " * 8) + ("word " * 992)
    d = keyword_density(text, "passive income blogging")
    assert KEYWORD_DENSITY_MIN <= d <= KEYWORD_DENSITY_OPTIMAL_MAX + 0.5


def test_scorer_rewards_good_article():
    art = _good_article()
    result = analyze_seo(
        title=art["title"],
        content=art["content"],
        meta_description=art["meta_description"],
        keyword=art["keyword"],
        word_min=800,
        word_max=2500,
    )
    assert result.overall_score >= 85
    assert result.word_count >= 800
    assert result.factor_scores["keyword_placement"] == 100
    assert result.factor_scores["headings"] == 100


def test_scorer_penalizes_missing_keyword_in_title():
    art = _good_article()
    result = analyze_seo(
        title="Completely Unrelated Title About Cooking Pasta Recipes",
        content=art["content"],
        meta_description=art["meta_description"],
        keyword=art["keyword"],
    )
    assert result.title_optimization < 60


def test_scorer_counts_shortcodes_as_images():
    content = "<h1>T</h1><p>hello world</p>\n{image:sunset beach}\n{image:mountain trail}\n"
    result = analyze_seo(
        title="hello world tips for travelers today now",
        content=content,
        meta_description=(
            "hello world tips for travelers with a clear call to action here now please read"
        ),
        keyword="hello world",
        word_min=2,
        word_max=50,
    )
    assert result.image_count >= 2


def test_density_too_high_scores_lower():
    kw = "seo tools"
    stuffed = f"<h1>{kw}</h1>" + "".join(
        f"<p>{kw} {kw} {kw} filler text here.</p>" for _ in range(40)
    )
    result = analyze_seo(
        title=f"{kw} guide complete overview here",
        content=stuffed,
        meta_description=(
            f"Use {kw} wisely with this guide and call to action now for better results today."
        ),
        keyword=kw,
        word_min=50,
        word_max=500,
    )
    assert result.factor_scores["keyword_density"] < 100


def test_absolute_same_host_counts_as_internal():
    from passiveranker_core.scoring.seo_scorer import count_links

    html = (
        '<a href="https://www.passiveranker.com/blog">a</a>'
        '<a href="https://moz.com/x">b</a>'
        '<a href="/relative">c</a>'
    )
    internal, external = count_links(html, site_url="https://passiveranker.com")
    assert internal == 2
    assert external == 1


def test_zero_internal_when_expected_does_not_get_soft_70():
    content = "<h1>Hello World Tips</h1>" + ("<p>hello world filler text here. " * 200) + "</p>"
    result = analyze_seo(
        title="Hello World Tips For Writers Today Now Here",
        content=content,
        meta_description=(
            "hello world tips for writers with a clear call to action here now please read this"
        ),
        keyword="hello world",
        word_min=200,
        word_max=800,
        linking_enabled=True,
    )
    assert result.factor_scores["internal_links"] < 70


def test_h1_keyword_boosts_placement():
    content = (
        "<h1>Passive Income Blogging Basics</h1>"
        "<p>Start passive income blogging with a simple weekly system and clear examples for readers.</p>"
        "<h2>Passive Income Blogging Systems</h2><p>More detail here about process and measurement.</p>"
        "<h2>Another Section</h2><p>Supporting detail without repeating the phrase too often.</p>"
        "<h3>Note</h3><p>Short note.</p>"
    )
    result = analyze_seo(
        title="Passive Income Blogging Basics For 2026",
        content=content,
        meta_description=(
            "Learn passive income blogging with a clear plan and weekly systems. Start today."
        ),
        keyword="passive income blogging",
        word_min=20,
        word_max=200,
        linking_enabled=False,
    )
    assert result.factor_scores["keyword_placement"] == 100


def test_no_images_penalizes_even_when_optional_in_product():
    art = _good_article()
    # Strip media; scorer must still penalize (easy SEO fix)
    content = re.sub(r"<img[^>]*>", "", art["content"], flags=re.I)
    content = re.sub(r"\{image:[^}]+\}", "", content)
    result = analyze_seo(
        title=art["title"],
        content=content,
        meta_description=art["meta_description"],
        keyword=art["keyword"],
        word_min=800,
        word_max=2500,
        require_images=True,
    )
    assert result.factor_scores["images"] < 50
    assert any("No images" in issue for issue in result.issues)

