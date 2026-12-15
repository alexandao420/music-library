"""Tests for empty and cover-only subfolder scanning and cleanup."""
from __future__ import annotations

from pathlib import Path
import shutil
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

from musiclib import db
from musiclib.services import folder_cleanup


class TestFolderCleanup(unittest.TestCase):
    def _build_tree(self, root: Path) -> dict[str, Path]:
        empty_leaf = root / "Artist Empty" / "Album Empty"
        empty_leaf.mkdir(parents=True)

        cover_only = root / "Artist Cover" / "Album Cover"
        cover_only.mkdir(parents=True)
        (cover_only / "cover.jpg").write_bytes(b"jpg")
        (cover_only / "desktop.ini").write_text("[Shell]", encoding="utf-8")

        audio_dir = root / "Artist Active" / "Album Active"
        audio_dir.mkdir(parents=True)
        (audio_dir / "01 Song.mp3").write_bytes(b"mp3")
        (audio_dir / "cover.jpg").write_bytes(b"jpg")

        other_dir = root / "Artist Notes" / "Booklet"
        other_dir.mkdir(parents=True)
        (other_dir / "notes.txt").write_text("liner notes", encoding="utf-8")
        (other_dir / "cover.png").write_bytes(b"png")

        return {
            "empty_parent": root / "Artist Empty",
            "empty_leaf": empty_leaf,
            "cover_parent": root / "Artist Cover",
            "cover_only": cover_only,
            "audio_parent": root / "Artist Active",
            "audio_dir": audio_dir,
            "other_parent": root / "Artist Notes",
            "other_dir": other_dir,
        }

    def test_scan_empty_and_cover_only_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = self._build_tree(root)

            found = folder_cleanup.scan_empty_folders(root, include_cover_only=True)
            found_paths = {Path(it["path"]) for it in found}

            self.assertIn(p["empty_leaf"], found_paths)
            self.assertIn(p["empty_parent"], found_paths)
            self.assertIn(p["cover_only"], found_paths)
            self.assertIn(p["cover_parent"], found_paths)

            # Root, audio folders, and non-cover-file folders are never included
            self.assertNotIn(root, found_paths)
            self.assertNotIn(p["audio_dir"], found_paths)
            self.assertNotIn(p["audio_parent"], found_paths)
            self.assertNotIn(p["other_dir"], found_paths)
            self.assertNotIn(p["other_parent"], found_paths)

            by_path = {Path(it["path"]): it for it in found}
            self.assertEqual(by_path[p["empty_leaf"]]["kind"], "Empty")
            self.assertEqual(by_path[p["cover_only"]]["kind"], "Cover only")
            self.assertEqual(by_path[p["cover_only"]]["cover_count"], 1)
            self.assertIn("cover.jpg", by_path[p["cover_only"]]["cover_names"])

    def test_scan_excludes_cover_only_when_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = self._build_tree(root)

            found = folder_cleanup.scan_empty_folders(root, include_cover_only=False)
            found_paths = {Path(it["path"]) for it in found}

            self.assertEqual(found_paths, {p["empty_leaf"], p["empty_parent"]})

    def test_delete_folders_bottom_up_and_skips_parent_if_child_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = self._build_tree(root)

            def fake_trash(paths):
                for path in paths:
                    shutil.rmtree(path)
                return []

            # User unchecks `cover_only`, keeping `cover_parent` checked -> `cover_parent` must be skipped!
            to_delete = [
                str(p["empty_parent"]),
                str(p["empty_leaf"]),
                str(p["cover_parent"]),
            ]
            with mock.patch.object(folder_cleanup.files, "trash", side_effect=fake_trash):
                res = folder_cleanup.delete_folders(to_delete, include_cover_only=True)

            self.assertEqual({Path(x) for x in res.deleted}, {p["empty_leaf"], p["empty_parent"]})
            self.assertEqual([Path(x) for x in res.skipped], [p["cover_parent"]])
            self.assertEqual(res.failed, [])
            self.assertFalse(p["empty_parent"].exists())
            self.assertTrue(p["cover_only"].exists())
            self.assertTrue(p["cover_parent"].exists())

    def test_infer_music_root_from_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a1 = root / "Music" / "Artist1" / "Song1.mp3"
            a2 = root / "Music" / "Artist2" / "Song2.mp3"
            a1.parent.mkdir(parents=True)
            a2.parent.mkdir(parents=True)
            a1.write_bytes(b"1")
            a2.write_bytes(b"2")

            lib = db.Library(root / "lib.db")
            try:
                with lib.tx():
                    lib.upsert_track("Artist1", "Song1", local_path=str(a1))
                    lib.upsert_track("Artist2", "Song2", local_path=str(a2))
                self.assertEqual(Path(folder_cleanup.infer_music_root(lib)), root / "Music")
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
