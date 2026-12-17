"""Tests for pause/resume and persistent checkpointing across scanners."""
import sys
import threading
import types
from unittest import mock

from musiclib import tags


def test_tag_library_skip_ids_and_on_checked(tmp_path):
    files = []
    for i in range(4):
        p = tmp_path / f"s_{i}.mp3"
        p.write_bytes(b"id3")
        files.append({"id": i + 1, "local_path": str(p), "artist": f"A{i}", "title": f"T{i}"})

    class _FakeLib:
        def tracks(self, playlist=None, local=True):
            return list(files)

    class _FakeFile:
        def __init__(self, d):
            self.tags = d

        def get(self, k):
            v = self.tags.get(k)
            return [v] if v else None

    fake_mutagen = types.ModuleType("mutagen")
    fake_mutagen.File = lambda path, easy=True: _FakeFile(
        {"artist": "A", "title": "T"} if path.endswith(("s_0.mp3", "s_1.mp3")) else {}
    )

    checked = []
    with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
        # Skip track 1 (already checked previously). Track 2 already has tags -> reported to on_checked.
        # Tracks 3 & 4 are missing tags -> returned in todo.
        todo, _ = tags.tag_library(
            _FakeLib(),
            skip_ids={1},
            on_checked=checked.append,
            workers=1,
        )

    assert [r["id"] for r, _ in todo] == [3, 4]
    assert checked == [2]


def test_fix_tags_resume_cursor_uses_list_position():
    added = {}
    if "tkinter" not in sys.modules:
        tk = types.ModuleType("tkinter")
        for sub in ("ttk", "messagebox", "filedialog", "simpledialog"):
            m = types.ModuleType(f"tkinter.{sub}")
            setattr(tk, sub, m)
            sys.modules[f"tkinter.{sub}"] = m
            added[f"tkinter.{sub}"] = m
        sys.modules["tkinter"] = tk
        added["tkinter"] = tk
    if "rapidfuzz" not in sys.modules:
        try:
            import rapidfuzz  # noqa: F401
        except ImportError:
            rf = types.ModuleType("rapidfuzz")
            fuzz = types.ModuleType("rapidfuzz.fuzz")
            fuzz.ratio = lambda a, b: 0
            fuzz.token_sort_ratio = lambda a, b: 0
            rf.fuzz = fuzz
            sys.modules["rapidfuzz"] = rf
            sys.modules["rapidfuzz.fuzz"] = fuzz
            added["rapidfuzz"] = rf
            added["rapidfuzz.fuzz"] = fuzz

    try:
        from musiclib.ui import fix_tags_dialog as ftd

        class _Store:
            def __init__(self):
                self.data = {}

            def get_setting(self, k, d=""):
                return self.data.get(k, d)

            def set_setting(self, k, v):
                if v is None:
                    self.data.pop(k, None)
                else:
                    self.data[k] = v

        dlg = object.__new__(ftd.FixTagsDialog)
        dlg.win = None
        dlg.app = types.SimpleNamespace(lib=_Store())
        # Intentionally unsorted by ID (alphabetical order simulation)
        rows = [{"id": 50}, {"id": 10}, {"id": 99}, {"id": 3}]
        dlg.app.lib.set_setting(dlg._resume_key("Unmatched only"), "10")

        with mock.patch.object(ftd.messagebox, "askyesnocancel", return_value=True, create=True):
            res = dlg._apply_resume_cursor(rows, "Unmatched only", "Test")
        assert [r["id"] for r in res] == [99, 3]
    finally:
        for k in added:
            sys.modules.pop(k, None)


def test_tag_library_pause_and_cancel(tmp_path):
    p = tmp_path / "p.mp3"
    p.write_bytes(b"id3")
    rows = [{"id": 1, "local_path": str(p), "artist": "A", "title": "T"}]
    pause = threading.Event()
    cancel = threading.Event()
    pause.set()
    cancel.set()

    todo, changed = tags.tag_library(None, rows=rows, pause=pause, cancel=cancel, workers=1)
    assert todo == []
    assert changed == []
