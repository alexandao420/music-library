"""Tests for tool_history.unmark_many returning edited tracks to 'Not checked'."""

import contextlib
import sqlite3

from musiclib import tool_history


class _FakeLib:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("CREATE TABLE tracks(id INTEGER PRIMARY KEY, artist TEXT, title TEXT, local_path TEXT)")
        self.conn.executemany(
            "INSERT INTO tracks VALUES(?,?,?,?)",
            [(1, "A", "T1", "/a.mp3"), (2, "B", "T2", "/b.mp3"), (3, "C", "T3", "/c.mp3")],
        )

    @contextlib.contextmanager
    def tx(self):
        with self.conn:
            yield


def test_unmark_many_moves_tracks_back_to_not_checked():
    lib = _FakeLib()
    tool_history.mark_statuses(
        lib,
        "fix_tags",
        [(1, "verified:itunes"), (2, "unmatched"), (3, "verified:musicbrainz")],
    )
    rows = lib.conn.execute("SELECT * FROM tracks ORDER BY id").fetchall()
    assert [r["id"] for r in tool_history.filter_by_match_mode(lib, "fix_tags", rows, "Not checked")] == []

    removed = tool_history.unmark_many(lib, "fix_tags", [1, 2])
    assert removed == 2

    unchecked = tool_history.filter_by_match_mode(lib, "fix_tags", rows, "Not checked")
    assert [r["id"] for r in unchecked] == [1, 2]
    matched = tool_history.filter_by_match_mode(lib, "fix_tags", rows, "Matched")
    assert [r["id"] for r in matched] == [3]
