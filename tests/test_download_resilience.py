import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

if "rapidfuzz" not in sys.modules:
    from difflib import SequenceMatcher

    rf_mod = types.ModuleType("rapidfuzz")
    fuzz_mod = types.ModuleType("rapidfuzz.fuzz")

    def _ratio(a, b, score_cutoff=0):
        s = SequenceMatcher(None, a, b).ratio() * 100.0
        return s if s >= score_cutoff else 0.0

    fuzz_mod.token_sort_ratio = lambda a, b, score_cutoff=0: _ratio(
        " ".join(sorted(a.split())), " ".join(sorted(b.split())), score_cutoff
    )
    fuzz_mod.token_set_ratio = fuzz_mod.token_sort_ratio
    rf_mod.fuzz = fuzz_mod
    sys.modules["rapidfuzz"] = rf_mod
    sys.modules["rapidfuzz.fuzz"] = fuzz_mod

from musiclib import download, resolver


class TestDownloadResilience(unittest.TestCase):
    def test_clean_query_strips_release_noise(self):
        self.assertEqual(
            resolver.clean_query("Pink Floyd", "Comfortably Numb (2011 Remastered Version) [Official Audio]"),
            "Pink Floyd Comfortably Numb",
        )
        self.assertEqual(
            resolver.clean_query("Artist feat. Guest", "Song Name ft. Other"),
            "Artist Song Name",
        )

    def test_find_best_url_retries_with_cleaned_query(self):
        row = {"artist": "Pink Floyd", "title": "Time (2011 Remastered)", "duration": 413}
        calls = []

        def fake_search(_row, n=8, ydl_opts=None, *, query_override=None):
            calls.append((n, query_override))
            if query_override is None:
                return []
            return [{"id": "abc123", "title": "Pink Floyd Time", "duration": 413, "channel": "Pink Floyd - Topic"}]

        with mock.patch.object(resolver, "search_youtube", side_effect=fake_search):
            url = resolver.find_best_url(row)
        self.assertEqual(url, "https://www.youtube.com/watch?v=abc123")
        self.assertEqual(calls, [(8, None), (12, "Pink Floyd Time")])

    def test_fetch_falls_back_to_search_on_dead_saved_url(self):
        row = {"artist": "A", "title": "B", "duration": 180, "youtube_url": "https://www.youtube.com/watch?v=dead"}
        tried_urls = []

        class FakeYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def download(self, urls):
                tried_urls.append(urls[0])
                if urls[0].endswith("dead"):
                    raise RuntimeError("Video unavailable")

        fake_yt_dlp = types.ModuleType("yt_dlp")
        fake_yt_dlp.YoutubeDL = FakeYDL
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(sys.modules, {"yt_dlp": fake_yt_dlp}), \
             mock.patch.object(resolver, "find_best_url", return_value="https://www.youtube.com/watch?v=live"):
            download._fetch(row, Path(tmp), "A - B", (None, None), False, True)
        self.assertEqual(
            tried_urls,
            ["https://www.youtube.com/watch?v=dead", "https://www.youtube.com/watch?v=live"],
        )

    def test_is_dead_video_error_and_reason_mapping(self):
        self.assertTrue(download._is_dead_video_error("ERROR: Private video"))
        self.assertTrue(download._is_dead_video_error("This video is not available"))
        self.assertFalse(download._is_dead_video_error("HTTP Error 429: Too Many Requests"))
        self.assertIn("rate limit", download.failure_reason("HTTP Error 429: Too Many Requests"))
        self.assertIn("format unavailable", download.failure_reason("Requested format is not available"))



    def test_search_youtube_falls_back_to_cli_when_api_returns_empty(self):
        fake_yt_dlp = mock.MagicMock()
        fake_ydl = fake_yt_dlp.YoutubeDL.return_value.__enter__.return_value
        fake_ydl.extract_info.return_value = {"entries": []}
        cli_entries = [{"id": "vhKpWSphFpw", "title": "blink-182 - Fuck A Dog (Official Visualizer)"}]
        with mock.patch.dict("sys.modules", {"yt_dlp": fake_yt_dlp}),              mock.patch.object(resolver, "_search_via_cli", return_value=cli_entries) as m_cli:
            out = resolver.search_youtube({"artist": "blink-182", "title": "Fuck A Dog"}, n=3)
        self.assertEqual(out, cli_entries)
        m_cli.assert_called_once()


if __name__ == "__main__":
    unittest.main()
