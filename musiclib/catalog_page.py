"""Hierarchical Artists and Albums browser pages for the main area."""
import tkinter as tk
from tkinter import messagebox, ttk

from .normalize import fold, has_words, search_words
from .ui import table_copy
from .ui.tree_sort import enable_tree_sorting
from .playlist_page import fmt_length


def _row_get(row, key, default=""):
    try:
        val = row[key]
        return default if val is None else val
    except (KeyError, IndexError, TypeError):
        return default


def _track_sort_key(r):
    raw_num = str(_row_get(r, "track_number", "")).strip()
    num = 9999
    if raw_num:
        head = raw_num.split("/")[0].strip()
        if head.isdigit():
            num = int(head)
    album = str(_row_get(r, "album", "")).lower()
    title = str(_row_get(r, "title", "")).lower()
    return (album, num, title)


META_FILTERS = (
    ("All tags", "all"),
    ("Complete tags", "complete"),
    ("Missing any tag", "missing_any"),
    ("No artist", "no_artist"),
    ("No album", "no_album"),
    ("No year", "no_year"),
    ("No genre", "no_genre"),
)
_META_LABEL_TO_KEY = {label: key for label, key in META_FILTERS}


def _track_matches(r, *, local_filter, metadata, genre_cf, year_filter, words):
    if local_filter is not None and bool(r["local_path"]) != local_filter:
        return False
    raw_artist = str(_row_get(r, "artist", "")).strip()
    raw_album = str(_row_get(r, "album", "")).strip()
    raw_year = str(_row_get(r, "year", "")).strip()
    raw_genre = str(_row_get(r, "genre", "")).strip()

    if metadata == "complete" and not (raw_artist and raw_album and raw_year):
        return False
    if metadata == "missing_any" and raw_artist and raw_album and raw_year:
        return False
    if metadata == "no_artist" and raw_artist:
        return False
    if metadata == "no_album" and raw_album:
        return False
    if metadata == "no_year" and raw_year:
        return False
    if metadata == "no_genre" and raw_genre:
        return False

    if genre_cf and raw_genre.casefold() != genre_cf:
        return False
    if year_filter and raw_year != year_filter:
        return False

    if words:
        hay = fold(f"{raw_artist} {raw_album} {raw_year} {raw_genre} {_row_get(r, 'title', '')}")
        if not has_words(hay, words):
            return False
    return True


def build_artist_tree(tracks, text="", show="all", metadata="all", genre="(all)", year="(all)"):
    """Group tracks hierarchically into artists -> albums -> tracks.

    Returns a list of artist dicts:
        {"name": str, "albums": [{"name": str, "year": str, "tracks": [...]}], "tracks": [...]}
    """
    words = search_words(text)
    local_filter = {"all": None, "local": True, "missing": False}[show]
    genre_cf = "" if not genre or genre == "(all)" else genre.strip().casefold()
    year_filter = "" if not year or year == "(all)" else year.strip()

    artists_map = {}
    for r in tracks:
        if not _track_matches(
            r,
            local_filter=local_filter,
            metadata=metadata,
            genre_cf=genre_cf,
            year_filter=year_filter,
            words=words,
        ):
            continue
        artist = str(_row_get(r, "artist", "")).strip() or "(Unknown Artist)"
        album = str(_row_get(r, "album", "")).strip() or "(No Album)"
        yr = str(_row_get(r, "year", "")).strip()

        a_entry = artists_map.setdefault(artist.lower(), {"name": artist, "albums_map": {}, "tracks": []})
        a_entry["tracks"].append(r)

        alb_key = album.lower()
        alb_entry = a_entry["albums_map"].setdefault(
            alb_key, {"name": album, "year": yr, "tracks": []}
        )
        if yr and not alb_entry["year"]:
            alb_entry["year"] = yr
        alb_entry["tracks"].append(r)

    result = []
    for _, a_entry in sorted(artists_map.items(), key=lambda kv: kv[0]):
        albums = []
        for _, alb_entry in sorted(
            a_entry["albums_map"].items(),
            key=lambda kv: (kv[1]["year"] or "9999", kv[0]),
        ):
            alb_entry["tracks"].sort(key=_track_sort_key)
            albums.append(alb_entry)
        a_entry["tracks"].sort(key=_track_sort_key)
        result.append({
            "name": a_entry["name"],
            "albums": albums,
            "tracks": a_entry["tracks"],
        })
    return result


def build_album_list(tracks, text="", show="all", metadata="all", genre="(all)", year="(all)"):
    """Group tracks into albums with artist, year, track count, local count, and total duration."""
    words = search_words(text)
    local_filter = {"all": None, "local": True, "missing": False}[show]
    genre_cf = "" if not genre or genre == "(all)" else genre.strip().casefold()
    year_filter = "" if not year or year == "(all)" else year.strip()

    albums_map = {}
    for r in tracks:
        if not _track_matches(
            r,
            local_filter=local_filter,
            metadata=metadata,
            genre_cf=genre_cf,
            year_filter=year_filter,
            words=words,
        ):
            continue
        artist = str(_row_get(r, "artist", "")).strip() or "(Unknown Artist)"
        album = str(_row_get(r, "album", "")).strip() or "(No Album)"
        yr = str(_row_get(r, "year", "")).strip()

        key = (album.lower(), artist.lower())
        entry = albums_map.setdefault(
            key, {"album": album, "artist": artist, "year": yr, "tracks": []}
        )
        if yr and not entry["year"]:
            entry["year"] = yr
        entry["tracks"].append(r)

    result = []
    for _, entry in sorted(albums_map.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        entry["tracks"].sort(key=_track_sort_key)
        result.append(entry)
    return result


class CatalogPage:
    """Master-detail hierarchical browser for 'artists' or 'albums'."""

    def __init__(self, app, bar_parent, body_parent, mode="artists"):
        assert mode in ("artists", "albums")
        self.app = app
        self.mode = mode
        self.filter = tk.StringVar()
        self.show = tk.StringVar(value="all")
        self.meta_var = tk.StringVar(value="All tags")
        self.genre_var = tk.StringVar(value="(all)")
        self.year_var = tk.StringVar(value="(all)")
        self._node_tracks = {}  # left tree iid -> list[Row]
        self._shown_tracks = []  # right table rows
        self._all_tracks = []
        self._filter_after = None

        # Top filter bar
        self.bar = bar = ttk.Frame(bar_parent)
        ttk.Label(bar, text="Show", style="Dim.TLabel").pack(side="left")
        for text, val in (("All", "all"), ("Local", "local"), ("Missing", "missing")):
            ttk.Radiobutton(bar, text=text, value=val, variable=self.show, command=self.redraw).pack(side="left", padx=3)

        ttk.Label(bar, text="Tags", style="Dim.TLabel").pack(side="left", padx=(10, 4))
        self.meta_box = ttk.Combobox(
            bar,
            textvariable=self.meta_var,
            values=[label for label, _ in META_FILTERS],
            state="readonly",
            width=15,
        )
        self.meta_box.pack(side="left")
        self.meta_box.bind("<<ComboboxSelected>>", lambda e: self.redraw())

        ttk.Label(bar, text="Genre", style="Dim.TLabel").pack(side="left", padx=(10, 4))
        self.genre_box = ttk.Combobox(bar, textvariable=self.genre_var, values=["(all)"], state="readonly", width=14)
        self.genre_box.pack(side="left")
        self.genre_box.bind("<<ComboboxSelected>>", lambda e: self.redraw())

        ttk.Label(bar, text="Year", style="Dim.TLabel").pack(side="left", padx=(10, 4))
        self.year_box = ttk.Combobox(bar, textvariable=self.year_var, values=["(all)"], state="readonly", width=7)
        self.year_box.pack(side="left")
        self.year_box.bind("<<ComboboxSelected>>", lambda e: self.redraw())

        self.filter_entry = ttk.Entry(bar, textvariable=self.filter, width=24)
        self.filter_entry.pack(side="right")
        ttk.Label(bar, text="Filter", style="Dim.TLabel").pack(side="right", padx=(0, 6))
        self.filter.trace_add("write", lambda *a: self._filter_soon())

        # Split view: left hierarchy (Artists->Albums or Albums) | right tracks table
        self.frame = frame = ttk.Frame(body_parent)
        paned = ttk.Panedwindow(frame, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=2)
        paned.add(right, weight=3)

        if mode == "artists":
            cols = ("albums", "songs", "local")
            self.tree = ttk.Treeview(left, columns=cols, show="tree headings", selectmode="browse")
            self.tree.heading("#0", text="Artist / Album", anchor="w")
            self.tree.heading("albums", text="Albums", anchor="e")
            self.tree.heading("songs", text="Songs", anchor="e")
            self.tree.heading("local", text="Local", anchor="e")
            self.tree.column("#0", width=230, anchor="w", stretch=True)
            self.tree.column("albums", width=56, anchor="e", stretch=False)
            self.tree.column("songs", width=56, anchor="e", stretch=False)
            self.tree.column("local", width=56, anchor="e", stretch=False)
            enable_tree_sorting(
                self.tree,
                (("#0", "Artist / Album"), ("albums", "Albums"), ("songs", "Songs"), ("local", "Local")),
                numeric_cols=("albums", "songs", "local"),
                sort_children=True,
            )
        else:
            cols = ("artist", "year", "songs", "length")
            self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
            self.tree.heading("artist", text="Album / Artist", anchor="w")
            self.tree.heading("year", text="Year", anchor="center")
            self.tree.heading("songs", text="Songs", anchor="e")
            self.tree.heading("length", text="Length", anchor="e")
            self.tree.column("artist", width=260, anchor="w", stretch=True)
            self.tree.column("year", width=56, anchor="center", stretch=False)
            self.tree.column("songs", width=56, anchor="e", stretch=False)
            self.tree.column("length", width=68, anchor="e", stretch=False)
            enable_tree_sorting(
                self.tree,
                (("artist", "Album / Artist"), ("year", "Year"), ("songs", "Songs"), ("length", "Length")),
                numeric_cols=("year", "songs", "length"),
            )

        lsb = ttk.Scrollbar(left, command=self.tree.yview)
        self.tree.configure(yscrollcommand=lsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        lsb.pack(side="left", fill="y")

        tcols = ("num", "title", "artist", "album", "length", "local", "plays")
        self.tracks_tree = ttk.Treeview(right, columns=tcols, show="headings", selectmode="extended")
        headings = (
            ("num", "#", 38, "e"),
            ("title", "Title", 230, "w"),
            ("artist", "Artist", 150, "w"),
            ("album", "Album", 150, "w"),
            ("length", "Length", 62, "e"),
            ("local", "Local", 52, "center"),
            ("plays", "Plays", 52, "e"),
        )
        for c, text, w, anchor in headings:
            self.tracks_tree.heading(c, text=text, anchor=anchor)
            self.tracks_tree.column(c, width=w, anchor=anchor, stretch=c in ("title", "artist", "album"))
        enable_tree_sorting(
            self.tracks_tree,
            [(c, text) for c, text, _w, _a in headings],
            numeric_cols=("num", "length", "plays"),
        )

        rsb = ttk.Scrollbar(right, command=self.tracks_tree.yview)
        self.tracks_tree.configure(yscrollcommand=rsb.set)
        self.tracks_tree.pack(side="left", fill="both", expand=True)
        rsb.pack(side="left", fill="y")

        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_left_select())
        self.tree.bind("<Double-1>", lambda e: self.play_group())
        self.tree.bind("<Return>", lambda e: self.play_group())
        self.tree.bind("<Button-3>", self._left_menu)
        table_copy.enable_table_copy(self.tree, status_var=self.app.status, include_tree_col=(self.mode == "artists"))

        self.tracks_tree.bind("<Double-1>", lambda e: self.play_selected_track())
        self.tracks_tree.bind("<Return>", lambda e: self.play_selected_track())
        self.tracks_tree.bind("<<TreeviewSelect>>", lambda e: self._on_track_select())
        self.tracks_tree.bind("<Button-3>", self._right_menu)
        table_copy.enable_table_copy(self.tracks_tree, status_var=self.app.status)

        self.restyle()

    def _filter_soon(self):
        if self._filter_after is not None:
            self.frame.after_cancel(self._filter_after)
        self._filter_after = self.frame.after(200, self._filter_now)

    def _filter_now(self):
        self._filter_after = None
        self.redraw()

    def restyle(self):
        p = self.app.p
        for t in (self.tree, self.tracks_tree):
            t.tag_configure("even", background=p["surface"])
            t.tag_configure("odd", background=p["stripe"])

    def _update_facet_values(self):
        genres = sorted(
            {str(_row_get(r, "genre", "")).strip() for r in self._all_tracks if str(_row_get(r, "genre", "")).strip()},
            key=str.casefold,
        )
        years = sorted(
            {str(_row_get(r, "year", "")).strip() for r in self._all_tracks if str(_row_get(r, "year", "")).strip()},
            reverse=True,
        )
        self.genre_box["values"] = ["(all)"] + genres
        if self.genre_var.get() not in self.genre_box["values"]:
            self.genre_var.set("(all)")
        self.year_box["values"] = ["(all)"] + years
        if self.year_var.get() not in self.year_box["values"]:
            self.year_var.set("(all)")

    def refresh(self):
        self._all_tracks = self.app.lib.tracks()
        self._update_facet_values()
        self.redraw()

    def redraw(self):
        prev = self.tree.selection()
        prev_id = prev[0] if prev else None
        self.tree.delete(*self.tree.get_children())
        self._node_tracks.clear()

        text = self.filter.get()
        show = self.show.get()
        metadata = _META_LABEL_TO_KEY.get(self.meta_var.get(), "all")
        genre = self.genre_var.get()
        year = self.year_var.get()

        if self.mode == "artists":
            groups = build_artist_tree(self._all_tracks, text=text, show=show, metadata=metadata, genre=genre, year=year)
            for idx, a in enumerate(groups):
                tag = "even" if idx % 2 == 0 else "odd"
                local_n = sum(1 for t in a["tracks"] if t["local_path"])
                aid = f"artist:{idx}"
                self._node_tracks[aid] = a["tracks"]
                self.tree.insert(
                    "",
                    "end",
                    iid=aid,
                    text=a["name"],
                    values=(len(a["albums"]), len(a["tracks"]), local_n),
                    tags=(tag,),
                )
                for j, alb in enumerate(a["albums"]):
                    cid = f"album:{idx}:{j}"
                    self._node_tracks[cid] = alb["tracks"]
                    label = f"{alb['name']} ({alb['year']})" if alb["year"] else alb["name"]
                    alb_local = sum(1 for t in alb["tracks"] if t["local_path"])
                    self.tree.insert(
                        aid,
                        "end",
                        iid=cid,
                        text=label,
                        values=("", len(alb["tracks"]), alb_local),
                        tags=("even" if j % 2 == 0 else "odd",),
                    )
        else:
            albums = build_album_list(self._all_tracks, text=text, show=show, metadata=metadata, genre=genre, year=year)
            for idx, alb in enumerate(albums):
                tag = "even" if idx % 2 == 0 else "odd"
                aid = f"alb:{idx}"
                self._node_tracks[aid] = alb["tracks"]
                secs = sum(t["duration"] or 0 for t in alb["tracks"])
                label = f"{alb['album']} — {alb['artist']}"
                self.tree.insert(
                    "",
                    "end",
                    iid=aid,
                    values=(label, alb["year"], len(alb["tracks"]), fmt_length(secs)),
                    tags=(tag,),
                )

        children = self.tree.get_children()
        if prev_id and self.tree.exists(prev_id):
            self.tree.selection_set(prev_id)
            self.tree.see(prev_id)
        elif children:
            self.tree.selection_set(children[0])
        self._on_left_select()

    def _on_left_select(self):
        sel = self.tree.selection()
        rows = self._node_tracks.get(sel[0], []) if sel else []
        self._shown_tracks = rows
        self.tracks_tree.delete(*self.tracks_tree.get_children())
        for idx, r in enumerate(rows):
            tag = "even" if idx % 2 == 0 else "odd"
            num = _row_get(r, "track_number", "")
            alb = _row_get(r, "album", "")
            self.tracks_tree.insert(
                "",
                "end",
                iid=str(r["id"]),
                values=(
                    num,
                    r["title"],
                    r["artist"],
                    alb,
                    fmt_length(r["duration"]),
                    "yes" if r["local_path"] else "",
                    r["play_count"] or "",
                ),
                tags=(tag,),
            )
        if sel:
            local_n = sum(1 for r in rows if r["local_path"])
            self.app.detail.set(f"{len(rows)} song(s), {local_n} local")

    def _selected_rows(self):
        by_id = {str(r["id"]): r for r in self._shown_tracks}
        return [by_id[i] for i in self.tracks_tree.selection() if i in by_id]

    def _on_track_select(self):
        rows = self._selected_rows()
        if rows:
            self.app.show_detail(rows[0])

    def play_group(self):
        sel = self.tree.selection()
        if not sel:
            return
        rows = self._node_tracks.get(sel[0], [])
        local = [r for r in rows if r["local_path"]]
        if not local:
            return messagebox.showinfo("Play", "No local files in this selection yet.")
        self.app._start_queue(local, 0)

    def play_selected_track(self):
        rows = self._selected_rows()
        if not rows:
            return
        local = [r for r in self._shown_tracks if r["local_path"]]
        if not local:
            return messagebox.showinfo("Play", "No local files in this list yet.")
        target = rows[0]
        if not target["local_path"]:
            return messagebox.showinfo("Play", "This track has no local file yet.")
        idx = next((i for i, r in enumerate(local) if r["id"] == target["id"]), 0)
        self.app._start_queue(local, idx)

    def _left_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        rows = self._node_tracks.get(iid, [])
        if not rows:
            return
        m = self.app._new_menu()
        m.add_command(label="Play", command=self.play_group)
        m.add_command(label="Add to queue", command=lambda: self.app._queue_add(rows, "last"))
        m.add_separator()
        if hasattr(self.app, "edit_tags"):
            m.add_command(label="Edit tags & cover...", command=lambda: self._edit_tags(rows))
        if hasattr(self.app, "find_same_cover"):
            have_cov = [r for r in rows if r["local_path"]]
            if have_cov:
                m.add_command(label="Find songs with same cover art...", command=lambda: self.app.find_same_cover(have_cov[0]))
        if hasattr(self.app, "fix_tags_and_names"):
            local_rows = [r for r in rows if r["local_path"]]
            if local_rows:
                m.add_command(
                    label="Fix wrong tags & filenames...",
                    command=lambda lr=local_rows: self.app.fix_tags_and_names(rows=lr),
                )
        if hasattr(self.app, "organize_files"):
            m.add_command(label="Organize files into folders...", command=lambda: self.app.organize_files(rows=rows))
        m.add_separator()
        table_copy.add_copy_menu_items(m, self.tree, event.x, event.y, status_var=self.app.status, include_tree_col=(self.mode == "artists"))
        m.post(event.x_root, event.y_root)

    def _right_menu(self, event):
        iid = self.tracks_tree.identify_row(event.y)
        if iid and iid not in self.tracks_tree.selection():
            self.tracks_tree.selection_set(iid)
        rows = self._selected_rows()
        if not rows:
            return
        m = self.app._new_menu()
        m.add_command(label="Play", command=self.play_selected_track)
        m.add_command(label="Add to queue", command=lambda: self.app._queue_add(rows, "last"))
        m.add_separator()
        if hasattr(self.app, "edit_tags"):
            m.add_command(label="Edit tags & cover...", command=lambda: self._edit_tags(rows))
        if hasattr(self.app, "find_same_cover"):
            have_cov = [r for r in rows if r["local_path"]]
            if have_cov:
                m.add_command(label="Find songs with same cover art...", command=lambda: self.app.find_same_cover(have_cov[0]))
        if hasattr(self.app, "fix_tags_and_names"):
            local_rows = [r for r in rows if r["local_path"]]
            if local_rows:
                m.add_command(
                    label="Fix wrong tags & filenames...",
                    command=lambda lr=local_rows: self.app.fix_tags_and_names(rows=lr),
                )
        if hasattr(self.app, "organize_files"):
            m.add_command(label="Organize files into folders...", command=lambda: self.app.organize_files(rows=rows))
        m.add_separator()
        table_copy.add_copy_menu_items(m, self.tracks_tree, event.x, event.y, status_var=self.app.status)
        m.post(event.x_root, event.y_root)

    def _edit_tags(self, rows):
        from .ui.tag_editor import open_tag_editor

        open_tag_editor(self.app, rows)

    def select_item(self, name, secondary=""):
        """Select a specific artist or album in the left tree, resetting filters if needed."""
        self.filter.set("")
        self.show.set("all")
        self.meta_var.set("All tags")
        self.genre_var.set("(all)")
        self.year_var.set("(all)")
        self.refresh()
        target = (name or "").strip().casefold()
        sec = (secondary or "").strip().casefold()
        best = None
        for iid in self.tree.get_children():
            if self.mode == "artists":
                text = str(self.tree.item(iid, "text") or "").strip().casefold()
                if text == target:
                    best = iid
                    break
            else:
                vals = self.tree.item(iid, "values")
                label = str(vals[0] if vals else "").strip().casefold()
                expected = f"{target} — {sec}" if sec else target
                if label == expected or (not sec and label.startswith(target + " —")):
                    best = iid
                    break
                if best is None and target and target in label:
                    best = iid
        if best is not None:
            self.tree.selection_set(best)
            self.tree.focus(best)
            self.tree.see(best)
            self._on_left_select()
            return True
        return False
