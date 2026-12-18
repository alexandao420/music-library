"""Per-tool incremental track checkpointing, match effectiveness analytics, and CSV export."""
from __future__ import annotations

import csv
import time
from datetime import datetime
from pathlib import Path

from .normalize import fold, has_words, search_words

_DDL = """
CREATE TABLE IF NOT EXISTS tool_runs (
    tool TEXT NOT NULL,
    track_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'done',
    ts REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 1,
    first_ts REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (tool, track_id)
)
"""

_LOG_DDL = """
CREATE TABLE IF NOT EXISTS tool_run_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool TEXT NOT NULL,
    track_id INTEGER NOT NULL,
    prev_status TEXT NOT NULL DEFAULT '',
    new_status TEXT NOT NULL,
    ts REAL NOT NULL
)
"""


def _ensure_table(lib) -> None:
    lib.conn.execute(_DDL)
    lib.conn.execute(_LOG_DDL)
    cols = {r[1] for r in lib.conn.execute("PRAGMA table_info(tool_runs)")}
    if "attempts" not in cols:
        lib.conn.execute("ALTER TABLE tool_runs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 1")
    if "first_ts" not in cols:
        lib.conn.execute("ALTER TABLE tool_runs ADD COLUMN first_ts REAL NOT NULL DEFAULT 0")


def _has_tracks(lib) -> bool:
    """Return True when the tracks table exists and contains at least one row."""
    try:
        return lib.conn.execute("SELECT 1 FROM tracks LIMIT 1").fetchone() is not None
    except Exception:
        return False


def prune_orphans(lib) -> int:
    """Delete tool_runs and tool_run_log entries whose track_id no longer exists in tracks."""
    _ensure_table(lib)
    if not _has_tracks(lib):
        return 0
    with lib.tx():
        cur = lib.conn.execute(
            "DELETE FROM tool_runs WHERE track_id NOT IN (SELECT id FROM tracks)"
        )
        lib.conn.execute(
            "DELETE FROM tool_run_log WHERE track_id NOT IN (SELECT id FROM tracks)"
        )
    return int(cur.rowcount or 0)


def seen_ids(lib, tool: str) -> set[int]:
    _ensure_table(lib)
    if _has_tracks(lib):
        rows = lib.conn.execute(
            "SELECT track_id FROM tool_runs WHERE tool=? AND track_id IN (SELECT id FROM tracks)",
            (tool,),
        ).fetchall()
    else:
        rows = lib.conn.execute("SELECT track_id FROM tool_runs WHERE tool=?", (tool,)).fetchall()
    return {int(r[0]) for r in rows}


def status_map(lib, tool: str) -> dict[int, str]:
    """Return {track_id: status} for all live tracks recorded under *tool*."""
    _ensure_table(lib)
    if _has_tracks(lib):
        rows = lib.conn.execute(
            "SELECT track_id, status FROM tool_runs WHERE tool=? AND track_id IN (SELECT id FROM tracks)",
            (tool,),
        ).fetchall()
    else:
        rows = lib.conn.execute("SELECT track_id, status FROM tool_runs WHERE tool=?", (tool,)).fetchall()
    return {int(r[0]): str(r[1] or "done") for r in rows}


def verified_ids(lib, tool: str) -> set[int]:
    """Return track IDs whose status starts with 'verified:'."""
    return {tid for tid, st in status_map(lib, tool).items() if st.startswith("verified:")}


def count_seen(lib, tool: str) -> int:
    _ensure_table(lib)
    if _has_tracks(lib):
        row = lib.conn.execute(
            "SELECT COUNT(*) FROM tool_runs WHERE tool=? AND track_id IN (SELECT id FROM tracks)",
            (tool,),
        ).fetchone()
    else:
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
    mark_statuses(lib, tool, [(int(tid), status) for tid in track_ids])


def mark_statuses(lib, tool: str, items: list[tuple[int, str]]) -> None:
    """Batch-record (track_id, status) pairs under *tool*, tracking attempts and history."""
    if not items:
        return
    _ensure_table(lib)
    now = time.time()
    prev_map = {
        int(r[0]): (str(r[1] or ""), int(r[2] or 1), float(r[3] or 0.0))
        for r in lib.conn.execute(
            "SELECT track_id, status, attempts, first_ts FROM tool_runs WHERE tool=?",
            (tool,),
        ).fetchall()
    }
    upsert_rows = []
    log_rows = []
    for raw_tid, raw_st in items:
        tid = int(raw_tid)
        st = str(raw_st or "done")
        prev = prev_map.get(tid)
        if prev is None:
            prev_st, attempts, first_ts = "", 1, now
        else:
            prev_st, old_att, old_first = prev
            attempts = old_att + 1
            first_ts = old_first if old_first > 0 else now
            if prev_st.startswith("verified:") and st in ("unmatched", "local_only"):
                # Keep previously verified match when a re-scan hits a temporary failure / miss.
                st = prev_st
        prev_map[tid] = (st, attempts, first_ts)
        upsert_rows.append((tool, tid, st, now, attempts, first_ts))
        log_rows.append((tool, tid, prev_st, st, now))
    with lib.tx():
        lib.conn.executemany(
            "INSERT OR REPLACE INTO tool_runs(tool, track_id, status, ts, attempts, first_ts) VALUES(?,?,?,?,?,?)",
            upsert_rows,
        )
        lib.conn.executemany(
            "INSERT INTO tool_run_log(tool, track_id, prev_status, new_status, ts) VALUES(?,?,?,?,?)",
            log_rows,
        )


def unmark_many(lib, tool: str, track_ids: list[int]) -> int:
    """Remove *track_ids* from *tool*'s history so they return to 'Not checked'."""
    ids = [int(tid) for tid in track_ids]
    if not ids:
        return 0
    _ensure_table(lib)
    removed = 0
    with lib.tx():
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            ph = ",".join("?" for _ in chunk)
            cur = lib.conn.execute(
                f"DELETE FROM tool_runs WHERE tool=? AND track_id IN ({ph})",
                (tool, *chunk),
            )
            removed += int(cur.rowcount or 0)
    return removed


def clear_history(lib, tool: str) -> int:
    prune_orphans(lib)
    with lib.tx():
        cur = lib.conn.execute("DELETE FROM tool_runs WHERE tool=?", (tool,))
    return int(cur.rowcount or 0)


def recovered_ids(lib, tool: str = "fix_tags") -> set[int]:
    """Track IDs that were once recorded as 'unmatched' and are now 'verified:*'."""
    _ensure_table(lib)
    ever_unm = {
        int(r[0])
        for r in lib.conn.execute(
            "SELECT DISTINCT track_id FROM tool_run_log WHERE tool=? AND (prev_status='unmatched' OR new_status='unmatched')",
            (tool,),
        ).fetchall()
    }
    return ever_unm & verified_ids(lib, tool)


def match_summary(lib, tool: str = "fix_tags") -> dict:
    """Aggregate effectiveness metrics for *tool* across the library's local tracks."""
    _ensure_table(lib)
    local_tracks = [r for r in lib.tracks(local=True) if _row_get(r, 'local_path', '')]
    local_ids = {int(r["id"]) for r in local_tracks}
    smap = status_map(lib, tool)
    rec = recovered_ids(lib, tool) & local_ids

    matched = 0
    unmatched = 0
    other = 0
    by_source: dict[str, int] = {}
    for tid in local_ids:
        st = smap.get(tid)
        if st is None:
            continue
        if st.startswith("verified:"):
            matched += 1
            src = st.split(":", 1)[1].strip() or "Verified"
            by_source[src] = by_source.get(src, 0) + 1
        elif st == "unmatched":
            unmatched += 1
        else:
            other += 1

    checked = matched + unmatched + other
    total_local = len(local_ids)
    unchecked = max(0, total_local - checked)
    match_rate = (matched / checked * 100.0) if checked > 0 else 0.0
    return {
        "total_local": total_local,
        "checked": checked,
        "unchecked": unchecked,
        "matched": matched,
        "unmatched": unmatched,
        "other": other,
        "recovered": len(rec),
        "match_rate": round(match_rate, 1),
        "by_source": dict(sorted(by_source.items(), key=lambda kv: (-kv[1], kv[0].lower()))),
    }


def _row_get(row, key, default=""):
    try:
        val = row[key]
        return default if val is None else val
    except (KeyError, IndexError, TypeError):
        return default


def match_details(lib, tool: str = "fix_tags", mode: str = "unmatched", query: str = "") -> list[dict]:
    """Return detailed per-track match records for 'unmatched', 'matched', 'recovered', or 'both'."""
    _ensure_table(lib)
    m = (mode or "both").strip().lower()
    run_info = {
        int(r[0]): (str(r[1] or ""), int(r[2] or 1), float(r[3] or 0.0))
        for r in lib.conn.execute(
            "SELECT track_id, status, attempts, ts FROM tool_runs WHERE tool=?",
            (tool,),
        ).fetchall()
    }
    rec = recovered_ids(lib, tool)
    words = search_words(query)
    out = []
    for r in lib.tracks(local=True):
        if not _row_get(r, 'local_path', ''):
            continue
        tid = int(r["id"])
        info = run_info.get(tid)
        if info is None:
            continue
        status, attempts, ts = info
        is_matched = status.startswith("verified:")
        is_unmatched = status == "unmatched"
        is_recovered = tid in rec
        if m == "unmatched" and not is_unmatched:
            continue
        if m == "matched" and not is_matched:
            continue
        if m == "recovered" and not is_recovered:
            continue
        if m in ("both", "all") and not (is_matched or is_unmatched):
            continue

        artist = str(_row_get(r, "artist", ""))
        title = str(_row_get(r, "title", ""))
        album = str(_row_get(r, "album", ""))
        year = str(_row_get(r, "year", ""))
        genre = str(_row_get(r, "genre", ""))
        path = str(_row_get(r, "local_path", ""))
        source = status.split(":", 1)[1].strip() if is_matched else ("Unmatched" if is_unmatched else status)

        if words:
            hay = fold(f"{artist} {title} {album} {source} {path}")
            if not has_words(hay, words):
                continue

        out.append({
            "track_id": tid,
            "row": r,
            "artist": artist,
            "title": title,
            "album": album,
            "year": year,
            "genre": genre,
            "local_path": path,
            "status": status,
            "source": source,
            "attempts": attempts,
            "last_ts": ts,
            "recovered": is_recovered,
        })
    out.sort(key=lambda d: (0 if d["status"] == "unmatched" else 1, d["artist"].lower(), d["title"].lower()))
    return out


def export_match_csv(lib, path: str | Path, tool: str = "fix_tags", mode: str = "unmatched") -> int:
    """Export filtered match/unmatched records to a UTF-8 BOM CSV file. Returns row count."""
    items = match_details(lib, tool=tool, mode=mode)
    out_path = Path(path)
    with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([
            "Track ID", "Status", "Source", "Attempts", "Last Checked",
            "Recovered", "Artist", "Title", "Album", "Year", "Genre", "File Path",
        ])
        for it in items:
            dt = datetime.fromtimestamp(it["last_ts"]).strftime("%Y-%m-%d %H:%M") if it["last_ts"] else ""
            w.writerow([
                it["track_id"],
                "Matched" if it["status"].startswith("verified:") else "Unmatched",
                it["source"],
                it["attempts"],
                dt,
                "Yes" if it["recovered"] else "No",
                it["artist"],
                it["title"],
                it["album"],
                it["year"],
                it["genre"],
                it["local_path"],
            ])
    return len(items)
