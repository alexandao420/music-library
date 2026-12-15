"""Pure business-logic services decoupled from Tkinter UI."""
from .app_state import AppState, EventBus
from .folder_cleanup import FolderCleanupResult, delete_folders, infer_music_root, scan_empty_folders
from .library_audit import TrashResult, format_file_size, run_invalid_scan_with_history, trash_invalid_tracks

__all__ = [
    "AppState",
    "EventBus",
    "FolderCleanupResult",
    "TrashResult",
    "delete_folders",
    "format_file_size",
    "infer_music_root",
    "run_invalid_scan_with_history",
    "scan_empty_folders",
    "trash_invalid_tracks",
]
