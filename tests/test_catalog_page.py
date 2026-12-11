import sys
import types
import unittest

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


class CatalogPageTests(unittest.TestCase):
    def setUp(self):
        self.tracks = [
            {
                "id": 1, "artist": "Pink Floyd", "title": "Dogs",
                "album": "Animals", "year": "1977", "track_number": "2/5",
                "local_path": "/music/dogs.mp3", "duration": 1020, "play_count": 3,
            },
            {
                "id": 2, "artist": "Pink Floyd", "title": "Pigs on the Wing 1",
                "album": "Animals", "year": "1977", "track_number": "1",
                "local_path": "/music/pigs1.mp3", "duration": 85, "play_count": 1,
            },
            {
                "id": 3, "artist": "Pink Floyd", "title": "Shine On",
                "album": "Wish You Were Here", "year": "1975", "track_number": "1",
                "local_path": None, "duration": 810, "play_count": 0,
            },
            {
                "id": 4, "artist": "Chico Science", "title": "A Cidade",
                "album": "", "year": "", "track_number": "",
                "local_path": "/music/cidade.mp3", "duration": 280, "play_count": 5,
            },
        ]

    def test_artist_tree_hierarchy_and_sorting(self):
        tree = build_artist_tree(self.tracks)
        self.assertEqual([a["name"] for a in tree], ["Chico Science", "Pink Floyd"])
        pf = tree[1]
        self.assertEqual([alb["name"] for alb in pf["albums"]], ["Wish You Were Here", "Animals"])
        animals_titles = [t["title"] for t in pf["albums"][1]["tracks"]]
        self.assertEqual(animals_titles, ["Pigs on the Wing 1", "Dogs"])

    def test_album_list_and_filters(self):
        albums = build_album_list(self.tracks, show="local")
        names = [a["album"] for a in albums]
        self.assertEqual(names, ["(No Album)", "Animals"])

        filtered = build_album_list(self.tracks, text="wish")
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["album"], "Wish You Were Here")


if __name__ == "__main__":
    unittest.main()
