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


if __name__ == "__main__":
    unittest.main()
