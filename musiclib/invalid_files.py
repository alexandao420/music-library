"""Scan local library files for corrupt, empty, unreadable, or missing audio files."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time

from .scan_config import get_scan_workers

_SCAN_CHUNK = 256
_PARALLEL_THRESHOLD = 32


def inspect_audio_file(path: str | Path) -> str | None:
    """Return a short reason string if `path` is invalid/corrupt, or None if valid."""
    p = Path(path)
    if not p.is_file():
        return "Missing on disk"
    try:
        size = p.stat().st_size
    except OSError as exc:
        return f"Stat error: {exc}"
    if size <= 0:
        return "Empty file (0 bytes)"

    try:
        import mutagen
    except ImportError:
        return None

    try:
        mf = mutagen.File(str(p))
    except Exception as exc:
        msg = str(exc).strip() or type(exc).__name__
        return msg[:140]

    if mf is None:
        return "Unrecognized or corrupt audio format"

    info = getattr(mf, "info", None)
    length = getattr(info, "length", None) if info is not None else None
    if length is not None and length <= 0:
        return "Zero duration / no audio stream"
    return None


def _inspect_row(r):
    path = r["local_path"]
    reason = inspect_audio_file(path)
    return r, path, reason


def scan_invalid_files(
    lib,
    *,
    include_missing: bool = False,
    skip_ids=None,
    on_count=None,
    on_found=None,
    on_checked=None,
    cancel=None,
    pause=None,
    workers: int | None = None,
) -> list[dict]:
    """Scan local tracks in `lib` and return/stream invalid file records."""
    rows = lib.conn.execute(
        "SELECT id, artist, title, local_path FROM tracks WHERE local_path IS NOT NULL ORDER BY id"
    ).fetchall()
    if skip_ids:
        rows = [r for r in rows if int(r["id"]) not in skip_ids]
    total = len(rows)
    if on_count:
        on_count(0, total)

    invalid: list[dict] = []
    last_report = time.monotonic()
    last_yield = last_report

    def _handle_result(idx, r, path, reason):
        nonlocal last_report, last_yield
        if reason and (include_missing or reason != "Missing on disk"):
            try:
                size = Path(path).stat().st_size if Path(path).is_file() else 0
            except OSError:
                size = 0
            item = {
                "track_id": r["id"],
                "artist": r["artist"] or "",
                "title": r["title"] or "",
                "local_path": path,
                "size": size,
                "reason": reason,
            }
            invalid.append(item)
            if on_found:
                on_found(item)

        if on_checked:
            on_checked(r["id"])
        now = time.monotonic()
        if on_count and (now - last_report >= 0.08 or idx == total):
            on_count(idx, total)
            last_report = now
        if now - last_yield >= 0.02:
            time.sleep(0.002)
            last_yield = time.monotonic()

    def _wait_if_paused():
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                return False
            time.sleep(0.05)
        return not (cancel is not None and cancel.is_set())

    if workers is None:
        workers = get_scan_workers(lib)
    if workers > 1 and total >= _PARALLEL_THRESHOLD:
        idx = 0
        with ThreadPoolExecutor(max_workers=min(int(workers), 8)) as ex:
            for start in range(0, total, _SCAN_CHUNK):
                if not _wait_if_paused():
                    break
                chunk = rows[start:start + _SCAN_CHUNK]
                for r, path, reason in ex.map(_inspect_row, chunk):
                    idx += 1
                    _handle_result(idx, r, path, reason)
                    if cancel is not None and cancel.is_set():
                        break
    else:
        for idx, r in enumerate(rows, 1):
            if not _wait_if_paused():
                break
            _, path, reason = _inspect_row(r)
            _handle_result(idx, r, path, reason)

    return invalid
