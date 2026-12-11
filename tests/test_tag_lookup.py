import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

if "rapidfuzz" not in sys.modules:
    rf = types.ModuleType("rapidfuzz")
    def _ratio(a, b):
        return 100 if a == b else 0
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=_ratio)
    sys.modules["rapidfuzz"] = rf

tk = sys.modules.get("tkinter")
if tk is None:
    tk = types.ModuleType("tkinter")
    sys.modules["tkinter"] = tk
for sub in ("ttk", "messagebox", "filedialog", "simpledialog"):
    if not hasattr(tk, sub):
        m = types.ModuleType(f"tkinter.{sub}")
        setattr(tk, sub, m)
        sys.modules[f"tkinter.{sub}"] = m

from musiclib import tag_lookup
from musiclib.db import Library


class TestTagLookup(unittest.TestCase):
    def setUp(self):
        tag_lookup._meta_cache.clear()

    def test_lookup_itunes_and_musicbrainz_fallback(self):
        itunes_payload = {
            "results": [
                {
                    "artistName": "Dire Straits",
                    "trackName": "Sultans of Swing",
                    "collectionName": "Dire Straits",
                    "releaseDate": "1978-10-07T07:00:00Z",
                    "primaryGenreName": "Rock",
                    "trackNumber": 6,
                    "artworkUrl100": "https://example.com/100x100bb.jpg",
                }
            ]
        }
        with mock.patch.object(tag_lookup, "_get_json", return_value=itunes_payload):
            res = tag_lookup.lookup_metadata("Dire Straits", "Sultans of Swing")
        self.assertIsNotNone(res)
        self.assertEqual(res["album"], "Dire Straits")
        self.assertEqual(res["year"], "1978")
        self.assertEqual(res["genre"], "Rock")
        self.assertEqual(res["track_number"], "6")
        self.assertIn("600x600bb", res["cover_url"])
        self.assertEqual(res["source"], "iTunes")

        tag_lookup._meta_cache.clear()
        mb_payload = {
            "recordings": [
                {
                    "title": "Construção",
                    "artist-credit": [{"name": "Chico Buarque"}],
                    "releases": [{"id": "rel-123", "title": "Construção", "date": "1971-01-01"}],
                    "tags": [{"name": "mpb"}],
                }
            ]
        }
        with mock.patch.object(tag_lookup, "lookup_itunes", return_value=None), \
             mock.patch.object(tag_lookup, "_get_json", return_value=mb_payload):
            mb = tag_lookup.lookup_metadata("Chico Buarque", "Construção")
        self.assertIsNotNone(mb)
        self.assertEqual(mb["album"], "Construção")
        self.assertEqual(mb["year"], "1971")
        self.assertEqual(mb["genre"], "Mpb")
        self.assertIn("rel-123", mb["cover_url"])

    def test_autofill_library_tags_updates_tracks_and_formats_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "Dire Straits - Sultans of Swing.mp3"
            audio.write_bytes(b"fake")
            lib = Library(str(Path(tmp) / "lib.db"))
            with lib.tx():
                lib.upsert_track("Dire Straits", "Sultans of Swing", local_path=str(audio))

            fake_meta = {
                "artist": "Dire Straits",
                "title": "Sultans of Swing",
                "album": "Dire Straits",
                "year": "1978",
                "genre": "Rock",
                "track_number": "6",
                "cover_url": "",
                "source": "iTunes",
            }
            with mock.patch.object(tag_lookup, "lookup_metadata", return_value=fake_meta), \
                 mock.patch.object(tag_lookup, "write_tags_and_cover", return_value=["album", "date", "genre"]):
                summary = tag_lookup.autofill_library_tags(lib, fetch_cover=False)
            lib.close()

            self.assertEqual(summary["checked"], 1)
            self.assertEqual(summary["updated"], 1)
            text = tag_lookup.format_autofill_summary(summary)
            self.assertIn("Updated: 1", text)


if __name__ == "__main__":
    unittest.main()
