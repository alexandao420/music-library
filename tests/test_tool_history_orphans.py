"""Tests ensuring orphaned tool_runs rows from deleted/merged tracks are ignored and pruned."""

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
            [(1, "A", "T1", "/a.mp3"), (2, "B", "T2", "/b.mp3")],
        )

    @contextlib.contextmanager
    def tx(self):
        with self.conn:
            yield


def test_tool_history_ignores_and_prunes_orphaned_track_ids():
    lib = _FakeLib()
    # Mark live tracks 1 and 2, plus orphaned IDs 999 and 1000 (simulating merged/deleted tracks).
    tool_history.mark_statuses(
        lib,
        "fix_tags",
        [(1, "verified:itunes"), (2, "unmatched"), (999, "verified:itunes"), (1000, "unmatched")],
    )

    assert tool_history.count_seen(lib, "fix_tags") == 2
    assert tool_history.seen_ids(lib, "fix_tags") == {1, 2}
    assert tool_history.verified_ids(lib, "fix_tags") == {1}

    cleared = tool_history.clear_history(lib, "fix_tags")
    assert cleared == 2
    remaining = lib.conn.execute("SELECT COUNT(*) FROM tool_runs").fetchone()[0]
    remaining_log = lib.conn.execute("SELECT COUNT(*) FROM tool_run_log WHERE track_id IN (999, 1000)").fetchone()[0]
    assert remaining == 0
    assert remaining_log == 0
