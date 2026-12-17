"""Modal dialog for editing ID3 tags and embedded cover art (single track or batch)."""
import io
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import files, log, tags
from ..normalize import track_key

_logger = log.get_logger(__name__)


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
        "620x580" if batch else "600x540",
    )
    win.resizable(True, True)
    win.minsize(520, 440)

    # Pin the action bar at the bottom FIRST so Save/Cancel never get clipped off-screen
    actions = ttk.Frame(win, padding=(14, 8, 14, 12))
    actions.pack(side="bottom", fill="x")

    # Scrollable middle container so all fields remain reachable at any window size
    body_wrap = ttk.Frame(win)
    body_wrap.pack(side="top", fill="both", expand=True)

    bg = app.p["bg"] if hasattr(app, "p") and "bg" in app.p else "#18181b"
    canvas = tk.Canvas(body_wrap, bg=bg, highlightthickness=0, borderwidth=0)
    vsb = ttk.Scrollbar(body_wrap, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=vsb.set)
    vsb.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)

    main = ttk.Frame(canvas, padding=14)
    main_id = canvas.create_window((0, 0), window=main, anchor="nw")
    main.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(main_id, width=e.width))

    if batch:
        batch_lbl = ttk.Label(
            main,
            text=f"Batch editing {len(rows)} tracks ({len(local_rows)} local files). "
                 "Tick the fields you want to overwrite across all selected tracks:",
            wraplength=540,
        )
        batch_lbl.pack(anchor="w", pady=(0, 10))
        main.bind("<Configure>", lambda e: (
            canvas.configure(scrollregion=canvas.bbox("all")),
            batch_lbl.configure(wraplength=max(260, e.width - 28)),
        ))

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

    def save():
        try:
            _save_impl()
        except Exception as exc:
            _logger.exception("Failed to save tags")
            messagebox.showerror("Save tags", str(exc), parent=win)

    def _save_impl():
        updates = {}
        for key, _, _ in fields_spec:
            if not batch or checks_map[key].get():
                updates[key] = vars_map[key].get().strip()

        if not updates and not cover_state["changed"]:
            return win.destroy()

        merge_on_conflict = False
        if "artist" in updates or "title" in updates:
            conflicts = []
            finder = getattr(app.lib, "find_metadata_conflict", None)
            for r in rows:
                if finder is not None:
                    c = finder(r["id"], updates)
                else:
                    na = updates.get("artist", r["artist"] or "").strip()
                    nt = updates.get("title", r["title"] or "").strip()
                    c = (
                        app.lib.conn.execute(
                            "SELECT id, artist, title, local_path, spotify_url, youtube_url FROM tracks WHERE key=? AND id<>?",
                            (track_key(na, nt), r["id"]),
                        ).fetchone()
                        if nt
                        else None
                    )
                if c is not None:
                    conflicts.append((r, c))
            if conflicts:
                if len(rows) == 1:
                    r0, c0 = conflicts[0]
                    new_artist = updates.get("artist", r0["artist"] or "")
                    new_title = updates.get("title", r0["title"] or "")
                    sim = None
                    if not c0["local_path"] or files.file_gone(c0["local_path"]):
                        audio_line = "Audio comparison: Existing track has no local file (playlist-only)."
                    elif not r0["local_path"] or not Path(r0["local_path"]).exists():
                        audio_line = "Audio comparison: Current track has no local file."
                    else:
                        audio_line = "Audio comparison: Could not compare audio files."
                        try:
                            verdict, sim, _fa, _fb = files.compare_audio_files(
                                c0["local_path"], r0["local_path"],
                                fp_a=c0["fingerprint"] if "fingerprint" in c0.keys() else None,
                                dur_a=c0["duration"] if "duration" in c0.keys() else None,
                                dur_b=r0["duration"] if "duration" in r0.keys() else None,
                                threshold=0.90,
                            )
                            if verdict == "same":
                                pct = f" ({sim:.0%} match)" if sim is not None else " (identical file)"
                                audio_line = f"Audio comparison: SAME AUDIO{pct}."
                            elif sim is not None:
                                audio_line = f"Audio comparison: DIFFERENT AUDIO ({sim:.0%} match)."
                            else:
                                audio_line = "Audio comparison: UNVERIFIED (fpcalc unavailable — treated as different)."
                        except Exception as exc:
                            _logger.debug("Audio comparison failed in tag_editor", exc_info=True)
                            audio_line = f"Audio comparison failed ({exc})."
                    can_offer_merge = sim is not None and sim > 0.90
                    if can_offer_merge:
                        existing_name = Path(c0["local_path"]).name if c0["local_path"] else "no file"
                        choice = messagebox.askyesnocancel(
                            "Duplicate track",
                            f"'{new_artist} - {new_title}' already exists in your library.\n"
                            f"Existing file: {existing_name}\n"
                            f"{audio_line}\n\n"
                            "Yes: Merge into the existing track\n"
                            "No (default): Save separately as '[Alt N]'\n"
                            "Cancel: Go back and edit the title",
                            default="no",
                            parent=win,
                        )
                        if choice is None:
                            return
                        if choice:
                            merge_on_conflict = True
                        else:
                            updates["title"] = files.next_alt_title(app.lib, new_artist, new_title)
                    else:
                        alt_title = files.next_alt_title(app.lib, new_artist, new_title)
                        updates["title"] = alt_title
                        if hasattr(app, "status"):
                            app.status.set(
                                f"Saved separately as '{alt_title}' (audio similarity <= 90% — merge disabled)."
                            )
                else:
                    prompt = (
                        f"{len(conflicts)} track(s) already exist in your library under the new artist/title.\n\n"
                        "Do you want to merge the colliding tracks into the existing ones?"
                    )
                    if not messagebox.askyesno("Duplicate track", prompt, parent=win):
                        return
                    merge_on_conflict = True

        paths_to_release = {r["local_path"] for r in local_rows if r["local_path"]}
        if paths_to_release:
            app.player.let_go(paths_to_release)

        def work(lib, job):
            saved_files = 0
            for idx, r in enumerate(rows):
                job.count(idx, len(rows))
                lib.update_track_metadata(r["id"], updates, merge_on_conflict=merge_on_conflict)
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
    win.bind("<Escape>", lambda _e: win.destroy())
