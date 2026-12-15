"""Headless business logic for invalid/corrupt file auditing and cleanup."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .. import backup, files, invalid_files, tool_history
from ..db import Library


@dataclass
class TrashResult:
    """Outcome of moving invalid audio files to the Recycle Bin / Trash."""

    gone_items: list[dict[str, Any]] = field(default_factory=list)
    left_paths: set[str] = field(default_factory=set)


def format_file_size(size_bytes: int) -> str:
    """Format a byte count into a compact human-readable label."""
    if size_bytes <= 0:
        return "0 B"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def trash_invalid_tracks(
    lib: Library,
    db_path: str,
    chosen_items: list[dict[str, Any]],
    *,
    remove_from_library: bool = False,
    release_paths_fn: Callable[[set[str]], Any] | None = None,
) -> TrashResult:
    """Back up DB, trash selected invalid files, and update or remove DB track rows."""
    if not chosen_items:
        return TrashResult()

    paths = [it["local_path"] for it in chosen_items]
    if release_paths_fn is not None:
        release_paths_fn(set(paths))
    backup.backup_database(db_path, reason="pre-trash-invalid")
    left = set(files.trash(paths))
    gone_items = [it for it in chosen_items if it["local_path"] not in left]
    if gone_items:
        if remove_from_library:
            files.remove_tracks(lib, [it["track_id"] for it in gone_items])
        else:
            files.forget_files(lib, {it["track_id"]: it["local_path"] for it in gone_items})
    return TrashResult(gone_items=gone_items, left_paths=left)


def run_invalid_scan_with_history(
    db_path: str,
    *,
    skip_ids: Iterable[int],
    on_count: Callable[[int, int], Any] | None = None,
    on_found: Callable[[dict[str, Any]], Any] | None = None,
    cancel: Any = None,
    pause: Any = None,
    flush_every: int = 50,
) -> int:
    """Run invalid-file scan on a dedicated DB connection, persisting checked history in batches."""
    lib = Library(db_path)
    checked_buf: list[int] = []
    total_checked = 0

    def flush() -> None:
        if checked_buf:
            tool_history.mark_many(lib, "invalid_files", checked_buf)
            checked_buf.clear()

    def on_checked(tid: int) -> None:
        nonlocal total_checked
        total_checked += 1
        checked_buf.append(tid)
        if len(checked_buf) >= flush_every:
            flush()

    try:
        invalid_files.scan_invalid_files(
            lib,
            skip_ids=set(skip_ids),
            on_count=on_count,
            on_found=on_found,
            on_checked=on_checked,
            cancel=cancel,
            pause=pause,
        )
    finally:
        try:
            flush()
        finally:
            lib.close()
    return total_checked
