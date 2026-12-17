"""Keeping the library in order: imports, folder scans, relinking, duplicates, fingerprints, tags, deleting songs'
files and the stats dashboard."""
import sqlite3
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .. import backup
from .. import dedupe as dd
from .. import files, importers, stats, tags, tool_history
from .common import FILE_CHECK_EVERY, _fmt, _import_summary
from . import table_copy
from .tree_sort import enable_tree_sorting


class LibraryTools:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def import_url(self, kind):
        what = "playlist or album" if kind == "spotify" else "playlist"
        url = simpledialog.askstring("Import", f"Paste a public {kind.title()} {what} URL:")
        if url:
            fn = importers.import_spotify if kind == "spotify" else importers.import_youtube
            self.run_bg(f"Importing {kind}", lambda lib, log: _import_summary(fn(lib, url.strip()), kind))

    def import_profile(self):
        text = simpledialog.askstring(
            "Import Spotify profile",
            "Paste one or more Spotify profile links (open.spotify.com/user/...), separated by spaces.\n"
            "Every public playlist the profile page lists is imported (usually about 10 per profile):")
        urls = [u for u in (text or "").replace(",", " ").split() if u]
        if not urls:
            return
        bad = [u for u in urls if "open.spotify.com/user/" not in u]
        if bad:
            return messagebox.showerror("Import Spotify profile", f"Not a Spotify profile link:\n{bad[0]}")

        def work(lib, job):
            lines, cancelled = [], job.cancel.is_set
            for u in urls:
                if cancelled():
                    break
                r = importers.import_spotify_profile(lib, u, on_count=job.count, cancel=job.cancel, log=job)
                note = f", {r['total'] - r['listed']} not shown by Spotify" if r["total"] > r["listed"] else ""
                lines.append(f"{r['owner'] or u}: {len(r['imported'])} playlists, {r['tracks']} tracks"
                             f"{', %d failed' % len(r['failed']) if r['failed'] else ''}{note}")
            return "\n".join(lines)

        self.run_bg("Importing profile", work, cancellable=True)

    def import_json(self):
        paths = filedialog.askopenfilenames(title="Old playlist JSON files", filetypes=[("JSON", "*.json")])
        if paths:
            self.run_bg("Importing JSON", lambda lib, log: [importers.import_legacy_json(lib, p) for p in paths])

    def scan(self):
        folder = filedialog.askdirectory(title="Music folder to scan")
        if folder:
            self.run_bg("Scanning", lambda lib, job: files.format_scan_summary(files.scan_folder(lib, folder, on_count=job.count, cancel=job.cancel)),
                        cancellable=True)

    # ---- files deleted or moved away outside musiclib --------------------------------------------------------
    def _check_files_soon(self, event=None):
        """Look, on a thread of its own, for songs whose file was deleted or moved away: at start, when the window
        comes back to the front (after deleting files in Explorer, say) and when a song can't be played for want of
        its file. Cooldown scales up automatically for large libraries so FocusIn doesn't hammer the disk."""
        now = time.monotonic()
        local_n = (self._stats or {}).get("local", 0)
        cooldown = max(FILE_CHECK_EVERY, min(600.0, local_n / 200.0))
        if now < self._files_checked_at + cooldown:
            return
        if self._files_checking:  # a look began before this was asked for (files may have gone since): look again
            self._files_again = True
            return
        self._files_checking, self._files_checked_at = True, now
        paths = files.local_paths(self.lib)
        threading.Thread(target=lambda: self.q.put(("gone", files.gone_files(paths))), daemon=True).start()

    def _files_gone(self, gone):
        """The check found these {track id: file} gone: forget the files, so the Local column, the Missing filter and
        Download missing see those songs as missing. Songs on a drive that is not connected are never among them."""
        self._files_checking = False
        if self._files_again:
            self._files_again, self._files_checked_at = False, 0.0
            self.after_idle(self._check_files_soon)
        if not gone:
            return
        if self.busy:  # a background task is writing to the library: once it is done
            return self.after(5000, lambda: self._files_gone(gone))
        try:
            n = files.forget_files(self.lib, gone)
        except sqlite3.Error:
            return self.after(5000, lambda: self._files_gone(gone))
        if n:
            self._base = None
            self.refresh_playlists()
            self.refresh()
            if self.view.get() == "playlists":
                self.pl_page.refresh()
            self.status.set(f"{n} song(s) lost their file (deleted or moved): they show as missing now, and "
                            "Download > Download missing can get them again.")

    def prune(self):
        self.run_bg("Pruning", lambda lib, log: f"Forgot {files.prune_missing_files(lib)} deleted file(s).")

    # ---- deleting songs' files (to the Recycle Bin) -----------------------------------------------------------
    def delete_song_files(self, rows=None):
        """Move the files of the selected songs (or of `rows`) to the Recycle Bin, after asking. The songs stay in
        the library and in their playlists, as missing, so Download missing can get them again."""
        rows = rows if rows is not None else self._selected_rows()
        have = {r["id"]: r["local_path"] for r in rows if r["local_path"]}
        if not have:
            return messagebox.showinfo("Delete from computer", "Select songs that have a file first.")
        what = f"the file\n{next(iter(have.values()))}\n" if len(have) == 1 else f"the files of {len(have)} songs "
        if messagebox.askyesno("Delete from computer", f"Move {what}to the {files.BIN}?\n\nThe songs stay in your "
                               "library and in their playlists, as missing: Download missing can get them again.",
                               icon="warning", default="no"):
            self._trash_files(have)

    def _trash_files(self, have, done=""):
        """Move {track id: file} to the Recycle Bin on a background task and forget those files, so their songs
        show as missing. A song that is playing stops first (Windows cannot move an open file). `done` starts the
        status line."""
        if self.busy:
            return messagebox.showinfo("Busy", "Another task is still running.")
        self.player.let_go(set(have.values()))

        def work(lib, job):
            left = set(files.trash(list(have.values())))
            gone = {tid: p for tid, p in have.items() if p not in left}
            files.forget_files(lib, gone)
            return len(gone), sorted(left)

        self.run_bg(f"Moving {len(have)} file(s) to the {files.BIN}", work,
                    on_done=lambda res: self._files_trashed(res, done))

    def _files_trashed(self, res, done=""):
        n, left = res
        if self.view.get() == "playlists":
            self.pl_page.refresh()
        self.status.set((done + "; " if done else "") + f"moved {n} file(s) to the {files.BIN}: their songs show as "
                        "missing now")
        if left:
            more = f"\n...and {len(left) - 10} more" if len(left) > 10 else ""
            messagebox.showwarning("Delete from computer", f"{len(left)} file(s) stayed where they were: another "
                                   "program has them open, or you said no when Windows asked to delete them for good."
                                   "\n\n" + "\n".join(left[:10]) + more)

    def relink(self):
        found = files.find_relinks(self.lib)
        if not found:
            return messagebox.showinfo("Relink", "No loose files need relinking.")
        shown = [f"{(o['artist'] + ' - ') if o['artist'] else ''}{o['title']}   ->   {t['artist']} - {t['title']}"
                 for o, t, _ in found[:12]]
        more = f"\n...and {len(found) - 12} more" if len(found) > 12 else ""
        if messagebox.askyesno("Relink", f"{len(found)} downloaded/scanned file(s) are really tracks already in "
                               "your library but were added as separate entries. Merge them (the file, play "
                               "count and playlists move onto the library track)?\n\n" + "\n".join(shown) + more):
            n = files.apply_relinks(self.lib, found)
            self.refresh()
            self.status.set(f"Relinked {n} track(s).")

    def dedupe(self):
        result = {"groups": [], "cancelled": False}

        def work(lib, job):
            result["groups"] = dd.find_duplicates(
                lib,
                on_progress=job.count,
                cancel=job.cancel,
                pause=job.pause,
            )
            result["cancelled"] = job.cancel.is_set()
            return len(result["groups"])

        def done(_n):
            if result["cancelled"]:
                self.status.set("Duplicate search cancelled.")
                if not result["groups"]:
                    return
            groups = result["groups"]
            if not groups:
                messagebox.showinfo("Duplicates", "No near-duplicates found.")
                return
            self._dedupe_dialog(groups, "by name")

        self.run_bg("Finding duplicate names", work, on_done=done, cancellable=True)

    def dedupe_audio(self):
        from .. import fingerprint

        if not fingerprint.fpcalc_path():
            return self._need_fpcalc()
        self._dedupe_audio_live(fingerprint)

    def _dedupe_audio_live(self, fingerprint):
        from ..db import Library
        from .common import _eta

        win = self._toplevel("Comparing audio fingerprints (live)", "980x560")
        cancel = threading.Event()
        pause = threading.Event()

        top = ttk.Frame(win, padding=(10, 8))
        top.pack(fill="x")
        status_var = tk.StringVar(value="Preparing fingerprint comparison...")
        ttk.Label(top, textvariable=status_var, style="Dim.TLabel").pack(side="left", fill="x", expand=True)
        resume_btn = ttk.Button(top, text="Resume", style="Accent.TButton", command=lambda: _resume(), state="disabled")
        resume_btn.pack(side="right", padx=(6, 0))
        stop_btn = ttk.Button(top, text="Stop", style="Side.TButton", command=lambda: _stop())
        stop_btn.pack(side="right", padx=(8, 0))
        pbar = ttk.Progressbar(win, mode="determinate", length=200)
        pbar.pack(fill="x", padx=10, pady=(0, 6))

        lb = self._listbox(win, selectmode="extended")
        lb.pack(fill="both", expand=True, padx=10)

        bot = ttk.Frame(win, padding=(10, 8))
        bot.pack(fill="x")
        ttk.Label(
            bot,
            text="Partial results appear as they are found. You can select and merge groups before the scan finishes.",
            style="Dim.TLabel",
        ).pack(anchor="w", pady=(0, 6))

        entries = []  # list of [root_id, group_rows]
        merged_track_ids = set()
        state = {"done": 0, "total": 0, "t0": time.monotonic(), "paused_at": None, "finished": False}

        def _fmt_group(g):
            return " | ".join(_fmt(r) + f" [{r['local_path']}]" for r in g)

        def _update_status():
            if not win.winfo_exists():
                return
            d, tot = state["done"], state["total"]
            n_grp = len(entries)
            if state["finished"]:
                prefix = "Stopped" if cancel.is_set() else "Done"
                status_var.set(f"{prefix}: compared {d}/{tot} tracks · {n_grp} duplicate group(s)")
            elif pause.is_set():
                status_var.set(f"Paused: compared {d}/{tot} tracks · {n_grp} duplicate group(s) found")
            else:
                eta = ""
                elapsed = time.monotonic() - state["t0"]
                if d >= 50 and elapsed > 2.0 and d < tot:
                    eta = f" · ~{_eta(elapsed / d * (tot - d))} left"
                status_var.set(f"Comparing {d}/{tot} tracks{eta} · {n_grp} duplicate group(s) found")

        def _on_count(done, total):
            if not win.winfo_exists():
                return
            state["done"] = done
            state["total"] = total
            if total > 0:
                pbar.configure(maximum=total, value=done)
            _update_status()

        def _on_group(root_id, group_rows, replaced_root):
            if not win.winfo_exists():
                return
            live_rows = [r for r in group_rows if r["id"] not in merged_track_ids]
            if len(live_rows) < 2:
                return
            # Remove replaced_root if it was previously merged into root_id
            for idx in range(len(entries) - 1, -1, -1):
                if entries[idx][0] == replaced_root:
                    entries.pop(idx)
                    lb.delete(idx)
            # Update existing root_id row or append new one
            for idx, (rid, _old) in enumerate(entries):
                if rid == root_id:
                    was_sel = idx in lb.curselection()
                    entries[idx][1] = live_rows
                    lb.delete(idx)
                    lb.insert(idx, _fmt_group(live_rows))
                    if was_sel:
                        lb.selection_set(idx)
                    _update_status()
                    return
            entries.append([root_id, live_rows])
            lb.insert("end", _fmt_group(live_rows))
            _update_status()

        def _on_finish(err=None):
            if not win.winfo_exists():
                return
            state["finished"] = True
            stop_btn.configure(state="disabled")
            resume_btn.configure(state="disabled")
            _update_status()
            if err:
                messagebox.showerror("Comparing audio fingerprints", str(err), parent=win)
            elif not entries and not cancel.is_set():
                messagebox.showinfo(
                    "Duplicates",
                    "No audio duplicates among fingerprinted files.\n"
                    "(Run Library > Fingerprint local files first.)",
                    parent=win,
                )

        def _stop():
            if state["finished"]:
                return
            pause.set()
            state["paused_at"] = time.monotonic()
            stop_btn.configure(state="disabled")
            resume_btn.configure(state="normal")
            _update_status()

        def _resume():
            if state["finished"]:
                return
            if state["paused_at"] is not None:
                state["t0"] += time.monotonic() - state["paused_at"]
                state["paused_at"] = None
            pause.clear()
            resume_btn.configure(state="disabled")
            stop_btn.configure(state="normal")
            _update_status()

        def _select_all(flag):
            if flag:
                lb.selection_set(0, "end")
            else:
                lb.selection_clear(0, "end")

        def _apply_selected():
            sel = sorted(lb.curselection())
            if not sel:
                return messagebox.showinfo("Merge", "Select one or more groups to merge.", parent=win)
            chosen = [entries[i][1] for i in sel]
            backup.backup_database(self.db_path, reason="pre-merge")
            n = dd.merge_duplicates(self.lib, chosen)
            for grp in chosen:
                for r in grp:
                    merged_track_ids.add(r["id"])
            for i in reversed(sel):
                entries.pop(i)
                lb.delete(i)
            self.refresh_playlists()
            self.refresh()
            self.status.set(f"Merged {n} duplicate track(s).")
            _update_status()

        btn_row = ttk.Frame(bot)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Select all", style="Side.TButton", command=lambda: _select_all(True)).pack(side="left")
        ttk.Button(btn_row, text="Select none", style="Side.TButton", command=lambda: _select_all(False)).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Merge selected", style="Accent.TButton", command=_apply_selected).pack(side="right")

        def _on_close():
            cancel.set()
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _on_close)

        def worker():
            lib = Library(self.db_path)
            try:
                fingerprint.find_audio_duplicates(
                    lib,
                    on_count=lambda d, t: win.after(0, _on_count, d, t) if win.winfo_exists() else None,
                    on_group=lambda r, g, rep: win.after(0, _on_group, r, g, rep) if win.winfo_exists() else None,
                    cancel=cancel,
                    pause=pause,
                )
            except Exception as exc:
                win.after(0, _on_finish, exc)
                return
            finally:
                lib.close()
            win.after(0, _on_finish, None)

        threading.Thread(target=worker, daemon=True).start()

    def _need_fpcalc(self):
        messagebox.showinfo("Chromaprint needed",
                            "Audio fingerprints need the free 'fpcalc' tool.\n\n1. Download Chromaprint from "
                            "https://acoustid.org/chromaprint\n2. Put fpcalc.exe on your PATH (or set MUSICLIB_FPCALC)\n"
                            "3. Restart the app.")

    def fingerprint_files(self):
        from .. import fingerprint

        if not fingerprint.fpcalc_path():
            return self._need_fpcalc()

        def work(lib, job):
            skip_fail = tool_history.seen_ids(lib, "fingerprint_fail")
            fail_buf = []

            def on_fail(tid):
                fail_buf.append(tid)
                if len(fail_buf) >= 20:
                    tool_history.mark_many(lib, "fingerprint_fail", fail_buf, status="fail")
                    fail_buf.clear()

            try:
                done, failed = fingerprint.fingerprint_library(
                    lib,
                    progress=job,
                    on_count=job.count,
                    cancel=job.cancel,
                    pause=job.pause,
                    skip_ids=skip_fail,
                    on_fail=on_fail,
                )
            finally:
                if fail_buf:
                    tool_history.mark_many(lib, "fingerprint_fail", fail_buf, status="fail")
            skipped_note = f" (skipped {len(skip_fail)} previously failed)" if skip_fail else ""
            return f"Fingerprinted {done}, failed {failed}{skipped_note}"

        self.run_bg("Fingerprinting local files (can take a long time)", work, cancellable=True)

    def _dedupe_dialog(self, groups, how, show_path=False):
        win = self._toplevel(f"{len(groups)} duplicate groups ({how})", "960x520")
        lb = self._listbox(win, selectmode="extended")
        for g in groups:
            lb.insert("end", " | ".join(_fmt(r) + (f" [{r['local_path']}]" if show_path else "") for r in g))
        lb.pack(fill="both", expand=True)
        ttk.Label(win, text="Select groups to merge (none selected = cancel). Review: different songs can look alike.",
                  padding=6).pack()

        def apply():
            chosen = [groups[i] for i in lb.curselection()]
            if chosen:
                backup.backup_database(self.db_path, reason="pre-merge")
                n = dd.merge_duplicates(self.lib, chosen)
                messagebox.showinfo("Merged", f"Removed {n} duplicate track(s).", parent=win)
                self.refresh_playlists()
                self.refresh()
            win.destroy()

        ttk.Button(win, text="Merge selected", command=apply, style="Accent.TButton").pack(pady=6)

    def sync_tags_from_files(self):
        from .. import tag_fixer

        seen = tool_history.seen_ids(self.lib, "sync_db_tags")
        use_skip = True
        if seen:
            # Check quickly if there are any unchecked tracks with empty metadata
            target_cols = ("album", "year", "genre", "track_number")
            cols = {r["name"] for r in self.lib.conn.execute("PRAGMA table_info(tracks)")}
            active_cols = [c for c in target_cols if c in cols]
            pending = 0
            if active_cols:
                cond = " OR ".join(f"COALESCE(TRIM({c}), '')=''" for c in active_cols)
                for r in self.lib.conn.execute(f"SELECT id FROM tracks WHERE local_path IS NOT NULL AND ({cond})"):
                    if int(r["id"]) not in seen:
                        pending += 1
            if pending == 0:
                if not messagebox.askyesno(
                    "Sync tags from files",
                    f"All {len(seen)} track(s) with empty album/year/genre/track# were already checked from disk.\n\n"
                    "Re-scan all of them anyway (use this if you edited files outside the app)?",
                ):
                    return
                use_skip = False

        def work(lib, job):
            buf = []

            def flush():
                if buf:
                    tool_history.mark_many(lib, "sync_db_tags", buf)
                    buf.clear()

            def on_checked(tid):
                buf.append(tid)
                if len(buf) >= 100:
                    flush()

            try:
                res = tag_fixer.sync_db_tags_from_files(
                    lib,
                    skip_ids=seen if use_skip else None,
                    on_checked=on_checked,
                    on_count=job.count,
                    cancel=job.cancel,
                    pause=job.pause,
                )
            finally:
                flush()
            prefix = "Cancelled. " if res.get("cancelled") else ""
            skipped = res.get("skipped_history", 0)
            skip_note = f" ({skipped} already-checked skipped)" if skipped else ""
            return f"{prefix}Synced album/year/genre for {res['updated']} of {res['checked']} track(s) from files{skip_note}."

        self.run_bg(
            "Syncing tags from files",
            work,
            on_done=lambda msg: (self.refresh(), self.show_detail(), self.status.set(msg), messagebox.showinfo("Sync tags from files", msg)),
            cancellable=True,
        )

    def tag_files(self):
        pl = self._playlist_arg()
        sel_local = [r for r in self._selected_rows() if r["local_path"]]
        rows = None
        label = "Checking tags"
        if sel_local:
            scope = f"playlist '{pl}'" if pl else "library"
            choice = messagebox.askyesnocancel(
                "Write tags",
                f"Check only the {len(sel_local)} selected track(s)?\n\n"
                f"Yes = Selected ({len(sel_local)})\n"
                f"No = Entire {scope}\n"
                f"Cancel = Abort",
            )
            if choice is None:
                return
            if choice:
                rows = sel_local
                label = f"Checking tags ({len(sel_local)})"

        skip_ids = None
        if rows is None:
            seen = tool_history.seen_ids(self.lib, "write_tags")
            if seen:
                skip_ids = seen
                all_local = {int(r["id"]) for r in self.lib.tracks(playlist=pl, local=True)}
                pending = len(all_local - seen)
                if pending == 0:
                    if not messagebox.askyesno(
                        "Write tags",
                        f"All {len(all_local)} local file(s) were already checked.\n\n"
                        "Re-scan all of them anyway?",
                    ):
                        return
                    skip_ids = None

        def scan(lib, job):
            buf = []

            def flush():
                if buf:
                    tool_history.mark_many(lib, "write_tags", buf)
                    buf.clear()

            def on_checked(tid):
                buf.append(tid)
                if len(buf) >= 50:
                    flush()

            try:
                todo, _ = tags.tag_library(
                    lib,
                    pl,
                    rows=rows,
                    skip_ids=skip_ids,
                    on_checked=on_checked,
                    on_count=job.count,
                    cancel=job.cancel,
                    pause=job.pause,
                )
            finally:
                flush()
            return todo, job.cancel.is_set()

        self.run_bg(label, scan, on_done=lambda res: self._tag_confirm(res, pl), cancellable=True)

    def _tag_confirm(self, result, pl):
        todo, cancelled = result
        if cancelled:
            self.status.set(f"Tag check cancelled ({len(todo)} file(s) found so far; progress saved).")
            return
        if not todo:
            return messagebox.showinfo("Tags", "All checked local files already have artist and title tags.")
        if messagebox.askyesno("Write tags", f"{len(todo)} file(s) have an empty artist/title tag.\n"
                                             "Fill them in from the library (existing tags are kept)?"):
            def apply_work(lib, job):
                buf = []

                def flush():
                    if buf:
                        tool_history.mark_many(lib, "write_tags", buf)
                        buf.clear()

                def on_checked(tid):
                    buf.append(tid)
                    if len(buf) >= 50:
                        flush()

                try:
                    _, changed = tags.tag_library(
                        lib,
                        pl,
                        apply=True,
                        todo=todo,
                        progress=job,
                        on_count=job.count,
                        cancel=job.cancel,
                        pause=job.pause,
                        on_checked=on_checked,
                    )
                finally:
                    flush()
                return "Tagged %d file(s)." % len(changed)

            self.run_bg("Writing tags", apply_work, cancellable=True)

    def scan_performance(self):
        from .scan_perf_dialog import open_scan_perf_dialog
        open_scan_perf_dialog(self)

    def show_stats(self):
        out = Path(tempfile.gettempdir()) / "musiclib_dashboard.html"
        stats.write_html(self.lib, out)
        webbrowser.open(out.as_uri())
        self.status.set(f"Dashboard written to {out}")
        
    def edit_tags(self, rows=None):
        from .tag_editor import open_tag_editor
        open_tag_editor(self, self._selected_rows() if rows is None else rows)

    def find_same_cover(self, row=None):
        from .cover_search_dialog import open_cover_search_dialog
        target = row if row is not None else (self._selected_rows()[:1] or [None])[0]
        open_cover_search_dialog(self, target)

    def organize_files(self, rows=None):
        from .organizer_dialog import open_organizer_dialog

        open_organizer_dialog(self, rows=rows)

    def backup_db(self):
        out = backup.backup_database(self.db_path, reason="manual")
        if out is None:
            return messagebox.showinfo("Backup", "No database file to back up yet.")
        self.status.set(f"Backup saved to {out}")
        messagebox.showinfo("Backup", f"Database backup saved to:\n{out}")

    def _set_bg_fix_button(self, visible, label="Show Tag Fixer"):
        btn = getattr(self, "_bg_fix_btn", None)
        if btn is None:
            return
        if visible:
            btn.configure(text=label)
            if not btn.winfo_ismapped():
                btn.pack(side="right", padx=(6, 6), pady=1)
        else:
            btn.pack_forget()

    def _show_bg_fix_dialog(self):
        dlg = getattr(self, "_fix_tags_dialog", None)
        if dlg is not None and dlg.win.winfo_exists():
            dlg.bring_to_front()
        else:
            self._set_bg_fix_button(False)

    def _set_bg_autofill_button(self, visible, label="Show Auto-fill"):
        btn = getattr(self, "_bg_autofill_btn", None)
        if btn is None:
            return
        if visible:
            btn.configure(text=label)
            if not btn.winfo_ismapped():
                btn.pack(side="right", padx=(6, 6), pady=1)
        else:
            btn.pack_forget()

    def _show_bg_autofill_dialog(self):
        dlg = getattr(self, "_autofill_dialog", None)
        if dlg is not None and dlg.win.winfo_exists():
            dlg.bring_to_front()
        else:
            self._set_bg_autofill_button(False)

    def fix_tags_and_names(self, rows=None):
        from .fix_tags_dialog import FixTagsDialog

        existing = getattr(self, "_fix_tags_dialog", None)
        if existing is not None and existing.win.winfo_exists():
            if existing._busy or rows is None:
                existing.bring_to_front()
                return existing
            existing._on_close()

        explicit_rows = rows is not None
        pool = [r for r in (rows if explicit_rows else self._selected_rows()) if r["local_path"]]
        if not self.lib.tracks(local=True):
            return messagebox.showinfo("Fix tags & filenames", "No local files in library yet.")
        self._fix_tags_dialog = FixTagsDialog(self, pool, explicit_rows=explicit_rows)
        return self._fix_tags_dialog

    def autofill_tags(self, rows=None):
        from .autofill_dialog import AutofillDialog

        existing = getattr(self, "_autofill_dialog", None)
        if existing is not None and existing.win.winfo_exists():
            if existing._busy or rows is None:
                existing.bring_to_front()
                return existing
            existing._on_close()

        explicit_rows = rows is not None
        pool = [r for r in (rows if explicit_rows else self._selected_rows()) if r["local_path"]]
        if not self.lib.tracks(local=True):
            return messagebox.showinfo("Auto-fill tags & covers", "No local files in library yet.")
        self._autofill_dialog = AutofillDialog(self, pool, explicit_rows=explicit_rows)
        return self._autofill_dialog

    def remove_from_library(self, rows=None):
        rows = rows if rows is not None else self._selected_rows()
        if not rows:
            return messagebox.showinfo("Remove from library", "Select the song(s) to remove first.")
        if not messagebox.askyesno(
            "Remove from library",
            f"Remove {len(rows)} song(s) from your library database?\n\n"
            "(Files on disk are NOT deleted; a database backup will be created first.)",
            icon="warning",
            default="no",
        ):
            return
        paths = {r["local_path"] for r in rows if r["local_path"]}
        if paths:
            self.player.let_go(paths)
        backup.backup_database(self.db_path, reason="pre-remove")
        n = files.remove_tracks(self.lib, [r["id"] for r in rows])
        self._base = None
        self.refresh_playlists()
        self.refresh()
        self.status.set(f"Removed {n} song(s) from the library.")

    def find_invalid_files(self):
        from ..services import library_audit
        from .common import _eta

        win = self._toplevel("Find invalid / corrupt files (live)", "1020x580")
        cancel = threading.Event()
        pause = threading.Event()

        top = ttk.Frame(win, padding=(10, 8))
        top.pack(fill="x")
        status_var = tk.StringVar(value="Preparing invalid file scan...")
        ttk.Label(top, textvariable=status_var, style="Dim.TLabel").pack(side="left", fill="x", expand=True)
        skip_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Skip already checked", variable=skip_var).pack(side="right", padx=(8, 0))
        reset_btn = ttk.Button(top, text="Reset history", style="Side.TButton", command=lambda: _reset_hist())
        reset_btn.pack(side="right", padx=(6, 0))
        resume_btn = ttk.Button(top, text="Resume", style="Accent.TButton", command=lambda: _resume(), state="disabled")
        resume_btn.pack(side="right", padx=(6, 0))
        stop_btn = ttk.Button(top, text="Stop", style="Side.TButton", command=lambda: _stop())
        stop_btn.pack(side="right", padx=(8, 0))
        pbar = ttk.Progressbar(win, mode="determinate", length=200)
        pbar.pack(fill="x", padx=10, pady=(0, 6))

        mid = ttk.Frame(win, padding=(10, 0))
        mid.pack(fill="both", expand=True)
        cols = ("sel", "track", "reason", "size", "path")
        tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse")
        table_copy.enable_table_copy(tree, status_var=self.status, menu_factory=self._new_menu, bind_right_click=True)
        inv_specs = (
            ("sel", "Del", 44, "center"),
            ("track", "Artist - Title", 240, "w"),
            ("reason", "Reason", 230, "w"),
            ("size", "Size", 80, "e"),
            ("path", "File Path", 380, "w"),
        )
        for cid, title, width, anchor in inv_specs:
            tree.heading(cid, text=title, anchor=anchor)
            tree.column(cid, width=width, anchor=anchor, stretch=(cid in ("reason", "path")))
        enable_tree_sorting(tree, [(cid, title) for cid, title, _w, _a in inv_specs], numeric_cols=("size",))
        ysb = ttk.Scrollbar(mid, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=ysb.set)
        tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="left", fill="y")

        items_by_iid = {}
        selected = {}
        state = {"done": 0, "total": 0, "t0": time.monotonic(), "paused_at": None, "finished": False, "seq": 0}

        _fmt_size = library_audit.format_file_size

        def _update_status():
            if not win.winfo_exists():
                return
            d, tot = state["done"], state["total"]
            n_bad = len(items_by_iid)
            if state["finished"]:
                prefix = "Stopped" if cancel.is_set() else "Done"
                status_var.set(f"{prefix}: checked {d}/{tot} file(s) · {n_bad} invalid file(s)")
            elif pause.is_set():
                status_var.set(f"Paused: checked {d}/{tot} file(s) · {n_bad} invalid file(s) found")
            else:
                eta = ""
                elapsed = time.monotonic() - state["t0"]
                if d >= 50 and elapsed > 2.0 and d < tot:
                    eta = f" · ~{_eta(elapsed / d * (tot - d))} left"
                status_var.set(f"Checking {d}/{tot} file(s){eta} · {n_bad} invalid file(s) found")

        def _on_count(done, total):
            if not win.winfo_exists():
                return
            state["done"] = done
            state["total"] = total
            if total > 0:
                pbar.configure(maximum=total, value=done)
            _update_status()

        def _on_found(item):
            if not win.winfo_exists():
                return
            state["seq"] += 1
            iid = str(state["seq"])
            items_by_iid[iid] = item
            selected[iid] = True
            label = f"{item['artist'] or '?'} - {item['title'] or '?'}"
            tree.insert(
                "",
                "end",
                iid=iid,
                values=("☑", label, item["reason"], _fmt_size(item["size"]), item["local_path"]),
            )
            _update_status()

        def _toggle(iid):
            if iid not in selected:
                return
            selected[iid] = not selected[iid]
            vals = list(tree.item(iid, "values"))
            vals[0] = "☑" if selected[iid] else "☐"
            tree.item(iid, values=vals)

        tree.bind("<Button-1>", lambda e: _toggle(tree.identify_row(e.y)))
        tree.bind("<space>", lambda _e: [_toggle(i) for i in tree.selection()])

        def _select_all(flag):
            for iid in list(selected):
                selected[iid] = flag
                vals = list(tree.item(iid, "values"))
                vals[0] = "☑" if flag else "☐"
                tree.item(iid, values=vals)

        def _stop():
            if state["finished"]:
                return
            pause.set()
            state["paused_at"] = time.monotonic()
            stop_btn.configure(state="disabled")
            resume_btn.configure(state="normal")
            _update_status()

        def _resume():
            if state["finished"]:
                return
            if state["paused_at"] is not None:
                state["t0"] += time.monotonic() - state["paused_at"]
                state["paused_at"] = None
            pause.clear()
            resume_btn.configure(state="disabled")
            stop_btn.configure(state="normal")
            _update_status()

        def _on_finish(err=None):
            if not win.winfo_exists():
                return
            state["finished"] = True
            stop_btn.configure(state="disabled")
            resume_btn.configure(state="disabled")
            _update_status()
            if err:
                messagebox.showerror("Find invalid files", str(err), parent=win)
            elif not items_by_iid and not cancel.is_set():
                messagebox.showinfo("Find invalid files", "No invalid or corrupt audio files found.", parent=win)

        bot = ttk.Frame(win, padding=(10, 8))
        bot.pack(fill="x")
        remove_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            bot,
            text="Also remove from library (otherwise keep as missing)",
            variable=remove_var,
        ).pack(anchor="w", pady=(0, 6))

        btn_row = ttk.Frame(bot)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Select all", style="Side.TButton", command=lambda: _select_all(True)).pack(side="left")
        ttk.Button(btn_row, text="Select none", style="Side.TButton", command=lambda: _select_all(False)).pack(side="left", padx=(6, 0))

        def _trash_selected():
            chosen_iids = [iid for iid, on in selected.items() if on and iid in items_by_iid]
            if not chosen_iids:
                return messagebox.showinfo("Delete invalid files", "Select at least one file.", parent=win)
            if not messagebox.askyesno(
                "Move to Recycle Bin",
                f"Move {len(chosen_iids)} invalid file(s) to the {files.BIN}?",
                icon="warning",
                default="no",
                parent=win,
            ):
                return
            chosen = [items_by_iid[iid] for iid in chosen_iids]
            res = library_audit.trash_invalid_tracks(
                self.lib,
                self.db_path,
                chosen,
                remove_from_library=remove_var.get(),
                release_paths_fn=self.player.let_go,
            )
            left, gone_items = res.left_paths, res.gone_items
            for iid in chosen_iids:
                if items_by_iid[iid]["local_path"] not in left:
                    items_by_iid.pop(iid, None)
                    selected.pop(iid, None)
                    tree.delete(iid)
            self._base = None
            self.refresh_playlists()
            self.refresh()
            self.status.set(f"Moved {len(gone_items)} invalid file(s) to the {files.BIN}.")
            _update_status()
            if left:
                messagebox.showwarning(
                    "Some files could not be moved",
                    f"{len(left)} file(s) stayed on disk (in use or declined).",
                    parent=win,
                )

        ttk.Button(
            btn_row,
            text=f"Move selected to {files.BIN}",
            style="Accent.TButton",
            command=_trash_selected,
        ).pack(side="right")

        def _on_close():
            cancel.set()
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _on_close)

        def _reset_hist():
            n = tool_history.clear_history(self.lib, "invalid_files")
            status_var.set(f"Cleared history for {n} file(s). Re-open to scan all files again.")

        skip_ids = tool_history.seen_ids(self.lib, "invalid_files") if skip_var.get() else set()

        def worker():
            try:
                library_audit.run_invalid_scan_with_history(
                    self.db_path,
                    skip_ids=skip_ids,
                    on_count=lambda d, t: win.after(0, _on_count, d, t) if win.winfo_exists() else None,
                    on_found=lambda it: win.after(0, _on_found, it) if win.winfo_exists() else None,
                    cancel=cancel,
                    pause=pause,
                )
            except Exception as exc:
                win.after(0, _on_finish, exc)
                return
            win.after(0, _on_finish, None)

        threading.Thread(target=worker, daemon=True).start()

    def clean_empty_folders(self):
        from ..services import folder_cleanup, library_audit

        win = self._toplevel("Clean empty / cover-only folders", "1000x600")
        cancel = threading.Event()
        state = {"busy": False, "seq": 0}
        items_by_iid = {}
        selected = {}

        top = ttk.Frame(win, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Folder:").pack(side="left")
        root_var = tk.StringVar(value=folder_cleanup.infer_music_root(self.lib))
        root_entry = ttk.Entry(top, textvariable=root_var)
        root_entry.pack(side="left", fill="x", expand=True, padx=(6, 6))

        def _browse():
            if state["busy"]:
                return
            chosen = filedialog.askdirectory(title="Select music root folder", initialdir=root_var.get() or None, parent=win)
            if chosen:
                root_var.set(chosen)

        browse_btn = ttk.Button(top, text="Browse...", style="Side.TButton", command=_browse)
        browse_btn.pack(side="left", padx=(0, 6))

        cover_var = tk.BooleanVar(value=True)
        cover_chk = ttk.Checkbutton(top, text="Include cover-only folders", variable=cover_var)
        cover_chk.pack(side="left", padx=(0, 8))

        scan_btn = ttk.Button(top, text="Scan", style="Accent.TButton")
        scan_btn.pack(side="left", padx=(0, 6))
        stop_btn = ttk.Button(top, text="Stop", style="Side.TButton", state="disabled")
        stop_btn.pack(side="left")

        status_var = tk.StringVar(value="Choose a root folder and click Scan.")
        ttk.Label(win, textvariable=status_var, style="Dim.TLabel", padding=(10, 0)).pack(fill="x")
        pbar = ttk.Progressbar(win, mode="indeterminate", length=200)
        pbar.pack(fill="x", padx=10, pady=(4, 6))

        mid = ttk.Frame(win, padding=(10, 0))
        mid.pack(fill="both", expand=True)
        cols = ("sel", "kind", "covers", "size", "path")
        tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse")
        table_copy.enable_table_copy(tree, status_var=self.status, menu_factory=self._new_menu, bind_right_click=True)
        specs = (
            ("sel", "Del", 44, "center"),
            ("kind", "Type", 110, "w"),
            ("covers", "Cover files", 180, "w"),
            ("size", "Size", 80, "e"),
            ("path", "Folder Path", 520, "w"),
        )
        for cid, title, width, anchor in specs:
            tree.heading(cid, text=title, anchor=anchor)
            tree.column(cid, width=width, anchor=anchor, stretch=(cid in ("covers", "path")))
        enable_tree_sorting(tree, [(cid, title) for cid, title, _w, _a in specs], numeric_cols=("size",))
        ysb = ttk.Scrollbar(mid, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=ysb.set)
        tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="left", fill="y")

        def _toggle(iid):
            if state["busy"] or iid not in selected:
                return
            selected[iid] = not selected[iid]
            vals = list(tree.item(iid, "values"))
            vals[0] = "☑" if selected[iid] else "☐"
            tree.item(iid, values=vals)

        tree.bind("<Button-1>", lambda e: _toggle(tree.identify_row(e.y)))
        tree.bind("<space>", lambda _e: [_toggle(i) for i in tree.selection()])

        def _select_all(flag):
            if state["busy"]:
                return
            for iid in list(selected):
                selected[iid] = flag
                vals = list(tree.item(iid, "values"))
                vals[0] = "☑" if flag else "☐"
                tree.item(iid, values=vals)

        bot = ttk.Frame(win, padding=(10, 8))
        bot.pack(fill="x")
        sel_all_btn = ttk.Button(bot, text="Select all", style="Side.TButton", command=lambda: _select_all(True))
        sel_all_btn.pack(side="left")
        sel_none_btn = ttk.Button(bot, text="Select none", style="Side.TButton", command=lambda: _select_all(False))
        sel_none_btn.pack(side="left", padx=(6, 0))
        del_btn = ttk.Button(bot, text=f"Move selected to {files.BIN}", style="Accent.TButton", state="disabled")
        del_btn.pack(side="right")

        def _set_busy(flag, determinate=False):
            state["busy"] = flag
            st_idle = "disabled" if flag else "normal"
            scan_btn.configure(state=st_idle)
            browse_btn.configure(state=st_idle)
            cover_chk.configure(state=st_idle)
            sel_all_btn.configure(state=st_idle)
            sel_none_btn.configure(state=st_idle)
            stop_btn.configure(state="normal" if flag else "disabled")
            if flag:
                del_btn.configure(state="disabled")
                pbar.configure(mode="determinate" if determinate else "indeterminate")
                if not determinate:
                    pbar.start(12)
            else:
                pbar.stop()
                pbar.configure(mode="determinate", value=0)
                del_btn.configure(state="normal" if items_by_iid else "disabled")

        def _clear_tree():
            items_by_iid.clear()
            selected.clear()
            tree.delete(*tree.get_children())

        def _start_scan():
            root = root_var.get().strip()
            if not root or not Path(root).is_dir():
                return messagebox.showwarning("Clean folders", "Choose an existing folder first.", parent=win)
            cancel.clear()
            _clear_tree()
            _set_busy(True, determinate=False)
            status_var.set("Scanning folders...")
            include_covers = bool(cover_var.get())

            def on_prog(scanned, found):
                if win.winfo_exists():
                    win.after(0, lambda: status_var.set(f"Scanned {scanned} folder(s) · {found} removable found..."))

            def on_done(found, err=None):
                if not win.winfo_exists():
                    return
                _set_busy(False)
                if err:
                    status_var.set("Scan failed.")
                    return messagebox.showerror("Clean folders", str(err), parent=win)
                n_empty = 0
                n_cover = 0
                for item in found:
                    state["seq"] += 1
                    iid = str(state["seq"])
                    items_by_iid[iid] = item
                    selected[iid] = True
                    if item["kind"] == "Empty":
                        n_empty += 1
                    else:
                        n_cover += 1
                    tree.insert(
                        "",
                        "end",
                        iid=iid,
                        values=(
                            "☑",
                            item["kind"],
                            item["cover_names"] or "—",
                            library_audit.format_file_size(item["size"]),
                            item["path"],
                        ),
                    )
                prefix = "Stopped" if cancel.is_set() else "Done"
                status_var.set(f"{prefix}: {len(found)} folder(s) ({n_empty} empty, {n_cover} cover-only).")
                del_btn.configure(state="normal" if found else "disabled")

            def worker():
                try:
                    found = folder_cleanup.scan_empty_folders(
                        root,
                        include_cover_only=include_covers,
                        on_progress=on_prog,
                        cancel=cancel,
                    )
                except Exception as exc:
                    win.after(0, on_done, [], exc)
                    return
                win.after(0, on_done, found, None)

            threading.Thread(target=worker, daemon=True).start()

        def _start_delete():
            chosen_iids = [iid for iid, on in selected.items() if on and iid in items_by_iid]
            if not chosen_iids:
                return messagebox.showinfo("Clean folders", "Select at least one folder.", parent=win)
            if not messagebox.askyesno(
                f"Move to {files.BIN}",
                f"Move {len(chosen_iids)} empty / cover-only folder(s) to the {files.BIN}?",
                icon="warning",
                default="no",
                parent=win,
            ):
                return
            cancel.clear()
            _set_busy(True, determinate=True)
            pbar.configure(maximum=len(chosen_iids), value=0)
            status_var.set(f"Moving {len(chosen_iids)} folder(s) to {files.BIN}...")
            chosen_paths = [items_by_iid[iid]["path"] for iid in chosen_iids]
            include_covers = bool(cover_var.get())

            def on_prog(done, total):
                if win.winfo_exists():
                    win.after(0, lambda: (
                        pbar.configure(maximum=max(total, 1), value=done),
                        status_var.set(f"Moved {done}/{total} folder(s)..."),
                    ))

            def on_done(res, err=None):
                if not win.winfo_exists():
                    return
                if err:
                    _set_busy(False)
                    status_var.set("Cleanup failed.")
                    return messagebox.showerror("Clean folders", str(err), parent=win)
                deleted_set = set(res.deleted)
                for iid in list(chosen_iids):
                    if items_by_iid[iid]["path"] in deleted_set:
                        items_by_iid.pop(iid, None)
                        selected.pop(iid, None)
                        if tree.exists(iid):
                            tree.delete(iid)
                _set_busy(False)
                msg = (
                    f"Moved {len(res.deleted)} folder(s) to {files.BIN}"
                    f" ({len(res.skipped)} skipped, {len(res.failed)} failed)."
                )
                status_var.set(msg)
                self.status.set(msg)
                if res.failed:
                    messagebox.showwarning(
                        "Some folders could not be moved",
                        f"{len(res.failed)} folder(s) stayed on disk (in use or declined).",
                        parent=win,
                    )

            def worker():
                try:
                    res = folder_cleanup.delete_folders(
                        chosen_paths,
                        include_cover_only=include_covers,
                        on_progress=on_prog,
                        cancel=cancel,
                    )
                except Exception as exc:
                    win.after(0, on_done, None, exc)
                    return
                win.after(0, on_done, res, None)

            threading.Thread(target=worker, daemon=True).start()

        scan_btn.configure(command=_start_scan)
        stop_btn.configure(command=cancel.set)
        del_btn.configure(command=_start_delete)
        root_entry.bind("<Return>", lambda _e: _start_scan())

        def _on_close():
            cancel.set()
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _on_close)
