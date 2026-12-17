import concurrent.futures
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from rapidfuzz import fuzz

from . import fingerprint
from .dedupe import _digits, _duration_verdict
from .normalize import clean_title, norm, split_filename, strip_video_id, track_key
from .scan_config import get_scan_workers

AUDIO_EXT = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".wma", ".aac"}
_YEAR_RE = re.compile(r"\b(\d{4})\b")


def _walk_audio(root: Path):
    """Yield audio file Paths under `root` using os.scandir (faster than os.walk on large trees)."""
    stack = [str(root)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        subdirs = []
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    subdirs.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    if os.path.splitext(entry.name)[1].lower() in AUDIO_EXT:
                        yield Path(entry.path)
            except OSError:
                continue
        stack.extend(reversed(subdirs))


def _tag_str(f, *keys) -> str:
    for k in keys:
        vals = f.get(k)
        if vals:
            v = vals[0]
            if v is not None:
                return str(v).strip()
    return ""


def _read_tags_checked(path: Path):
    """Return ((artist, title, duration, album, year, track_number), error_str_or_None)."""
    artist = title = album = year = track_number = ""
    duration = None
    err = None
    try:
        import mutagen

        f = mutagen.File(path, easy=True)
        if f is not None:
            artist = _tag_str(f, "artist")
            title = _tag_str(f, "title")
            album = _tag_str(f, "album")
            raw_date = _tag_str(f, "date", "year")
            m = _YEAR_RE.search(raw_date)
            year = m.group(1) if m else ""
            track_number = _tag_str(f, "tracknumber")
            duration = getattr(f.info, "length", None)
    except Exception as exc:
        err = str(exc) or type(exc).__name__
    if not title:
        artist2, title = split_filename(path.stem)
        artist = artist or artist2
    else:
        title = strip_video_id(str(title))
    return (str(artist), clean_title(str(artist), str(title)), duration, album, year, track_number), err


def read_tags_full(path: Path):
    """(artist, title, duration, album, year, track_number) from tags, falling back to filename."""
    meta, _ = _read_tags_checked(path)
    return meta


def read_tags(path: Path):
    """(artist, title, duration) from tags, falling back to 'Artist - Title' filenames."""
    artist, title, duration, *_ = read_tags_full(path)
    return artist, title, duration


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
COMMIT_EVERY_FILES = 500
COMMIT_EVERY_SECONDS = 1.0



_NUM_ARTIST_RE = re.compile(r"^\d{1,2}$")
_NUM_PREFIX_RE = re.compile(r"^\d{1,2}\s*\.\s+(.+)$")


def clean_numeric_artists(lib) -> int:
    """Fix existing tracks where a leading track number ('01', '02. Chico Buarque') was parsed as the artist."""
    import sqlite3

    rows = lib.conn.execute("SELECT id, artist, title FROM tracks WHERE artist != ''").fetchall()
    fixed = 0
    with lib.tx():
        for r in rows:
            artist = (r["artist"] or "").strip()
            title = (r["title"] or "").strip()
            new_artist, new_title = artist, title
            if _NUM_ARTIST_RE.match(artist):
                if " - " in title:
                    a2, t2 = title.split(" - ", 1)
                    new_artist, new_title = a2.strip(), t2.strip()
                else:
                    new_artist = ""
            else:
                m = _NUM_PREFIX_RE.match(artist)
                if m:
                    new_artist = m.group(1).strip()
            if (new_artist, new_title) == (artist, title):
                continue
            new_key = track_key(new_artist, new_title)
            try:
                lib.conn.execute(
                    "UPDATE tracks SET artist=?, title=?, key=? WHERE id=?",
                    (new_artist, new_title, new_key, r["id"]),
                )
                fixed += 1
            except sqlite3.IntegrityError:
                pass
    return fixed


def _file_sha256(path: str | Path, chunk_size: int = 1024 * 1024) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while True:
                buf = f.read(chunk_size)
                if not buf:
                    break
                h.update(buf)
        return h.hexdigest()
    except OSError:
        return None


def _decode_fp(raw) -> list[int] | None:
    if not raw:
        return None
    if isinstance(raw, str):
        try:
            return fingerprint.decode(raw)
        except Exception:
            return None
    if isinstance(raw, (list, tuple)):
        if len(raw) == 2 and isinstance(raw[1], list):
            return raw[1]
        return list(raw)
    return None


def _compute_fp(path: str | Path) -> list[int] | None:
    try:
        res = fingerprint.compute(path)
        if isinstance(res, tuple) and len(res) == 2:
            return res[1]
        return list(res) if res else None
    except Exception:
        return None


def compare_audio_files(path_a: str | Path, path_b: str | Path, *,
                        fp_a: str | None = None, dur_a: float | None = None,
                        dur_b: float | None = None, threshold: float = 0.85):
    """Compare two audio files on disk.

    Returns (verdict, similarity, fp_a_encoded, fp_b_encoded) where verdict is 'same' or 'different'.
    """
    h_a = _file_sha256(path_a)
    h_b = _file_sha256(path_b)
    if h_a and h_b and h_a == h_b:
        return "same", 1.0, fp_a, None

    if fingerprint.fpcalc_path():
        fa = _decode_fp(fp_a) or _compute_fp(path_a)
        fb = _compute_fp(path_b)
        enc_a = fp_a if isinstance(fp_a, str) and fp_a else (fingerprint.encode(fa) if fa else None)
        enc_b = fingerprint.encode(fb) if fb else None
        if fa and fb:
            sim = fingerprint.similarity(fa, fb)
            return ("same" if sim >= threshold else "different"), sim, enc_a, enc_b
        return "different", None, enc_a, enc_b

    if dur_a is not None and dur_b is not None and abs(float(dur_a) - float(dur_b)) > 10.0:
        return "different", 0.0, fp_a, None
    return "different", None, fp_a, None


def next_alt_title(lib, artist: str, title: str) -> str:
    """Return a unique title using the '[Alt N]' pattern when two different audios share a name."""
    base = re.sub(r"\s*\[Alt \d+\]$", "", (title or "").strip(), flags=re.IGNORECASE).strip() or (title or "").strip()
    n = 2
    while True:
        candidate = f"{base} [Alt {n}]"
        if lib.track_id_for_key(track_key(artist, candidate)) is None:
            return candidate
        n += 1


def _write_collision_report(lib, summary: dict) -> str | None:
    same = summary.get("collision_same_audio") or []
    diff = summary.get("collision_diff_audio") or []
    if not (same or diff):
        return None
    db_path = getattr(lib, "path", ":memory:")
    if not db_path or str(db_path) == ":memory:":
        return None
    target = Path(db_path).resolve().parent / "last_import_collisions.txt"
    lines = [
        f"Import collision report ({time.strftime('%Y-%m-%d %H:%M:%S')})",
        f"Same-audio duplicates merged/kept: {len(same)}",
        f"Different-audio conflicts renamed ([Alt N]): {len(diff)}",
        "",
    ]
    if same:
        lines.append("=== MERGED SAME-AUDIO DUPLICATES ===")
        for item in same:
            sim_txt = f" (similarity {item['similarity']:.0%})" if item.get("similarity") is not None else ""
            lines.append(f"- {item['artist']} - {item['title']}{sim_txt}")
            lines.append(f"    Kept:      {item['kept_path']}")
            lines.append(f"    Duplicate: {item['duplicate_path']}")
        lines.append("")
    if diff:
        lines.append("=== RENAMED DIFFERENT-AUDIO CONFLICTS ===")
        for item in diff:
            sim_txt = f" (similarity {item['similarity']:.0%})" if item.get("similarity") is not None else ""
            lines.append(f"- {item['artist']} - {item['original_title']} -> {item['assigned_title']}{sim_txt}")
            lines.append(f"    Existing:  {item['existing_path']}")
            lines.append(f"    New file:  {item['new_path']}")
        lines.append("")
    target.write_text("\n".join(lines), encoding="utf-8")
    return str(target)


def scan_folder(lib, root, fuzzy=90, add_orphans=True, on_count=None, cancel=None,
                commit_every=COMMIT_EVERY_FILES, rescan=False, workers=None) -> dict:
    """Link audio files under root to library tracks. Unmatched files become local-only tracks.
    Skips files whose `local_path` is already indexed unless `rescan=True` (fast incremental scans
    for 500GB+ libraries) and reads new files' tags in parallel.
    """
    root = Path(root)
    all_files = list(_walk_audio(root))
    summary = {"files": len(all_files), "skipped": 0, "matched": 0, "fuzzy": 0, "orphans": 0, "merged_duplicates": 0, "renamed_conflicts": 0, "collision_same_audio": [], "collision_diff_audio": [], "errors": 0, "error_samples": []}

    if not rescan:
        known = {
            os.path.normcase(os.path.abspath(r[0]))
            for r in lib.conn.execute("SELECT local_path FROM tracks WHERE local_path IS NOT NULL")
        }
        files = []
        for p in all_files:
            if os.path.normcase(os.path.abspath(p)) in known:
                summary["skipped"] += 1
            else:
                files.append(p)
    else:
        files = all_files

    if not files:
        clean_numeric_artists(lib)
        if on_count:
            on_count(len(all_files), len(all_files))
        return summary

    cols = {r["name"] for r in lib.conn.execute("PRAGMA table_info(tracks)")}
    has_ext_meta = {"album", "year", "track_number"}.issubset(cols)

    pending = _Pending(lib.conn.execute("SELECT id,artist,title,duration FROM tracks WHERE local_path IS NULL"))
    lib.conn.commit()
    batch = {"unsaved": 0, "since": time.monotonic()}

    def link(path, dur, track_id, album="", year="", track_number=""):
        if has_ext_meta:
            lib.conn.execute(
                "UPDATE tracks SET local_path=?, duration=COALESCE(?,duration), "
                "album=COALESCE(NULLIF(album,''),NULLIF(?,'')), "
                "year=COALESCE(NULLIF(year,''),NULLIF(?,'')), "
                "track_number=COALESCE(NULLIF(track_number,''),NULLIF(?,'')) WHERE id=?",
                (str(path), dur, album, year, track_number, track_id),
            )
        else:
            lib.conn.execute(
                "UPDATE tracks SET local_path=?, duration=COALESCE(?,duration) WHERE id=?",
                (str(path), dur, track_id),
            )
        pending.remove(track_id)

    def done_one():
        batch["unsaved"] += 1
        if batch["unsaved"] >= commit_every or time.monotonic() - batch["since"] >= COMMIT_EVERY_SECONDS:
            lib.conn.commit()
            batch.update(unsaved=0, since=time.monotonic())

    def stopped():
        if cancel is not None and cancel.is_set():
            summary["cancelled"] = True
        return summary.get("cancelled", False)

    if workers is None:
        workers = get_scan_workers(lib)
    workers = max(1, min(8, int(workers)))
    try:
        loose = []
        total = len(files)
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            chunk = max(1, min(200, commit_every))
            done_n = 0
            for i in range(0, total, chunk):
                if stopped():
                    break
                part = files[i:i + chunk]
                for p, (meta, err) in zip(part, pool.map(_read_tags_checked, part)):
                    if stopped():
                        break
                    done_n += 1
                    if on_count:
                        on_count(done_n - 1, total)
                    if err:
                        summary["errors"] += 1
                        if len(summary["error_samples"]) < 15:
                            summary["error_samples"].append((str(p), err))
                    artist, title, dur, album, year, track_number = meta
                    if not title:
                        continue
                    tid = lib.track_id_for_key(track_key(artist, title))
                    if tid is None:
                        loose.append((p, artist, title, dur, album, year, track_number))
                        continue
                    existing = lib.conn.execute(
                        "SELECT local_path, duration, fingerprint FROM tracks WHERE id=?", (tid,)
                    ).fetchone()
                    ex_lp = existing["local_path"] if existing else None
                    if ex_lp and not file_gone(ex_lp) and os.path.normcase(os.path.abspath(ex_lp)) != os.path.normcase(os.path.abspath(p)):
                        verdict, sim, fp_a, fp_b = compare_audio_files(
                            ex_lp, p,
                            fp_a=existing["fingerprint"],
                            dur_a=existing["duration"],
                            dur_b=dur,
                        )
                        if verdict == "same":
                            if fp_a and not existing["fingerprint"]:
                                lib.conn.execute("UPDATE tracks SET fingerprint=? WHERE id=?", (fp_a, tid))
                            summary["merged_duplicates"] += 1
                            summary["collision_same_audio"].append({
                                "artist": artist,
                                "title": title,
                                "kept_path": ex_lp,
                                "duplicate_path": str(p),
                                "similarity": sim,
                            })
                        else:
                            alt_title = next_alt_title(lib, artist, title)
                            new_tid = lib.upsert_track(artist, alt_title, local_path=str(p), duration=dur)
                            if has_ext_meta and (album or year or track_number):
                                lib.conn.execute(
                                    "UPDATE tracks SET album=NULLIF(?,''), year=NULLIF(?,''), track_number=NULLIF(?,'') WHERE id=?",
                                    (album, year, track_number, new_tid),
                                )
                            if fp_b:
                                lib.conn.execute("UPDATE tracks SET fingerprint=? WHERE id=?", (fp_b, new_tid))
                            summary["renamed_conflicts"] += 1
                            summary["collision_diff_audio"].append({
                                "artist": artist,
                                "original_title": title,
                                "assigned_title": alt_title,
                                "existing_path": ex_lp,
                                "new_path": str(p),
                                "similarity": sim,
                            })
                        done_one()
                        continue
                    link(p, dur, tid, album, year, track_number)
                    summary["matched"] += 1
                    done_one()

        read_all = not summary.get("cancelled")
        for p, artist, title, dur, album, year, track_number in loose:
            if read_all and stopped():
                break
            tid = lib.track_id_for_key(track_key(artist, title))
            if tid is not None:
                existing = lib.conn.execute(
                    "SELECT local_path, duration, fingerprint FROM tracks WHERE id=?", (tid,)
                ).fetchone()
                ex_lp = existing["local_path"] if existing else None
                if ex_lp and not file_gone(ex_lp) and os.path.normcase(os.path.abspath(ex_lp)) != os.path.normcase(os.path.abspath(p)):
                    verdict, sim, fp_a, fp_b = compare_audio_files(
                        ex_lp, p,
                        fp_a=existing["fingerprint"],
                        dur_a=existing["duration"],
                        dur_b=dur,
                    )
                    if verdict == "same":
                        if fp_a and not existing["fingerprint"]:
                            lib.conn.execute("UPDATE tracks SET fingerprint=? WHERE id=?", (fp_a, tid))
                        summary["merged_duplicates"] += 1
                        summary["collision_same_audio"].append({
                            "artist": artist,
                            "title": title,
                            "kept_path": ex_lp,
                            "duplicate_path": str(p),
                            "similarity": sim,
                        })
                    else:
                        alt_title = next_alt_title(lib, artist, title)
                        new_tid = lib.upsert_track(artist, alt_title, local_path=str(p), duration=dur)
                        if has_ext_meta and (album or year or track_number):
                            lib.conn.execute(
                                "UPDATE tracks SET album=NULLIF(?,''), year=NULLIF(?,''), track_number=NULLIF(?,'') WHERE id=?",
                                (album, year, track_number, new_tid),
                            )
                        if fp_b:
                            lib.conn.execute("UPDATE tracks SET fingerprint=? WHERE id=?", (fp_b, new_tid))
                        summary["renamed_conflicts"] += 1
                        summary["collision_diff_audio"].append({
                            "artist": artist,
                            "original_title": title,
                            "assigned_title": alt_title,
                            "existing_path": ex_lp,
                            "new_path": str(p),
                            "similarity": sim,
                        })
                    done_one()
                    continue
                link(p, dur, tid, album, year, track_number)
                summary["matched"] += 1
                done_one()
                continue
            best, _ = pending.best(artist, title, dur, fuzzy)
            if best is not None:
                link(p, dur, best["id"], album, year, track_number)
                summary["fuzzy"] += 1
            elif add_orphans:
                tid = lib.upsert_track(artist, title, local_path=str(p), duration=dur)
                if has_ext_meta and (album or year or track_number):
                    lib.conn.execute(
                        "UPDATE tracks SET album=NULLIF(?,''), year=NULLIF(?,''), track_number=NULLIF(?,'') WHERE id=?",
                        (album, year, track_number, tid),
                    )
                summary["orphans"] += 1
            else:
                continue
            done_one()
        lib.conn.commit()
        clean_numeric_artists(lib)
        report_path = _write_collision_report(lib, summary)
        if report_path:
            summary["collision_report_path"] = report_path
    except BaseException:
        lib.conn.rollback()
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
    if not gone:
        return 0
    with lib.tx():
        before = lib.conn.total_changes
        lib.conn.executemany(
            "UPDATE tracks SET local_path=NULL WHERE id=? AND local_path=?",
            list(gone.items()),
        )
        return lib.conn.total_changes - before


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


def format_scan_summary(summary: dict) -> str:
    """Format a scan_folder() summary dict as a readable multi-line report."""
    lines = [
        f"Files found: {summary.get('files', 0)}",
        f"Matched: {summary.get('matched', 0)} · Fuzzy: {summary.get('fuzzy', 0)} · Added: {summary.get('orphans', 0)}",
        f"Skipped (already indexed): {summary.get('skipped', 0)}",
    ]
    merged = summary.get("merged_duplicates", 0)
    renamed = summary.get("renamed_conflicts", 0)
    if merged or renamed:
        lines.append(f"Name collisions: {merged} same-audio merged · {renamed} different-audio renamed ([Alt N])")
        for item in (summary.get("collision_same_audio") or [])[:5]:
            lines.append(f"  [merged] {item['artist']} - {item['title']} (dup: {Path(item['duplicate_path']).name})")
        for item in (summary.get("collision_diff_audio") or [])[:5]:
            lines.append(f"  [alt] {item['artist']} - {item['original_title']} -> {item['assigned_title']}")
        if summary.get("collision_report_path"):
            lines.append(f"Full collision report: {summary['collision_report_path']}")
        if renamed:
            lines.append("Tip: search '[Alt ' in Search/Songs to review renamed tracks.")
    errs = summary.get("errors", 0)
    if errs:
        lines.append(f"Tag read errors (used filename): {errs}")
        for path, msg in summary.get("error_samples", [])[:10]:
            lines.append(f"  - {path}: {msg}")
        if errs > 10:
            lines.append(f"  ...and {errs - 10} more")
    if summary.get("cancelled"):
        lines.append("(Cancelled before finishing)")
    return "\n".join(lines)


def remove_tracks(lib, track_ids) -> int:
    """Remove track entries from the library database in batches (files on disk are untouched)."""
    ids = [int(i) for i in track_ids]
    if not ids:
        return 0
    removed = 0
    with lib.tx():
        for k in range(0, len(ids), 500):
            part = ids[k:k + 500]
            cur = lib.conn.execute(
                f"DELETE FROM tracks WHERE id IN ({','.join('?' * len(part))})",
                part,
            )
            removed += cur.rowcount
    return removed
