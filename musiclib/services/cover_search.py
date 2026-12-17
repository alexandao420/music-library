"""Headless cover-art hashing (exact SHA-256 + perceptual dHash) and similarity search."""
from __future__ import annotations

from collections.abc import Callable
import concurrent.futures
import hashlib
import io
import time
from pathlib import Path
from typing import Any

from .. import log, tags
from ..scan_config import get_scan_workers

logger = log.get_logger(__name__)


def compute_dhash(cover_bytes: bytes | None) -> str | None:
    """Compute a 64-bit difference hash (16 hex chars) for `cover_bytes` using Pillow, or None."""
    if not cover_bytes:
        return None
    try:
        from PIL import Image

        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)
        with Image.open(io.BytesIO(cover_bytes)) as img:
            gray = img.convert("L").resize((9, 8), resample)
            pixels = list(gray.getdata())
        bits = 0
        for row in range(8):
            offset = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        logger.debug("Could not compute cover dHash", exc_info=True)
        return None


def compute_cover_hashes(cover_bytes: bytes | None) -> tuple[str, str | None]:
    """Return `(sha256_hex, dhash_hex)` for `cover_bytes`, or `("", None)` when absent."""
    if not cover_bytes:
        return "", None
    sha = hashlib.sha256(cover_bytes).hexdigest()
    return sha, compute_dhash(cover_bytes)


def dhash_distance(hex_a: str | None, hex_b: str | None) -> int | None:
    """Return Hamming distance (0..64) between two 16-char hex dHashes, or None if invalid."""
    if not hex_a or not hex_b:
        return None
    try:
        return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()
    except ValueError:
        return None


def _read_hashes_for_path(path: str | None) -> tuple[str, str | None]:
    if not path or not Path(path).is_file():
        return "", None
    raw = tags.read_cover(path)
    return compute_cover_hashes(raw)


def ensure_track_cover_hash(lib: Any, track_id: int, *, force: bool = False) -> tuple[str, str | None, bytes | None]:
    """Ensure `track_id` has cached cover hashes in DB and return `(sha, dhash, raw_cover_bytes)`."""
    row = lib.conn.execute(
        "SELECT id, local_path, cover_hash, cover_dhash FROM tracks WHERE id=?",
        (int(track_id),),
    ).fetchone()
    if row is None:
        return "", None, None
    lp = row["local_path"]
    raw_bytes = tags.read_cover(lp) if lp and Path(lp).is_file() else None
    if not force and row["cover_hash"] is not None:
        return row["cover_hash"], row["cover_dhash"], raw_bytes
    sha, dhash = compute_cover_hashes(raw_bytes)
    with lib.tx():
        lib.conn.execute(
            "UPDATE tracks SET cover_hash=?, cover_dhash=? WHERE id=?",
            (sha, dhash, int(track_id)),
        )
    return sha, dhash, raw_bytes


def count_unindexed_covers(lib: Any) -> int:
    """Return count of local tracks whose cover_hash has not been indexed yet."""
    row = lib.conn.execute(
        "SELECT COUNT(*) FROM tracks WHERE local_path IS NOT NULL AND cover_hash IS NULL"
    ).fetchone()
    return int(row[0]) if row else 0


def index_cover_hashes(
    lib: Any,
    *,
    rows: list[Any] | None = None,
    force: bool = False,
    on_count: Callable[[int, int], Any] | None = None,
    cancel: Any = None,
    pause: Any = None,
    workers: int | None = None,
) -> dict[str, Any]:
    """Index `cover_hash` and `cover_dhash` for local tracks in parallel batches."""
    if rows is not None:
        todo = [
            (int(r["id"]), r["local_path"])
            for r in rows
            if r["local_path"] and (force or r["cover_hash"] is None)
        ]
    elif force:
        todo = [
            (int(r[0]), r[1])
            for r in lib.conn.execute("SELECT id, local_path FROM tracks WHERE local_path IS NOT NULL")
        ]
    else:
        todo = [
            (int(r[0]), r[1])
            for r in lib.conn.execute(
                "SELECT id, local_path FROM tracks WHERE local_path IS NOT NULL AND cover_hash IS NULL"
            )
        ]

    total = len(todo)
    if total == 0:
        if on_count is not None:
            on_count(0, 0)
        return {"checked": 0, "with_cover": 0, "no_cover": 0, "cancelled": False}

    if workers is None:
        workers = get_scan_workers(lib)
    workers = max(1, min(8, int(workers)))
    checked = 0
    with_cover = 0
    no_cover = 0
    pending_updates: list[tuple[str, str | None, int]] = []

    def _flush() -> None:
        if not pending_updates:
            return
        with lib.tx():
            lib.conn.executemany(
                "UPDATE tracks SET cover_hash=?, cover_dhash=? WHERE id=?",
                pending_updates,
            )
        pending_updates.clear()

    chunk = 100
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        def _wait():
            while pause is not None and pause.is_set():
                if cancel is not None and cancel.is_set():
                    return False
                time.sleep(0.05)
            return not (cancel is not None and cancel.is_set())

        for i in range(0, total, chunk):
            if not _wait():
                break
            part = todo[i : i + chunk]
            paths = [lp for _tid, lp in part]
            for (tid, _lp), (sha, dhash) in zip(part, pool.map(_read_hashes_for_path, paths)):
                if not _wait():
                    break
                pending_updates.append((sha, dhash, tid))
                checked += 1
                if sha:
                    with_cover += 1
                else:
                    no_cover += 1
                if len(pending_updates) >= 100:
                    _flush()
                if on_count is not None and (checked == total or checked % 25 == 0):
                    on_count(checked, total)
    _flush()
    if on_count is not None:
        on_count(checked, total)
    return {
        "checked": checked,
        "with_cover": with_cover,
        "no_cover": no_cover,
        "cancelled": bool(cancel is not None and cancel.is_set()),
    }


def find_matching_covers(
    lib: Any,
    target_track_id: int,
    *,
    include_similar: bool = True,
    max_distance: int = 6,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Find all indexed tracks sharing the same (or visually similar) cover art as `target_track_id`."""
    target_sha, target_dhash, raw_bytes = ensure_track_cover_hash(lib, target_track_id)
    target_row = lib.conn.execute("SELECT * FROM tracks WHERE id=?", (int(target_track_id),)).fetchone()
    info = {
        "track_id": int(target_track_id),
        "artist": (target_row["artist"] if target_row else "") or "",
        "title": (target_row["title"] if target_row else "") or "",
        "has_cover": bool(target_sha),
        "cover_hash": target_sha,
        "cover_dhash": target_dhash,
        "cover_bytes": raw_bytes,
        "unindexed": count_unindexed_covers(lib),
    }
    if not target_sha:
        return info, []

    rows = lib.conn.execute(
        "SELECT * FROM tracks WHERE local_path IS NOT NULL AND cover_hash IS NOT NULL AND cover_hash <> ''"
    ).fetchall()

    matches: list[dict[str, Any]] = []
    for r in rows:
        tid = int(r["id"])
        r_sha = r["cover_hash"]
        r_dhash = r["cover_dhash"]
        if r_sha == target_sha:
            matches.append(
                {
                    "row": r,
                    "track_id": tid,
                    "is_target": tid == int(target_track_id),
                    "match_type": "Exact",
                    "distance": 0,
                }
            )
            continue
        if include_similar and target_dhash and r_dhash:
            dist = dhash_distance(target_dhash, r_dhash)
            if dist is not None and dist <= max_distance:
                matches.append(
                    {
                        "row": r,
                        "track_id": tid,
                        "is_target": tid == int(target_track_id),
                        "match_type": f"Similar ({dist} bit{'s' if dist != 1 else ''})",
                        "distance": dist,
                    }
                )

    matches.sort(
        key=lambda m: (
            0 if m["is_target"] else 1,
            m["distance"],
            (m["row"]["artist"] or "").casefold(),
            (m["row"]["title"] or "").casefold(),
        )
    )
    return info, matches
