"""Auto-lookup missing track metadata and cover art from iTunes & MusicBrainz (no API keys required)."""
import json
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path

from rapidfuzz import fuzz

from . import backup, tags
from .dedupe import _digits
from .normalize import norm, preserve_collision_suffix, split_filename, strip_collision_suffix, track_key
from . import log as _log
_logger = _log.get_logger(__name__)

USER_AGENT = "musiclib/1.0 (https://github.com/alexandao420/music-library)"
MATCH_THRESHOLD = 82
MAX_COVER_BYTES = 5 * 1024 * 1024

_meta_cache: dict[tuple[str, str], dict | None] = {}
_cache_lock = threading.Lock()
_mb_lock = threading.Lock()
_last_mb_call = 0.0
_itunes_cooldown_until = 0.0
_ITUNES_COOLDOWN_SECONDS = 180.0


def _get_json(url: str, timeout: float = 6.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt == 0:
                time.sleep(1.5)
                continue
            raise


def _fetch_bytes(url: str, timeout: float = 6.0) -> bytes | None:
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_COVER_BYTES + 1)
            return data if len(data) <= MAX_COVER_BYTES else None
    except Exception:
        return None


_EDITION_NOISE_PATTERNS = [
    re.compile(
        r"\s*[\(\[]\s*(?:"
        r"(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?|"
        r"(?:\d{4}\s+)?(?:super\s+)?deluxe(?:\s+edition)?|"
        r"(?:\d{4}\s+)?(?:expanded|special|collector'?s?|anniversary|limited|legacy)\s+edition|"
        r"(?:\d{4}\s+)?(?:\d+(?:st|nd|rd|th)\s+)?anniversary(?:\s+(?:edition|remaster(?:ed)?|mix))?|"
        r"(?:mono|stereo)(?:\s+mix|\s+version|\s+remaster(?:ed)?)?|"
        r"radio\s+edit|single\s+version|album\s+version|bonus\s+track|"
        r"original\s+(?:mix|version|recording|master)|"
        r"official\s*(?:music\s*)?(?:video|audio|lyric\s*video|visualizer)|"
        r"lyrics?|audio|hd|4k|hq|explicit|clean|320\s*kbps|mp3|flac|m4a"
        r")\s*[\)\]]",
        re.IGNORECASE,
    ),
    re.compile(
        r"\s+[-–—]\s*(?:"
        r"(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?|"
        r"(?:\d{4}\s+)?(?:super\s+)?deluxe(?:\s+edition)?|"
        r"(?:mono|stereo)(?:\s+mix|\s+version|\s+remaster(?:ed)?)?|"
        r"radio\s+edit|single\s+version|album\s+version|bonus\s+track"
        r")\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"\s+(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?(?:\s+\d{4})?\s*$",
        re.IGNORECASE,
    ),
]


def strip_edition_noise(text: str) -> str:
    """Remove remaster/edition qualifiers (e.g. '(2014 Remaster)', '- Remastered') without
    stripping real song numbers like 'Part 2' or '1999'."""
    raw = (text or "").strip()
    if not raw:
        return ""
    s = raw
    for pat in _EDITION_NOISE_PATTERNS:
        s = pat.sub(" ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -–—")
    return s or raw


def _clean_lookup_title(title: str) -> str:
    return strip_edition_noise(strip_collision_suffix(title))


def _score_candidate(want_artist: str, want_title: str, got_artist: str, got_title: str) -> int:
    want_title = _clean_lookup_title(want_title)
    got_title = _clean_lookup_title(got_title)
    want = f"{norm(want_artist)} {norm(want_title)}".strip()
    got = f"{norm(got_artist)} {norm(got_title)}".strip()
    if not want or not got:
        return 0
    if _digits(want) != _digits(got):
        return 0
    return int(fuzz.token_sort_ratio(want, got))


def lookup_itunes(artist: str, title: str, timeout: float = 6.0) -> dict | None:
    title = _clean_lookup_title(title)
    if not norm(title):
        return None
    term = urllib.parse.quote(f"{artist} {title}".strip())
    data = _get_json(
        f"https://itunes.apple.com/search?term={term}&media=music&entity=song&limit=8",
        timeout=timeout,
    )
    best, best_score = None, 0
    for hit in data.get("results", []):
        ga = hit.get("artistName", "")
        gt = hit.get("trackName", "")
        score = _score_candidate(artist, title, ga, gt)
        if score >= MATCH_THRESHOLD and score > best_score:
            best, best_score = hit, score
    if best is None:
        return None
    art_url = (best.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
    rel_date = str(best.get("releaseDate") or "")
    year = rel_date[:4] if len(rel_date) >= 4 and rel_date[:4].isdigit() else ""
    tnum = best.get("trackNumber")
    return {
        "artist": str(best.get("artistName") or "").strip(),
        "title": str(best.get("trackName") or "").strip(),
        "album": str(best.get("collectionName") or "").strip(),
        "year": year,
        "genre": str(best.get("primaryGenreName") or "").strip(),
        "track_number": str(tnum) if isinstance(tnum, int) and tnum > 0 else "",
        "cover_url": art_url,
        "source": "iTunes",
    }


def lookup_musicbrainz(artist: str, title: str, timeout: float = 8.0) -> dict | None:
    global _last_mb_call
    title = _clean_lookup_title(title)
    if not norm(title):
        return None
    parts = [f'recording:"{title}"']
    if norm(artist):
        parts.append(f'artist:"{artist}"')
    query = urllib.parse.quote(" AND ".join(parts))
    url = f"https://musicbrainz.org/ws/2/recording/?query={query}&fmt=json&limit=5"

    with _mb_lock:
        wait = 1.05 - (time.monotonic() - _last_mb_call)
        if wait > 0:
            time.sleep(wait)
        data = _get_json(url, timeout=timeout)
        _last_mb_call = time.monotonic()

    best, best_score = None, 0
    for rec in data.get("recordings", []):
        gt = rec.get("title", "")
        credits = rec.get("artist-credit") or []
        ga = "".join(
            (c.get("name") or (c.get("artist") or {}).get("name") or "") + (c.get("joinphrase") or "")
            for c in credits
            if isinstance(c, dict)
        ).strip()
        score = _score_candidate(artist, title, ga, gt)
        if score >= MATCH_THRESHOLD and score > best_score:
            best, best_score = (rec, ga, gt), score
    if best is None:
        return None

    rec, ga, gt = best
    releases = rec.get("releases") or []
    rel = releases[0] if releases else {}
    album = str(rel.get("title") or "").strip()
    date = str(rel.get("date") or "")
    year = date[:4] if len(date) >= 4 and date[:4].isdigit() else ""
    rel_id = rel.get("id") or ""
    cover_url = f"https://coverartarchive.org/release/{rel_id}/front-500" if rel_id else ""
    mb_tags = rec.get("tags") or []
    genre = str(mb_tags[0].get("name") or "").strip().title() if mb_tags and isinstance(mb_tags[0], dict) else ""
    return {
        "artist": ga,
        "title": gt,
        "album": album,
        "year": year,
        "genre": genre,
        "track_number": "",
        "cover_url": cover_url,
        "source": "MusicBrainz",
    }


def lookup_metadata(artist: str, title: str, timeout: float = 6.0) -> dict | None:
    """Look up track metadata online using iTunes first, then MusicBrainz as fallback.

    Does NOT cache None when a lookup raised a network/HTTP error (e.g. 429 rate-limit or timeout),
    so transient failures do not permanently mark tracks as unmatched during the session.
    """
    title = _clean_lookup_title(title)
    key = (norm(artist), norm(title))
    with _cache_lock:
        if key in _meta_cache:
            return _meta_cache[key]

    global _itunes_cooldown_until
    result = None
    had_error = False
    if time.monotonic() >= _itunes_cooldown_until:
        try:
            result = lookup_itunes(artist, title, timeout=timeout)
        except urllib.error.HTTPError as exc:
            result = None
            had_error = True
            if exc.code in (403, 429, 503):
                # Stop hammering iTunes for a few minutes and rely on MusicBrainz fallback.
                _itunes_cooldown_until = time.monotonic() + _ITUNES_COOLDOWN_SECONDS
                _logger.warning("iTunes returned HTTP %s; pausing iTunes lookups for %ds", exc.code, int(_ITUNES_COOLDOWN_SECONDS))
        except Exception:
            result = None
            had_error = True
    else:
        had_error = True

    if result is None or not result.get("album") or not result.get("year"):
        try:
            mb = lookup_musicbrainz(artist, title, timeout=timeout)
        except Exception:
            mb = None
            had_error = True
        if mb is not None:
            if result is None:
                result = mb
            else:
                for k in ("album", "year", "genre", "cover_url"):
                    if not result.get(k) and mb.get(k):
                        result[k] = mb[k]

    if result is not None or not had_error:
        with _cache_lock:
            _meta_cache[key] = result
    return result


def _tag_value(f, key: str) -> str:
    try:
        vals = f.get(key)
        if vals:
            return str(vals[0] or "").strip()
    except Exception:
        _logger.debug("Suppressed error in tag_lookup", exc_info=True)
    return ""


def _write_cover_to_file(path: Path, cover_bytes: bytes) -> bool:
    ext = path.suffix.lower()
    if ext == ".mp3":
        from mutagen.id3 import APIC, ID3, ID3NoHeaderError

        try:
            id3 = ID3(str(path))
        except ID3NoHeaderError:
            id3 = ID3()
        id3.delall("APIC")
        id3.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_bytes))
        id3.save(str(path))
        return True
    if ext in (".m4a", ".mp4", ".alac"):
        from mutagen.mp4 import MP4, MP4Cover

        mp4 = MP4(str(path))
        if mp4.tags is None:
            mp4.add_tags()
        mp4.tags["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
        mp4.save()
        return True
    if ext == ".flac":
        from mutagen.flac import FLAC, Picture

        flac = FLAC(str(path))
        pic = Picture()
        pic.type = 3
        pic.mime = "image/jpeg"
        pic.desc = "Cover"
        pic.data = cover_bytes
        flac.clear_pictures()
        flac.add_picture(pic)
        flac.save()
        return True
    return False


def write_tags_and_cover(path, meta: dict, cover_bytes: bytes | None = None, overwrite: bool = False) -> list[str]:
    """Write metadata fields and optional cover art into an audio file safely."""
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.id3 import ID3NoHeaderError

    p = Path(path)
    if not p.is_file():
        return []

    written = []
    if p.suffix.lower() == ".mp3":
        try:
            f = EasyID3(str(p))
        except ID3NoHeaderError:
            f = EasyID3()
    else:
        f = mutagen.File(str(p), easy=True)
        if f is None:
            return []
        if f.tags is None:
            try:
                f.add_tags()
            except Exception:
                return []

    mapping = (
        ("artist", meta.get("artist") or ""),
        ("title", meta.get("title") or ""),
        ("album", meta.get("album") or ""),
        ("date", meta.get("year") or ""),
        ("genre", meta.get("genre") or ""),
        ("tracknumber", meta.get("track_number") or ""),
    )
    for field, val in mapping:
        val = str(val).strip()
        if not val:
            continue
        cur = _tag_value(f, field)
        if overwrite or not cur:
            if cur != val:
                try:
                    f[field] = val
                    written.append(field)
                except Exception:
                    _logger.debug("Suppressed error in tag_lookup", exc_info=True)

    if written:
        f.save(str(p)) if isinstance(f, EasyID3) else f.save()

    if cover_bytes and (overwrite or not tags.has_cover(p)):
        try:
            if _write_cover_to_file(p, cover_bytes):
                written.append("cover")
        except Exception:
            _logger.debug("Suppressed error in tag_lookup", exc_info=True)

    return written


def _row_val(row, key: str) -> str:
    try:
        v = row[key]
        return "" if v is None else str(v).strip()
    except (KeyError, IndexError, TypeError):
        return ""


def autofill_library_tags(
    lib,
    rows=None,
    overwrite: bool = False,
    fetch_cover: bool = True,
    progress=None,
    on_count=None,
    cancel=None,
    pause=None,
    on_checked=None,
    on_event=None,
) -> dict:
    """Look up missing metadata & cover art online and save to both audio files and SQLite."""
    cols = {r["name"] for r in lib.conn.execute("PRAGMA table_info(tracks)")}
    has_ext = {"album", "year", "genre", "track_number"}.issubset(cols)

    if rows is None:
        rows = lib.tracks(local=True)
    else:
        rows = [r for r in rows if r["local_path"]]

    if not overwrite:
        candidates = []
        for r in rows:
            if not has_ext:
                candidates.append(r)
            elif not (_row_val(r, "artist") and _row_val(r, "album") and _row_val(r, "year") and _row_val(r, "genre")):
                candidates.append(r)
            elif fetch_cover and r["local_path"] and not tags.has_cover(r["local_path"]):
                candidates.append(r)
        rows = candidates

    summary = {"checked": 0, "updated": 0, "covers": 0, "not_found": 0, "errors": 0, "cancelled": False, "sources": {}}
    if not rows:
        return summary

    db_path = getattr(lib, "path", None) or getattr(lib, "db_path", None)
    if db_path:
        backup.backup_database(db_path, reason="pre-auto-tag")

    total = len(rows)
    for idx, r in enumerate(rows):
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                break
            time.sleep(0.05)
        if cancel is not None and cancel.is_set():
            summary["cancelled"] = True
            break
        if on_count:
            on_count(idx, total)
        if on_checked:
            on_checked(r["id"])

        path = Path(r["local_path"])
        if not path.is_file():
            continue

        summary["checked"] += 1
        artist = _row_val(r, "artist")
        title = _row_val(r, "title")
        if not artist or not title:
            a2, t2 = split_filename(path.stem)
            artist = artist or a2
            title = title or t2

        meta = lookup_metadata(artist, title)
        if not meta:
            summary["not_found"] += 1
            if on_event:
                on_event({"status": "not_found", "artist": artist, "title": title, "source": "", "cover": False})
            continue

        cover_bytes = None
        if fetch_cover and meta.get("cover_url") and (overwrite or not tags.has_cover(path)):
            cover_bytes = _fetch_bytes(meta["cover_url"])

        try:
            written = write_tags_and_cover(path, meta, cover_bytes=cover_bytes, overwrite=overwrite)
            if "cover" in written:
                summary["covers"] += 1

            new_artist = meta["artist"] if (overwrite or not _row_val(r, "artist")) and meta.get("artist") else _row_val(r, "artist")
            orig_title = _row_val(r, "title")
            new_title = meta["title"] if (overwrite or not orig_title) and meta.get("title") else orig_title
            new_title = preserve_collision_suffix(orig_title, new_title)

            if has_ext:
                new_album = meta["album"] if (overwrite or not _row_val(r, "album")) and meta.get("album") else _row_val(r, "album")
                new_year = meta["year"] if (overwrite or not _row_val(r, "year")) and meta.get("year") else _row_val(r, "year")
                new_genre = meta["genre"] if (overwrite or not _row_val(r, "genre")) and meta.get("genre") else _row_val(r, "genre")
                new_tnum = meta["track_number"] if (overwrite or not _row_val(r, "track_number")) and meta.get("track_number") else _row_val(r, "track_number")
                with lib.tx():
                    try:
                        lib.conn.execute(
                            "UPDATE tracks SET artist=?, title=?, key=?, album=NULLIF(?,''), year=NULLIF(?,''), "
                            "genre=NULLIF(?,''), track_number=NULLIF(?,'') WHERE id=?",
                            (new_artist, new_title, track_key(new_artist, new_title), new_album, new_year, new_genre, new_tnum, r["id"]),
                        )
                    except sqlite3.IntegrityError:
                        lib.conn.execute(
                            "UPDATE tracks SET album=NULLIF(?,''), year=NULLIF(?,''), "
                            "genre=NULLIF(?,''), track_number=NULLIF(?,'') WHERE id=?",
                            (new_album, new_year, new_genre, new_tnum, r["id"]),
                        )
            elif (new_artist, new_title) != (_row_val(r, "artist"), _row_val(r, "title")):
                with lib.tx():
                    try:
                        lib.conn.execute(
                            "UPDATE tracks SET artist=?, title=?, key=? WHERE id=?",
                            (new_artist, new_title, track_key(new_artist, new_title), r["id"]),
                        )
                    except sqlite3.IntegrityError:
                        pass

            src_name = str(meta.get("source") or "Online")
            summary["sources"][src_name] = summary["sources"].get(src_name, 0) + 1
            got_cover = "cover" in written
            if written or has_ext:
                summary["updated"] += 1
                if progress:
                    progress(f"[auto-tag] {new_artist} - {new_title}")
            if on_event:
                on_event({"status": "updated", "artist": new_artist, "title": new_title, "source": src_name, "cover": got_cover})
        except Exception as exc:
            summary["errors"] += 1
            if progress:
                progress(f"[auto-tag fail] {path}: {exc}")
            if on_event:
                on_event({"status": "error", "artist": artist, "title": title, "source": str(meta.get("source") or ""), "cover": False, "error": str(exc)})

    return summary


def format_autofill_summary(summary: dict) -> str:
    lines = [
        f"Checked: {summary.get('checked', 0)}",
        f"Updated: {summary.get('updated', 0)} (covers embedded: {summary.get('covers', 0)})",
        f"Not found online: {summary.get('not_found', 0)}",
    ]
    if summary.get("errors"):
        lines.append(f"Errors: {summary['errors']}")
    if summary.get("cancelled"):
        lines.append("(Cancelled before finishing)")
    return "\n".join(lines)
