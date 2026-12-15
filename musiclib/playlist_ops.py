"""Editable operations on any playlist (manual or imported) without modifying db.py."""


def editable_playlists(lib):
    """Return (manual_names, imported_names) sorted case-insensitively."""
    manual, imported = [], []
    for r in lib.conn.execute("SELECT name, source FROM playlists ORDER BY name COLLATE NOCASE"):
        if r["source"] == lib.MANUAL:
            manual.append(r["name"])
        else:
            imported.append(r["name"])
    return manual, imported


def add_to_any_playlist(lib, name, track_ids) -> int:
    """Add tracks to any playlist (yours or imported). Returns count newly added."""
    if lib.is_manual(name):
        return lib.add_to_playlist(name, track_ids)
    pid = lib.playlist_id(name)
    if pid is None:
        raise ValueError(f"no playlist called '{name}'")
    with lib.tx():
        before = lib.conn.total_changes
        for tid in dict.fromkeys(track_ids):
            lib.link(pid, tid)
        return lib.conn.total_changes - before


def remove_from_any_playlist(lib, name, track_ids) -> int:
    """Remove tracks from any playlist (yours or imported). Returns count removed."""
    if lib.is_manual(name):
        return lib.remove_from_playlist(name, track_ids)
    pid = lib.playlist_id(name)
    if pid is None:
        raise ValueError(f"no playlist called '{name}'")
    with lib.tx():
        n = 0
        for tid in dict.fromkeys(track_ids):
            n += lib.conn.execute(
                "DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?",
                (pid, tid),
            ).rowcount
    return n


def rename_any_playlist(lib, old, new):
    """Rename any playlist (yours or imported)."""
    if lib.is_manual(old):
        return lib.rename_playlist(old, new)
    pid = lib.playlist_id(old)
    if pid is None:
        raise ValueError(f"no playlist called '{old}'")
    new = " ".join((new or "").split())
    if not new or new.startswith("★"):
        raise ValueError("choose a different name")
    other = lib.playlist_id(new)
    if other is not None and other != pid:
        raise ValueError(f"a playlist called '{new}' already exists")
    if lib.conn.execute("SELECT 1 FROM smart_playlists WHERE name=? COLLATE NOCASE", (new,)).fetchone():
        raise ValueError(f"a smart playlist called '{new}' already exists")
    with lib.tx():
        lib.conn.execute("UPDATE playlists SET name=? WHERE id=?", (new, pid))


def move_in_any_playlist(lib, name, track_ids, before_id=None) -> bool:
    """Reorder tracks in any playlist (yours or imported). Returns True if order changed."""
    if lib.is_manual(name):
        return lib.move_in_playlist(name, track_ids, before_id)
    pid = lib.playlist_id(name)
    if pid is None:
        raise ValueError(f"no playlist called '{name}'")
    order = lib.playlist_order(name)
    moving_set = set(track_ids) & set(order)
    if not moving_set:
        return False
    moving = [t for t in order if t in moving_set]
    if before_id in moving_set:
        later = order[order.index(before_id) + 1:]
        before_id = next((t for t in later if t not in moving_set), None)
    rest = [t for t in order if t not in moving_set]
    at = rest.index(before_id) if before_id in rest else len(rest)
    new = rest[:at] + moving + rest[at:]
    if new == order:
        return False
    with lib.tx():
        lib.conn.executemany(
            "UPDATE playlist_tracks SET position=? WHERE playlist_id=? AND track_id=?",
            [(n, pid, t) for n, t in enumerate(new, 1)],
        )
    return True
