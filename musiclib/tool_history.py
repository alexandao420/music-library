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


def count_seen(lib, tool: str) -> int:
    _ensure_table(lib)
    row = lib.conn.execute("SELECT COUNT(*) FROM tool_runs WHERE tool=?", (tool,)).fetchone()
    return int(row[0]) if row else 0


def filter_unseen(lib, tool: str, rows: list) -> list:
    done = seen_ids(lib, tool)
    if not done:
        return list(rows)
    return [r for r in rows if int(r["id"]) not in done]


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


def clear_history(lib, tool: str) -> int:
    _ensure_table(lib)
    with lib.tx():
        cur = lib.conn.execute("DELETE FROM tool_runs WHERE tool=?", (tool,))
    return int(cur.rowcount or 0)
