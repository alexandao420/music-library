"""Interactive Auto-fill tags & covers dialog with scope, filters, live stats, pause/resume and cancel."""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import tag_lookup, tool_history
from ..services import fix_scope

_SCOPES = (
    ("selected", "Selected songs"),
    ("view", "Current view"),
    ("playlist", "Playlist / Album"),
    ("folder", "Folder"),
    ("missing_meta", "Missing album / year / genre"),
    ("all", "All local songs"),
)
_LABEL_TO_KEY = {label: key for key, label in _SCOPES}
_KEY_TO_LABEL = {key: label for key, label in _SCOPES}
_MAX_LOG_ROWS = 200


def filter_autofill_rows(
    rows: list,
    *,
    query: str = "",
    only_missing_meta: bool = False,
    skip_checked: bool = True,
    checked_ids: set | None = None,
) -> list:
    """Pure filtering helper for Auto-fill tags & covers."""
    out = [r for r in rows if r["local_path"]]
    if only_missing_meta:
        out = [r for r in out if fix_scope.has_missing_metadata(r)]
    if skip_checked and checked_ids:
        out = [r for r in out if r["id"] not in checked_ids]
    q = (query or "").strip().lower()
    if q:
        filtered = []
        for r in out:
            keys = set(r.keys()) if hasattr(r, "keys") else set()
            hay = " ".join(
                [
                    str(r["artist"] or ""),
                    str(r["title"] or ""),
                    str(r["album"] or "") if "album" in keys else "",
                    str(r["local_path"] or ""),
                ]
            ).lower()
            if q in hay:
                filtered.append(r)
        out = filtered
    return out


def _fmt_duration(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h {m:02d}m {sec:02d}s"
    return f"{m}m {sec:02d}s" if m else f"{sec}s"


class AutofillDialog:
    """Non-modal dialog to configure, filter, run, pause, resume, and monitor Auto-fill tags & covers."""

    def __init__(self, app, selected_rows=None, *, explicit_rows=False):
        self.app = app
        self.lib = app.lib
        self._explicit_rows = bool(explicit_rows)
        self._selected_rows = [r for r in (selected_rows or []) if r["local_path"]]
        self._all_local = [r for r in self.lib.tracks(local=True) if r["local_path"]]
        self._view_rows = self._capture_view_rows()
        self._playlist_names = self._load_playlist_names()
        self._checked_ids = set(tool_history.seen_ids(self.lib, "autofill_tags"))

        self._busy = False
        self._cancel = threading.Event()
        self._pause = threading.Event()
        self._events: queue.Queue = queue.Queue()
        self._last_msg = ""
        self._last_count = (0, 0)
        self._last_summary = None
        self._poll_id = None
        self._started_at = 0.0
        self._background = False
        self._live = {"updated": 0, "covers": 0, "not_found": 0, "errors": 0, "itunes": 0, "mb": 0, "other": 0}

        self.win = app._toplevel("Auto-fill tags & covers", "780x660")
        self.win.minsize(640, 520)
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)

        default_scope = fix_scope.choose_default_scope(
            selected_count=len(self._selected_rows),
            view_count=len(self._view_rows),
            total_local_count=len(self._all_local),
            explicit_rows=self._explicit_rows,
        )
        self.scope_var = tk.StringVar(value=_KEY_TO_LABEL.get(default_scope, _KEY_TO_LABEL["all"]))
        self.playlist_var = tk.StringVar(value=self._playlist_names[0] if self._playlist_names else "")
        self.folder_var = tk.StringVar(value="")
        self.query_var = tk.StringVar(value="")
        self.skip_checked_var = tk.BooleanVar(value=True)
        self.only_missing_var = tk.BooleanVar(value=False)
        self.fetch_cover_var = tk.BooleanVar(value=True)
        self.overwrite_var = tk.BooleanVar(value=False)

        self.count_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Choose scope and filters, then click Start.")
        self.progress_meta_var = tk.StringVar(value="")
        self.stat_vars = {
            "remaining": tk.StringVar(value="0"),
            "updated": tk.StringVar(value="0"),
            "covers": tk.StringVar(value="0"),
            "not_found": tk.StringVar(value="0"),
            "errors": tk.StringVar(value="0"),
            "itunes": tk.StringVar(value="0"),
            "mb": tk.StringVar(value="0"),
            "eta": tk.StringVar(value="-"),
        }

        self._build_ui()
        self._sync_scope_widgets()
        self._refresh_preview()

    def _capture_view_rows(self):
        getter = getattr(self.app, "_shown_rows", None)
        if callable(getter):
            try:
                return [r for r in getter() if r["local_path"]]
            except Exception:
                pass
        return list(self._all_local)

    def _load_playlist_names(self):
        getter = getattr(self.lib, "playlist_summaries", None)
        if not callable(getter):
            return []
        try:
            items = getter() or []
        except Exception:
            return []
        names = []
        for item in items:
            if isinstance(item, dict) or hasattr(item, "keys"):
                n = item["name"]
            elif isinstance(item, (tuple, list)) and item:
                n = item[0]
            else:
                n = str(item)
            if n:
                names.append(str(n))
        return names

    def bring_to_front(self):
        self._background = False
        if hasattr(self.app, "_set_bg_autofill_button"):
            self.app._set_bg_autofill_button(False)
        app_status = getattr(self.app, "status", None)
        if app_status is not None and hasattr(app_status, "get") and hasattr(app_status, "set"):
            cur = str(app_status.get() or "")
            if cur.startswith("Auto-fill (background):") or cur.startswith("Auto-fill running in background"):
                app_status.set("")
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
        except Exception:
            pass

    def _build_ui(self):
        pad = {"padx": 14}

        # Pack bottom button bar FIRST so it is never hidden or clipped at smaller heights.
        bar = ttk.Frame(self.win)
        bar.pack(side="bottom", fill="x", pady=(6, 12), **pad)
        self.close_btn = ttk.Button(bar, text="Close", width=10, command=self._on_close)
        self.close_btn.pack(side="right")
        self.cancel_btn = ttk.Button(bar, text="Cancel", width=10, command=self._on_cancel, state="disabled")
        self.cancel_btn.pack(side="right", padx=(0, 6))
        self.pause_btn = ttk.Button(bar, text="Pause", width=10, command=self._on_pause_toggle, state="disabled")
        self.pause_btn.pack(side="right", padx=(0, 6))
        self.bg_btn = ttk.Button(bar, text="Run in background", width=18, command=self._on_background, state="disabled")
        self.bg_btn.pack(side="left")
        self.start_btn = ttk.Button(bar, text="Start", width=12, style="Accent.TButton", command=self._on_start)
        self.start_btn.pack(side="right", padx=(0, 6))

        ttk.Label(
            self.win,
            text="Look up album, year, genre and cover art online (iTunes / MusicBrainz). "
                 "A database backup is created before updating.",
            style="Dim.TLabel",
            wraplength=740,
        ).pack(anchor="w", pady=(12, 6), **pad)

        # Scope frame
        scope_box = ttk.LabelFrame(self.win, text="Scope", padding=8)
        scope_box.pack(fill="x", pady=3, **pad)
        row1 = ttk.Frame(scope_box)
        row1.pack(fill="x")
        ttk.Label(row1, text="Process:", width=10).pack(side="left")
        self.scope_cb = ttk.Combobox(
            row1,
            textvariable=self.scope_var,
            values=[label for _, label in _SCOPES],
            state="readonly",
            width=28,
        )
        self.scope_cb.pack(side="left", padx=(0, 8))
        self.scope_cb.bind("<<ComboboxSelected>>", lambda _e: (self._sync_scope_widgets(), self._refresh_preview()))

        self.playlist_cb = ttk.Combobox(
            row1,
            textvariable=self.playlist_var,
            values=self._playlist_names,
            state="readonly",
            width=30,
        )
        self.playlist_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_preview())

        self.folder_row = ttk.Frame(scope_box)
        ttk.Label(self.folder_row, text="Folder:", width=10).pack(side="left")
        ttk.Entry(self.folder_row, textvariable=self.folder_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(self.folder_row, text="Browse...", command=self._pick_folder).pack(side="left")

        # Filters frame
        filt_box = ttk.LabelFrame(self.win, text="Filters & options", padding=8)
        filt_box.pack(fill="x", pady=3, **pad)

        qrow = ttk.Frame(filt_box)
        qrow.pack(fill="x", pady=(0, 4))
        ttk.Label(qrow, text="Filter text:", width=10).pack(side="left")
        ttk.Entry(qrow, textvariable=self.query_var).pack(side="left", fill="x", expand=True)
        self.query_var.trace_add("write", lambda *_: self._refresh_preview())

        opts_grid = ttk.Frame(filt_box)
        opts_grid.pack(fill="x")
        ttk.Checkbutton(
            opts_grid, text="Skip tracks already checked before", variable=self.skip_checked_var,
            command=self._refresh_preview,
        ).grid(row=0, column=0, sticky="w", pady=1)
        self.reset_btn = ttk.Button(opts_grid, text="Reset history", style="Side.TButton", command=self._reset_history)
        self.reset_btn.grid(row=0, column=1, sticky="e", padx=(12, 0), pady=1)
        ttk.Checkbutton(
            opts_grid, text="Only tracks missing album / year / genre", variable=self.only_missing_var,
            command=self._refresh_preview,
        ).grid(row=1, column=0, sticky="w", pady=1)
        ttk.Checkbutton(
            opts_grid, text="Fetch & embed cover art", variable=self.fetch_cover_var,
        ).grid(row=1, column=1, sticky="w", padx=(12, 0), pady=1)
        ttk.Checkbutton(
            opts_grid, text="Overwrite existing tags", variable=self.overwrite_var,
        ).grid(row=2, column=0, sticky="w", pady=1)
        ttk.Label(opts_grid, textvariable=self.count_var, style="Dim.TLabel").grid(row=2, column=1, sticky="e", pady=1)
        opts_grid.columnconfigure(0, weight=1)

        # Progress & live stats frame
        prog_box = ttk.LabelFrame(self.win, text="Live progress & stats", padding=8)
        prog_box.pack(fill="x", pady=3, **pad)
        self.pbar = ttk.Progressbar(prog_box, mode="determinate")
        self.pbar.pack(fill="x", pady=(0, 4))
        status_row = ttk.Frame(prog_box)
        status_row.pack(fill="x")
        ttk.Label(status_row, textvariable=self.status_var).pack(side="left")
        ttk.Label(status_row, textvariable=self.progress_meta_var, style="Dim.TLabel").pack(side="right")

        stats_grid = ttk.Frame(prog_box)
        stats_grid.pack(fill="x", pady=(6, 0))
        cards = (
            ("Remaining", "remaining"),
            ("Updated", "updated"),
            ("Covers", "covers"),
            ("Not found", "not_found"),
            ("Errors", "errors"),
            ("iTunes", "itunes"),
            ("MusicBrainz", "mb"),
            ("ETA", "eta"),
        )
        for col, (label, key) in enumerate(cards):
            cell = ttk.Frame(stats_grid, padding=(6, 3))
            cell.grid(row=0, column=col, sticky="ew", padx=2)
            ttk.Label(cell, text=label, style="Dim.TLabel").pack(anchor="center")
            ttk.Label(cell, textvariable=self.stat_vars[key]).pack(anchor="center")
            stats_grid.columnconfigure(col, weight=1)

        # Live activity log (expands to fill remaining space)
        log_box = ttk.LabelFrame(self.win, text="Recent results", padding=6)
        log_box.pack(fill="both", expand=True, pady=(3, 4), **pad)
        cols = ("artist", "title", "source", "cover")
        self.log_tv = ttk.Treeview(log_box, columns=cols, show="headings", height=8)
        self.log_tv.heading("artist", text="Artist")
        self.log_tv.heading("title", text="Title")
        self.log_tv.heading("source", text="Source / Status")
        self.log_tv.heading("cover", text="Cover")
        self.log_tv.column("artist", width=180)
        self.log_tv.column("title", width=260)
        self.log_tv.column("source", width=140, anchor="center")
        self.log_tv.column("cover", width=70, anchor="center")
        sb = ttk.Scrollbar(log_box, orient="vertical", command=self.log_tv.yview)
        self.log_tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_tv.pack(side="left", fill="both", expand=True)

    def _scope_key(self):
        return _LABEL_TO_KEY.get(self.scope_var.get(), "all")

    def _sync_scope_widgets(self):
        key = self._scope_key()
        if key == "playlist":
            self.playlist_cb.pack(side="left", fill="x", expand=True)
        else:
            self.playlist_cb.pack_forget()
        if key == "folder":
            self.folder_row.pack(fill="x", pady=(6, 0))
        else:
            self.folder_row.pack_forget()

    def _pick_folder(self):
        path = filedialog.askdirectory(title="Select folder", parent=self.win)
        if path:
            self.folder_var.set(path)
            self._refresh_preview()

    def _resolve_targets(self):
        base = fix_scope.resolve_scope_rows(
            self.lib,
            self._scope_key(),
            selected_rows=self._selected_rows,
            view_rows=self._view_rows,
            playlist_name=self.playlist_var.get(),
            folder_path=self.folder_var.get(),
            all_local_rows=self._all_local,
        )
        return filter_autofill_rows(
            base,
            query=self.query_var.get(),
            only_missing_meta=self.only_missing_var.get(),
            skip_checked=self.skip_checked_var.get(),
            checked_ids=self._checked_ids,
        )

    def _refresh_preview(self):
        if self._busy:
            return
        targets = self._resolve_targets()
        n = len(targets)
        self.count_var.set(f"{n} song(s) will be processed.")
        self.stat_vars["remaining"].set(str(n))
        self.start_btn.configure(state="normal" if n > 0 else "disabled")

    def _reset_history(self):
        if self._busy:
            return
        if not messagebox.askyesno(
            "Reset Auto-fill history",
            "Clear the list of songs previously checked by Auto-fill?\n\n"
            "No files or tags are modified.",
            parent=self.win,
        ):
            return
        tool_history.clear_history(self.lib, "autofill_tags")
        self._checked_ids.clear()
        self._refresh_preview()

    def _set_running_ui(self, running: bool):
        self._busy = running
        ctrl_state = "disabled" if running else "normal"
        self.scope_cb.configure(state="disabled" if running else "readonly")
        self.playlist_cb.configure(state="disabled" if running else "readonly")
        self.reset_btn.configure(state=ctrl_state)
        self.start_btn.configure(state="disabled" if running else "normal")
        self.pause_btn.configure(state="normal" if running else "disabled", text="Pause")
        self.cancel_btn.configure(state="normal" if running else "disabled")
        self.bg_btn.configure(state="normal" if running else "disabled")

    def _reset_live_stats(self, total: int):
        self._live = {"updated": 0, "covers": 0, "not_found": 0, "errors": 0, "itunes": 0, "mb": 0, "other": 0}
        while not self._events.empty():
            try:
                self._events.get_nowait()
            except queue.Empty:
                break
        for iid in self.log_tv.get_children():
            self.log_tv.delete(iid)
        self.stat_vars["remaining"].set(str(total))
        for k in ("updated", "covers", "not_found", "errors", "itunes", "mb"):
            self.stat_vars[k].set("0")
        self.stat_vars["eta"].set("-")
        self.progress_meta_var.set(f"0 / {total} (0%)")

    def _on_start(self):
        if self._busy:
            return
        targets = self._resolve_targets()
        if not targets:
            return messagebox.showinfo("Auto-fill tags & covers", "No songs match the current filters.", parent=self.win)

        self._cancel.clear()
        self._pause.clear()
        self._last_summary = None
        self._last_count = (0, len(targets))
        self._last_msg = f"Starting ({len(targets)} song(s))..."
        self._started_at = time.monotonic()
        self.pbar.configure(maximum=max(1, len(targets)), value=0)
        self.status_var.set(self._last_msg)
        self._reset_live_stats(len(targets))
        self._set_running_ui(True)

        fetch_cover = bool(self.fetch_cover_var.get())
        overwrite = bool(self.overwrite_var.get())
        db_path = getattr(self.lib, "path", None) or getattr(self.lib, "db_path", None)

        def worker():
            from .. import db as _db

            lib = _db.Library(db_path) if db_path else self.lib
            checked_buf = []

            def flush():
                if checked_buf:
                    tool_history.mark_many(lib, "autofill_tags", checked_buf)
                    self._checked_ids.update(checked_buf)
                    checked_buf.clear()

            def on_checked(tid):
                checked_buf.append(tid)
                if len(checked_buf) >= 10:
                    flush()

            def progress(msg):
                self._last_msg = str(msg)

            def on_count(done, total):
                self._last_count = (done, total)

            def on_event(ev):
                self._events.put(ev)

            try:
                res = tag_lookup.autofill_library_tags(
                    lib,
                    rows=targets,
                    overwrite=overwrite,
                    fetch_cover=fetch_cover,
                    progress=progress,
                    on_count=on_count,
                    cancel=self._cancel,
                    pause=self._pause,
                    on_checked=on_checked,
                    on_event=on_event,
                )
                self._last_summary = res
            except Exception as exc:
                self._last_summary = {"error": str(exc)}
            finally:
                flush()
                if db_path and lib is not self.lib:
                    try:
                        lib.close()
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True).start()
        self._poll()

    def _drain_events(self):
        added = 0
        while added < 50:
            try:
                ev = self._events.get_nowait()
            except queue.Empty:
                break
            added += 1
            st = ev.get("status", "")
            src = str(ev.get("source") or "")
            cov = bool(ev.get("cover"))
            if st == "updated":
                self._live["updated"] += 1
                if cov:
                    self._live["covers"] += 1
                src_l = src.lower()
                if "itunes" in src_l:
                    self._live["itunes"] += 1
                elif "musicbrainz" in src_l:
                    self._live["mb"] += 1
                else:
                    self._live["other"] += 1
                badge = src or "Online"
            elif st == "not_found":
                self._live["not_found"] += 1
                badge = "Not found"
            else:
                self._live["errors"] += 1
                badge = "Error"
            self.log_tv.insert("", 0, values=(ev.get("artist", ""), ev.get("title", ""), badge, "yes" if cov else "-"))
        children = self.log_tv.get_children()
        if len(children) > _MAX_LOG_ROWS:
            for iid in children[_MAX_LOG_ROWS:]:
                self.log_tv.delete(iid)
        for k in ("updated", "covers", "not_found", "errors", "itunes", "mb"):
            self.stat_vars[k].set(str(self._live[k]))

    def _poll(self):
        self._drain_events()
        done, total = self._last_count
        self.pbar.configure(maximum=max(1, total), value=done)
        pct = int(done * 100 / total) if total else 0
        rem = max(0, total - done)
        self.stat_vars["remaining"].set(str(rem))
        elapsed = max(0.001, time.monotonic() - self._started_at)
        if done > 0:
            rate = done / elapsed
            eta_s = rem / rate
            self.stat_vars["eta"].set(_fmt_duration(eta_s) if rem > 0 else "0s")
            self.progress_meta_var.set(f"{done} / {total} ({pct}%)  •  {rate * 60:.1f}/min  •  {_fmt_duration(elapsed)}")
        else:
            self.progress_meta_var.set(f"{done} / {total} ({pct}%)")

        if self._pause.is_set():
            self.status_var.set(f"Paused at {done}/{total} — {self._last_msg}")
        else:
            self.status_var.set(self._last_msg)
        if self._background:
            app_status = getattr(self.app, "status", None)
            if app_status is not None and hasattr(app_status, "set"):
                state = "paused" if self._pause.is_set() else f"{pct}%"
                app_status.set(f"Auto-fill (background): {done}/{total} ({state}) — updated {self._live['updated']}")
            if hasattr(self.app, "_set_bg_autofill_button"):
                btn_label = "Show Auto-fill (paused)" if self._pause.is_set() else f"Show Auto-fill ({pct}%)"
                self.app._set_bg_autofill_button(True, label=btn_label)

        if self._last_summary is not None:
            self._finish(self._last_summary)
            return
        self._poll_id = self.win.after(150, self._poll)

    def _finish(self, res: dict):
        self._drain_events()
        self._poll_id = None
        self._set_running_ui(False)
        if "error" in res:
            self.status_var.set(f"Error: {res['error']}")
            messagebox.showerror("Auto-fill tags & covers", res["error"], parent=self.win)
        else:
            total = self._last_count[1]
            done = res.get("checked", self._last_count[0])
            self.pbar.configure(maximum=max(1, total), value=total if not res.get("cancelled") else done)
            self.stat_vars["remaining"].set(str(max(0, total - done)))
            self.stat_vars["eta"].set("0s" if not res.get("cancelled") else "-")
            self.status_var.set("Cancelled." if res.get("cancelled") else "Done.")
        if self._background and "error" not in res:
            app_status = getattr(self.app, "status", None)
            if app_status is not None and hasattr(app_status, "set"):
                verb = "cancelled" if res.get("cancelled") else "done"
                app_status.set(
                    f"Auto-fill {verb}: updated {res.get('updated', 0)}, covers {res.get('covers', 0)}, "
                    f"not found {res.get('not_found', 0)}"
                )
        if self._background and hasattr(self.app, "_set_bg_autofill_button"):
            self.app._set_bg_autofill_button(True, label="Show Auto-fill (done)")
        self._background = False
        self._refresh_preview()
        refresh = getattr(self.app, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass

    def _on_background(self):
        if not self._busy:
            return
        self._background = True
        try:
            self.win.withdraw()
        except Exception:
            pass
        if hasattr(self.app, "_set_bg_autofill_button"):
            self.app._set_bg_autofill_button(True, label="Show Auto-fill (running)")
        app_status = getattr(self.app, "status", None)
        if app_status is not None and hasattr(app_status, "set"):
            done, total = self._last_count
            app_status.set(f"Auto-fill running in background ({done}/{total}) — click 'Show Auto-fill' to reopen.")

    def _on_pause_toggle(self):
        if not self._busy:
            return
        if self._pause.is_set():
            self._pause.clear()
            self.pause_btn.configure(text="Pause")
        else:
            self._pause.set()
            self.pause_btn.configure(text="Resume")

    def _on_cancel(self):
        if not self._busy:
            return
        self._cancel.set()
        self._pause.clear()
        self.status_var.set("Cancelling...")
        self.cancel_btn.configure(state="disabled")
        self.pause_btn.configure(state="disabled")

    def _on_close(self):
        if self._busy:
            if not messagebox.askyesno(
                "Auto-fill running",
                "Auto-fill is still running. Cancel it and close the window?",
                parent=self.win,
            ):
                return
            self._cancel.set()
            self._pause.clear()
        self._background = False
        if hasattr(self.app, "_set_bg_autofill_button"):
            self.app._set_bg_autofill_button(False)
        if self._poll_id is not None:
            try:
                self.win.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        try:
            self.win.destroy()
        except Exception:
            pass
