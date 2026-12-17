import sys
import types
import unittest

try:
    import rapidfuzz  # noqa: F401
except ImportError:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules["rapidfuzz"] = rf

try:
    import tkinter  # noqa: F401
except ImportError:
    tk = types.ModuleType("tkinter")
    sys.modules["tkinter"] = tk
    for sub in ("ttk", "messagebox", "filedialog", "simpledialog"):
        m = types.ModuleType(f"tkinter.{sub}")
        setattr(tk, sub, m)
        sys.modules[f"tkinter.{sub}"] = m

from musiclib.catalog_page import build_album_list, build_artist_tree


def _row(**kw):
    base = {
        "id": 1,
        "artist": "Dire Straits",
        "title": "Sultans of Swing",
        "album": "Dire Straits",
        "year": "1978",
        "genre": "Rock",
        "track_number": "6",
        "duration": 348,
        "local_path": "/music/sultans.mp3",
        "play_count": 0,
    }
    base.update(kw)
    return base


class TestMetadataFilters(unittest.TestCase):
    def setUp(self):
        self.tracks = [
            _row(id=1, artist="Dire Straits", album="Dire Straits", year="1978", genre="Rock", title="Sultans of Swing"),
            _row(id=2, artist="", album="Rare", year="1985", genre="Pop", title="Mystery Track"),
            _row(id=3, artist="Chico Buarque", album="", year="1971", genre="MPB", title="Construção"),
            _row(id=4, artist="Legião Urbana", album="Dois", year="", genre="Rock", title="Eduardo e Mônica"),
            _row(id=5, artist="Daft Punk", album="Discovery", year="2001", genre="", title="One More Time"),
        ]

    def test_missing_metadata_filters(self):
        complete = build_artist_tree(self.tracks, metadata="complete")
        complete_titles = [t["title"] for a in complete for t in a["tracks"]]
        self.assertEqual(sorted(complete_titles), ["One More Time", "Sultans of Swing"])

        complete_albums = build_album_list(self.tracks, metadata="complete")
        self.assertEqual(sorted(a["album"] for a in complete_albums), ["Dire Straits", "Discovery"])

        any_missing = build_artist_tree(self.tracks, metadata="missing_any")
        titles = [t["title"] for a in any_missing for t in a["tracks"]]
        self.assertEqual(sorted(titles), ["Construção", "Eduardo e Mônica", "Mystery Track"])

        no_artist = build_artist_tree(self.tracks, metadata="no_artist")
        self.assertEqual([a["name"] for a in no_artist], ["(Unknown Artist)"])

        no_album = build_album_list(self.tracks, metadata="no_album")
        self.assertEqual([a["album"] for a in no_album], ["(No Album)"])

        no_year = build_album_list(self.tracks, metadata="no_year")
        self.assertEqual([a["album"] for a in no_year], ["Dois"])

        no_genre = build_album_list(self.tracks, metadata="no_genre")
        self.assertEqual([a["album"] for a in no_genre], ["Discovery"])

    def test_genre_and_year_filters(self):
        rock = build_album_list(self.tracks, genre="rock")
        self.assertEqual(sorted(a["album"] for a in rock), ["Dire Straits", "Dois"])

        y1978 = build_artist_tree(self.tracks, year="1978")
        self.assertEqual([a["name"] for a in y1978], ["Dire Straits"])

        rock_78 = build_album_list(self.tracks, genre="Rock", year="1978")
        self.assertEqual([a["album"] for a in rock_78], ["Dire Straits"])


if __name__ == "__main__":
    unittest.main()
