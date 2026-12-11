import tempfile
import unittest
from pathlib import Path

from musiclib.db import Library
from musiclib import organizer


class OrganizerTests(unittest.TestCase):
    def test_sanitize_name_windows_rules(self):
        self.assertEqual(organizer.sanitize_name('AC/DC: "Back*In?Black"'), "AC_DC_ _Back_In_Black_")
        self.assertEqual(organizer.sanitize_name("Artist... "), "Artist")
        self.assertEqual(organizer.sanitize_name("CON"), "CON_")
        self.assertEqual(organizer.sanitize_name("nul.mp3"), "nul_.mp3")
        self.assertEqual(organizer.sanitize_name("   "), "")

    def test_layouts_omit_missing_fields(self):
        self.assertEqual(
            organizer.target_relative_dir("Pink Floyd", "Animals", "1977", "artist_album_year"),
            Path("Pink Floyd") / "Animals (1977)",
        )
        # Missing year: omit year
        self.assertEqual(
            organizer.target_relative_dir("Pink Floyd", "Animals", "", "artist_album_year"),
            Path("Pink Floyd") / "Animals",
        )
        # Missing album: omit album folder
        self.assertEqual(
            organizer.target_relative_dir("Pink Floyd", "", "1977", "artist_album_year"),
            Path("Pink Floyd"),
        )
        self.assertEqual(
            organizer.target_relative_dir("Pink Floyd", "Animals", "1977", "artist_album"),
            Path("Pink Floyd") / "Animals",
        )
        self.assertEqual(
            organizer.target_relative_dir("Pink Floyd", "Animals", "1977", "artist_only"),
            Path("Pink Floyd"),
        )
        # Both missing: root
        self.assertEqual(
            organizer.target_relative_dir("", "", "", "artist_album_year"),
            Path(),
        )

    def test_plan_and_apply_moves_duplicates_and_cleans_empty_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src_dir = root / "unsorted" / "sub"
            src_dir.mkdir(parents=True)
            dest_dir = root / "organized"

            f1 = src_dir / "track_one.mp3"
            f2 = root / "unsorted" / "track_one.mp3"
            f1.write_bytes(b"audio1")
            f2.write_bytes(b"audio2")

            lib = Library(root / "library.db")
            try:
                with lib.tx():
                    t1 = lib.upsert_track("Led Zeppelin", "Black Dog", local_path=str(f1))
                    t2 = lib.upsert_track("Led Zeppelin", "Rock and Roll", local_path=str(f2))
                    lib.upsert_track("Led Zeppelin", "Missing Song", local_path=str(root / "nope.mp3"))

                moves, stats = organizer.plan_organize(lib, dest_dir, layout="artist_only")
                self.assertEqual(stats["to_move"], 2)
                self.assertEqual(stats["missing"], 1)

                dsts = [Path(m["dst"]).name for m in moves]
                self.assertEqual(dsts, ["track_one.mp3", "track_one (1).mp3"])

                res = organizer.apply_organize(lib, moves, remove_empty=True, dest_root=dest_dir)
                self.assertEqual(res["moved"], 2)
                self.assertEqual(res["failed"], [])
                self.assertGreaterEqual(res["removed_dirs"], 2)
                self.assertFalse(src_dir.exists())

                row1 = lib.conn.execute("SELECT local_path FROM tracks WHERE id=?", (t1,)).fetchone()
                row2 = lib.conn.execute("SELECT local_path FROM tracks WHERE id=?", (t2,)).fetchone()
                self.assertTrue(Path(row1["local_path"]).is_file())
                self.assertTrue(Path(row2["local_path"]).is_file())
                self.assertEqual(Path(row1["local_path"]), dest_dir / "Led Zeppelin" / "track_one.mp3")
                self.assertEqual(Path(row2["local_path"]), dest_dir / "Led Zeppelin" / "track_one (1).mp3")

                # Second plan should report both already in place
                moves2, stats2 = organizer.plan_organize(lib, dest_dir, layout="artist_only")
                self.assertEqual(moves2, [])
                self.assertEqual(stats2["already_ok"], 2)
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
