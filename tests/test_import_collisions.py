"""Tests for import name-collision detection (same-audio merge vs [Alt N] naming + report)."""
from __future__ import annotations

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

from musiclib import db, files


class TestImportCollisions(unittest.TestCase):
    def _make_lib(self, tmp: str):
        lib = db.Library(Path(tmp) / "lib.db")
        return lib

    def test_scan_merges_same_audio_duplicate_and_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "album1" / "Green Day - Waiting.mp3"
            f2 = root / "album2" / "Green Day - Waiting.mp3"
            f1.parent.mkdir(parents=True)
            f2.parent.mkdir(parents=True)
            f1.write_bytes(b"identical-audio-bytes")
            f2.write_bytes(b"identical-audio-bytes")

            lib = self._make_lib(tmp)
            try:
                fake_meta = {
                    f1: (("Green Day", "Waiting", 190.0, "Warning", "2000", "14"), None),
                    f2: (("Green Day", "Waiting", 190.0, "Warning", "2000", "14"), None),
                }
                with mock.patch.object(files, "_read_tags_checked", side_effect=lambda p: fake_meta[Path(p)]):
                    summary = files.scan_folder(lib, root)

                self.assertEqual(summary["orphans"], 1)
                self.assertEqual(summary["merged_duplicates"], 1)
                self.assertEqual(summary["renamed_conflicts"], 0)
                self.assertEqual(len(summary["collision_same_audio"]), 1)

                rows = lib.tracks()
                self.assertEqual(len(rows), 1)
                self.assertEqual(Path(rows[0]["local_path"]), f1)

                report = root / "last_import_collisions.txt"
                self.assertTrue(report.is_file())
                report_text = report.read_text(encoding="utf-8")
                self.assertIn("MERGED SAME-AUDIO DUPLICATES", report_text)
                self.assertIn("Green Day - Waiting", report_text)
                self.assertIn("Name collisions: 1 same-audio merged", files.format_scan_summary(summary))
            finally:
                lib.close()

    def test_scan_renames_different_audio_with_alt_pattern_and_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "studio" / "Green Day - Waiting.mp3"
            f2 = root / "live" / "Green Day - Waiting.mp3"
            f3 = root / "acoustic" / "Green Day - Waiting.mp3"
            for f, payload in ((f1, b"studio-audio"), (f2, b"live-audio"), (f3, b"acoustic-audio")):
                f.parent.mkdir(parents=True)
                f.write_bytes(payload)

            lib = self._make_lib(tmp)
            try:
                fake_meta = {
                    f1: (("Green Day", "Waiting", 190.0, "Warning", "2000", "14"), None),
                    f2: (("Green Day", "Waiting", 250.0, "Live", "2005", "1"), None),
                    f3: (("Green Day", "Waiting", 210.0, "Acoustic", "2008", "1"), None),
                }
                with mock.patch.object(files, "_read_tags_checked", side_effect=lambda p: fake_meta[Path(p)]), \
                     mock.patch.object(files.fingerprint, "fpcalc_path", return_value="fpcalc"), \
                     mock.patch.object(files.fingerprint, "compute", side_effect=lambda p: (200.0, [100 if Path(p).parent.name == "studio" else 200] * 80)), \
                     mock.patch.object(files.fingerprint, "similarity", return_value=0.15):
                    summary = files.scan_folder(lib, root)

                self.assertEqual(summary["orphans"], 1)
                self.assertEqual(summary["merged_duplicates"], 0)
                self.assertEqual(summary["renamed_conflicts"], 2)
                self.assertEqual(len(summary["collision_diff_audio"]), 2)

                titles = sorted(r["title"] for r in lib.tracks())
                self.assertEqual(titles, ["Waiting", "Waiting [Alt 2]", "Waiting [Alt 3]"])

                text = files.format_scan_summary(summary)
                self.assertIn("[Alt N]", text)
                self.assertIn("Waiting [Alt 2]", text)

                report_text = (root / "last_import_collisions.txt").read_text(encoding="utf-8")
                self.assertIn("RENAMED DIFFERENT-AUDIO CONFLICTS", report_text)
                self.assertIn("Waiting [Alt 3]", report_text)
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
