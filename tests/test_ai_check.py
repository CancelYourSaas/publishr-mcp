"""AI-writing checklist (ported from scripts/ai_detect.py demo asserts)."""

import pytest

from passiveranker_core.scoring import ai_check


def test_checklist_flags_ai_tells():
    t = ai_check.checklist(
        ai_check.to_text("<p>Moreover, it's important to note the evolving landscape \u2014 truly pivotal.</p>")
    )
    assert t["ai_words"].get("moreover") and t["ai_words"].get("pivotal"), t
    assert "it's important to note" in t["ai_phrases"] and t["em_dashes_per_1k"] > 0, t


def test_sentence_length_variation():
    text = "Short one here. Then a much longer sentence that keeps going for a while here."
    assert ai_check.checklist(text)["sentence_len_cv"] > 0.4


def test_to_text_drops_scripts_and_tags():
    assert "alert" not in ai_check.to_text("<script>alert(1)</script><p>Hello &amp; welcome</p>")
    assert "Hello & welcome" in ai_check.to_text("<p>Hello &amp; welcome</p>")


def test_models_need_detect_extra(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in ("torch", "transformers"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="detect"):
        ai_check.model_score("some text")
    with pytest.raises(RuntimeError, match="detect"):
        ai_check.fakespot_score("some text")
