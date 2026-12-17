"""Dialog for choosing parallel file-scan thread count (HDD vs SSD)."""
import tkinter as tk
from tkinter import ttk

from ..scan_config import SCAN_WORKER_PRESETS, get_scan_workers, set_scan_workers


def open_scan_perf_dialog(app):
    """Open a resizable dialog explaining and saving the `scan_workers` setting."""
    win = app._toplevel("Scan performance (HDD / SSD)", "620x520")
    win.minsize(540, 440)
    win.transient(app)
    win.grab_set()
    win.resizable(True, True)

    cur = get_scan_workers(app.lib)
    var = tk.IntVar(value=cur)

    # Bottom bar packed first so Save/Cancel always remain visible when resized.
    btns = ttk.Frame(win, padding=(14, 6, 14, 14))
    btns.pack(side="bottom", fill="x")

    body = ttk.Frame(win, padding=(14, 14, 14, 6))
    body.pack(side="top", fill="both", expand=True)

    ttk.Label(
        body,
        text="Choose how many files to read at the same time during library scans:",
        font=("", 10, "bold"),
    ).pack(anchor="w", pady=(0, 4))

    ttk.Label(
        body,
        text=(
            "Applies to: Scan folder, Write artist/title tags, Sync album/year/genre from files, "
            "Find invalid / corrupt files, and Organize files.\n"
            "All database writes always stay single-threaded and safe."
        ),
        justify="left",
        foreground="#555",
        wraplength=560,
    ).pack(anchor="w", pady=(0, 12))

    for count, title, guidance in SCAN_WORKER_PRESETS:
        row = ttk.Frame(body)
        row.pack(fill="x", anchor="w", pady=4)
        ttk.Radiobutton(row, text=title, variable=var, value=count).pack(anchor="w")
        ttk.Label(
            row,
            text=guidance,
            wraplength=540,
            justify="left",
            foreground="#555",
        ).pack(anchor="w", padx=(22, 0))

    def _save():
        chosen = set_scan_workers(app.lib, var.get())
        if hasattr(app, "status"):
            app.status.set(f"Scan performance set to {chosen} thread(s).")
        win.destroy()

    ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right")
    ttk.Button(btns, text="Save", command=_save, style="Accent.TButton").pack(side="right", padx=(0, 8))

    win.bind("<Escape>", lambda _e: win.destroy())
    win.update_idletasks()
    w = max(620, win.winfo_reqwidth())
    h = max(520, win.winfo_reqheight())
    px = app.winfo_rootx() + (app.winfo_width() - w) // 2
    py = app.winfo_rooty() + (app.winfo_height() - h) // 2
    win.geometry(f"{w}x{h}+{max(0, px)}+{max(0, py)}")
    return win
