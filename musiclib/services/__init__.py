"""Pure business-logic services decoupled from Tkinter UI."""
from .app_state import AppState, EventBus
from .cover_search import (
    compute_cover_hashes,
    compute_dhash,
    count_unindexed_covers,
    dhash_distance,
    ensure_track_cover_hash,
    find_matching_covers,
    index_cover_hashes,
)
from .fix_scope import choose_default_scope, filter_rows_in_folder, has_missing_metadata, resolve_scope_rows
from .folder_cleanup import FolderCleanupResult, delete_folders, infer_music_root, scan_empty_folders
from .library_audit import TrashResult, format_file_size, run_invalid_scan_with_history, trash_invalid_tracks

__all__ = [
    "AppState",
    "EventBus",
    "FolderCleanupResult",
    "TrashResult",
    "choose_default_scope",
    "compute_cover_hashes",
    "compute_dhash",
    "count_unindexed_covers",
    "delete_folders",
    "dhash_distance",
    "ensure_track_cover_hash",
    "filter_rows_in_folder",
    "find_matching_covers",
    "format_file_size",
    "has_missing_metadata",
    "index_cover_hashes",
    "infer_music_root",
    "resolve_scope_rows",
    "run_invalid_scan_with_history",
    "scan_empty_folders",
    "trash_invalid_tracks",
]
