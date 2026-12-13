"""Writer flow and SEO optimize pass with a mocked LLM (no network)."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from passiveranker_core.scoring.seo_scorer import TITLE_LEN_MAX, fit_title_length
from passiveranker_core.writer import writer
from passiveranker_core.writer.prompt import build_article_prompt, calculate_link_targets


class FakeClient:
    """OpenAI-compatible client that replays canned JSON replies and records requests."""

    def __init__(self, *replies, finish_reason="stop"):
        self.replies = list(replies)
        self.finish_reason = finish_reason
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        message = SimpleNamespace(content=json.dumps(reply))
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=self.finish_reason)])


@pytest.fixture(autouse=True)
def _no_network_link_check(monkeypatch):
    """write_article checks outbound links over the network; tests stay offline and deterministic."""
    monkeypatch.setattr(writer, "verify_links", lambda content, sources, **kw: (content, sources, []))


def _body(keyword, words=1300):
    para = "Good content compounds when you publish consistently and measure what readers finish. " * 3
    parts = [f"<h1>{keyword.title()}: A Practical Guide</h1>", f"<p>If you want {keyword} that works, start small.</p>"]
    parts.append("<ul><li>Publish weekly</li><li>Measure reads</li></ul>")
    for i in range(5):
        heading = f"How to Start With {keyword.title()}?" if i == 0 else f"{keyword.title()} Step {i}"
        parts.append(f"<h2>{heading}</h2>")
        parts += [f"<p>{para}</p>"] * 4
        parts.append(f"<h3>Detail {i}</h3><p>{para}</p>")
    parts.append('<h2>Frequently asked questions</h2><h3>What is it?</h3><p>A short answer.</p>')
    parts.append('<h2>Sources</h2><ul><li><a href="https://developers.google.com/search">Google Search</a></li></ul>')
    return "\n".join(parts)


def _reply(keyword="passive income blogging"):
    return {
        "title": f"{keyword.title()}: A Practical Guide for Beginners",
        "meta_description": f"Learn {keyword} with a clear plan and weekly systems. Start today and grow steadily with practical steps.",
        "content": _body(keyword),
        "faq": [{"question": "What is it?", "answer": "A short answer."}, {"question": "", "answer": "dropped"}],
        "sources": [{"name": "Google", "url": "https://developers.google.com/search"}, {"name": "bad", "url": "nope"}],
        "related_keywords": ["a", "b"],
    }


def test_fit_title_length_trims_overlong():
    long_title = "Startup Directories: The Ultimate Guide to Getting Listed in 2026"
    trimmed = fit_title_length(long_title, "startup directories")
    assert len(trimmed) <= TITLE_LEN_MAX
    assert "startup" in trimmed.lower()


def test_write_article_requires_key(monkeypatch):
    monkeypatch.delenv("PUBLISHR_LLM_API_KEY", raising=False)
    monkeypatch.delenv("PASSIVERANKER_LLM_API_KEY", raising=False)
    with pytest.raises(ValueError, match="PUBLISHR_LLM_API_KEY"):
        writer.write_article("anything")


def test_write_article_flow(monkeypatch):
    monkeypatch.setenv("PUBLISHR_LLM_API_KEY", "k")
    monkeypatch.setenv("PUBLISHR_LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.delenv("PUBLISHR_LLM_MODEL", raising=False)
    monkeypatch.delenv("PASSIVERANKER_LLM_MODEL", raising=False)
    fake = FakeClient(_reply())
    with patch.object(writer.openai, "OpenAI", return_value=fake) as ctor:
        out = writer.write_article("passive income blogging", length_min=800, length_max=2500)
    ctor.assert_called_once_with(api_key="k", base_url="https://api.deepseek.com")
    first = fake.calls[0]
    assert first["model"] == "deepseek-chat"
    assert first["messages"][0]["role"] == "system" and "\u2014" in first["messages"][0]["content"]
    assert "passive income blogging" in first["messages"][1]["content"]
    assert out["slug"] == writer._slugify(out["title"])
    assert 30 <= len(out["title"]) <= 60 and 120 <= len(out["meta_description"]) <= 160
    assert out["faq"] == [{"question": "What is it?", "answer": "A short answer."}]
    assert out["sources"] == [{"name": "Google", "url": "https://developers.google.com/search"}]
    assert out["seo_score"] == out["seo"]["overall_score"] >= 80
    assert out["warnings"] == []


def test_write_article_accepts_legacy_env_names(monkeypatch):
    monkeypatch.delenv("PUBLISHR_LLM_API_KEY", raising=False)
    monkeypatch.setenv("PASSIVERANKER_LLM_API_KEY", "legacy-k")
    monkeypatch.delenv("PUBLISHR_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("PASSIVERANKER_LLM_BASE_URL", raising=False)
    with patch.object(writer.openai, "OpenAI", return_value=FakeClient(_reply())) as ctor:
        writer.write_article("passive income blogging", length_min=800, length_max=2500)
    ctor.assert_called_once_with(api_key="legacy-k", base_url=None)


def test_write_article_default_model_openai(monkeypatch):
    for var in ("PUBLISHR_LLM_BASE_URL", "PUBLISHR_LLM_MODEL", "PASSIVERANKER_LLM_BASE_URL", "PASSIVERANKER_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    fake = FakeClient(_reply())
    with patch.object(writer.openai, "OpenAI", return_value=fake):
        writer.write_article("passive income blogging", api_key="k", length_min=800, length_max=2500)
    assert fake.calls[0]["model"] == "gpt-4o"


def test_write_article_strips_dashes_and_banned_phrases(monkeypatch):
    reply = _reply()
    reply["title"] = "Passive Income Blogging \u2014 The Complete Guide"
    reply["content"] = reply["content"].replace("start small", "delve into basics \u2014 start small")
    fake = FakeClient(reply)
    with patch.object(writer.openai, "OpenAI", return_value=fake):
        out = writer.write_article(
            "passive income blogging", api_key="k", length_min=800, length_max=2500,
            writing_style={"bad_words": ["delve into"]},
        )
    assert "\u2014" not in out["title"] + out["content"]
    assert "delve into" not in out["content"]


def test_truncated_response_raises():
    fake = FakeClient(_reply(), finish_reason="length")
    with patch.object(writer.openai, "OpenAI", return_value=fake):
        with pytest.raises(ValueError, match="truncated"):
            writer.write_article("passive income blogging", api_key="k")


def test_optimize_pass_runs_when_score_low_and_keeps_better_draft():
    weak = _reply()
    weak["content"] = "<h1>Passive Income Blogging</h1><p>Too short.</p>"
    fake = FakeClient(weak, _reply())
    with patch.object(writer.openai, "OpenAI", return_value=fake):
        out = writer.write_article("passive income blogging", api_key="k", length_min=800, length_max=2500)
    assert len(fake.calls) == 2  # draft + one optimize pass
    assert fake.calls[1]["temperature"] == 0.3
    assert "Scanner issues" in fake.calls[1]["messages"][1]["content"]
    assert out["seo"]["word_count"] > 800


def test_optimize_failure_keeps_draft():
    weak = _reply()
    weak["content"] = "<h1>Passive Income Blogging</h1><p>Too short.</p>"

    class Boom(FakeClient):
        def _create(self, **kwargs):
            if self.calls:
                raise RuntimeError("llm down")
            return super()._create(**kwargs)

    fake = Boom(weak)
    with patch.object(writer.openai, "OpenAI", return_value=fake):
        out = writer.write_article("passive income blogging", api_key="k", length_min=800, length_max=2500)
    assert out["warnings"] and "llm down" in out["warnings"][0]
    assert out["seo"]["word_count"] < 100


def test_optimize_expands_thin_content():
    thin = {"title": "Passive Income Blogging Basics Guide", "meta_description": "x", "content": "<p>short</p>"}
    fake = FakeClient(thin, {"content": _body("passive income blogging")})
    out = writer.optimize_seo_pass(
        fake, "m", title="t", content="<p>old</p>", meta_description="m",
        keyword="passive income blogging", issues=["thin"], word_min=800,
    )
    assert len(fake.calls) == 2
    assert writer.word_count(out["content"]) >= 800
    assert 30 <= len(out["title"]) <= 60


def test_prompt_defaults_and_optional_inputs():
    prompt = build_article_prompt("seo tools", language="sv", length_min=900, length_max=1100)
    assert 'Primary Keyword: "seo tools"' in prompt
    assert "Swedish (Svenska)" in prompt
    assert "Target 900-1100 words" in prompt
    assert "INTERNAL LINKING: SKIP" in prompt
    assert "DEFAULT WRITING STYLE" in prompt
    assert "(\u2014)" in prompt and "(\u2013)" in prompt

    rich = build_article_prompt(
        "seo tools",
        secondary_keywords=["rank tracker"],
        business_context="Acme builds SEO software",
        internal_links=[{"title": "Pricing", "url": "https://acme.test/pricing"}],
        writing_style={"tone": "friendly", "humor_level": 3},
        link_targets={"internal_target": 2, "external_target": 0},
    )
    assert '"rank tracker"' in rich and "Acme builds SEO software" in rich
    assert "https://acme.test/pricing" in rich
    assert "Tone: friendly" in rich and "Humor Level: 3/10" in rich
    assert "OUTBOUND LINKS: SKIP" in rich


def test_calculate_link_targets_within_bounds():
    for _ in range(50):
        t = calculate_link_targets(1500)
        assert 4 <= t["internal_target"] <= 12
        assert t["external_target"] == 0 or 3 <= t["external_target"] <= 7
