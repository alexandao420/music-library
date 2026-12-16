"""Modal dialog to preview and apply folder organization for local audio files."""
import os
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import backup, organizer
from . import table_copy
from .tree_sort import enable_tree_sorting
from .common import _fmt


def _default_dest(app, rows):
    saved = app.lib.get_setting("organize_dest")
    if saved and Path(saved).exists():
        return saved
    paths = [Path(r["local_path"]).parent for r in rows if r["local_path"]]
    if paths:
        try:
            return os.path.commonpath([str(p) for p in paths])
        except ValueError:
            return str(paths[0])
    return str(Path(app.db_path).resolve().parent)


def open_organizer_dialog(app, rows=None):
    """Open the Organize Files modal dialog with live preview before moving."""
    if app.busy:
        return messagebox.showinfo("Busy", "Another task is still running.")

    selected = rows if rows is not None else app._selected_rows()
    selected_local = [r for r in selected if r["local_path"]]
    all_local = app.lib.tracks(local=True)
    if not all_local:
        return messagebox.showinfo("Organize files", "No local files in the library.")

    win = app._toplevel("Organize files into folders", "980x580")
    win.minsize(780, 440)
    win.grab_set()

    dest_var = tk.StringVar(value=_default_dest(app, selected_local or all_local))
    layout_var = tk.StringVar(value=app.lib.get_setting("organize_layout") or "artist_album_year")
    scope_var = tk.StringVar(value="selected" if selected_local else "all")
    clean_empty_var = tk.BooleanVar(value=True)

    state = {"moves": [], "stats": {}}

    top = ttk.Frame(win, padding=(12, 12, 12, 6))
    top.pack(fill="x")

    # Destination folder
    dest_row = ttk.Frame(top)
    dest_row.pack(fill="x", pady=(0, 8))
    ttk.Label(dest_row, text="Destination folder:", width=18).pack(side="left")
    dest_entry = ttk.Entry(dest_row, textvariable=dest_var)
    dest_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))

    def browse_dest():
        chosen = filedialog.askdirectory(
            parent=win,
            title="Choose destination folder",
            initialdir=dest_var.get() or str(Path.home()),
        )
        if chosen:
            dest_var.set(chosen)
            refresh_preview()

    ttk.Button(dest_row, text="Browse...", command=browse_dest).pack(side="left")

    # Layout + Scope
    opts_row = ttk.Frame(top)
    opts_row.pack(fill="x", pady=(0, 6))
    ttk.Label(opts_row, text="Folder layout:", width=18).pack(side="left")
    for key, label in organizer.LAYOUTS.items():
        ttk.Radiobutton(
            opts_row, text=label, value=key, variable=layout_var, command=lambda: refresh_preview()
        ).pack(side="left", padx=(0, 12))

    scope_row = ttk.Frame(top)
    scope_row.pack(fill="x", pady=(0, 4))
    ttk.Label(scope_row, text="Scope:", width=18).pack(side="left")
    ttk.Radiobutton(
        scope_row,
        text=f"All local songs ({len(all_local)})",
        value="all",
        variable=scope_var,
        command=lambda: refresh_preview(),
    ).pack(side="left", padx=(0, 12))
    sel_rb = ttk.Radiobutton(
        scope_row,
        text=f"Selected songs ({len(selected_local)})",
        value="selected",
        variable=scope_var,
        state="normal" if selected_local else "disabled",
        command=lambda: refresh_preview(),
    )
    sel_rb.pack(side="left", padx=(0, 16))
    ttk.Checkbutton(
        scope_row,
        text="Remove empty folders after moving",
        variable=clean_empty_var,
    ).pack(side="right")

    # Preview tree
    mid = ttk.Frame(win, padding=(12, 4, 12, 6))
    mid.pack(fill="both", expand=True)

    cols = ("song", "src", "dst")
    tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="none")
    tree.heading("song", text="Song")
    tree.heading("src", text="Current path")
    tree.heading("dst", text="New path")
    enable_tree_sorting(tree, (("song", "Song"), ("src", "Current path"), ("dst", "New path")))
    table_copy.enable_table_copy(tree, status_var=app.status, menu_factory=app._new_menu, bind_right_click=True)
    tree.column("song", width=230, anchor="w")
    tree.column("src", width=340, anchor="w")
    tree.column("dst", width=340, anchor="w")

    ysb = ttk.Scrollbar(mid, orient="vertical", command=tree.yview)
    xsb = ttk.Scrollbar(mid, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
    tree.grid(row=0, column=0, sticky="nsew")
    ysb.grid(row=0, column=1, sticky="ns")
    xsb.grid(row=1, column=0, sticky="ew")
    mid.rowconfigure(0, weight=1)
    mid.columnconfigure(0, weight=1)

    # Bottom bar
    bot = ttk.Frame(win, padding=(12, 6, 12, 12))
    bot.pack(fill="x")
    summary_var = tk.StringVar(value="")
    ttk.Label(bot, textvariable=summary_var, style="Dim.TLabel").pack(side="left")

    move_btn = ttk.Button(bot, text="Move files", style="Accent.TButton")
    move_btn.pack(side="right", padx=(6, 0))
    ttk.Button(bot, text="Cancel", command=win.destroy).pack(side="right")
    ttk.Button(bot, text="Refresh preview", command=lambda: refresh_preview()).pack(side="right", padx=(0, 6))

    def refresh_preview():
        tree.delete(*tree.get_children())
        dest = dest_var.get().strip()
        if not dest:
            state["moves"], state["stats"] = [], {}
            summary_var.set("Choose a destination folder to preview.")
            move_btn.configure(state="disabled")
            return

        target_rows = selected_local if scope_var.get() == "selected" else all_local
        moves, st = organizer.plan_organize(app.lib, dest, layout=layout_var.get(), rows=target_rows)
        state["moves"], state["stats"] = moves, st

        for m in moves:
            tree.insert("", "end", values=(_fmt(m), m["src"], m["dst"]))

        parts = [f"{st['to_move']} file(s) to move", f"{st['already_ok']} already in place"]
        if st["missing"]:
            parts.append(f"{st['missing']} missing on disk")
        summary_var.set(" · ".join(parts))
        move_btn.configure(state="normal" if moves else "disabled")

    def apply():
        moves = state["moves"]
        if not moves:
            return
        dest = dest_var.get().strip()
        if not dest:
            return messagebox.showerror("Organize files", "Choose a destination folder.", parent=win)

        if not messagebox.askyesno(
            "Organize files",
            f"Move {len(moves)} file(s) into:\n{dest}\n\nand update their paths in the library?",
            parent=win,
        ):
            return

        app.lib.set_settings({
            "organize_dest": dest,
            "organize_layout": layout_var.get(),
        })
        app.player.let_go({m["src"] for m in moves})
        remove_empty = clean_empty_var.get()
        win.destroy()

        def work(lib, job):
            job("Creating database backup...")
            backup.backup_database(app.db_path, reason="pre-organize")
            return organizer.apply_organize(
                lib,
                moves,
                remove_empty=remove_empty,
                dest_root=dest,
                on_count=job.count,
                cancel=job.cancel,
                progress=job,
            )

        def done(res):
            app._base = None
            app.refresh_playlists()
            app.refresh()
            msg = f"Moved {res['moved']} file(s)."
            if res["removed_dirs"]:
                msg += f" Removed {res['removed_dirs']} empty folder(s)."
            if res["failed"]:
                preview_err = "\n".join(f"{p}: {err}" for p, err in res["failed"][:8])
                more = f"\n...and {len(res['failed']) - 8} more" if len(res["failed"]) > 8 else ""
                messagebox.showwarning("Organize files", f"{msg}\n\n{len(res['failed'])} failed:\n{preview_err}{more}")
            else:
                messagebox.showinfo("Organize files", msg)
            app.status.set(msg)

        app.run_bg("Organizing files", work, on_done=done, cancellable=True)

    move_btn.configure(command=apply)
    dest_entry.bind("<Return>", lambda e: refresh_preview())
    refresh_preview()
