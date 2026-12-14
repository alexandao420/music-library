import importlib
import queue
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    importlib.import_module("rapidfuzz")
except ImportError:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules["rapidfuzz"] = rf

from musiclib import invalid_files, tag_fixer, tool_history
from musiclib.db import Library
from musiclib.ui.common import _Job


class TestToolHistoryAndPause(unittest.TestCase):
    def test_tool_history_filter_mark_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib.db")
            try:
                rows = [{"id": 1}, {"id": 2}, {"id": 3}]
                self.assertEqual(len(tool_history.filter_unseen(lib, "fix_tags", rows)), 3)
                tool_history.mark_many(lib, "fix_tags", [1, 3])
                self.assertEqual(tool_history.seen_ids(lib, "fix_tags"), {1, 3})
                self.assertEqual(tool_history.count_seen(lib, "fix_tags"), 2)
                self.assertEqual(tool_history.filter_unseen(lib, "fix_tags", rows), [{"id": 2}])
                cleared = tool_history.clear_history(lib, "fix_tags")
                self.assertEqual(cleared, 2)
                self.assertEqual(len(tool_history.filter_unseen(lib, "fix_tags", rows)), 3)
            finally:
                lib.close()

    def test_job_wait_if_paused_resumes_and_cancels(self):
        job = _Job(queue.Queue())
        job.pause.set()
        done = []

        def waiter():
            done.append(job.wait_if_paused())

        t = threading.Thread(target=waiter)
        t.start()
        t.join(timeout=0.1)
        self.assertTrue(t.is_alive())
        job.pause.clear()
        t.join(timeout=1.0)
        self.assertEqual(done, [False])

        job.pause.set()
        job.cancel.set()
        self.assertTrue(job.wait_if_paused())

    def test_invalid_files_skip_ids_and_on_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "a.mp3"
            f2 = root / "b.mp3"
            f1.write_bytes(b"")
            f2.write_bytes(b"")
            lib = Library(root / "lib.db")
            try:
                with lib.tx():
                    lib.conn.execute(
                        "INSERT INTO tracks(key,artist,title,local_path) VALUES(?,?,?,?)",
                        ("k1", "A", "One", str(f1)),
                    )
                    lib.conn.execute(
                        "INSERT INTO tracks(key,artist,title,local_path) VALUES(?,?,?,?)",
                        ("k2", "B", "Two", str(f2)),
                    )
                checked = []
                fake_mutagen = types.ModuleType("mutagen")
                fake_mutagen.File = lambda _p: types.SimpleNamespace(info=types.SimpleNamespace(length=10.0))
                with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
                    res = invalid_files.scan_invalid_files(lib, skip_ids={1}, on_checked=checked.append)
                self.assertEqual([r["track_id"] for r in res], [2])
                self.assertEqual(checked, [2])
            finally:
                lib.close()

    def test_tag_fixer_on_checked_and_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            song = root / "Pink Floyd" / "Dark Side" / "01 - Time.mp3"
            song.parent.mkdir(parents=True)
            song.write_bytes(b"mp3")
            checked = []
            pause_ev = threading.Event()
            props = tag_fixer.plan_fixes(
                [{"id": 42, "artist": "01", "title": "01 - Time", "local_path": str(song)}],
                use_acoustid=False,
                use_online=False,
                on_checked=checked.append,
                pause=pause_ev,
            )
            self.assertEqual(len(props), 1)
            self.assertEqual(checked, [42])



    def test_tool_history_verification_statuses_and_filter_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib.db")
            try:
                rows = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]
                tool_history.mark_statuses(
                    lib,
                    "fix_tags",
                    [(1, "verified:iTunes"), (2, "unmatched"), (3, "local_only")],
                )
                smap = tool_history.status_map(lib, "fix_tags")
                self.assertEqual(smap[1], "verified:iTunes")
                self.assertEqual(smap[2], "unmatched")
                self.assertEqual(smap[3], "local_only")
                self.assertEqual(tool_history.verified_ids(lib, "fix_tags"), {1})
                self.assertEqual(
                    [r["id"] for r in tool_history.filter_unverified(lib, "fix_tags", rows)],
                    [2, 3, 4],
                )
                self.assertEqual(tool_history.unmatched_ids(lib, "fix_tags"), {2})
                self.assertEqual(
                    [r["id"] for r in tool_history.filter_unmatched(lib, "fix_tags", rows)],
                    [2],
                )
            finally:
                lib.close()

    def test_plan_fixes_on_status_records_verified_even_without_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            song_ok = root / "Pink Floyd - Time.mp3"
            song_ok.write_bytes(b"mp3")
            song_miss = root / "Indie Artist - Demo.mp3"
            song_miss.write_bytes(b"mp3")

            rows = [
                {
                    "id": 1,
                    "artist": "Pink Floyd",
                    "title": "Time",
                    "album": "Dark Side",
                    "year": "1973",
                    "genre": "Rock",
                    "local_path": str(song_ok),
                },
                {
                    "id": 2,
                    "artist": "Indie Artist",
                    "title": "Demo",
                    "local_path": str(song_miss),
                },
            ]
            meta_ok = {
                "artist": "Pink Floyd",
                "title": "Time",
                "album": "Dark Side",
                "year": "1973",
                "genre": "Rock",
                "cover_url": "",
                "source": "iTunes",
            }
            statuses = []
            with mock.patch.object(
                tag_fixer.tag_lookup,
                "lookup_metadata",
                side_effect=lambda a, t: meta_ok if a == "Pink Floyd" else None,
            ):
                props = tag_fixer.plan_fixes(
                    rows,
                    use_acoustid=False,
                    use_online=True,
                    on_status=lambda tid, st: statuses.append((tid, st)),
                )
            self.assertEqual(props, [])
            self.assertEqual(statuses, [(1, "verified:iTunes"), (2, "unmatched")])

            local_statuses = []
            tag_fixer.plan_fixes(
                [rows[1]],
                use_acoustid=False,
                use_online=False,
                on_status=lambda tid, st: local_statuses.append((tid, st)),
            )
            self.assertEqual(local_statuses, [(2, "local_only")])

if __name__ == "__main__":
    unittest.main()
