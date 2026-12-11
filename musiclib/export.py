import os
from pathlib import Path


def playlist_rows(lib, name, smart=None):
    """Tracks of the playlist called `name` (smart=False), of the smart playlist called that (smart=True) or, with
    smart=None, of whichever there is. An older library may have both (a name is one or the other now): then the
    playlist."""
    if smart is not True and lib.playlist_id(name) is not None:
        return lib.tracks(playlist=name)
    query = lib.smart_query(name) if smart is not False else None
    if query:
        from . import smart as smart_queries

        return smart_queries.run(lib, query)
    return []


def _rel_or_abs(track_path: str, base_dir: Path) -> str:
    try:
        return os.path.relpath(str(Path(track_path).resolve()), start=str(base_dir.resolve()))
    except ValueError:
        # Different drive letters on Windows: cannot make relative, keep original path.
        return track_path


def export_m3u(lib, playlist, out, smart=None, relative=False):
    """Write an .m3u / .m3u8 of the playlist's local files; returns (written, skipped)."""
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = playlist_rows(lib, playlist, smart)
    lines, skipped = ["#EXTM3U"], 0
    for r in rows:
        if not r["local_path"]:
            skipped += 1
            continue
        label = f"{r['artist']} - {r['title']}" if r["artist"] else r["title"]
        lines.append(f"#EXTINF:{int(r['duration'] or -1)},{label}")
        path_str = _rel_or_abs(r["local_path"], out_path.parent) if relative else r["local_path"]
        lines.append(path_str)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines) // 2, skipped


def export_m3u8(lib, playlist, out, smart=None, relative=True):
    """Write a UTF-8 .m3u8 playlist (relative paths by default for portable devices)."""
    return export_m3u(lib, playlist, out, smart=smart, relative=relative)
