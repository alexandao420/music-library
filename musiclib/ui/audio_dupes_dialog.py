"""Improved live dialog for reviewing and merging duplicate tracks found by audio fingerprint."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .. import backup, dedupe as dd
from ..db import Library
from . import table_copy
from .common import _eta


def _row_get(row, key: str, default=None):
    try:
        val = row[key]
        return default if val is None else val
    except (KeyError, IndexError, TypeError):
        return default


def format_duration(seconds) -> str:
    if seconds is None:
        return ""
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return ""
    m, s = divmod(total, 60)
    return f"{m}:{s:02d}"


def format_file_size(path: str | None) -> tuple[int, str]:
    if not path:
        return 0, ""
    try:
        size = Path(path).stat().st_size
    except OSError:
        return 0, "missing"
    if size >= 1024 * 1024:
        return size, f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return size, f"{size / 1024:.0f} KB"
    return size, f"{size} B"


def short_path(path: str | None) -> str:
    if not path:
        return ""
    p = Path(path)
    parent = p.parent.name
    return f"{parent}/{p.name}" if parent else p.name


def pick_keeper_row(rows, preferred_id=None):
    """Return the track row that will be kept when merging `rows`."""
    if preferred_id is not None:
        for r in rows:
            if r["id"] == preferred_id:
                return r
    return max(rows, key=dd._score)


def filter_dupe_entries(entries, query: str):
    """Filter `[root_id, rows]` entries by case-insensitive substring over track fields and path."""
    q = (query or "").strip().casefold()
    if not q:
        return list(entries)
    out = []
    for entry in entries:
        _root_id, rows = entry
        matched = False
        for r in rows:
            hay = " ".join(
                str(_row_get(r, k, "") or "")
                for k in ("artist", "title", "album", "year", "local_path")
            ).casefold()
            if q in hay:
                matched = True
                break
        if matched:
            out.append(entry)
    return out


def _open_containing_folder(path: str | None):
    if not path:
        return
    p = Path(path)
    target = p if p.exists() else p.parent
    if not target.exists():
        return
    try:
        if sys.platform.startswith("win"):
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p)])
            else:
                os.startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)] if p.is_file() else ["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent if p.is_file() else target)])
    except Exception:
        pass


class AudioDupesDialog:
    """Resizable Treeview dialog for live audio-fingerprint duplicate review and merging."""

    def __init__(self, app, fingerprint_mod):
        self.app = app
        self.fingerprint = fingerprint_mod
        self.win = app._toplevel("Find duplicates (by audio fingerprint)", "1080x640")
        self.win.minsize(780, 480)
        self.win.resizable(True, True)

        self.cancel = threading.Event()
        self.pause = threading.Event()

        self.entries: list[list] = []  # [root_id, group_rows]
        self.ignored_roots: set[int] = set()
        self.merged_track_ids: set[int] = set()
        self.preferred_keep: dict[int, int] = {}  # root_id -> track_id
        self._group_iid_to_root: dict[str, int] = {}
        self._track_iid_info: dict[str, tuple[int, dict]] = {}
        self._state = {
            "done": 0,
            "total": 0,
            "t0": time.monotonic(),
            "paused_at": None,
            "finished": False,
        }

        self._build_ui()
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._worker, daemon=True).start()

    def _build_ui(self):
        # Pack bottom bar first so buttons stay visible even when resized smaller.
        bot = ttk.Frame(self.win, padding=(10, 6, 10, 10))
        bot.pack(side="bottom", fill="x")
        ttk.Label(
            bot,
            text=(
                "Tip: Double-click a track to play it, or right-click to choose 'Keep this copy', "
                "open its folder, or ignore a false positive."
            ),
            style="Dim.TLabel",
        ).pack(anchor="w", pady=(0, 6))

        btn_row = ttk.Frame(bot)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Select all", style="Side.TButton", command=lambda: self._select_all(True)).pack(side="left")
        ttk.Button(btn_row, text="Select none", style="Side.TButton", command=lambda: self._select_all(False)).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Ignore selected", style="Side.TButton", command=self._ignore_selected).pack(side="left", padx=(12, 0))
        ttk.Button(btn_row, text="Merge selected", style="Accent.TButton", command=self._apply_selected).pack(side="right")

        top = ttk.Frame(self.win, padding=(10, 10, 10, 4))
        top.pack(side="top", fill="x")
        self.status_var = tk.StringVar(value="Preparing audio fingerprint comparison...")
        ttk.Label(top, textvariable=self.status_var, style="Dim.TLabel").pack(side="left", fill="x", expand=True)
        self.cancel_btn = ttk.Button(top, text="Cancel", style="Side.TButton", command=self._cancel)
        self.cancel_btn.pack(side="right", padx=(6, 0))
        self.pause_btn = ttk.Button(top, text="Pause", style="Side.TButton", command=self._toggle_pause)
        self.pause_btn.pack(side="right", padx=(8, 0))

        self.pbar = ttk.Progressbar(self.win, mode="determinate", length=200)
        self.pbar.pack(side="top", fill="x", padx=10, pady=(0, 6))

        flt = ttk.Frame(self.win, padding=(10, 0, 10, 6))
        flt.pack(side="top", fill="x")
        ttk.Label(flt, text="Filter:").pack(side="left")
        self.filter_var = tk.StringVar(value="")
        self.filter_entry = ttk.Entry(flt, textvariable=self.filter_var, width=32)
        self.filter_entry.pack(side="left", padx=(6, 6))
        self.filter_var.trace_add("write", lambda *_a: self._rebuild_tree())
        ttk.Button(flt, text="Clear", style="Side.TButton", command=lambda: self.filter_var.set("")).pack(side="left")
        self.count_var = tk.StringVar(value="Showing 0 of 0 group(s)")
        ttk.Label(flt, textvariable=self.count_var, style="Dim.TLabel").pack(side="right")

        body = ttk.Frame(self.win, padding=(10, 0, 10, 0))
        body.pack(side="top", fill="both", expand=True)
        cols = ("role", "track", "album", "length", "size", "file")
        self.tree = ttk.Treeview(body, columns=cols, show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="Group")
        self.tree.heading("role", text="Action")
        self.tree.heading("track", text="Artist - Title")
        self.tree.heading("album", text="Album / Year")
        self.tree.heading("length", text="Length")
        self.tree.heading("size", text="Size / Quality")
        self.tree.heading("file", text="File")

        self.tree.column("#0", width=110, minwidth=80, stretch=False)
        self.tree.column("role", width=66, minwidth=56, anchor="center", stretch=False)
        self.tree.column("track", width=310, minwidth=180, stretch=True)
        self.tree.column("album", width=190, minwidth=100, stretch=True)
        self.tree.column("length", width=64, minwidth=52, anchor="center", stretch=False)
        self.tree.column("size", width=165, minwidth=110, anchor="e", stretch=False)
        self.tree.column("file", width=220, minwidth=120, stretch=True)

        vsb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.tree.tag_configure("group", font=("", 9, "bold"))
        self.tree.tag_configure("keep", foreground="#1b6e3c")
        self.tree.tag_configure("merge", foreground="#666666")

        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._on_context_menu)
        table_copy.enable_table_copy(self.tree)

        self.menu = tk.Menu(self.win, tearoff=0)
        self.menu.add_command(label="Play track", command=self._play_selected_track)
        self.menu.add_command(label="Open containing folder", command=self._open_selected_folder)
        self.menu.add_separator()
        self.menu.add_command(label="Keep this copy when merging", command=self._set_selected_as_keeper)
        self.menu.add_separator()
        self.menu.add_command(label="Ignore selected group(s)", command=self._ignore_selected)

    def _update_status(self):
        if not self.win.winfo_exists():
            return
        d, tot = self._state["done"], self._state["total"]
        n_grp = len(self.entries)
        if self._state["finished"]:
            prefix = "Cancelled" if self.cancel.is_set() else "Done"
            self.status_var.set(f"{prefix}: compared {d}/{tot} tracks · {n_grp} duplicate group(s)")
        elif self.pause.is_set():
            self.status_var.set(f"Paused: compared {d}/{tot} tracks · {n_grp} duplicate group(s) found")
        else:
            eta = ""
            elapsed = time.monotonic() - self._state["t0"]
            if d >= 50 and elapsed > 2.0 and d < tot:
                eta = f" · ~{_eta(elapsed / d * (tot - d))} left"
            self.status_var.set(f"Comparing {d}/{tot} tracks{eta} · {n_grp} duplicate group(s) found")

    def _render_group_children(self, giid: str, root_id: int, rows: list):
        for child in self.tree.get_children(giid):
            self.tree.delete(child)
            self._track_iid_info.pop(child, None)
        keeper = pick_keeper_row(rows, self.preferred_keep.get(root_id))
        total_bytes = 0
        for r in rows:
            lp = _row_get(r, "local_path")
            sz, sz_txt = format_file_size(lp)
            q_txt = dd.describe_audio_quality(lp)
            if q_txt:
                sz_txt = f"{sz_txt} · {q_txt}" if sz_txt else q_txt
            total_bytes += sz
            is_keep = r["id"] == keeper["id"]
            role = "Keep" if is_keep else "Merge"
            tag = "keep" if is_keep else "merge"
            artist = str(_row_get(r, "artist", "") or "")
            title = str(_row_get(r, "title", "") or "")
            label = f"{artist} - {title}" if artist and title else (title or artist or "(untitled)")
            album = str(_row_get(r, "album", "") or "")
            year = str(_row_get(r, "year", "") or "")
            alb_txt = f"{album} ({year})" if album and year else (album or year)
            ciid = self.tree.insert(
                giid,
                "end",
                text="",
                values=(
                    role,
                    label,
                    alb_txt,
                    format_duration(_row_get(r, "duration")),
                    sz_txt,
                    short_path(_row_get(r, "local_path")),
                ),
                tags=(tag,),
            )
            self._track_iid_info[ciid] = (root_id, r)
        tot_sz = f"{total_bytes / (1024 * 1024):.1f} MB" if total_bytes >= 1024 * 1024 else (f"{total_bytes / 1024:.0f} KB" if total_bytes else "")
        self.tree.item(
            giid,
            values=("", f"{len(rows)} matching tracks", "", format_duration(_row_get(keeper, "duration")), tot_sz, ""),
        )

    def _rebuild_tree(self):
        if not self.win.winfo_exists():
            return
        selected_roots = self._selected_group_roots()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._group_iid_to_root.clear()
        self._track_iid_info.clear()

        visible = filter_dupe_entries(self.entries, self.filter_var.get())
        for idx, (root_id, rows) in enumerate(visible, 1):
            giid = self.tree.insert("", "end", text=f"Group {idx}", open=True, tags=("group",))
            self._group_iid_to_root[giid] = root_id
            self._render_group_children(giid, root_id, rows)
            if root_id in selected_roots:
                self.tree.selection_add(giid)

        self.count_var.set(f"Showing {len(visible)} of {len(self.entries)} group(s)")

    def _on_count(self, done: int, total: int):
        if not self.win.winfo_exists():
            return
        self._state["done"] = done
        self._state["total"] = total
        if total > 0:
            self.pbar.configure(maximum=total, value=done)
        self._update_status()

    def _on_group(self, root_id: int, group_rows: list, replaced_root):
        if not self.win.winfo_exists() or root_id in self.ignored_roots:
            return
        live_rows = [r for r in group_rows if r["id"] not in self.merged_track_ids]
        if len(live_rows) < 2:
            return
        for idx in range(len(self.entries) - 1, -1, -1):
            if self.entries[idx][0] == replaced_root:
                self.entries.pop(idx)
        updated = False
        for idx, (rid, _old) in enumerate(self.entries):
            if rid == root_id:
                self.entries[idx][1] = live_rows
                updated = True
                break
        if not updated:
            self.entries.append([root_id, live_rows])
        self._rebuild_tree()
        self._update_status()

    def _on_finish(self, err=None):
        if not self.win.winfo_exists():
            return
        self._state["finished"] = True
        self.pause_btn.configure(state="disabled", text="Pause")
        self.cancel_btn.configure(state="disabled")
        self._update_status()
        if err:
            messagebox.showerror("Find duplicates (by audio fingerprint)", str(err), parent=self.win)
        elif not self.entries and not self.cancel.is_set():
            messagebox.showinfo(
                "Duplicates",
                "No audio duplicates found among fingerprinted files.\n"
                "(Run Library > Fingerprint local files first.)",
                parent=self.win,
            )

    def _toggle_pause(self):
        if self._state["finished"]:
            return
        if self.pause.is_set():
            if self._state["paused_at"] is not None:
                self._state["t0"] += time.monotonic() - self._state["paused_at"]
                self._state["paused_at"] = None
            self.pause.clear()
            self.pause_btn.configure(text="Pause")
        else:
            self.pause.set()
            self._state["paused_at"] = time.monotonic()
            self.pause_btn.configure(text="Resume")
        self._update_status()

    def _cancel(self):
        if self._state["finished"]:
            return
        self.pause.clear()
        self.cancel.set()
        self.pause_btn.configure(state="disabled")
        self.cancel_btn.configure(state="disabled")
        self.status_var.set("Cancelling comparison (keeping groups found so far)...")

    def _selected_group_roots(self) -> set[int]:
        roots = set()
        for iid in self.tree.selection():
            if iid in self._group_iid_to_root:
                roots.add(self._group_iid_to_root[iid])
            elif iid in self._track_iid_info:
                roots.add(self._track_iid_info[iid][0])
        return roots

    def _focused_track(self):
        sel = self.tree.selection()
        if not sel:
            return None, None
        info = self._track_iid_info.get(sel[0])
        if info:
            return info
        return None, None

    def _select_all(self, flag: bool):
        if flag:
            self.tree.selection_set(self.tree.get_children())
        else:
            self.tree.selection_clear()

    def _ignore_selected(self):
        roots = self._selected_group_roots()
        if not roots:
            return messagebox.showinfo("Ignore", "Select one or more groups to ignore.", parent=self.win)
        self.ignored_roots.update(roots)
        self.entries = [e for e in self.entries if e[0] not in roots]
        self._rebuild_tree()
        self._update_status()

    def _apply_selected(self):
        roots = self._selected_group_roots()
        if not roots:
            return messagebox.showinfo("Merge", "Select one or more groups to merge.", parent=self.win)
        chosen_entries = [e for e in self.entries if e[0] in roots]
        chosen_groups = [e[1] for e in chosen_entries]
        preferred_ids = {
            self.preferred_keep[rid]
            for rid, _rows in chosen_entries
            if rid in self.preferred_keep
        }
        backup.backup_database(self.app.db_path, reason="pre-merge")
        n = dd.merge_duplicates(self.app.lib, chosen_groups, preferred_keep_ids=preferred_ids)
        for grp in chosen_groups:
            for r in grp:
                self.merged_track_ids.add(r["id"])
        self.entries = [e for e in self.entries if e[0] not in roots]
        self._rebuild_tree()
        self.app.refresh_playlists()
        self.app.refresh()
        self.app.status.set(f"Merged {n} duplicate track(s).")
        self._update_status()

    def _play_selected_track(self):
        _root_id, row = self._focused_track()
        if row is None:
            return
        lp = _row_get(row, "local_path")
        if lp and hasattr(self.app, "player"):
            try:
                self.app.player.play(row)
            except Exception:
                pass

    def _open_selected_folder(self):
        _root_id, row = self._focused_track()
        if row is not None:
            _open_containing_folder(_row_get(row, "local_path"))

    def _set_selected_as_keeper(self):
        root_id, row = self._focused_track()
        if row is None:
            return
        self.preferred_keep[root_id] = row["id"]
        self._rebuild_tree()

    def _on_double_click(self, event):
        iid = self.tree.identify_row(event.y)
        if iid in self._track_iid_info:
            self.tree.selection_set(iid)
            self._play_selected_track()

    def _on_context_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            is_track = iid in self._track_iid_info
            self.menu.entryconfigure("Play track", state="normal" if is_track else "disabled")
            self.menu.entryconfigure("Open containing folder", state="normal" if is_track else "disabled")
            self.menu.entryconfigure("Keep this copy when merging", state="normal" if is_track else "disabled")
            self.menu.tk_popup(event.x_root, event.y_root)

    def _on_close(self):
        if not self._state["finished"]:
            if not messagebox.askyesno(
                "Fingerprint comparison running",
                "Audio fingerprint comparison is still running. Cancel it and close?",
                parent=self.win,
            ):
                return
            self.pause.clear()
            self.cancel.set()
        self.win.destroy()

    def _worker(self):
        lib = Library(self.app.db_path)
        try:
            self.fingerprint.find_audio_duplicates(
                lib,
                on_count=lambda d, t: self.win.after(0, self._on_count, d, t) if self.win.winfo_exists() else None,
                on_group=lambda r, g, rep: self.win.after(0, self._on_group, r, g, rep) if self.win.winfo_exists() else None,
                cancel=self.cancel,
                pause=self.pause,
            )
        except Exception as exc:
            self.win.after(0, self._on_finish, exc)
            return
        finally:
            lib.close()
        self.win.after(0, self._on_finish, None)


def open_audio_dupes_dialog(app, fingerprint_mod):
    return AudioDupesDialog(app, fingerprint_mod)
