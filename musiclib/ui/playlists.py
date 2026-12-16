"""Making and changing playlists: yours (new, add, remove, rename), deleting any (and, if asked, the files only it
has), updating imported ones from Spotify or YouTube, and smart playlists."""
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .. import files, menus, playlist_ops, smart, sync
from . import table_copy
from .common import SMART, PRESETS, _fmt


class Playlists:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _new_menu(self, parent=None, postcommand=None):
        """A menu drawn in the theme's colours (menus.Menu): the same add_* calls as tk.Menu, shown with post()."""
        return menus.Menu(self, lambda: self.p, postcommand=postcommand)

    def _add_menu(self, parent, rows):
        m = self._new_menu(parent)
        manual, imported = playlist_ops.editable_playlists(self.lib)
        for n in manual:
            m.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        if manual and imported:
            m.add_separator()
        for n in imported:
            m.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        if manual or imported:
            m.add_separator()
        m.add_command(label="New playlist...", command=lambda: self.new_playlist(rows))
        return m

    def _fill_add_menu(self):
        dm = self.add_menu
        dm.delete(0, "end")
        rows = self._selected_rows()
        if not rows:
            return dm.add_command(label="(select songs first)", state="disabled")
        manual, imported = playlist_ops.editable_playlists(self.lib)
        for n in manual:
            dm.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        if manual and imported:
            dm.add_separator()
        for n in imported:
            dm.add_command(label=n, command=lambda n=n: self.add_to_playlist(n, rows))
        if manual or imported:
            dm.add_separator()
        dm.add_command(label="New playlist...", command=lambda: self.new_playlist(rows))

    def _popup_add_menu(self):
        rows = self._selected_rows()
        if not rows:
            return messagebox.showinfo("Add to playlist", "Select one or more songs first.")
        m = self._add_menu(self, rows)
        m.post(self.winfo_pointerx(), self.winfo_pointery())

    def _add_track_actions(self, m, rows, *, include_play=True, include_reorder=False):
        """Populate `m` with standard song-list actions for `rows`."""
        if include_play:
            m.add_command(label="Play", accelerator="Enter", command=self.play_selected)
        m.add_command(label="Play next", command=lambda: self._queue_add(rows, "next"))
        m.add_command(label="Add to queue", command=lambda: self._queue_add(rows, "last"))
        m.add_separator()
        m.add_cascade(label="Add to playlist", menu=self._add_menu(m, rows))
        if include_reorder:
            pl = self._playlist_arg()
            if pl:
                m.add_command(label=f"Remove from '{pl}'", command=lambda: self.remove_from_playlist(rows))
                if self._reorder_state()[0]:
                    m.add_command(label="Move up one place", accelerator="Alt+Up", command=lambda: self._nudge(-1))
                    m.add_command(label="Move down one place", accelerator="Alt+Down", command=lambda: self._nudge(1))
                    m.add_command(label="Move to top", command=lambda: self.move_selected("top"))
                    m.add_command(label="Move to bottom", command=lambda: self.move_selected("bottom"))
        m.add_separator()
        m.add_command(label="Open in Spotify / YouTube", command=lambda: self.open_song_online(rows=rows))
        m.add_command(label="Copy link(s)", command=lambda: self.copy_links(rows=rows))
        m.add_separator()
        todo = [r for r in rows if not r["local_path"]]
        m.add_command(label="Download song" if len(todo) == 1 else f"Download {len(todo)} songs",
                      state="normal" if todo else "disabled", command=lambda: self.download(rows=todo))
        have = [r for r in rows if r["local_path"]]
        m.add_separator()
        m.add_command(label="Edit tags & cover...", accelerator="Ctrl+E" if include_play else "",
                      command=lambda: self.edit_tags(rows=rows))
        m.add_command(
            label="Find songs with same cover art...",
            state="normal" if have else "disabled",
            command=lambda: self.find_same_cover(have[0]),
        )
        m.add_command(
            label="Fix wrong tags & filenames...",
            state="normal" if have else "disabled",
            command=lambda: self.fix_tags_and_names(rows=have),
        )
        m.add_command(
            label="Organize files into folders...",
            state="normal" if have else "disabled",
            command=lambda: self.organize_files(rows=have),
        )
        if len(have) == 1 and hasattr(self, "open_song_folder"):
            m.add_command(label="Open file location", command=lambda r=have[0]: self.open_song_folder(r))
        m.add_separator()
        m.add_command(label="Delete file from computer..." if len(have) < 2 else f"Delete {len(have)} files from computer...",
                      state="normal" if have else "disabled", command=lambda: self.delete_song_files(have))

    def _tree_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        rows = self._selected_rows()
        m = self._new_menu()
        self._add_track_actions(m, rows, include_play=True, include_reorder=True)
        m.add_separator()
        table_copy.add_copy_menu_items(m, self.tree, event.x, event.y, status_var=self.status)
        m.post(event.x_root, event.y_root)

    def _player_track_menu(self, x_root, y_root):
        """Context menu for the currently playing track in the bottom player bar."""
        row = self.player.current
        m = self._new_menu()
        if row is None:
            m.add_command(label="(nothing playing)", state="disabled")
            m.post(x_root, y_root)
            return

        title = (row["title"] or "").strip()
        artist = (row["artist"] or "").strip()
        album = (row["album"] or "").strip() if "album" in row.keys() else ""

        m.add_command(label="Show in Songs list", command=lambda r=row: self.show_song_in_library(r))
        alb_lbl = f"Go to Album ({table_copy.short_label(album, 26)})" if album else "Go to Album"
        m.add_command(label=alb_lbl, command=lambda r=row: self.show_album_in_library(r))
        art_lbl = f"Go to Artist ({table_copy.short_label(artist, 26)})" if artist else "Go to Artist"
        m.add_command(label=art_lbl, command=lambda r=row: self.show_artist_in_library(r))

        pl_menu = self._new_menu(m)
        pls = self.membership.get(row["id"], ())
        if pls:
            for pl_name, _owner in pls:
                pl_menu.add_command(
                    label=pl_name,
                    command=lambda n=pl_name: self.open_playlist_page_item({"name": n, "kind": "playlist"}),
                )
            pl_menu.add_separator()
        else:
            pl_menu.add_command(label="(not in any playlist)", state="disabled")
        pl_menu.add_command(label="Open Playlists tab", command=lambda: self.set_view("playlists"))
        m.add_cascade(label="Open in Playlist", menu=pl_menu)

        copy_menu = self._new_menu(m)
        if title:
            copy_menu.add_command(
                label=f"Copy title: '{table_copy.short_label(title, 28)}'",
                command=lambda t=title: table_copy.copy_to_clipboard(self, t, self.status),
            )
        if artist:
            copy_menu.add_command(
                label=f"Copy artist: '{table_copy.short_label(artist, 28)}'",
                command=lambda t=artist: table_copy.copy_to_clipboard(self, t, self.status),
            )
        if artist and title:
            full = f"{artist} - {title}"
            copy_menu.add_command(
                label="Copy 'Artist - Title'",
                command=lambda t=full: table_copy.copy_to_clipboard(self, t, self.status),
            )
        if album:
            copy_menu.add_command(
                label=f"Copy album: '{table_copy.short_label(album, 28)}'",
                command=lambda t=album: table_copy.copy_to_clipboard(self, t, self.status),
            )
        m.add_cascade(label="Copy", menu=copy_menu)
        m.add_separator()
        self._add_track_actions(m, [row], include_play=False, include_reorder=False)
        m.post(x_root, y_root)

    def _ask_name(self, title, initial=""):
        name = simpledialog.askstring(title, "Name:", initialvalue=initial, parent=self)
        return None if name is None else " ".join(name.split())

    def _create_playlist(self, rows=None, show=False):
        name = self._ask_name("New playlist")
        if name is None:
            return
        try:
            self.lib.create_playlist(name, [r["id"] for r in rows or []])
        except ValueError as exc:
            return messagebox.showerror("New playlist", str(exc))
        self.refresh_playlists()
        if show:
            self._open_playlist(name)
        else:
            self.refresh()
        self._show_in_playlists_tab(name)
        self.status.set(f"Created '{name}' with {len(rows)} song(s)" if rows else
                        f"Created '{name}' - select songs and press 'Add selected songs', or drag them onto it")
        return name

    def _show_in_playlists_tab(self, name):
        """Bring the Playlists tab forward with `name` highlighted, ready to receive songs."""
        self.pl_filter.set("")
        self._refresh_pl_list()
        if name in self._pl_names:
            self.pl_list.selection_clear(0, "end")
            self.pl_list.selection_set(self._pl_names.index(name))
            self.pl_list.see(self._pl_names.index(name))
        self.nb.select(1)

    def new_playlist(self, rows=None):
        """A new playlist. The song list stays as it is, so you can pick songs for it right away. Returns its name."""
        return self._create_playlist(rows)

    def _pl_tab_add_selected(self):
        sel = self._pl_tab_selected_all()
        name = sel[0] if len(sel) == 1 else None
        if not name:
            return messagebox.showinfo("Add selected songs", "Highlight exactly one playlist in the list first.")
        rows = self._selected_rows()
        if not rows:
            return messagebox.showinfo("Add selected songs", "Select songs in the main list first (Ctrl/Shift for several).")
        self.add_to_playlist(name, rows)

    def add_to_playlist(self, name, rows):
        try:
            n = playlist_ops.add_to_any_playlist(self.lib, name, [r["id"] for r in rows])
        except ValueError as exc:
            return messagebox.showerror("Add to playlist", str(exc))
        self.refresh_playlists()
        self.refresh()
        dup = len(rows) - n
        self.status.set(f"Added {n} song(s) to '{name}'" + (f" ({dup} already in it)" if dup else ""))

    def _my_playlist(self, action):
        pl = self._playlist_arg()
        if pl:
            return pl
        messagebox.showinfo(action, "Pick a playlist in the Playlist box first.")
        return None

    def remove_from_playlist(self, rows=None):
        pl = self._my_playlist("Remove from playlist")
        rows = rows if rows is not None else self._selected_rows()
        if not pl or not rows:
            return
        n = playlist_ops.remove_from_any_playlist(self.lib, pl, [r["id"] for r in rows])
        self.refresh_playlists()
        self.refresh()
        self.status.set(f"Removed {n} song(s) from '{pl}' (they stay in your library)")

    def rename_playlist(self, name=None):
        """Rename `name`, else the playlist open in the Playlist box. Returns the new name."""
        pl = name or self._my_playlist("Rename playlist")
        if not pl:
            return None
        new = self._ask_name("Rename playlist", pl)
        if not new or new == pl:
            return None
        try:
            playlist_ops.rename_any_playlist(self.lib, pl, new)
        except ValueError as exc:
            return messagebox.showerror("Rename playlist", str(exc))
        was_open = self.playlist.get() == pl
        self.refresh_playlists()
        if was_open:
            self.playlist.set(new)
        self.refresh()
        return new

    def delete_playlist(self, name=None):
        """Delete `name`, else the playlist open in the Playlist box, yours or imported, after asking; the dialog
        offers to move the files of the songs no other playlist has to the Recycle Bin too. Returns True if it went."""
        pl = name or self._playlist_arg()
        if not pl or self.lib.playlist_id(pl) is None:
            messagebox.showinfo("Delete playlist", "Open a playlist in the Playlist box first.\n\nSmart playlists "
                                "are deleted with the Smart playlists... button.")
            return False
        if self.busy:
            messagebox.showinfo("Delete playlist", "Wait for the task that is running to finish first: it may be "
                                "using this playlist.")
            return False
        own, shared = self.lib.playlist_files(pl)
        go, with_files = self._ask_delete_playlist(pl, own, shared)
        if not go:
            return False
        try:
            self.lib.delete_playlist(pl)
        except ValueError as exc:
            messagebox.showerror("Delete playlist", str(exc))
            return False
        self.refresh_playlists()
        self.refresh()
        self.status.set(f"Deleted the playlist '{pl}'; its songs stay in your library")
        if with_files and own:
            self._trash_files(own, done=f"Deleted the playlist '{pl}'")
        return True

    def _ask_delete_playlist(self, pl, own, shared):
        """The delete question, with a tick box for the files only this playlist has ({track id: file}) when there
        are any. Returns (delete?, its files too?)."""
        n = self.pl_info.get(pl, ("", 0))[1]
        text = f"Delete the playlist '{pl}'?\n\nIts {n} song(s) stay in your library."
        if not self.lib.is_manual(pl):
            text += " It was imported: importing it again brings it back."
        win = self._toplevel("Delete playlist", "")
        win.resizable(False, False)
        win.grab_set()
        ttk.Label(win, text=text, wraplength=460, justify="left").pack(anchor="w", padx=16, pady=(14, 8))
        files_too = tk.BooleanVar(win, value=False)
        if own:
            ttk.Checkbutton(win, variable=files_too, text=f"Also delete the files of the {len(own)} song(s) no other "
                            "playlist has").pack(anchor="w", padx=16)
            more = f" {shared} song(s) are in another playlist too and keep their files." if shared else ""
            ttk.Label(win, text=f"They go to the {files.BIN}; the songs stay in your library, as missing.{more}",
                      style="Dim.TLabel", wraplength=440).pack(anchor="w", padx=36, pady=(2, 0))
        answer = {"go": False}

        def delete():
            answer["go"] = True
            win.destroy()

        bar = ttk.Frame(win)
        bar.pack(fill="x", padx=16, pady=(14, 14))
        cancel = ttk.Button(bar, text="Cancel", width=9, command=win.destroy)
        cancel.pack(side="right")
        ttk.Button(bar, text="Delete", width=9, command=delete).pack(side="right", padx=6)
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Return>", lambda e: e.widget.invoke() if isinstance(e.widget, ttk.Button) else None)
        win.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        cancel.focus_set()  # deleting is never one key away
        win.ask = dict(delete=delete, files=files_too)  # lets tests answer it
        self._last_ask = win
        self.wait_window(win)
        return answer["go"], answer["go"] and files_too.get()

    def save_shown_as_playlist(self):
        if not self._shown:
            return messagebox.showinfo("Save as playlist", "The list is empty.")
        self._create_playlist(list(self._shown))

    def update_playlist(self, name=None):
        row = self._target_playlist(name)
        if not row:
            return
        name, url, source = row["name"], row["url"], row["source"]
        self.run_bg(f"Fetching '{name}' online",
                    lambda lib, log: sync.fetch_remote(url, source),
                    on_done=lambda res: self._update_dialog(name, url, res))

    def _update_dialog(self, name, url, remote):
        r_name, r_owner, tracks = remote
        d = sync.diff_playlist(self.lib, name, tracks)
        win = self._toplevel(f"Update '{name}'", "900x600")
        head = tk.StringVar()
        ttk.Label(win, textvariable=head, padding=6).pack(fill="x")
        boxes = {}
        for key, title in (("new", "New online (not in library)"), ("gone", "No longer in the online playlist"),
                           ("missing", "In library but no local file")):
            f = ttk.LabelFrame(win, text=title)
            f.pack(fill="both", expand=True, padx=6, pady=3)
            lb = self._listbox(f, height=6)
            lb.pack(fill="both", expand=True)
            boxes[key] = lb

        def fill():
            fmt = lambda t: f"{t['artist']} - {t['title']}" if t["artist"] else t["title"]
            for lb in boxes.values():
                lb.delete(0, "end")
            for t in d["new"]:
                boxes["new"].insert("end", fmt({"artist": t.get("artist", ""), "title": t["title"]}))
            for r in d["gone"]:
                boxes["gone"].insert("end", fmt(r))
            missing = self.lib.tracks(playlist=name, local=False)
            for r in missing:
                boxes["missing"].insert("end", fmt(r))
            for t in d["new"]:  # new ones are missing locally by definition
                boxes["missing"].insert("end", fmt({"artist": t.get("artist", ""), "title": t["title"]}) + "   (new)")
            head.set(f"Online: {d['remote_total']} tracks | In library: {d['library_total']} | "
                     f"New: {len(d['new'])} | Gone: {len(d['gone'])} | Missing locally: {len(missing) + len(d['new'])}")

        fill()
        remove = tk.BooleanVar(value=False)
        ttk.Checkbutton(win, text="Also remove songs that are no longer in the online playlist (songs stay in the library)",
                        variable=remove).pack(anchor="w", padx=8)
        bar = ttk.Frame(win, padding=6)
        bar.pack(fill="x")

        def apply():
            res = sync.apply_diff(self.lib, name, d, remove.get(), url=url, owner=r_owner)
            self.status.set(f"'{name}': added {res['added']}, removed {res['removed']}")
            d["new"], d["gone"] = [], ([] if remove.get() else d["gone"])
            self.refresh_playlists()
            self.refresh()
            fill()

        def scan_folder():
            folder = filedialog.askdirectory(title=f"Folder with the files of '{name}'", parent=win)
            if folder:
                res = files.scan_folder(self.lib, folder, add_orphans=False)
                self.status.set(f"Scanned {res['files']} files, matched {res['matched'] + res['fuzzy']}")
                self.refresh()
                fill()

        def dl_missing():
            apply()
            win.destroy()
            self.playlist.set(name)
            self.download()

        ttk.Button(bar, text="Apply (add new)", command=apply, style="Accent.TButton").pack(side="left", padx=3)
        ttk.Button(bar, text="Compare with folder...", command=scan_folder).pack(side="left", padx=3)
        ttk.Button(bar, text="Apply and download missing...", command=dl_missing).pack(side="left", padx=3)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right", padx=3)

    def smart_manager(self):
        win = self._toplevel("Smart playlists", "860x560")
        left = ttk.Frame(win, padding=8)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Saved", style="Dim.TLabel").pack(anchor="w")
        lb = self._listbox(left, width=28, exportselection=False)
        lb.pack(fill="y", expand=True)
        right = ttk.Frame(win, padding=8)
        right.pack(side="left", fill="both", expand=True)
        name_v, query_v = tk.StringVar(), tk.StringVar()
        ttk.Label(right, text="Name", style="Dim.TLabel").pack(anchor="w")
        ttk.Entry(right, textvariable=name_v).pack(fill="x", pady=(0, 8))
        ttk.Label(right, text="Query   (Help menu explains the terms)", style="Dim.TLabel").pack(anchor="w")
        qe = ttk.Entry(right, textvariable=query_v)
        qe.pack(fill="x")
        ttk.Label(right, text="Start from an example:", style="Dim.TLabel").pack(anchor="w", pady=(8, 2))
        preset = ttk.Combobox(right, state="readonly", values=[f"{n}   →   {q}" for n, q in PRESETS])
        preset.pack(fill="x")
        bar = ttk.Frame(right)
        bar.pack(side="bottom", fill="x", pady=(8, 0))
        result = tk.StringVar()
        ttk.Label(right, textvariable=result, style="Dim.TLabel", wraplength=480, justify="left").pack(anchor="w", pady=8)
        preview = self._listbox(right, height=12)
        preview.pack(fill="both", expand=True)

        def reload(select=None):
            lb.delete(0, "end")
            self._saved = [r["name"] for r in self.lib.smart_playlists()]
            for n in self._saved:
                lb.insert("end", n)
            if select in self._saved:
                lb.selection_set(self._saved.index(select))

        def test(*_):
            preview.delete(0, "end")
            q = query_v.get().strip()
            if not q:
                result.set("")
                return None
            try:
                rows = smart.run(self.lib, q)
            except ValueError as exc:
                result.set(f"✗ {exc}")
                return None
            result.set(f"✓ {len(rows)} track(s) match right now" + (" (first 200 shown)" if len(rows) > 200 else ""))
            for r in rows[:200]:
                preview.insert("end", _fmt(r))
            return rows

        def on_pick(_e=None):
            sel = lb.curselection()
            if sel:
                n = self._saved[sel[0]]
                name_v.set(n)
                query_v.set(self.lib.smart_query(n) or "")
                test()

        def on_preset(_e=None):
            i = preset.current()
            if i >= 0:
                name_v.set(name_v.get() or PRESETS[i][0])
                query_v.set(PRESETS[i][1])
                test()

        def save():
            n, q = name_v.get().strip(), query_v.get().strip()
            if not n or not q:
                return messagebox.showinfo("Smart playlists", "Give it a name and a query.", parent=win)
            if self.lib.playlist_id(n) is not None:
                return messagebox.showinfo("Smart playlists", "A regular playlist already has that name.", parent=win)
            if test() is None and result.get().startswith("✗"):
                return
            self.lib.save_smart(n, q)
            reload(n)
            self._update_playlist_values()
            self.status.set(f"Saved smart playlist '{n}'")

        def delete():
            n = name_v.get().strip()
            if n and self.lib.smart_query(n) and messagebox.askyesno("Delete", f"Delete smart playlist '{n}'?", parent=win):
                self.lib.delete_smart(n)
                name_v.set("")
                query_v.set("")
                reload()
                self._update_playlist_values()
                self.refresh()

        def show():
            n = name_v.get().strip()
            if n and self.lib.smart_query(n):
                self._update_playlist_values()
                self.playlist.set(SMART + n)
                self.refresh()
                win.destroy()

        lb.bind("<<ListboxSelect>>", on_pick)
        preset.bind("<<ComboboxSelected>>", on_preset)
        qe.bind("<Return>", test)
        ttk.Button(bar, text="Test", command=test).pack(side="left", padx=2)
        ttk.Button(bar, text="Save", command=save, style="Accent.TButton").pack(side="left", padx=2)
        ttk.Button(bar, text="Delete", command=delete).pack(side="left", padx=2)
        ttk.Button(bar, text="Show in library", command=show).pack(side="right", padx=2)
        reload()
