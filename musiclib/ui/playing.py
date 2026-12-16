"""The player bar and playback: what plays next, play counts, and putting the queue back as the last session left it."""
import json
import os
import sqlite3
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .. import pick, visualizer
from .. import player as audio
from .common import SESSION_EVERY, COVER, _fmt, _mmss


class Playing:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _build_player_bar(self):
        p = self.p
        bar = ttk.Frame(self, style="Card.TFrame", padding=(12, 8))
        bar.pack(side="bottom", fill="x")
        self._placeholder = tk.PhotoImage(width=COVER, height=COVER)
        self._placeholder.put(p["surface2"], to=(0, 0, COVER, COVER))
        self.cover = tk.Label(bar, image=self._placeholder, bg=p["surface"], borderwidth=0)
        self.cover.pack(side="left", padx=(0, 12))
        self._cover_img = self._placeholder

        info = ttk.Frame(bar, style="Card.TFrame")
        info.pack(side="left", fill="x", expand=True)
        self.now_title = tk.StringVar(value="Nothing playing")
        self.now_artist = tk.StringVar(value="Double-click a track, or press Random pick")
        title_row = ttk.Frame(info, style="Card.TFrame")
        title_row.pack(fill="x")
        title_lbl = ttk.Label(title_row, textvariable=self.now_title, style="Title.TLabel")
        title_lbl.pack(side="left")
        self.player_menu_btn = ttk.Button(
            title_row,
            text="⋯",
            style="Side.TButton",
            width=3,
            state="disabled",
            command=self._open_player_menu,
        )
        self.player_menu_btn.pack(side="left", padx=(8, 0))
        artist_lbl = ttk.Label(info, textvariable=self.now_artist, style="CardDim.TLabel")
        artist_lbl.pack(anchor="w")
        for w in (self.cover, title_row, title_lbl, artist_lbl):
            w.bind("<Button-3>", lambda e: self._player_track_menu(e.x_root, e.y_root))
        seekrow = ttk.Frame(info, style="Card.TFrame")
        seekrow.pack(fill="x", pady=(4, 0))
        self.pos_text = tk.StringVar(value="0:00")
        self.dur_text = tk.StringVar(value="0:00")
        ttk.Label(seekrow, textvariable=self.pos_text, style="CardDim.TLabel", width=5).pack(side="left")
        self.seek_var = tk.DoubleVar(value=0)
        self.seek = ttk.Scale(seekrow, from_=0, to=100, variable=self.seek_var, orient="horizontal")
        self.seek.pack(side="left", fill="x", expand=True, padx=4)
        self.seek.bind("<ButtonPress-1>", lambda e: setattr(self, "_dragging", True))
        self.seek.bind("<ButtonRelease-1>", self._seek_release)
        ttk.Label(seekrow, textvariable=self.dur_text, style="CardDim.TLabel", width=5).pack(side="left")

        viz_box = ttk.Frame(bar, style="Card.TFrame")
        viz_box.pack(side="left", padx=(10, 4))
        self.visualizer = visualizer.WinampVisualizer(
            viz_box,
            get_state=lambda: (self.player.current is not None and not self.player.paused, self.player.position()),
            on_mode_change=self._on_viz_mode,
        )
        self.visualizer.set_palette(p)
        self.visualizer.pack(side="top")
        self.audio_info_var = tk.StringVar(value="")
        ttk.Label(viz_box, textvariable=self.audio_info_var, style="CardDim.TLabel", anchor="center").pack(
            side="top", fill="x", pady=(2, 0)
        )

        ctl = ttk.Frame(bar, style="Card.TFrame")
        ctl.pack(side="left", padx=14)
        ttk.Button(ctl, text="⏮", style="Tool.TButton", width=3, command=self.player.previous).pack(side="left")
        self.play_btn = ttk.Button(ctl, text="▶", style="Tool.TButton", width=3, command=self.toggle_play)
        self.play_btn.pack(side="left", padx=2)
        ttk.Button(ctl, text="■", style="Tool.TButton", width=3, command=self.stop_playback).pack(side="left", padx=(0, 2))
        ttk.Button(ctl, text="⏭", style="Tool.TButton", width=3, command=self.player.next).pack(side="left")

        extra = ttk.Frame(bar, style="Card.TFrame")
        extra.pack(side="left")
        self.shuffle_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(extra, text="Shuffle", style="Toggle.TCheckbutton", variable=self.shuffle_var,
                        command=lambda: self.player.set_shuffle(self.shuffle_var.get())).pack(side="left")
        self.repeat_text = tk.StringVar(value="Repeat: off")
        ttk.Button(extra, textvariable=self.repeat_text, style="Side.TButton", width=11,
                   command=self._cycle_repeat).pack(side="left", padx=4)
        ttk.Label(extra, text="Vol", style="CardDim.TLabel").pack(side="left", padx=(8, 2))
        self.vol = ttk.Scale(extra, from_=0, to=1, orient="horizontal", length=90,
                             command=lambda v: self.player.set_volume(float(v)))
        self.vol.set(self.player.volume)
        self.vol.pack(side="left")
        self.vol.bind("<ButtonRelease-1>", lambda e: self.lib.set_setting("volume", f"{self.player.volume:.2f}"))

    def _fill_device_menu(self):
        """Rebuilt each time it opens, so a device plugged in meanwhile shows up."""
        dm = self.device_menu
        dm.delete(0, "end")
        dm.add_radiobutton(label="System default", variable=self.device_var, value="",
                           command=lambda: self._choose_device(None))
        names = self.player.devices() if audio.available() else []
        if self.player.device and self.player.device not in names:
            names.append(self.player.device)
        for name in names:
            dm.add_radiobutton(label=name, variable=self.device_var, value=name,
                               command=lambda n=name: self._choose_device(n))
        if not names:
            dm.add_command(label="(no output devices found)", state="disabled")

    def _choose_device(self, name):
        try:
            self.player.set_device(name)
        except Exception as exc:
            self.device_var.set(self.player.device or "")
            return messagebox.showerror("Audio output", f"Could not use that output device:\n{exc}")
        self.device_var.set(self.player.device or "")
        self.lib.set_setting("audio_device", self.player.device or "")
        self.status.set(f"Audio output: {self.player.device or 'system default'}")

    def _tick(self):
        try:
            self.player.tick()
            if self._unsaved_plays and time.monotonic() >= self._plays_retry_at:
                self._save_plays()
            self._presence_status()
            if time.monotonic() >= self._session_due:
                self._save_session()
            if self.player.current is not None and not self._dragging:
                pos = self.player.position()
                self.seek_var.set(min(pos, float(self.seek.cget("to"))))
                self.pos_text.set(_mmss(pos))
        except Exception as exc:  # never let a playback hiccup kill the UI loop
            self.status.set(f"Player: {exc}")
        self.after(250, self._tick)

    def _open_player_menu(self):
        btn = self.player_menu_btn
        self._player_track_menu(btn.winfo_rootx(), btn.winfo_rooty())

    def _seek_release(self, _event):
        self._dragging = False
        if self.player.current is not None:
            self.player.seek(self.seek_var.get())

    def _player_changed(self, row, state):
        self._tray_tooltip(row, state)
        if row is None:
            self.now_title.set("Nothing playing")
            self.now_artist.set("Double-click a track, or press Random pick")
            if hasattr(self, "player_menu_btn"):
                self.player_menu_btn.configure(state="disabled")
            self.play_btn.configure(text="▶")
            self.seek_var.set(0)
            self.pos_text.set("0:00")
            self.dur_text.set("0:00")
            self._set_cover(None)
            self._mark_playing(None)
            if hasattr(self, "visualizer"):
                self.visualizer.load(None)
            if hasattr(self, "audio_info_var"):
                self.audio_info_var.set("")
            self.presence.clear()
            self._update_preview()
            self._refresh_queue()
            return
        self.now_title.set(row["title"])
        self.now_artist.set(row["artist"] or "Unknown artist")
        if hasattr(self, "player_menu_btn"):
            self.player_menu_btn.configure(state="normal")
        self.play_btn.configure(text="⏸" if state == "playing" else "▶")
        dur = self.player.duration or 0
        self.seek.configure(to=max(dur, 1))
        self.dur_text.set(_mmss(dur))
        if state in ("playing", "cued"):
            self._set_cover(row["local_path"])
            self._mark_playing(row)
            if hasattr(self, "visualizer"):
                self.visualizer.load(row["local_path"])
            if hasattr(self, "audio_info_var"):
                self.audio_info_var.set(visualizer.read_audio_info(row["local_path"]))
        if state != "cued":  # a song put back from last time is not being listened to yet
            self.presence.update(row, state, self.player.position(), self.player.duration)
        self._update_preview()
        self._refresh_queue()

    def _set_cover(self, path):
        img = self._cover_image(path, COVER)[0] if path else None
        self._cover_img = img or self._placeholder
        self.cover.configure(image=self._cover_img)

    def _mark_playing(self, row):
        iid = str(row["id"]) if row is not None else None
        self._playing_iid = iid if iid and self.tree.exists(iid) else None
        self.tree.mark(self._playing_iid, "playing")
        if self._playing_iid:
            self.tree.see(self._playing_iid)

    def _play_counted(self, row):
        self._unsaved_plays.append((row["id"], time.time()))
        self._save_plays()

    def _save_plays(self):
        """Write the listens counted so far. If a background task is holding the database, they are kept and
        tried again a few seconds later instead of being lost."""
        saved = []
        while self._unsaved_plays:
            tid, when = self._unsaved_plays[0]
            try:
                self.lib.record_play(tid, when)
            except sqlite3.OperationalError:  # "database is locked"
                self._plays_retry_at = time.monotonic() + 5.0
                break
            saved.append(self._unsaved_plays.pop(0)[0])
        for tid in saved:
            iid = str(tid)
            if self.tree.exists(iid):
                n = self.lib.conn.execute("SELECT play_count FROM tracks WHERE id=?", (tid,)).fetchone()[0]
                self.tree.set(iid, "plays", n)
        if saved:
            self._base = None  # the play counts changed: the next search reads them again
            self._refresh_history()
            if self.view.get() == "playlists":
                self.pl_page.refresh()  # its Plays and Last played columns count this listen too

    def _unplayable(self, row, reason):
        self.status.set(f"Skipped '{_fmt(row)}': {reason}")
        if not os.path.exists(row["local_path"] or ""):  # deleted or moved: look for others like it now
            self._files_checked_at = 0.0
            self.after_idle(self._check_files_soon)

    def stop_playback(self):
        """Stop playback and release the audio file handle so tags/files can be edited."""
        self.player.stop()
        self.player._stop_backends(release_media=True)
        self.status.set("Playback stopped; file released for editing.")

    def toggle_play(self):
        if self.player.current is None:
            rows = self._selected_rows()
            if rows:
                return self.play_selected()
            return self.random_pick()
        self.player.toggle()

    def _restore_session(self):
        """Put back the player as the last session left it: Shuffle, Repeat, the queue and up next, and the song that
        was playing, cued where it was (Play carries on from there). Songs deleted since, or without their file now,
        are left out."""
        self.player.shuffle = self.lib.get_setting("shuffle") == "1"
        self.shuffle_var.set(self.player.shuffle)
        repeat = self.lib.get_setting("repeat", "off")
        self.player.repeat = repeat if repeat in ("off", "all", "one") else "off"
        self.repeat_text.set(f"Repeat: {self.player.repeat}")
        if not audio.available():
            return
        try:
            saved = json.loads(self.lib.get_setting("session") or "{}")
            rows = {r["id"]: r for r in self.lib.conn.execute("SELECT * FROM tracks WHERE local_path IS NOT NULL")}
            row = self.player.restore(saved, rows)
        except (ValueError, TypeError, AttributeError, KeyError) as exc:  # a damaged value: start afresh
            self.status.set(f"Could not put back the last queue: {exc}")
            return
        if row is not None:
            self._player_changed(row, "cued")

    def _save_session(self, final=False):
        """Save what the next start puts back: the window, Shuffle and Repeat, the chosen playlist and owner, and the
        queue with the song playing and how far it got. Runs every SESSION_EVERY seconds, so a power cut loses little,
        and on close; only values that changed are written. While a background task is writing to the library it
        waits (unless the app is closing) rather than hold up the window."""
        self._session_due = time.monotonic() + SESSION_EVERY
        if self.busy and not final:
            return
        values = {"window": self._window_geometry, "window_zoomed": "1" if self._window_zoomed else "0",
                  "shuffle": "1" if self.player.shuffle else "0", "repeat": self.player.repeat,
                  "playlist": self.playlist.get(), "owner": self.owner.get(),
                  "session": json.dumps(self.player.snapshot(), separators=(",", ":"))}
        changed = {k: v for k, v in values.items() if self._session_saved.get(k) != v}
        if not changed:
            return
        try:
            self.lib.set_settings(changed)
        except sqlite3.Error:
            return  # busy or read-only: next time
        self._session_saved.update(changed)

    def _cycle_repeat(self):
        self.player.repeat = {"off": "all", "all": "one", "one": "off"}[self.player.repeat]
        self.repeat_text.set(f"Repeat: {self.player.repeat}")

    def _start_queue(self, rows, start=0):
        if not audio.available():
            return messagebox.showinfo("Player", "pygame is not installed (pip install pygame); using the system player.")
        ok = self.player.set_queue(rows, start)
        if ok:
            self.status.set(f"Playing {len(self.player.queue)} track(s) - {_fmt(self.player.current)}")
        return ok

    def play_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        r = rows[0]
        if r["local_path"] and audio.is_playable(r["local_path"]):
            local = [x for x in self._shown if x["local_path"]]
            start = next((i for i, x in enumerate(local) if x["id"] == r["id"]), 0)
            self._start_queue(local, start)
        else:
            self._open(r, count=True)

    def play_all(self):
        local = [r for r in self._shown if r["local_path"]]
        if not local:
            return messagebox.showinfo("Play", "No local files in the current list.")
        self._start_queue(local, 0)

    def _pick_and_play(self, rows, label):
        if not rows:
            return messagebox.showinfo("Random", "No tracks match the current filter.")
        local = [r for r in rows if r["local_path"] and audio.is_playable(r["local_path"])]
        pool = local or rows
        picks = pick.random_track(self.lib, rows=pool, n=25)  # weighted: unheard first, recent plays rested
        first = picks[0]
        if self.tree.exists(str(first["id"])):
            self.tree.selection_set(str(first["id"]))
            self.tree.see(str(first["id"]))
        if local:
            self.player.set_shuffle(False)
            self.shuffle_var.set(False)
            self._start_queue(picks, 0)
            self.status.set(f"{label}: {_fmt(first)} (+{len(picks) - 1} queued, from {len(local)} local tracks)")
        elif messagebox.askyesno("Random pick", f"{_fmt(first)}\n\nNo local file; open its link?"):
            self._open(first, count=True)

    def random_pick(self):
        self._pick_and_play(self._rows(), "Random")

    def surprise(self):
        f = pick.forgotten_playlist(self.lib, local_only=True) or pick.forgotten_playlist(self.lib)
        if not f:
            return messagebox.showinfo("Surprise me", "No playlists yet.")
        name, days, n = f
        self.owner.set("(all)")
        self.search.set("")
        self.show.set("all")
        self._update_playlist_values()
        self.playlist.set(name)
        self.refresh()
        when = "never played" if days is None else f"last played {days:.0f} days ago"
        self._pick_and_play(self._rows(), f"Forgotten '{name}' ({n} tracks, {when})")

    def _open(self, r, count=False):
        try:
            pick.open_track(r)
            if count:
                self.lib.record_play(r["id"])
                self.refresh()
        except Exception as exc:
            messagebox.showerror("Open", str(exc))

    def _on_viz_mode(self, mode):
        self.lib.set_setting("visualizer_mode", mode)
        self.status.set(f"Visualizer: {visualizer.MODE_LABELS.get(mode, mode)}")

    def _init_playback_prefs(self):
        norm_on = self.lib.get_setting("normalize_volume", "0") == "1"
        smart_on = self.lib.get_setting("smart_shuffle", "0") == "1"
        viz_mode = self.lib.get_setting("visualizer_mode", "winamp") or "winamp"
        self.normalize_var = tk.BooleanVar(value=norm_on)
        self.smart_shuffle_var = tk.BooleanVar(value=smart_on)
        self.player.set_normalize(norm_on)
        self.player.set_smart_shuffle(smart_on)
        if hasattr(self, "visualizer"):
            self.visualizer.set_mode(viz_mode)

    def _toggle_normalize(self):
        on = self.normalize_var.get()
        self.lib.set_setting("normalize_volume", "1" if on else "0")
        self.player.set_normalize(on)
        self.status.set(f"ReplayGain volume normalization {'on' if on else 'off'}")

    def _toggle_smart_shuffle(self):
        on = self.smart_shuffle_var.get()
        self.lib.set_setting("smart_shuffle", "1" if on else "0")
        self.player.set_smart_shuffle(on)
        self.status.set(f"Smart shuffle (genre/decade) {'on' if on else 'off'}")
