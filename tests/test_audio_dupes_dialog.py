"""Tests for AudioDupesDialog helpers and preferred keeper support in merge_duplicates."""
import sqlite3
import sys
import types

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

try:
    import tkinter  # noqa: F401
except ImportError:
    tk = types.ModuleType("tkinter")
    for sub in ("ttk", "messagebox", "filedialog", "simpledialog"):
        m = types.ModuleType(f"tkinter.{sub}")
        setattr(tk, sub, m)
        sys.modules[f"tkinter.{sub}"] = m
    sys.modules["tkinter"] = tk

from musiclib import dedupe as dd
from musiclib.ui import audio_dupes_dialog as add


def test_filter_and_formatting_helpers(tmp_path):
    f = tmp_path / "song.mp3"
    f.write_bytes(b"x" * 2048)
    sz, txt = add.format_file_size(str(f))
    assert sz == 2048
    assert txt == "2 KB"
    assert add.format_duration(185.2) == "3:05"
    assert add.short_path(str(f)).endswith("song.mp3")

    entries = [
        [1, [{"id": 1, "artist": "Tim Maia", "title": "Azul", "album": "", "year": "", "local_path": "a/azul.mp3"}]],
        [2, [{"id": 2, "artist": "Titãs", "title": "Flores", "album": "Õ Blésq Blom", "year": "1989", "local_path": "b/flores.mp3"}]],
    ]
    assert len(add.filter_dupe_entries(entries, "tim")) == 1
    assert add.filter_dupe_entries(entries, "1989")[0][0] == 2
    assert add.filter_dupe_entries(entries, "  ") == entries


def test_pick_keeper_and_merge_preferred_id():
    r1 = {"id": 1, "local_path": "a.mp3", "spotify_url": "https://s/1", "youtube_url": None}
    r2 = {"id": 2, "local_path": "b.mp3", "spotify_url": None, "youtube_url": None}
    assert add.pick_keeper_row([r1, r2])["id"] == 1
    assert add.pick_keeper_row([r1, r2], preferred_id=2)["id"] == 2

    merged = []

    class _FakeLib:
        def __init__(self):
            self.conn = sqlite3.connect(":memory:")

        def tx(self):
            return self.conn

        def merge_tracks(self, keep_id, drop_id):
            merged.append((keep_id, drop_id))

    removed = dd.merge_duplicates(_FakeLib(), [[r1, r2]], preferred_keep_ids={2})
    assert removed == 1
    assert merged == [(2, 1)]
