"""The Playlists page: every playlist in one sortable table, in the main area of the window.

The side panel's Playlists tab is a narrow list, too small once there are many playlists. This page lists each one
with its songs, how many of them have no file yet, its length, how often its songs were played, when one of them was
last played, where it comes from and whose it is. Double-click (or Enter) opens a playlist in the song list; the
right-click menu plays, queues, downloads, exports or edits it. The side tab stays as the quick list to drop songs on.

The data part (summaries, the filter, sorting, the formatting) needs no window.
"""
import time
import tkinter as tk
from tkinter import ttk

from . import smart
from .ui import table_copy
from .normalize import fold, has_words, search_words

# (column, heading, width, anchor)
COLUMNS = (("name", "Playlist", 300, "w"), ("songs", "Songs", 66, "e"), ("missing", "Missing", 72, "e"),
           ("length", "Length", 78, "e"), ("plays", "Plays", 60, "e"), ("last", "Last played", 104, "center"),
           ("source", "Source", 82, "w"), ("owner", "Owner", 150, "w"))
NUMERIC = {"songs", "missing", "length", "plays", "last"}  # these sort biggest / latest first on the first click
KINDS = (("All", "all"), ("Mine", "mine"), ("Imported", "imported"), ("Smart", "smart"))


def summaries(lib):
    """A dict per playlist and per smart playlist: name, kind ("mine", "imported", "smart"), source (what the page
    shows: Mine, Spotify, YouTube, Smart), owner, url, songs, missing, seconds, plays, last_played. A smart playlist
    whose query no longer works has songs None. The library is read once for all the smart playlists."""
    out = []
    for r in lib.playlist_summaries():
        mine = r["source"] == lib.MANUAL
        out.append(dict(name=r["name"], kind="mine" if mine else "imported",
                        source="Mine" if mine else (r["source"] or "Imported"), owner=r["owner"], url=r["url"],
                        songs=r["songs"], missing=r["songs"] - r["local"], seconds=r["seconds"], plays=r["plays"],
                        last_played=r["last_played"]))
    saved = lib.smart_playlists()
    everything = lib.tracks() if saved else []
    ctx = smart.Context(lib)
    for s in saved:
        try:
            rows = smart.run(lib, s["query"], tracks=everything, ctx=ctx)
        except ValueError:
            rows = None
        tracks = rows or []
        out.append(dict(name=s["name"], kind="smart", source="Smart", owner="", url=None,
                        songs=None if rows is None else len(rows),
                        missing=sum(1 for t in tracks if not t["local_path"]),
                        seconds=sum(t["duration"] or 0 for t in tracks), plays=sum(t["play_count"] or 0 for t in tracks),
                        last_played=max((t["last_played"] for t in tracks if t["last_played"]), default=None)))
    return out


def key(r):
    """The page's id for a summary: a smart playlist may share its name with a plain one."""
    return ("smart:" if r["kind"] == "smart" else "list:") + r["name"]


def matches(r, text="", kind="all"):
    """Does summary `r` pass the page's filters: the kind, and every word of `text` in its name, owner or source, in
    any order, case and accents ignored (the song list's search works the same way)."""
    if kind != "all" and r["kind"] != kind:
        return False
    return has_words(fold(f"{r['name']} {r['owner']} {r['source']}"), search_words(text))


def sort_key(col):
    return {
        "name": lambda r: r["name"].lower(),
        "songs": lambda r: r["songs"] or 0,
        "missing": lambda r: r["missing"] or 0,
        "length": lambda r: r["seconds"] or 0,
        "plays": lambda r: r["plays"] or 0,
        "last": lambda r: r["last_played"] or 0,
        "source": lambda r: r["source"].lower(),
        "owner": lambda r: r["owner"].lower(),
    }[col]


def sort_rows(rows, col, reverse=False):
    """Sorted by column `col`; equal ones by name, A to Z whichever way the column goes (sorting is stable)."""
    rows = sorted(rows, key=sort_key("name"))
    return rows if col == "name" and not reverse else sorted(rows, key=sort_key(col), reverse=reverse)


def fmt_length(seconds):
    s = int(round(seconds or 0))
    if not s:
        return ""
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_last(ts, now=None):
    if not ts:
        return "never"
    day = time.localtime(ts)[:3]
    now = now if now is not None else time.time()
    if day == time.localtime(now)[:3]:
        return "today"
    if day == time.localtime(now - 86400)[:3]:
        return "yesterday"
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def values(r, now=None):
    """The table cells of summary `r`, in COLUMNS order."""
    return (r["name"], "?" if r["songs"] is None else r["songs"], r["missing"] or "", fmt_length(r["seconds"]),
            r["plays"] or "", fmt_last(r["last_played"], now), r["source"], r["owner"])


def describe(r, now=None):
    """One line about summary `r`, for the line under the table."""
    if r["kind"] == "smart":
        head = "Smart playlist (its songs follow its query)" if r["songs"] is not None else \
            "Smart playlist: its query no longer works (Playlists > Smart playlists... to fix it)"
    elif r["kind"] == "mine":
        head = "Your playlist"
    else:
        head = f"{r['source']} playlist" + (f" by {r['owner']}" if r["owner"] else "")
    bits = [head]
    if r["songs"] is not None:
        bits.append(f"{r['songs']} song(s)" + (f", {r['missing']} without a file" if r["missing"] else ""))
    if r["seconds"]:
        bits.append(fmt_length(r["seconds"]))
    bits.append("never played" if not r["last_played"] else
                f"songs played {r['plays']}x, last {fmt_last(r['last_played'], now)}")
    if r["url"]:
        bits.append(r["url"])
    return " · ".join(bits)


class PlaylistsPage:
    """The page's bar (which kind, a filter, New playlist) and its table. `app` is the App: the library, the palette,
    the status and detail lines, and the actions (open_playlist_page_item, play_playlist, ...)."""

    def __init__(self, app, bar_parent, body_parent):
        self.app = app
        self.kind = tk.StringVar(value="all")
        self.filter = tk.StringVar()
        self._sort = ("name", False)
        self.rows = {}  # iid -> summary, of what the table shows
        self._all = []  # every summary, as last read: typing, sorting and Show redraw from it without a re-read

        self.bar = bar = ttk.Frame(bar_parent)
        ttk.Label(bar, text="Show", style="Dim.TLabel").pack(side="left")
        for text, val in KINDS:
            ttk.Radiobutton(bar, text=text, value=val, variable=self.kind, command=self.redraw).pack(side="left", padx=3)
        ttk.Button(bar, text="New playlist...", style="Side.TButton", command=self.new_playlist).pack(
            side="left", padx=(14, 0))
        self.filter_entry = ttk.Entry(bar, textvariable=self.filter, width=30)
        self.filter_entry.pack(side="right")
        ttk.Label(bar, text="Filter", style="Dim.TLabel").pack(side="right", padx=(0, 6))
        self.filter.trace_add("write", lambda *a: self.redraw())

        self.frame = frame = ttk.Frame(body_parent)
        self.tree = tree = ttk.Treeview(frame, columns=[c for c, *_ in COLUMNS], show="headings", selectmode="extended")
        for c, text, width, anchor in COLUMNS:
            tree.heading(c, text=text, command=lambda c=c: self.sort_by(c))
            tree.column(c, width=width, anchor=anchor, stretch=c in ("name", "owner"))
        sb = ttk.Scrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        tree.bind("<Double-1>", self._double)
        tree.bind("<Return>", lambda e: self.open_selected())
        tree.bind("<Button-3>", self._menu)
        tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        tree.bind("<Delete>", lambda e: self.delete_selected())
        tree.bind("<F2>", lambda e: self.rename_selected())
        table_copy.enable_table_copy(tree, status_var=self.app.status)
        self.restyle()

    # ---- showing ----
    def restyle(self):
        p = self.app.p
        self.tree.tag_configure("even", background=p["surface"])
        self.tree.tag_configure("odd", background=p["stripe"])
        self.tree.tag_configure("broken", foreground=p["fg2"])

    def sort_by(self, col):
        same = self._sort[0] == col
        self._sort = (col, not self._sort[1] if same else col in NUMERIC)
        self.redraw()

    def refresh(self, keep=None):
        """Read the library again and redraw. `keep`: the key to select (else the selection stays)."""
        self._all = summaries(self.app.lib)
        self.redraw(keep)

    def redraw(self, keep=None):
        """Show what was last read with the current filter, Show choice and sort. Every key typed in the filter
        comes here: the smart playlists' queries are not run again for it."""
        chosen = [keep] if keep else list(self.tree.selection())
        everything = self._all
        shown = [r for r in everything if matches(r, self.filter.get(), self.kind.get())]
        col, rev = self._sort
        shown = sort_rows(shown, col, rev)
        for c, text, *_ in COLUMNS:  # an arrow on the column the table is sorted by
            self.tree.heading(c, text=text + (("  ▼" if rev else "  ▲") if c == col else ""))
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        now = time.time()
        for i, r in enumerate(shown):
            iid = key(r)
            self.rows[iid] = r
            tags = ("odd" if i % 2 else "even",) + (("broken",) if r["songs"] is None else ())
            self.tree.insert("", "end", iid=iid, values=values(r, now), tags=tags)
        chosen = [i for i in chosen if i in self.rows]
        if chosen:
            self.tree.selection_set(chosen)
            self.tree.focus(chosen[0])  # the arrow keys go on from there
            self.tree.see(chosen[0])
        kinds = {k: sum(1 for r in everything if r["kind"] == k) for k in ("mine", "imported", "smart")}
        if everything:
            self.app.status.set(f"{len(shown)} playlist(s) shown | {kinds['mine']} yours, {kinds['imported']} "
                                f"imported, {kinds['smart']} smart")
        else:
            self.app.status.set("No playlists yet: File > Import Spotify URL... or New playlist...")
        self.show_detail()

    def show_detail(self):
        sel = self.selected()
        self.app.detail.set(describe(sel[0]) if len(sel) == 1 else
                            f"{len(sel)} playlists highlighted" if sel else "")

    def select(self, r):
        """Highlight summary `r` (after the next refresh, if it is not in the table yet)."""
        self.refresh(keep=key(r))

    def selected(self):
        return [self.rows[i] for i in self.tree.selection() if i in self.rows]

    # ---- acting ----
    def _double(self, event):
        if self.tree.identify_region(event.x, event.y) == "heading":
            return None  # a double click on a heading sorts twice, it opens nothing
        self.open_selected()
        return "break"

    def open_selected(self):
        sel = self.selected()
        if sel:
            self.app.open_playlist_page_item(sel[0])

    def new_playlist(self):
        name = self.app.new_playlist()
        if name:
            self.select(dict(name=name, kind="mine"))

    def delete_selected(self):
        """Del: delete the one highlighted playlist, yours or imported (smart ones have their own window)."""
        return self._on_one(self.app.delete_playlist, ("mine", "imported"))

    def rename_selected(self):
        """F2: rename the one highlighted playlist if it is yours."""
        return self._on_one(self.app.rename_playlist, ("mine", "imported"))

    def _on_one(self, action, kinds):
        sel = self.selected()
        if len(sel) == 1 and sel[0]["kind"] in kinds:
            self._after(action, sel[0]["name"])
        return "break"

    def _menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        app, picked = self.app, self.selected()
        m = app._new_menu()
        if len(picked) > 1:
            lists = [r["name"] for r in picked if r["kind"] != "smart"]
            m.add_command(label=f"Download {len(lists)} playlists (one folder each)...",
                          state="normal" if lists else "disabled", command=lambda: app.download_playlists(lists))
            if len(lists) < len(picked):
                m.add_command(label="(smart playlists are downloaded one at a time)", state="disabled")
            m.post(event.x_root, event.y_root)
            return
        r = picked[0]
        name = r["name"]
        m.add_command(label="Open in the song list", accelerator="Enter", command=lambda: app.open_playlist_page_item(r))
        m.add_command(label="Play", command=lambda: app.play_playlist(r))
        m.add_command(label="Add to queue", command=lambda: app.play_playlist(r, "last"))
        m.add_separator()
        m.add_command(label="Download missing songs..." if r["missing"] else "Nothing to download",
                      state="normal" if r["missing"] else "disabled", command=lambda: app.download_page_item(r))
        smart_one = r["kind"] == "smart"  # an older library may have a playlist with the same name
        m.add_command(label="Export .m3u...", command=lambda: app.export_m3u(name, smart_one))
        m.add_command(label="Post to Discord...", command=lambda: app.discord(name, smart_one))
        m.add_separator()
        if r["kind"] == "mine":
            m.add_command(label="Rename...", accelerator="F2", command=lambda: self._after(app.rename_playlist, name))
            m.add_command(label="Delete...", accelerator="Del", command=lambda: self._after(app.delete_playlist, name))
        elif r["kind"] == "smart":
            m.add_command(label="Edit smart playlists...", command=app.smart_manager)
        else:
            m.add_command(label="Update from Spotify / YouTube...", state="normal" if r["url"] else "disabled",
                          command=lambda: app.update_playlist(name))
            m.add_command(label="Open in Spotify / YouTube", state="normal" if r["url"] else "disabled",
                          command=lambda: app.open_playlist_online(name))
            m.add_command(label="Copy link", state="normal" if r["url"] else "disabled",
                          command=lambda: app.copy_playlist_link(name))
            m.add_command(label="Rename...", accelerator="F2", command=lambda: self._after(app.rename_playlist, name))
            m.add_command(label="Delete...", accelerator="Del", command=lambda: self._after(app.delete_playlist, name))
        m.add_separator()
        table_copy.add_copy_menu_items(m, self.tree, event.x, event.y, status_var=app.status)
        m.post(event.x_root, event.y_root)

    def _after(self, action, name):
        """Rename or delete, then show the result: a renamed playlist stays highlighted, after a delete the one that
        took its place is, and the table has the keyboard again (the dialog had taken it)."""
        kids = list(self.tree.get_children())
        gone = key(dict(name=name, kind="mine"))
        at = kids.index(gone) if gone in kids else 0
        result = action(name)
        if isinstance(result, str):
            self.refresh(keep=key(dict(name=result, kind="mine")))
        else:
            self.refresh()
            kids = self.tree.get_children()
            if result is True and kids:
                nxt = kids[min(at, len(kids) - 1)]
                self.tree.selection_set(nxt)
                self.tree.focus(nxt)
                self.tree.see(nxt)
        self.tree.focus_set()
