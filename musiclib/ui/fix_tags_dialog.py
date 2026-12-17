"""Preview & apply dialog for identifying and fixing wrong tags and filenames."""
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import fingerprint, tag_fixer, theme, tool_history
from ..services import fix_scope, folder_cleanup
from . import table_copy
from .tree_sort import enable_tree_sorting
from ..db import Library


class FixTagsDialog:
    """Modal/non-blocking review dialog to inspect and apply tag/filename fixes."""

    def __init__(self, app, rows, *, explicit_rows=False):
        self.app = app
        self._explicit_rows = explicit_rows
        self._selected_pool = [r for r in rows if r["local_path"]]
        self._all_local_pool = [r for r in app.lib.tracks(local=True) if r["local_path"]]
        self._view_pool = [r for r in getattr(app, "_shown", ()) if r["local_path"]]
        self._missing_pool = [r for r in self._all_local_pool if fix_scope.has_missing_metadata(r)]
        self._folder_path = folder_cleanup.infer_music_root(app.lib)
        self.rows = list(self._selected_pool or self._all_local_pool)
        self.proposals = []
        self.selected = {}  # iid -> bool
        self._cancel = None
        self._pause = None
        self._busy = False
        self._mode = "idle"
        self._in_background = False

        self.win = win = app._toplevel("Identify & fix tags and filenames", "1180x680")
        try:
            win.transient("")  # allow independent minimize and placing behind the main window
        except tk.TclError:
            pass
        win.minsize(920, 520)
        win.resizable(True, True)
        win.protocol("WM_DELETE_WINDOW", self._on_close)

        top = ttk.Frame(win, padding=(12, 10))
        top.pack(fill="x")

        # Scope row 0: choose which songs to analyze/fix
        r0 = ttk.Frame(top)
        r0.pack(fill="x", pady=(0, 6))
        ttk.Label(r0, text="Scope:", style="Dim.TLabel").pack(side="left", padx=(0, 4))

        self._scope_options = [
            ("selected", f"Selected songs ({len(self._selected_pool)})"),
            ("view", f"Current view / filter ({len(self._view_pool)})"),
            ("playlist", "Playlist..."),
            ("missing_meta", f"Missing metadata ({len(self._missing_pool)})"),
            ("folder", "Folder..."),
            ("all", f"Entire library ({len(self._all_local_pool)})"),
        ]
        self._label_to_scope = {lbl: key for key, lbl in self._scope_options}
        self._scope_to_label = {key: lbl for key, lbl in self._scope_options}

        default_key = fix_scope.choose_default_scope(
            selected_count=len(self._selected_pool),
            view_count=len(self._view_pool),
            total_local_count=len(self._all_local_pool),
            explicit_rows=self._explicit_rows,
        )
        self.scope_var = tk.StringVar(value=self._scope_to_label[default_key])
        self.scope_cb = ttk.Combobox(
            r0,
            textvariable=self.scope_var,
            values=[lbl for _k, lbl in self._scope_options],
            state="readonly",
            width=28,
        )
        self.scope_cb.pack(side="left", padx=(0, 6))

        pl_names = [r["name"] for r in app.lib.playlist_summaries()]
        active_pl = app.playlist.get() if hasattr(app, "playlist") and app.playlist.get() in pl_names else (pl_names[0] if pl_names else "")
        self.scope_playlist_var = tk.StringVar(value=active_pl)
        self.scope_playlist_cb = ttk.Combobox(
            r0,
            textvariable=self.scope_playlist_var,
            values=pl_names,
            state="readonly",
            width=24,
        )
        self.scope_folder_var = tk.StringVar(value=self._folder_path)
        self.scope_folder_entry = ttk.Entry(r0, textvariable=self.scope_folder_var, width=30)
        self.scope_browse_btn = ttk.Button(r0, text="Browse...", style="Side.TButton", command=self._browse_scope_folder)

        self.scope_var.trace_add("write", lambda *_: self._apply_scope())
        self.scope_playlist_var.trace_add("write", lambda *_: self._apply_scope())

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

        # Options row 2: online + scope + batch
        r2 = ttk.Frame(top)
        r2.pack(fill="x", pady=(0, 6))
        self.use_online = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            r2,
            text="Search online metadata (iTunes / MusicBrainz)",
            variable=self.use_online,
        ).pack(side="left")

        ttk.Label(r2, text="Scan:", style="Dim.TLabel").pack(side="left", padx=(12, 4))
        self.scan_scope_var = tk.StringVar(value="Unchecked only")
        self.scan_scope_var.trace_add("write", lambda *_: self._refresh_pending_label())
        ttk.Combobox(
            r2,
            textvariable=self.scan_scope_var,
            values=("Unchecked only", "Unverified only", "Unmatched only", "Matched only", "All tracks"),
            state="readonly",
            width=15,
        ).pack(side="left", padx=(0, 6))

        ttk.Label(r2, text="Batch:", style="Dim.TLabel").pack(side="left", padx=(6, 4))
        self.limit_var = tk.StringVar(value="All")
        ttk.Combobox(
            r2,
            textvariable=self.limit_var,
            values=("All", "50", "100", "250", "500", "1000"),
            state="readonly",
            width=6,
        ).pack(side="left", padx=(0, 8))

        # Action row 3: counters on left, all action buttons clearly visible on right
        r3 = ttk.Frame(top)
        r3.pack(fill="x")
        self.pending_var = tk.StringVar()
        ttk.Label(r3, textvariable=self.pending_var, style="Dim.TLabel").pack(side="left")

        self.analyze_btn = ttk.Button(r3, text="Analyze", style="Accent.TButton", command=self._start_analyze)
        self.analyze_btn.pack(side="right")
        self.autofix_btn = ttk.Button(r3, text="Auto-fix all", style="Side.TButton", command=self._start_autofix)
        self.autofix_btn.pack(side="right", padx=(0, 6))
        self.cancel_btn = ttk.Button(r3, text="Cancel", style="Side.TButton", command=self._cancel_work, state="disabled")
        self.cancel_btn.pack(side="right", padx=(0, 6))
        self.pause_btn = ttk.Button(r3, text="Pause", style="Side.TButton", command=self._toggle_pause, state="disabled")
        self.pause_btn.pack(side="right", padx=(0, 6))
        ttk.Button(r3, text="Reset history", style="Side.TButton", command=self._reset_history).pack(side="right", padx=(0, 6))
        ttk.Button(r3, text="Match report...", style="Side.TButton", command=self.app.open_match_report).pack(side="right", padx=(0, 10))
        self._apply_scope(initial=True)

        # Status & progress
        self.status_var = tk.StringVar(value="Click Analyze to scan tags and filenames. Nothing is changed until you click Apply.")
        self.status_var.trace_add("write", lambda *_: self._sync_bg_status())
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
            ("source", "Source", 160, "w"),
        )
        for cid, title, width, anchor in specs:
            self.tree.heading(cid, text=title, anchor=anchor)
            self.tree.column(cid, width=width, anchor=anchor, stretch=(cid in ("cur_meta", "new_meta", "new_file")))
        enable_tree_sorting(self.tree, [(cid, title) for cid, title, _w, _a in specs])
        ysb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="left", fill="y")
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_space)
        table_copy.enable_table_copy(self.tree, status_var=self.app.status, menu_factory=self.app._new_menu, bind_right_click=True)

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
        self.bg_btn = ttk.Button(bot, text="Run in background", style="Side.TButton", command=self.send_to_background)
        self.bg_btn.pack(side="right", padx=(0, 8))

    def _sync_bg_status(self):
        if not self._in_background:
            return
        msg = self.status_var.get()
        if msg:
            prefix = "Tag Fixer (background): " if self._busy else "Tag Fixer: "
            self.app.status.set(prefix + msg)
        if hasattr(self.app, "_set_bg_fix_button"):
            btn_label = "Show Tag Fixer (running)" if self._busy else "Show Tag Fixer (done)"
            self.app._set_bg_fix_button(True, label=btn_label)

    def send_to_background(self):
        """Hide the dialog while keeping any active scan/auto-fix running in the background."""
        self._in_background = True
        self.win.withdraw()
        self._sync_bg_status()
        if not self._busy:
            self.app.status.set("Tag Fixer minimized to background. Click 'Show Tag Fixer' to reopen.")
            if hasattr(self.app, "_set_bg_fix_button"):
                self.app._set_bg_fix_button(True, label="Show Tag Fixer")

    def bring_to_front(self):
        """Restore the dialog from background and focus it."""
        self._in_background = False
        if hasattr(self.app, "_set_bg_fix_button"):
            self.app._set_bg_fix_button(False)
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def _on_close(self):
        if self._busy:
            choice = messagebox.askyesnocancel(
                "Identify & fix tags and filenames",
                "A scan or auto-fix is still running.\n\n"
                "Yes = Keep running in the background\n"
                "No = Cancel and close\n"
                "Cancel = Stay open",
                parent=self.win,
            )
            if choice is None:
                return
            if choice is True:
                self.send_to_background()
                return
        if self._cancel is not None:
            self._cancel.set()
        self._in_background = False
        if hasattr(self.app, "_set_bg_fix_button"):
            self.app._set_bg_fix_button(False)
        if getattr(self.app, "_fix_tags_dialog", None) is self:
            self.app._fix_tags_dialog = None
        self.win.destroy()

    def _browse_scope_folder(self):
        if self._busy:
            return
        chosen = filedialog.askdirectory(
            title="Select folder to fix tags",
            initialdir=self.scope_folder_var.get() or None,
            parent=self.win,
        )
        if chosen:
            self.scope_folder_var.set(chosen)
            self._apply_scope()

    def _apply_scope(self, initial=False):
        if self._busy and not initial:
            return
        scope_key = self._label_to_scope.get(self.scope_var.get(), "all")
        self.scope_playlist_cb.pack_forget()
        self.scope_folder_entry.pack_forget()
        self.scope_browse_btn.pack_forget()
        if scope_key == "playlist":
            self.scope_playlist_cb.pack(side="left", padx=(0, 6))
        elif scope_key == "folder":
            self.scope_folder_entry.pack(side="left", padx=(0, 4))
            self.scope_browse_btn.pack(side="left", padx=(0, 6))

        self.rows = fix_scope.resolve_scope_rows(
            self.app.lib,
            scope_key,
            selected_rows=self._selected_pool,
            view_rows=self._view_pool,
            playlist_name=self.scope_playlist_var.get(),
            folder_path=self.scope_folder_var.get().strip(),
            all_local_rows=self._all_local_pool,
        )
        if not initial:
            self.proposals.clear()
            self.selected.clear()
            self.tree.delete(*self.tree.get_children())
            self.status_var.set(f"Scope changed: {len(self.rows)} track(s) ready. Click Analyze.")
        self._refresh_pending_label()

    def _refresh_pending_label(self):
        smap = tool_history.status_map(self.app.lib, "fix_tags")
        n_ver = sum(1 for r in self.rows if smap.get(int(r["id"]), "").startswith("verified:"))
        n_unm = sum(1 for r in self.rows if smap.get(int(r["id"])) == "unmatched")
        scope = self.scan_scope_var.get()
        if scope == "Unchecked only":
            pending = sum(1 for r in self.rows if int(r["id"]) not in smap)
        elif scope == "Unverified only":
            pending = sum(1 for r in self.rows if not smap.get(int(r["id"]), "").startswith("verified:"))
        elif scope == "Unmatched only":
            pending = n_unm
        elif scope == "Matched only":
            pending = n_ver
        else:
            pending = len(self.rows)
        self.pending_var.set(f"Pending: {pending}/{len(self.rows)} · Verified: {n_ver} · Unmatched: {n_unm}")

    def _reset_history(self):
        if self._busy:
            return
        n = tool_history.clear_history(self.app.lib, "fix_tags")
        self._clear_all_resume_cursors()
        self._refresh_pending_label()
        self.status_var.set(f"Cleared history for {n} track(s). All {len(self.rows)} tracks are pending again.")

    @staticmethod
    def _resume_key(scope: str) -> str:
        return "fix_tags_resume:" + scope.strip().lower().replace(" ", "_")

    def _clear_all_resume_cursors(self):
        for sc in ("Unchecked only", "Unverified only", "Unmatched only", "Matched only", "All tracks"):
            self.app.lib.set_setting(self._resume_key(sc), None)

    def _apply_resume_cursor(self, rows: list, scope: str, title: str):
        raw = self.app.lib.get_setting(self._resume_key(scope), "") or ""
        try:
            last_id = int(str(raw).strip())
        except (TypeError, ValueError):
            return rows
        ids = [int(r["id"]) for r in rows]
        if last_id not in ids:
            return rows
        remaining = rows[ids.index(last_id) + 1 :]
        if not remaining:
            return rows
        choice = messagebox.askyesnocancel(
            title,
            f"A previous run stopped partway through '{scope}'.\n\n"
            f"Resume from where you stopped ({len(remaining)} of {len(rows)} remaining)?\n\n"
            "Yes = Resume\n"
            "No = Start from the beginning\n"
            "Cancel = Abort",
            parent=self.win,
        )
        if choice is None:
            return None
        if choice:
            return remaining
        self.app.lib.set_setting(self._resume_key(scope), None)
        return rows

    def _toggle_pause(self):
        if not self._busy or self._pause is None:
            return
        if self._pause.is_set():
            self._pause.clear()
            self.pause_btn.configure(text="Pause")
            self.status_var.set(f"Resumed ({len(self.proposals)} found)...")
        else:
            self._pause.set()
            self.pause_btn.configure(text="Resume")
            self.status_var.set(f"Paused ({len(self.proposals)} found). Click Resume to continue or Apply Selected.")

    def _cancel_work(self):
        if self._pause is not None:
            self._pause.clear()
        if self._cancel is not None:
            self._cancel.set()
            self.status_var.set("Cancelling...")

    def _set_busy(self, busy: bool, *, applying: bool = False):
        self._busy = busy
        state_idle = "disabled" if busy else "normal"
        self.analyze_btn.configure(state=state_idle)
        self.scope_cb.configure(state="disabled" if busy else "readonly")
        self.scope_playlist_cb.configure(state="disabled" if busy else "readonly")
        self.scope_browse_btn.configure(state=state_idle)
        self.autofix_btn.configure(state=state_idle)
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        self.pause_btn.configure(state="normal" if (busy and not applying) else "disabled", text="Pause")
        if applying or not self.proposals:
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

        rows = list(self.rows)
        scope = self.scan_scope_var.get()
        if scope == "Unchecked only":
            rows = tool_history.filter_unseen(self.app.lib, "fix_tags", rows)
        elif scope == "Unverified only":
            rows = tool_history.filter_unverified(self.app.lib, "fix_tags", rows)
        elif scope == "Unmatched only":
            rows = tool_history.filter_unmatched(self.app.lib, "fix_tags", rows)
        elif scope == "Matched only":
            rows = tool_history.filter_matched(self.app.lib, "fix_tags", rows)
        rows = self._apply_resume_cursor(rows, scope, "Identify & fix tags")
        if rows is None:
            return
        lim_txt = self.limit_var.get().strip()
        if lim_txt.isdigit():
            rows = rows[: int(lim_txt)]
        if not rows:
            messagebox.showinfo(
                "Identify & fix tags",
                "No tracks match the current Scan filter.\nSwitch Scan to 'Unverified only' or 'All tracks', or click 'Reset history'.",
                parent=self.win,
            )
            return

        self._cancel = threading.Event()
        self._pause = threading.Event()
        self._mode = "analyze"
        self._set_busy(True)
        self.tree.delete(*self.tree.get_children())
        self.proposals = []
        self.selected = {}

        use_aid = self.use_acoustid.get() and bool(api_key)
        use_on = self.use_online.get()
        cancel = self._cancel
        pause = self._pause
        db_path = self.app.db_path

        all_row_ids = {int(r["id"]) for r in self.rows}

        resume_key = self._resume_key(scope)

        def worker():
            status_buf = []
            last_rid = [None]
            wlib = Library(db_path)
            live_smap = tool_history.status_map(wlib, "fix_tags")
            counts = {
                "total": len(all_row_ids),
                "seen": sum(1 for rid in all_row_ids if rid in live_smap),
                "ver": sum(1 for rid in all_row_ids if live_smap.get(rid, "").startswith("verified:")),
                "unm": sum(1 for rid in all_row_ids if live_smap.get(rid) == "unmatched"),
            }

            def flush_checked():
                if status_buf:
                    tool_history.mark_statuses(wlib, "fix_tags", status_buf)
                    status_buf.clear()
                if last_rid[0] is not None:
                    wlib.set_setting(resume_key, str(last_rid[0]))

            def _push_live_counts(total, seen, ver, unm):
                if not self.win.winfo_exists():
                    return
                sc = self.scan_scope_var.get()
                if sc == "Unchecked only":
                    pend = total - seen
                elif sc == "Unverified only":
                    pend = total - ver
                elif sc == "Unmatched only":
                    pend = unm
                elif sc == "Matched only":
                    pend = ver
                else:
                    pend = total
                self.pending_var.set(f"Pending: {pend}/{total} · Verified: {ver} · Unmatched: {unm}")

            def on_prog(i, n, name):
                if cancel.is_set():
                    return
                self.win.after(
                    0,
                    lambda i=i, n=n, name=name: self.status_var.set(
                        f"Analyzing {i}/{n} ({len(self.proposals)} found): {name}"
                    ),
                )

            def on_prop(prop):
                if cancel.is_set():
                    return
                self.win.after(0, lambda p=prop: self._append_proposal(p))

            def on_status(tid, st):
                rid = int(tid)
                if rid in all_row_ids:
                    old_st = live_smap.get(rid)
                    if old_st is None:
                        counts["seen"] += 1
                    elif old_st.startswith("verified:"):
                        counts["ver"] -= 1
                    elif old_st == "unmatched":
                        counts["unm"] -= 1
                    live_smap[rid] = st
                    if st.startswith("verified:"):
                        counts["ver"] += 1
                    elif st == "unmatched":
                        counts["unm"] += 1
                    self.win.after(
                        0,
                        lambda t=counts["total"], s=counts["seen"], v=counts["ver"], u=counts["unm"]: _push_live_counts(t, s, v, u),
                    )
                last_rid[0] = rid
                status_buf.append((tid, st))
                if len(status_buf) >= 5 or pause.is_set() or cancel.is_set():
                    flush_checked()

            try:
                tag_fixer.plan_fixes(
                    rows,
                    acoustid_key=api_key,
                    use_acoustid=use_aid,
                    use_online=use_on,
                    on_progress=on_prog,
                    on_proposal=on_prop,
                    on_status=on_status,
                    cancel=cancel,
                    pause=pause,
                )
            except Exception as exc:
                self.win.after(0, lambda exc=exc: self._worker_error("Analyze failed", exc))
                return
            finally:
                try:
                    if not cancel.is_set():
                        last_rid[0] = None
                        wlib.set_setting(resume_key, None)
                    flush_checked()
                finally:
                    wlib.close()
            self.win.after(0, lambda: self._finish_analyze(cancel.is_set()))

        threading.Thread(target=worker, daemon=True).start()

    def _worker_error(self, title: str, exc: Exception):
        if not self.win.winfo_exists():
            return
        self._set_busy(False)
        self.status_var.set(f"{title}: {exc}")
        messagebox.showerror(title, str(exc), parent=self.win)

    def _append_proposal(self, p: dict):
        if not self.win.winfo_exists():
            return
        idx = len(self.proposals)
        self.proposals.append(p)
        iid = str(idx)
        self.selected[iid] = True
        cur_meta = f"{p['cur_artist'] or '?'} - {p['cur_title'] or '?'}"
        new_meta = f"{p['new_artist'] or '?'} - {p['new_title'] or '?'}"
        alb_yr = p["new_album"] + (f" ({p['new_year']})" if p["new_year"] else "")
        self.tree.insert(
            "",
            "end",
            iid=iid,
            values=("☑", cur_meta, new_meta, alb_yr, p["cur_filename"], p["new_filename"], f"{p.get('changes', '')} ({p['source']})"),
        )
        self.apply_btn.configure(state="normal")


    def _start_autofix(self):
        if self._busy:
            return
        api_key = self.api_key_var.get().strip()
        if api_key != (self.app.lib.get_setting("acoustid_api_key", "") or ""):
            self.app.lib.set_setting("acoustid_api_key", api_key)

        rows = list(self.rows)
        scope = self.scan_scope_var.get()
        if scope == "Unchecked only":
            rows = tool_history.filter_unseen(self.app.lib, "fix_tags", rows)
        elif scope == "Unverified only":
            rows = tool_history.filter_unverified(self.app.lib, "fix_tags", rows)
        elif scope == "Unmatched only":
            rows = tool_history.filter_unmatched(self.app.lib, "fix_tags", rows)
        elif scope == "Matched only":
            rows = tool_history.filter_matched(self.app.lib, "fix_tags", rows)
        rows = self._apply_resume_cursor(rows, scope, "Auto-fix all")
        if rows is None:
            return
        lim_txt = self.limit_var.get().strip()
        if lim_txt.isdigit():
            rows = rows[: int(lim_txt)]
        if not rows:
            messagebox.showinfo(
                "Auto-fix all",
                "No tracks match the current Scan filter.\nSwitch Scan to 'Unverified only' or 'All tracks', or click 'Reset history'.",
                parent=self.win,
            )
            return

        if not messagebox.askyesno(
            "Auto-fix all",
            f"Analyze and automatically apply high-confidence fixes to {len(rows)} track(s)?\n\n"
            "• Automatic database backup is created first\n"
            "• Progress is saved as it runs (safe to Pause or Cancel anytime)",
            parent=self.win,
        ):
            return

        self._cancel = threading.Event()
        self._pause = threading.Event()
        self._mode = "autofix"
        self._set_busy(True)
        self.tree.delete(*self.tree.get_children())
        self.proposals = []
        self.selected = {}

        use_aid = self.use_acoustid.get() and bool(api_key)
        use_on = self.use_online.get()
        write_tags = self.write_tags_var.get()
        rename_files = self.rename_var.get()
        fetch_cover = self.cover_var.get()
        cancel = self._cancel
        pause = self._pause
        db_path = self.app.db_path
        all_row_ids = {int(r["id"]) for r in self.rows}

        resume_key = self._resume_key(scope)

        def worker():
            status_buf = []
            last_rid = [None]
            fixed_count = [0]
            wlib = Library(db_path)
            live_smap = tool_history.status_map(wlib, "fix_tags")
            counts = {
                "total": len(all_row_ids),
                "seen": sum(1 for rid in all_row_ids if rid in live_smap),
                "ver": sum(1 for rid in all_row_ids if live_smap.get(rid, "").startswith("verified:")),
                "unm": sum(1 for rid in all_row_ids if live_smap.get(rid) == "unmatched"),
            }

            def flush_checked():
                if status_buf:
                    tool_history.mark_statuses(wlib, "fix_tags", status_buf)
                    status_buf.clear()
                if last_rid[0] is not None:
                    wlib.set_setting(resume_key, str(last_rid[0]))

            def _push_live_counts(total, seen, ver, unm):
                if not self.win.winfo_exists():
                    return
                sc = self.scan_scope_var.get()
                if sc == "Unchecked only":
                    pend = total - seen
                elif sc == "Unverified only":
                    pend = total - ver
                elif sc == "Unmatched only":
                    pend = unm
                elif sc == "Matched only":
                    pend = ver
                else:
                    pend = total
                self.pending_var.set(f"Pending: {pend}/{total} · Verified: {ver} · Unmatched: {unm}")

            def on_prog(i, n, name):
                if cancel.is_set():
                    return
                self.win.after(
                    0,
                    lambda i=i, n=n, name=name, fc=fixed_count[0]: self.status_var.set(
                        f"Auto-fixing {i}/{n} ({fc} fixed): {name}"
                    ),
                )

            def on_fixed(prop, _detail):
                fixed_count[0] += 1
                self.win.after(0, lambda p=prop: self._append_autofixed(p))
                if fixed_count[0] % 25 == 0:
                    self.win.after(0, self.app.refresh)

            def on_status(tid, st):
                rid = int(tid)
                if rid in all_row_ids:
                    old_st = live_smap.get(rid)
                    if old_st is None:
                        counts["seen"] += 1
                    elif old_st.startswith("verified:"):
                        counts["ver"] -= 1
                    elif old_st == "unmatched":
                        counts["unm"] -= 1
                    live_smap[rid] = st
                    if st.startswith("verified:"):
                        counts["ver"] += 1
                    elif st == "unmatched":
                        counts["unm"] += 1
                    self.win.after(
                        0,
                        lambda t=counts["total"], s=counts["seen"], v=counts["ver"], u=counts["unm"]: _push_live_counts(t, s, v, u),
                    )
                last_rid[0] = rid
                status_buf.append((tid, st))
                if len(status_buf) >= 5 or pause.is_set() or cancel.is_set():
                    flush_checked()

            try:
                res = tag_fixer.auto_fix_tracks(
                    wlib,
                    rows,
                    acoustid_key=api_key,
                    use_acoustid=use_aid,
                    use_online=use_on,
                    write_tags=write_tags,
                    rename_files=rename_files,
                    fetch_cover=fetch_cover,
                    on_progress=on_prog,
                    on_fixed=on_fixed,
                    on_status=on_status,
                    cancel=cancel,
                    pause=pause,
                )
            except Exception as exc:
                self.win.after(0, lambda exc=exc: self._worker_error("Auto-fix failed", exc))
                return
            finally:
                try:
                    if not cancel.is_set():
                        last_rid[0] = None
                        wlib.set_setting(resume_key, None)
                    flush_checked()
                finally:
                    wlib.close()
            self.win.after(0, lambda: self._finish_autofix(res))

        threading.Thread(target=worker, daemon=True).start()

    def _append_autofixed(self, p: dict):
        if not self.win.winfo_exists():
            return
        idx = len(self.proposals)
        self.proposals.append(p)
        iid = str(idx)
        cur_meta = f"{p['cur_artist'] or '?'} - {p['cur_title'] or '?'}"
        new_meta = f"{p['new_artist'] or '?'} - {p['new_title'] or '?'}"
        alb_yr = p["new_album"] + (f" ({p['new_year']})" if p["new_year"] else "")
        self.tree.insert(
            "",
            "end",
            iid=iid,
            values=("✔", cur_meta, new_meta, alb_yr, p["cur_filename"], p["new_filename"], f"{p.get('changes', '')} ({p['source']})"),
        )

    def _finish_autofix(self, res: dict):
        if not self.win.winfo_exists():
            return
        self._mode = "idle"
        row_ids = {int(r["id"]) for r in self.rows}
        self.rows = [r for r in self.app.lib.tracks(local=True) if int(r["id"]) in row_ids]
        self._refresh_pending_label()
        self._set_busy(False)
        self.apply_btn.configure(state="disabled")
        self.app.refresh()
        self.app.show_detail()
        prefix = "Cancelled. " if res.get("cancelled") else ""
        summary_line = (
            f"{prefix}Auto-fixed {res['applied']}/{res['analyzed']} track(s): "
            f"{res['tags_written']} tagged, {res['renamed']} renamed."
        )
        self.status_var.set(summary_line)
        self.app.status.set(summary_line)
        self._show_summary(tag_fixer.format_fix_summary(res))

    def _finish_analyze(self, cancelled: bool):
        if not self.win.winfo_exists() or self._mode != "analyze":
            return
        self._mode = "idle"
        self._set_busy(False)
        self._refresh_pending_label()
        prefix = "Cancelled. " if cancelled else ""
        self.status_var.set(f"{prefix}Found {len(self.proposals)} track(s) with suggested fixes. Click a row to toggle.")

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
        if self._busy and self._cancel is not None:
            # Stop ongoing analyze scan so we can safely apply selected partial results
            self._cancel.set()
            self._busy = False
        chosen = [self.proposals[int(iid)] for iid, on in self.selected.items() if on]
        if not chosen:
            return messagebox.showinfo("Fix tags", "Select at least one track to apply.", parent=self.win)

        self._mode = "apply"
        self._cancel = threading.Event()
        self._set_busy(True, applying=True)
        write_tags = self.write_tags_var.get()
        rename_files = self.rename_var.get()
        fetch_cover = self.cover_var.get()
        cancel = self._cancel

        db_path = self.app.db_path

        def worker():
            def on_prog(i, n, name):
                self.win.after(0, lambda i=i, n=n, name=name: self.status_var.set(f"Applying {i}/{n}: {name}"))

            lib = Library(db_path)
            try:
                res = tag_fixer.apply_fixes(
                    lib,
                    chosen,
                    write_tags=write_tags,
                    rename_files=rename_files,
                    fetch_cover=fetch_cover,
                    on_progress=on_prog,
                    cancel=cancel,
                )
            except Exception as exc:
                self.win.after(0, lambda exc=exc: self._worker_error("Apply failed", exc))
                return
            finally:
                lib.close()
            self.win.after(0, lambda: self._finish_apply(res))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_apply(self, res: dict):
        if not self.win.winfo_exists():
            return
        self._mode = "idle"
        done_ids = {d.get("track_id") for d in res.get("details") or []}
        if done_ids:
            remaining = []
            for p in self.proposals:
                if p["track_id"] not in done_ids:
                    remaining.append(p)
            self.proposals = remaining
            self.tree.delete(*self.tree.get_children())
            self.selected = {}
            for idx, p in enumerate(self.proposals):
                iid = str(idx)
                self.selected[iid] = True
                cur_meta = f"{p['cur_artist'] or '?'} - {p['cur_title'] or '?'}"
                new_meta = f"{p['new_artist'] or '?'} - {p['new_title'] or '?'}"
                alb_yr = p["new_album"] + (f" ({p['new_year']})" if p["new_year"] else "")
                self.tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=("☑", cur_meta, new_meta, alb_yr, p["cur_filename"], p["new_filename"], f"{p.get('changes', '')} ({p['source']})"),
                )

        # Refresh cached rows in this dialog from DB so re-analyzing sees updated tags & paths
        row_ids = {int(r["id"]) for r in self.rows}
        self.rows = [r for r in self.app.lib.tracks(local=True) if int(r["id"]) in row_ids]
        self._refresh_pending_label()
        self._set_busy(False)
        self.app.refresh()
        self.app.show_detail()
        summary_line = f"Fixed {res['applied']} track(s): {res['tags_written']} tagged, {res['renamed']} renamed."
        self.status_var.set(summary_line)
        self.app.status.set(summary_line)
        self._show_summary(tag_fixer.format_fix_summary(res))

    def _show_summary(self, summary_text: str):
        p = self.app.p
        dlg = self.app._toplevel("Fix tags & filenames — Summary", "760x480")
        dlg.transient(self.win)
        ttk.Label(dlg, text="Changes completed", style="Title.TLabel", padding=(12, 10, 12, 4)).pack(anchor="w")
        wrap = ttk.Frame(dlg, padding=(12, 4, 12, 8))
        wrap.pack(fill="both", expand=True)
        txt = tk.Text(
            wrap,
            wrap="word",
            bg=p["surface"],
            fg=p["fg"],
            insertbackground=p["fg"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=p["border"],
            font=theme.FONT,
            padx=10,
            pady=8,
        )
        sb = ttk.Scrollbar(wrap, command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        txt.insert("1.0", summary_text)
        txt.configure(state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        ttk.Button(dlg, text="OK", style="Accent.TButton", command=dlg.destroy).pack(pady=(0, 12))
        dlg.lift()
        dlg.focus_force()
        dlg.grab_set()
