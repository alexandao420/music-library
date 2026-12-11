import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import files, resolver, tags
from .normalize import safe_filename, track_key

LARGE_DOWNLOAD = 500   # more songs than this ask for an explicit OK (app) or --yes (command line)

# Errors that another cookie setup can fix: bot check, undecryptable/locked browser cookies, and the
# HTTP 403 YouTube returns when a (stale or logged-in) cookie set is rejected.
_COOKIE_PROBLEM_MARKERS = ("dpapi", "sign in to confirm", "not a bot", "cookies", "cookie",
                           "http error 403", "forbidden")


def is_cookie_problem(message) -> bool:
    m = str(message).lower()
    return any(k in m for k in _COOKIE_PROBLEM_MARKERS)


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


def _fetch(row, dest, stem, attempt, embed_art, strict_match):
    import yt_dlp

    cookie_opts = _ydl_cookie_opts(attempt)
    url = row["youtube_url"]
    if not url:
        url = resolver.find_best_url(row, ydl_opts=cookie_opts)
        if not url:
            if strict_match:
                raise RuntimeError("no convincing YouTube match (use --loose to take the first search result)")
            url = f"ytsearch1:{row['artist']} {row['title']}".strip()
    post = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(dest / f"{stem}.%(ext)s"),
        "quiet": True, "noprogress": True, "no_warnings": True,
        "noplaylist": True,
    }
    if embed_art:
        opts["writethumbnail"] = True
        post += [{"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
                 {"key": "EmbedThumbnail"}]
        # video thumbnails are 16:9; crop the centre square so players show proper cover art
        opts["postprocessor_args"] = {"thumbnailsconvertor+ffmpeg_o": ["-c:v", "mjpeg", "-vf", "crop=ih:ih"]}
    opts["postprocessors"] = post
    opts.update(cookie_opts)
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])


def download_track(row, dest: Path, cookies_from_browser=None, cookies_file=None, strategy=None,
                   embed_art=True, strict_match=True):
    """Download one track as a tagged mp3 with yt-dlp (needs ffmpeg). Returns the file path."""
    dest = Path(dest)
    stem = safe_filename(_label(row))
    target = dest / f"{stem}.mp3"
    if target.exists():
        return str(target)
    strategy = strategy or CookieStrategy(cookies_from_browser, cookies_file, auto=False)
    last = None
    for attempt in strategy.snapshot():
        try:
            try:
                _fetch(row, dest, stem, attempt, embed_art, strict_match)
            except Exception as exc:
                if target.exists():
                    pass  # audio is there; only the cover-art step failed
                elif embed_art and not is_cookie_problem(exc) and "no convincing" not in str(exc):
                    _fetch(row, dest, stem, attempt, False, strict_match)  # retry once without artwork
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
    if not target.exists():
        raise RuntimeError("download produced no file")
    try:
        tags.write_tags(target, row["artist"], row["title"], overwrite=True)
    except Exception:
        pass  # tagging is a bonus; the file is good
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
    """Drop entries for tracks we just retried, then add this run's failures."""
    if not failed_log:
        return
    keep = [e for e in load_failed(failed_log) if track_key(e.get("artist", ""), e.get("title", "")) not in attempted_keys]
    Path(failed_log).write_text(json.dumps(keep + failures, ensure_ascii=False, indent=2), encoding="utf-8")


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
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_track, r, Path(dest_for.get(r["id"], dest)), strategy=strategy,
                               embed_art=embed_art, strict_match=strict_match): r for r in rows}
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
                failed.append({"artist": r["artist"], "title": r["title"], "error": str(e)[:200]})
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
