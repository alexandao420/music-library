"""Unified Search / Query dialog for finding songs, playlists, albums, and artists."""
import tkinter as tk
from tkinter import messagebox, ttk

from .. import theme
from ..catalog_page import fmt_length
from ..search_query import list_facets, search_library
from . import table_copy
from .tree_sort import enable_tree_sorting


def _row_get(row, key, default=""):
    try:
        val = row[key]
        return default if val is None else val
    except (KeyError, IndexError, TypeError):
        return default


class SearchDialog(tk.Toplevel):
    """Search songs, playlists, albums, and artists in one place and jump straight to any match."""

    def __init__(self, app, initial_scope="all"):
        super().__init__(app)
        self.app = app
        self.title("Search Library")
        self.geometry("1040x640")
        self.minsize(820, 480)
        self.resizable(True, True)
        self.configure(bg=app.p["bg"])
        theme.title_bar(self, app.p)

        self.query_var = tk.StringVar()
        self.scope_var = tk.StringVar(value=initial_scope if initial_scope in ("all", "songs", "playlists", "albums", "artists") else "all")
        self.avail_var = tk.StringVar(value="all")
        self.genre_var = tk.StringVar(value="(all)")
        self.year_var = tk.StringVar(value="(all)")
        self.match_var = tk.StringVar(value="Both")
        self.summary_var = tk.StringVar(value="")

        self._after_id = None
        self._songs_by_iid = {}
        self._playlists_by_iid = {}
        self._albums_by_iid = {}
        self._artists_by_iid = {}

        self._build_ui()
        self._load_facets()
        self._run_search()

        self.bind("<Escape>", lambda e: self.destroy())
        self.query_entry.focus_set()

    def _build_ui(self):
        top = ttk.Frame(self, padding=(12, 10, 12, 4))
        top.pack(fill="x")

        ttk.Label(top, text="Query", style="Dim.TLabel").pack(side="left", padx=(0, 6))
        self.query_entry = ttk.Entry(top, textvariable=self.query_var, width=42)
        self.query_entry.pack(side="left", fill="x", expand=True)
        self.query_entry.bind("<Return>", lambda e: self._run_search())
        self.query_var.trace_add("write", lambda *a: self._schedule_search())

        ttk.Button(top, text="Search", style="Accent.TButton", command=self._run_search).pack(side="left", padx=(8, 4))
        ttk.Button(top, text="Clear", command=self._clear).pack(side="left")

        # Scope + Facets bar
        filters = ttk.Frame(self, padding=(12, 4, 12, 6))
        filters.pack(fill="x")

        ttk.Label(filters, text="Find", style="Dim.TLabel").pack(side="left", padx=(0, 4))
        for label, val in (
            ("All", "all"),
            ("Songs", "songs"),
            ("Playlists", "playlists"),
            ("Albums", "albums"),
            ("Artists", "artists"),
        ):
            ttk.Radiobutton(
                filters, text=label, value=val, variable=self.scope_var, command=self._on_scope_change
            ).pack(side="left", padx=3)

        ttk.Separator(filters, orient="vertical").pack(side="left", fill="y", padx=10, pady=2)

        ttk.Label(filters, text="Show", style="Dim.TLabel").pack(side="left", padx=(0, 4))
        for label, val in (("All", "all"), ("Local", "local"), ("Missing", "missing")):
            ttk.Radiobutton(
                filters, text=label, value=val, variable=self.avail_var, command=self._run_search
            ).pack(side="left", padx=2)

        ttk.Label(filters, text="Genre", style="Dim.TLabel").pack(side="left", padx=(10, 4))
        self.genre_box = ttk.Combobox(filters, textvariable=self.genre_var, values=["(all)"], state="readonly", width=16)
        self.genre_box.pack(side="left")
        self.genre_box.bind("<<ComboboxSelected>>", lambda e: self._run_search())

        ttk.Label(filters, text="Year", style="Dim.TLabel").pack(side="left", padx=(10, 4))
        self.year_box = ttk.Combobox(filters, textvariable=self.year_var, values=["(all)"], width=11)
        self.year_box.pack(side="left")
        self.year_box.bind("<<ComboboxSelected>>", lambda e: self._run_search())
        self.year_box.bind("<Return>", lambda e: self._run_search())

        ttk.Label(filters, text="Match", style="Dim.TLabel").pack(side="left", padx=(10, 4))
        self.match_box = ttk.Combobox(
            filters, textvariable=self.match_var, values=("Both", "Matched", "Unmatched", "Not checked"),
            state="readonly", width=11,
        )
        self.match_box.pack(side="left")
        self.match_box.bind("<<ComboboxSelected>>", lambda e: self._run_search())

        # Summary line
        info = ttk.Frame(self, padding=(12, 0, 12, 4))
        info.pack(fill="x")
        ttk.Label(info, textvariable=self.summary_var, style="Dim.TLabel").pack(side="left")
        ttk.Label(info, text="Tip: year accepts 1994 or 1990-1999 · Double-click to open", style="Dim.TLabel").pack(side="right")

        # Results notebook
        body = ttk.Frame(self, padding=(12, 2, 12, 6))
        body.pack(fill="both", expand=True)
        self.nb = ttk.Notebook(body)
        self.nb.pack(fill="both", expand=True)

        self.songs_tab = ttk.Frame(self.nb)
        self.playlists_tab = ttk.Frame(self.nb)
        self.albums_tab = ttk.Frame(self.nb)
        self.artists_tab = ttk.Frame(self.nb)

        self.nb.add(self.songs_tab, text="Songs (0)")
        self.nb.add(self.playlists_tab, text="Playlists (0)")
        self.nb.add(self.albums_tab, text="Albums (0)")
        self.nb.add(self.artists_tab, text="Artists (0)")

        self.songs_tree = self._make_tree(
            self.songs_tab,
            (
                ("title", "Title", 250, "w", True),
                ("artist", "Artist", 190, "w", True),
                ("album", "Album", 190, "w", True),
                ("year", "Year", 60, "center", False),
                ("genre", "Genre", 110, "w", False),
                ("length", "Length", 68, "e", False),
                ("local", "Local", 54, "center", False),
            ),
            numeric_cols=("year", "length"),
        )
        self.playlists_tree = self._make_tree(
            self.playlists_tab,
            (
                ("name", "Playlist", 280, "w", True),
                ("owner", "Owner", 160, "w", True),
                ("source", "Source", 100, "w", False),
                ("songs", "Songs", 70, "e", False),
                ("missing", "Missing", 70, "e", False),
                ("length", "Length", 80, "e", False),
            ),
            numeric_cols=("songs", "missing", "length"),
        )
        self.albums_tree = self._make_tree(
            self.albums_tab,
            (
                ("album", "Album", 290, "w", True),
                ("artist", "Artist", 230, "w", True),
                ("year", "Year", 64, "center", False),
                ("songs", "Songs", 70, "e", False),
                ("local", "Local", 70, "e", False),
                ("length", "Length", 80, "e", False),
            ),
            numeric_cols=("year", "songs", "local", "length"),
        )
        self.artists_tree = self._make_tree(
            self.artists_tab,
            (
                ("artist", "Artist", 380, "w", True),
                ("albums", "Albums", 90, "e", False),
                ("songs", "Songs", 90, "e", False),
                ("local", "Local", 90, "e", False),
            ),
            numeric_cols=("albums", "songs", "local"),
        )

        # Bottom action buttons
        actions = ttk.Frame(self, padding=(12, 4, 12, 10))
        actions.pack(fill="x")
        ttk.Button(actions, text="Open in library", style="Accent.TButton", command=self._open_selected).pack(side="left")
        ttk.Button(actions, text="Play", command=self._play_selected).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Add to queue", command=self._queue_selected).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Edit tags & cover...", command=self._edit_tags_selected).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Close", command=self.destroy).pack(side="right")

    def _make_tree(self, parent, col_specs, numeric_cols=()):
        cols = tuple(c[0] for c in col_specs)
        tv = ttk.Treeview(parent, columns=cols, show="headings", selectmode="extended")
        headings = []
        for cid, label, width, anchor, stretch in col_specs:
            tv.heading(cid, text=label, anchor=anchor)
            tv.column(cid, width=width, anchor=anchor, stretch=stretch)
            headings.append((cid, label))
        enable_tree_sorting(tv, headings, numeric_cols=numeric_cols)
        sb = ttk.Scrollbar(parent, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tv.tag_configure("even", background=self.app.p["surface"])
        tv.tag_configure("odd", background=self.app.p["stripe"])
        tv.bind("<Double-1>", lambda e: self._open_selected())
        tv.bind("<Return>", lambda e: self._open_selected())
        table_copy.enable_table_copy(tv, status_var=self.app.status, menu_factory=self.app._new_menu, bind_right_click=True)
        return tv

    def _load_facets(self):
        genres, years = list_facets(self.app.lib)
        self.genre_box["values"] = ["(all)"] + genres
        self.year_box["values"] = ["(all)"] + years

    def _clear(self):
        self.query_var.set("")
        self.scope_var.set("all")
        self.avail_var.set("all")
        self.genre_var.set("(all)")
        self.year_var.set("(all)")
        self.match_var.set("Both")
        self._run_search()
        self.query_entry.focus_set()

    def _on_scope_change(self):
        tab_map = {
            "songs": self.songs_tab,
            "playlists": self.playlists_tab,
            "albums": self.albums_tab,
            "artists": self.artists_tab,
        }
        target = tab_map.get(self.scope_var.get())
        if target is not None:
            self.nb.select(target)
        self._run_search()

    def _schedule_search(self):
        if self._after_id is not None:
            self.after_cancel(self._after_id)
        self._after_id = self.after(160, self._run_search)

    def _run_search(self):
        if self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None

        res = search_library(
            self.app.lib,
            self.query_var.get(),
            scope=self.scope_var.get(),
            availability=self.avail_var.get(),
            genre=self.genre_var.get(),
            year=self.year_var.get(),
            match=self.match_var.get(),
            limit=500,
        )

        # Populate Songs
        self.songs_tree.delete(*self.songs_tree.get_children())
        self._songs_by_iid.clear()
        for idx, r in enumerate(res["songs"]):
            iid = f"s:{r['id']}"
            self._songs_by_iid[iid] = r
            self.songs_tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    _row_get(r, "title", ""),
                    _row_get(r, "artist", ""),
                    _row_get(r, "album", ""),
                    _row_get(r, "year", ""),
                    _row_get(r, "genre", ""),
                    fmt_length(_row_get(r, "duration", 0)),
                    "yes" if _row_get(r, "local_path", "") else "",
                ),
                tags=("even" if idx % 2 == 0 else "odd",),
            )

        # Populate Playlists
        self.playlists_tree.delete(*self.playlists_tree.get_children())
        self._playlists_by_iid.clear()
        for idx, pl in enumerate(res["playlists"]):
            iid = f"p:{idx}"
            self._playlists_by_iid[iid] = pl
            self.playlists_tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    pl["name"],
                    pl["owner"],
                    pl["source"],
                    pl["songs"],
                    pl["missing"] or "",
                    fmt_length(pl["length"]),
                ),
                tags=("even" if idx % 2 == 0 else "odd",),
            )

        # Populate Albums
        self.albums_tree.delete(*self.albums_tree.get_children())
        self._albums_by_iid.clear()
        for idx, alb in enumerate(res["albums"]):
            iid = f"al:{idx}"
            self._albums_by_iid[iid] = alb
            self.albums_tree.insert(
                "",
                "end",
                iid=iid,
                values=(alb["album"], alb["artist"], alb["year"], alb["songs"], alb["local"], alb["length"]),
                tags=("even" if idx % 2 == 0 else "odd",),
            )

        # Populate Artists
        self.artists_tree.delete(*self.artists_tree.get_children())
        self._artists_by_iid.clear()
        for idx, art in enumerate(res["artists"]):
            iid = f"ar:{idx}"
            self._artists_by_iid[iid] = art
            self.artists_tree.insert(
                "",
                "end",
                iid=iid,
                values=(art["name"], art["albums"], art["songs"], art["local"]),
                tags=("even" if idx % 2 == 0 else "odd",),
            )

        songs_label = (
            f"Songs ({len(res['songs'])}/{res['total_songs']})"
            if res["total_songs"] > len(res["songs"])
            else f"Songs ({res['total_songs']})"
        )
        self.nb.tab(self.songs_tab, text=songs_label)
        self.nb.tab(self.playlists_tab, text=f"Playlists ({len(res['playlists'])})")
        self.nb.tab(self.albums_tab, text=f"Albums ({len(res['albums'])})")
        self.nb.tab(self.artists_tab, text=f"Artists ({len(res['artists'])})")

        self.summary_var.set(
            f"{res['total_songs']} song(s) · {len(res['playlists'])} playlist(s) · "
            f"{len(res['albums'])} album(s) · {len(res['artists'])} artist(s)"
        )

        # If current tab is empty in "all" mode, jump to first non-empty tab
        if self.scope_var.get() == "all":
            cur = self.nb.select()
            counts = (
                (str(self.songs_tab), res["total_songs"]),
                (str(self.playlists_tab), len(res["playlists"])),
                (str(self.albums_tab), len(res["albums"])),
                (str(self.artists_tab), len(res["artists"])),
            )
            cur_count = dict(counts).get(cur, 0)
            if cur_count == 0:
                for tab_id, cnt in counts:
                    if cnt > 0:
                        self.nb.select(tab_id)
                        break

    def _active_kind(self):
        cur = self.nb.select()
        if cur == str(self.playlists_tab):
            return "playlists"
        if cur == str(self.albums_tab):
            return "albums"
        if cur == str(self.artists_tab):
            return "artists"
        return "songs"

    def _selected_tracks(self):
        kind = self._active_kind()
        if kind == "songs":
            return [self._songs_by_iid[i] for i in self.songs_tree.selection() if i in self._songs_by_iid]
        if kind == "playlists":
            sel = self.playlists_tree.selection()
            if not sel or sel[0] not in self._playlists_by_iid:
                return []
            return self.app._page_tracks(self._playlists_by_iid[sel[0]])
        if kind == "albums":
            tracks = []
            for i in self.albums_tree.selection():
                if i in self._albums_by_iid:
                    tracks.extend(self._albums_by_iid[i]["tracks"])
            return tracks
        tracks = []
        for i in self.artists_tree.selection():
            if i in self._artists_by_iid:
                tracks.extend(self._artists_by_iid[i]["tracks"])
        return tracks

    def _open_selected(self):
        kind = self._active_kind()
        if kind == "songs":
            sel = self.songs_tree.selection()
            if not sel or sel[0] not in self._songs_by_iid:
                return
            self.app.open_song_item(self._songs_by_iid[sel[0]]["id"])
        elif kind == "playlists":
            sel = self.playlists_tree.selection()
            if not sel or sel[0] not in self._playlists_by_iid:
                return
            self.app.open_playlist_page_item(self._playlists_by_iid[sel[0]])
        elif kind == "albums":
            sel = self.albums_tree.selection()
            if not sel or sel[0] not in self._albums_by_iid:
                return
            alb = self._albums_by_iid[sel[0]]
            self.app.open_album_item(alb["album"], alb["artist"])
        else:
            sel = self.artists_tree.selection()
            if not sel or sel[0] not in self._artists_by_iid:
                return
            self.app.open_artist_item(self._artists_by_iid[sel[0]]["name"])
        self.app.lift()

    def _play_selected(self):
        kind = self._active_kind()
        if kind == "playlists":
            sel = self.playlists_tree.selection()
            if sel and sel[0] in self._playlists_by_iid:
                self.app.play_playlist(self._playlists_by_iid[sel[0]])
                return
        rows = self._selected_tracks()
        local = [r for r in rows if _row_get(r, "local_path", "")]
        if not local:
            messagebox.showinfo("Play", "No local audio file for the selected item.", parent=self)
            return
        self.app._start_queue(local, 0)

    def _queue_selected(self):
        rows = self._selected_tracks()
        local = [r for r in rows if _row_get(r, "local_path", "")]
        if not local:
            messagebox.showinfo("Queue", "No local audio file for the selected item.", parent=self)
            return
        self.app._queue_add(local, "last")

    def _edit_tags_selected(self):
        rows = self._selected_tracks()
        if not rows:
            messagebox.showinfo("Edit tags", "Select an item first.", parent=self)
            return
        self.app.edit_tags(rows=rows)
