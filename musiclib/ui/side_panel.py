"""The right-hand side: the selected song's cover, and the Queue, History and Playlists tabs."""
import hashlib
import io
import os
from collections import OrderedDict
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from .. import history, tags
from .. import player as audio
from ..normalize import fold, has_words, search_words
from .common import PREVIEW, _fmt


class SidePanel:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _build_preview(self, side):
        p = self.p
        self._cover_cache = OrderedDict()
        self._thumb_cache = OrderedDict()
        box = tk.Frame(side, bg=p["surface"], highlightthickness=1, highlightbackground=p["border"])
        box.pack(side="top", fill="x")
        self._preview_blank = tk.PhotoImage(width=PREVIEW, height=PREVIEW)
        self._preview_blank.put(p["surface2"], to=(0, 0, PREVIEW, PREVIEW))
        self._preview_img = self._preview_blank
        self._preview_row = None
        self.preview = tk.Label(box, image=self._preview_blank, bg=p["surface"], borderwidth=0, cursor="hand2")
        self.preview.pack(padx=8, pady=(8, 4))
        self.preview.bind("<Button-1>", lambda e: self._open_big_cover())
        self.preview_text = tk.StringVar()
        self._preview_caption = ttk.Label(box, textvariable=self.preview_text, style="CardDim.TLabel",
                                          anchor="center", justify="center", wraplength=PREVIEW + 40)
        self._preview_caption.pack(fill="x", padx=8, pady=(0, 8))

    def _cover_cache_dir(self):
        db_path = getattr(self, "db_path", None)
        if not db_path or str(db_path) == ":memory:":
            return None
        return Path(db_path).resolve().parent / ".cover_cache"

    def _cover_bytes(self, path):
        if path in self._cover_cache:
            self._cover_cache.move_to_end(path)
            return self._cover_cache[path]
        if len(self._cover_cache) >= 128:
            self._cover_cache.popitem(last=False)
        data = tags.read_cover(path)
        self._cover_cache[path] = data
        return data

    def _cover_image(self, path, size):
        """(PhotoImage or None, why not). Uses LRU + disk thumbnail cache for fast switching."""
        if not path:
            return None, "No local file yet, so no cover to show"
        try:
            mtime_ns = os.stat(path).st_mtime_ns
        except OSError:
            mtime_ns = 0
        mem_key = (path, mtime_ns, size)
        if mem_key in self._thumb_cache:
            self._thumb_cache.move_to_end(mem_key)
            return self._thumb_cache[mem_key], ""

        try:
            from PIL import Image, ImageOps, ImageTk
        except ImportError:
            return None, "Install Pillow (pip install pillow) to see covers"

        cache_dir = self._cover_cache_dir() if size <= PREVIEW else None
        disk_path = None
        if cache_dir is not None and mtime_ns:
            digest = hashlib.sha1(f"{path}|{mtime_ns}|{size}".encode("utf-8", "replace")).hexdigest()
            disk_path = cache_dir / f"{digest}.jpg"
            if disk_path.is_file():
                try:
                    photo = ImageTk.PhotoImage(Image.open(disk_path))
                    if len(self._thumb_cache) >= 256:
                        self._thumb_cache.popitem(last=False)
                    self._thumb_cache[mem_key] = photo
                    return photo, ""
                except Exception:
                    pass

        data = self._cover_bytes(path)
        if not data:
            return None, "No cover art in this file"
        try:
            thumb = ImageOps.fit(Image.open(io.BytesIO(data)).convert("RGB"), (size, size))
            if disk_path is not None:
                try:
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    thumb.save(disk_path, format="JPEG", quality=85)
                except Exception:
                    pass
            photo = ImageTk.PhotoImage(thumb)
            if len(self._thumb_cache) >= 256:
                self._thumb_cache.popitem(last=False)
            self._thumb_cache[mem_key] = photo
            return photo, ""
        except Exception:
            return None, "The cover in this file could not be read"

    def _update_preview(self, row=None):
        """Shows the selected song's cover; with no single selection, the one that is playing."""
        if row is None:
            sel = self._selected_rows() if len(self.tree.selection()) == 1 else []
            row = sel[0] if sel else self.player.current
        self._preview_row = row
        if row is None:
            img, text = None, "Select a song to preview its cover"
        else:
            img, why = self._cover_image(row["local_path"], PREVIEW)
            def clip(t):  # one line each keeps the layout still
                return t if len(t) <= 32 else t[:31] + "…"

            text = f"{clip(row['title'])}\n{clip(row['artist'] or 'Unknown artist')}\n" + ("" if img else clip(why))
        text += "\n" * max(0, 2 - text.count("\n"))  # always three lines tall, so the tabs below never jump
        self._preview_img = img or self._preview_blank
        self.preview.configure(image=self._preview_img)
        self.preview_text.set(text)

    def _open_big_cover(self):
        row = self._preview_row
        if row is None:
            return
        img, why = self._cover_image(row["local_path"], 520)
        if img is None:
            return messagebox.showinfo("Cover", why)
        win = self._toplevel(_fmt(row), "540x540")
        lab = tk.Label(win, image=img, bg=self.p["bg"], borderwidth=0)
        lab.image = img
        lab.pack(expand=True)
        win.bind("<Escape>", lambda e: win.destroy())
        win.focus_set()

    def _build_queue_tab(self, parent):
        # bottom-up so the buttons keep their space and only the list shrinks in a short window
        ttk.Button(parent, text="Save queue as playlist...", style="Side.TButton",
                   command=self.save_queue_as_playlist).pack(side="bottom", fill="x", pady=(4, 0))
        row = ttk.Frame(parent)
        row.pack(side="bottom", fill="x", pady=(4, 0))
        for text, cmd, w in (("▲", lambda: self._queue_move(-1), 3), ("▼", lambda: self._queue_move(1), 3),
                             ("Remove", self._queue_remove, 7), ("Clear", lambda: self.player.clear_up_next(), 6)):
            ttk.Button(row, text=text, style="Side.TButton", width=w, command=cmd).pack(side="left", fill="x",
                                                                                         expand=True, padx=1)
        self.queue_then = tk.StringVar()
        ttk.Label(parent, textvariable=self.queue_then, style="Dim.TLabel", wraplength=PREVIEW + 60).pack(side="bottom", fill="x")
        self.queue_title = tk.StringVar()
        ttk.Label(parent, textvariable=self.queue_title, style="Section.TLabel").pack(side="top", anchor="w")
        wrap = ttk.Frame(parent)
        wrap.pack(side="top", fill="both", expand=True, pady=(4, 4))
        self.queue_list = self._listbox(wrap, width=24, height=4, selectmode="extended", activestyle="none",
                                        exportselection=False)
        sb = ttk.Scrollbar(wrap, command=self.queue_list.yview)
        self.queue_list.configure(yscrollcommand=sb.set)
        self.queue_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.queue_list.bind("<Double-1>", lambda e: self._queue_play())
        self.queue_list.bind("<Delete>", lambda e: self._queue_remove())
        self._refresh_queue()

    def _refresh_queue(self):
        if not hasattr(self, "queue_list"):
            return
        n = len(self.player.up_next)
        self.queue_title.set(f"UP NEXT · {n} SONG{'S' if n != 1 else ''}" if n else "UP NEXT · EMPTY")
        keep = set(self.queue_list.curselection())
        self.queue_list.delete(0, "end")
        for i, r in enumerate(self.player.up_next, 1):
            self.queue_list.insert("end", f"{i}. {_fmt(r)}")
        for i in keep:
            if i < n:
                self.queue_list.selection_set(i)
        nxt = self.player.peek_context()
        if nxt is not None and self.player.current is not None:
            text = f"{'After queue' if n else 'Next'}: {_fmt(nxt)}"
            self.queue_then.set(text if len(text) <= 34 else text[:33] + "…")
        else:
            self.queue_then.set("" if n else "Right-click a song: Play next / Add to queue")

    def _queue_sel(self):
        return list(self.queue_list.curselection())

    def _queue_play(self):
        sel = self._queue_sel()
        if sel:
            self.player.play_up_next(sel[0])

    def _queue_remove(self):
        self.player.remove_up_next(self._queue_sel())

    def _queue_move(self, delta):
        sel = self._queue_sel()
        if len(sel) == 1:
            j = self.player.move_up_next(sel[0], delta)
            self.queue_list.selection_clear(0, "end")
            self.queue_list.selection_set(j)

    def _queue_add(self, rows, where, at=None):
        if not audio.available():
            return messagebox.showinfo("Player", "pygame is not installed (pip install pygame).")
        rows = list(rows)
        playable = [r for r in rows if r["local_path"] and audio.is_playable(r["local_path"])]
        if not playable:
            return messagebox.showinfo("Queue", "None of the selected songs can be played here: they have no local "
                                       "file (or an m4a/wma/aac file, which the built-in player cannot play).")
        if at is not None:
            self.player.insert_up_next(at, playable)
        else:
            (self.player.add_next if where == "next" else self.player.add_last)(playable)
        skipped = len(rows) - len(playable)
        self.status.set(f"Queued {len(playable)} song(s)" + (f" ({skipped} without a playable file skipped)" if skipped else ""))
        if self.player.current is None:
            self.player.next()  # nothing was playing: start with the queue

    def queue_selected(self, where="last"):
        rows = self._selected_rows()
        if rows:
            self._queue_add(rows, where)

    def save_queue_as_playlist(self):
        rows = list(self.player.up_next)
        if not rows:
            return messagebox.showinfo("Queue", "The queue is empty.")
        self._create_playlist(rows)

    HISTORY_ROWS = 300

    def _build_history_tab(self, parent):
        row = ttk.Frame(parent)
        row.pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(row, text="Clear history...", style="Side.TButton", command=self.clear_history).pack(side="left", fill="x", expand=True)
        self.history_title = tk.StringVar()
        ttk.Label(parent, textvariable=self.history_title, style="Section.TLabel").pack(side="top", anchor="w")
        wrap = ttk.Frame(parent)
        wrap.pack(side="top", fill="both", expand=True, pady=(4, 0))
        self.history_list = self._listbox(wrap, width=24, height=4, selectmode="extended", activestyle="none",
                                          exportselection=False)
        sb = ttk.Scrollbar(wrap, command=self.history_list.yview)
        self.history_list.configure(yscrollcommand=sb.set)
        self.history_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.history_list.bind("<Double-1>", lambda e: self._history_play())
        self.history_list.bind("<Button-3>", self._history_menu)
        self._history_rows = []
        self._refresh_history()

    def _refresh_history(self):
        if not hasattr(self, "history_list"):
            return
        self._history_rows = self.lib.history(limit=self.HISTORY_ROWS)
        total = self.lib.history_count()
        self.history_title.set(f"HISTORY · {total} PLAY{'S' if total != 1 else ''}" if total else "HISTORY · EMPTY")
        self.history_list.delete(0, "end")
        for line in history.lines(self._history_rows):
            self.history_list.insert("end", line)

    def _history_sel(self):
        return [self._history_rows[i] for i in self.history_list.curselection() if i < len(self._history_rows)]

    def _history_play(self):
        rows = self._history_sel()
        if not rows:
            return
        r = rows[0]
        if r["local_path"] and audio.is_playable(r["local_path"]):
            self._start_queue([r], 0)
        else:
            self._open(r, count=True)

    def _history_menu(self, event):
        i = self.history_list.nearest(event.y)
        if i < 0 or i >= len(self._history_rows):
            return
        if i not in self.history_list.curselection():
            self.history_list.selection_clear(0, "end")
            self.history_list.selection_set(i)
        rows = self._history_sel()
        playable = [r for r in rows if r["local_path"] and audio.is_playable(r["local_path"])]
        m = self._new_menu()
        m.add_command(label="Play", command=self._history_play)
        if playable:
            m.add_command(label="Play next", command=lambda: self._queue_add(playable, "next"))
            m.add_command(label="Add to queue", command=lambda: self._queue_add(playable, "last"))
        m.add_command(label="Show in the song list", command=lambda: self._show_song(rows[0]))
        m.post(event.x_root, event.y_root)

    def show_song_in_library(self, r):
        """Switch to the Songs view, clear filters if needed, and select/scroll to `r`."""
        if not r:
            return
        self.search.set("")
        self.show.set("all")
        self.playlist.set("(all)")
        self.owner.set("(all)")
        if hasattr(self, "match_filter"):
            self.match_filter.set("Both")
        self.view.set("songs")
        self._show_view()
        iid = str(r["id"])
        if self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            self.show_detail()

    def show_album_in_library(self, r):
        """Switch to the Albums view and select the track's album."""
        if not r:
            return
        album = (r["album"] or "").strip() if "album" in r.keys() else ""
        artist = (r["artist"] or "").strip() if "artist" in r.keys() else ""
        self.set_view("albums")
        self.albums_page.select_item(album or "(No Album)", artist)

    def show_artist_in_library(self, r):
        """Switch to the Artists view and select the track's artist."""
        if not r:
            return
        artist = (r["artist"] or "").strip() if "artist" in r.keys() else ""
        self.set_view("artists")
        self.artists_page.select_item(artist or "(Unknown Artist)")

    def open_song_folder(self, r):
        """Open the folder containing the track's local file in the OS file manager."""
        import subprocess
        import webbrowser

        lp = r["local_path"] if r else None
        if not lp or not os.path.exists(lp):
            return messagebox.showinfo("Open file location", "No local file found for this track.")
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(lp)])
        else:
            webbrowser.open(f"file://{os.path.dirname(os.path.abspath(lp))}")

    def _show_song(self, r):
        self.show_song_in_library(r)

    def clear_history(self):
        n = self.lib.history_count()
        if not n:
            return messagebox.showinfo("History", "The history is already empty.")
        if messagebox.askyesno("Clear history", f"Delete all {n} entries of the play history?\n\n"
                               "The play count and last-played date of each song stay as they are.",
                               default="no"):
            self.lib.clear_history()
            self._refresh_history()

    def _build_playlists_tab(self, parent):
        row = ttk.Frame(parent)
        row.pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(row, text="New...", style="Side.TButton", command=self.new_playlist).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Add selected songs", style="Accent.TButton",
                   command=self._pl_tab_add_selected).pack(side="left", fill="x", expand=True)
        head = ttk.Frame(parent)
        head.pack(side="top", fill="x")
        ttk.Label(head, text="PLAYLISTS", style="Section.TLabel").pack(side="left")
        self.pl_filter = tk.StringVar()
        ttk.Entry(head, textvariable=self.pl_filter, width=14).pack(side="right")
        ttk.Label(head, text="filter", style="Dim.TLabel").pack(side="right", padx=(0, 4))
        self.pl_filter.trace_add("write", lambda *a: self._refresh_pl_list())
        wrap = ttk.Frame(parent)
        wrap.pack(side="top", fill="both", expand=True, pady=(4, 0))
        self.pl_list = self._listbox(wrap, width=24, height=4, selectmode="extended", activestyle="none",
                                     exportselection=False)
        sb = ttk.Scrollbar(wrap, command=self.pl_list.yview)
        self.pl_list.configure(yscrollcommand=sb.set)
        self.pl_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.pl_list.bind("<Double-1>", lambda e: self._pl_tab_open())
        self.pl_list.bind("<Button-3>", self._pl_menu)
        self._pl_names = []
        self._pl_manual = set()

    def _refresh_pl_list(self):
        if not hasattr(self, "pl_list"):
            return
        mine = self.lib.manual_playlists()
        self._pl_manual = set(mine)
        words = search_words(self.pl_filter.get())
        others = sorted((n for n in self.pl_info if n not in self._pl_manual), key=str.lower)
        self._pl_names = [n for n in list(mine) + others if has_words(self._pl_fold.get(n, fold(n)), words)]
        self.pl_list.delete(0, "end")
        for i, n in enumerate(self._pl_names):
            owner, count = self.pl_info.get(n, ("", 0))
            mine_ = n in self._pl_manual
            self.pl_list.insert("end", f"{n}  ·  {count}" + ("" if mine_ or not owner else f"  ·  {owner}"))
            if not mine_:
                self.pl_list.itemconfigure(i, foreground=self.p["fg2"])
        cur = self._playlist_arg()
        if cur in self._pl_names:
            self.pl_list.selection_set(self._pl_names.index(cur))

    def _pl_tab_selected(self):
        sel = self.pl_list.curselection()
        return self._pl_names[sel[0]] if sel else None

    def _pl_tab_selected_all(self):
        return [self._pl_names[i] for i in self.pl_list.curselection() if i < len(self._pl_names)]

    def _pl_tab_open(self):
        name = self._pl_tab_selected()
        if name:
            self._open_playlist(name)

    def _pl_menu(self, event):
        i = self.pl_list.nearest(event.y)
        box = self.pl_list.bbox(i) if self._pl_names else None
        if not box or not (box[1] <= event.y <= box[1] + box[3]):
            return
        if i not in self.pl_list.curselection():
            self.pl_list.selection_clear(0, "end")
            self.pl_list.selection_set(i)
        picked = self._pl_tab_selected_all()
        name = self._pl_names[i]
        m = self._new_menu()
        if len(picked) > 1:
            m.add_command(label=f"Download {len(picked)} playlists (one folder each)...",
                          command=lambda: self.download_playlists(picked))
            m.post(event.x_root, event.y_root)
            return
        m.add_command(label="Open playlist", command=lambda: self._open_playlist(name))
        m.add_command(label="Download playlist...", command=lambda: self.download_playlist(name))
        m.add_separator()
        m.add_command(label="Rename...", command=lambda: self._pl_tab_action(self.rename_playlist))
        if name not in self._pl_manual:
            m.add_command(label="Open in Spotify / YouTube",
                          command=lambda: (self._open_playlist(name), self.open_playlist_online()))
        m.add_command(label="Delete...", command=lambda: self._pl_tab_action(self.delete_playlist))
        m.post(event.x_root, event.y_root)

    def download_playlist(self, name):
        """Open the playlist and offer its missing songs for download."""
        self._open_playlist(name)
        self.download()

    def _pl_tab_action(self, fn):
        name = self._pl_tab_selected()
        if not name:
            return messagebox.showinfo("Playlists", "Select a playlist in the list first.")
        self._open_playlist(name)
        fn()

    def _open_playlist(self, name):
        self.owner.set("(all)")
        self._update_playlist_values()
        self.playlist.set(name)
        self.refresh()
