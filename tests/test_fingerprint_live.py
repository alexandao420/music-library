import importlib
import sys
import types

try:
    importlib.import_module("rapidfuzz")
except ImportError:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules["rapidfuzz"] = rf

import random
import tempfile
import threading
import unittest
from pathlib import Path

from musiclib import fingerprint, tag_fixer
from musiclib.db import Library


class TestFingerprintLive(unittest.TestCase):
    def test_similarity_bigint_exact_and_shifted(self):
        rng = random.Random(7)
        base = [rng.getrandbits(32) for _ in range(120)]
        shifted = base[3:] + [rng.getrandbits(32) for _ in range(3)]
        unrelated = [rng.getrandbits(32) for _ in range(120)]

        self.assertEqual(fingerprint.similarity(base, base), 1.0)
        self.assertGreater(fingerprint.similarity(base, shifted), 0.99)
        self.assertLess(fingerprint.similarity(base, unrelated), 0.65)

    def test_find_audio_duplicates_streams_partials_and_supports_cancel(self):
        rng = random.Random(11)
        fp1 = [rng.getrandbits(32) for _ in range(120)]
        fp2 = [rng.getrandbits(32) for _ in range(120)]

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib.db")
            try:
                with lib.tx():
                    for idx, (title, fp) in enumerate(
                        [("Song A1", fp1), ("Song A2", fp1), ("Song B", fp2), ("Song A3", fp1)],
                        start=1,
                    ):
                        lib.conn.execute(
                            "INSERT INTO tracks(key,artist,title,duration,fingerprint,local_path) VALUES(?,?,?,?,?,?)",
                            (f"k{idx}", "Artist", title, 200.0 + idx * 0.1, fingerprint.encode(fp), f"song_{idx}.mp3"),
                        )

                counts = []
                streamed = []
                groups = fingerprint.find_audio_duplicates(
                    lib,
                    on_count=lambda d, t: counts.append((d, t)),
                    on_group=lambda root, grp, rep: streamed.append((root, [r["title"] for r in grp], rep)),
                )

                self.assertEqual(len(groups), 1)
                self.assertEqual([r["title"] for r in groups[0]], ["Song A1", "Song A2", "Song A3"])
                self.assertTrue(counts)
                self.assertEqual(counts[-1], (4, 4))
                self.assertGreaterEqual(len(streamed), 2)
                self.assertEqual(streamed[-1][1], ["Song A1", "Song A2", "Song A3"])

                # Cancellation before start returns empty immediately
                ev = threading.Event()
                ev.set()
                cancelled_groups = fingerprint.find_audio_duplicates(lib, cancel=ev)
                self.assertEqual(cancelled_groups, [])
            finally:
                lib.close()

    def test_plan_fixes_streams_on_proposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            song = root / "Pink Floyd" / "Dark Side" / "01 - Time (Official Audio).mp3"
            song.parent.mkdir(parents=True)
            song.write_bytes(b"mp3")

            streamed = []
            rows = [{"id": i, "artist": "01", "title": "01 - Time (Official Audio)", "local_path": str(song)} for i in range(1, 13)]
            props = tag_fixer.plan_fixes(
                rows,
                use_acoustid=False,
                use_online=False,
                on_proposal=streamed.append,
            )
            self.assertEqual(len(props), 12)
            self.assertEqual(streamed, props)



    def test_find_audio_duplicates_supports_pause_and_resume(self):
        rng = random.Random(21)
        fp1 = [rng.getrandbits(32) for _ in range(120)]
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib.db")
            try:
                with lib.tx():
                    for idx in (1, 2):
                        lib.conn.execute(
                            "INSERT INTO tracks(key,artist,title,duration,fingerprint,local_path) VALUES(?,?,?,?,?,?)",
                            (f"p{idx}", "Artist", f"Track {idx}", 180.0 + idx * 0.1, fingerprint.encode(fp1), f"p{idx}.mp3"),
                        )
                pause_ev = threading.Event()
                pause_ev.set()
                res = []
                db_path = Path(tmp) / "lib.db"

                def run_worker():
                    wlib = Library(db_path)
                    try:
                        res.append(fingerprint.find_audio_duplicates(wlib, pause=pause_ev))
                    finally:
                        wlib.close()

                t = threading.Thread(target=run_worker)
                t.start()
                t.join(timeout=0.15)
                self.assertTrue(t.is_alive())
                pause_ev.clear()
                t.join(timeout=2.0)
                self.assertFalse(t.is_alive())
                self.assertEqual(len(res), 1)
                self.assertEqual(len(res[0]), 1)
            finally:
                lib.close()



    def test_apply_fixes_fetches_cover_via_tag_lookup_fetch_bytes(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            song = root / "01 - Track.mp3"
            song.write_bytes(b"mp3")
            lib = Library(root / "lib.db")
            try:
                with lib.tx():
                    lib.conn.execute(
                        "INSERT INTO tracks(key,artist,title,local_path) VALUES(?,?,?,?)",
                        ("k1", "01", "Track", str(song)),
                    )
                prop = {
                    "track_id": 1,
                    "local_path": str(song),
                    "cur_artist": "01",
                    "cur_title": "Track",
                    "new_artist": "Artist",
                    "new_title": "Track",
                    "new_album": "Album",
                    "new_year": "2020",
                    "new_genre": "Rock",
                    "new_track_number": "1",
                    "cover_url": "https://example.com/cover.jpg",
                    "cur_filename": "01 - Track.mp3",
                    "new_filename": "Artist - Track.mp3",
                    "source": "iTunes",
                }
                with mock.patch.object(tag_fixer.tag_lookup, "_fetch_bytes", return_value=b"jpg") as m_fetch,                      mock.patch.object(tag_fixer, "_write_tags_overwrite", return_value=True):
                    res = tag_fixer.apply_fixes(lib, [prop], write_tags=True, rename_files=True, fetch_cover=True)
                m_fetch.assert_called_once_with("https://example.com/cover.jpg")
                self.assertEqual(res["applied"], 1)
                self.assertEqual(res["failed"], [])
            finally:
                lib.close()



    def test_plan_fixes_skips_already_fixed_cover_and_collision_suffix(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            canonical = root / "Pink Floyd - Time.mp3"
            canonical.write_bytes(b"mp3")
            suffixed = root / "Pink Floyd - Time (1).mp3"
            suffixed.write_bytes(b"mp3")

            row = {
                "id": 1,
                "artist": "Pink Floyd",
                "title": "Time",
                "album": "Dark Side",
                "year": "1973",
                "genre": "Rock",
                "track_number": "4",
                "local_path": str(suffixed),
            }
            fake_meta = {
                "artist": "Pink Floyd",
                "title": "Time",
                "album": "Dark Side",
                "year": "1973",
                "genre": "Rock",
                "track_number": "4",
                "cover_url": "https://example.com/cover.jpg",
                "source": "iTunes",
            }
            with mock.patch.object(tag_fixer.tag_lookup, "lookup_metadata", return_value=fake_meta),                  mock.patch.object(tag_fixer.tags, "has_cover", return_value=True):
                props = tag_fixer.plan_fixes([row], use_acoustid=False, use_online=True)
            self.assertEqual(props, [])



    def test_plan_fixes_reads_file_tags_when_db_lacks_album_year_genre(self):
        import sys
        import types
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            flac = root / "Pink Floyd - Time.flac"
            flac.write_bytes(b"fLaC")

            # DB row only has artist/title/local_path (no album/year/genre columns)
            row = {"id": 9, "artist": "Pink Floyd", "title": "Time", "local_path": str(flac)}
            fake_meta = {
                "artist": "Pink Floyd",
                "title": "Time",
                "album": "Dark Side",
                "year": "1973",
                "genre": "Rock",
                "track_number": "4",
                "cover_url": "https://example.com/cover.jpg",
                "source": "iTunes",
            }
            fake_file = {
                "artist": ["Pink Floyd"],
                "title": ["Time"],
                "album": ["Dark Side"],
                "date": ["1973-03-01"],
                "genre": ["Rock"],
                "tracknumber": ["4/10"],
            }
            fake_mutagen = types.ModuleType("mutagen")
            fake_mutagen.File = lambda _p, easy=True: types.SimpleNamespace(
                tags=fake_file,
                get=lambda k: fake_file.get(k),
            )
            with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}),                  mock.patch.object(tag_fixer.tag_lookup, "lookup_metadata", return_value=fake_meta),                  mock.patch.object(tag_fixer.tags, "has_cover", return_value=False):
                props = tag_fixer.plan_fixes([row], use_acoustid=False, use_online=True)
            self.assertEqual(props, [])



    def test_plan_fixes_collision_suffix_case_insensitive_and_wav_rename(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "music" / "songs"
            root.mkdir(parents=True)
            canonical = root / "your latest trick.mp3"
            canonical.write_bytes(b"mp3")
            suffixed = root / "Your Latest Trick (1).mp3"
            suffixed.write_bytes(b"mp3")

            row_mp3 = {"id": 10, "artist": "", "title": "your latest trick", "local_path": str(suffixed)}
            props = tag_fixer.plan_fixes([row_mp3], use_acoustid=False, use_online=False)
            self.assertEqual(props, [])

            wav = root / "08 - Deixar você (Ney Matogrosso).wav"
            wav.write_bytes(b"RIFF")
            lib = Library(root / "lib.db")
            try:
                with lib.tx():
                    lib.conn.execute(
                        "INSERT INTO tracks(key,artist,title,local_path) VALUES(?,?,?,?)",
                        ("k_wav", "", "Deixar você (Ney Matogrosso)", str(wav)),
                    )
                row_wav = {"id": 1, "artist": "", "title": "Deixar você (Ney Matogrosso)", "local_path": str(wav)}
                w_props = tag_fixer.plan_fixes([row_wav], use_acoustid=False, use_online=False)
                self.assertEqual(len(w_props), 1)
                self.assertEqual(w_props[0]["new_filename"], "Deixar você (Ney Matogrosso).wav")
                with mock.patch.object(tag_fixer, "_write_tags_overwrite", return_value=False):
                    res = tag_fixer.apply_fixes(lib, w_props, write_tags=True, rename_files=True, fetch_cover=False)
                self.assertEqual(res["failed"], [])
                self.assertEqual(res["renamed"], 1)
                self.assertTrue((root / "Deixar você (Ney Matogrosso).wav").is_file())
            finally:
                lib.close()

if __name__ == "__main__":
    unittest.main()
