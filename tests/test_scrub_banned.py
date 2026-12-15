from passiveranker_core.writer.writer import _scrub_banned_phrases


def test_only_whole_words_are_removed():
    out = _scrub_banned_phrases("Fixing it early is cheaper. Not a cheap fix.", ["cheap"])
    assert "cheaper" in out
    assert "cheap fix" not in out


def test_phrases_and_hyphens():
    out = _scrub_banned_phrases("We are not DIY-only. DIY-only-ish stays. Guaranteed Lowest Price here.", ["DIY-only", "guaranteed lowest price"])
    assert "DIY-only-ish" in out
    assert "not DIY-only." not in out
    assert "Lowest Price" not in out
