import sys
import tempfile
import threading
import types
import unittest
from difflib import SequenceMatcher
from pathlib import Path

if "rapidfuzz" not in sys.modules:
    rf_mod = types.ModuleType("rapidfuzz")
    fuzz_mod = types.ModuleType("rapidfuzz.fuzz")

    def _token_sort_ratio(a, b, score_cutoff=0):
        sa = " ".join(sorted(a.split()))
        sb = " ".join(sorted(b.split()))
        score = SequenceMatcher(None, sa, sb).ratio() * 100.0
        return score if score >= score_cutoff else 0.0

    fuzz_mod.token_sort_ratio = _token_sort_ratio
    rf_mod.fuzz = fuzz_mod
    sys.modules["rapidfuzz"] = rf_mod
    sys.modules["rapidfuzz.fuzz"] = fuzz_mod

from musiclib import dedupe
from musiclib.db import Library


class TestDedupePerfAndProgress(unittest.TestCase):
    def test_find_duplicates_reports_progress_and_respects_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib.db")
            try:
                lib.add_playlist(
                    "P",
                    [
                        {"artist": "Green Day", "title": "Basket Case", "duration": 181.0},
                        {"artist": "Green Day", "title": "Basket Casee", "duration": 181.0},
                        {"artist": "Green Day", "title": "Very Long Completely Different Song Name", "duration": 181.0},
                        {"artist": "Nirvana", "title": "Lithium", "duration": 257.0},
                        {"artist": "Nirvana", "title": "Lithium (Remastered)", "duration": 257.0},
                    ],
                )
                seen = []
                groups = dedupe.find_duplicates(lib, threshold=95, on_progress=lambda d, t: seen.append((d, t)))
                self.assertEqual(len(groups), 1)
                self.assertEqual({r["title"] for r in groups[0]}, {"Basket Case", "Basket Casee"})
                self.assertTrue(seen)
                self.assertEqual(seen[-1][0], seen[-1][1])

                cancel = threading.Event()
                cancel.set()
                cancelled_groups = dedupe.find_duplicates(lib, threshold=95, cancel=cancel)
                self.assertEqual(cancelled_groups, [])
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
