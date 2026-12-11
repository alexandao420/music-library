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


def export_m3u(lib, playlist, out, smart=None):
    """Write an .m3u of the playlist's local files; returns (written, skipped). `smart`: as in playlist_rows."""
    rows = playlist_rows(lib, playlist, smart)
    lines, skipped = ["#EXTM3U"], 0
    for r in rows:
        if not r["local_path"]:
            skipped += 1
            continue
        lines.append(f"#EXTINF:{int(r['duration'] or -1)},{r['artist']} - {r['title']}")
        lines.append(r["local_path"])
    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines) // 2, skipped
