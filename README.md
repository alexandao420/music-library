# musiclib

One local music library for people whose music is scattered across Spotify playlists, YouTube playlists and folders of mp3s.

Everything lives in a single SQLite file (`library.db`): tracks, deduplicated by normalised artist + title, hold their Spotify URL, YouTube URL and local file path together; playlists point at tracks. On top of that you get a command line and a desktop app with a built-in player.

🇧🇷 **Em português:** [guia de instalação e uso passo a passo](docs/GUIA.md) (para compartilhar com amigos).

![Desktop app, dark theme](docs/screenshot-dark.png)

<details><summary>Light theme</summary>

![Desktop app, light theme](docs/screenshot-light.png)

</details>

## Features
- **Import** public Spotify playlists (no login, no API key) and YouTube playlists (yt-dlp); keep them in sync with `update-playlist`.
- **Scan** folders: files are matched to tracks by tags or `Artist - Title` filenames (a trailing yt-dlp `[video id]` is ignored), exact first, then fuzzy; `relink` merges loose files that were added as separate tracks.
- **Dedupe** near-duplicates (RapidFuzz) with guards for *Part 1/Part 2*, *Live*, remixes, and track length; optional audio fingerprints (Chromaprint).
- **Progress you can see**: scans, downloads, fingerprinting and tagging show a progress bar with time left in the app, and can be cancelled.
- **Download** what you are missing as tagged mp3 with cover art (yt-dlp + ffmpeg); the YouTube match is scored by title, length and channel instead of taking the first hit; failures are logged and can be retried (the app lists them with their playlist and why they failed, so you choose which). A song whose file you delete or move away counts as missing again on its own, unless it is on a drive that is not connected.
- **Built-in player** (mp3, ogg, flac, wav): queue, seek, volume, shuffle, repeat, cover art, play counts, a **play history** (every listen is logged, newest first), and a choice of audio output device.
- **Global hotkeys** (Windows): `Ctrl+Alt` + arrows play/pause, skip and pick a random song while another window has focus.
- **Queue and your own playlists**: right-click songs to *Play next* / *Add to queue* across playlists, build playlists by hand, keep them in any order, drag and drop songs between the list, the queue and your playlists, and preview the cover of the selected song.
- **Playlists page**: every playlist in one sortable table with its songs, how many still have no file, its length,
  plays, last listen, source and owner, and what you can do with it a right-click away.
- **Smart shuffle** that favours what you have not heard lately, and *Surprise me* for neglected playlists.
- **Smart playlists**: saved queries such as `local plays:0 added:<30d` that stay up to date.
- **Stats dashboard**: a self-contained HTML page with charts.
- **Share**: print links for a playlist, post it to a Discord channel through a webhook, or show what you are playing, with the album cover, on your Discord profile (Rich Presence, opt-in).
- **Export** `.m3u`, including smart playlists.

## Install
*Instalação e uso em português, passo a passo, para quem não programa: [docs/GUIA.md](docs/GUIA.md).*

Requires Python 3.10+ (with Tkinter for the desktop app) and [ffmpeg](https://ffmpeg.org/) on `PATH` for downloads.

```bash
git clone https://github.com/xBetex/music-library.git
cd music-library
pip install -e ".[art]"     # "art" adds Pillow for cover art in the player bar
```

On Windows you can skip all of this: download the project and double-click **`Instalar.bat`**. It finds (or installs, through winget) Python, installs the dependencies and ffmpeg, and offers a desktop shortcut; then start the app with `MusicLibrary.bat`.

This installs two commands, `musiclib` (CLI) and `musiclib-gui` (desktop app). Without installing, `python -m musiclib <command>` and `python -m musiclib.gui` work from the project folder; on Windows `MusicLibrary.bat` starts the app.

Playwright is installed with the program: Spotify gives a plain page only the first ~30 songs of a playlist, so the rest is read with a hidden Microsoft Edge window (Edge ships with Windows; without it, or without `playwright`, big playlists import incomplete, e.g. 30 of 33 songs). Optional extras: `".[dev]"` (pytest, ruff). Audio fingerprints need the `fpcalc` tool from [Chromaprint](https://acoustid.org/chromaprint) on `PATH`.

The database is `library.db`, found the same way by the app and the commands, from whatever folder they start in: `--db path` or the `MUSICLIB_DB` environment variable if given; else `library.db` in the current folder, if there is one; else the one in the project folder (installed without the project folder: `%APPDATA%\musiclib` on Windows, `~/.local/share/musiclib` elsewhere). `failed_downloads.json` sits next to it.

**Taskbar (Windows):** right-click the running app's taskbar button > *Pin to taskbar* keeps a musiclib icon there, with its own name and icon, that opens the same library. Starting musiclib while it is already open on that library (from the pin, a shortcut or `musiclib-gui`) brings the open window back, even from the tray, instead of starting a second player. The pin remembers the Python and the folder it was made with: after moving the project folder or upgrading Python, unpin it and pin it again.

## Quick start
```bash
# 1. import playlists (public, no login)
musiclib import-spotify https://open.spotify.com/playlist/<id>
musiclib import-spotify-profile https://open.spotify.com/user/<id>   # every playlist listed on a profile (about 10 max)
musiclib import-youtube "https://www.youtube.com/playlist?list=<id>"

# 2. link the files you already have to the tracks
musiclib scan "D:\Music\Songs"

# 3. clean up near-duplicates (preview first, then --apply)
musiclib dedupe
musiclib dedupe --apply

# 4. see what is missing and fetch it
musiclib missing --playlist "My playlist"
musiclib download "D:\Music\Songs\new" --playlist "My playlist" --limit 20
musiclib download "D:\Music\Songs\new" --playlist "Rock" --playlist "Jazz"   # one folder per playlist (--yes above 500 songs)
musiclib retry-failed "D:\Music\Songs\new"          # re-run whatever failed

# 5. listen
musiclib random --local --open            # weighted towards what you have not heard lately
musiclib random --forgotten -n 5          # from the playlist you neglected longest
musiclib random --smart "local plays:0"   # from a smart playlist or an ad-hoc query
musiclib history                          # what you listened to, newest first (-n, --days 7)
musiclib history --days 30 --top          # most played songs of the last 30 days
```
Run `musiclib <command> --help` for every option. Other commands: `playlists`, `playlist-new`, `playlist-rename`, `playlist-add`, `playlist-remove`, `playlist-delete` (any playlist; `--files` also moves the files only it has to the Recycle Bin), `smart-delete`, `fingerprint`, `stats`, `history` (`--clear --yes` empties the log), `prune` (forget deleted files), `relink` (merge loose files that duplicate a library track), `export-m3u`, `links`, `update-playlist`, `tag`.

If YouTube answers "confirm you're not a bot", pass `--cookies-from-browser firefox` (or `chrome`/`edge`) or export a `cookies.txt` and use `--cookies cookies.txt`. Recent Chrome/Edge versions often fail with a DPAPI decrypt error ([yt-dlp issue 10927](https://github.com/yt-dlp/yt-dlp/issues/10927)); musiclib then falls back to Firefox cookies, a `cookies.txt` in the current folder, and finally no cookies.

Playlists you make yourself can be built from the command line too. Songs are written `"Artist - Title"`, as
`missing` and `history` print them (accents and case do not matter), or picked with a smart-playlist query:
```bash
musiclib playlist-new "Road trip"
musiclib playlist-add "Road trip" "Cazuza - Exagerado" "Lulu Santos - Como uma Onda"
musiclib playlist-add "Road trip" --from "local plays:0 artist:cazuza"
musiclib playlist-remove "Road trip" "Cazuza - Exagerado"
musiclib playlist-rename "Road trip" "Road trip 2026"
```

## Desktop app
`musiclib-gui` (or double-click `MusicLibrary.bat`). The song list shows every song, however big the library (it draws only the rows on screen, so 40,000 songs scroll, sort and search as quickly as 40). Filter by owner, playlist (or ★ smart playlist) and All/Local/Missing; click a column header to sort; search by song, playlist or owner (every word you type, in any order, accents and case ignored: *legiao tempo* finds *Legião Urbana - Tempo Perdido*). Double-click a track to play it; tracks with no local file open their Spotify/YouTube link. Space plays/pauses, Ctrl+Left/Right skips (and system-wide hotkeys, see below); *Player > Audio output* picks the speakers or headphones. The close button hides the window to the system tray (the music keeps playing): click the tray icon to bring it back, right-click it for play/pause, next, previous, random pick and Quit; *View > Close button hides the window to the tray* turns this off. The panel on the right previews the selected song's cover (click to enlarge) and has the **Queue** and **History** tabs (History lists what you played, newest first: double-click to play it again, right-click for *Play next* / *Add to queue* / *Show in the song list*, *Clear history...* empties the log and keeps the play counts). Right-click songs for *Play next*, *Add to queue*, *Add to playlist* and *Remove from playlist*; the **Playlists** menu and tab create and rename playlists you made, and delete any playlist (imported Spotify/YouTube playlists can't be edited, but they can be deleted; importing one again brings it back). Deleting a playlist keeps its songs in the library; a tick box also moves to the Recycle Bin the files of its songs that are in no other playlist. The **Playlists page** (the *Songs | Playlists* switch at the top left, or `Ctrl+2`; `Ctrl+1` goes back) lists every playlist in one sortable table: its songs, how many have no file yet, its length, how often its songs were played and when one last was, where it comes from and whose it is, with *Show All / Mine / Imported / Smart* and a filter box. Double-click a playlist (or press `Enter`) to open it in the song list; right-click it to play it, add it to the queue, download what is missing, export it, post it to Discord, rename it (`F2`, yours) or delete it (`Del`) or update it from Spotify/YouTube, and highlight several to download them all at once. The app opens on the page you used last. The **Playlists** tab in the side panel stays as the quick list to drop songs on: it lists every playlist with a filter box: right-click one for *Open playlist* or *Download playlist...*; creating a playlist leaves the song list as it is, so you can select songs and press **Add selected songs** (or drag them onto the playlist). Right-click songs for *Download song* or *Delete file from computer...* (also *Library > Delete selected songs' files...*): the file goes to the Recycle Bin (the Trash on macOS and Linux), never deleted outright, and the song stays in the library and its playlists as missing, so a download can get it again; a song that is playing stops first. Playlists have an order: the **#** column shows it and sorting by **#** is the default when you open one. **Drag and drop**: drag songs (one or several) onto the Queue list to line them up, onto a playlist in the Playlists tab to add them, or, in a playlist you made sorted by #, to a new place in the list (a line shows where they land; `Alt+Up` / `Alt+Down` move the selection one place and the right-click menu has *Move up / down one place* and *Move to top / bottom*). Entries in the queue can be dragged into a new order too. **File > Import Spotify profile URL...** imports every playlist a profile lists. *Download > Download missing...* lets you tick which of the missing songs to fetch. For a **mass download**, highlight several playlists in the Playlists tab (Ctrl/Shift) and right-click > *Download N playlists*: the same chooser lists everything missing with its target folder, each playlist goes into its own folder (with an `.m3u`), and more than 500 songs asks for an explicit OK. Imports, scans, downloads and playlist updates run in the background: the status bar shows a progress bar with the count and an estimate of the time left, and scans, downloads, fingerprinting and tag writing have a **Cancel** button (downloads already running finish first, nothing is lost). *View > Switch dark / light theme* switches the theme; the menu bar, the drop-down and right-click menus and the window's title bar follow it too (the title bar on Windows 11; Windows 10 only turns it dark or light). **It carries on where you left off:** the window opens at its last size and place, with the same playlist, Shuffle and Repeat, and the queue as it was, the song that was playing cued where it stopped (press Play). This is saved every half minute too, so a power cut loses little.

![The Playlists page, with a playlist's right-click menu](docs/screenshot-playlists.png)

### Keyboard shortcuts
| Keys | Action |
|---|---|
| `Ctrl+Alt+Up` | play / pause |
| `Ctrl+Alt+Right` / `Ctrl+Alt+Left` | next / previous |
| `Ctrl+Alt+Down` | random pick (from the current filter, weighted towards what you have not heard lately) |
| `Space`, `Ctrl+Right`, `Ctrl+Left` | play/pause, next, previous while the window has focus |
| `Up` / `Down`, `Page Up` / `Page Down`, `Home` / `End` | move through the song list (with `Shift` to select from where you started); `Ctrl+A` selects every song shown, `Ctrl`+click adds or takes away one and `Shift`+click selects a range |
| `Alt+Up` / `Alt+Down` | move the selected songs one place in a playlist you made |
| `Ctrl+1` / `Ctrl+2` | the Songs / the Playlists page; on the Playlists page `Enter` opens a playlist, `F2` renames one of yours and `Del` deletes the highlighted playlist |
| `Alt` + a menu's letter | open that menu: `Alt+F` File, `Alt+P` Playlists, `Alt+L` Library, `Alt+O` Online, `Alt+D` Download, `Alt+Y` Player, `Alt+V` View, `Alt+H` Help (the letters show underlined while `Alt` is held). In an open menu the arrows move (`Right` opens a submenu or the next menu, `Left` goes back), `Enter` chooses, `Esc` closes and a letter jumps to the entry starting with it |

On Windows the four `Ctrl+Alt` combinations are **global**: they work while another program has focus, so you can control the player from a game or a browser. If another program already uses one of them, the app says which in the status bar and the others still work. *Player > Global hotkeys* switches them off (they then only work while the window has focus). On other systems the keys work only while the window has focus.

## Smart playlists
A query is a list of terms separated by spaces; all must match. Quote values containing spaces, and prefix a term with `-` to negate it.

| Term | Meaning |
|---|---|
| `local`, `missing`, `orphan` | has a file, has no file, is in no playlist |
| `artist:x`, `title:x`, bare words | substring match, accents and case ignored |
| `playlist:x`, `owner:x` | in a playlist whose name / owner contains `x` |
| `playlists:>=3`, `plays:0`, `duration:>300` | numeric comparisons (`>`, `>=`, `<`, `<=`, `=`, `a..b`); durations also as `3:30` |
| `played:<7d`, `unplayed:90d`, `added:<30d` | ages with `h`, `d`, `w`, `mo`, `y`; never-played tracks count as infinitely old |
| `has:spotify`, `has:youtube`, `has:file` | which sources the track has |

```bash
musiclib smart-save "Fresh" "local plays:0 added:<30d"
musiclib smart-list
musiclib smart-run "playlists:>=3 missing"
musiclib export-m3u Fresh fresh.m3u
```
`musiclib smart-help` prints the same reference. In the app, *Smart playlists...* has a live preview and examples.

## Discord
`musiclib discord-post <playlist> --dry-run` shows the messages; without `--dry-run` it sends the playlist link and one line per song through a channel webhook (song links are wrapped so Discord does not unfurl dozens of previews, and mentions are disabled). The webhook comes from `--webhook URL` (`--save-webhook` stores it), the `MUSICLIB_DISCORD_WEBHOOK` environment variable, or the app asks once. A saved webhook sits in `library.db` in plain text, so treat that file as private.

## Discord "now playing" (Rich Presence)
Like the foobar2000 Discord plugins, the app can show **Listening to musiclib / title / artist / elapsed time** on your Discord profile. It talks to the Discord desktop app on your computer and posts nothing to any channel.

- **Opt-in and off by default.** Turn it on with *View > Show what I'm playing on Discord*; the choice is remembered.
- **One-time setup** (a free Discord application, about two minutes): open <https://discord.com/developers/applications>, click *New Application* (its name is what friends see after "Listening to"), copy the **Application ID** from *General Information* (it is not a secret) and paste it when the app asks, or set `MUSICLIB_DISCORD_CLIENT_ID`. Optionally upload an image under *Rich Presence > Art Assets* and set `MUSICLIB_DISCORD_IMAGE` to its key.
- **Install the extra:** `pip install "musiclib[presence]"` (or `pip install pypresence`). Discord's *desktop* app must be running, and your Discord *Activity Privacy* settings must allow sharing activity.
- **Album art:** Discord can only show an image from the internet, so the cover is looked up by artist and title (Spotify's public oEmbed for songs with a Spotify link, Apple's iTunes Search otherwise) and its link is passed to Discord. Nothing is uploaded. Turn it off with *View > Show album art on Discord*; try it with `musiclib presence-check --art "Artist - Title"`.
- **What is shared:** the title and artist (and a timer, and the cover link above), never file paths or your own links, and only while playing; paused tracks show "(paused)" without a timer. The activity is cleared when playback stops, when you switch it off and when the app closes.
- **Behaves politely:** it runs on its own thread, so a closed Discord never freezes the player; updates are coalesced to Discord's rate limit (about one per 15 s); and it keeps retrying quietly while Discord is not running. The status bar tells you when the connection state changes.
- **Check your setup without playing anything:** `musiclib presence-check --client-id <id> --save` shows a test activity for 15 seconds.

## Importing from older JSON files
`musiclib import-json` accepts two shapes: `{"Playlist name": {"url": ..., "source": ..., "owner": ..., "songs": [{"artist": ..., "title": ..., "url": ...}]}}` and a list `[{"artist": ..., "title": ..., "filepath": ..., "duration": ...}]` for local files.

## How it works
- `db.py` — schema, migrations and merge logic. Importing the same song from several playlists or sources yields one track.
- `importers.py`, `spotify_scrape.py`, `sync.py` — legacy JSON, Spotify (public page scraper), YouTube (yt-dlp), and diffing a playlist against its live version.
- `files.py`, `tags.py` — folder scanning, tag reading/writing, cover art.
- `dedupe.py`, `fingerprint.py` — fuzzy and audio-based duplicate detection.
- `download.py`, `resolver.py` — yt-dlp downloads, cookie fallback, choosing the right YouTube video.
- `pick.py`, `smart.py`, `player.py` — shuffle, smart playlists, playback (pygame mixer).
- `stats.py`, `history.py`, `share.py`, `export.py` — dashboard, play-history lines and top lists, Discord, `.m3u`.
- `normalize.py` — the artist + title key that makes one track of many spellings, and `Artist - Title` file names.
- `art.py`, `presence.py` — cover lookup online and the Discord "now playing" status.
- `cli.py`, `gui.py` — front ends. The app's window is put together in `gui.py` from its parts in `ui/`, one module per area: `main_area.py` (song list, filters, search), `song_table.py` (the song list itself: a table that draws only the rows on screen), `side_panel.py` (cover, Queue, History, Playlists tabs), `playing.py` (player bar, playback, carrying on after a restart), `playlists.py`, `drag_drop.py`, `downloads.py`, `library_tools.py`, `sharing.py`, `tasks.py` (background work), `desktop.py` and `placement.py` (tray, hotkeys, where the window opens); `playlist_page.py` is the Playlists page.
- `theme.py`, `menus.py` — the app's colours, and its menu bar and menus drawn in them.
- `tray.py`, `hotkeys.py` — tray icon, one window per library, taskbar pinning, and global hotkeys (Windows).

## Notes and limits
- Dedupe is conservative but not perfect (e.g. *Purple Pills*/*Purple Hills*); always review before `--apply`.
- The Spotify importer reads the public web page, not the official API, so it can break when Spotify changes the page. No Spotify or YouTube login is needed, and creating playlists on those services is not supported.
- Upgrading from an older `library.db`: new columns are added automatically on first start. Keep a copy of the file if it matters to you.
- While the app or a command runs, `library.db-wal` and `library.db-shm` sit next to the database (SQLite's write-ahead log); they go away when it closes. Copy `library.db` for a backup when musiclib is closed, and keep the database on a local disk rather than a network share.
- The built-in player cannot play m4a/wma/aac; those open in your system player.
- Global hotkeys take `Ctrl+Alt`+arrows away from other programs while musiclib runs (editors use them for multi-cursor editing, some graphics drivers for screen rotation); switch them off under *Player* if that bothers you.

## Legal
musiclib is a tool for organising a library you are entitled to use. Only download content you have the right to download, and respect the terms of service of YouTube, Spotify and any other service you point it at. The authors are not responsible for how it is used.

## Development
```bash
pip install -e ".[dev,art]"
ruff check .
python -m pytest        # silent: the player tests use SDL's dummy audio driver
```
See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md). Licensed under the [MIT License](LICENSE).
