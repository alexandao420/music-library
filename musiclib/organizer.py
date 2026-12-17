"""Organize local audio files into clean Artist / Album folders and update SQLite paths."""
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .scan_config import get_scan_workers

_SCAN_CHUNK = 256
_PARALLEL_THRESHOLD = 32

LAYOUTS = {
    "artist_album_year": "Artist / Album (Year)",
    "artist_album": "Artist / Album",
    "artist_only": "Artist",
}

_WIN_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_YEAR_RE = re.compile(r"\b(\d{4})\b")


def sanitize_name(name: str) -> str:
    """Make a single path component safe on Windows (and macOS/Linux)."""
    s = _WIN_INVALID.sub("_", (name or "").strip())
    s = " ".join(s.split())
    s = s.rstrip(". ")
    if not s:
        return ""
    stem, dot, rest = s.partition(".")
    if stem.upper() in _WIN_RESERVED:
        s = f"{stem}_{dot}{rest}"
    return s


def _extract_year(raw) -> str:
    if raw is None:
        return ""
    m = _YEAR_RE.search(str(raw))
    return m.group(1) if m else ""


def _read_file_album_year(path: Path) -> tuple[str, str]:
    """Read album and 4-digit year from audio tags using mutagen; returns ('', '') on failure."""
    try:
        import mutagen

        f = mutagen.File(str(path), easy=True)
        if f is None or f.tags is None:
            return "", ""
        album = str((f.get("album") or [""])[0] or "").strip()
        raw_date = (f.get("date") or f.get("year") or [""])[0]
        return album, _extract_year(raw_date)
    except Exception:
        return "", ""


def _row_get(row, key, default=""):
    try:
        val = row[key]
        return "" if val is None else str(val).strip()
    except (KeyError, IndexError, TypeError):
        return default


def _track_meta(row, src: Path) -> tuple[str, str, str]:
    """Return (artist, album, year) using DB columns first and file tags as fallback."""
    artist = _row_get(row, "artist")
    album = _row_get(row, "album")
    year = _extract_year(_row_get(row, "year"))
    if not album or not year:
        tag_album, tag_year = _read_file_album_year(src)
        album = album or tag_album
        year = year or tag_year
    return artist, album, year


def target_relative_dir(artist: str, album: str, year: str, layout: str = "artist_album_year") -> Path:
    """Build the relative folder path for a track, omitting any missing metadata fields."""
    if layout not in LAYOUTS:
        raise ValueError(f"Unknown layout: {layout}")

    parts = []
    safe_artist = sanitize_name(artist)
    if safe_artist:
        parts.append(safe_artist)

    if layout in ("artist_album_year", "artist_album"):
        safe_album = sanitize_name(album)
        if safe_album:
            if layout == "artist_album_year" and year:
                parts.append(sanitize_name(f"{safe_album} ({year})"))
            else:
                parts.append(safe_album)

    return Path(*parts) if parts else Path()


def _same_path(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except Exception:
        return a == b


def _unique_dest(desired: Path, reserved: set[str]) -> Path:
    """Return `desired` if free, otherwise append ' (1)', ' (2)', ... before the suffix."""
    stem = desired.stem
    suffix = desired.suffix
    parent = desired.parent
    candidate = desired
    n = 1
    while True:
        key = os.path.normcase(os.path.abspath(candidate))
        if key not in reserved and not candidate.exists():
            reserved.add(key)
            return candidate
        candidate = parent / f"{stem} ({n}){suffix}"
        n += 1


def plan_organize(
    lib,
    dest_root,
    layout: str = "artist_album_year",
    rows=None,
    workers: int | None = None,
) -> tuple[list[dict], dict]:
    """Compute file moves without touching disk or DB.

    Returns (moves, stats) where each move is:
        {"track_id": int, "artist": str, "title": str, "src": str, "dst": str}
    """
    dest_root = Path(dest_root).resolve()
    if rows is None:
        rows = list(lib.tracks(local=True))
    else:
        rows = list(rows)

    def _resolve_item(r):
        local_path = _row_get(r, "local_path")
        if not local_path:
            return None
        src = Path(local_path)
        if not src.is_file():
            return (r, src, None, None, None)
        artist, album, year = _track_meta(r, src)
        return (r, src, artist, album, year)

    resolved = []
    if workers is None:
        workers = get_scan_workers(lib)
    if workers > 1 and len(rows) >= _PARALLEL_THRESHOLD:
        with ThreadPoolExecutor(max_workers=min(int(workers), 8)) as ex:
            for start in range(0, len(rows), _SCAN_CHUNK):
                resolved.extend(ex.map(_resolve_item, rows[start:start + _SCAN_CHUNK]))
    else:
        resolved = [_resolve_item(r) for r in rows]

    moves = []
    reserved = set()
    stats = {"total": 0, "to_move": 0, "already_ok": 0, "missing": 0}

    for item in resolved:
        if item is None:
            continue
        r, src, artist, album, year = item
        stats["total"] += 1
        if artist is None:
            stats["missing"] += 1
            continue

        rel_dir = target_relative_dir(artist, album, year, layout=layout)
        desired = (dest_root / rel_dir / src.name) if str(rel_dir) != "." else (dest_root / src.name)

        if _same_path(src, desired):
            reserved.add(os.path.normcase(os.path.abspath(desired)))
            stats["already_ok"] += 1
            continue

        dst = _unique_dest(desired, reserved)
        moves.append({
            "track_id": r["id"],
            "artist": artist,
            "title": _row_get(r, "title"),
            "src": str(src),
            "dst": str(dst),
        })
        stats["to_move"] += 1

    return moves, stats


def _cleanup_empty_dirs(dirs: set[Path], stop_roots: set[str]) -> int:
    """Remove empty directories bottom-up, stopping before any root in `stop_roots`."""
    removed = 0
    for d in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        cur = d
        while cur and cur.parent != cur:
            norm = os.path.normcase(os.path.abspath(cur))
            if norm in stop_roots:
                break
            try:
                if cur.is_dir() and not any(cur.iterdir()):
                    cur.rmdir()
                    removed += 1
                    cur = cur.parent
                else:
                    break
            except OSError:
                break
    return removed


def apply_organize(lib, moves: list[dict], remove_empty: bool = True, dest_root=None,
                   on_count=None, cancel=None, progress=None) -> dict:
    """Move files according to `moves`, update `local_path` in SQLite, and optionally remove empty folders."""
    moved = 0
    failed = []
    touched_parents: set[Path] = set()
    total = len(moves)

    for i, m in enumerate(moves):
        if cancel is not None and cancel.is_set():
            break
        if on_count:
            on_count(i, total)

        src = Path(m["src"])
        dst = Path(m["dst"])
        try:
            if not src.is_file():
                failed.append((str(src), "source file not found"))
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            with lib.tx():
                lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(dst), m["track_id"]))
            moved += 1
            touched_parents.add(src.parent)
            if progress:
                progress(f"[moved] {src.name} -> {dst.parent}")
        except Exception as exc:
            failed.append((str(src), str(exc)))
            if progress:
                progress(f"[organize fail] {src}: {exc}")

    if on_count:
        on_count(total, total)

    removed_dirs = 0
    if remove_empty and touched_parents:
        stop_roots = set()
        if dest_root:
            stop_roots.add(os.path.normcase(os.path.abspath(dest_root)))
        removed_dirs = _cleanup_empty_dirs(touched_parents, stop_roots)

    return {"moved": moved, "failed": failed, "removed_dirs": removed_dirs}
