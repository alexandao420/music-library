"""Per-tool incremental track checkpointing so long scans can skip already-processed tracks."""
from __future__ import annotations

import time

_DDL = """
CREATE TABLE IF NOT EXISTS tool_runs (
    tool TEXT NOT NULL,
    track_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'done',
    ts REAL NOT NULL,
    PRIMARY KEY (tool, track_id)
)
"""


def _ensure_table(lib) -> None:
    lib.conn.execute(_DDL)


def seen_ids(lib, tool: str) -> set[int]:
    _ensure_table(lib)
    rows = lib.conn.execute("SELECT track_id FROM tool_runs WHERE tool=?", (tool,)).fetchall()
    return {int(r[0]) for r in rows}


def status_map(lib, tool: str) -> dict[int, str]:
    """Return {track_id: status} for all tracks recorded under *tool*."""
    _ensure_table(lib)
    rows = lib.conn.execute("SELECT track_id, status FROM tool_runs WHERE tool=?", (tool,)).fetchall()
    return {int(r[0]): str(r[1] or "done") for r in rows}


def verified_ids(lib, tool: str) -> set[int]:
    """Return track IDs whose status starts with 'verified:'."""
    return {tid for tid, st in status_map(lib, tool).items() if st.startswith("verified:")}


def count_seen(lib, tool: str) -> int:
    _ensure_table(lib)
    row = lib.conn.execute("SELECT COUNT(*) FROM tool_runs WHERE tool=?", (tool,)).fetchone()
    return int(row[0]) if row else 0


def filter_unseen(lib, tool: str, rows: list) -> list:
    done = seen_ids(lib, tool)
    if not done:
        return list(rows)
    return [r for r in rows if int(r["id"]) not in done]


def filter_unverified(lib, tool: str, rows: list) -> list:
    """Return rows whose track_id is not confirmed with a 'verified:*' status."""
    verified = verified_ids(lib, tool)
    if not verified:
        return list(rows)
    return [r for r in rows if int(r["id"]) not in verified]


def unmatched_ids(lib, tool: str) -> set[int]:
    """Return track IDs whose recorded status is 'unmatched'."""
    return {tid for tid, st in status_map(lib, tool).items() if st == "unmatched"}


def filter_unmatched(lib, tool: str, rows: list) -> list:
    """Return rows whose recorded status is 'unmatched'."""
    unm = unmatched_ids(lib, tool)
    if not unm:
        return []
    return [r for r in rows if int(r["id"]) in unm]


def filter_matched(lib, tool: str, rows: list) -> list:
    """Return rows whose recorded status starts with 'verified:'."""
    ver = verified_ids(lib, tool)
    if not ver:
        return []
    return [r for r in rows if int(r["id"]) in ver]


def filter_by_match_mode(lib, tool: str, rows: list, mode: str) -> list:
    """Filter rows by 'both'/'all', 'matched', 'unmatched', or 'unchecked'/'not checked'."""
    m = (mode or "both").strip().lower()
    if m in ("both", "all", ""):
        return list(rows)
    if m == "matched":
        return filter_matched(lib, tool, rows)
    if m == "unmatched":
        return filter_unmatched(lib, tool, rows)
    if m in ("unchecked", "not checked"):
        return filter_unseen(lib, tool, rows)
    return list(rows)


def mark_many(lib, tool: str, track_ids: list[int], status: str = "done") -> None:
    if not track_ids:
        return
    _ensure_table(lib)
    now = time.time()
    with lib.tx():
        lib.conn.executemany(
            "INSERT OR REPLACE INTO tool_runs(tool, track_id, status, ts) VALUES(?,?,?,?)",
            [(tool, int(tid), status, now) for tid in track_ids],
        )


def mark_statuses(lib, tool: str, items: list[tuple[int, str]]) -> None:
    """Batch-record (track_id, status) pairs under *tool*."""
    if not items:
        return
    _ensure_table(lib)
    now = time.time()
    with lib.tx():
        lib.conn.executemany(
            "INSERT OR REPLACE INTO tool_runs(tool, track_id, status, ts) VALUES(?,?,?,?)",
            [(tool, int(tid), str(st or "done"), now) for tid, st in items],
        )


def clear_history(lib, tool: str) -> int:
    _ensure_table(lib)
    with lib.tx():
        cur = lib.conn.execute("DELETE FROM tool_runs WHERE tool=?", (tool,))
    return int(cur.rowcount or 0)
