
"""Tkinter front end for the music library (pygame for playback; Pillow optional for cover art).

App puts the window together from its parts in musiclib/ui/, one module per area of the window."""
import argparse
import os
import queue
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import catalog_page, log, menus, playlist_page, smart, theme, tray, visualizer_page
from . import player as audio
from .db import Library, beside, default_path
from .services import AppState, EventBus
from .ui import placement
from .ui.common import COVER, FAILED_LOG, PREVIEW, SESSION_EVERY
from .ui.desktop import Desktop
from .ui.side_panel import SidePanel
from .ui.drag_drop import DragDrop
from .ui.main_area import MainArea
from .ui.playlists import Playlists
from .ui.playing import Playing
from .ui.sharing import Sharing
from .ui.tasks import Tasks
from .ui.library_tools import LibraryTools
from .ui.downloads import Downloads
from .ui import table_copy
from .ui.song_table import SongTable


class App(Desktop, SidePanel, DragDrop, MainArea, Playlists, Playing, Sharing, Tasks, LibraryTools, Downloads, tk.Tk):
    """The desktop app's window. Its parts live in musiclib/ui/, one module per area; what stays here builds the
    window, its menus and keys, and closes it."""

    def __init__(self, db_path=None):
        log.setup_logging()
        tray.set_app_id()
        super().__init__()
        self.withdraw()  # shown once built, with its title bar already in the theme's colours
        self.title("Music Library")
        self._set_icon()
        self.minsize(1000, 640)
        self.db_path = db_path = db_path or default_path()
        self.failed_log = beside(db_path, FAILED_LOG)  # with the library, not wherever the app was started
        self.lib = Library(db_path)
        # the size and place of last time, kept on a screen that is still there
        self._window_geometry = placement.fit_geometry(
            self.lib.get_setting("window"), lambda x, y: placement.work_area_at(self, x, y)) or "1280x780"
        self._window_zoomed = self.lib.get_setting("window_zoomed") == "1"
        self.geometry(self._window_geometry)
        self._session_saved = {}     # what _save_session last wrote, so an unchanged value is not written again
        self._files_checking, self._files_checked_at, self._files_again = False, 0.0, False  # see _check_files_soon
        self._session_due = time.monotonic() + SESSION_EVERY
        self.q = queue.Queue()
        self.busy = False
        self.theme_name = self.lib.get_setting("theme", "dark")
        self.events = EventBus()
        self.app_state = AppState(theme_name=self.theme_name)
        try:
            self.font_size = int(self.lib.get_setting("font_size", str(theme.DEFAULT_FONT_SIZE)))
        except ValueError:
            self.font_size = theme.DEFAULT_FONT_SIZE
        self.font_size_var = tk.IntVar(value=self.font_size)
        self.p = theme.apply(self, self.theme_name, font_size=self.font_size)
        self._shown = []             # the songs the list has, all of them, in its order
        self._playing_iid = None
        self._dragging = False
        self._sort = ("artist", False)
        self._cover_img = None
        self._unsaved_plays = []     # (track id, time) of listens the database was too busy to take yet
        self._base = None            # ((playlist, owner, show), rows read, sort, those rows sorted): searched
        self._stats = None           # the library's counts for the status line, read with those rows
        self._hay = {}               # track id -> (artist, title, folded text the search looks in)
        self._warm_after = None      # the next batch of search texts made while idle (_warm_search)
        self._pl_fold = {}           # playlist -> its folded "name owner", for the searches and filters
        self._searched = ""          # the search text the song list shows
        self._search_after = None
        self._plays_retry_at = 0.0
        self.player = audio.Player(on_change=self._player_changed, on_play_counted=self._play_counted,
                                   on_unplayable=self._unplayable, on_queue=self._refresh_queue)
        try:
            self.player.volume = float(self.lib.get_setting("volume", "0.8"))
        except ValueError:
            pass
        self.player.device = self.lib.get_setting("audio_device") or None
        self.device_var = tk.StringVar(value=self.player.device or "")
        self._build()
        self._init_presence()
        self._init_hotkeys()
        self._init_playback_prefs()
        self._init_tray()
        self._build_menu()
        menus.fix_combobox_popdowns(self)
        self._bind_keys()
        self.owner.set(self.lib.get_setting("owner") or "(all)")  # the list chosen last time (if it still exists)
        self.playlist.set(self.lib.get_setting("playlist") or "(all)")
        self.refresh_playlists()
        self.refresh()
        self._show_view(save=False, fill=False)  # the page used last time
        self._restore_session()
        self._update_preview()
        self.protocol("WM_DELETE_WINDOW", self._on_window_close)
        self.bind("<Control-q>", lambda _e: self._close())
        self.bind("<Control-Q>", lambda _e: self._close())
        self.bind("<Configure>", self._window_changed, add="+")
        self.bind("<FocusIn>", self._check_files_soon, add="+")  # back from Explorer: were files deleted?
        self.after(1500, self._check_files_soon)
        theme.title_bar(self, self.p)
        tray.enable_pinning(self, self.db_path)  # before the taskbar button exists, which reads it
        self.deiconify()
        if self._window_zoomed:
            try:
                self.state("zoomed")
            except tk.TclError:  # not every window manager has it
                pass
        self.after(100, self._pump)
        self.after(250, self._tick)

    # ---- UI ---------------------------------------------------------------
    def _build(self):
        # bottom first so it keeps its space when the window shrinks
        self._build_player_bar()
        self.status = tk.StringVar()
        statusbar = ttk.Frame(self, style="Status.TFrame")
        statusbar.pack(side="bottom", fill="x")
        ttk.Label(statusbar, textvariable=self.status, style="Status.TLabel", anchor="w").pack(
            side="left", fill="x", expand=True)
        self._bg_fix_btn = ttk.Button(
            statusbar, text="Show Tag Fixer", style="Side.TButton", command=self._show_bg_fix_dialog
        )
        self._bg_autofill_btn = ttk.Button(
            statusbar, text="Show Auto-fill", style="Side.TButton", command=self._show_bg_autofill_dialog
        )
        # progress of the running background task; only packed while one is running
        self.progress_box = ttk.Frame(statusbar, style="Status.TFrame")
        self.progress_text = tk.StringVar()
        ttk.Label(self.progress_box, textvariable=self.progress_text, style="Status.TLabel").pack(side="left", padx=(0, 6))
        self.progress = ttk.Progressbar(self.progress_box, length=180, mode="determinate")
        self.progress.pack(side="left", padx=(0, 8))
        self.pause_btn = ttk.Button(self.progress_box, text="Pause", style="Side.TButton", width=8,
                                    command=self._toggle_pause_job)
        self.pause_btn.pack(side="left", padx=(0, 4), pady=1)
        self.cancel_btn = ttk.Button(self.progress_box, text="Cancel", style="Side.TButton", width=8,
                                     command=self._cancel_job)
        self.cancel_btn.pack(side="left", padx=(0, 6), pady=1)
        self._job = None
        self.detail = tk.StringVar()
        ttk.Label(self, textvariable=self.detail, style="Dim.TLabel", anchor="w", wraplength=1100,
                  padding=(10, 4)).pack(side="bottom", fill="x")

        self._top_row = row = ttk.Frame(self, padding=(10, 10, 10, 4))
        row.pack(side="top", fill="x")
        # Songs | Playlists: which page fills the main area; each brings its own bar of filters
        saved_view = self.lib.get_setting("view")
        self.view = tk.StringVar(value=saved_view if saved_view in ("songs", "playlists", "artists", "albums", "visualizer") else "songs")
        switch = ttk.Frame(row)
        switch.pack(side="left", padx=(0, 14))
        for text, val in (("Songs", "songs"), ("Playlists", "playlists"), ("Artists", "artists"), ("Albums", "albums"), ("Visualizer", "visualizer")):
            ttk.Radiobutton(switch, text=text, value=val, variable=self.view, style="Seg.TRadiobutton",
                            takefocus=False, command=self._show_view).pack(side="left")
        ttk.Button(switch, text="Search...", style="Side.TButton", takefocus=False,
                   command=self.open_search_dialog).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Quit", style="Side.TButton", takefocus=False,
                   command=self._close).pack(side="right", padx=(10, 0))
        self._songs_bar = top = ttk.Frame(row)
        ttk.Label(top, text="Playlist", style="Dim.TLabel").pack(side="left")
        self.playlist = tk.StringVar(value="(all)")
        self.pl_box = ttk.Combobox(top, textvariable=self.playlist, state="readonly", width=34)
        self.pl_box.pack(side="left", padx=(4, 10))
        self.pl_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(top, text="Owner", style="Dim.TLabel").pack(side="left")
        self.owner = tk.StringVar(value="(all)")
        self.owner_box = ttk.Combobox(top, textvariable=self.owner, state="readonly", width=24)
        self.owner_box.pack(side="left", padx=(4, 10))
        self.owner_box.bind("<<ComboboxSelected>>", lambda e: self._owner_changed())
        self.show = tk.StringVar(value="all")
        for text, val in (("All", "all"), ("Local", "local"), ("Missing", "missing")):
            ttk.Radiobutton(top, text=text, value=val, variable=self.show, command=self.refresh).pack(side="left", padx=3)
        ttk.Label(top, text="Match", style="Dim.TLabel").pack(side="left", padx=(8, 4))
        self.match_filter = tk.StringVar(value="Both")
        self.match_box = ttk.Combobox(
            top,
            textvariable=self.match_filter,
            values=("Both", "Matched", "Unmatched", "Not checked"),
            state="readonly",
            width=11,
        )
        self.match_box.pack(side="left", padx=(0, 8))
        self.match_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.search = tk.StringVar()
        self.search_entry = ttk.Entry(top, textvariable=self.search, width=30)
        self.search_entry.pack(side="right")
        self.search_entry.bind("<KeyRelease>", self._search_soon)
        self.search_entry.bind("<Return>", lambda ev: self._search_now())
        ttk.Label(top, text="Search", style="Dim.TLabel").pack(side="right", padx=(0, 6))

        body = ttk.Frame(self)
        body.pack(side="top", fill="both", expand=True, padx=10, pady=(4, 6))
        side = ttk.Frame(body, padding=(10, 0, 0, 0))
        side.pack(side="right", fill="y")
        main = ttk.Frame(body)
        main.pack(side="left", fill="both", expand=True)
        self._songs_view = center = ttk.Frame(main)
        self._build_preview(side)
        self.nb = notebook = ttk.Notebook(side)
        notebook.pack(side="top", fill="both", expand=True, pady=(8, 0))
        queue_tab = ttk.Frame(notebook, padding=(8, 6))
        playlists_tab = ttk.Frame(notebook, padding=(8, 6))
        history_tab = ttk.Frame(notebook, padding=(8, 6))
        actions_page = ttk.Frame(notebook)
        notebook.add(queue_tab, text="Queue")
        notebook.add(playlists_tab, text="Playlists")
        notebook.add(history_tab, text="History")
        notebook.add(actions_page, text="Actions")
        actions = self._scrolled(actions_page)
        self._build_queue_tab(queue_tab)
        self._build_playlists_tab(playlists_tab)
        self._build_history_tab(history_tab)

        cols = ("order", "artist", "title", "plays", "local", "sources", "playlist", "owner")
        self.tree = SongTable(center, columns=cols, show="headings")  # every song, drawing only those on screen
        widths = (("order", 46, "e"), ("artist", 200, "w"), ("title", 280, "w"), ("plays", 62, "e"), ("local", 60, "center"),
                  ("sources", 76, "center"), ("playlist", 200, "w"), ("owner", 140, "w"))
        for c, w, anchor in widths:
            self.tree.heading(c, text="#" if c == "order" else c.capitalize(), command=lambda c=c: self._sort_by(c))
            self.tree.column(c, width=w, anchor=anchor)
        sb = ttk.Scrollbar(center, command=self.tree.yview)
        self.tree.set_scroll_command(sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.play_selected())
        self.tree.bind("<Return>", lambda e: self.play_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree.bind("<Button-3>", self._tree_menu)
        table_copy.enable_table_copy(self.tree, status_var=self.status)
        self._tree_tags()
        self.pl_page = playlist_page.PlaylistsPage(self, row, main)
        self.artists_page = catalog_page.CatalogPage(self, row, main, mode="artists")
        self.albums_page = catalog_page.CatalogPage(self, row, main, mode="albums")
        self.visualizer_page = visualizer_page.VisualizerPage(self, row, main)

        def section(text):
            ttk.Label(actions, text=text.upper(), style="Section.TLabel").pack(anchor="w", pady=(8, 2))

        def button(*items, accent=False):
            """One full-width button, or several side by side."""
            row = ttk.Frame(actions)
            row.pack(fill="x", pady=1)
            for i, (text, cmd) in enumerate(items):
                ttk.Button(row, text=text, command=cmd, style="Accent.TButton" if accent else "Side.TButton"
                           ).pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 3, 0))

        section("Listen")
        button(("Random pick", self.random_pick), accent=True)
        button(("Surprise me (forgotten playlist)", self.surprise))
        button(("Play selected", self.play_selected), ("Play all shown", self.play_all))
        section("Share")
        button(("Open in Spotify / YouTube", self.open_song_online), ("Copy link(s)", self.copy_links))
        button(("Post playlist to Discord...", self.discord))
        section("Playlists")
        button(("New playlist...", self.new_playlist), ("Add to playlist ▾", self._popup_add_menu))
        button(("Update playlist...", self.update_playlist), ("Smart playlists...", self.smart_manager))
        section("Files")
        button(("Download missing", self.download), ("Retry failed", self.retry_failed))
        button(("Edit tags & cover...", self.edit_tags), ("Stats dashboard", self.show_stats))
        self._init_drag()

    def _build_menu(self):
        """The menus, in a bar of the theme's colours under the title bar. A native menu bar can't take colours on
        Windows (it stayed white over the dark theme), so these are flat menu buttons with the app's own menus
        (menus.py). As in a native bar, Alt + a letter opens a menu and the letters show underlined while Alt is
        held."""
        bar = ttk.Frame(self, style="Menubar.TFrame", padding=(4, 0))
        bar.pack(side="top", fill="x", before=self._top_row)
        ttk.Frame(self, style="Rule.TFrame", height=1).pack(side="top", fill="x", before=self._top_row)
        self.menubar = menus.MenuBar()
        self._menu_keys = {}  # letter -> (menu button, index of the letter in its label)

        def menu(label, key=None):
            key = (key or label[0]).lower()
            btn = ttk.Menubutton(bar, text=label, style="Menubar.TMenubutton", takefocus=False)
            btn.pack(side="left")
            m = self._new_menu()
            self.menubar.add(btn, m)
            self._menu_keys[key] = (btn, label.lower().index(key))
            return m

        m = menu("File")
        m.add_command(label="Import Spotify URL...", command=lambda: self.import_url("spotify"))
        m.add_command(label="Import YouTube URL...", command=lambda: self.import_url("youtube"))
        m.add_command(label="Import Spotify profile URL...", command=self.import_profile)
        m.add_command(label="Import old JSON...", command=self.import_json)
        m.add_separator()
        m.add_command(label="Scan folder...", command=self.scan)
        m.add_command(label="Export .m3u...", command=self.export_m3u)
        m.add_command(label="Export .m3u8 (relative paths)...", command=self.export_m3u8)
        m.add_separator()
        m.add_command(label="Quit", accelerator="Ctrl+Q", command=self._close)
        m = menu("Playlists")
        m.add_command(label="New playlist...", command=self.new_playlist)
        self.add_menu = self._new_menu(postcommand=self._fill_add_menu)
        m.add_cascade(label="Add selected songs to", menu=self.add_menu)
        m.add_command(label="Remove selected songs from this playlist", command=self.remove_from_playlist)
        m.add_separator()
        m.add_command(label="Rename this playlist...", command=self.rename_playlist)
        m.add_command(label="Delete this playlist...", command=self.delete_playlist)
        m.add_command(label="Download the playlists highlighted in the Playlists tab...",
                      command=lambda: self.download_playlists(self._pl_tab_selected_all()))
        m.add_separator()
        m.add_command(label="Save the shown list as a playlist...", command=self.save_shown_as_playlist)
        m.add_command(label="Save the queue as a playlist...", command=self.save_queue_as_playlist)
        m = menu("Library")
        # 1. Search & diagnostics
        m.add_command(label="Search library...", accelerator="Ctrl+F", command=self.open_search_dialog)
        m.add_command(label="Match & effectiveness report...", command=self.open_match_report)
        m.add_command(label="Scan performance (HDD / SSD)...", command=self.scan_performance)
        m.add_separator()
        # 2. Backup, linking & file integrity
        m.add_command(label="Backup database now...", command=self.backup_db)
        m.add_command(label="Relink loose files to library tracks...", command=self.relink)
        m.add_command(label="Find invalid / corrupt files...", command=self.find_invalid_files)
        m.add_command(label="Forget deleted files (prune)", command=self.prune)
        m.add_separator()
        # 3. Tags, covers & metadata
        m.add_command(label="Auto-fill tags & covers from internet...", command=self.autofill_tags)
        m.add_command(label="Fix wrong tags & filenames...", command=self.fix_tags_and_names)
        m.add_command(label="Edit tags & cover...", accelerator="Ctrl+E", command=self.edit_tags)
        m.add_command(label="Write artist/title tags to files...", command=self.tag_files)
        m.add_command(label="Sync album/year/genre from files...", command=self.sync_tags_from_files)
        m.add_separator()
        # 4. Physical folder organization
        m.add_command(label="Organize files into folders...", command=self.organize_files)
        m.add_separator()
        # 5. Duplicates & cleanup
        m.add_command(label="Fingerprint local files", command=self.fingerprint_files)
        m.add_command(label="Find duplicates (by audio fingerprint)", command=self.dedupe_audio)
        m.add_command(label="Find duplicates (by name)", command=self.dedupe)
        m.add_command(label="Find songs with same cover art...", command=self.find_same_cover)
        m.add_command(label="Clean empty / cover-only folders...", command=self.clean_empty_folders)
        m.add_separator()
        # 6. Destructive actions
        m.add_command(label="Delete selected songs' files...", command=self.delete_song_files)
        m.add_command(label="Remove selected songs from library...", command=self.remove_from_library)
        m = menu("Online")
        m.add_command(label="Open song in Spotify / YouTube", command=self.open_song_online)
        m.add_command(label="Open playlist in Spotify / YouTube", command=self.open_playlist_online)
        m.add_command(label="Copy song link(s)", command=self.copy_links)
        m.add_command(label="Copy playlist link", command=self.copy_playlist_link)
        m.add_separator()
        m.add_command(label="Update playlist from Spotify/YouTube...", command=self.update_playlist)
        m.add_command(label="Post playlist to Discord...", command=self.discord)
        m = menu("Download")
        m.add_command(label="Download missing...", command=self.download)
        m.add_command(label="Retry failed downloads...", command=self.retry_failed)
        m = menu("Player", "y")  # P is Playlists
        m.add_command(label="Play / pause", accelerator="Space", command=self.toggle_play)
        m.add_command(label="Next", accelerator="Ctrl+Right", command=self.player.next)
        m.add_command(label="Previous", accelerator="Ctrl+Left", command=self.player.previous)
        m.add_separator()
        m.add_checkbutton(label="Normalize volume (ReplayGain)", variable=self.normalize_var,
                          command=self._toggle_normalize)
        m.add_checkbutton(label="Smart shuffle (prefer same genre / decade)", variable=self.smart_shuffle_var,
                          command=self._toggle_smart_shuffle)
        m.add_separator()
        m.add_checkbutton(label="Global hotkeys: Ctrl+Alt + Up play/pause, Left/Right previous/next, Down random",
                          variable=self.hotkeys_on, command=self._toggle_hotkeys)
        m.add_separator()
        m.add_command(label="Play selected next", command=lambda: self.queue_selected("next"))
        m.add_command(label="Add selected to queue", command=lambda: self.queue_selected("last"))
        m.add_command(label="Clear queue", command=self.player.clear_up_next)
        m.add_separator()
        self.device_menu = self._new_menu(postcommand=self._fill_device_menu)
        m.add_cascade(label="Audio output", menu=self.device_menu)
        m = menu("View")
        m.add_radiobutton(label="Songs", variable=self.view, value="songs", accelerator="Ctrl+1",
                          command=self._show_view)
        m.add_radiobutton(label="Playlists", variable=self.view, value="playlists", accelerator="Ctrl+2",
                          command=self._show_view)
        m.add_radiobutton(label="Artists", variable=self.view, value="artists", accelerator="Ctrl+3",
                          command=self._show_view)
        m.add_radiobutton(label="Albums", variable=self.view, value="albums", accelerator="Ctrl+4",
                          command=self._show_view)
        m.add_radiobutton(label="Visualizer", variable=self.view, value="visualizer", accelerator="Ctrl+5",
                          command=self._show_view)
        m.add_command(label="Search library...", accelerator="Ctrl+F", command=self.open_search_dialog)
        m.add_separator()
        m.add_command(label="Switch dark / light theme", command=self.toggle_theme)
        size_menu = self._new_menu()
        for label, sz in theme.FONT_SIZES:
            size_menu.add_radiobutton(label=label, variable=self.font_size_var, value=sz,
                                      command=lambda s=sz: self._set_font_size(s))
        m.add_cascade(label="Text size", menu=size_menu)
        m.add_separator()
        m.add_checkbutton(label="Show what I'm playing on Discord", variable=self.presence_on,
                          command=self._toggle_presence)
        m.add_checkbutton(label="Show album art on Discord (looks the cover up online)", variable=self.presence_art,
                          command=self._toggle_presence_art)
        m.add_command(label="Discord Application ID...", command=self._ask_client_id)
        m.add_command(label="Stats dashboard (opens in browser)", command=self.show_stats)
        m.add_separator()
        m.add_checkbutton(label="Close button hides the window to the tray (music keeps playing)",
                          variable=self.close_to_tray, command=self._toggle_close_to_tray)
        m = menu("Help")
        m.add_command(label="Smart playlist query help", command=lambda: messagebox.showinfo("Smart playlists", smart.help_text()))

        self._mnemonics_shown = False
        self.bind_all("<Alt-KeyPress>", self._menu_key, add="+")
        self.bind_all("<KeyPress-Alt_L>", lambda e: self._show_mnemonics(True), add="+")
        self.bind_all("<KeyRelease-Alt_L>", lambda e: self._show_mnemonics(False), add="+")
        self.bind("<FocusOut>", lambda e: None if self.menubar.is_open() else self._show_mnemonics(False), add="+")

    def _show_mnemonics(self, on):
        if on != self._mnemonics_shown:
            self._mnemonics_shown = on
            for btn, i in self._menu_keys.values():
                btn.configure(underline=i if on else -1)

    def _menu_key(self, event):
        """Alt + a menu's letter opens that menu."""
        if event.state & 0x4:  # Ctrl+Alt is AltGr on many keyboards: it types a character, it is no shortcut
            return None
        hit = self._menu_keys.get(event.keysym.lower())
        if hit is None:
            return None
        self._show_mnemonics(True)
        self.menubar.open(hit[0], keyboard=True, on_close=lambda: self._show_mnemonics(False))
        return "break"

    def _bind_keys(self):
        self.bind_all("<space>", self._space)
        self.bind_all("<Control-Key-1>", lambda e: self.set_view("songs"))
        self.bind_all("<Control-Key-2>", lambda e: self.set_view("playlists"))
        self.bind_all("<Control-Key-3>", lambda e: self.set_view("artists"))
        self.bind_all("<Control-Key-4>", lambda e: self.set_view("albums"))
        self.bind_all("<Control-Key-5>", lambda e: self.set_view("visualizer"))
        self.bind_all("<Control-Right>", lambda e: self.player.next())
        self.bind_all("<Control-Left>", lambda e: self.player.previous())
        self.bind_all("<Control-e>", self._ctrl_e)
        self.bind_all("<Control-E>", self._ctrl_e)
        self.bind_all("<Control-f>", lambda e: (self.open_search_dialog(), "break")[1])
        self.bind_all("<Control-F>", lambda e: (self.open_search_dialog(), "break")[1])
        # the same Ctrl+Alt+arrows as the global hotkeys, for when those are off or unavailable
        for key, action in (("Up", "play_pause"), ("Right", "next"), ("Left", "previous"), ("Down", "random")):
            self.bind_all(f"<Control-Alt-{key}>", lambda e, a=action: self._hotkey(a))

    def _ctrl_e(self, event):
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
            return None
        self.edit_tags()
        return "break"

    def _space(self, event):
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
            return None
        self.toggle_play()
        return "break"

    def _tree_tags(self):
        p = self.p
        self.tree.tag_configure("even", background=p["surface"])
        self.tree.tag_configure("odd", background=p["stripe"])
        self.tree.tag_configure("playing", background=p["playing"], foreground=p["accent"])
        self.tree.tag_configure("sel", background=p["select"], foreground=p["fg"])
        self.tree.tag_configure("sel_playing", background=p["select"], foreground=p["accent"])

    def _toplevel(self, title, geometry):
        win = tk.Toplevel(self)
        win.withdraw()  # shown with its title bar already in the theme's colours
        win.title(title)
        win.geometry(geometry)
        win.configure(bg=self.p["bg"])
        win.transient(self)
        theme.title_bar(win, self.p)
        win.deiconify()
        return win

    def _listbox(self, parent, **kw):
        lb = tk.Listbox(parent, **kw)
        theme.style_listbox(lb, self.p)
        return lb

    def _apply_appearance(self):
        self.p = theme.apply(self, self.theme_name, font_size=self.font_size)
        self._tree_tags()
        if hasattr(self.tree, "_row_h"):
            self.tree._row_h = None
            self.tree._layout_later()
        self.pl_page.restyle()
        self.artists_page.restyle()
        self.albums_page.restyle()
        self.visualizer_page.restyle()
        theme.title_bar(self, self.p)
        for w in self.winfo_children():  # open windows such as the song details (not the drag ghost: it has no bar)
            if isinstance(w, tk.Toplevel) and not w.overrideredirect():
                theme.title_bar(w, self.p)
        self._placeholder.put(self.p["surface2"], to=(0, 0, COVER, COVER))
        self.cover.configure(bg=self.p["surface"])
        self._preview_blank.put(self.p["surface2"], to=(0, 0, PREVIEW, PREVIEW))
        self.preview.master.configure(bg=self.p["surface"], highlightbackground=self.p["border"])
        self.preview.configure(bg=self.p["surface"])
        for lb_name in ("queue_list", "history_list", "pl_list"):
            lb = getattr(self, lb_name, None)
            if lb is not None:
                theme.style_listbox(lb, self.p)
        self._actions_canvas.configure(bg=self.p["bg"])
        if hasattr(self, "visualizer"):
            self.visualizer.set_palette(self.p)

    def _set_font_size(self, size):
        self.font_size = int(size)
        self.font_size_var.set(self.font_size)
        self.lib.set_setting("font_size", str(self.font_size))
        self._apply_appearance()
        self.status.set(f"Text size: {self.font_size} pt")

    def toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.lib.set_setting("theme", self.theme_name)
        self._apply_appearance()
        self.status.set(f"{self.theme_name.capitalize()} theme")

    def _scrolled(self, parent):
        """A frame inside `parent` that scrolls vertically when it is taller than the window allows."""
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0, bg=self.p["bg"], width=250)
        bar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=(8, 0, 8, 6))
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))

        def wheel(event):
            if inner.winfo_reqheight() > canvas.winfo_height():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))
        self._actions_canvas = canvas
        return inner

    def _close(self):
        try:
            if self._unsaved_plays:
                self._save_plays()  # last chance for listens that were waiting on a busy database
            self._save_session(final=True)
            self.hotkeys.stop()
            self.tray.stop()
            self.player.close()
            self.presence.stop()
        finally:
            self.lib.close()
            self.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="musiclib-gui", description="musiclib desktop app")
    parser.add_argument("--db", help="library file (default: $MUSICLIB_DB, else library.db in the current folder if "
                                     "there is one, else the one in the musiclib folder)")
    db_path = os.path.abspath(parser.parse_args(argv).db or default_path())
    if not tray.first_instance(db_path):
        # this library is open in another musiclib, perhaps hidden in the tray: bring that one up rather than start
        # a second player (two tray icons, both playing, both writing to the library)
        if not tray.show_running(db_path):
            tray.message_box(f"musiclib is already open with this library:\n{db_path}\n\nIts window did not answer; "
                             "quit it from its tray icon (right-click > Quit) and start musiclib again.")
        return
    App(db_path).mainloop()


if __name__ == "__main__":
    main()
