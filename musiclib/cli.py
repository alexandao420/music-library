import argparse
import sys

from . import dedupe as dd
from . import download as dl
from . import export, files, importers, pick, sync
from .db import Library, beside, default_path
from . import log as _log
_logger = _log.get_logger(__name__)


def _fmt(r):
    return f"{r['artist']} - {r['title']}" if r["artist"] else r["title"]


def _songs_named(lib, texts):
    """Library track ids for songs written "Artist - Title" (as `missing` and `history` print them), and the texts
    that match no song in the library."""
    from .normalize import split_filename

    ids, unknown = [], []
    for text in texts:
        tid = lib.track_id(*split_filename(text))
        (unknown if tid is None else ids).append(text if tid is None else tid)
    return ids, unknown


def _song_args(s, verb):
    s.add_argument("songs", nargs="*", metavar="SONG", help=f'songs to {verb}, written "Artist - Title"')
    s.add_argument("--from", dest="from_query", metavar="QUERY",
                   help=f"{verb} the tracks matching this smart-playlist query too (e.g. 'local plays:0')")


def _add_download_opts(s):
    s.add_argument("--workers", type=int, default=4)
    s.add_argument("--failed-log", help="list of the songs that failed (default: failed_downloads.json next to the "
                                       "library)")
    s.add_argument("--cookies-from-browser", metavar="BROWSER",
                   help="use YouTube cookies from a browser (chrome, edge, firefox...) to pass the bot check")
    s.add_argument("--cookies", metavar="FILE", help="Netscape cookies.txt file instead of a browser")
    s.add_argument("--no-auto-cookies", action="store_true",
                   help="do not fall back to Firefox/cookies.txt/no cookies when the bot check or DPAPI error hits")
    s.add_argument("--no-art", action="store_true", help="do not embed cover art")
    s.add_argument("--loose", action="store_true",
                   help="when no search result matches convincingly, take the first one anyway")


def build_parser():
    p = argparse.ArgumentParser(prog="musiclib", description="Unified local music library manager")
    p.add_argument("--db", help="library file (default: $MUSICLIB_DB, else library.db in the current folder if there is "
                                "one, else the one in the musiclib folder)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("import-json", help="import old playlists.json / playlists_cache.json / music_list.json")
    s.add_argument("paths", nargs="+")
    s = sub.add_parser("import-spotify", help="import public Spotify playlist(s) by URL")
    s.add_argument("urls", nargs="+")
    s = sub.add_parser("import-spotify-profile",
                       help="import every public playlist listed on Spotify profile(s) (open.spotify.com/user/<id>)")
    s.add_argument("urls", nargs="+")
    s = sub.add_parser("import-youtube", help="import public YouTube playlist(s) by URL")
    s.add_argument("urls", nargs="+")
    s = sub.add_parser("scan", help="link audio files in a folder to library tracks")
    s.add_argument("folder")
    s.add_argument("--no-orphans", action="store_true", help="do not add unmatched files as tracks")
    sub.add_parser("prune", help="forget local paths whose file is gone")
    s = sub.add_parser("relink", help="find local-only tracks that are really library tracks "
                                      "(e.g. 'alt-J (Delta) Breezeblocks [id]') and with --apply merge them")
    s.add_argument("--threshold", type=int, default=90)
    s.add_argument("--apply", action="store_true")
    s = sub.add_parser("dedupe", help="find (and with --apply merge) near-duplicate tracks")
    s.add_argument("--threshold", type=int, default=95)
    s.add_argument("--audio", action="store_true",
                   help="compare audio fingerprints of local files instead of names (run `fingerprint` first)")
    s.add_argument("--min-similarity", type=float, default=0.80, help="with --audio: 0..1, default 0.80")
    s.add_argument("--apply", action="store_true")
    s = sub.add_parser("fingerprint", help="compute Chromaprint fingerprints for local files (needs fpcalc)")
    s.add_argument("--limit", type=int)
    s = sub.add_parser("missing", help="list tracks without a local file")
    s.add_argument("--playlist")
    s = sub.add_parser("download", help="download missing tracks as tagged mp3 (yt-dlp + ffmpeg)")
    s.add_argument("dest")
    s.add_argument("--playlist", action="append",
                   help="only this playlist; give it several times to download several, each into its own folder")
    s.add_argument("--folders", action="store_true", help="put each playlist in its own folder under dest")
    s.add_argument("--limit", type=int)
    s.add_argument("--yes", action="store_true",
                   help=f"do not stop for a download of more than {dl.LARGE_DOWNLOAD} songs")
    _add_download_opts(s)
    s = sub.add_parser("retry-failed", help="retry the tracks listed in failed_downloads.json")
    s.add_argument("dest")
    _add_download_opts(s)
    s = sub.add_parser("tag", help="write artist/title tags from the library into local files (preview unless --apply)")
    s.add_argument("--playlist")
    s.add_argument("--overwrite", action="store_true", help="also replace tags that differ (default: only fill empty ones)")
    s.add_argument("--apply", action="store_true")
    s = sub.add_parser("update-playlist", help="compare a playlist with its live Spotify/YouTube version")
    s.add_argument("playlist", help="playlist name in the library")
    s.add_argument("--apply", action="store_true", help="add new tracks")
    s.add_argument("--remove-gone", action="store_true", help="with --apply: unlink tracks no longer in the playlist")
    s = sub.add_parser("links", help="print song links (Spotify first) for a playlist, for sharing")
    s.add_argument("playlist")
    s = sub.add_parser("discord-post", help="post a playlist's links to a Discord channel via webhook")
    s.add_argument("playlist", help="playlist or smart playlist name")
    s.add_argument("--webhook", help="webhook URL (else MUSICLIB_DISCORD_WEBHOOK or the saved one)")
    s.add_argument("--save-webhook", action="store_true", help="remember --webhook in the library settings")
    s.add_argument("--limit", type=int, help="only the first N songs")
    s.add_argument("--dry-run", action="store_true", help="print the messages instead of sending them")
    s = sub.add_parser("random", help="pick random track(s) - weighted towards what you have not heard lately")
    s.add_argument("-n", type=int, default=1)
    s.add_argument("--playlist")
    s.add_argument("--local", action="store_true", help="only tracks with a local file")
    s.add_argument("--smart", metavar="NAME_OR_QUERY", help="pick from a smart playlist (or an ad-hoc query)")
    s.add_argument("--forgotten", action="store_true", help="pick from the playlist you have neglected longest")
    s.add_argument("--uniform", action="store_true", help="plain random instead of the weighted shuffle")
    s.add_argument("--cooldown", type=float, default=7, metavar="DAYS",
                   help="skip tracks played within this many days (default 7, 0 = off)")
    s.add_argument("--open", action="store_true", help="open the file / URL (counts as a play)")
    s.add_argument("--copy", action="store_true", help="copy the link/path to the clipboard")
    s = sub.add_parser("presence-check", help="show a test 'Listening to' activity on your Discord profile for a few seconds")
    s.add_argument("--client-id", help="Discord Application ID (else MUSICLIB_DISCORD_CLIENT_ID or the saved one)")
    s.add_argument("--save", action="store_true", help="remember --client-id for the desktop app")
    s.add_argument("--seconds", type=int, default=15, help="how long to show it (default 15)")
    s.add_argument("--art", metavar="ARTIST - TITLE", help="also test the album art lookup with this song")
    sub.add_parser("playlists", help="list playlists")
    s = sub.add_parser("playlist-new", help="create a playlist of your own, optionally filled from a smart query")
    s.add_argument("name")
    s.add_argument("--from", dest="from_query", metavar="QUERY",
                   help="fill it with the tracks matching this smart-playlist query (e.g. 'local plays:0')")
    s = sub.add_parser("playlist-delete", help="delete a playlist, yours or imported (its songs stay in the library)")
    s.add_argument("name")
    s.add_argument("--files", action="store_true",
                   help="also move to the Recycle Bin / Trash the files of its songs that are in no other playlist "
                        "(those songs stay in the library, as missing)")
    s = sub.add_parser("playlist-rename", help="rename a playlist you created")
    s.add_argument("name")
    s.add_argument("new_name")
    s = sub.add_parser("playlist-add", help="add library songs to the end of a playlist you created")
    s.add_argument("name")
    _song_args(s, "add")
    s = sub.add_parser("playlist-remove", help="take songs out of a playlist you created (they stay in the library)")
    s.add_argument("name")
    _song_args(s, "remove")
    s = sub.add_parser("stats", help="library totals")
    s.add_argument("--full", action="store_true", help="also top artists and most played")
    s.add_argument("--html", metavar="FILE", help="write the dashboard (charts) to an HTML file")
    s.add_argument("--open", action="store_true", help="with --html: open it in the browser")
    s = sub.add_parser("history", help="what you listened to, newest first")
    s.add_argument("-n", type=int, default=30, help="how many plays to show (default 30, 0 = all)")
    s.add_argument("--days", type=float, metavar="N", help="only the last N days")
    s.add_argument("--top", action="store_true", help="with --days: the most played songs of that period instead")
    s.add_argument("--clear", action="store_true", help="empty the history (play counts are kept); needs --yes")
    s.add_argument("--yes", action="store_true", help="confirm --clear")
    s = sub.add_parser("smart-save", help="save a smart playlist (a query that stays up to date)")
    s.add_argument("name")
    s.add_argument("query")
    sub.add_parser("smart-list", help="list smart playlists")
    s = sub.add_parser("smart-run", help="show the tracks of a smart playlist or an ad-hoc query")
    s.add_argument("name_or_query")
    s = sub.add_parser("smart-delete", help="delete a smart playlist")
    s.add_argument("name")
    sub.add_parser("smart-help", help="explain the smart playlist query language")
    s = sub.add_parser("export-m3u", help="write an .m3u of a playlist's (or smart playlist's) local files")
    s.add_argument("playlist")
    s.add_argument("out")
    return p


def parse_args(argv=None):
    """The arguments, with the library and the failed-downloads list found the same way as the desktop app does."""
    args = build_parser().parse_args(argv)
    args.db = args.db or default_path()
    if hasattr(args, "failed_log") and not args.failed_log:
        args.failed_log = beside(args.db, "failed_downloads.json")
    return args


def main(argv=None):
    from . import log
    log.setup_logging()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            _logger.debug("Suppressed error in cli", exc_info=True)
    args = parse_args(argv)
    lib = Library(args.db)
    try:
        return _run(args, lib)
    finally:
        lib.close()


def _too_large(total, args):
    """The size guard: more than LARGE_DOWNLOAD songs needs --yes. True (after saying so) when it stops here."""
    if total > dl.LARGE_DOWNLOAD and not args.yes:
        print(f"{total} songs is more than {dl.LARGE_DOWNLOAD} (about {total * 6 / 1024:.0f} GB); add --yes to go ahead.")
        return True
    return False


def _dl_kwargs(args):
    return dict(cookies_from_browser=args.cookies_from_browser, cookies_file=args.cookies,
                auto_cookies=not args.no_auto_cookies, embed_art=not args.no_art, strict_match=not args.loose)


def _run(args, lib):
    c = args.cmd
    if c == "import-json":
        for path in args.paths:
            print(path, importers.import_legacy_json(lib, path))
    elif c == "import-spotify":
        for u in args.urls:
            print(importers.import_spotify(lib, u))
    elif c == "import-spotify-profile":
        for u in args.urls:
            r = importers.import_spotify_profile(lib, u)
            note = f" ({r['total'] - r['listed']} not shown on the page)" if r["total"] > r["listed"] else ""
            print(f"{u}: {len(r['imported'])} playlists, {r['tracks']} tracks, {len(r['failed'])} failed{note}")
    elif c == "import-youtube":
        bad = 0
        for u in args.urls:
            try:
                print(importers.import_youtube(lib, u))
            except ValueError as exc:  # unreadable or not a playlist: say why and go on with the others
                print(exc)
                bad += 1
        return 1 if bad else 0
    elif c == "scan":
        print(files.scan_folder(lib, args.folder, add_orphans=not args.no_orphans))
    elif c == "prune":
        print("pruned", files.prune_missing_files(lib))
    elif c == "relink":
        found = files.find_relinks(lib, args.threshold)
        for o, t, score in found:
            print(f"{score:5.1f}  {o['artist'] or '?'} | {o['title']}")
            print(f"       -> {t['artist']} | {t['title']}")
        if args.apply and found:
            print(f"relinked {files.apply_relinks(lib, found)}")
        else:
            print(f"{len(found)} to relink" + ("; add --apply to merge" if found else ""))
    elif c == "dedupe":
        if args.audio:
            from . import fingerprint

            groups = fingerprint.find_audio_duplicates(lib, args.min_similarity)
            for g in groups:
                print(" | ".join(f"{_fmt(r)} [{r['local_path']}]" for r in g))
        else:
            groups = dd.find_duplicates(lib, args.threshold)
            for g in groups:
                print(" | ".join(_fmt(r) for r in g))
        print(f"{len(groups)} duplicate group(s)")
        if args.apply and groups:
            print("removed", dd.merge_duplicates(lib, groups))
    elif c == "fingerprint":
        from . import fingerprint

        try:
            done, failed = fingerprint.fingerprint_library(lib, progress=print, limit=args.limit)
        except RuntimeError as exc:
            print(exc)
            return 1
        print(f"fingerprinted {done}, failed {failed}")
    elif c == "missing":
        rows = lib.tracks(playlist=args.playlist, local=False)
        for r in rows:
            print(_fmt(r))
        print(f"{len(rows)} missing")
    elif c == "download":
        pls = args.playlist or []
        if len(pls) > 1 or (args.folders and pls):
            plan = dl.plan_playlists(lib, pls)
            total = sum(len(v) for v in plan.values())
            print(f"{total} missing song(s) in {len(pls)} playlist(s), one folder each under {args.dest}")
            if _too_large(total, args):
                return 1
            ok, failed = dl.download_playlists(lib, args.dest, pls, workers=args.workers, failed_log=args.failed_log,
                                               **_dl_kwargs(args))
        else:
            total = len(lib.tracks(playlist=pls[0] if pls else None, local=False))
            if args.limit:
                total = min(total, args.limit)
            if _too_large(total, args):
                return 1
            ok, failed = dl.download_missing(lib, args.dest, pls[0] if pls else None, args.limit, args.workers,
                                             args.failed_log, **_dl_kwargs(args))
        print(f"downloaded {ok}, failed {len(failed)}" + (f" (see {args.failed_log}; `retry-failed` tries again)" if failed else ""))
        return 1 if failed and not ok else 0
    elif c == "retry-failed":
        ok, failed, skipped = dl.retry_failed(lib, args.dest, args.failed_log, args.workers, **_dl_kwargs(args))
        print(f"retried: downloaded {ok}, still failing {len(failed)}, already fine {skipped}")
        return 1 if failed and not ok else 0
    elif c == "tag":
        from . import tags

        todo, changed = tags.tag_library(lib, args.playlist, overwrite=args.overwrite, apply=args.apply,
                                         progress=print if args.apply else None)
        if not args.apply:
            for r, fields in todo:
                print(f"{_fmt(r)}  <- {', '.join(fields)}")
            print(f"{len(todo)} file(s) would change; add --apply to write the tags")
        else:
            print(f"tagged {len(changed)} of {len(todo)} file(s)")
    elif c == "update-playlist":
        row = lib.conn.execute("SELECT * FROM playlists WHERE name=?", (args.playlist,)).fetchone()
        if not row or not row["url"]:
            print("playlist not found or has no URL")
            return 1
        try:
            name, owner, remote = sync.fetch_remote(row["url"], row["source"])
        except ValueError as exc:
            print(exc)
            return 1
        d = sync.diff_playlist(lib, args.playlist, remote)
        print(f"online {d['remote_total']} | library {d['library_total']} | new {len(d['new'])} | gone {len(d['gone'])}")
        for t in d["new"]:
            print("  + " + (f"{t['artist']} - {t['title']}" if t.get("artist") else t["title"]))
        for r in d["gone"]:
            print("  - " + _fmt(r))
        if args.apply:
            print(sync.apply_diff(lib, args.playlist, d, args.remove_gone, url=row["url"], owner=owner))
    elif c == "links":
        row = lib.conn.execute("SELECT * FROM playlists WHERE name=?", (args.playlist,)).fetchone()
        print("playlist:", row["url"] if row else "(not found)")
        for r in export.playlist_rows(lib, args.playlist):
            print(pick.song_link(r) or "(no link)", "#", _fmt(r))
    elif c == "discord-post":
        return _discord(args, lib)
    elif c == "random":
        return _random(args, lib)
    elif c == "presence-check":
        return _presence_check(args, lib)
    elif c == "playlists":
        for r in lib.conn.execute(
            "SELECT p.name,p.source,COUNT(pt.track_id) n FROM playlists p "
            "LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id GROUP BY p.id ORDER BY p.name"
        ):
            print(f"{r['name']}  [{'yours' if r['source'] == lib.MANUAL else r['source'] or '-'}]  {r['n']} tracks")
    elif c == "playlist-new":
        ids = []
        if args.from_query:
            from . import smart

            try:
                ids = [r["id"] for r in smart.run(lib, args.from_query)]
            except ValueError as exc:
                print("bad query:", exc)
                return 1
        try:
            lib.create_playlist(args.name, ids)
        except ValueError as exc:
            print(exc)
            return 1
        print(f"created '{args.name}' with {len(ids)} track(s)")
    elif c == "playlist-delete":
        own = lib.playlist_files(args.name)[0] if args.files else {}
        try:
            lib.delete_playlist(args.name)
        except ValueError as exc:
            print(exc)
            return 1
        print(f"deleted '{args.name}' (its songs stay in the library)")
        if own:
            try:
                left = set(files.trash(list(own.values())))
            except OSError as exc:
                print("could not delete its files:", exc)
                return 1
            gone = {tid: p for tid, p in own.items() if p not in left}
            files.forget_files(lib, gone)
            print(f"moved {len(gone)} file(s) to the {files.BIN}; those songs show as missing")
            for p in sorted(left):
                print("  still there (open in another program?):", p)
    elif c == "playlist-rename":
        try:
            lib.rename_playlist(args.name, args.new_name)
        except ValueError as exc:
            print(exc)
            return 1
        print(f"renamed '{args.name}' to '{' '.join(args.new_name.split())}'")
    elif c in ("playlist-add", "playlist-remove"):
        if not args.songs and not args.from_query:
            print('name the songs ("Artist - Title") or give --from QUERY')
            return 1
        ids, unknown = _songs_named(lib, args.songs)
        if args.from_query:
            from . import smart

            try:
                ids += [r["id"] for r in smart.run(lib, args.from_query)]
            except ValueError as exc:
                print("bad query:", exc)
                return 1
        try:
            if c == "playlist-add":
                n = lib.add_to_playlist(args.name, ids)
                print(f"added {n} song(s) to '{args.name}'" + (f" ({len(set(ids)) - n} already in it)"
                                                               if len(set(ids)) > n else ""))
            else:
                n = lib.remove_from_playlist(args.name, ids)
                print(f"took {n} song(s) out of '{args.name}'")
        except ValueError as exc:
            print(exc)
            return 1
        for text in unknown:
            print(f"not in the library: {text}")
        if unknown:
            return 1
    elif c == "history":
        import time

        from . import history

        if args.clear:
            if not args.yes:
                print(f"this deletes the whole history ({lib.history_count()} plays); add --yes to confirm")
                return 1
            print(f"cleared {lib.clear_history()} plays")
            return 0
        if args.top:
            if not args.days:
                print("--top needs --days N")
                return 1
            for name, n in history.top_since(lib, args.days):
                print(f"{n:4d}x  {name}")
            return 0
        since = time.time() - args.days * 86400 if args.days else None
        rows = lib.history(limit=args.n, since=since)
        if not rows:
            print("no plays yet" if since is None else "no plays in that period")
        for line in history.lines(rows):
            print(line)
    elif c == "stats":
        from . import stats

        data = stats.compute(lib)
        if args.html:
            out = stats.write_html(lib, args.html)
            print("wrote", out)
            if args.open:
                import webbrowser

                webbrowser.open(out.resolve().as_uri())
        elif args.full:
            print(stats.text_report(data))
        else:
            for k, v in lib.stats().items():
                print(f"{k}: {v}")
    elif c == "smart-save":
        from . import smart

        try:
            n = len(smart.run(lib, args.query))
        except ValueError as exc:
            print("invalid query:", exc)
            return 1
        try:
            lib.save_smart(args.name, args.query)
        except ValueError as exc:
            print(f"cannot save: {exc}")
            return 1
        print(f"saved '{args.name.strip()}' ({n} tracks match right now)")
    elif c == "smart-list":
        from . import smart

        for r in lib.smart_playlists():
            try:
                n = len(smart.run(lib, r["query"]))
            except ValueError:
                n = "?"
            print(f"{r['name']}  ({n} tracks)  {r['query']}")
    elif c == "smart-run":
        from . import smart

        try:
            rows = smart.run_named(lib, args.name_or_query)
        except ValueError as exc:
            print("invalid query:", exc)
            return 1
        for r in rows:
            print(_fmt(r))
        print(f"{len(rows)} track(s)")
    elif c == "smart-delete":
        print("deleted" if lib.delete_smart(args.name) else "no such smart playlist")
    elif c == "smart-help":
        from . import smart

        print(smart.help_text())
    elif c == "export-m3u":
        w, s = export.export_m3u(lib, args.playlist, args.out)
        print(f"wrote {w} tracks, skipped {s} without files")
    return 0


def _random(args, lib):
    rows = None
    playlist = args.playlist
    if args.forgotten:
        f = pick.forgotten_playlist(lib)
        if not f:
            print("no playlists yet")
            return 1
        playlist = f[0]
        since = "never played" if f[1] is None else f"last played {f[1]:.0f} days ago"
        print(f"forgotten playlist: {playlist} ({f[2]} tracks, {since})")
    if args.smart:
        from . import smart

        try:
            rows = smart.run_named(lib, args.smart)
        except ValueError as exc:
            print("invalid query:", exc)
            return 1
        if args.local:
            rows = [r for r in rows if r["local_path"]]
    picked = pick.random_track(lib, playlist, True if args.local else None, args.n,
                               smart=not args.uniform, cooldown_days=args.cooldown, rows=rows)
    if not picked:
        print("no tracks match")
        return 1
    for r in picked:
        print(f"{_fmt(r)}  ->  {pick.best_target(r)}")
    if args.copy:
        import pyperclip
        pyperclip.copy("\n".join(pick.best_target(r) or "" for r in picked))
    if args.open:
        pick.open_track(picked[0])
        lib.record_play(picked[0]["id"])
    return 0


def _presence_check(args, lib):
    import time

    from . import presence

    cid = args.client_id or presence.default_client_id(lib)
    if not cid:
        print("no Application ID. Create a free application at https://discord.com/developers/applications,\n"
              "copy its Application ID and pass --client-id <id> (add --save to remember it).")
        return 1
    if not cid.isdigit():
        print("an Application ID is only digits")
        return 1
    if args.save and args.client_id:
        lib.set_setting("presence_client_id", cid)
    p = presence.Presence(cid, large_image=presence.default_image(lib), min_interval=0)
    row = {"title": "Presence check", "artist": "musiclib"}
    if args.art:
        from . import art
        from .normalize import split_filename

        artist, title = split_filename(args.art)
        row = {"title": title, "artist": artist}
        p.art_lookup = art.lookup
        print("cover:", art.lookup(artist, title)[0] or "none found")
    p.start()
    try:
        p.update(row, "playing", 0, args.seconds)
        deadline = time.time() + 10
        while time.time() < deadline and p.status not in (presence.CONNECTED, presence.BAD_ID, presence.NO_LIBRARY):
            time.sleep(0.1)
        if p.status != presence.CONNECTED:
            print("not connected:", p.status)
            return 1
        print(f"connected - check your Discord profile; clearing in {args.seconds} s ...")
        time.sleep(args.seconds)
    finally:
        p.stop()  # clears the activity
    print("done, activity cleared")
    return 0


def _discord(args, lib):
    from . import share

    rows = export.playlist_rows(lib, args.playlist)
    if not rows:
        print("playlist not found or empty")
        return 1
    if args.limit:
        rows = rows[:args.limit]
    row = lib.conn.execute("SELECT url FROM playlists WHERE name=?", (args.playlist,)).fetchone()
    messages = share.format_messages(args.playlist, row["url"] if row else None, rows)
    if args.dry_run:
        for m in messages:
            print(m, end="\n" + "-" * 40 + "\n")
        print(f"{len(messages)} message(s), {len(rows)} song(s) - nothing sent")
        return 0
    hook = args.webhook or share.get_webhook(lib)
    if not hook:
        print("no webhook: pass --webhook URL (add --save-webhook to remember it) or set MUSICLIB_DISCORD_WEBHOOK")
        return 1
    if not share.valid_webhook(hook):
        print("that is not a Discord webhook URL")
        return 1
    if args.save_webhook and args.webhook:
        lib.set_setting("discord_webhook", args.webhook.strip())
    print(f"posting {len(rows)} song(s) in {len(messages)} message(s) to {share.mask(hook)}")
    sent = share.post(hook, messages)
    print(f"sent {sent} message(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
