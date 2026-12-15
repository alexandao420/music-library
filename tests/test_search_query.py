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
