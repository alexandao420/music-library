"""Unified search across songs, playlists, albums, and artists (Tkinter-free)."""
import re

from . import smart, tool_history
from .normalize import fold, has_words, search_words


_YEAR_RANGE = re.compile(r"^\s*(\d{4})\s*(?:-|\.\.)\s*(\d{4})\s*$")
_YEAR_CMP = re.compile(r"^\s*(>=|<=|>|<)\s*(\d{4})\s*$")
_YEAR_EXACT = re.compile(r"^\s*(\d{4})\s*$")


def _row_get(row, key, default=""):
    try:
        val = row[key]
        return default if val is None else val
    except (KeyError, IndexError, TypeError):
        return default


def _fmt_length(seconds):
    s = int(seconds or 0)
    if s <= 0:
        return ""
    m, sec = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _extract_year_int(raw):
    m = re.search(r"\d{4}", str(raw or ""))
    return int(m.group(0)) if m else None


def parse_year_filter(text):
    """Return a predicate(raw_year_str) -> bool, or None when no filter is active."""
    s = (text or "").strip()
    if not s or s.lower() == "(all)":
        return None
    m = _YEAR_RANGE.match(s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo > hi:
            lo, hi = hi, lo
        return lambda raw: (y := _extract_year_int(raw)) is not None and lo <= y <= hi
    m = _YEAR_CMP.match(s)
    if m:
        op, target = m.group(1), int(m.group(2))
        if op == ">=":
            return lambda raw: (y := _extract_year_int(raw)) is not None and y >= target
        if op == "<=":
            return lambda raw: (y := _extract_year_int(raw)) is not None and y <= target
        if op == ">":
            return lambda raw: (y := _extract_year_int(raw)) is not None and y > target
        return lambda raw: (y := _extract_year_int(raw)) is not None and y < target
    m = _YEAR_EXACT.match(s)
    if m:
        target = int(m.group(1))
        return lambda raw: _extract_year_int(raw) == target
    needle = s.casefold()
    return lambda raw: needle in str(raw or "").casefold()


def list_facets(lib):
    """Return sorted (genres, years) available in the library."""
    tracks = lib.tracks()
    genres = sorted(
        {str(_row_get(r, "genre", "")).strip() for r in tracks if str(_row_get(r, "genre", "")).strip()},
        key=str.casefold,
    )
    years = sorted(
        {str(_row_get(r, "year", "")).strip() for r in tracks if str(_row_get(r, "year", "")).strip()},
        reverse=True,
    )
    return genres, years


def _track_passes_facets(row, local_filter, genre_cf, year_pred):
    if local_filter is not None and bool(_row_get(row, "local_path", "")) != local_filter:
        return False
    if genre_cf:
        raw_genre = str(_row_get(row, "genre", "")).strip().casefold()
        if genre_cf not in raw_genre:
            return False
    if year_pred is not None and not year_pred(_row_get(row, "year", "")):
        return False
    return True


def _playlist_summaries(lib):
    """Tkinter-free playlist summary list (manual, imported, and smart)."""
    out = []
    rows = lib.conn.execute(
        "SELECT p.name, p.source, COALESCE(p.owner, '') owner, COALESCE(p.url, '') url, "
        "COUNT(t.id) songs, "
        "SUM(CASE WHEN t.id IS NOT NULL AND COALESCE(t.local_path, '') = '' THEN 1 ELSE 0 END) missing, "
        "COALESCE(SUM(t.duration), 0) length "
        "FROM playlists p "
        "LEFT JOIN playlist_tracks pt ON pt.playlist_id = p.id "
        "LEFT JOIN tracks t ON t.id = pt.track_id "
        "GROUP BY p.id ORDER BY p.name COLLATE NOCASE"
    ).fetchall()
    for r in rows:
        mine = r["source"] == lib.MANUAL
        out.append(dict(
            name=r["name"],
            kind="mine" if mine else "imported",
            source="Mine" if mine else (r["source"] or "Imported"),
            owner=r["owner"],
            url=r["url"],
            songs=r["songs"],
            missing=r["missing"] or 0,
            length=r["length"] or 0,
        ))
    for name, query in lib.smart_playlists():
        try:
            tracks = smart.run_named(lib, name)
            songs = len(tracks)
            missing = sum(1 for t in tracks if not _row_get(t, "local_path", ""))
            length = sum(_row_get(t, "duration", 0) or 0 for t in tracks)
        except Exception:
            songs, missing, length = 0, 0, 0
        out.append(dict(
            name=name,
            kind="smart",
            source="Smart",
            owner="",
            url="",
            query=query,
            songs=songs,
            missing=missing,
            length=length,
        ))
    return out


def search_library(
    lib,
    query="",
    *,
    scope="all",
    availability="all",
    genre="",
    year="",
    match="both",
    limit=500,
):
    """Search songs, playlists, albums, and artists with optional facet filters."""
    scope = (scope or "all").strip().lower()
    if scope not in ("all", "songs", "playlists", "albums", "artists"):
        scope = "all"
    availability = (availability or "all").strip().lower()
    local_filter = {"all": None, "local": True, "missing": False}.get(availability)
    genre_cf = "" if not genre or genre.strip().lower() == "(all)" else genre.strip().casefold()
    year_pred = parse_year_filter(year)
    words = search_words(query)
    q_fold = fold(query)

    all_tracks = lib.tracks()
    filtered_tracks = [
        r for r in all_tracks
        if _track_passes_facets(r, local_filter, genre_cf, year_pred)
    ]
    if match and match.strip().lower() not in ("both", "all"):
        filtered_tracks = tool_history.filter_by_match_mode(lib, "fix_tags", filtered_tracks, match)

    pl_names_by_tid = {}
    if scope in ("all", "songs"):
        for r in lib.conn.execute(
            "SELECT pt.track_id, p.name FROM playlist_tracks pt JOIN playlists p ON p.id = pt.playlist_id"
        ):
            pl_names_by_tid.setdefault(r["track_id"], []).append(r["name"])

    songs = []
    total_songs = 0
    if scope in ("all", "songs"):
        matched_songs = []
        for r in filtered_tracks:
            title = str(_row_get(r, "title", ""))
            artist = str(_row_get(r, "artist", ""))
            album = str(_row_get(r, "album", ""))
            g = str(_row_get(r, "genre", ""))
            y = str(_row_get(r, "year", ""))
            pls = " ".join(pl_names_by_tid.get(r["id"], ()))
            hay = fold(f"{artist} {title} {album} {g} {y} {pls}")
            if has_words(hay, words):
                t_fold = fold(title)
                a_fold = fold(artist)
                if not q_fold:
                    rank = 2
                elif t_fold == q_fold or a_fold == q_fold:
                    rank = 0
                elif t_fold.startswith(q_fold) or a_fold.startswith(q_fold):
                    rank = 1
                else:
                    rank = 2
                matched_songs.append((rank, a_fold, t_fold, r))
        matched_songs.sort(key=lambda item: (item[0], item[1], item[2]))
        total_songs = len(matched_songs)
        songs = [item[3] for item in matched_songs[:limit]]

    playlists = []
    if scope in ("all", "playlists"):
        for pl in _playlist_summaries(lib):
            if availability == "local" and pl["songs"] > 0 and pl["missing"] >= pl["songs"]:
                continue
            if availability == "missing" and pl["missing"] <= 0:
                continue
            hay = fold(f"{pl['name']} {pl['owner']} {pl['source']}")
            if has_words(hay, words):
                playlists.append(pl)

    albums = []
    if scope in ("all", "albums"):
        albums_map = {}
        for r in filtered_tracks:
            artist = str(_row_get(r, "artist", "")).strip() or "(Unknown Artist)"
            album = str(_row_get(r, "album", "")).strip() or "(No Album)"
            yr = str(_row_get(r, "year", "")).strip()
            key = (album.lower(), artist.lower())
            entry = albums_map.setdefault(key, {"album": album, "artist": artist, "year": yr, "tracks": []})
            if yr and not entry["year"]:
                entry["year"] = yr
            entry["tracks"].append(r)
        for _, alb in sorted(albums_map.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            genres_in_alb = " ".join({str(_row_get(t, "genre", "")) for t in alb["tracks"]})
            hay = fold(f"{alb['album']} {alb['artist']} {alb['year']} {genres_in_alb}")
            if has_words(hay, words):
                secs = sum(_row_get(t, "duration", 0) or 0 for t in alb["tracks"])
                albums.append({
                    "album": alb["album"],
                    "artist": alb["artist"],
                    "year": alb["year"],
                    "tracks": alb["tracks"],
                    "songs": len(alb["tracks"]),
                    "local": sum(1 for t in alb["tracks"] if _row_get(t, "local_path", "")),
                    "length": _fmt_length(secs),
                })

    artists = []
    if scope in ("all", "artists"):
        artists_map = {}
        for r in filtered_tracks:
            artist = str(_row_get(r, "artist", "")).strip() or "(Unknown Artist)"
            album = str(_row_get(r, "album", "")).strip() or "(No Album)"
            entry = artists_map.setdefault(artist.lower(), {"name": artist, "albums": set(), "tracks": []})
            entry["albums"].add(album.lower())
            entry["tracks"].append(r)
        for _, art in sorted(artists_map.items(), key=lambda kv: kv[0]):
            if has_words(fold(art["name"]), words):
                artists.append({
                    "name": art["name"],
                    "albums": len(art["albums"]),
                    "tracks": art["tracks"],
                    "songs": len(art["tracks"]),
                    "local": sum(1 for t in art["tracks"] if _row_get(t, "local_path", "")),
                })

    return {
        "songs": songs,
        "total_songs": total_songs,
        "playlists": playlists,
        "albums": albums,
        "artists": artists,
    }
