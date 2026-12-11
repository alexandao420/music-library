# Changelog

## 0.9.3 - 2026-12-11
- The song list shows every song, however big the library: it used to stop at the first 3,000. It now draws only
  the rows on screen, so its length costs nothing: on a library of 41,700 songs, showing all of them takes about a
  quarter of a second (it was two thirds of a second for 3,000), a key in Search 0.03-0.07 s, a click on a column
  heading about 0.1 s (it no longer reads the library again just to sort) and scrolling 0.02 s. The app opens in
  about half the time. The search text of every song is made while the app is idle, so the first key typed is as
  quick as the rest.
- In the song list, `Shift` with the arrows, `Page Up/Down` and `Home/End` selects from where you started, and
  `Ctrl+A` selects every song shown. Working on a selection of thousands of songs (all of them, say) no longer
  stalls: getting the selected songs used to slow down with every song selected.

## 0.9.2 - 2026-12-11
- Playlists imported from Spotify or YouTube can be deleted like your own: *Del* or right-click > *Delete...* on the
  Playlists page, right-click > *Delete...* in the Playlists tab, or *Playlists > Delete this playlist...*. Their
  songs stay in the library, and importing one again brings it back. `musiclib playlist-delete` takes them too.
- Songs' files can be deleted from the app: right-click songs > *Delete file from computer...* (or *Library >
  Delete selected songs' files...*). The files go to the Recycle Bin (the Trash on macOS and Linux), never deleted
  outright; a song that is playing stops first, since Windows can't move a file that is open. The songs stay in the
  library and in their playlists, as missing, so *Download missing* can get them again. Deleting a playlist offers
  the same for the files of its songs that are in no other playlist (`playlist-delete --files` on the command line).

## 0.9.1 - 2026-12-10
- A song whose file you delete or move away outside musiclib becomes missing again on its own: the app looks at
  start, when you come back to its window (after deleting files in Explorer, say) and when a song can't be played
  for want of its file. Before, it kept saying *Local: yes*, the Missing filter left it out and no download would
  get it again. Downloads, in the app and with `musiclib download`, also count such a song as missing. A song on a
  drive that is not connected (an unplugged external disk) keeps its file, and *Forget deleted files (prune)* now
  leaves those alone too instead of forgetting them all.
- *Retry failed downloads* shows the list first: each song with its playlists and why it failed in plain words
  (YouTube refused it, age-restricted, no good match...). The songs of the playlist shown start selected, so a
  retry no longer quietly goes after other playlists' old failures. Entries for songs that have a file now leave
  the list. `musiclib retry-failed` drops those too.

## 0.9.0 - 2026-12-10
- Search ignores accents and word order: "legiao tempo" finds *Legião Urbana - Tempo Perdido*. The song search, the
  Playlists page's filter and the Playlists tab's filter now match the same way (every word, anywhere in the song,
  its playlists and their owners), as smart playlists and the commands already did.
- The song search runs once you stop typing (or at `Enter`) and reuses the songs it read and sorted before, instead
  of reading and sorting the whole library on every key: with 41,000 songs each key took 0.4 to 1.1 s; now the
  search runs once per pause and takes 0.1 to 0.3 s.
- The app carries on where you left off: the window's size and place (and whether it was maximized), Shuffle,
  Repeat, the chosen playlist and owner, the queue, up next and the song that was playing, cued at the spot it
  had reached: press Play to go on. It is saved every half minute as well as on close, so a power cut loses
  little. A window saved on a monitor that is no longer there opens on the main screen.
- Your own playlists are "(yours)" in the Owner box, in the dashboard's owners and in `playlists` (`[yours]`),
  instead of "(unknown)" next to old imports without an owner and `[manual]`.
- *Online > Open song / playlist in Spotify / YouTube*: the menu said Spotify but opens a YouTube link when that is
  what the song or playlist has.
- `gui.py` (2,700 lines in one class) is split by area of the window into `musiclib/ui/`, and the tests now start
  the real app: searching, owners, carrying on after a restart.

## 0.8.3 - 2026-12-09
- New commands for playlists you make: `playlist-rename`, `playlist-add` and `playlist-remove`. Songs are written
  `"Artist - Title"` (accents and case ignored) or chosen with `--from QUERY`; a song that is not in the library is
  named and the command exits with 1.
- The Playlists page counts a listen as soon as it is saved (*Plays*, *Last played*), not at the next refresh.
- The *Player* menu and the song list's right-click menu show their keys in the menus' key column, like *View*;
  the right-click menu of a playlist you made gains *Move up / down one place* (`Alt+Up` / `Alt+Down`).
- The line under the song list calls your own playlists "yours" instead of "owner: unknown".
- CI runs the window tests (menus, Playlists page) on Linux too, under a virtual display, and fails there if they
  cannot open a window instead of skipping them.
- New screenshots, and one of the Playlists page; the README lists every module and command.

## 0.8.2 - 2026-12-09
- Importing a Spotify or YouTube playlist (or the old tools' JSON) with the name of one of your own playlists
  merged it into yours: your playlist became read-only, with the other playlist's songs and owner added. The
  import now gets its own "name (1)", as two online playlists with the same name already did, and the same
  goes for a smart playlist's name.
- A name is now either a playlist or a smart playlist, never both: creating, renaming or importing a playlist
  and `smart-save` refuse a name the other kind has (the app's smart playlist editor already did). In a library
  that already has both, *Export .m3u* and *Post to Discord* now act on the one you chose (the ★ entry in the
  Playlist box or the Smart row on the Playlists page) instead of always the plain playlist.
- The Playlists page no longer re-runs every smart playlist's query for each key typed in its filter, each sort
  or *Show* click (about 270 ms a key with 9,400 songs and five smart playlists, now a few ms); a refresh reads
  the library once for all of them.

## 0.8.1 - 2026-12-09
- A folder scan links every file whose name matches a song exactly before it matches the rest loosely, and goes
  through the files in name order. On Linux and macOS a near miss ("One More Tyme") listed before the right file
  could take its song, leaving the right file as an extra local-only song; Windows lists folders by name, which
  hid it there.

## 0.8.0 - 2026-12-09
- **Playlists page**: every playlist in one table in the main area, instead of only the narrow list in the side
  panel. A *Songs | Playlists* switch at the top left (or `Ctrl+1` / `Ctrl+2`, or *View*) changes page. Each
  playlist shows its songs, how many have no file yet, its length, how often its songs were played and when one
  last was, its source and its owner; click a heading to sort, *Show All / Mine / Imported / Smart* and a filter
  narrow it down, and smart playlists are listed too. Double-click or `Enter` opens a playlist in the song list;
  the right-click menu plays it, queues it, downloads what is missing, exports it, posts it to Discord, renames or
  deletes it (`F2`, `Del`) or updates it from Spotify/YouTube, and several highlighted ones download at once. The
  app opens on the page you used last; the side tab stays as the quick list to drop songs on.
- Menus show an entry's key at the right (*View > Playlists* `Ctrl+2`).

## 0.7.0 - 2026-12-09
- The top of the window now follows the theme: on Windows 11 the title bar takes the theme's colours (Windows 10: dark or
  light), and the menu bar, which Windows always drew white, is now a flat bar of menus in the same colour. Alt + a
  menu's letter still opens it (Player is Alt+Y); the letters show underlined while Alt is held. Pop-up windows such as
  song details get the coloured title bar too, and switching theme recolours all of them at once.
- The drop-down and right-click menus are drawn by the app in the theme's colours too, with a thin border instead of
  the white bevelled frame Windows put around them. With one menu open, pointing at another menu name opens that one
  and a click anywhere else closes it. Keys inside a menu: the arrows move (Right opens a submenu, or the next menu of
  the bar), Enter or Space chooses, Left and Esc go back, and a letter jumps to the next entry starting with it.
- Windows: the app can be pinned to the taskbar. Since 0.6.1 its own taskbar identity kept Windows from offering
  *Pin to taskbar*; the window now also tells Windows how to start musiclib again (`musiclib/launch.py`, which works
  from any folder, installed or not, and reopens the same library), with its name and icon.
- Starting musiclib while it is already open on the same library (a pin, a shortcut, `musiclib-gui`) brings the open
  window back, from the tray too, instead of a second copy with its own tray icon and player (Windows).
- The library is found the same way from any folder, by the app and the commands: `--db` / `MUSICLIB_DB`, else
  `library.db` in the current folder if there is one, else the one in the project folder (`%APPDATA%\musiclib` or
  `~/.local/share/musiclib` when installed without it). Before, starting from another folder made a new, empty
  library there. `failed_downloads.json` now sits next to the library; `musiclib-gui` takes `--db` too.
- Fix: scanning a big folder no longer freezes the app for a few seconds when a song reaches its play count, and that
  listen is no longer lost. The scan now saves every 200 files (or half a second) instead of once at the end, the
  database uses SQLite's write-ahead log, and a listen the busy database refuses is kept and saved a moment later.
- Fix: a scan could link a song to the wrong file. When a folder held both `Daft Punk - One More Time.mp3` and a near-miss
  such as `Daft Punk - One More Tyme.mp3`, the second file took the link from the exact match; now an exact match is final.
- Fix: merged duplicates came back. After `dedupe --apply` or relink, importing the playlist again, `update-playlist` and
  `retry-failed` recreated the song under its old spelling; merged spellings are now remembered (new `track_aliases`
  table, added to existing databases automatically), and `update-playlist` no longer lists such a song as new + gone.
- Fix: a YouTube link that cannot be read (private, deleted, mistyped) now says why instead of failing with
  `'NoneType' object has no attribute 'get'`, a single-video link is refused instead of becoming an empty playlist, and
  two different YouTube playlists with the same title are kept apart ("Mix", "Mix (1)") as Spotify ones already were.
- Fix: `musiclib download <dest>` with no or one `--playlist` now also stops above 500 songs until you add `--yes`.
- Fix: double-clicking the tray icon opened the window and closed it again at once (each half of the double click
  toggled it); a double click now toggles it once, like a single click.
- Fix: fingerprinting from the app (Windows) no longer opens a console window for every file `fpcalc` reads.

## 0.6.1 - 2026-12-08
- **App icon and tray** (Windows): the window, dialogs and taskbar now show the musiclib icon (two beamed notes) instead of
  the Python feather, and the app puts an icon in the notification area. The **close button hides the window to the tray**
  and the music keeps playing; left-click the tray icon to show or hide the window, right-click for *Play / pause*, *Next*,
  *Previous*, *Random pick* and *Quit* (the tooltip shows the song). *View > Close button hides the window to the tray* turns
  that off, and *File > Quit* always quits. The icon is drawn by `tools/make_icon.py`.

## 0.6.0 - 2026-12-05
- **Play history**: every listen is now logged with its date and time (new `plays` table; existing databases are upgraded
  automatically and each song's last known listen becomes its first entry). The app has a **History** tab next to Queue and
  Playlists, newest first: double-click plays a song again, right-click gives *Play next*, *Add to queue* and *Show in the
  song list*, and *Clear history...* empties the log without touching the play counts. Command line:
  `musiclib history [-n N] [--days N]`, `musiclib history --days 30 --top` for the most played songs of a period, and
  `musiclib history --clear --yes`. Merging duplicate songs moves their history to the song that is kept.
- Playlist order: every playlist now remembers the order of its songs (existing databases are upgraded automatically; imported
  playlists keep the order of the online playlist). A **#** column shows it and opening a playlist sorts by it; playing,
  `export-m3u`, link lists and Discord posts follow it. "Save queue as playlist" keeps the queue's order.
- Drag and drop: drag songs onto the Queue list (at the place you drop them) or onto a playlist in the new **Playlists** tab;
  in a playlist you made, sorted by #, drag songs to a new place, or use `Alt+Up` / `Alt+Down` and the right-click
  *Move to top / bottom*. Queue entries can be dragged into a new order. Imported playlists stay read-only.
- `musiclib import-spotify-profile <open.spotify.com/user/...>` imports every public playlist listed on a profile (a logged-out
  profile page shows only about ten of them; the command says how many were not shown). One failing playlist does not stop the rest.
- App: **File > Import Spotify profile URL...** imports every playlist a profile page lists (with progress bar and Cancel).
- App: *Download > Download missing...* now opens a list where you choose which songs to download (songs highlighted in the main
  list start selected, otherwise all do; *Select all* / *Select none*).
- Fix: creating a playlist no longer switches to the (empty) new playlist, which hid every song. The song list stays as it
  was, the Playlists tab comes forward with the new playlist highlighted, and **Add selected songs** puts the songs you
  selected in the main list into it (dragging and right-click > Add to playlist still work).
- The Playlists tab lists every playlist (yours first, imported ones in grey) with a filter box. Right-click a playlist:
  *Open playlist*, *Download playlist...*, and for your own *Rename* / *Delete*. Right-click songs: *Download song(s)*.
- Playlists with more than ~30 songs imported incomplete (e.g. 30 of 33) on computers without the `playwright` package, because
  Spotify's plain page lists only the first ~30 and the rest is read with a hidden Edge window. `playwright` is now a normal
  dependency, and the app's import message says how many songs came in and how to fix a short import.
- `Instalar.bat`: one double-click setup for Windows (Python and ffmpeg through winget when missing, the dependencies, optional
  desktop shortcut). `MusicLibrary.bat` now tells you to run it when the dependencies are missing, and starts the app without
  keeping a console window open.
- Mass download: highlight several playlists in the Playlists tab (Ctrl/Shift) and right-click > *Download N playlists*.
  The chooser lists every missing song with the playlist it goes to; each playlist gets its **own folder** under the
  destination (a song in two of them is downloaded once, into the first) and an `<playlist>.m3u` in that folder.
  Command line: `musiclib download <dest> --playlist A --playlist B` (or `--folders` for one playlist).
- Size guard: more than 500 songs in one go asks again with the total, an estimate of the disk space, and defaults to No
  (command line: add `--yes`).
- Two different Spotify playlists with the same name are no longer merged on import; the second becomes "name (1)".
- The preview caption is always three lines tall, so the tabs below it no longer jump when you select another song.

## 0.5.0 - 2026-12-05
- Global hotkeys on Windows: `Ctrl+Alt+Up` play/pause, `Ctrl+Alt+Right` next, `Ctrl+Alt+Left` previous, `Ctrl+Alt+Down`
  random pick, working while another window has focus. Combinations another program owns are reported and skipped;
  *Player > Global hotkeys* turns them off, and the same keys then work while the window has focus.
- Progress bar in the status bar for scans, downloads, retries, fingerprinting and tag writing: `done/total`, an estimate of
  the time left, and a Cancel button (downloads already running finish, the rest never start, cancelled tracks are not
  logged as failures). Imports show a moving bar.

## 0.4.0 - 2026-12-05
- Cover preview: the side panel shows the embedded cover of the selected song (click it to enlarge); with nothing
  selected it shows the playing one.
- Queue: *Play next* / *Add to queue* (right-click a song, or the Player menu) line up songs from any playlist; they play
  before the current list, which then carries on. The Queue tab reorders, removes and can save the queue as a playlist.
- Your own playlists: create one (empty or from the selected songs), add/remove songs from the right-click menu or the new
  Playlists menu, rename, delete, or save the shown list / the queue as a playlist. CLI: `playlist-new [--from QUERY]`,
  `playlist-delete`. Playlists imported from Spotify/YouTube stay read-only because they mirror the online version.
- Discord: the card can show the album cover. Discord needs a public image link, so the cover is looked up by artist and
  title (Spotify's public oEmbed for tracks with a Spotify link, Apple's iTunes Search otherwise). View > *Show album art
  on Discord* turns it off. `presence-check --art "Artist - Title"` tests it.
- Choose the audio output: *Player > Audio output* lists the sound devices (refreshed each time the menu opens),
  switches without interrupting the track, remembers the choice, and falls back to the system default when a saved
  device is gone. On Windows a device WASAPI refuses by name is retried through DirectSound.
- Fix: downloaded files named `Title [youtube-id].mp3` or `Artist (Symbol) Title [id].mp3` were added as separate,
  artist-less tracks instead of being linked to the library track. `scan` now strips the video id and a repeated
  `Artist - ` prefix, and files without an artist are matched against all tracks that still lack a file (with the same
  Part/Live/remix and length guards as `dedupe`).
- New `musiclib relink` (preview; `--apply` to merge) and *Library > Relink loose files...* repair entries that were
  already added that way.

## 0.3.0
- Discord Rich Presence ("Listening to ..." with title, artist and a progress timer), like the foobar2000 Discord
  plugins: off by default, toggled in View, throttled, cleared on stop/exit. `presence-check` tests the setup.
  Optional extra: `pip install "musiclib[presence]"`.
- Downloads: the cookie fallback now also recovers from HTTP 403 (rejected cookies) and from "could not copy cookie
  database", and tries "no cookies" right after the requested browser, before Firefox/`cookies.txt`.
- Spotify import: understand Spotify's current page layout (`itemV3`). The old parser found no tracks and the importer
  silently fell back to a headless browser; now it is fast again and also reads track lengths.

## 0.2.0
- Built-in player (queue, seek, volume, shuffle, repeat, cover art, play counts) in the desktop app.
- Smart shuffle weighted towards unheard tracks with a repeat cooldown; "Surprise me" / `random --forgotten`.
- Downloads: YouTube match chosen by title, length and channel instead of the first hit; artist/title tags and
  square cover art embedded; automatic cookie fallback; `retry-failed`.
- `tag` command to fill empty artist/title tags of local files.
- Duration-aware duplicate detection; Chromaprint fingerprints (`fingerprint`, `dedupe --audio`).
- Stats dashboard (HTML) and `stats --full`.
- Smart playlists (saved queries) in CLI and app.
- Discord webhook posting of playlists.
- Dark/light theme, sortable columns.
- Packaging: `pyproject.toml`, console scripts, CI.
- Existing databases are migrated automatically (new columns are added in place).

## 0.1.0
- Initial single-database library: legacy JSON, Spotify and YouTube import, folder scan, fuzzy dedupe,
  yt-dlp downloads, random pick, `.m3u` export, playlist update/diff, Tkinter app.
