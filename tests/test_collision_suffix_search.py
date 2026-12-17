import importlib.util
import sys
import types
import unittest

if "rapidfuzz" not in sys.modules and importlib.util.find_spec("rapidfuzz") is None:
    rf_stub = types.ModuleType("rapidfuzz")
    fuzz_stub = types.ModuleType("rapidfuzz.fuzz")
    fuzz_stub.token_sort_ratio = lambda a, b, **kw: 100 if a == b else 50
    fuzz_stub.token_set_ratio = lambda a, b, **kw: 100 if a == b else 50
    fuzz_stub.ratio = lambda a, b, **kw: 100 if a == b else 50
    rf_stub.fuzz = fuzz_stub
    sys.modules["rapidfuzz"] = rf_stub
    sys.modules["rapidfuzz.fuzz"] = fuzz_stub

from musiclib import normalize, resolver, tag_lookup


class TestCollisionSuffixSearch(unittest.TestCase):
    def test_strip_collision_suffix(self):
        self.assertEqual(normalize.strip_collision_suffix("Máscara [Alt 1]"), "Máscara")
        self.assertEqual(normalize.strip_collision_suffix("Máscara [alt 12]"), "Máscara")
        self.assertEqual(normalize.strip_collision_suffix("Máscara [1]"), "Máscara")
        self.assertEqual(normalize.strip_collision_suffix("Song (Part 1)"), "Song (Part 1)")
        self.assertEqual(normalize.strip_collision_suffix("1999"), "1999")

    def test_track_key_keeps_distinct_collision_suffix(self):
        k1 = normalize.track_key("Pitty", "Máscara")
        k2 = normalize.track_key("Pitty", "Máscara [Alt 1]")
        self.assertNotEqual(k1, k2)

    def test_tag_lookup_score_ignores_alt_suffix_digit(self):
        score = tag_lookup._score_candidate("Pitty", "Máscara [Alt 1]", "Pitty", "Máscara")
        self.assertEqual(score, 100)

    def test_resolver_clean_query_strips_collision_suffix(self):
        self.assertEqual(resolver.clean_query("Pitty", "Máscara [Alt 2] (Remastered)"), "Pitty Máscara")
        self.assertEqual(resolver.clean_query("Pitty", "Máscara [1]"), "Pitty Máscara")



    def test_preserve_collision_suffix(self):
        self.assertEqual(
            normalize.preserve_collision_suffix("Romeo and Juliet [Alt 2]", "Romeo and Juliet"),
            "Romeo and Juliet [Alt 2]",
        )
        self.assertEqual(
            normalize.preserve_collision_suffix("I think I love you too much [Alt 3]", "I Think I Love You Too Much"),
            "I Think I Love You Too Much [Alt 3]",
        )
        self.assertEqual(
            normalize.preserve_collision_suffix("Romeo and Juliet [Alt 2]", "Romeo and Juliet [Alt 2]"),
            "Romeo and Juliet [Alt 2]",
        )
        self.assertEqual(
            normalize.preserve_collision_suffix("Romeo and Juliet", "Romeo and Juliet"),
            "Romeo and Juliet",
        )


if __name__ == "__main__":
    unittest.main()
