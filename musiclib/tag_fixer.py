"""Identify and fix wrong track tags and filenames using AcoustID audio fingerprints,
filename/folder cleanup, and online metadata lookup (iTunes / MusicBrainz).
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import backup, fingerprint, normalize, organizer, tag_lookup, tags
from .scan_config import get_scan_workers
from . import log as _log
_logger = _log.get_logger(__name__)

_SCAN_CHUNK = 256
_PARALLEL_THRESHOLD = 32

ACOUSTID_URL = "https://api.acoustid.org/v2/lookup"
USER_AGENT = "MusicLibrary/1.0 (https://github.com/alexandao420/MusicLibrary)"

_NOISE_PATTERNS = [
    r"\(\s*(?:official\s*(?:music\s*)?(?:video|audio|lyric\s*video|visualizer)|lyrics?|audio|hd|4k|hq|remastered(?:\s*\d{4})?|explicit|clean)\s*\)",
    r"\[\s*(?:official\s*(?:music\s*)?(?:video|audio|lyric\s*video|visualizer)|lyrics?|audio|hd|4k|hq|320\s*kbps|mp3|flac|m4a|remastered(?:\s*\d{4})?)\s*\]",
    r"(?i)\b(?:320kbps|128kbps|256kbps|www\.[a-z0-9.-]+\.[a-z]{2,})\b",
]
_GENERIC_ARTISTS = {
    "", "unknown", "unknown artist", "desconhecido", "artista desconhecido",
    "various", "various artists", "vários artistas", "track", "audio", "music",
}
_GENERIC_DIRS = {
    "music", "musicas", "músicas", "downloads", "download", "desktop",
    "documents", "documentos", "tracks", "songs", "organized", "unsorted",
    "tmp", "temp", "audio",
}


def clean_text(text: str) -> str:
    """Strip common download/YouTube noise and normalize whitespace."""
    s = (text or "").replace("_", " ").strip()
    for pat in _NOISE_PATTERNS:
        s = re.sub(pat, " ", s, flags=re.IGNORECASE)
    s = normalize.strip_video_id(s)
    s = tag_lookup.strip_edition_noise(s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -–—")
    return s


def strip_leading_track_num(title: str) -> str:
    """Remove leading track numbers like '01 - Song', '01. Song', or '01 Song'."""
    s = (title or "").strip()
    s = re.sub(r"^\d{1,3}\s*[-._)]\s*", "", s)
    # Also strip '01 Artist' when followed by a word (but don't wipe pure numbers like '1999')
    s = re.sub(r"^\d{1,2}\s+(?=[A-Za-zÀ-ÿ])", "", s)
    return s.strip()


def _is_generic_artist(artist: str) -> bool:
    s = (artist or "").strip().lower()
    if s in _GENERIC_ARTISTS:
        return True
    return bool(re.fullmatch(r"\d{1,3}|(?:track|faixa)\s*\d{1,3}", s))


def guess_from_row_and_path(row: dict) -> tuple[str, str]:
    """Return best cleaned (artist, title) guess from current tags, filename, and parent folders."""
    raw_artist = strip_leading_track_num(clean_text(str(row.get("artist") or "")))
    raw_title = strip_leading_track_num(clean_text(str(row.get("title") or "")))
    if _is_generic_artist(raw_artist) and raw_title:
        t_artist, t_title = normalize.split_filename(raw_title)
        t_artist = clean_text(t_artist)
        t_title = strip_leading_track_num(clean_text(t_title))
        if t_artist and not _is_generic_artist(t_artist) and t_title:
            raw_artist, raw_title = t_artist, t_title
    local_path = row.get("local_path") or ""

    if local_path:
        p = Path(local_path)
        stem_clean = clean_text(p.stem)
        f_artist, f_title = normalize.split_filename(stem_clean)
        f_artist = clean_text(f_artist)
        f_title = strip_leading_track_num(clean_text(f_title))

        if _is_generic_artist(raw_artist) and f_artist and not _is_generic_artist(f_artist):
            raw_artist = f_artist
        if (not raw_title or raw_title.lower().startswith("track ")) and f_title:
            raw_title = f_title

        # If artist is still generic, inspect parent folders (e.g. Artist/Album/01 - Song.mp3)
        if _is_generic_artist(raw_artist):
            for parent in (p.parent, p.parent.parent):
                name = clean_text(parent.name)
                if name and name.lower() not in _GENERIC_DIRS and len(name) > 1:
                    # Prefer grandparent if parent looks like an album (only if grandparent is non-generic)
                    if parent == p.parent and p.parent.parent.name.lower() not in _GENERIC_DIRS and p.parent.parent != p.parent:
                        gp = clean_text(p.parent.parent.name)
                        if gp and gp.lower() not in _GENERIC_DIRS:
                            raw_artist = gp
                            break
                    raw_artist = name
                    break

    return raw_artist, raw_title


def _fpcalc_compressed(file_path: str | Path) -> tuple[int, str] | None:
    """Run fpcalc without -raw to get (duration_int, compressed_fingerprint) for AcoustID."""
    exe = fingerprint.fpcalc_path()
    if not exe:
        return None
    out = subprocess.run(
        [exe, "-length", "120", str(file_path)],
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=fingerprint.NO_WINDOW,
    )
    if out.returncode != 0:
        return None
    duration = None
    fp = ""
    for line in out.stdout.splitlines():
        if line.startswith("DURATION="):
            try:
                duration = int(round(float(line.split("=", 1)[1])))
            except ValueError:
                pass
        elif line.startswith("FINGERPRINT="):
            fp = line.split("=", 1)[1].strip()
    if not duration or not fp:
        return None
    return duration, fp


def lookup_acoustid(file_path: str | Path, api_key: str) -> dict | None:
    """Identify a track by its audio fingerprint via AcoustID."""
    key = (api_key or "").strip()
    if not key:
        return None
    fp_data = _fpcalc_compressed(file_path)
    if not fp_data:
        return None
    duration, fp = fp_data
    params = urllib.parse.urlencode(
        {
            "client": key,
            "meta": "recordings releasegroups compress",
            "duration": str(duration),
            "fingerprint": fp,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        ACOUSTID_URL,
        data=params,
        headers={"User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None

    if payload.get("status") != "ok":
        return None
    results = sorted(payload.get("results") or [], key=lambda r: float(r.get("score") or 0), reverse=True)
    for res in results:
        score = float(res.get("score") or 0)
        if score < 0.5:
            continue
        for rec in res.get("recordings") or []:
            title = (rec.get("title") or "").strip()
            artists = ", ".join(
                (a.get("name") or "").strip()
                for a in (rec.get("artists") or [])
                if (a.get("name") or "").strip()
            )
            if not title or not artists:
                continue
            album = ""
            year = ""
            rgs = rec.get("releasegroups") or []
            if rgs:
                album = (rgs[0].get("title") or "").strip()
            return {
                "artist": artists,
                "title": title,
                "album": album,
                "year": year,
                "genre": "",
                "track_number": "",
                "cover_url": "",
                "source": "AcoustID",
                "score": score,
            }
    return None


def _suggested_filename(artist: str, title: str, orig_path: str) -> str:
    ext = Path(orig_path).suffix
    a = organizer.sanitize_name(artist) if artist else ""
    t = organizer.sanitize_name(title) if title else ""
    if a and t:
        return f"{a} - {t}{ext}"
    if t:
        return f"{t}{ext}"
    return Path(orig_path).name


def _read_file_tags(path: str | Path) -> dict[str, str]:
    """Read existing tags from the audio file so DB rows lacking album/year/genre don't re-trigger."""
    out = {"artist": "", "title": "", "album": "", "year": "", "genre": "", "track_number": ""}
    try:
        import mutagen
        f = mutagen.File(str(path), easy=True)
    except Exception:
        return out
    if f is None or not getattr(f, "tags", None):
        return out

    def _first(key: str) -> str:
        val = f.get(key)
        if not val:
            return ""
        return str(val[0] if isinstance(val, (list, tuple)) else val).strip()

    out["artist"] = _first("artist")
    out["title"] = _first("title")
    out["album"] = _first("album")
    dt = _first("date")
    out["year"] = dt[:4] if len(dt) >= 4 else dt
    out["genre"] = _first("genre")
    tn = _first("tracknumber")
    out["track_number"] = tn.split("/")[0].strip() if tn else ""
    return out


def _row_dict(row) -> dict:
    return dict(row) if not isinstance(row, dict) else row


def plan_fixes(
    rows,
    *,
    acoustid_key: str = "",
    use_acoustid: bool = True,
    use_online: bool = True,
    on_progress=None,
    on_proposal=None,
    on_checked=None,
    on_status=None,
    cancel=None,
    pause=None,
) -> list[dict]:
    """Analyze tracks and return proposed tag/filename fixes."""
    items = [_row_dict(r) for r in rows if (_row_dict(r).get("local_path") or "").strip()]
    total = len(items)
    proposals: list[dict] = []

    for idx, row in enumerate(items, 1):
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                break
            time.sleep(0.05)
        if cancel is not None and cancel.is_set():
            break
        local_path = row["local_path"]
        if not Path(local_path).is_file():
            if on_progress:
                on_progress(idx, total, Path(local_path).name)
            continue

        file_tags = _read_file_tags(local_path)
        cur_artist = str(row.get("artist") or file_tags["artist"] or "").strip()
        cur_title = str(row.get("title") or file_tags["title"] or "").strip()
        cur_album = str(row.get("album") or file_tags["album"] or "").strip()
        cur_year = str(row.get("year") or file_tags["year"] or "").strip()[:4]
        cur_genre = str(row.get("genre") or file_tags["genre"] or "").strip()
        cur_track_num = str(row.get("track_number") or file_tags["track_number"] or "").strip()
        cur_name = Path(local_path).name

        if on_progress:
            on_progress(idx, total, cur_name)

        meta = None
        if use_acoustid and acoustid_key:
            meta = lookup_acoustid(local_path, acoustid_key)
            if meta and use_online:
                # Enrich album/year/genre/cover via iTunes/MusicBrainz using identified artist+title
                extra = tag_lookup.lookup_metadata(meta["artist"], meta["title"])
                if extra:
                    for field in ("album", "year", "genre", "track_number", "cover_url"):
                        if not meta.get(field) and extra.get(field):
                            meta[field] = extra[field]

        guess_artist, guess_title = guess_from_row_and_path(row)

        if meta is None and use_online:
            if guess_title:
                meta = tag_lookup.lookup_metadata(guess_artist, guess_title)
                if meta is None and guess_artist and guess_artist.lower() != guess_title.lower():
                    # Try swapped artist/title in case tags or filename were reversed
                    swapped = tag_lookup.lookup_metadata(guess_title, guess_artist)
                    if swapped:
                        meta = swapped

        if meta:
            new_artist = str(meta.get("artist") or guess_artist or cur_artist).strip()
            new_title = str(meta.get("title") or guess_title or cur_title).strip()
            new_album = str(meta.get("album") or cur_album).strip()
            new_year = str(meta.get("year") or cur_year).strip()[:4]
            new_genre = str(meta.get("genre") or cur_genre).strip()
            new_track_num = str(meta.get("track_number") or cur_track_num).strip()
            cover_url = meta.get("cover_url") or ""
            source = meta.get("source") or "Online"
            score = float(meta.get("score") or 1.0)
        else:
            new_artist = str(guess_artist or cur_artist).strip()
            new_title = str(guess_title or cur_title).strip()
            new_album = cur_album
            new_year = cur_year
            new_genre = cur_genre
            new_track_num = cur_track_num
            cover_url = ""
            source = "Filename/Clean"
            score = 0.0

        # Keep collision markers like '[Alt 2]' so distinct audios never get renamed/merged onto the base track.
        suffix_source = cur_title if normalize.preserve_collision_suffix(cur_title, 'x') != 'x' else Path(local_path).stem
        new_title = normalize.preserve_collision_suffix(suffix_source, new_title)
        new_name = _suggested_filename(new_artist, new_title, local_path)
        cur_p = Path(local_path)
        target_p = cur_p.with_name(new_name)
        needs_rename = new_name != cur_name
        if needs_rename and target_p.exists():
            # Already renamed with collision suffix like "Artist - Title (1).mp3"
            stem_no_num = re.sub(r"\s*\(\d+\)$", "", cur_p.stem)
            if stem_no_num.lower() == target_p.stem.lower():
                needs_rename = False
                new_name = cur_name

        needs_cover = bool(cover_url) and cur_p.suffix.lower() == ".mp3" and not tags.has_cover(local_path)

        reasons = []
        if new_artist != cur_artist:
            reasons.append("Artist")
        if new_title != cur_title:
            reasons.append("Title")
        if new_album and new_album != cur_album:
            reasons.append("Album")
        if new_year and new_year != cur_year:
            reasons.append("Year")
        if new_genre and new_genre != cur_genre:
            reasons.append("Genre")
        if needs_rename:
            reasons.append("Rename")
        if needs_cover:
            reasons.append("Cover")
        changed = bool(reasons)
        if row.get("id") is not None:
            if on_checked:
                on_checked(row["id"])
            if on_status:
                if meta:
                    verify_status = f"verified:{meta.get('source') or 'Online'}"
                elif use_online or (use_acoustid and acoustid_key):
                    verify_status = "unmatched"
                else:
                    verify_status = "local_only"
                on_status(row["id"], verify_status)
        if not changed:
            continue

        prop = {
            "track_id": row["id"],
            "local_path": local_path,
            "cur_artist": cur_artist,
            "cur_title": cur_title,
            "cur_album": cur_album,
            "cur_year": cur_year,
            "cur_genre": cur_genre,
            "new_artist": new_artist,
            "new_title": new_title,
            "new_album": new_album,
            "new_year": new_year,
            "new_genre": new_genre,
            "new_track_number": new_track_num,
            "cover_url": cover_url,
            "cur_filename": cur_name,
            "new_filename": new_name,
            "source": source,
            "changes": ", ".join(reasons),
            "score": score,
        }
        proposals.append(prop)
        if on_proposal:
            on_proposal(prop)
        if idx % 10 == 0:
            time.sleep(0.001)

    return proposals


def _unique_target(target: Path, current: Path) -> Path:
    """Return a non-colliding path in the same folder."""
    if target == current or not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    n = 1
    while True:
        cand = target.with_name(f"{stem} ({n}){suffix}")
        if cand == current or not cand.exists():
            return cand
        n += 1


def _write_tags_overwrite(path: str | Path, prop: dict, cover_bytes: bytes | None) -> bool:
    import mutagen
    from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TRCK

    p = Path(path)
    f = mutagen.File(str(p), easy=True)
    if f is None:
        return False
    if f.tags is None:
        try:
            f.add_tags()
        except Exception:
            return False

    # Containers like WAVE expose raw ID3 rather than EasyID3 keys
    if isinstance(f.tags, ID3):
        frames = {
            "new_artist": TPE1,
            "new_title": TIT2,
            "new_album": TALB,
            "new_year": TDRC,
            "new_genre": TCON,
            "new_track_number": TRCK,
        }
        for key, frame_cls in frames.items():
            val = prop.get(key)
            if val:
                f.tags.delall(frame_cls.__name__)
                f.tags.add(frame_cls(encoding=3, text=[str(val)]))
        f.save()
        return True

    try:
        if prop.get("new_artist"):
            f["artist"] = [prop["new_artist"]]
        if prop.get("new_title"):
            f["title"] = [prop["new_title"]]
        if prop.get("new_album"):
            f["album"] = [prop["new_album"]]
        if prop.get("new_year"):
            f["date"] = [prop["new_year"]]
        if prop.get("new_genre"):
            f["genre"] = [prop["new_genre"]]
        if prop.get("new_track_number"):
            f["tracknumber"] = [prop["new_track_number"]]
        f.save()
    except (KeyError, TypeError, ValueError):
        return False

    if cover_bytes and p.suffix.lower() == ".mp3":
        try:
            raw = ID3(str(p))
            if not raw.getall("APIC"):
                raw.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_bytes))
                raw.save(v2_version=3)
        except Exception:
            _logger.debug("Suppressed error in tag_fixer", exc_info=True)
    return True


def apply_fixes(
    lib,
    proposals: list[dict],
    *,
    write_tags: bool = True,
    rename_files: bool = True,
    fetch_cover: bool = True,
    on_progress=None,
    cancel=None,
    _skip_backup: bool = False,
) -> dict:
    """Apply approved tag and filename fixes safely with automatic DB backup."""
    if not _skip_backup and proposals and getattr(lib, "path", None) and str(lib.path) != ":memory:":
        backup.backup_database(lib.path, reason="pre-fix-tags")

    cols = {r["name"] for r in lib.conn.execute("PRAGMA table_info(tracks)")}
    applied = 0
    renamed = 0
    tags_written = 0
    failed: list[tuple[str, str]] = []
    details: list[dict] = []
    total = len(proposals)

    for idx, prop in enumerate(proposals, 1):
        if cancel is not None and cancel.is_set():
            break
        cur_path = Path(prop["local_path"])
        if on_progress:
            on_progress(idx, total, cur_path.name)
        if not cur_path.is_file():
            failed.append((cur_path.name, "File not found"))
            continue

        new_path = cur_path
        did_tag = False
        did_rename = False
        try:
            if write_tags:
                cover = None
                if fetch_cover and prop.get("cover_url"):
                    cover = tag_lookup._fetch_bytes(prop["cover_url"])
                if _write_tags_overwrite(cur_path, prop, cover):
                    tags_written += 1
                    did_tag = True

            if rename_files and prop.get("new_filename") and prop["new_filename"] != cur_path.name:
                target = _unique_target(cur_path.with_name(prop["new_filename"]), cur_path)
                if target.name != cur_path.name:
                    cur_path.rename(target)
                    new_path = target
                    renamed += 1
                    did_rename = True

            updates = {"artist": prop["new_artist"], "title": prop["new_title"], "local_path": str(new_path)}
            new_key = normalize.track_key(prop["new_artist"], prop["new_title"])
            existing = lib.conn.execute(
                "SELECT id FROM tracks WHERE key=? AND id<>?",
                (new_key, prop["track_id"]),
            ).fetchone()
            if existing is None:
                updates["key"] = new_key
            for col, val in (
                ("album", prop.get("new_album")),
                ("year", prop.get("new_year")),
                ("genre", prop.get("new_genre")),
                ("track_number", prop.get("new_track_number")),
            ):
                if col in cols and val:
                    updates[col] = val

            set_sql = ", ".join(f"{k}=?" for k in updates)
            with lib.tx():
                lib.conn.execute(
                    f"UPDATE tracks SET {set_sql} WHERE id=?",
                    (*updates.values(), prop["track_id"]),
                )
            applied += 1
            details.append(
                {
                    "track_id": prop["track_id"],
                    "cur_artist": prop.get("cur_artist", ""),
                    "cur_title": prop.get("cur_title", ""),
                    "new_artist": prop.get("new_artist", ""),
                    "new_title": prop.get("new_title", ""),
                    "cur_filename": cur_path.name,
                    "new_filename": new_path.name,
                    "source": prop.get("source", ""),
                    "tagged": did_tag,
                    "renamed": did_rename,
                }
            )
        except (OSError, sqlite3.Error, Exception) as exc:
            failed.append((cur_path.name, str(exc)))

    return {
        "applied": applied,
        "renamed": renamed,
        "tags_written": tags_written,
        "failed": failed,
        "details": details,
        "cancelled": bool(cancel is not None and cancel.is_set()),
    }


def format_fix_summary(res: dict) -> str:
    """Format a human-readable summary of applied tag and filename fixes."""
    lines = [
        f"Updated in library: {res.get('applied', 0)}",
        f"Tags written to files: {res.get('tags_written', 0)}",
        f"Files renamed: {res.get('renamed', 0)}",
    ]
    if res.get("cancelled"):
        lines.append("(Operation was cancelled before finishing all selected tracks.)")
    details = res.get("details") or []
    if details:
        lines.append("")
        lines.append("Changes applied:")
        for d in details:
            before = f"{d.get('cur_artist') or '?'} - {d.get('cur_title') or '?'}"
            after = f"{d.get('new_artist') or '?'} - {d.get('new_title') or '?'}"
            notes = []
            if d.get("tagged"):
                notes.append("tags")
            if d.get("renamed"):
                notes.append(f"renamed -> {d.get('new_filename')}")
            if d.get("source"):
                notes.append(d["source"])
            suffix = f" [{' | '.join(notes)}]" if notes else ""
            lines.append(f"• {before}  →  {after}{suffix}")
    failed = res.get("failed") or []
    if failed:
        lines.append("")
        lines.append(f"Failed ({len(failed)}):")
        for name, err in failed:
            lines.append(f"• {name}: {err}")
    return "\n".join(lines)


def is_high_confidence(prop: dict, min_acoustid_score: float = 0.75) -> bool:
    """Return True when a proposed fix is safe for unattended auto-apply."""
    src = prop.get("source") or ""
    if src == "AcoustID":
        return float(prop.get("score") or 0.0) >= min_acoustid_score
    if src in ("iTunes", "MusicBrainz", "Filename/Clean"):
        return True
    return False


def auto_fix_tracks(
    lib,
    rows,
    *,
    acoustid_key: str = "",
    use_acoustid: bool = True,
    use_online: bool = True,
    write_tags: bool = True,
    rename_files: bool = True,
    fetch_cover: bool = True,
    min_acoustid_score: float = 0.75,
    on_progress=None,
    on_fixed=None,
    on_status=None,
    cancel=None,
    pause=None,
) -> dict:
    """Analyze and immediately apply high-confidence fixes track-by-track (resumable, unattended)."""
    items = [_row_dict(r) for r in rows if (_row_dict(r).get("local_path") or "").strip()]
    total = len(items)
    if items and getattr(lib, "path", None) and str(lib.path) != ":memory:":
        backup.backup_database(lib.path, reason="pre-auto-fix")

    analyzed = 0
    applied = 0
    renamed = 0
    tags_written = 0
    skipped_low_conf = 0
    failed: list[tuple[str, str]] = []
    details: list[dict] = []

    for idx, row in enumerate(items, 1):
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                break
            time.sleep(0.05)
        if cancel is not None and cancel.is_set():
            break

        local_path = row["local_path"]
        if not Path(local_path).is_file():
            if on_progress:
                on_progress(idx, total, Path(local_path).name)
            continue

        analyzed += 1
        st_holder: list[str] = []
        props = plan_fixes(
            [row],
            acoustid_key=acoustid_key,
            use_acoustid=use_acoustid,
            use_online=use_online,
            on_progress=lambda _i, _n, name, idx=idx: on_progress(idx, total, name) if on_progress else None,
            on_status=lambda _tid, st: st_holder.append(st),
            cancel=cancel,
            pause=pause,
        )
        if on_status and row.get("id") is not None and st_holder:
            on_status(row["id"], st_holder[-1])

        if not props:
            continue

        prop = props[0]
        if not is_high_confidence(prop, min_acoustid_score=min_acoustid_score):
            skipped_low_conf += 1
            continue

        res = apply_fixes(
            lib,
            [prop],
            write_tags=write_tags,
            rename_files=rename_files,
            fetch_cover=fetch_cover,
            cancel=cancel,
            _skip_backup=True,
        )
        applied += res["applied"]
        tags_written += res["tags_written"]
        renamed += res["renamed"]
        failed.extend(res["failed"])
        details.extend(res["details"])
        if on_fixed and res["details"]:
            on_fixed(prop, res["details"][0])

    return {
        "analyzed": analyzed,
        "applied": applied,
        "renamed": renamed,
        "tags_written": tags_written,
        "skipped_low_conf": skipped_low_conf,
        "failed": failed,
        "details": details,
        "cancelled": bool(cancel is not None and cancel.is_set()),
    }


def _read_sync_row(row):
    lp = row["local_path"]
    if not Path(lp).is_file():
        return row, None
    return row, _read_file_tags(lp)


def sync_db_tags_from_files(
    lib,
    rows=None,
    *,
    skip_ids=None,
    on_checked=None,
    on_count=None,
    cancel=None,
    pause=None,
    workers: int | None = None,
) -> dict:
    """Populate empty DB metadata columns (album, year, genre, track_number) from local audio file tags."""
    cols = {r["name"] for r in lib.conn.execute("PRAGMA table_info(tracks)")}
    target_cols = [c for c in ("album", "year", "genre", "track_number") if c in cols]
    if not target_cols:
        return {"checked": 0, "updated": 0, "cancelled": False}

    skip = set(skip_ids) if skip_ids else set()
    pool = [_row_dict(r) for r in (rows if rows is not None else lib.tracks(local=True))]
    candidates = [
        r for r in pool
        if (r.get("local_path") or "").strip()
        and any(not str(r.get(c) or "").strip() for c in target_cols)
    ]
    todo = [r for r in candidates if int(r["id"]) not in skip] if skip else candidates
    total = len(todo)
    checked = 0
    updated = 0
    batch_sql: list[tuple[dict, int]] = []

    def _flush():
        if not batch_sql:
            return
        with lib.tx():
            for upd, tid in batch_sql:
                set_sql = ", ".join(f"{k}=?" for k in upd)
                lib.conn.execute(f"UPDATE tracks SET {set_sql} WHERE id=?", (*upd.values(), tid))
        batch_sql.clear()

    def _wait_if_paused():
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                return False
            time.sleep(0.05)
        return not (cancel is not None and cancel.is_set())

    def _apply_row(idx, row, ft):
        nonlocal checked, updated
        if on_count:
            on_count(idx, total)
        checked += 1
        if ft is None:
            return
        upd = {}
        for c in target_cols:
            if not str(row.get(c) or "").strip() and ft.get(c):
                upd[c] = ft[c]
        if upd:
            batch_sql.append((upd, int(row["id"])))
            updated += 1
            if len(batch_sql) >= 50:
                _flush()
        if on_checked is not None:
            on_checked(int(row["id"]))

    if workers is None:
        workers = get_scan_workers(lib)
    if workers > 1 and total >= _PARALLEL_THRESHOLD:
        idx = 0
        with ThreadPoolExecutor(max_workers=min(int(workers), 8)) as ex:
            for start in range(0, total, _SCAN_CHUNK):
                if not _wait_if_paused():
                    break
                chunk = todo[start:start + _SCAN_CHUNK]
                for row, ft in ex.map(_read_sync_row, chunk):
                    if cancel is not None and cancel.is_set():
                        break
                    _apply_row(idx, row, ft)
                    idx += 1
    else:
        for idx, row in enumerate(todo):
            if not _wait_if_paused():
                break
            _, ft = _read_sync_row(row)
            _apply_row(idx, row, ft)

    _flush()
    return {
        "checked": checked,
        "updated": updated,
        "skipped_history": len(candidates) - len(todo),
        "cancelled": bool(cancel is not None and cancel.is_set()),
    }
