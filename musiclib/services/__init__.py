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
from .folder_cleanup import FolderCleanupResult, delete_folders, infer_music_root, scan_empty_folders
from .library_audit import TrashResult, format_file_size, run_invalid_scan_with_history, trash_invalid_tracks

__all__ = [
    "AppState",
    "EventBus",
    "FolderCleanupResult",
    "TrashResult",
    "compute_cover_hashes",
    "compute_dhash",
    "count_unindexed_covers",
    "delete_folders",
    "dhash_distance",
    "ensure_track_cover_hash",
    "find_matching_covers",
    "format_file_size",
    "index_cover_hashes",
    "infer_music_root",
    "run_invalid_scan_with_history",
    "scan_empty_folders",
    "trash_invalid_tracks",
]
