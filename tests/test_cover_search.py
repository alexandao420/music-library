"""Tests for cover-art hashing, indexing, and exact/similar cover search."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

try:
    import rapidfuzz  # noqa: F401
except ImportError:
    _rf = types.ModuleType("rapidfuzz")
    _rf.fuzz = types.SimpleNamespace(token_set_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules.setdefault("rapidfuzz", _rf)

from musiclib import db
from musiclib.services import cover_search


class TestCoverSearch(unittest.TestCase):
    def test_dhash_distance_and_empty_cover(self):
        sha, dhash = cover_search.compute_cover_hashes(None)
        self.assertEqual(sha, "")
        self.assertIsNone(dhash)

        self.assertEqual(cover_search.dhash_distance("0000000000000000", "0000000000000000"), 0)
        self.assertEqual(cover_search.dhash_distance("0000000000000000", "0000000000000003"), 2)
        self.assertIsNone(cover_search.dhash_distance(None, "0000000000000000"))

    def test_index_and_find_exact_and_similar_covers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "t1.mp3"
            f2 = root / "t2.mp3"
            f3 = root / "t3.mp3"
            f4 = root / "t4.mp3"
            f5 = root / "t5.mp3"
            for f in (f1, f2, f3, f4, f5):
                f.write_bytes(b"audio")

            lib = db.Library(root / "lib.db")
            try:
                with lib.tx():
                    id1 = lib.upsert_track("Artist", "Track 1", local_path=str(f1))
                    id2 = lib.upsert_track("Artist", "Track 2", local_path=str(f2))
                    id3 = lib.upsert_track("Artist", "Track 3", local_path=str(f3))
                    id4 = lib.upsert_track("Other", "Track 4", local_path=str(f4))
                    id5 = lib.upsert_track("NoCover", "Track 5", local_path=str(f5))

                covers = {
                    str(f1): b"cover-album-A",
                    str(f2): b"cover-album-A",          # exact match
                    str(f3): b"cover-album-A-recomp",   # similar dHash
                    str(f4): b"cover-album-B",          # different dHash
                    str(f5): None,                      # no cover
                }
                dhashes = {
                    b"cover-album-A": "1111222233334444",
                    b"cover-album-A-recomp": "1111222233334445",  # Hamming distance = 1
                    b"cover-album-B": "ffffffff00000000",         # far away
                }

                with mock.patch.object(cover_search.tags, "read_cover", side_effect=lambda p: covers[str(p)]), \
                     mock.patch.object(cover_search, "compute_dhash", side_effect=lambda b: dhashes.get(b)):
                    res1 = cover_search.index_cover_hashes(lib)
                    self.assertEqual(res1["checked"], 5)
                    self.assertEqual(res1["with_cover"], 4)
                    self.assertEqual(res1["no_cover"], 1)
                    self.assertEqual(cover_search.count_unindexed_covers(lib), 0)

                    # Second run skips all already-indexed tracks (including no-cover "")
                    res2 = cover_search.index_cover_hashes(lib)
                    self.assertEqual(res2["checked"], 0)

                    # Search including similar covers
                    info, matches = cover_search.find_matching_covers(lib, id1, include_similar=True)
                    self.assertTrue(info["has_cover"])
                    self.assertEqual([m["track_id"] for m in matches], [id1, id2, id3])
                    self.assertEqual(matches[0]["match_type"], "Exact")
                    self.assertEqual(matches[1]["match_type"], "Exact")
                    self.assertEqual(matches[2]["match_type"], "Similar (1 bit)")

                    # Search exact-only
                    _, exact_only = cover_search.find_matching_covers(lib, id1, include_similar=False)
                    self.assertEqual([m["track_id"] for m in exact_only], [id1, id2])

                    # Track with no cover returns empty
                    info_none, matches_none = cover_search.find_matching_covers(lib, id5)
                    self.assertFalse(info_none["has_cover"])
                    self.assertEqual(matches_none, [])
                    self.assertNotIn(id4, [m["track_id"] for m in matches])
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
