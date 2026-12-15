import sqlite3
import sys
import tempfile
import types
import unittest
import zipfile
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

from musiclib import backup, files
from musiclib.db import Library


class TestBackupAndScan(unittest.TestCase):
    def test_backup_database_creates_zip_and_prunes_old(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "music.db"
            lib = Library(str(db_path))
            with lib.tx():
                lib.upsert_track("Queen", "Bohemian Rhapsody")
            lib.close()

            self.assertIsNone(backup.backup_database(":memory:"))
            self.assertIsNone(backup.backup_database(Path(tmp) / "missing.db"))

            created = []
            for i in range(4):
                z = backup.backup_database(db_path, reason=f"step{i}", keep=2)
                self.assertIsNotNone(z)
                self.assertTrue(z.is_file())
                created.append(z)

            kept = backup.list_backups(db_path)
            self.assertEqual(len(kept), 2)

            with zipfile.ZipFile(kept[0], "r") as zf:
                self.assertIn("music.db", zf.namelist())
                extracted = Path(tmp) / "extracted.db"
                extracted.write_bytes(zf.read("music.db"))
            conn = sqlite3.connect(str(extracted))
            rows = conn.execute("SELECT artist, title FROM tracks").fetchall()
            conn.close()
            self.assertEqual(rows, [("Queen", "Bohemian Rhapsody")])

    def test_scan_folder_tracks_tag_errors_and_formats_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "music"
            root.mkdir()
            bad_mp3 = root / "Artist - Broken Song.mp3"
            bad_mp3.write_bytes(b"not a real mp3")

            lib = Library(str(Path(tmp) / "lib.db"))
            fake_mutagen = types.ModuleType("mutagen")

            def fail_open(path, easy=True):
                raise RuntimeError("corrupt header")

            fake_mutagen.File = fail_open
            with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
                summary = files.scan_folder(lib, root)
            lib.close()

            self.assertEqual(summary["files"], 1)
            self.assertEqual(summary["orphans"], 1)
            self.assertEqual(summary["errors"], 1)
            self.assertEqual(len(summary["error_samples"]), 1)
            self.assertIn("corrupt header", summary["error_samples"][0][1])

            text = files.format_scan_summary(summary)
            self.assertIn("Files found: 1", text)
            self.assertIn("Added: 1", text)
            self.assertIn("Tag read errors (used filename): 1", text)
            self.assertIn("corrupt header", text)


    def test_remove_tracks_deletes_rows_in_batches(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(str(Path(tmp) / "rm.db"))
            with lib.tx():
                id1 = lib.upsert_track("A", "Song 1")
                id2 = lib.upsert_track("B", "Song 2")
                id3 = lib.upsert_track("C", "Song 3")
            removed = files.remove_tracks(lib, [id1, id3])
            self.assertEqual(removed, 2)
            remaining = [r["id"] for r in lib.tracks()]
            self.assertEqual(remaining, [id2])
            lib.close()

if __name__ == "__main__":
    unittest.main()
