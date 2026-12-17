"""Write artist/title tags (and read cover art) so files look right in any player."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time

from .normalize import norm
from .scan_config import get_scan_workers

_SCAN_CHUNK = 256
_PARALLEL_THRESHOLD = 32


def write_tags(path, artist, title, overwrite=False):
    """Set artist/title tags. Existing values are kept unless overwrite=True.
    Returns the list of fields written (empty = nothing to do)."""
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.id3 import ID3NoHeaderError

    path = Path(path)
    written = []
    if path.suffix.lower() == ".mp3":
        try:
            f = EasyID3(str(path))
        except ID3NoHeaderError:
            f = EasyID3()  # file has no ID3 header yet: start a fresh tag and save it onto the file
    else:
        f = mutagen.File(str(path), easy=True)
        if f is None:
            return []
        if f.tags is None:
            try:
                f.add_tags()
            except Exception:
                return []
    for field, value in (("artist", artist), ("title", title)):
        if not value:
            continue
        raw = (f.get(field) or [""])[0]
        cur = "" if raw is None else str(raw)
        if overwrite or not cur.strip():
            if cur != value:
                f[field] = value
                written.append(field)
    if written:
        f.save(str(path)) if isinstance(f, EasyID3) else f.save()
    return written


def _check_track_tags(r, overwrite=False):
    """Return (row, fields_to_write) if the file needs artist/title tags, else None."""
    import mutagen

    lp = r["local_path"]
    if not lp:
        return None
    p = Path(lp)
    if not p.exists():
        return None
    try:
        f = mutagen.File(str(p), easy=True)
    except Exception:
        return None
    if f is None:
        return None
    raw_a = (f.get("artist") or [""])[0] if f.tags is not None else ""
    raw_t = (f.get("title") or [""])[0] if f.tags is not None else ""
    cur_a = "" if raw_a is None else str(raw_a).strip()
    cur_t = "" if raw_t is None else str(raw_t).strip()
    fields = []
    if r["artist"] and (not cur_a or (overwrite and norm(cur_a) != norm(r["artist"]))):
        fields.append("artist")
    if r["title"] and (not cur_t or (overwrite and norm(cur_t) != norm(r["title"]))):
        fields.append("title")
    return (r, fields) if fields else None


def _row_id(r):
    try:
        return r["id"]
    except (KeyError, IndexError, TypeError):
        return None


def _wait_if_paused(pause, cancel) -> bool:
    """Sleep while paused. Return False if cancelled."""
    while pause is not None and pause.is_set():
        if cancel is not None and cancel.is_set():
            return False
        time.sleep(0.05)
    return not (cancel is not None and cancel.is_set())


def tag_library(
    lib,
    playlist=None,
    overwrite=False,
    apply=False,
    progress=None,
    on_count=None,
    cancel=None,
    pause=None,
    rows=None,
    todo=None,
    workers=None,
    skip_ids=None,
    on_checked=None,
):
    """Compare each local file's tags with the library. Returns (to_change, changed) lists of
    (track row, fields). With apply=False nothing is written (preview).

    Pass ``rows`` to restrict the scan to specific tracks, ``skip_ids`` to resume from previous
    checks, or ``todo`` to skip scanning and apply a previously computed list directly.
    """
    cancelled = False
    if workers is None:
        workers = get_scan_workers(lib)
    if todo is None:
        source = list(rows) if rows is not None else list(lib.tracks(playlist=playlist, local=True))
        source = [r for r in source if r["local_path"]]
        if skip_ids:
            skip = {int(x) for x in skip_ids}
            source = [r for r in source if (_row_id(r) is None or int(_row_id(r)) not in skip)]
        total = len(source)
        todo = []

        def _record_result(done_n, row, res):
            if res is not None:
                todo.append(res)
            elif on_checked is not None:
                rid = _row_id(row)
                if rid is not None:
                    on_checked(int(rid))
            if on_count:
                on_count(done_n, total)

        if workers > 1 and total >= _PARALLEL_THRESHOLD:
            done = 0
            with ThreadPoolExecutor(max_workers=min(int(workers), 8)) as ex:
                for start in range(0, total, _SCAN_CHUNK):
                    if not _wait_if_paused(pause, cancel):
                        cancelled = True
                        break
                    chunk = source[start:start + _SCAN_CHUNK]
                    for row, res in zip(chunk, ex.map(lambda r: _check_track_tags(r, overwrite), chunk)):
                        done += 1
                        _record_result(done, row, res)
                        if not _wait_if_paused(pause, cancel):
                            cancelled = True
                            break
                    if cancelled:
                        break
        else:
            for n, r in enumerate(source):
                if not _wait_if_paused(pause, cancel):
                    cancelled = True
                    break
                res = _check_track_tags(r, overwrite)
                _record_result(n + 1, r, res)
    else:
        todo = list(todo)

    changed = []
    if apply and not cancelled:
        for n, (r, _fields) in enumerate(todo):
            if not _wait_if_paused(pause, cancel):
                break
            if on_count:
                on_count(n, len(todo))
            try:
                done = write_tags(r["local_path"], r["artist"], r["title"], overwrite=overwrite)
            except Exception as exc:  # unreadable/locked file: report and carry on
                if progress:
                    progress(f"[tag fail] {r['local_path']}: {exc}")
                continue
            if done:
                changed.append((r, done))
                if on_checked is not None:
                    rid = _row_id(r)
                    if rid is not None:
                        on_checked(int(rid))
                if progress:
                    progress(f"[tagged] {r['artist']} - {r['title']}")
    return todo, changed


def read_cover(path):
    """Embedded cover art bytes, or None."""
    try:
        import mutagen

        f = mutagen.File(str(path))
        if f is None:
            return None
        tags = f.tags
        if tags is None:
            return None
        if hasattr(tags, "getall"):  # ID3
            pics = tags.getall("APIC")
            if pics:
                return pics[0].data
        if hasattr(f, "pictures") and f.pictures:  # FLAC / Vorbis
            return f.pictures[0].data
        if "covr" in tags and tags["covr"]:  # MP4/M4A
            return bytes(tags["covr"][0])
    except Exception:
        pass
    return None


def has_cover(path):
    return read_cover(path) is not None
    
    
def read_metadata(path) -> dict:
    """Read artist, title, album, year, genre and track_number from an audio file."""
    import mutagen

    meta = {"artist": "", "title": "", "album": "", "year": "", "genre": "", "track_number": ""}
    try:
        f = mutagen.File(str(path), easy=True)
        if f is None or f.tags is None:
            return meta
        mapping = {
            "artist": "artist",
            "title": "title",
            "album": "album",
            "year": "date",
            "genre": "genre",
            "track_number": "tracknumber",
        }
        for key, tag_name in mapping.items():
            val = f.get(tag_name)
            if val:
                meta[key] = str(val[0]).strip()
    except Exception:
        pass
    return meta


def write_full_tags(path, fields: dict, cover_bytes: bytes | None = None, cover_mime: str = "image/jpeg"):
    """Write extended metadata fields and/or embedded cover art to an audio file."""
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.id3 import APIC, ID3, ID3NoHeaderError

    path = Path(path)
    if not path.exists():
        return

    tag_map = {
        "artist": "artist",
        "title": "title",
        "album": "album",
        "year": "date",
        "genre": "genre",
        "track_number": "tracknumber",
    }

    text_updates = {tag_map[k]: v for k, v in fields.items() if k in tag_map and v is not None}
    if text_updates:
        if path.suffix.lower() == ".mp3":
            try:
                f = EasyID3(str(path))
            except ID3NoHeaderError:
                f = EasyID3()
            for tag_name, val in text_updates.items():
                if val == "":
                    f.pop(tag_name, None)
                else:
                    f[tag_name] = str(val)
            f.save(str(path))
        else:
            f = mutagen.File(str(path), easy=True)
            if f is not None:
                if f.tags is None:
                    f.add_tags()
                for tag_name, val in text_updates.items():
                    if val == "":
                        f.pop(tag_name, None)
                    else:
                        f[tag_name] = str(val)
                f.save()

    if cover_bytes is not None:
        ext = path.suffix.lower()
        if ext == ".mp3":
            try:
                audio = ID3(str(path))
            except ID3NoHeaderError:
                audio = ID3()
            audio.delall("APIC")
            audio.add(APIC(encoding=3, mime=cover_mime, type=3, desc="Cover", data=cover_bytes))
            audio.save(str(path))
        elif ext == ".flac":
            from mutagen.flac import FLAC, Picture
            audio = FLAC(str(path))
            pic = Picture()
            pic.type = 3
            pic.mime = cover_mime
            pic.data = cover_bytes
            audio.clear_pictures()
            audio.add_picture(pic)
            audio.save()
        elif ext in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4, MP4Cover
            audio = MP4(str(path))
            fmt = MP4Cover.FORMAT_PNG if cover_mime == "image/png" else MP4Cover.FORMAT_JPEG
            audio["covr"] = [MP4Cover(cover_bytes, imageformat=fmt)]
            audio.save()