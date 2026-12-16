"""Tests for Fix Tags & Filenames scope selection and filtering."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import types
import unittest

try:
    import rapidfuzz  # noqa: F401
except ImportError:
    _rf = types.ModuleType("rapidfuzz")
    _rf.fuzz = types.SimpleNamespace(token_set_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules.setdefault("rapidfuzz", _rf)

from musiclib import db
from musiclib.services import fix_scope


class TestFixScope(unittest.TestCase):
    def test_choose_default_scope_avoids_single_click_trap(self):
        # Single accidentally clicked row with an active filter -> defaults to 'view'
        self.assertEqual(
            fix_scope.choose_default_scope(selected_count=1, view_count=45, total_local_count=2000),
            "view",
        )
        # Multi-selection (2+) -> defaults to 'selected'
        self.assertEqual(
            fix_scope.choose_default_scope(selected_count=5, view_count=45, total_local_count=2000),
            "selected",
        )
        # Explicit caller rows (e.g. context menu) -> 'selected'
        self.assertEqual(
            fix_scope.choose_default_scope(selected_count=1, view_count=45, total_local_count=2000, explicit_rows=True),
            "selected",
        )
        # No selection, full view -> 'all'
        self.assertEqual(
            fix_scope.choose_default_scope(selected_count=0, view_count=2000, total_local_count=2000),
            "all",
        )

    def test_resolve_scope_rows_playlist_missing_meta_and_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rock_dir = root / "Rock"
            mpb_dir = root / "MPB"
            rock_dir.mkdir()
            mpb_dir.mkdir()
            f1 = rock_dir / "track1.mp3"
            f2 = mpb_dir / "track2.mp3"
            f3 = mpb_dir / "track3.mp3"
            for f in (f1, f2, f3):
                f.write_bytes(b"x")

            lib = db.Library(root / "lib.db")
            try:
                with lib.tx():
                    t1 = lib.upsert_track("Queen", "Time", local_path=str(f1))
                    t2 = lib.upsert_track("", "Mystery", local_path=str(f2))
                    t3 = lib.upsert_track("Caetano", "Terra", local_path=str(f3))
                    lib.conn.execute("UPDATE tracks SET album='A', year='1975', genre='Rock' WHERE id=?", (t1,))
                    lib.conn.execute("UPDATE tracks SET album='B', year='1978', genre='MPB' WHERE id=?", (t3,))
                    lib.add_playlist("Brasil", [{"artist": "Caetano", "title": "Terra"}])

                # Missing metadata only finds t2
                missing = fix_scope.resolve_scope_rows(lib, "missing_meta")
                self.assertEqual([r["id"] for r in missing], [t2])

                # Playlist scope only finds t3
                pl_rows = fix_scope.resolve_scope_rows(lib, "playlist", playlist_name="Brasil")
                self.assertEqual([r["id"] for r in pl_rows], [t3])

                # Folder scope only finds files under mpb_dir
                folder_rows = fix_scope.resolve_scope_rows(lib, "folder", folder_path=str(mpb_dir))
                self.assertEqual({r["id"] for r in folder_rows}, {t2, t3})

                # Entire library finds all 3
                all_rows = fix_scope.resolve_scope_rows(lib, "all")
                self.assertEqual({r["id"] for r in all_rows}, {t1, t2, t3})
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
