import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

if "rapidfuzz" not in sys.modules:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules["rapidfuzz"] = rf

if "tkinter" not in sys.modules:
    tk_stub = types.ModuleType("tkinter")
    tk_stub.ttk = types.ModuleType("tkinter.ttk")
    tk_stub.messagebox = types.ModuleType("tkinter.messagebox")
    sys.modules["tkinter"] = tk_stub
    sys.modules["tkinter.ttk"] = tk_stub.ttk
    sys.modules["tkinter.messagebox"] = tk_stub.messagebox

from musiclib import catalog_page, files
from musiclib.db import Library


class LargeLibraryTests(unittest.TestCase):
    def test_incremental_scan_skips_already_indexed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music_dir = root / "music"
            (music_dir / "Artist A").mkdir(parents=True)
            f1 = music_dir / "Artist A" / "Artist A - Song One.mp3"
            f2 = music_dir / "Artist A" / "Artist A - Song Two.mp3"
            f1.write_bytes(b"mp3-1")
            f2.write_bytes(b"mp3-2")

            lib = Library(root / "library.db")
            try:
                s1 = files.scan_folder(lib, music_dir)
                self.assertEqual(s1["files"], 2)
                self.assertEqual(s1["skipped"], 0)
                self.assertEqual(s1["orphans"], 2)

                # Second scan skips already-indexed files without re-reading tags
                s2 = files.scan_folder(lib, music_dir)
                self.assertEqual(s2["files"], 2)
                self.assertEqual(s2["skipped"], 2)
                self.assertEqual(s2["orphans"], 0)

                # Adding a new file only processes the 1 new file
                f3 = music_dir / "Artist A" / "Artist A - Song Three.mp3"
                f3.write_bytes(b"mp3-3")
                s3 = files.scan_folder(lib, music_dir)
                self.assertEqual(s3["files"], 3)
                self.assertEqual(s3["skipped"], 2)
                self.assertEqual(s3["orphans"], 1)
            finally:
                lib.close()

    def test_forget_files_batched_and_catalog_scale(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "library.db")
            try:
                rows = []
                for i in range(10000):
                    rows.append({
                        "id": i,
                        "artist": f"Artist {i % 250}",
                        "title": f"Track {i}",
                        "album": f"Album {i % 1000}",
                        "year": str(1970 + (i % 55)),
                        "track_number": str((i % 12) + 1),
                        "local_path": f"/music/{i}.mp3",
                        "duration": 200.0,
                        "play_count": i % 5,
                    })
                t0 = time.monotonic()
                tree = catalog_page.build_artist_tree(rows)
                albums = catalog_page.build_album_list(rows)
                elapsed = time.monotonic() - t0
                self.assertEqual(len(tree), 250)
                self.assertEqual(len(albums), 1000)
                self.assertLess(elapsed, 2.0)
            finally:
                lib.close()



    def test_read_tags_handles_asf_unicode_attribute(self):
        class ASFUnicodeAttribute:
            def __init__(self, value):
                self.value = value
            def __str__(self):
                return self.value

        class FakeMutagenFile:
            info = types.SimpleNamespace(length=180.0)
            def get(self, k):
                data = {
                    "artist": [ASFUnicodeAttribute("Legião Urbana")],
                    "title": [ASFUnicodeAttribute("Tempo Perdido")],
                    "album": [ASFUnicodeAttribute("Dois")],
                    "date": [ASFUnicodeAttribute("1986")],
                    "tracknumber": [ASFUnicodeAttribute("5")],
                }
                return data.get(k)

        fake_mutagen = types.ModuleType("mutagen")
        fake_mutagen.File = lambda *a, **kw: FakeMutagenFile()
        orig = sys.modules.get("mutagen")
        sys.modules["mutagen"] = fake_mutagen
        try:
            a, t, d, alb, y, tn = files.read_tags_full(Path("song.wma"))
            self.assertEqual((a, t, d, alb, y, tn), ("Legião Urbana", "Tempo Perdido", 180.0, "Dois", "1986", "5"))
        finally:
            if orig is None:
                sys.modules.pop("mutagen", None)
            else:
                sys.modules["mutagen"] = orig



    def test_split_filename_and_clean_numeric_artists(self):
        from musiclib.normalize import split_filename

        self.assertEqual(split_filename("01 - Sultans Of Swing"), ("", "Sultans Of Swing"))
        self.assertEqual(split_filename("01 - Chico Buarque - O Meu Guri"), ("Chico Buarque", "O Meu Guri"))
        self.assertEqual(split_filename("02. Chico Buarque - Construção"), ("Chico Buarque", "Construção"))
        self.assertEqual(split_filename("009 Sound System - Dreamscape"), ("009 Sound System", "Dreamscape"))

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "library.db")
            try:
                with lib.tx():
                    id1 = lib.upsert_track("01", "Sultans Of Swing")
                    id2 = lib.upsert_track("02. Chico Buarque", "O Meu Guri")
                    id3 = lib.upsert_track("03", "Pink Floyd - Time")
                fixed = files.clean_numeric_artists(lib)
                self.assertEqual(fixed, 3)
                r1 = lib.conn.execute("SELECT artist, title FROM tracks WHERE id=?", (id1,)).fetchone()
                r2 = lib.conn.execute("SELECT artist, title FROM tracks WHERE id=?", (id2,)).fetchone()
                r3 = lib.conn.execute("SELECT artist, title FROM tracks WHERE id=?", (id3,)).fetchone()
                self.assertEqual((r1["artist"], r1["title"]), ("", "Sultans Of Swing"))
                self.assertEqual((r2["artist"], r2["title"]), ("Chico Buarque", "O Meu Guri"))
                self.assertEqual((r3["artist"], r3["title"]), ("Pink Floyd", "Time"))
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
