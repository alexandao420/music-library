
"""Modal dialog for editing ID3 tags and embedded cover art (single track or batch)."""
import io
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import tags


def open_tag_editor(app, rows):
    """Open the metadata & cover art editor for `rows` (list of sqlite3.Row)."""
    if not rows:
        return messagebox.showinfo("Edit Tags", "Select at least one track first.")

    batch = len(rows) > 1
    local_rows = [r for r in rows if r["local_path"] and Path(r["local_path"]).exists()]

    keys = rows[0].keys()
    initial = {
        "artist": rows[0]["artist"] or "",
        "title": rows[0]["title"] or "",
        "album": rows[0]["album"] if "album" in keys and rows[0]["album"] else "",
        "year": rows[0]["year"] if "year" in keys and rows[0]["year"] else "",
        "genre": rows[0]["genre"] if "genre" in keys and rows[0]["genre"] else "",
        "track_number": rows[0]["track_number"] if "track_number" in keys and rows[0]["track_number"] else "",
    }
    if local_rows:
        file_meta = tags.read_metadata(local_rows[0]["local_path"])
        for k, v in file_meta.items():
            if v and not initial[k]:
                initial[k] = v

    win = app._toplevel(
        f"Edit Tags & Cover ({len(rows)} tracks)" if batch else f"Edit Tags — {initial['title']}",
        "560x470",
    )
    win.resizable(False, False)

    main = ttk.Frame(win, padding=14)
    main.pack(fill="both", expand=True)

    if batch:
        ttk.Label(
            main,
            text=f"Batch editing {len(rows)} tracks ({len(local_rows)} local files). "
                 "Tick the fields you want to overwrite across all selected tracks:",
            wraplength=520,
        ).pack(anchor="w", pady=(0, 10))

    form = ttk.Frame(main)
    form.pack(fill="x")

    fields_spec = [
        ("artist", "Artist", not batch),
        ("title", "Title", not batch),
        ("album", "Album", not batch),
        ("year", "Year", not batch),
        ("genre", "Genre", not batch),
        ("track_number", "Track #", not batch),
    ]

    vars_map = {}
    checks_map = {}

    for idx, (key, label, default_checked) in enumerate(fields_spec):
        chk_var = tk.BooleanVar(value=default_checked)
        val_var = tk.StringVar(value="" if (batch and key in ("title", "track_number")) else initial[key])
        checks_map[key] = chk_var
        vars_map[key] = val_var

        if batch:
            cb = ttk.Checkbutton(form, text=label, variable=chk_var)
            cb.grid(row=idx, column=0, sticky="w", padx=(0, 8), pady=4)
        else:
            ttk.Label(form, text=label + ":").grid(row=idx, column=0, sticky="w", padx=(0, 8), pady=4)

        entry = ttk.Entry(form, textvariable=val_var, width=48)
        entry.grid(row=idx, column=1, sticky="ew", pady=4)
        entry.bind("<KeyRelease>", lambda e, k=key: checks_map[k].set(True))

    form.columnconfigure(1, weight=1)

    cover_frame = ttk.LabelFrame(main, text="Embedded Cover Art (Local Files)", padding=10)
    cover_frame.pack(fill="x", pady=(14, 10))

    cover_state = {"bytes": None, "mime": "image/jpeg", "changed": False, "photo": None}
    preview_lbl = ttk.Label(cover_frame, text="No cover" if not local_rows else "Loading...")
    preview_lbl.pack(side="left", padx=(0, 12))

    def _render_preview(raw_bytes):
        if not raw_bytes:
            preview_lbl.configure(image="", text="No embedded cover")
            return
        try:
            from PIL import Image, ImageTk
            img = Image.open(io.BytesIO(raw_bytes))
            img.thumbnail((96, 96))
            photo = ImageTk.PhotoImage(img)
            cover_state["photo"] = photo
            preview_lbl.configure(image=photo, text="")
        except Exception:
            preview_lbl.configure(image="", text=f"Cover ({len(raw_bytes) // 1024} KB)")

    if local_rows:
        existing_cover = tags.read_cover(local_rows[0]["local_path"])
        _render_preview(existing_cover)

    def choose_cover():
        p = filedialog.askopenfilename(
            parent=win,
            title="Select Cover Image",
            filetypes=[("Images", "*.jpg *.jpeg *.png"), ("All files", "*.*")],
        )
        if not p:
            return
        data = Path(p).read_bytes()
        mime = "image/png" if p.lower().endswith(".png") else "image/jpeg"
        cover_state["bytes"] = data
        cover_state["mime"] = mime
        cover_state["changed"] = True
        _render_preview(data)

    btns_cover = ttk.Frame(cover_frame)
    btns_cover.pack(side="left", fill="y")
    ttk.Button(btns_cover, text="Choose Image...", command=choose_cover).pack(anchor="w", pady=2)
    if not local_rows:
        ttk.Label(btns_cover, text="(Only tracks with local files receive cover art)", foreground="gray").pack(anchor="w")

    actions = ttk.Frame(main)
    actions.pack(fill="x", pady=(8, 0))

    def save():
        updates = {}
        for key, _, _ in fields_spec:
            if not batch or checks_map[key].get():
                updates[key] = vars_map[key].get().strip()

        if not updates and not cover_state["changed"]:
            return win.destroy()

        paths_to_release = {r["local_path"] for r in local_rows if r["local_path"]}
        if paths_to_release:
            app.player.let_go(paths_to_release)

        def work(lib, job):
            saved_files = 0
            for idx, r in enumerate(rows):
                job.count(idx, len(rows))
                lib.update_track_metadata(r["id"], updates)
                lp = r["local_path"]
                if lp and Path(lp).exists():
                    try:
                        tags.write_full_tags(
                            lp,
                            updates,
                            cover_bytes=cover_state["bytes"] if cover_state["changed"] else None,
                            cover_mime=cover_state["mime"],
                        )
                        saved_files += 1
                    except Exception as exc:
                        job(f"[tag error] {lp}: {exc}")
            return f"Updated {len(rows)} track(s) ({saved_files} local file(s) written)."

        win.destroy()
        app.run_bg(
            "Saving tags",
            work,
            on_done=lambda msg: (app.refresh(), app.show_detail(), app.status.set(msg)),
        )

    ttk.Button(actions, text="Cancel", command=win.destroy).pack(side="right", padx=(6, 0))
    ttk.Button(actions, text="Save Changes", command=save, style="Accent.TButton").pack(side="right")