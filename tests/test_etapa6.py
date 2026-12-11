import sqlite3
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

if "rapidfuzz" not in sys.modules:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 0)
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

from musiclib import backup, files
from musiclib.db import Library


class TestEtapa6(unittest.TestCase):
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

