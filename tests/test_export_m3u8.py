import tempfile
import unittest
from pathlib import Path

from musiclib import export
from musiclib.db import Library


class TestExportM3u8(unittest.TestCase):
    def test_export_m3u8_uses_relative_paths_and_skips_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            music_dir = root / "Music" / "Chico Buarque"
            music_dir.mkdir(parents=True)
            f1 = music_dir / "Construção.mp3"
            f1.write_bytes(b"mp3")

            lib = Library(str(root / "lib.db"))
            with lib.tx():
                id1 = lib.upsert_track("Chico Buarque", "Construção", local_path=str(f1), duration=380)
                id2 = lib.upsert_track("Caetano", "Sem Arquivo")
                lib.create_playlist("MPB", [id1, id2])

            out_m3u8 = root / "Playlists" / "MPB.m3u8"
            written, skipped = export.export_m3u8(lib, "MPB", out_m3u8)
            lib.close()

            self.assertEqual((written, skipped), (1, 1))
            content = out_m3u8.read_text(encoding="utf-8")
            self.assertIn("#EXTM3U", content)
            self.assertIn("#EXTINF:380,Chico Buarque - Construção", content)
            self.assertIn("../Music/Chico Buarque/Construção.mp3", content.replace("\\", "/"))

    def test_export_m3u_keeps_absolute_paths_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f1 = (root / "song.mp3").resolve()
            f1.write_bytes(b"mp3")
            lib = Library(str(root / "lib.db"))
            with lib.tx():
                id1 = lib.upsert_track("", "Instrumental", local_path=str(f1), duration=120)
                lib.create_playlist("Mix", [id1])
            out_m3u = root / "sub" / "Mix.m3u"
            written, skipped = export.export_m3u(lib, "Mix", out_m3u)
            lib.close()

            self.assertEqual((written, skipped), (1, 0))
            content = out_m3u.read_text(encoding="utf-8")
            self.assertIn("#EXTINF:120,Instrumental", content)
            self.assertIn(str(f1), content)


if __name__ == "__main__":
    unittest.main()
