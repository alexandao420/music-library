import importlib.util
import sys
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

if "rapidfuzz" not in sys.modules and importlib.util.find_spec("rapidfuzz") is None:
    rf_stub = types.ModuleType("rapidfuzz")
    fuzz_stub = types.ModuleType("rapidfuzz.fuzz")
    fuzz_stub.token_sort_ratio = lambda a, b, **kw: 100 if a == b else 50
    rf_stub.fuzz = fuzz_stub
    sys.modules["rapidfuzz"] = rf_stub
    sys.modules["rapidfuzz.fuzz"] = fuzz_stub

from musiclib import db, tag_lookup, tool_history


class TestLookupResilience(unittest.TestCase):
    def setUp(self):
        tag_lookup._meta_cache.clear()
        tag_lookup._itunes_cooldown_until = 0.0

    def test_itunes_403_triggers_cooldown_and_falls_back_to_musicbrainz(self):
        mb_hit = {"artist": "Tim Maia", "title": "Pecado capital", "album": "O descobridor dos sete mares", "year": "1993", "source": "MusicBrainz"}
        err_403 = urllib.error.HTTPError("https://itunes.apple.com", 403, "Forbidden", {}, None)
        with mock.patch.object(tag_lookup, "lookup_itunes", side_effect=err_403) as m_it, \
             mock.patch.object(tag_lookup, "lookup_musicbrainz", return_value=mb_hit) as m_mb:
            r1 = tag_lookup.lookup_metadata("Tim Maia", "Pecado Capital")
            r2 = tag_lookup.lookup_metadata("Tim Maia", "Azul da Cor do Mar")
        self.assertEqual(r1["source"], "MusicBrainz")
        self.assertEqual(r2["source"], "MusicBrainz")
        self.assertEqual(m_it.call_count, 1)  # second call skipped iTunes due to cooldown
        self.assertEqual(m_mb.call_count, 2)

    def test_tool_history_never_downgrades_verified_to_unmatched(self):
        with tempfile.TemporaryDirectory() as td:
            lib = db.Library(str(Path(td) / "lib.db"))
            try:
                tool_history.mark_statuses(lib, "fix_tags", [(1, "verified:iTunes")])
                tool_history.mark_statuses(lib, "fix_tags", [(1, "unmatched")])
                self.assertEqual(tool_history.status_map(lib, "fix_tags")[1], "verified:iTunes")
                tool_history.mark_statuses(lib, "fix_tags", [(1, "local_only")])
                self.assertEqual(tool_history.status_map(lib, "fix_tags")[1], "verified:iTunes")
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
