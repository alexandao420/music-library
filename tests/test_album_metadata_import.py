import tempfile
import unittest
from pathlib import Path

from musiclib import db, spotify_scrape


class TestAlbumMetadataImport(unittest.TestCase):
    def test_album_year_formats(self):
        self.assertEqual(spotify_scrape._album_year({"date": {"year": 2023}}), "2023")
        self.assertEqual(spotify_scrape._album_year({"date": {"isoString": "2023-09-22T00:00:00Z"}}), "2023")
        self.assertEqual(spotify_scrape._album_year({"release_date": "1999-05-10"}), "1999")
        self.assertEqual(spotify_scrape._album_year({}), "")

    def test_parse_album_item_attaches_metadata(self):
        item = {
            "track": {
                "uri": "spotify:track:abc123",
                "name": "Máscara",
                "artists": {"items": [{"profile": {"name": "Ney Matogrosso"}}]},
                "duration": {"totalMilliseconds": 262000},
                "trackNumber": 3,
            }
        }
        parsed = spotify_scrape._parse_album_item(
            item,
            fallback_artist="Pitty",
            album_name="Admirável Chip Novo (Re)Ativado",
            album_year="2023",
            track_number=9,
        )
        self.assertEqual(parsed["artist"], "Ney Matogrosso")
        self.assertEqual(parsed["title"], "Máscara")
        self.assertEqual(parsed["album"], "Admirável Chip Novo (Re)Ativado")
        self.assertEqual(parsed["year"], "2023")
        self.assertEqual(parsed["track_number"], "3")
        self.assertAlmostEqual(parsed["duration"], 262.0)

    def test_db_add_playlist_stores_and_fills_metadata_without_overwriting(self):
        with tempfile.TemporaryDirectory() as td:
            lib = db.Library(str(Path(td) / "lib.db"))
            try:
                lib.add_playlist(
                    "Admirável Chip Novo (Re)Ativado",
                    [
                        {
                            "artist": "Emicida",
                            "title": "Teto De Vidro (Reativado)",
                            "url": "https://open.spotify.com/track/t1",
                            "duration": 189.0,
                            "album": "Admirável Chip Novo (Re)Ativado",
                            "year": "2023",
                            "track_number": "1",
                        }
                    ],
                    url="https://open.spotify.com/album/a1",
                    source="Spotify",
                    owner="Pitty",
                )
                row = lib.tracks(playlist="Admirável Chip Novo (Re)Ativado")[0]
                self.assertEqual(row["album"], "Admirável Chip Novo (Re)Ativado")
                self.assertEqual(row["year"], "2023")
                self.assertEqual(row["track_number"], "1")

                # Re-importing with different album/year must NOT overwrite existing metadata.
                lib.upsert_track(
                    "Emicida",
                    "Teto De Vidro (Reativado)",
                    album="Outro Álbum",
                    year="2099",
                    genre="Rock",
                    track_number="99",
                )
                row2 = lib.tracks(playlist="Admirável Chip Novo (Re)Ativado")[0]
                self.assertEqual(row2["album"], "Admirável Chip Novo (Re)Ativado")
                self.assertEqual(row2["year"], "2023")
                self.assertEqual(row2["track_number"], "1")
                self.assertEqual(row2["genre"], "Rock")
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
