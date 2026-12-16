"""Pure scope-resolution helpers for the Fix Tags & Filenames dialog."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def has_missing_metadata(row: Any) -> bool:
    """Return True if a local track is missing artist, album, year, or genre."""
    keys = set(row.keys()) if hasattr(row, "keys") else set(row)
    if not str(row["artist"] or "").strip():
        return True
    for col in ("album", "year", "genre"):
        if col in keys and not str(row[col] or "").strip():
            return True
    return False


def choose_default_scope(
    *,
    selected_count: int,
    view_count: int,
    total_local_count: int,
    explicit_rows: bool = False,
) -> str:
    """Choose the least-surprising initial scope when opening Fix Tags & Filenames.

    - Explicit right-click / caller-provided rows -> 'selected'
    - 2+ selected tracks -> 'selected'
    - Active filter/playlist/search on screen (view < total) -> 'view'
    - Single track clicked by accident -> 'view' (or 'all' if view matches total)
    """
    if explicit_rows and selected_count > 0:
        return "selected"
    if selected_count >= 2:
        return "selected"
    if 0 < view_count < total_local_count:
        return "view"
    if view_count > 0 and selected_count == 1:
        return "view"
    return "all"


def filter_rows_in_folder(rows: list[Any], folder_path: str | Path) -> list[Any]:
    """Return local rows whose file path resides inside `folder_path`."""
    if not folder_path:
        return []
    try:
        root = Path(os.path.normcase(os.path.abspath(str(folder_path))))
    except OSError:
        return []
    out = []
    for r in rows:
        lp = r["local_path"]
        if not lp:
            continue
        try:
            p = Path(os.path.normcase(os.path.abspath(str(lp))))
            if p == root or p.is_relative_to(root):
                out.append(r)
        except (OSError, ValueError):
            continue
    return out


def resolve_scope_rows(
    lib: Any,
    scope: str,
    *,
    selected_rows: list[Any] = (),
    view_rows: list[Any] = (),
    playlist_name: str = "",
    folder_path: str = "",
    all_local_rows: list[Any] | None = None,
) -> list[Any]:
    """Resolve the list of local track rows for `scope`."""
    local_all = (
        [r for r in all_local_rows if r["local_path"]]
        if all_local_rows is not None
        else [r for r in lib.tracks(local=True) if r["local_path"]]
    )
    if scope == "selected":
        return [r for r in selected_rows if r["local_path"]]
    if scope == "view":
        return [r for r in view_rows if r["local_path"]]
    if scope == "playlist":
        if not playlist_name:
            return []
        return [r for r in lib.tracks(playlist=playlist_name, local=True) if r["local_path"]]
    if scope == "missing_meta":
        return [r for r in local_all if has_missing_metadata(r)]
    if scope == "folder":
        return filter_rows_in_folder(local_all, folder_path)
    return local_all
