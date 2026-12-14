import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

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

from musiclib import tag_fixer, tag_lookup
from musiclib.db import Library


class TestTagFixer(unittest.TestCase):
    def test_clean_and_guess_from_path_and_parent_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            song = root / "Pink Floyd" / "Dark Side" / "01 - Time (Official Audio) [320kbps].mp3"
            song.parent.mkdir(parents=True)
            song.write_bytes(b"mp3")

            row = {"artist": "Unknown Artist", "title": "01 - Time (Official Audio)", "local_path": str(song)}
            artist, title = tag_fixer.guess_from_row_and_path(row)
            self.assertEqual(artist, "Pink Floyd")
            self.assertEqual(title, "Time")

            row_num = {"artist": "04", "title": "04 - Alagados", "local_path": str(song)}
            a2, t2 = tag_fixer.guess_from_row_and_path(row_num)
            self.assertEqual(a2, "Pink Floyd")
            self.assertEqual(t2, "Alagados")

            row_pref = {"artist": "01. Chico Buarque", "title": "Construção", "local_path": str(song)}
            a3, t3 = tag_fixer.guess_from_row_and_path(row_pref)
            self.assertEqual(a3, "Chico Buarque")
            self.assertEqual(t3, "Construção")


    def test_lookup_acoustid_parses_best_recording(self):
        payload = {
            "status": "ok",
            "results": [
                {
                    "score": 0.94,
                    "recordings": [
                        {
                            "title": "Sultans of Swing",
                            "artists": [{"name": "Dire Straits"}],
                            "releasegroups": [{"title": "Dire Straits"}],
                        }
                    ],
                }
            ],
        }
        fake_resp = mock.MagicMock()
        fake_resp.__enter__.return_value = io.BytesIO(json.dumps(payload).encode("utf-8"))
        with mock.patch.object(tag_fixer, "_fpcalc_compressed", return_value=(348, "AQAA...")), \
             mock.patch("urllib.request.urlopen", return_value=fake_resp):
            res = tag_fixer.lookup_acoustid("song.mp3", "test-key")

        self.assertIsNotNone(res)
        self.assertEqual(res["artist"], "Dire Straits")
        self.assertEqual(res["title"], "Sultans of Swing")
        self.assertEqual(res["album"], "Dire Straits")
        self.assertEqual(res["source"], "AcoustID")

    def test_plan_fixes_uses_acoustid_and_swapped_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f1 = root / "Track 01.mp3"
            f2 = root / "Bohemian Rhapsody - Queen.mp3"
            f1.write_bytes(b"a")
            f2.write_bytes(b"b")

            rows = [
                {"id": 1, "artist": "Unknown", "title": "Track 01", "local_path": str(f1)},
                {"id": 2, "artist": "Bohemian Rhapsody", "title": "Queen", "local_path": str(f2)},
            ]

            def fake_aid(path, key):
                if Path(path).name == "Track 01.mp3":
                    return {
                        "artist": "Legião Urbana",
                        "title": "Tempo Perdido",
                        "album": "Dois",
                        "year": "1986",
                        "genre": "",
                        "track_number": "",
                        "cover_url": "",
                        "source": "AcoustID",
                        "score": 0.95,
                    }
                return None

            def fake_online(artist, title):
                if artist == "Queen" and title == "Bohemian Rhapsody":
                    return {
                        "artist": "Queen",
                        "title": "Bohemian Rhapsody",
                        "album": "A Night at the Opera",
                        "year": "1975",
                        "genre": "Rock",
                        "track_number": "11",
                        "cover_url": "",
                        "source": "iTunes",
                    }
                if artist == "Legião Urbana" and title == "Tempo Perdido":
                    return {
                        "artist": "Legião Urbana",
                        "title": "Tempo Perdido",
                        "album": "Dois",
                        "year": "1986",
                        "genre": "Rock",
                        "track_number": "4",
                        "cover_url": "",
                        "source": "iTunes",
                    }
                return None

            with mock.patch.object(tag_fixer, "lookup_acoustid", side_effect=fake_aid), \
                 mock.patch.object(tag_lookup, "lookup_metadata", side_effect=fake_online):
                props = tag_fixer.plan_fixes(rows, acoustid_key="k", use_acoustid=True, use_online=True)

            self.assertEqual(len(props), 2)
            self.assertEqual(props[0]["new_artist"], "Legião Urbana")
            self.assertEqual(props[0]["new_title"], "Tempo Perdido")
            self.assertEqual(props[0]["new_genre"], "Rock")
            self.assertEqual(props[0]["new_filename"], "Legião Urbana - Tempo Perdido.mp3")
            self.assertEqual(props[0]["source"], "AcoustID")

            self.assertEqual(props[1]["new_artist"], "Queen")
            self.assertEqual(props[1]["new_title"], "Bohemian Rhapsody")
            self.assertEqual(props[1]["new_filename"], "Queen - Bohemian Rhapsody.mp3")

    def test_apply_fixes_writes_tags_renames_and_updates_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f1 = root / "Track 01.mp3"
            f1.write_bytes(b"audio")
            lib = Library(str(root / "lib.db"))
            with lib.tx():
                tid = lib.upsert_track("Unknown", "Track 01", local_path=str(f1))

            prop = {
                "track_id": tid,
                "local_path": str(f1),
                "new_artist": "Dire Straits",
                "new_title": "Sultans of Swing",
                "new_album": "Dire Straits",
                "new_year": "1978",
                "new_genre": "Rock",
                "new_track_number": "6",
                "cover_url": "",
                "new_filename": "Dire Straits - Sultans of Swing.mp3",
            }
            with mock.patch.object(tag_fixer, "_write_tags_overwrite", return_value=True):
                res = tag_fixer.apply_fixes(lib, [prop], write_tags=True, rename_files=True, fetch_cover=False)

            row = lib.conn.execute("SELECT artist, title, local_path FROM tracks WHERE id=?", (tid,)).fetchone()
            lib.close()

            self.assertEqual(res["applied"], 1)
            self.assertEqual(res["tags_written"], 1)
            self.assertEqual(res["renamed"], 1)
            self.assertEqual(res["failed"], [])
            self.assertEqual(row["artist"], "Dire Straits")
            self.assertEqual(row["title"], "Sultans of Swing")
            expected = root / "Dire Straits - Sultans of Swing.mp3"
            self.assertTrue(expected.is_file())
            self.assertEqual(Path(row["local_path"]), expected)
            self.assertEqual(len(res["details"]), 1)
            summary = tag_fixer.format_fix_summary(res)
            self.assertIn("Updated in library: 1", summary)
            self.assertIn("Dire Straits - Sultans of Swing", summary)



    def test_guess_splits_artist_title_inside_title_and_auto_fix_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "music" / "songs"
            root.mkdir(parents=True)
            a, t = tag_fixer.guess_from_row_and_path(
                {"artist": "Unknown", "title": "01 - Cássia Eller - Malandragem (Official Video)", "local_path": str(root / "track.mp3")}
            )
            self.assertEqual((a, t), ("Cássia Eller", "Malandragem"))

            self.assertTrue(tag_fixer.is_high_confidence({"source": "iTunes", "score": 1.0}))
            self.assertTrue(tag_fixer.is_high_confidence({"source": "AcoustID", "score": 0.85}))
            self.assertFalse(tag_fixer.is_high_confidence({"source": "AcoustID", "score": 0.55}))

            f_good = root / "01 - Track.mp3"
            f_low = root / "02 - Mystery.mp3"
            f_good.write_bytes(b"mp3a")
            f_low.write_bytes(b"mp3b")

            lib = Library(str(root / "lib.db"))
            try:
                with lib.tx():
                    id1 = lib.upsert_track("Unknown", "01 - Track", local_path=str(f_good))
                    id2 = lib.upsert_track("Unknown", "02 - Mystery", local_path=str(f_low))
                rows = [
                    {"id": id1, "artist": "Unknown", "title": "01 - Track", "local_path": str(f_good)},
                    {"id": id2, "artist": "Unknown", "title": "02 - Mystery", "local_path": str(f_low)},
                ]

                def fake_aid(path, _key):
                    if Path(path).name == "01 - Track.mp3":
                        return {
                            "artist": "Legião Urbana", "title": "Tempo Perdido",
                            "album": "Dois", "year": "1986", "genre": "Rock",
                            "track_number": "1", "cover_url": "", "source": "AcoustID", "score": 0.92,
                        }
                    return {
                        "artist": "Guess", "title": "Low",
                        "album": "", "year": "", "genre": "",
                        "track_number": "", "cover_url": "", "source": "AcoustID", "score": 0.55,
                    }

                statuses = []
                fixed = []
                with mock.patch.object(tag_fixer, "lookup_acoustid", side_effect=fake_aid),                      mock.patch.object(tag_lookup, "lookup_metadata", return_value=None),                      mock.patch.object(tag_fixer, "_write_tags_overwrite", return_value=True):
                    res = tag_fixer.auto_fix_tracks(
                        lib, rows, acoustid_key="k", use_acoustid=True, use_online=False,
                        on_fixed=lambda p, d: fixed.append(p["track_id"]),
                        on_status=lambda tid, st: statuses.append((tid, st)),
                    )
                self.assertEqual(res["analyzed"], 2)
                self.assertEqual(res["applied"], 1)
                self.assertEqual(res["skipped_low_conf"], 1)
                self.assertEqual(fixed, [id1])
                self.assertEqual(statuses, [(id1, "verified:AcoustID"), (id2, "verified:AcoustID")])
                self.assertTrue((root / "Legião Urbana - Tempo Perdido.mp3").is_file())
            finally:
                lib.close()


    def test_sync_db_tags_from_files_populates_empty_album_year_genre(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f1 = root / "song1.mp3"
            f1.write_bytes(b"mp3")
            lib = Library(str(root / "lib.db"))
            try:
                existing = {r["name"] for r in lib.conn.execute("PRAGMA table_info(tracks)")}
                with lib.tx():
                    for col in ("album", "year", "genre", "track_number"):
                        if col not in existing:
                            lib.conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
                    tid = lib.upsert_track("Artist", "Song", local_path=str(f1))
                with mock.patch.object(
                    tag_fixer,
                    "_read_file_tags",
                    return_value={
                        "artist": "Artist", "title": "Song",
                        "album": "Best Album", "year": "2004", "genre": "MPB", "track_number": "3",
                    },
                ):
                    res = tag_fixer.sync_db_tags_from_files(lib)
                self.assertEqual(res["checked"], 1)
                self.assertEqual(res["updated"], 1)
                row = dict(lib.conn.execute("SELECT album, year, genre, track_number FROM tracks WHERE id=?", (tid,)).fetchone())
                self.assertEqual(row, {"album": "Best Album", "year": "2004", "genre": "MPB", "track_number": "3"})
            finally:
                lib.close()

if __name__ == "__main__":
    unittest.main()
