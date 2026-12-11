"""Write artist/title tags (and read cover art) so files look right in any player."""
from pathlib import Path

from .normalize import norm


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
        cur = str((f.get(field) or [""])[0] or "")
        if overwrite or not cur.strip():
            if cur != value:
                f[field] = value
                written.append(field)
    if written:
        f.save(str(path)) if isinstance(f, EasyID3) else f.save()
    return written


def tag_library(lib, playlist=None, overwrite=False, apply=False, progress=None, on_count=None, cancel=None):
    """Compare each local file's tags with the library. Returns (to_change, changed) lists of
    (track row, fields). With apply=False nothing is written (preview)."""
    import mutagen

    todo = []
    for r in lib.tracks(playlist=playlist, local=True):
        p = Path(r["local_path"])
        if not p.exists():
            continue
        try:
            f = mutagen.File(str(p), easy=True)
        except Exception:
            continue
        if f is None:
            continue
        cur_a = str((f.get("artist") or [""])[0] or "").strip() if f.tags is not None else ""
        cur_t = str((f.get("title") or [""])[0] or "").strip() if f.tags is not None else ""
        fields = []
        if r["artist"] and (not cur_a or (overwrite and norm(cur_a) != norm(r["artist"]))):
            fields.append("artist")
        if r["title"] and (not cur_t or (overwrite and norm(cur_t) != norm(r["title"]))):
            fields.append("title")
        if fields:
            todo.append((r, fields))
    changed = []
    if apply:
        for n, (r, fields) in enumerate(todo):
            if cancel is not None and cancel.is_set():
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