"""Preview & apply dialog for identifying and fixing wrong tags and filenames."""
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .. import fingerprint, tag_fixer


class FixTagsDialog:
    """Modal/non-blocking review dialog to inspect and apply tag/filename fixes."""

    def __init__(self, app, rows):
        self.app = app
        self.rows = [r for r in rows if r["local_path"]]
        self.proposals = []
        self.selected = {}  # iid -> bool
        self._cancel = None
        self._busy = False

        self.win = win = app._toplevel("Identify & fix tags and filenames", "1040x620")
        win.protocol("WM_DELETE_WINDOW", self._on_close)

        top = ttk.Frame(win, padding=(12, 10))
        top.pack(fill="x")

        # Options row 1: AcoustID + API key
        r1 = ttk.Frame(top)
        r1.pack(fill="x", pady=(0, 6))
        has_fp = bool(fingerprint.fpcalc_path())
        saved_key = app.lib.get_setting("acoustid_api_key", "") or ""
        self.use_acoustid = tk.BooleanVar(value=has_fp and bool(saved_key))
        cb_aid = ttk.Checkbutton(
            r1,
            text="Identify by audio (AcoustID / fpcalc)",
            variable=self.use_acoustid,
        )
        cb_aid.pack(side="left")
        if not has_fp:
            cb_aid.configure(state="disabled")
            ttk.Label(r1, text="(fpcalc not found)", style="Dim.TLabel").pack(side="left", padx=(6, 0))

        ttk.Label(r1, text="AcoustID API Key:", style="Dim.TLabel").pack(side="left", padx=(16, 4))
        self.api_key_var = tk.StringVar(value=saved_key)
        ttk.Entry(r1, textvariable=self.api_key_var, width=22).pack(side="left")
        ttk.Label(r1, text="(free at acoustid.org/new-application)", style="Dim.TLabel").pack(side="left", padx=(6, 0))

        # Options row 2: online + scope + Analyze button
        r2 = ttk.Frame(top)
        r2.pack(fill="x")
        self.use_online = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            r2,
            text="Search online metadata (iTunes / MusicBrainz)",
            variable=self.use_online,
        ).pack(side="left")

        self.scope_var = tk.StringVar(value="selected" if len(self.rows) < len(app.lib.tracks()) else "all")
        ttk.Label(r2, text=f"Tracks to scan: {len(self.rows)}", style="Dim.TLabel").pack(side="left", padx=(16, 8))

        self.analyze_btn = ttk.Button(r2, text="Analyze", style="Accent.TButton", command=self._start_analyze)
        self.analyze_btn.pack(side="right")
        self.cancel_btn = ttk.Button(r2, text="Cancel", style="Side.TButton", command=self._cancel_work, state="disabled")
        self.cancel_btn.pack(side="right", padx=(0, 6))

        # Status & progress
        self.status_var = tk.StringVar(value="Click Analyze to scan tags and filenames. Nothing is changed until you click Apply.")
        ttk.Label(win, textvariable=self.status_var, style="Dim.TLabel", padding=(12, 0, 12, 6)).pack(fill="x")

        # Preview table
        mid = ttk.Frame(win, padding=(12, 0))
        mid.pack(fill="both", expand=True)
        cols = ("apply", "cur_meta", "new_meta", "album_year", "cur_file", "new_file", "source")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse")
        specs = (
            ("apply", "Fix", 44, "center"),
            ("cur_meta", "Current Tag", 200, "w"),
            ("new_meta", "Suggested Tag", 210, "w"),
            ("album_year", "Album / Year", 155, "w"),
            ("cur_file", "Current File", 155, "w"),
            ("new_file", "New File", 165, "w"),
            ("source", "Source", 85, "center"),
        )
        for cid, title, width, anchor in specs:
            self.tree.heading(cid, text=title, anchor=anchor)
            self.tree.column(cid, width=width, anchor=anchor, stretch=(cid in ("cur_meta", "new_meta", "new_file")))
        ysb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="left", fill="y")
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_space)

        # Bottom controls
        bot = ttk.Frame(win, padding=(12, 10))
        bot.pack(fill="x")

        ttk.Button(bot, text="Select all", style="Side.TButton", command=lambda: self._select_all(True)).pack(side="left")
        ttk.Button(bot, text="Select none", style="Side.TButton", command=lambda: self._select_all(False)).pack(side="left", padx=(6, 14))

        self.write_tags_var = tk.BooleanVar(value=True)
        self.rename_var = tk.BooleanVar(value=True)
        self.cover_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bot, text="Write tags", variable=self.write_tags_var).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(bot, text="Embed cover", variable=self.cover_var).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(bot, text="Rename files", variable=self.rename_var).pack(side="left")

        self.apply_btn = ttk.Button(bot, text="Apply Selected", style="Accent.TButton", command=self._start_apply, state="disabled")
        self.apply_btn.pack(side="right")

    def _on_close(self):
        if self._cancel is not None:
            self._cancel.set()
        self.win.destroy()

    def _cancel_work(self):
        if self._cancel is not None:
            self._cancel.set()
            self.status_var.set("Cancelling...")

    def _set_busy(self, busy: bool):
        self._busy = busy
        state_idle = "disabled" if busy else "normal"
        self.analyze_btn.configure(state=state_idle)
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        if busy or not self.proposals:
            self.apply_btn.configure(state="disabled")
        else:
            self.apply_btn.configure(state="normal")

    def _start_analyze(self):
        if self._busy:
            return
        api_key = self.api_key_var.get().strip()
        if api_key != (self.app.lib.get_setting("acoustid_api_key", "") or ""):
            self.app.lib.set_setting("acoustid_api_key", api_key)
        if self.use_acoustid.get() and not api_key:
            messagebox.showinfo(
                "AcoustID API Key",
                "To identify tracks by audio fingerprint, paste a free AcoustID API Key "
                "(https://acoustid.org/new-application).\n\n"
                "Continuing with filename cleanup & online text search.",
                parent=self.win,
            )

        self._cancel = threading.Event()
        self._set_busy(True)
        self.tree.delete(*self.tree.get_children())
        self.proposals = []
        self.selected = {}

        use_aid = self.use_acoustid.get() and bool(api_key)
        use_on = self.use_online.get()
        rows = list(self.rows)
        cancel = self._cancel

        def worker():
            def on_prog(i, n, name):
                self.win.after(0, lambda i=i, n=n, name=name: self.status_var.set(f"Analyzing {i}/{n}: {name}"))

            props = tag_fixer.plan_fixes(
                rows,
                acoustid_key=api_key,
                use_acoustid=use_aid,
                use_online=use_on,
                on_progress=on_prog,
                cancel=cancel,
            )
            self.win.after(0, lambda: self._finish_analyze(props, cancel.is_set()))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_analyze(self, props, cancelled: bool):
        if not self.win.winfo_exists():
            return
        self.proposals = props
        self.selected = {}
        for idx, p in enumerate(props):
            iid = str(idx)
            self.selected[iid] = True
            cur_meta = f"{p['cur_artist'] or '?'} - {p['cur_title'] or '?'}"
            new_meta = f"{p['new_artist'] or '?'} - {p['new_title'] or '?'}"
            alb_yr = p["new_album"] + (f" ({p['new_year']})" if p["new_year"] else "")
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=("☑", cur_meta, new_meta, alb_yr, p["cur_filename"], p["new_filename"], p["source"]),
            )
        self._set_busy(False)
        prefix = "Cancelled. " if cancelled else ""
        self.status_var.set(f"{prefix}Found {len(props)} track(s) with suggested fixes. Click a row to toggle.")

    def _toggle_iid(self, iid: str):
        if iid not in self.selected:
            return
        self.selected[iid] = not self.selected[iid]
        vals = list(self.tree.item(iid, "values"))
        vals[0] = "☑" if self.selected[iid] else "☐"
        self.tree.item(iid, values=vals)

    def _on_tree_click(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            self._toggle_iid(iid)

    def _on_space(self, _event):
        for iid in self.tree.selection():
            self._toggle_iid(iid)

    def _select_all(self, value: bool):
        for iid in list(self.selected):
            self.selected[iid] = value
            vals = list(self.tree.item(iid, "values"))
            vals[0] = "☑" if value else "☐"
            self.tree.item(iid, values=vals)

    def _start_apply(self):
        if self._busy:
            return
        chosen = [self.proposals[int(iid)] for iid, on in self.selected.items() if on]
        if not chosen:
            return messagebox.showinfo("Fix tags", "Select at least one track to apply.", parent=self.win)

        self._cancel = threading.Event()
        self._set_busy(True)
        write_tags = self.write_tags_var.get()
        rename_files = self.rename_var.get()
        fetch_cover = self.cover_var.get()
        cancel = self._cancel

        def worker():
            def on_prog(i, n, name):
                self.win.after(0, lambda i=i, n=n, name=name: self.status_var.set(f"Applying {i}/{n}: {name}"))

            res = tag_fixer.apply_fixes(
                self.app.lib,
                chosen,
                write_tags=write_tags,
                rename_files=rename_files,
                fetch_cover=fetch_cover,
                on_progress=on_prog,
                cancel=cancel,
            )
            self.win.after(0, lambda: self._finish_apply(res))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_apply(self, res: dict):
        if not self.win.winfo_exists():
            return
        self._set_busy(False)
        self.app.refresh()
        self.app.show_detail()
        msg = (
            f"Updated {res['applied']} track(s) in library.\n"
            f"Tags written: {res['tags_written']}\n"
            f"Files renamed: {res['renamed']}"
        )
        if res["failed"]:
            sample = "\n".join(f"• {name}: {err}" for name, err in res["failed"][:8])
            msg += f"\n\nFailed ({len(res['failed'])}):\n{sample}"
        self.status_var.set(f"Done: {res['applied']} updated, {res['renamed']} renamed.")
        messagebox.showinfo("Fix tags & filenames", msg, parent=self.win)
