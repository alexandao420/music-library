"""Dialog to find all library tracks sharing the same or visually similar cover art."""
from __future__ import annotations

import io
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from ..db import Library
from ..services import cover_search
from . import table_copy
from .tree_sort import enable_tree_sorting


def open_cover_search_dialog(app, row):
    """Open the cover-art similarity search dialog for `row` (sqlite3.Row)."""
    if row is None:
        return messagebox.showinfo("Find same cover art", "Select a local song first.")
    if not row["local_path"]:
        return messagebox.showinfo("Find same cover art", "The selected song has no local file.")

    info, initial_matches = cover_search.find_matching_covers(app.lib, int(row["id"]), include_similar=True)
    if not info["has_cover"]:
        return messagebox.showinfo(
            "Find same cover art",
            f"'{info['artist'] or '?'} - {info['title'] or '?'}' has no embedded cover art.",
        )

    win = app._toplevel("Find songs with same cover art", "1020x620")
    cancel = threading.Event()
    state = {"indexing": False, "matches": list(initial_matches), "photo": None}
    rows_by_iid: dict[str, object] = {}

    header = ttk.Frame(win, padding=(12, 10))
    header.pack(fill="x")

    thumb_lbl = ttk.Label(header, text="Cover")
    thumb_lbl.pack(side="left", padx=(0, 12))
    if info.get("cover_bytes"):
        try:
            from PIL import Image, ImageTk

            with Image.open(io.BytesIO(info["cover_bytes"])) as img:
                img.thumbnail((64, 64))
                photo = ImageTk.PhotoImage(img)
                state["photo"] = photo
                thumb_lbl.configure(image=photo, text="")
        except Exception:
            thumb_lbl.configure(text=f"Cover\n({len(info['cover_bytes']) // 1024} KB)")

    info_col = ttk.Frame(header)
    info_col.pack(side="left", fill="x", expand=True)
    target_label = f"{info['artist'] or '(Unknown Artist)'} - {info['title'] or '(Untitled)'}"
    ttk.Label(info_col, text=f"Target: {target_label}").pack(anchor="w")
    status_var = tk.StringVar(value="")
    ttk.Label(info_col, textvariable=status_var, style="Dim.TLabel").pack(anchor="w", pady=(2, 0))

    ctrl_col = ttk.Frame(header)
    ctrl_col.pack(side="right")
    similar_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(
        ctrl_col,
        text="Include visually similar covers",
        variable=similar_var,
        command=lambda: _refresh_matches(),
    ).pack(anchor="e")

    btn_top = ttk.Frame(ctrl_col)
    btn_top.pack(anchor="e", pady=(4, 0))
    index_btn = ttk.Button(btn_top, text="Index unindexed covers", style="Side.TButton")
    index_btn.pack(side="left", padx=(0, 6))
    stop_btn = ttk.Button(btn_top, text="Stop", style="Side.TButton", state="disabled")
    stop_btn.pack(side="left")

    pbar = ttk.Progressbar(win, mode="determinate", length=200)
    pbar.pack(fill="x", padx=12, pady=(0, 6))

    mid = ttk.Frame(win, padding=(12, 0))
    mid.pack(fill="both", expand=True)
    cols = ("match", "artist", "title", "album", "year", "path")
    tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
    specs = (
        ("match", "Match", 120, "w"),
        ("artist", "Artist", 180, "w"),
        ("title", "Title", 220, "w"),
        ("album", "Album", 180, "w"),
        ("year", "Year", 60, "center"),
        ("path", "File Path", 260, "w"),
    )
    for cid, title, width, anchor in specs:
        tree.heading(cid, text=title, anchor=anchor)
        tree.column(cid, width=width, anchor=anchor, stretch=(cid in ("title", "album", "path")))
    enable_tree_sorting(tree, [(cid, title) for cid, title, _w, _a in specs], numeric_cols=("year",))
    table_copy.enable_table_copy(tree, status_var=app.status, menu_factory=app._new_menu, bind_right_click=True)
    ysb = ttk.Scrollbar(mid, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=ysb.set)
    tree.pack(side="left", fill="both", expand=True)
    ysb.pack(side="left", fill="y")

    def _populate(matches):
        state["matches"] = matches
        rows_by_iid.clear()
        tree.delete(*tree.get_children())
        n_exact = 0
        n_sim = 0
        for idx, m in enumerate(matches, 1):
            r = m["row"]
            iid = str(idx)
            rows_by_iid[iid] = r
            if m["distance"] == 0:
                n_exact += 1
            else:
                n_sim += 1
            tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    m["match_type"],
                    r["artist"] or "",
                    r["title"] or "",
                    (r["album"] if "album" in r.keys() else "") or "",
                    (r["year"] if "year" in r.keys() else "") or "",
                    r["local_path"] or "",
                ),
            )
        unidx = cover_search.count_unindexed_covers(app.lib)
        unidx_txt = f" · {unidx} unindexed" if unidx else " · all covers indexed"
        status_var.set(f"Found {len(matches)} track(s) ({n_exact} exact, {n_sim} similar){unidx_txt}.")

    def _refresh_matches():
        _info, matches = cover_search.find_matching_covers(
            app.lib,
            int(row["id"]),
            include_similar=bool(similar_var.get()),
        )
        _populate(matches)

    def _start_index(force=False):
        if state["indexing"]:
            return
        unidx = cover_search.count_unindexed_covers(app.lib)
        if not force and unidx == 0:
            _refresh_matches()
            return
        state["indexing"] = True
        cancel.clear()
        index_btn.configure(state="disabled")
        stop_btn.configure(state="normal")
        pbar.configure(maximum=max(unidx, 1), value=0)
        status_var.set(f"Indexing {unidx} unindexed cover(s)...")

        def on_count(done, total):
            if win.winfo_exists():
                win.after(0, lambda: (
                    pbar.configure(maximum=max(total, 1), value=done),
                    status_var.set(f"Indexing covers: {done}/{total}..."),
                ))

        def on_done(res, err=None):
            if not win.winfo_exists():
                return
            state["indexing"] = False
            index_btn.configure(state="normal")
            stop_btn.configure(state="disabled")
            pbar.configure(value=0)
            if err:
                status_var.set(f"Cover indexing failed: {err}")
                return
            _refresh_matches()

        def worker():
            lib = Library(app.db_path)
            try:
                res = cover_search.index_cover_hashes(lib, force=force, on_count=on_count, cancel=cancel)
            except Exception as exc:
                win.after(0, on_done, None, exc)
                return
            finally:
                lib.close()
            win.after(0, on_done, res, None)

        threading.Thread(target=worker, daemon=True).start()

    index_btn.configure(command=lambda: _start_index(force=False))
    stop_btn.configure(command=cancel.set)

    def _selected_rows():
        sel = tree.selection()
        if not sel:
            sel = tree.get_children()
        return [rows_by_iid[iid] for iid in sel if iid in rows_by_iid]

    def _edit_selected():
        chosen = _selected_rows()
        if not chosen:
            return
        app.edit_tags(rows=chosen)

    def _save_playlist():
        chosen = _selected_rows()
        if not chosen:
            return
        default_name = (row["album"] if "album" in row.keys() and row["album"] else "") or f"{info['title']} (Cover)"
        name = simpledialog.askstring("Save as playlist", "Playlist name:", initialvalue=default_name, parent=win)
        if not name or not name.strip():
            return
        clean = " ".join(name.split())
        tracks = [{"artist": r["artist"], "title": r["title"], "url": r["spotify_url"] or r["youtube_url"]} for r in chosen]
        with app.lib.tx():
            app.lib.add_playlist(clean, tracks, source="local", owner="(yours)")
        app.refresh_playlists()
        app.refresh()
        app.status.set(f"Saved {len(chosen)} track(s) to playlist '{clean}'.")

    bot = ttk.Frame(win, padding=(12, 10))
    bot.pack(fill="x")
    ttk.Button(bot, text="Select all", style="Side.TButton", command=lambda: tree.selection_set(tree.get_children())).pack(side="left")
    ttk.Button(bot, text="Edit tags & cover...", style="Accent.TButton", command=_edit_selected).pack(side="left", padx=(6, 0))
    ttk.Button(bot, text="Save as playlist...", style="Side.TButton", command=_save_playlist).pack(side="left", padx=(6, 0))
    ttk.Button(bot, text="Close", style="Side.TButton", command=lambda: _on_close()).pack(side="right")

    def _on_close():
        cancel.set()
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", _on_close)

    _populate(initial_matches)
    if cover_search.count_unindexed_covers(app.lib) > 0:
        _start_index(force=False)
