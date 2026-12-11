import base64
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

# Stub rapidfuzz/tkinter if not installed in test environment
if "rapidfuzz" not in sys.modules:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 0)
    sys.modules["rapidfuzz"] = rf

if "tkinter" not in sys.modules:
    tk = types.ModuleType("tkinter")
    tk.ttk = types.ModuleType("tkinter.ttk")
    tk.messagebox = types.ModuleType("tkinter.messagebox")
    tk.filedialog = types.ModuleType("tkinter.filedialog")
    tk.simpledialog = types.ModuleType("tkinter.simpledialog")
    sys.modules["tkinter"] = tk
    sys.modules["tkinter.ttk"] = tk.ttk
    sys.modules["tkinter.messagebox"] = tk.messagebox
    sys.modules["tkinter.filedialog"] = tk.filedialog
    sys.modules["tkinter.simpledialog"] = tk.simpledialog

from musiclib import importers, spotify_scrape
from musiclib.db import Library
from musiclib.ui.common import _import_summary


class TestSpotifyScrape(unittest.TestCase):
    def test_launch_browser_falls_back_through_channels(self):
        calls = []

        class FakeChromium:
            def launch(self, **opts):
                calls.append(opts)
                if opts.get("channel") == "msedge":
                    raise RuntimeError("msedge not found")
                return "FAKE_BROWSER"

        fake_pw = types.SimpleNamespace(chromium=FakeChromium())
        with mock.patch.object(spotify_scrape.os, "name", "nt"):
            browser, exc = spotify_scrape._launch_browser(fake_pw)

        self.assertEqual(browser, "FAKE_BROWSER")
        self.assertIsNone(exc)
        self.assertEqual(
            calls,
            [{"headless": True, "channel": "msedge"}, {"headless": True, "channel": "chrome"}],
        )

    def test_find_scroller_accepts_auto_and_overlay(self):
        self.assertIn("'auto'", spotify_scrape._FIND_SCROLLER_JS)
        self.assertIn("'overlay'", spotify_scrape._FIND_SCROLLER_JS)
        self.assertIn("'scroll'", spotify_scrape._FIND_SCROLLER_JS)

    def test_scrape_playlist_surfaces_browser_error(self):
        state = {
            "entities": {
                "items": {
                    "spotify:playlist:abc123": {
                        "name": "Big List",
                        "ownerV2": {"data": {"name": "Alex"}},
                        "content": {
                            "totalCount": 100,
                            "items": [
                                {
                                    "itemV2": {
                                        "data": {
                                            "uri": "spotify:track:t1",
                                            "name": "Song 1",
                                            "artists": {"items": [{"profile": {"name": "Artist 1"}}]},
                                        }
                                    }
                                }
                            ],
                        },
                    }
                }
            }
        }
        encoded = base64.b64encode(json.dumps(state).encode("utf-8")).decode("ascii")
        html = f'<script id="initialState" type="text/plain">{encoded}</script>'

        def fake_browser(url, total, errors=None):
            if errors is not None:
                errors.append("Could not launch Edge/Chrome/Chromium via Playwright: missing browser")
            return []

        with mock.patch.object(spotify_scrape, "_fetch_spotify_page", return_value=html), \
             mock.patch.object(spotify_scrape, "_scrape_playlist_tracks_in_browser", side_effect=fake_browser):
            res = spotify_scrape.scrape_playlist_tracks("https://open.spotify.com/playlist/abc123")

        self.assertEqual(len(res["tracks"]), 1)
        self.assertEqual(res["total_tracks"], 100)
        self.assertIn("missing browser", res["browser_error"])

    def test_import_summary_shows_browser_error_when_present(self):
        msg = _import_summary(
            {
                "playlist": "Músicas curtidas",
                "tracks": 35,
                "expected": 494,
                "browser_error": "Could not launch Edge/Chrome/Chromium via Playwright: Executable doesn't exist",
            },
            "spotify",
        )
        self.assertIn("35 of 494 songs", msg)
        self.assertIn("Executable doesn't exist", msg)
        self.assertIn("python -m playwright install chromium", msg)

        fallback_msg = _import_summary(
            {"playlist": "Mix", "tracks": 35, "expected": 494},
            "spotify",
        )
        self.assertIn("pip install playwright", fallback_msg)

    def test_import_spotify_forwards_browser_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(str(Path(tmp) / "t.db"))
            try:
                with mock.patch.object(
                    spotify_scrape,
                    "scrape_playlist_tracks",
                    return_value={
                        "name": "Mix",
                        "url": "https://open.spotify.com/playlist/abc",
                        "owner": "Alex",
                        "tracks": [{"artist": "A", "title": "B", "url": "u"}],
                        "total_tracks": 50,
                        "browser_error": "Timeout 30000ms exceeded",
                    },
                ):
                    out = importers.import_spotify(lib, "https://open.spotify.com/playlist/abc")
                self.assertEqual(out["browser_error"], "Timeout 30000ms exceeded")
            finally:
                lib.close()


    def test_scrape_album_url_and_intl_prefix(self):
        state = {
            "entities": {
                "items": {
                    "spotify:album:alb999": {
                        "name": "Construção",
                        "artists": {"items": [{"profile": {"name": "Chico Buarque"}}]},
                        "tracksV2": {
                            "totalCount": 2,
                            "items": [
                                {
                                    "track": {
                                        "uri": "spotify:track:t1",
                                        "name": "Deus lhe pague",
                                        "artists": {"items": [{"profile": {"name": "Chico Buarque"}}]},
                                        "duration": {"totalMilliseconds": 200000},
                                    }
                                },
                                {
                                    "track": {
                                        "uri": "spotify:track:t2",
                                        "name": "Cotidiano",
                                        "artists": {"items": []},
                                        "duration": {"totalMilliseconds": 170000},
                                    }
                                },
                            ],
                        },
                    }
                }
            }
        }
        encoded = base64.b64encode(json.dumps(state).encode("utf-8")).decode("ascii")
        html = f'<script id="initialState" type="text/plain">{encoded}</script>'
        with mock.patch.object(spotify_scrape, "_fetch_spotify_page", return_value=html):
            res = spotify_scrape.scrape_playlist_tracks("https://open.spotify.com/intl-pt/album/alb999?si=abc")

        self.assertEqual(res["name"], "Construção")
        self.assertEqual(res["owner"], "Chico Buarque")
        self.assertEqual(res["url"], "https://open.spotify.com/album/alb999")
        self.assertEqual(len(res["tracks"]), 2)
        self.assertEqual(res["tracks"][0]["title"], "Deus lhe pague")
        self.assertEqual(res["tracks"][1]["artist"], "Chico Buarque")

if __name__ == "__main__":
    unittest.main()
