import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from rapidfuzz import fuzz

from .dedupe import _digits, _duration_verdict
from .normalize import clean_title, norm, split_filename, strip_video_id, track_key

AUDIO_EXT = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".wma", ".aac"}


def read_tags(path: Path):
    """(artist, title, duration) from tags, falling back to 'Artist - Title' filenames."""
    artist = title = ""
    duration = None
    try:
        import mutagen

        f = mutagen.File(path, easy=True)
        if f is not None:
            artist = (f.get("artist") or [""])[0]
            title = (f.get("title") or [""])[0]
            duration = getattr(f.info, "length", None)
    except Exception:
        pass
    if not title:
        artist2, title = split_filename(path.stem)
        artist = artist or artist2
    else:
        title = strip_video_id(title)
    return artist, clean_title(artist, title), duration


def _name(artist, title):
    return f"{norm(artist)} {norm(title)}".strip()


class _Pending:
    """Tracks that still lack a file, indexed for fuzzy matching.

    With an artist, only tracks whose artist starts like it are compared. A file without an artist
    (no tags, no 'Artist - ' in the name) is compared against everything, because the artist may be
    hiding inside the title ('alt-J (Delta) Breezeblocks')."""

    def __init__(self, rows):
        self.by_prefix = defaultdict(list)
        self.everything = []
        self.taken = set()  # ids that got a file meanwhile
        for r in rows:
            entry = (r, _name(r["artist"], r["title"]))
            self.by_prefix[norm(r["artist"])[:3]].append(entry)
            self.everything.append(entry)

    def best(self, artist, title, duration, cutoff):
        """(row, score) of the best acceptable candidate, else (None, 0)."""
        name = _name(artist, title)
        pool = self.by_prefix.get(norm(artist)[:3], []) if norm(artist) else self.everything
        want = _digits(name)
        best, best_score = None, 0
        for cand, cname in pool:
            if cand["id"] in self.taken:
                continue
            s = fuzz.token_sort_ratio(name, cname)
            if s <= best_score or s < cutoff:
                continue
            if _digits(cname) != want:  # Part 1 / Part 2, Live, remix...: different songs
                continue
            if _duration_verdict(duration, cand["duration"]) == "different":
                continue
            best, best_score = cand, s
        return best, best_score

    def remove(self, track_id):
        """This track has its file now: it is no longer a candidate."""
        self.taken.add(track_id)


# A scan saves its work every this many files or seconds, whichever comes first, so the app (which writes a
# play to the same database when a song has played for 30 s) never waits long on a scan of a big folder.
COMMIT_EVERY_FILES = 200
COMMIT_EVERY_SECONDS = 0.5


def scan_folder(lib, root, fuzzy=90, add_orphans=True, on_count=None, cancel=None,
                commit_every=COMMIT_EVERY_FILES) -> dict:
    """Link audio files under root to library tracks. Unmatched files become local-only tracks.
    on_count(done, total) reports progress; set `cancel` (an Event) to stop early (what was done is kept).

    Two passes: first every file whose tags name a library song exactly is linked to it, then the rest are matched
    loosely to the songs still without a file. In one pass a near miss ("One More Tyme") listed before the exact file
    took the song, and the order of a folder listing differs between systems (by name on Windows, not on Linux)."""
    root = Path(root)
    files = sorted((Path(d) / f for d, _, fs in os.walk(root) for f in fs if Path(f).suffix.lower() in AUDIO_EXT),
                   key=lambda p: str(p).lower())
    pending = _Pending(lib.conn.execute("SELECT id,artist,title,duration FROM tracks WHERE local_path IS NULL"))
    summary = {"files": len(files), "matched": 0, "fuzzy": 0, "orphans": 0}
    lib.conn.commit()
    batch = {"unsaved": 0, "since": time.monotonic()}

    def link(path, dur, track_id):
        lib.conn.execute("UPDATE tracks SET local_path=?, duration=COALESCE(?,duration) WHERE id=?",
                         (str(path), dur, track_id))
        pending.remove(track_id)  # no other file can take it any more

    def done_one():
        batch["unsaved"] += 1
        if batch["unsaved"] >= commit_every or time.monotonic() - batch["since"] >= COMMIT_EVERY_SECONDS:
            lib.conn.commit()
            batch.update(unsaved=0, since=time.monotonic())

    def stopped():
        if cancel is not None and cancel.is_set():
            summary["cancelled"] = True
        return summary.get("cancelled", False)

    try:
        loose = []  # (path, artist, title, duration) of files with no exact match, for the second pass
        for n, p in enumerate(files, 1):  # reading the tags is the slow part: the progress counts this pass
            if stopped():
                break
            if on_count:
                on_count(n - 1, len(files))
            artist, title, dur = read_tags(p)
            if not title:
                continue
            tid = lib.track_id_for_key(track_key(artist, title))
            if tid is None:
                loose.append((p, artist, title, dur))
                continue
            link(p, dur, tid)
            summary["matched"] += 1
            done_one()
        read_all = not summary.get("cancelled")
        for p, artist, title, dur in loose:  # no disk reads here: a cancel while reading still saves these
            if read_all and stopped():
                break
            tid = lib.track_id_for_key(track_key(artist, title))  # added just now from an earlier file
            if tid is not None:
                link(p, dur, tid)
                summary["matched"] += 1
                done_one()
                continue
            best, _ = pending.best(artist, title, dur, fuzzy)
            if best is not None:
                link(p, dur, best["id"])
                summary["fuzzy"] += 1
            elif add_orphans:
                lib.upsert_track(artist, title, local_path=str(p), duration=dur)
                summary["orphans"] += 1
            else:
                continue
            done_one()
        lib.conn.commit()
    except BaseException:
        lib.conn.rollback()  # only the batch in progress; earlier batches are kept, like a cancel
        raise
    return summary


def find_relinks(lib, fuzzy=90):
    """Local-only 'orphan' tracks (a file, but no playlist and no Spotify/YouTube link) that are really
    a library track still missing its file. Returns [(orphan row, library row, score)], each library
    track used at most once. Nothing is changed."""
    orphans = lib.conn.execute(
        "SELECT t.* FROM tracks t WHERE t.local_path IS NOT NULL AND t.spotify_url IS NULL "
        "AND t.youtube_url IS NULL AND NOT EXISTS (SELECT 1 FROM playlist_tracks pt WHERE pt.track_id=t.id) "
        "ORDER BY t.id").fetchall()
    pending = _Pending(lib.conn.execute("SELECT id,artist,title,duration FROM tracks WHERE local_path IS NULL"))
    found = []
    for o in orphans:
        artist, title = o["artist"], strip_video_id(o["title"])
        if not artist:  # the file name may still say who it is by
            artist, title = split_filename(Path(o["local_path"]).stem)
        title = clean_title(artist, title)
        best, score = pending.best(artist, title, o["duration"], fuzzy)
        if best is not None:
            pending.remove(best["id"])
            found.append((o, best, score))
    return found


def apply_relinks(lib, relinks) -> int:
    """Merge each orphan into its library track (the file, play history and length move over)."""
    with lib.tx():
        for orphan, target, _ in relinks:
            lib.merge_tracks(target["id"], orphan["id"])
    return len(relinks)


# ---- files deleted or moved away outside musiclib --------------------------------------------------------------
def _volume(path):
    """The drive, share or plugged-in disk a file lives on: "F:\\" or "\\\\server\\share\\" on Windows; elsewhere
    the mount point of a disk under /media, /run/media, /mnt or /Volumes, else "/"."""
    p = Path(path)
    if p.drive:
        return p.anchor
    parts = p.parts
    depth = {"media": 3, "mnt": 2, "Volumes": 2}.get(parts[1] if len(parts) > 2 else "", 0)
    if parts[1:3] == ("run", "media"):
        depth = 4
    return str(Path(*parts[:depth + 1])) if depth and len(parts) > depth + 1 else (p.anchor or ".")


def gone_files(paths):
    """Of {track id: file}, the ones whose file was deleted or moved away: it is not there, but the drive (or disk)
    it was on is. A file on a drive that is not connected, say an external disk that was unplugged, is not gone.
    Reads the disk only, not the library, so it can run on a thread of its own."""
    there = {}

    def volume_there(path):
        v = _volume(path)
        if v not in there:
            there[v] = os.path.isdir(v)
        return there[v]

    return {tid: p for tid, p in paths.items() if p and not os.path.exists(p) and volume_there(p)}


def file_gone(path):
    """True when `path` was deleted or moved away (see gone_files)."""
    return bool(gone_files({0: path}))


def local_paths(lib):
    """{track id: file} of every song that has a file."""
    return {r["id"]: r["local_path"] for r in
            lib.conn.execute("SELECT id,local_path FROM tracks WHERE local_path IS NOT NULL")}


def forget_files(lib, gone):
    """Forget the files of {track id: file} (from gone_files), so those songs count as missing again: the Missing
    filter shows them and downloads get them. A song whose file changed meanwhile is left alone. Returns how many."""
    n = 0
    with lib.tx():
        for tid, path in gone.items():
            n += lib.conn.execute("UPDATE tracks SET local_path=NULL WHERE id=? AND local_path=?", (tid, path)).rowcount
    return n


def prune_missing_files(lib) -> int:
    """Forget the files that were deleted or moved away; songs on a drive that is not connected keep theirs."""
    return forget_files(lib, gone_files(local_paths(lib)))


# ---- deleting files: to the Recycle Bin, never outright -------------------------------------------------------
BIN = "Recycle Bin" if os.name == "nt" else "Trash"


def trash(paths):
    """Move files to the Recycle Bin (Windows) or the desktop's Trash (Finder on macOS, gio elsewhere), so a
    mistake can be undone there. Returns the ones that are still in place: in use, or Windows asked whether to
    delete one for good (a drive with no Recycle Bin, a file too big for it) and the answer was no. Files that
    are not there are skipped. Raises OSError where there is no trash to move them to."""
    todo = {p: os.path.abspath(p) for p in dict.fromkeys(paths) if p and os.path.exists(p)}
    if todo:
        _to_bin(list(todo.values()))
    return [p for p, full in todo.items() if os.path.exists(full)]


def _to_bin(paths, chunk=200):
    if os.name == "nt":
        return _recycle(paths)
    for i in range(0, len(paths), chunk):  # keeps each command line short
        part = paths[i:i + chunk]
        if sys.platform == "darwin":
            quoted = ", ".join('POSIX file "%s"' % p.replace("\\", "\\\\").replace('"', '\\"') for p in part)
            cmd = ["osascript", "-e", f'tell application "Finder" to delete {{{quoted}}}']
        elif shutil.which("gio"):
            cmd = ["gio", "trash", "--", *part]
        else:
            raise OSError("there is no Trash to move files to here (the gio command was not found)")
        subprocess.run(cmd, capture_output=True, check=False)


def _recycle(paths):
    """SHFileOperationW with FOF_ALLOWUNDO: the Recycle Bin. FOF_WANTNUKEWARNING lets Windows ask before deleting
    for good a file that cannot go there; no other window shows."""
    import ctypes
    from ctypes import wintypes

    class Op(ctypes.Structure):
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1  # shellapi.h packs it to one byte on 32-bit Windows
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    fo_delete, silent, no_confirmation, allow_undo, no_error_ui, want_nuke_warning = 3, 0x4, 0x10, 0x40, 0x400, 0x4000
    # pFrom is the names one after the other, each ending in a NUL, and one NUL more at the end
    names = ctypes.create_string_buffer(("\0".join(paths) + "\0\0").encode("utf-16-le", "surrogatepass"))
    op = Op(None, fo_delete, ctypes.cast(names, ctypes.c_void_p), None,
            silent | no_confirmation | allow_undo | no_error_ui | want_nuke_warning, False, None, None)
    shell32 = ctypes.WinDLL("shell32")  # its own handle: setting argtypes does not touch ctypes.windll's
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(Op)]
    shell32.SHFileOperationW.restype = ctypes.c_int
    shell32.SHFileOperationW(ctypes.byref(op))  # what is still there afterwards is what did not go
