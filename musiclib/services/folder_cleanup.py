"""Headless scanning and safe Recycle Bin cleanup for empty and cover-only folders."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any

from .. import files, log

logger = log.get_logger(__name__)

COVER_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
OS_JUNK_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}


@dataclass
class FolderCleanupResult:
    """Outcome of moving empty / cover-only folders to the Recycle Bin / Trash."""

    deleted: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def infer_music_root(lib: Any) -> str:
    """Infer a sensible default root folder from indexed local tracks or settings."""
    try:
        rows = lib.tracks(local=True)
        parents = []
        for r in rows[:500]:
            lp = r["local_path"]
            if lp:
                parents.append(str(Path(lp).parent))
        if parents:
            common = os.path.commonpath(parents)
            if common and os.path.isdir(common):
                return common
    except Exception:
        logger.debug("Could not infer common music root", exc_info=True)
    try:
        dl = lib.get_setting("download_dir")
        if dl and os.path.isdir(dl):
            return dl
    except Exception:
        logger.debug("Could not read download_dir setting", exc_info=True)
    return ""


def _dir_is_safe_to_delete(path: str, *, include_cover_only: bool = True) -> bool:
    """Verify on disk right before deletion that `path` has no subdirs or non-cover files."""
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.is_dir(follow_symlinks=False):
                    return False
                name_low = entry.name.lower()
                if name_low in OS_JUNK_NAMES:
                    continue
                ext = os.path.splitext(name_low)[1]
                if include_cover_only and ext in COVER_EXT:
                    continue
                return False
        return True
    except OSError:
        return False


def scan_empty_folders(
    root: str | Path,
    *,
    include_cover_only: bool = True,
    on_progress: Callable[[int, int], Any] | None = None,
    cancel: Any = None,
) -> list[dict[str, Any]]:
    """Scan `root` bottom-up and return removable empty or cover-only subfolders.

    Never includes `root` itself. Each returned dict has:
    `path`, `kind` ("Empty" or "Cover only"), `cover_count`, `cover_names`, `size`, `depth`.
    """
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        raise ValueError(f"Folder does not exist: {root}")

    results: list[dict[str, Any]] = []
    scanned_dirs = 0

    def _walk(dir_path: str, depth: int) -> bool:
        """Return True if `dir_path` itself is removable (empty or cover-only)."""
        nonlocal scanned_dirs
        if cancel is not None and cancel.is_set():
            return False

        scanned_dirs += 1
        if on_progress is not None and (scanned_dirs == 1 or scanned_dirs % 100 == 0):
            on_progress(scanned_dirs, len(results))

        kept_children = False
        other_files = 0
        cover_names: list[str] = []
        total_size = 0

        try:
            with os.scandir(dir_path) as it:
                entries = list(it)
        except OSError:
            return False

        for entry in entries:
            if cancel is not None and cancel.is_set():
                return False
            try:
                if entry.is_dir(follow_symlinks=False):
                    child_removable = _walk(entry.path, depth + 1)
                    if not child_removable:
                        kept_children = True
                elif entry.is_file(follow_symlinks=False):
                    name_low = entry.name.lower()
                    if name_low in OS_JUNK_NAMES:
                        try:
                            total_size += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
                        continue
                    ext = os.path.splitext(name_low)[1]
                    if ext in COVER_EXT:
                        cover_names.append(entry.name)
                        try:
                            total_size += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
                    else:
                        other_files += 1
                else:
                    other_files += 1
            except OSError:
                other_files += 1

        if depth == 0:
            return False  # never remove the root folder itself

        if kept_children or other_files > 0:
            return False
        if not include_cover_only and cover_names:
            return False

        kind = "Cover only" if cover_names else "Empty"
        results.append(
            {
                "path": dir_path,
                "kind": kind,
                "cover_count": len(cover_names),
                "cover_names": ", ".join(cover_names[:4]) + ("..." if len(cover_names) > 4 else ""),
                "size": total_size,
                "depth": depth,
            }
        )
        return True

    _walk(str(root_path), 0)
    if on_progress is not None:
        on_progress(scanned_dirs, len(results))
    return results


def delete_folders(
    folder_paths: Iterable[str],
    *,
    include_cover_only: bool = True,
    batch_size: int = 200,
    on_progress: Callable[[int, int], Any] | None = None,
    cancel: Any = None,
) -> FolderCleanupResult:
    """Move selected folders to the Recycle Bin / Trash safely, deepest level first."""
    unique_paths = list(dict.fromkeys(str(p) for p in folder_paths if p))
    total = len(unique_paths)
    res = FolderCleanupResult()
    if not unique_paths:
        return res

    by_depth: dict[int, list[str]] = defaultdict(list)
    for p in unique_paths:
        by_depth[len(Path(p).parts)].append(p)

    processed = 0
    for depth in sorted(by_depth.keys(), reverse=True):
        level_paths = by_depth[depth]
        safe_batch: list[str] = []
        for p in level_paths:
            if cancel is not None and cancel.is_set():
                break
            if not os.path.isdir(p):
                res.skipped.append(p)
                processed += 1
                continue
            if not _dir_is_safe_to_delete(p, include_cover_only=include_cover_only):
                res.skipped.append(p)
                processed += 1
                continue
            safe_batch.append(p)

        for i in range(0, len(safe_batch), batch_size):
            if cancel is not None and cancel.is_set():
                break
            chunk = safe_batch[i : i + batch_size]
            left = set(files.trash(chunk))
            for p in chunk:
                if p in left:
                    res.failed.append(p)
                else:
                    res.deleted.append(p)
            processed += len(chunk)
            if on_progress is not None:
                on_progress(processed, total)

    if on_progress is not None:
        on_progress(processed, total)
    return res
