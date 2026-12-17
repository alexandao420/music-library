"""Downloading missing songs with yt-dlp: choosing them, the confirmation, and retrying the ones that failed."""
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import download as dl
from .. import smart
from . import table_copy
from .tree_sort import enable_tree_sorting


class Downloads:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _ask_dest(self):
        dest = filedialog.askdirectory(title="Download folder", initialdir=self.lib.get_setting("download_dir") or None)
        if dest:
            self.lib.set_setting("download_dir", dest)
        return dest

    def _missing_rows(self):
        """The songs of the shown list to download: those without a file, and those whose file was deleted or moved
        away since (the check that notices those may not have run yet)."""
        sm = self._smart_name()
        if sm:
            try:
                rows = smart.run_named(self.lib, sm)
            except ValueError:
                return []
        else:
            rows = self.lib.tracks(playlist=self._playlist_arg())
        return [r for r in rows if dl.is_missing(r)]

    def choose_tracks(self, rows, preselect=(), title="Choose songs to download", groups=None, header=None,
                      extra=(), exact=False, alt_label=None):
        """Modal list of `rows` where the user ticks the songs to keep; returns the chosen rows in list order,
        or None when the dialog is cancelled. `preselect` is a set of track ids that start selected (all when empty,
        unless `exact`). `groups` ({track id: playlist name}) adds a Folder / playlist column, and `extra` more
        columns as (heading, {track id: text}, width); `header` replaces the instruction line. `alt_label` adds a
        secondary confirm button that sets `self._last_chooser_alt = True` when clicked."""
        extra = ([("Folder / playlist", groups, 190)] if groups else []) + list(extra)
        win = self._toplevel(title, "680x520" if len(extra) < 2 else "960x520")
        win.grab_set()
        ttk.Label(win, text=(header + " " if header else "") + "Click songs to select them (Ctrl/Shift for several). "
                  "Only the selected ones are downloaded.", style="Dim.TLabel",
                  wraplength=640 if len(extra) < 2 else 920).pack(anchor="w", padx=12, pady=(10, 4))
        body = ttk.Frame(win)
        body.pack(fill="both", expand=True, padx=12, pady=4)
        cols = ("artist", "title") + tuple(f"extra{n}" for n in range(len(extra)))
        tv = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        tv.heading("artist", text="Artist")
        tv.heading("title", text="Title")
        tv.column("artist", width=170 if extra else 200)
        tv.column("title", width=270 if extra else 360)
        for n, (heading, _, width) in enumerate(extra):
            tv.heading(f"extra{n}", text=heading)
            tv.column(f"extra{n}", width=width)
        dl_headings = [("artist", "Artist"), ("title", "Title")] + [(f"extra{n}", h) for n, (h, _, _) in enumerate(extra)]
        enable_tree_sorting(tv, dl_headings)
        table_copy.enable_table_copy(tv, status_var=self.status, menu_factory=self._new_menu, bind_right_click=True)
        sb = ttk.Scrollbar(body, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        for r in rows:
            tv.insert("", "end", iid=str(r["id"]), values=(r["artist"] or "", r["title"]) + tuple(
                texts.get(r["id"], "") for _, texts, _ in extra))
        keep = [str(i) for i in preselect if tv.exists(str(i))]
        if not keep and not exact:
            keep = list(tv.get_children())
        tv.selection_set(keep)
        if keep:
            tv.see(keep[0])
        count = tk.StringVar()
        result = {"rows": None}
        self._last_chooser_alt = False
        alt_btn = None

        def update(_e=None):
            state = "normal" if tv.selection() else "disabled"
            count.set(f"{len(tv.selection())} of {len(rows)} selected")
            go.configure(state=state)
            if alt_btn is not None:
                alt_btn.configure(state=state)

        def ok(alt=False):
            sel = set(tv.selection())
            self._last_chooser_alt = bool(alt)
            result["rows"] = [r for r in rows if str(r["id"]) in sel]
            win.destroy()

        bar = ttk.Frame(win)
        bar.pack(fill="x", padx=12, pady=(4, 10))
        ttk.Button(bar, text="Select all", style="Side.TButton",
                   command=lambda: (tv.selection_set(tv.get_children()), update())).pack(side="left")
        ttk.Button(bar, text="Select none", style="Side.TButton",
                   command=lambda: (tv.selection_set(()), update())).pack(side="left", padx=6)
        ttk.Label(bar, textvariable=count, style="Dim.TLabel").pack(side="left", padx=10)
        ttk.Button(bar, text="Cancel", width=9, command=win.destroy).pack(side="right")
        go = ttk.Button(bar, text="Download", width=12, style="Accent.TButton", command=ok)
        go.pack(side="right", padx=6)
        if alt_label:
            alt_btn = ttk.Button(bar, text=alt_label, width=max(12, len(alt_label) + 2),
                                 command=lambda: ok(alt=True))
            alt_btn.pack(side="right", padx=(0, 6))
        tv.bind("<<TreeviewSelect>>", update)
        win.bind("<Escape>", lambda e: win.destroy())
        update()
        win.choose = dict(tree=tv, ok=ok, alt=(lambda: ok(alt=True)) if alt_label else None)
        self._last_chooser = win
        self.wait_window(win)
        return result["rows"]

    def download(self, rows=None):
        """Download missing songs. Without `rows` (menu / button) a chooser lists what is missing in the shown
        playlist; with `rows` (right-click on songs) exactly those are downloaded after a confirmation."""
        if rows is None:
            rows = self._missing_rows()
            if not rows:
                return messagebox.showinfo("Download", "Nothing is missing for this selection.")
            have = {str(r["id"]) for r in rows}
            pre = [i for i in self.tree.selection() if i in have]   # songs highlighted in the main list start ticked
            rows = self.choose_tracks(rows, pre)
        if not rows:
            return
        dest = self._ask_dest()
        if not dest:
            return
        if not self._confirm_download(len(rows), dest):
            return
        self.run_bg("Downloading", lambda lib, job: "ok %d, failed %d%s" % (
            lambda r: (r[0], len(r[1]), "\nFailures are saved - use Retry failed downloads." if r[1] else ""))(
            dl.download_missing(lib, dest, progress=job, failed_log=self.failed_log, rows=rows,
                                on_count=job.count, cancel=job.cancel)), cancellable=True)

    def _confirm_download(self, n, dest, folders=0, loose=False):
        """Ask before downloading `n` songs; a big batch gets a stronger warning that defaults to No."""
        where = f"into {folders} folders (one per playlist) under\n{dest}" if folders else f"into\n{dest}"
        note = ("\n\nLoose match is enabled: the first YouTube search result is accepted even if the title differs "
                "slightly.") if loose else ""
        if n <= dl.LARGE_DOWNLOAD:
            return messagebox.askyesno("Download", f"Download {n} selected track(s) as tagged mp3 {where}?{note}")
        gb = n * 6 / 1024
        return messagebox.askyesno(
            "Large download",
            f"This will download {n} songs {where}.{note}\n\n"
            f"That can take hours and roughly {gb:.0f} GB of disk space (about 6 MB per song). You can Cancel from the "
            f"status bar at any time; what has finished is kept and the rest can be resumed later.\n\nStart it?",
            icon="warning", default="no")

    def download_playlists(self, names):
        """Mass download: the missing songs of several playlists, each playlist in its own folder."""
        names = list(names)
        if not names:
            return messagebox.showinfo("Download playlists", "Highlight playlists in the Playlists tab first "
                                       "(Ctrl/Shift-click for several).")
        plan = dl.plan_playlists(self.lib, names)
        rows = [r for n in names for r in plan[n]]
        if not rows:
            return messagebox.showinfo("Download playlists", "Nothing is missing in these playlists.")
        groups = {r["id"]: n for n in names for r in plan[n]}
        used = len({n for n in names if plan[n]})
        rows = self.choose_tracks(rows, title="Download playlists", groups=groups,
                                  header=f"{len(rows)} missing songs in {used} playlist(s); each playlist gets its own "
                                         "folder (a song that is in two of them is downloaded once, into the first).")
        if not rows:
            return
        dest = self._ask_dest()
        if not dest:
            return
        chosen = {r["id"] for r in rows}
        folders = len({n for n in names if any(r["id"] in chosen for r in plan[n])})
        if not self._confirm_download(len(rows), dest, folders):
            return
        self.run_bg("Downloading playlists", lambda lib, job: "ok %d, failed %d%s" % (
            lambda r: (r[0], len(r[1]), "\nFailures are saved - use Retry failed downloads." if r[1] else ""))(
            dl.download_playlists(lib, dest, names, rows=rows, progress=job, failed_log=self.failed_log,
                                  on_count=job.count, cancel=job.cancel)), cancellable=True)

    def retry_failed(self):
        """Choose which of the songs that failed to download to try again. The list says where each one is and why it
        failed; the songs of the list shown (a playlist or smart playlist) start selected, or all of them when every
        song is shown. The failure list is the whole library's, kept until a song gets its file."""
        todo, _ = dl.failed_rows(self.lib, self.failed_log)
        if not todo:
            return messagebox.showinfo("Retry", "No failed downloads are waiting: every song that failed has a file "
                                       "now (or is no longer in the library).")
        rows = [r for r, _ in todo]
        why = {r["id"]: dl.failure_reason(e.get("error")) for r, e in todo}
        where = {r["id"]: ", ".join(n for n, _ in self.membership.get(r["id"], [])) or "-" for r in rows}
        shown = self._smart_name() or self._playlist_arg()
        header = f"{len(rows)} song(s) failed to download before."
        pre = ()
        if shown:
            try:
                ids = {r["id"] for r in (smart.run_named(self.lib, shown) if self._smart_name()
                                         else self.lib.tracks(playlist=shown))}
            except ValueError:
                ids = set()
            pre = [r["id"] for r in rows if r["id"] in ids]
            header += (f" {len(pre)} of them are in '{shown}' and start selected." if pre else
                       f" None of them is in '{shown}'; select the ones to try again.")
        self._last_chooser_alt = False
        chosen = self.choose_tracks(rows, pre, title="Retry failed downloads", header=header, exact=bool(shown),
                                    extra=[("Playlist", where, 180), ("Why it failed", why, 280)],
                                    alt_label="Download (loose)")
        if not chosen:
            return
        loose = bool(getattr(self, "_last_chooser_alt", False))
        dest = self._ask_dest()
        if not dest or not self._confirm_download(len(chosen), dest, loose=loose):
            return
        only = {r["id"] for r in chosen}
        label = "Retrying downloads (loose)" if loose else "Retrying downloads"
        self.run_bg(label, lambda lib, job: "ok %d, still failing %d" % (
            lambda r: (r[0], len(r[1])))(dl.retry_failed(lib, dest, self.failed_log, progress=job, on_count=job.count,
                                                         cancel=job.cancel, only=only, strict_match=not loose)),
                    cancellable=True)
