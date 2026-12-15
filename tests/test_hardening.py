"""Tests for Phase 1 & 2 hardening: DB integrity, logging, and download robustness."""
from __future__ import annotations

import logging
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

from musiclib import db, download, log
from musiclib.normalize import track_key


class TestDbHardening(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "lib.db"
        self.lib = db.Library(self.db_path)

    def tearDown(self):
        self.lib.close()
        self._tmp.cleanup()

    def test_busy_timeout_is_configured(self):
        timeout = self.lib.conn.execute("PRAGMA busy_timeout").fetchone()[0]
        self.assertGreaterEqual(int(timeout), 15000)

    def test_merge_tracks_preserves_added_at_when_drop_is_none(self):
        with self.lib.tx():
            keep_id = self.lib.upsert_track("Queen", "Bohemian Rhapsody")
            drop_id = self.lib.upsert_track("Queen", "Bohemian Rhapsody Alt")
            self.assertNotEqual(keep_id, drop_id)
            self.lib.conn.execute("UPDATE tracks SET added_at=1700000000, last_played=1700001000, play_count=3 WHERE id=?", (keep_id,))
            self.lib.conn.execute("UPDATE tracks SET added_at=NULL, last_played=NULL, play_count=2 WHERE id=?", (drop_id,))

        # Called outside an explicit tx() — must commit atomically on its own
        self.lib.merge_tracks(keep_id, drop_id)

        # Verify persisted via a fresh connection
        fresh = db.Library(self.db_path)
        try:
            row = fresh.conn.execute("SELECT * FROM tracks WHERE id=?", (keep_id,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["added_at"], 1700000000)
            self.assertEqual(row["last_played"], 1700001000)
            self.assertEqual(row["play_count"], 5)
            self.assertIsNone(fresh.conn.execute("SELECT * FROM tracks WHERE id=?", (drop_id,)).fetchone())
        finally:
            fresh.close()

    def test_merge_tracks_takes_earliest_added_at_and_fills_metadata(self):
        with self.lib.tx():
            keep_id = self.lib.upsert_track("Dire Straits", "Sultans of Swing")
            drop_id = self.lib.upsert_track("Dire Straits", "Sultans Of Swing Alt")
            self.assertNotEqual(keep_id, drop_id)
            self.lib.conn.execute(
                "UPDATE tracks SET added_at=1700005000, album='Dire Straits', year='', genre=NULL, track_number=NULL WHERE id=?",
                (keep_id,),
            )
            self.lib.conn.execute(
                "UPDATE tracks SET added_at=1600000000, album='Other Album', year='1978', genre='Rock', track_number='6' WHERE id=?",
                (drop_id,),
            )

        self.lib.merge_tracks(keep_id, drop_id)
        row = self.lib.conn.execute("SELECT * FROM tracks WHERE id=?", (keep_id,)).fetchone()
        self.assertEqual(row["added_at"], 1600000000)
        self.assertEqual(row["album"], "Dire Straits")  # keep's non-empty album preserved
        self.assertEqual(row["year"], "1978")
        self.assertEqual(row["genre"], "Rock")
        self.assertEqual(row["track_number"], "6")

    def test_update_track_metadata_syncs_key_and_detects_collision(self):
        with self.lib.tx():
            t1 = self.lib.upsert_track("Pink Floyd", "Time")
            t2 = self.lib.upsert_track("Pink Floyd", "Money")

        surviving = self.lib.update_track_metadata(
            t1, artist="Pink Floyd", title="Breathe", album="DSOTM", year="1973", genre="Rock", track_number="2"
        )
        self.assertEqual(surviving, t1)
        row = self.lib.conn.execute("SELECT * FROM tracks WHERE id=?", (t1,)).fetchone()
        self.assertEqual(row["title"], "Breathe")
        self.assertEqual(row["key"], track_key("Pink Floyd", "Breathe"))
        self.assertEqual(row["album"], "DSOTM")
        self.assertEqual(row["year"], "1973")
        self.assertEqual(row["genre"], "Rock")
        self.assertEqual(row["track_number"], "2")

        # Positional dict form (as called by ui/tag_editor.py)
        surviving2 = self.lib.update_track_metadata(t1, {"album": "Dark Side", "year": "1973"})
        self.assertEqual(surviving2, t1)
        row_dict = self.lib.conn.execute("SELECT album, year FROM tracks WHERE id=?", (t1,)).fetchone()
        self.assertEqual(row_dict["album"], "Dark Side")
        self.assertEqual(row_dict["year"], "1973")

        # Collision raises ValueError by default and does not desync key
        with self.assertRaises(ValueError):
            self.lib.update_track_metadata(t1, artist="Pink Floyd", title="Money")
        row_after = self.lib.conn.execute("SELECT title, key FROM tracks WHERE id=?", (t1,)).fetchone()
        self.assertEqual(row_after["title"], "Breathe")
        self.assertEqual(row_after["key"], track_key("Pink Floyd", "Breathe"))

        conflict = self.lib.find_metadata_conflict(t1, {"artist": "Pink Floyd", "title": "Money"})
        self.assertIsNotNone(conflict)
        self.assertEqual(conflict["id"], t2)
        self.assertIsNone(self.lib.find_metadata_conflict(t1, {"artist": "Pink Floyd", "title": "Echoes"}))

        # Collision with merge_on_conflict=True merges into existing track
        merged_id = self.lib.update_track_metadata(t1, artist="Pink Floyd", title="Money", merge_on_conflict=True)
        self.assertEqual(merged_id, t2)
        self.assertIsNone(self.lib.conn.execute("SELECT id FROM tracks WHERE id=?", (t1,)).fetchone())
        merged_row = self.lib.conn.execute("SELECT * FROM tracks WHERE id=?", (t2,)).fetchone()
        self.assertEqual(merged_row["album"], "Dark Side")


class TestLoggingHardening(unittest.TestCase):
    def test_setup_logging_writes_rotating_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "musiclib.log"
            root_logger = logging.getLogger("musiclib")
            try:
                created = log.setup_logging(path=target, level=logging.DEBUG)
                self.assertEqual(created, target)
                logger = log.get_logger("test_hardening")
                logger.info("hardening-log-sentinel")
                for h in root_logger.handlers:
                    h.flush()
                text = target.read_text(encoding="utf-8")
                self.assertIn("hardening-log-sentinel", text)
                self.assertIn("musiclib.test_hardening", text)
            finally:
                for h in list(root_logger.handlers):
                    root_logger.removeHandler(h)
                    try:
                        h.close()
                    except Exception:
                        pass


class TestDownloadHardening(unittest.TestCase):
    def test_update_failed_log_is_atomic_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            failed = Path(tmp) / "failed_downloads.json"
            download._update_failed_log(
                failed,
                attempted_keys=set(),
                failures=[{"artist": "A", "title": "One", "error": "403"}],
            )
            self.assertEqual(len(download.load_failed(failed)), 1)

            # Retry "A - One" (succeeds) while "B - Two" fails
            download._update_failed_log(
                failed,
                attempted_keys={track_key("A", "One")},
                failures=[{"artist": "B", "title": "Two", "error": "timeout"}],
            )
            entries = download.load_failed(failed)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["title"], "Two")
            # No leftover temp files
            leftovers = [p for p in Path(tmp).iterdir() if ".tmp." in p.name]
            self.assertEqual(leftovers, [])

    def test_fetch_respects_audio_format_and_quality(self):
        captured = {}

        class FakeYDL:
            def __init__(self, opts):
                captured["opts"] = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def download(self, urls):
                captured["urls"] = urls

        fake_mod = types.SimpleNamespace(YoutubeDL=FakeYDL)
        row = {"artist": "Artist", "title": "Song", "youtube_url": "https://youtu.be/abc"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("sys.modules", {"yt_dlp": fake_mod}):
            download._fetch(row, Path(tmp), "Artist - Song", (None, None), False, True,
                            audio_format="opus", audio_quality="0")
            pp = captured["opts"]["postprocessors"][0]
            self.assertEqual(pp["preferredcodec"], "opus")
            self.assertEqual(pp["preferredquality"], "0")

            captured.clear()
            download._fetch(row, Path(tmp), "Artist - Song", (None, None), True, True,
                            audio_format="best", audio_quality="320")
            self.assertNotIn("postprocessors", captured["opts"])

    def test_download_track_writes_full_metadata_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            row = {
                "artist": "Novos Baianos",
                "title": "Preta Pretinha",
                "album": "Acabou Chorare",
                "year": "1972",
                "genre": "MPB",
                "track_number": "2",
                "youtube_url": "https://youtu.be/xyz",
            }
            stem = download.safe_filename(download._label(row))

            def fake_fetch(r, d, s, attempt, embed_art, strict_match, audio_format="mp3", audio_quality="192"):
                (d / f"{s}.{audio_format}").write_bytes(b"fake-audio")

            with mock.patch.object(download, "_fetch", side_effect=fake_fetch), \
                 mock.patch.object(download.tag_lookup, "write_tags_and_cover") as mock_write:
                out = download.download_track(row, dest, audio_format="mp3", audio_quality="320")
                self.assertTrue(out.endswith(f"{stem}.mp3"))
                mock_write.assert_called_once()
                _, meta = mock_write.call_args[0]
                self.assertEqual(meta["album"], "Acabou Chorare")
                self.assertEqual(meta["year"], "1972")
                self.assertEqual(meta["genre"], "MPB")
                self.assertEqual(meta["track_number"], "2")


if __name__ == "__main__":
    unittest.main()
