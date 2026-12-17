"""Tests for optimized tag_library scanning, todo reuse, cancellation, and UI scope."""
import sys
import threading
import types
from unittest import mock

from musiclib import tags


def _make_row(path, artist="Artist", title="Title"):
    return {"local_path": str(path), "artist": artist, "title": title}


class _FakeLib:
    def __init__(self, rows):
        self._rows = list(rows)
        self.calls = 0

    def tracks(self, playlist=None, local=True):
        self.calls += 1
        return list(self._rows)


def _fake_mutagen_module(tag_map):
    mod = types.ModuleType("mutagen")

    class _FakeFile:
        def __init__(self, data):
            self.tags = data

        def get(self, key):
            val = self.tags.get(key)
            return [val] if val else None

    def _file_fn(path, easy=True):
        return _FakeFile(tag_map.get(str(path), {}))

    mod.File = _file_fn
    return mod


def test_tag_library_reports_count_and_reuses_todo(tmp_path):
    files = []
    tag_map = {}
    for i in range(4):
        f = tmp_path / f"song_{i}.mp3"
        f.write_bytes(b"id3")
        files.append(_make_row(f, f"Artist {i}", f"Title {i}"))
        tag_map[str(f)] = {} if i % 2 == 0 else {"artist": f"Artist {i}", "title": f"Title {i}"}

    lib = _FakeLib(files)
    counts = []
    written = []

    with mock.patch.dict(sys.modules, {"mutagen": _fake_mutagen_module(tag_map)}):
        todo, changed = tags.tag_library(lib, on_count=lambda d, t: counts.append((d, t)), workers=1)
        assert lib.calls == 1
        assert len(todo) == 2
        assert changed == []
        assert counts[-1] == (4, 4)

        def _fake_write(path, artist, title, overwrite=False):
            written.append((path, artist, title))
            return ["artist", "title"]

        with mock.patch.object(tags, "write_tags", side_effect=_fake_write):
            todo2, changed2 = tags.tag_library(lib, apply=True, todo=todo)
            assert lib.calls == 1  # must not re-scan the library
            assert len(todo2) == 2
            assert len(changed2) == 2
            assert len(written) == 2


def test_tag_library_respects_rows_and_cancel(tmp_path):
    files = []
    tag_map = {}
    for i in range(5):
        f = tmp_path / f"t_{i}.mp3"
        f.write_bytes(b"id3")
        files.append(_make_row(f, f"A{i}", f"T{i}"))
        tag_map[str(f)] = {}

    lib = _FakeLib(files)
    ev = threading.Event()
    ev.set()

    with mock.patch.dict(sys.modules, {"mutagen": _fake_mutagen_module(tag_map)}):
        todo_subset, _ = tags.tag_library(lib, rows=files[:2], workers=1)
        assert lib.calls == 0
        assert len(todo_subset) == 2

        todo_cancelled, changed = tags.tag_library(lib, rows=files, cancel=ev, apply=True, workers=1)
        assert todo_cancelled == []
        assert changed == []


def test_tag_library_parallel_preserves_order(tmp_path):
    files = []
    tag_map = {}
    for i in range(40):
        f = tmp_path / f"p_{i:02d}.mp3"
        f.write_bytes(b"id3")
        files.append(_make_row(f, f"A{i}", f"T{i}"))
        tag_map[str(f)] = {} if i % 3 == 0 else {"artist": f"A{i}", "title": f"T{i}"}

    lib = _FakeLib(files)
    counts = []

    with mock.patch.dict(sys.modules, {"mutagen": _fake_mutagen_module(tag_map)}):
        todo, _ = tags.tag_library(lib, on_count=lambda d, t: counts.append((d, t)), workers=4)

    expected = [r["title"] for i, r in enumerate(files) if i % 3 == 0]
    assert [r["title"] for r, _ in todo] == expected
    assert counts[-1] == (40, 40)


def test_tag_files_ui_reuses_todo_and_supports_cancel():
    """Verify LibraryTools.tag_files and _tag_confirm flow with stubs."""
    # Ensure tkinter stubs only when running in headless environments without Tk.
    added_stubs = {}
    if "tkinter" not in sys.modules:
        tk = types.ModuleType("tkinter")
        ttk = types.ModuleType("tkinter.ttk")
        fd = types.ModuleType("tkinter.filedialog")
        mb = types.ModuleType("tkinter.messagebox")
        mb.askyesnocancel = lambda *a, **kw: None
        mb.askyesno = lambda *a, **kw: False
        mb.showinfo = lambda *a, **kw: None
        sd = types.ModuleType("tkinter.simpledialog")
        tk.ttk = ttk
        tk.filedialog = fd
        tk.messagebox = mb
        tk.simpledialog = sd
        for name, mod in [
            ("tkinter", tk),
            ("tkinter.ttk", ttk),
            ("tkinter.filedialog", fd),
            ("tkinter.messagebox", mb),
            ("tkinter.simpledialog", sd),
        ]:
            sys.modules[name] = mod
            added_stubs[name] = mod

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
            added_stubs["rapidfuzz"] = rf
            added_stubs["rapidfuzz.fuzz"] = fuzz

    try:
        import importlib
        import musiclib.ui.library_tools as lt

        importlib.reload(lt)

        class _Job:
            def __init__(self):
                self.cancel = threading.Event()
                self.pause = threading.Event()
                self.counts = []

            def count(self, d, t):
                self.counts.append((d, t))

            def __call__(self, msg):
                pass

        class _Status:
            def __init__(self):
                self.text = ""

            def set(self, val):
                self.text = val

        class _Dummy(lt.LibraryTools):
            def __init__(self):
                self.runs = []
                self.status = _Status()
                self._sel = [{"local_path": "a.mp3", "artist": "A", "title": "T"}]

            def _playlist_arg(self):
                return None

            def _selected_rows(self):
                return list(self._sel)

            def run_bg(self, label, fn, on_done=None, cancellable=False):
                self.runs.append((label, fn, on_done, cancellable))

        d = _Dummy()
        with mock.patch.object(lt.messagebox, "askyesnocancel", return_value=True), \
             mock.patch.object(lt.messagebox, "askyesno", return_value=True), \
             mock.patch.object(lt.tags, "tag_library", return_value=([(d._sel[0], ["artist"])], [1])) as tl:
            d.tag_files()
            assert len(d.runs) == 1
            label, scan_fn, on_done, cancellable = d.runs[0]
            assert cancellable is True
            assert "1" in label

            job = _Job()
            res = scan_fn(None, job)
            assert tl.call_args.kwargs["rows"] == d._sel
            assert tl.call_args.kwargs["on_count"] == job.count
            assert tl.call_args.kwargs["cancel"] is job.cancel

            on_done(res)
            assert len(d.runs) == 2
            label2, apply_fn, _, cancellable2 = d.runs[1]
            assert label2 == "Writing tags"
            assert cancellable2 is True

            job2 = _Job()
            msg = apply_fn(None, job2)
            assert msg == "Tagged 1 file(s)."
            assert tl.call_args.kwargs["apply"] is True
            assert tl.call_args.kwargs["todo"] == res[0]
    finally:
        for name in added_stubs:
            sys.modules.pop(name, None)


def test_tag_library_handles_asf_like_tag_values(tmp_path):
    """Mutagen WMA/ASF returns ASFUnicodeAttribute objects without .strip()."""
    class _ASFLike:
        def __init__(self, value):
            self._value = value

        def __str__(self):
            return self._value

    f_full = tmp_path / "full.wma"
    f_empty = tmp_path / "empty.wma"
    f_full.write_bytes(b"wma")
    f_empty.write_bytes(b"wma")
    rows = [
        _make_row(f_full, "Artist", "Title"),
        _make_row(f_empty, "Artist 2", "Title 2"),
    ]
    tag_map = {
        str(f_full): {"artist": _ASFLike("Artist"), "title": _ASFLike("Title")},
        str(f_empty): {"artist": _ASFLike("   "), "title": _ASFLike("")},
    }
    lib = _FakeLib(rows)
    with mock.patch.dict(sys.modules, {"mutagen": _fake_mutagen_module(tag_map)}):
        todo, _ = tags.tag_library(lib, workers=1)
    assert len(todo) == 1
    assert todo[0][0]["local_path"] == str(f_empty)
    assert todo[0][1] == ["artist", "title"]
