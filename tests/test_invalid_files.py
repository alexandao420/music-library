import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from musiclib import invalid_files
from musiclib.db import Library


class TestInvalidFiles(unittest.TestCase):
    def test_inspect_audio_file_flags_empty_and_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / "empty.mp3"
            empty.write_bytes(b"")
            self.assertEqual(invalid_files.inspect_audio_file(empty), "Empty file (0 bytes)")

            bad = root / "bad.mp3"
            bad.write_bytes(b"not-an-mp3-frame")
            fake_mutagen = types.ModuleType("mutagen")

            def _raise(_p):
                raise RuntimeError("can't sync to MPEG frame")

            fake_mutagen.File = _raise
            with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
                self.assertEqual(invalid_files.inspect_audio_file(bad), "can't sync to MPEG frame")

            fake_mutagen.File = lambda _p: types.SimpleNamespace(info=types.SimpleNamespace(length=120.5))
            with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
                self.assertIsNone(invalid_files.inspect_audio_file(bad))

    def test_scan_invalid_files_streams_partials_and_supports_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / "empty.mp3"
            empty.write_bytes(b"")
            good = root / "good.mp3"
            good.write_bytes(b"data")

            lib = Library(root / "lib.db")
            try:
                with lib.tx():
                    lib.conn.execute(
                        "INSERT INTO tracks(key,artist,title,local_path) VALUES(?,?,?,?)",
                        ("k1", "A", "Empty", str(empty)),
                    )
                    lib.conn.execute(
                        "INSERT INTO tracks(key,artist,title,local_path) VALUES(?,?,?,?)",
                        ("k2", "B", "Good", str(good)),
                    )

                fake_mutagen = types.ModuleType("mutagen")
                fake_mutagen.File = lambda _p: types.SimpleNamespace(info=types.SimpleNamespace(length=180.0))

                found = []
                counts = []
                with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
                    res = invalid_files.scan_invalid_files(
                        lib,
                        on_count=lambda d, t: counts.append((d, t)),
                        on_found=found.append,
                    )
                self.assertEqual(len(res), 1)
                self.assertEqual(res[0]["title"], "Empty")
                self.assertEqual(found, res)
                self.assertEqual(counts[-1], (2, 2))

                ev = threading.Event()
                ev.set()
                with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
                    self.assertEqual(invalid_files.scan_invalid_files(lib, cancel=ev), [])
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
