"""Interactive Auto-fill tags & covers dialog with scope, filters, pause/resume and cancel."""
from __future__ import annotations

import threading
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


class AutofillDialog:
    """Modal-less dialog to configure, filter, run, pause, resume, and cancel Auto-fill tags & covers."""

    def __init__(self, app, selected_rows=None, *, explicit_rows=False):
        self.app = app
        self.lib = app.lib
        self._explicit_rows = bool(explicit_rows)
        self._selected_rows = [r for r in (selected_rows or []) if r["local_path"]]
        self._all_local = [r for r in self.lib.tracks(local=True) if r["local_path"]]
        self._view_rows = self._capture_view_rows()
        self._playlist_names = self._load_playlist_names()
        self._checked_ids = set(tool_history.checked_ids(self.lib, "autofill_tags"))

        self._busy = False
        self._cancel = threading.Event()
        self._pause = threading.Event()
        self._last_msg = ""
        self._last_count = (0, 0)
        self._last_summary = None
        self._poll_id = None

        self.win = app._toplevel("Auto-fill tags & covers", "640x430")
        self.win.minsize(540, 380)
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
        self.stats_var = tk.StringVar(value="")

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
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
        except Exception:
            pass

    def _build_ui(self):
        pad = {"padx": 14}
        ttk.Label(
            self.win,
            text="Look up album, year, genre and cover art online (iTunes / MusicBrainz). "
                 "A database backup is created before updating.",
            style="Dim.TLabel",
            wraplength=600,
        ).pack(anchor="w", pady=(12, 8), **pad)

        # Scope frame
        scope_box = ttk.LabelFrame(self.win, text="Scope", padding=10)
        scope_box.pack(fill="x", pady=4, **pad)
        row1 = ttk.Frame(scope_box)
        row1.pack(fill="x")
        ttk.Label(row1, text="Process:", width=10).pack(side="left")
        self.scope_cb = ttk.Combobox(
            row1,
            textvariable=self.scope_var,
            values=[label for _, label in _SCOPES],
            state="readonly",
            width=30,
        )
        self.scope_cb.pack(side="left", padx=(0, 8))
        self.scope_cb.bind("<<ComboboxSelected>>", lambda _e: (self._sync_scope_widgets(), self._refresh_preview()))

        self.playlist_cb = ttk.Combobox(
            row1,
            textvariable=self.playlist_var,
            values=self._playlist_names,
            state="readonly",
            width=26,
        )
        self.playlist_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_preview())

        self.folder_row = ttk.Frame(scope_box)
        ttk.Label(self.folder_row, text="Folder:", width=10).pack(side="left")
        ttk.Entry(self.folder_row, textvariable=self.folder_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(self.folder_row, text="Browse...", command=self._pick_folder).pack(side="left")

        # Filters frame
        filt_box = ttk.LabelFrame(self.win, text="Filters & options", padding=10)
        filt_box.pack(fill="x", pady=6, **pad)

        qrow = ttk.Frame(filt_box)
        qrow.pack(fill="x", pady=(0, 6))
        ttk.Label(qrow, text="Filter text:", width=10).pack(side="left")
        qentry = ttk.Entry(qrow, textvariable=self.query_var)
        qentry.pack(side="left", fill="x", expand=True)
        self.query_var.trace_add("write", lambda *_: self._refresh_preview())

        opts_grid = ttk.Frame(filt_box)
        opts_grid.pack(fill="x")
        cb_skip = ttk.Checkbutton(
            opts_grid, text="Skip tracks already checked before", variable=self.skip_checked_var,
            command=self._refresh_preview,
        )
        cb_skip.grid(row=0, column=0, sticky="w", pady=2)
        self.reset_btn = ttk.Button(opts_grid, text="Reset history", style="Side.TButton", command=self._reset_history)
        self.reset_btn.grid(row=0, column=1, sticky="e", padx=(12, 0), pady=2)

        ttk.Checkbutton(
            opts_grid, text="Only tracks missing album / year / genre", variable=self.only_missing_var,
            command=self._refresh_preview,
        ).grid(row=1, column=0, sticky="w", pady=2)
        ttk.Checkbutton(
            opts_grid, text="Fetch & embed cover art", variable=self.fetch_cover_var,
        ).grid(row=1, column=1, sticky="w", padx=(12, 0), pady=2)
        ttk.Checkbutton(
            opts_grid, text="Overwrite existing tags", variable=self.overwrite_var,
        ).grid(row=2, column=0, sticky="w", pady=2)
        opts_grid.columnconfigure(0, weight=1)

        ttk.Label(filt_box, textvariable=self.count_var, style="Dim.TLabel").pack(anchor="w", pady=(6, 0))

        # Progress frame
        prog_box = ttk.LabelFrame(self.win, text="Progress", padding=10)
        prog_box.pack(fill="x", pady=6, **pad)
        self.pbar = ttk.Progressbar(prog_box, mode="determinate")
        self.pbar.pack(fill="x", pady=(0, 6))
        ttk.Label(prog_box, textvariable=self.status_var).pack(anchor="w")
        ttk.Label(prog_box, textvariable=self.stats_var, style="Dim.TLabel").pack(anchor="w", pady=(2, 0))

        # Bottom buttons
        bar = ttk.Frame(self.win)
        bar.pack(fill="x", pady=(6, 12), **pad)
        self.close_btn = ttk.Button(bar, text="Close", width=10, command=self._on_close)
        self.close_btn.pack(side="right")
        self.cancel_btn = ttk.Button(bar, text="Cancel", width=10, command=self._on_cancel, state="disabled")
        self.cancel_btn.pack(side="right", padx=(0, 6))
        self.pause_btn = ttk.Button(bar, text="Pause", width=10, command=self._on_pause_toggle, state="disabled")
        self.pause_btn.pack(side="right", padx=(0, 6))
        self.start_btn = ttk.Button(bar, text="Start", width=12, style="Accent.TButton", command=self._on_start)
        self.start_btn.pack(side="right", padx=(0, 6))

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
        self.pbar.configure(maximum=max(1, len(targets)), value=0)
        self.status_var.set(self._last_msg)
        self.stats_var.set("")
        self._set_running_ui(True)

        fetch_cover = bool(self.fetch_cover_var.get())
        overwrite = bool(self.overwrite_var.get())
        db_path = getattr(self.lib, "db_path", None)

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

    def _poll(self):
        done, total = self._last_count
        self.pbar.configure(maximum=max(1, total), value=done)
        if self._pause.is_set():
            self.status_var.set(f"Paused at {done}/{total} — {self._last_msg}")
        else:
            self.status_var.set(self._last_msg)

        if self._last_summary is not None:
            self._finish(self._last_summary)
            return
        self._poll_id = self.win.after(150, self._poll)

    def _finish(self, res: dict):
        self._poll_id = None
        self._set_running_ui(False)
        if "error" in res:
            self.status_var.set(f"Error: {res['error']}")
            messagebox.showerror("Auto-fill tags & covers", res["error"], parent=self.win)
        else:
            summary_text = tag_lookup.format_autofill_summary(res)
            self.pbar.configure(value=self.pbar["maximum"])
            self.status_var.set("Cancelled." if res.get("cancelled") else "Done.")
            self.stats_var.set(summary_text.replace("\n", "  |  "))
        self._refresh_preview()
        refresh = getattr(self.app, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass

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
