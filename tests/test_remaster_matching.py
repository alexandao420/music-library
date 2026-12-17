"""Tests for remaster/edition noise stripping in tag_lookup and tag_fixer."""
import sys
import types

try:
    import rapidfuzz  # noqa: F401
except ImportError:
    from difflib import SequenceMatcher

    rf = types.ModuleType("rapidfuzz")
    fuzz = types.ModuleType("rapidfuzz.fuzz")
    fuzz.token_sort_ratio = lambda a, b: int(round(SequenceMatcher(None, a, b).ratio() * 100))
    fuzz.ratio = fuzz.token_sort_ratio
    rf.fuzz = fuzz
    sys.modules["rapidfuzz"] = rf
    sys.modules["rapidfuzz.fuzz"] = fuzz

from musiclib import tag_fixer, tag_lookup


def test_strip_edition_noise_cases():
    cases = [
        ("Stairway to Heaven (Remastered)", "Stairway to Heaven"),
        ("Stairway to Heaven (2014 Remaster)", "Stairway to Heaven"),
        ("Kashmir - Remastered 2007", "Kashmir"),
        ("Whole Lotta Love - 2014 Remaster", "Whole Lotta Love"),
        ("Black Dog (Digital Remaster)", "Black Dog"),
        ("In the Evening [Remaster]", "In the Evening"),
        ("Communication Breakdown Remastered", "Communication Breakdown"),
        ("Ramble On (Deluxe Edition)", "Ramble On"),
        ("Brick in the Wall, Pt. 2 (2011 Remaster)", "Brick in the Wall, Pt. 2"),
        ("1999", "1999"),
        ("Symphony No. 5", "Symphony No. 5"),
        ("Remastered", "Remastered"),
    ]
    for raw, expected in cases:
        assert tag_lookup.strip_edition_noise(raw) == expected, f"{raw!r} -> {tag_lookup.strip_edition_noise(raw)!r}"


def test_score_candidate_ignores_remaster_and_year_noise():
    assert tag_lookup._score_candidate(
        "Led Zeppelin",
        "Kashmir (2014 Remaster)",
        "Led Zeppelin",
        "Kashmir",
    ) == 100
    assert tag_lookup._score_candidate(
        "Led Zeppelin",
        "Stairway to Heaven",
        "Led Zeppelin",
        "Stairway to Heaven (Remastered 2007)",
    ) == 100
    assert tag_lookup._score_candidate(
        "Led Zeppelin",
        "Achilles Last Stand (2015 Remaster) [Alt 2]",
        "Led Zeppelin",
        "Achilles Last Stand",
    ) == 100
    # Real track number differences must still be rejected.
    assert tag_lookup._score_candidate(
        "Pink Floyd",
        "Another Brick in the Wall, Pt. 1",
        "Pink Floyd",
        "Another Brick in the Wall, Pt. 2",
    ) == 0


def test_tag_fixer_clean_text_strips_remaster_variants():
    assert tag_fixer.clean_text("Kashmir - 2014 Remaster") == "Kashmir"
    assert tag_fixer.clean_text("Whole Lotta Love (Remastered 2007)") == "Whole Lotta Love"
    assert tag_fixer.clean_text("The Song Remains the Same Remastered") == "The Song Remains the Same"
