import importlib
import sys
import types

try:
    importlib.import_module("rapidfuzz")
except ImportError:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules["rapidfuzz"] = rf

import random
import tempfile
import threading
import unittest
from pathlib import Path

from musiclib import fingerprint, tag_fixer
from musiclib.db import Library


class TestFingerprintLive(unittest.TestCase):
    def test_similarity_bigint_exact_and_shifted(self):
        rng = random.Random(7)
        base = [rng.getrandbits(32) for _ in range(120)]
        shifted = base[3:] + [rng.getrandbits(32) for _ in range(3)]
        unrelated = [rng.getrandbits(32) for _ in range(120)]

        self.assertEqual(fingerprint.similarity(base, base), 1.0)
        self.assertGreater(fingerprint.similarity(base, shifted), 0.99)
        self.assertLess(fingerprint.similarity(base, unrelated), 0.65)

    def test_find_audio_duplicates_streams_partials_and_supports_cancel(self):
        rng = random.Random(11)
        fp1 = [rng.getrandbits(32) for _ in range(120)]
        fp2 = [rng.getrandbits(32) for _ in range(120)]

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib.db")
            try:
                with lib.tx():
                    for idx, (title, fp) in enumerate(
                        [("Song A1", fp1), ("Song A2", fp1), ("Song B", fp2), ("Song A3", fp1)],
                        start=1,
                    ):
                        lib.conn.execute(
                            "INSERT INTO tracks(key,artist,title,duration,fingerprint,local_path) VALUES(?,?,?,?,?,?)",
                            (f"k{idx}", "Artist", title, 200.0 + idx * 0.1, fingerprint.encode(fp), f"song_{idx}.mp3"),
                        )

                counts = []
                streamed = []
                groups = fingerprint.find_audio_duplicates(
                    lib,
                    on_count=lambda d, t: counts.append((d, t)),
                    on_group=lambda root, grp, rep: streamed.append((root, [r["title"] for r in grp], rep)),
                )

                self.assertEqual(len(groups), 1)
                self.assertEqual([r["title"] for r in groups[0]], ["Song A1", "Song A2", "Song A3"])
                self.assertTrue(counts)
                self.assertEqual(counts[-1], (4, 4))
                self.assertGreaterEqual(len(streamed), 2)
                self.assertEqual(streamed[-1][1], ["Song A1", "Song A2", "Song A3"])

                # Cancellation before start returns empty immediately
                ev = threading.Event()
                ev.set()
                cancelled_groups = fingerprint.find_audio_duplicates(lib, cancel=ev)
                self.assertEqual(cancelled_groups, [])
            finally:
                lib.close()




    def test_find_audio_duplicates_supports_pause_and_resume(self):
        rng = random.Random(21)
        fp1 = [rng.getrandbits(32) for _ in range(120)]
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib.db")
            try:
                with lib.tx():
                    for idx in (1, 2):
                        lib.conn.execute(
                            "INSERT INTO tracks(key,artist,title,duration,fingerprint,local_path) VALUES(?,?,?,?,?,?)",
                            (f"p{idx}", "Artist", f"Track {idx}", 180.0 + idx * 0.1, fingerprint.encode(fp1), f"p{idx}.mp3"),
                        )
                pause_ev = threading.Event()
                pause_ev.set()
                res = []
                db_path = Path(tmp) / "lib.db"

                def run_worker():
                    wlib = Library(db_path)
                    try:
                        res.append(fingerprint.find_audio_duplicates(wlib, pause=pause_ev))
                    finally:
                        wlib.close()

                t = threading.Thread(target=run_worker)
                t.start()
                t.join(timeout=0.15)
                self.assertTrue(t.is_alive())
                pause_ev.clear()
                t.join(timeout=2.0)
                self.assertFalse(t.is_alive())
                self.assertEqual(len(res), 1)
                self.assertEqual(len(res[0]), 1)
            finally:
                lib.close()


if __name__ == "__main__":
    unittest.main()
