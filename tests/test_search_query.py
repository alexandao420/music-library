import tempfile
import unittest
from pathlib import Path

from musiclib.db import Library
from musiclib.search_query import list_facets, parse_year_filter, search_library


class TestSearchQuery(unittest.TestCase):
    def _make_library(self, root):
        lib = Library(str(root / "lib.db"))
        cols = {r[1] for r in lib.conn.execute("PRAGMA table_info(tracks)")}
        with lib.tx():
            for col in ("album", "year", "genre", "track_number"):
                if col not in cols:
                    lib.conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        f1 = root / "song1.mp3"
        f2 = root / "song2.mp3"
        f1.write_bytes(b"mp3")
        f2.write_bytes(b"mp3")
        with lib.tx():
            t1 = lib.upsert_track("Caetano Veloso", "Alegria, Alegria", duration=170, local_path=str(f1))
            t2 = lib.upsert_track("Dire Straits", "Sultans of Swing", duration=348, local_path=str(f2))
            t3 = lib.upsert_track("Dire Straits", "Money for Nothing", duration=506, local_path=None)
            lib.conn.execute(
                "UPDATE tracks SET album=?, year=?, genre=? WHERE id=?",
                ("Tropicália", "1968", "MPB", t1),
            )
            lib.conn.execute(
                "UPDATE tracks SET album=?, year=?, genre=? WHERE id=?",
                ("Dire Straits", "1978", "Rock", t2),
            )
            lib.conn.execute(
                "UPDATE tracks SET album=?, year=?, genre=? WHERE id=?",
                ("Brothers in Arms", "1985", "Rock", t3),
            )
            pid1 = lib.upsert_playlist("Clássicos Rock", source=lib.MANUAL)
            pid2 = lib.upsert_playlist("MPB Favoritas", source="spotify", owner="Alexandre")
            lib.link(pid1, t2)
            lib.link(pid1, t3)
            lib.link(pid2, t1)
        return lib

    def test_search_across_all_categories_and_accents(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = self._make_library(Path(tmp))
            try:
                res = search_library(lib, "tropicalia")
                self.assertEqual(res["total_songs"], 1)
                self.assertEqual(res["songs"][0]["artist"], "Caetano Veloso")
                self.assertEqual(len(res["albums"]), 1)
                self.assertEqual(res["albums"][0]["album"], "Tropicália")

                res_pl = search_library(lib, "classicos", scope="playlists")
                self.assertEqual(len(res_pl["playlists"]), 1)
                self.assertEqual(res_pl["playlists"][0]["name"], "Clássicos Rock")
                self.assertEqual(res_pl["songs"], [])

                res_art = search_library(lib, "dire", scope="artists")
                self.assertEqual(len(res_art["artists"]), 1)
                self.assertEqual(res_art["artists"][0]["name"], "Dire Straits")
                self.assertEqual(res_art["artists"][0]["albums"], 2)
                self.assertEqual(res_art["artists"][0]["songs"], 2)
                self.assertEqual(res_art["artists"][0]["local"], 1)
            finally:
                lib.close()

    def test_facets_availability_genre_and_year_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = self._make_library(Path(tmp))
            try:
                genres, years = list_facets(lib)
                self.assertEqual(genres, ["MPB", "Rock"])
                self.assertEqual(years, ["1985", "1978", "1968"])

                res_range = search_library(lib, "", genre="Rock", year="1970-1980")
                self.assertEqual(res_range["total_songs"], 1)
                self.assertEqual(res_range["songs"][0]["title"], "Sultans of Swing")

                res_missing = search_library(lib, "", availability="missing")
                self.assertEqual(res_missing["total_songs"], 1)
                self.assertEqual(res_missing["songs"][0]["title"], "Money for Nothing")
                self.assertEqual(len(res_missing["playlists"]), 1)
                self.assertEqual(res_missing["playlists"][0]["name"], "Clássicos Rock")
            finally:
                lib.close()

    def test_parse_year_filter_variants(self):
        self.assertIsNone(parse_year_filter(""))
        self.assertIsNone(parse_year_filter("(all)"))
        self.assertTrue(parse_year_filter("1985")("1985-05-13"))
        self.assertFalse(parse_year_filter("1985")("1978"))
        pred = parse_year_filter("1980-1989")
        self.assertTrue(pred("1985"))
        self.assertFalse(pred("1991"))
        self.assertTrue(parse_year_filter(">=1980")("1985"))
        self.assertFalse(parse_year_filter("<1980")("1985"))


    def test_playlist_ops_edits_imported_playlist(self):
        from musiclib import playlist_ops

        with tempfile.TemporaryDirectory() as tmp:
            lib = self._make_library(Path(tmp))
            try:
                manual, imported = playlist_ops.editable_playlists(lib)
                self.assertEqual(manual, ["Clássicos Rock"])
                self.assertEqual(imported, ["MPB Favoritas"])

                all_ids = [r["id"] for r in lib.tracks()]
                added = playlist_ops.add_to_any_playlist(lib, "MPB Favoritas", all_ids)
                self.assertEqual(added, 2)
                order = lib.playlist_order("MPB Favoritas")
                self.assertEqual(len(order), 3)

                moved = playlist_ops.move_in_any_playlist(lib, "MPB Favoritas", [order[-1]], before_id=order[0])
                self.assertTrue(moved)
                self.assertEqual(lib.playlist_order("MPB Favoritas")[0], order[-1])

                removed = playlist_ops.remove_from_any_playlist(lib, "MPB Favoritas", [order[-1]])
                self.assertEqual(removed, 1)

                playlist_ops.rename_any_playlist(lib, "MPB Favoritas", "MPB Editada")
                self.assertIsNotNone(lib.playlist_id("MPB Editada"))
                self.assertIsNone(lib.playlist_id("MPB Favoritas"))
            finally:
                lib.close()


    def test_match_filters_effectiveness_recovery_and_csv(self):
        from musiclib import tool_history

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = self._make_library(root)
            try:
                local_rows = lib.tracks(local=True)
                ids = [int(r["id"]) for r in local_rows]
                self.assertEqual(len(ids), 2)

                # First pass: track 0 matched, track 1 unmatched
                tool_history.mark_statuses(lib, "fix_tags", [
                    (ids[0], "verified:iTunes"),
                    (ids[1], "unmatched"),
                ])
                self.assertEqual([int(r["id"]) for r in tool_history.filter_by_match_mode(lib, "fix_tags", local_rows, "matched")], [ids[0]])
                self.assertEqual([int(r["id"]) for r in tool_history.filter_by_match_mode(lib, "fix_tags", local_rows, "unmatched")], [ids[1]])
                self.assertEqual(len(tool_history.filter_by_match_mode(lib, "fix_tags", local_rows, "both")), 2)

                # SearchDialog engine match filter
                self.assertEqual(search_library(lib, "", match="matched")["total_songs"], 1)
                self.assertEqual(search_library(lib, "", match="unmatched")["total_songs"], 1)

                s1 = tool_history.match_summary(lib, "fix_tags")
                self.assertEqual(s1["matched"], 1)
                self.assertEqual(s1["unmatched"], 1)
                self.assertEqual(s1["recovered"], 0)
                self.assertEqual(s1["match_rate"], 50.0)
                self.assertEqual(s1["by_source"], {"iTunes": 1})

                # Second pass: track 1 recovered after treatment!
                tool_history.mark_statuses(lib, "fix_tags", [(ids[1], "verified:MusicBrainz")])
                s2 = tool_history.match_summary(lib, "fix_tags")
                self.assertEqual(s2["matched"], 2)
                self.assertEqual(s2["unmatched"], 0)
                self.assertEqual(s2["recovered"], 1)
                self.assertEqual(s2["match_rate"], 100.0)

                rec_details = tool_history.match_details(lib, "fix_tags", mode="recovered")
                self.assertEqual(len(rec_details), 1)
                self.assertEqual(rec_details[0]["track_id"], ids[1])
                self.assertEqual(rec_details[0]["attempts"], 2)

                csv_path = root / "report.csv"
                exported = tool_history.export_match_csv(lib, csv_path, "fix_tags", mode="both")
                self.assertEqual(exported, 2)
                text = csv_path.read_text(encoding="utf-8-sig")
                self.assertIn("MusicBrainz", text)
                self.assertIn("Yes", text)
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
