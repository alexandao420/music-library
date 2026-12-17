import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import files, log, resolver, tag_lookup, tags
from .normalize import safe_filename, track_key

logger = log.get_logger(__name__)

VALID_FORMATS = ("mp3", "opus", "m4a", "flac", "best")
LARGE_DOWNLOAD = 500   # more songs than this ask for an explicit OK (app) or --yes (command line)

# Errors that another cookie setup can fix: bot check, undecryptable/locked browser cookies, and the
# HTTP 403 YouTube returns when a (stale or logged-in) cookie set is rejected.
_COOKIE_PROBLEM_MARKERS = ("dpapi", "sign in to confirm", "not a bot", "cookies", "cookie",
                           "http error 403", "forbidden")


_DEAD_VIDEO_MARKERS = (
    "private video",
    "video unavailable",
    "not available",
    "has been removed",
    "terminated",
    "confirm your age",
    "age-restricted",
)


def is_cookie_problem(message) -> bool:
    m = str(message).lower()
    return any(k in m for k in _COOKIE_PROBLEM_MARKERS)


def _is_dead_video_error(message) -> bool:
    m = str(message).lower()
    return any(k in m for k in _DEAD_VIDEO_MARKERS)


def _firefox_available() -> bool:
    appdata = os.environ.get("APPDATA")
    candidates = [Path(appdata) / "Mozilla" / "Firefox" / "profiles.ini"] if appdata else []
    candidates.append(Path.home() / ".mozilla" / "firefox" / "profiles.ini")
    return any(p.exists() for p in candidates)


class CookieStrategy:
    """Ordered list of (browser, cookies_file) attempts shared by all download threads.

    Starts with what the user asked for. When a bot check, the Chrome/Edge DPAPI decrypt error
    (yt-dlp issue 10927) or a 403 shows up it falls back to no cookies (cheapest, usually enough), then
    Firefox cookies, then a cookies.txt next to the project. Whatever works is tried first from then on."""

    def __init__(self, browser=None, cookies_file=None, auto=True, extra_files=None):
        self._lock = threading.Lock()
        first = (browser, cookies_file)
        self.attempts = [first]
        if auto:
            alts = []
            if first != (None, None):
                alts.append((None, None))
            if _firefox_available() and browser != "firefox":
                alts.append(("firefox", None))
            for f in (extra_files if extra_files is not None else [Path("cookies.txt")]):
                if Path(f).exists() and str(f) != str(cookies_file):
                    alts.append((None, str(f)))
            for a in alts:
                if a not in self.attempts:
                    self.attempts.append(a)

    def snapshot(self):
        with self._lock:
            return list(self.attempts)

    def mark_good(self, attempt):
        with self._lock:
            if attempt in self.attempts:
                self.attempts.remove(attempt)
                self.attempts.insert(0, attempt)


def _ydl_cookie_opts(attempt):
    browser, cookies_file = attempt
    opts = {}
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    if cookies_file:
        opts["cookiefile"] = cookies_file
    return opts


def _label(row):
    return f"{row['artist']} - {row['title']}" if row["artist"] else row["title"]


def _row_get(row, key, default=""):
    try:
        v = row[key]
        return default if v is None else v
    except (KeyError, IndexError, TypeError):
        return default


def _find_downloaded(dest: Path, stem: str, audio_format: str) -> Path | None:
    if audio_format != "best":
        p = dest / f"{stem}.{audio_format}"
        return p if p.exists() else None
    for ext in ("opus", "m4a", "mp3", "ogg", "flac", "webm"):
        p = dest / f"{stem}.{ext}"
        if p.exists():
            return p
    return None


def _fetch(row, dest, stem, attempt, embed_art, strict_match, audio_format="mp3", audio_quality="192"):
    import yt_dlp

    cookie_opts = _ydl_cookie_opts(attempt)
    url = row["youtube_url"]
    if not url:
        url = resolver.find_best_url(row, ydl_opts=cookie_opts)
        if not url:
            if strict_match:
                raise RuntimeError("no convincing YouTube match (use --loose to take the first search result)")
            entries = resolver.search_youtube(row, n=3, ydl_opts=cookie_opts)
            if entries:
                url = resolver.entry_url(entries[0])
            if not url:
                url = f"ytsearch1:{row['artist']} {row['title']}".strip()
    fmt = (audio_format or "mp3").strip().lower()
    if fmt not in VALID_FORMATS:
        fmt = "mp3"
    qual = str(audio_quality or "192").strip()
    post = []
    if fmt != "best":
        post.append({"key": "FFmpegExtractAudio", "preferredcodec": fmt, "preferredquality": qual})
    opts = {
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
        "outtmpl": str(dest / f"{stem}.%(ext)s"),
        "quiet": True, "noprogress": True, "no_warnings": True,
        "noplaylist": True,
        "ignoreerrors": False,
        "retries": 3,
        "fragment_retries": 3,
        "extractor_retries": 3,
        "socket_timeout": 20,
    }
    if embed_art and fmt != "best":
        opts["writethumbnail"] = True
        post += [{"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
                 {"key": "EmbedThumbnail"}]
        # video thumbnails are 16:9; crop the centre square so players show proper cover art
        opts["postprocessor_args"] = {"thumbnailsconvertor+ffmpeg_o": ["-c:v", "mjpeg", "-vf", "crop=ih:ih"]}
    if post:
        opts["postprocessors"] = post
    opts.update(cookie_opts)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as exc:
        msg = str(exc).lower()
        if "requested format is not available" in msg:
            fallbacks = (
                {"format": "best/ba/b"},
                {"format": "bestaudio/best", "extractor_args": {"youtube": {"player_client": ["android_vr", "android", "ios", "tv"]}}},
                {"format": "best/ba/b", "extractor_args": {"youtube": {"player_client": ["web_safari", "mweb", "default"]}}},
            )
            last_exc = exc
            for extra in fallbacks:
                fb_opts = dict(opts, **extra)
                try:
                    with yt_dlp.YoutubeDL(fb_opts) as ydl:
                        ydl.download([url])
                    return
                except Exception as exc2:
                    last_exc = exc2
            if row["youtube_url"]:
                alt_url = resolver.find_best_url(row, ydl_opts=cookie_opts)
                if alt_url and alt_url != url:
                    fb_opts = dict(opts, format="bestaudio/best", extractor_args={"youtube": {"player_client": ["android_vr", "android", "ios", "tv"]}})
                    try:
                        with yt_dlp.YoutubeDL(fb_opts) as ydl:
                            ydl.download([alt_url])
                        return
                    except Exception as exc3:
                        last_exc = exc3
            raise last_exc
        if row["youtube_url"] and _is_dead_video_error(msg):
            alt_url = resolver.find_best_url(row, ydl_opts=cookie_opts)
            if alt_url and alt_url != url:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([alt_url])
                return
        raise


def download_track(row, dest: Path, cookies_from_browser=None, cookies_file=None, strategy=None,
                   embed_art=True, strict_match=True, audio_format="mp3", audio_quality="192"):
    """Download one track with yt-dlp (needs ffmpeg for transcoding). Returns the file path."""
    dest = Path(dest)
    fmt = (audio_format or "mp3").strip().lower()
    if fmt not in VALID_FORMATS:
        fmt = "mp3"
    stem = safe_filename(_label(row))
    existing = _find_downloaded(dest, stem, fmt)
    if existing is not None:
        return str(existing)
    strategy = strategy or CookieStrategy(cookies_from_browser, cookies_file, auto=False)
    last = None
    for attempt in strategy.snapshot():
        try:
            fetch_kw = {} if (fmt == "mp3" and str(audio_quality or "192").strip() == "192") else {
                "audio_format": fmt, "audio_quality": audio_quality,
            }
            try:
                _fetch(row, dest, stem, attempt, embed_art, strict_match, **fetch_kw)
            except Exception as exc:
                if _find_downloaded(dest, stem, fmt) is not None:
                    logger.debug("Cover-art postprocess failed for %s; keeping downloaded audio", stem, exc_info=True)
                elif embed_art and not is_cookie_problem(exc) and "no convincing" not in str(exc):
                    _fetch(row, dest, stem, attempt, False, strict_match, **fetch_kw)  # retry once without artwork
                else:
                    raise
            strategy.mark_good(attempt)
            last = None
            break
        except Exception as exc:
            last = exc
            if not is_cookie_problem(exc):
                break  # a real failure (video gone, no match...): other cookies will not help
    if last is not None:
        raise last
    target = _find_downloaded(dest, stem, fmt)
    if target is None:
        raise RuntimeError("download produced no file")
    meta = {
        "artist": str(_row_get(row, "artist", "")).strip(),
        "title": str(_row_get(row, "title", "")).strip(),
        "album": str(_row_get(row, "album", "")).strip(),
        "year": str(_row_get(row, "year", "")).strip(),
        "genre": str(_row_get(row, "genre", "")).strip(),
        "track_number": str(_row_get(row, "track_number", "")).strip(),
    }
    try:
        if any(meta[k] for k in ("album", "year", "genre", "track_number")):
            tag_lookup.write_tags_and_cover(target, meta, overwrite=True)
        else:
            tags.write_tags(target, meta["artist"], meta["title"], overwrite=True)
    except Exception:
        logger.warning("Failed to write post-download tags to %s", target, exc_info=True)
    return str(target)


# --- failure log --------------------------------------------------------------
def load_failed(failed_log):
    p = Path(failed_log)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


_REASONS = (  # (text in the error, what it means), first match wins
    ("HTTP Error 403", "YouTube refused the download (403); a newer yt-dlp usually fixes this"),
    ("Requested format is not available", "YouTube format unavailable (try retrying or updating yt-dlp)"),
    ("429", "YouTube rate limit (429); try again later"),
    ("confirm your age", "age-restricted video"),
    ("Private video", "private video"),
    ("not available", "the video is not available any more"),
    ("unavailable", "the video is not available any more"),
    ("no convincing YouTube match", "no YouTube video matched well enough"),
    ("timed out", "the connection timed out"),
)


def failure_reason(error):
    """A short, plain reason for an error recorded in the failure log."""
    error = error or ""
    return next((text for needle, text in _REASONS if needle in error), error[:120] or "unknown")


def is_missing(row):
    """A song to download: it has no file, or its file was deleted or moved away since (files.gone_files)."""
    return not row["local_path"] or files.file_gone(row["local_path"])


def _update_failed_log(failed_log, attempted_keys, failures):
    """Drop entries for tracks we just retried, then atomically write this run's failures."""
    if not failed_log:
        return
    target = Path(failed_log)
    target.parent.mkdir(parents=True, exist_ok=True)
    keep = [e for e in load_failed(target) if track_key(e.get("artist", ""), e.get("title", "")) not in attempted_keys]
    payload = json.dumps(keep + failures, ensure_ascii=False, indent=2)
    tmp = target.with_name(f"{target.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        logger.warning("Failed to write failure log %s", target, exc_info=True)
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                   auto_cookies, embed_art, strict_match, on_count=None, cancel=None, dest_for=None):
    """`dest_for` maps track id -> folder for rows that do not go to `dest` itself."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_for = dest_for or {}
    for folder in set(dest_for.values()):
        Path(folder).mkdir(parents=True, exist_ok=True)
    strategy = CookieStrategy(cookies_from_browser, cookies_file, auto=auto_cookies)
    ok, failed, attempted = 0, [], set()
    audio_format = (lib.get_setting("download_format", "mp3") or "mp3").strip().lower() if hasattr(lib, "get_setting") else "mp3"
    audio_quality = (lib.get_setting("download_quality", "192") or "192").strip() if hasattr(lib, "get_setting") else "192"
    extra_dl_kw = {} if (audio_format == "mp3" and audio_quality == "192") else {
        "audio_format": audio_format, "audio_quality": audio_quality,
    }
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_track, r, Path(dest_for.get(r["id"], dest)), strategy=strategy,
                               embed_art=embed_art, strict_match=strict_match, **extra_dl_kw): r for r in rows}
        for fut in as_completed(futures):
            if fut.cancelled():
                continue  # cancelled before it started: not attempted, not failed
            r = futures[fut]
            attempted.add(r["key"])
            try:
                path = fut.result()
                with lib.tx():
                    lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (path, r["id"]))
                ok += 1
                progress(f"[ok] {r['artist']} - {r['title']}")
            except Exception as e:  # keep going; report at the end
                failed.append({"artist": r["artist"], "title": r["title"], "error": str(e)[:500]})
                progress(f"[fail] {r['artist']} - {r['title']}: {str(e)[:80]}")
            if on_count:
                on_count(ok + len(failed), len(rows))
            if cancel is not None and cancel.is_set():
                for f in futures:  # downloads already running finish; the rest never start
                    f.cancel()
    _update_failed_log(failed_log, attempted, failed)
    return ok, failed


def download_missing(lib, dest, playlist=None, limit=None, workers=4, failed_log=None, progress=print,
                     cookies_from_browser=None, cookies_file=None, auto_cookies=True, embed_art=True,
                     strict_match=True, rows=None, on_count=None, cancel=None):
    """Download every track without a local file (or just `rows`, e.g. a smart playlist's).
    on_count(done, total) reports progress; set `cancel` (an Event) to stop starting new downloads.
    Returns (ok, failed list)."""
    if rows is None:
        rows = lib.tracks(playlist=playlist)
    rows = [r for r in rows if is_missing(r)]
    if limit:
        rows = rows[:limit]
    return _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                          auto_cookies, embed_art, strict_match, on_count, cancel)


def playlist_folders(playlists):
    """{playlist name: folder name}, one per playlist; two names that clean up to the same text get " (2)"..."""
    out, used = {}, set()
    for name in playlists:
        base = safe_filename(name) or "playlist"
        folder, n = base, 1
        while folder.lower() in used:
            n += 1
            folder = f"{base} ({n})"
        used.add(folder.lower())
        out[name] = folder
    return out


def plan_playlists(lib, playlists, rows=None):
    """Which missing songs go in which playlist's folder: {playlist name: [rows]}. A song that is in several of
    the playlists is taken once, by the first of them in the order given. `rows` limits it to chosen songs."""
    want = None if rows is None else {r["id"] for r in rows}
    plan, taken = {}, set()
    for name in playlists:
        mine = []
        for r in lib.tracks(playlist=name):
            if r["id"] in taken or (want is not None and r["id"] not in want) or not is_missing(r):
                continue
            taken.add(r["id"])
            mine.append(r)
        plan[name] = mine
    return plan


def download_playlists(lib, dest, playlists, rows=None, workers=4, failed_log=None, progress=print,
                       cookies_from_browser=None, cookies_file=None, auto_cookies=True, embed_art=True,
                       strict_match=True, on_count=None, cancel=None, write_m3u=True):
    """Download the missing songs of several playlists, each playlist into its own folder `dest/<name>/`.
    A song that belongs to more than one of them is downloaded once, into the first one; every folder also gets
    `<name>.m3u` listing all the playlist's songs that exist on disk (absolute paths, so the shared ones work).
    `rows` limits the download to chosen songs. Returns (ok, failed list)."""
    plan = plan_playlists(lib, playlists, rows)
    folders = playlist_folders(playlists)
    dest = Path(dest)
    dest_for, todo = {}, []
    for name, mine in plan.items():
        for r in mine:
            dest_for[r["id"]] = dest / folders[name]
            todo.append(r)
    ok, failed = _download_rows(lib, todo, dest, workers, failed_log, progress, cookies_from_browser, cookies_file,
                                auto_cookies, embed_art, strict_match, on_count, cancel, dest_for=dest_for)
    if write_m3u:
        from .export import export_m3u

        for name in playlists:
            try:
                folder = dest / folders[name]
                folder.mkdir(parents=True, exist_ok=True)
                export_m3u(lib, name, folder / f"{folders[name]}.m3u")
            except OSError as exc:
                progress(f"[warn] could not write the .m3u of {name}: {exc}")
    return ok, failed


def failed_rows(lib, failed_log):
    """The failure log against the library: ([(row, entry)] of the songs still to get, one per song, and the entries
    no longer needed - the song has a file now, or is not in the library any more)."""
    todo, stale, seen = [], [], set()
    for e in load_failed(failed_log):
        tid = lib.track_id(e.get("artist", ""), e.get("title", ""))  # also finds a song merged since it failed
        row = lib.conn.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone() if tid is not None else None
        if row is None or not is_missing(row):
            stale.append(e)
        elif row["id"] not in seen:
            seen.add(row["id"])
            todo.append((row, e))
    return todo, stale


def retry_failed(lib, dest, failed_log="failed_downloads.json", workers=4, progress=print,
                 cookies_from_browser=None, cookies_file=None, auto_cookies=True, embed_art=True,
                 strict_match=True, on_count=None, cancel=None, only=None):
    """Retry the songs of the failure log that are still missing; with `only` (track ids), just those. Entries no
    longer needed leave the log. Returns (ok, failed list, skipped) - skipped = those entries."""
    todo, stale = failed_rows(lib, failed_log)
    if stale:
        _update_failed_log(failed_log, {track_key(e.get("artist", ""), e.get("title", "")) for e in stale}, [])
    rows = [r for r, _ in todo if only is None or r["id"] in only]
    if not rows:
        return 0, [], len(stale)
    ok, failed = _download_rows(lib, rows, dest, workers, failed_log, progress, cookies_from_browser,
                                cookies_file, auto_cookies, embed_art, strict_match, on_count, cancel)
    return ok, failed, len(stale)
