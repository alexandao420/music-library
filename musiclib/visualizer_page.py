"""Full-size MilkDrop / AVS-inspired audio visualizer tab and fullscreen view."""
from __future__ import annotations

import math
import random
import tkinter as tk
from tkinter import ttk

from . import visualizer

PRESETS = (
    "Plasma Spiral",
    "Kaleidoscope",
    "Starfield Tunnel",
    "Mirror Spectrum",
)
_GRID_W = 144
_GRID_H = 108
_SIN_LUT = [math.sin(2.0 * math.pi * i / 256.0) for i in range(256)]


def _fast_sin(v: float) -> float:
    return _SIN_LUT[int(v * 40.74366543152521) & 255]


class _VisualizerCanvas(tk.Canvas):
    """Reusable full-size reactive canvas supporting Pillow pixel presets & Canvas vector presets."""

    def __init__(self, master, app, get_preset, on_toggle_fs=None):
        super().__init__(master, bg="#05060a", highlightthickness=0, borderwidth=0, cursor="hand2")
        self.app = app
        self._get_preset = get_preset
        self._on_toggle_fs = on_toggle_fs
        self._active = False
        self._after_id = None
        self._phase = 0.0
        self._bass = 0.0
        self._mid = 0.0
        self._treble = 0.0
        self._photo = None
        self._img_id = None

        # Precompute polar coordinates for 144x108 pixel shaders (zero sqrt/atan2 per frame)
        cx, cy = _GRID_W * 0.5, _GRID_H * 0.5
        polar = []
        for y in range(_GRID_H):
            dy = (y - cy) / cy
            for x in range(_GRID_W):
                dx = (x - cx) / cx
                r = math.hypot(dx, dy)
                a = math.atan2(dy, dx)
                polar.append((r, a))
        self._polar = polar

        # Starfield particles: (x, y, z, hue_idx)
        rng = random.Random(42)
        self._stars = [[rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(0.05, 1.0), i % 3] for i in range(110)]

        self.bind("<Double-1>", lambda _e: self._on_toggle_fs() if self._on_toggle_fs else None)

    def start(self):
        if self._active:
            return
        self._active = True
        self._schedule()

    def stop(self):
        self._active = False
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _schedule(self):
        if self._active and self.winfo_exists():
            self._after_id = self.after(42, self._tick)  # ~24 fps

    def _audio_metrics(self):
        playing = self.app.player.current is not None and not self.app.player.paused
        pos = self.app.player.position() if playing else 0.0
        viz = getattr(self.app, "visualizer", None)
        if playing and viz is not None:
            bands, wave_pts = viz.spectrum.sample_at(pos, self._phase)
        else:
            bands = [0.0] * visualizer.BANDS
            wave_pts = [0.0] * visualizer.WAVE_POINTS

        bass = sum(bands[:4]) / 4.0
        mid = sum(bands[4:10]) / 6.0
        treble = sum(bands[10:]) / max(1, len(bands) - 10)
        # Smooth attack/decay
        self._bass = bass if bass > self._bass else self._bass * 0.80 + bass * 0.20
        self._mid = mid if mid > self._mid else self._mid * 0.82 + mid * 0.18
        self._treble = treble if treble > self._treble else self._treble * 0.80 + treble * 0.20
        return playing, bands, wave_pts

    def _tick(self):
        if not self._active or not self.winfo_exists():
            return
        playing, bands, wave_pts = self._audio_metrics()
        speed = 0.05 + (self._bass * 0.14 if playing else 0.015)
        self._phase += speed

        w = max(120, self.winfo_width())
        h = max(90, self.winfo_height())
        preset = self._get_preset()

        if preset in ("Plasma Spiral", "Kaleidoscope"):
            if not self._draw_pixel_preset(preset, w, h, playing):
                self._draw_mirror_spectrum(w, h, bands, wave_pts, playing)
        elif preset == "Starfield Tunnel":
            self._draw_starfield(w, h, playing)
        else:
            self._draw_mirror_spectrum(w, h, bands, wave_pts, playing)

        self._schedule()

    def _draw_pixel_preset(self, preset: str, w: int, h: int, playing: bool) -> bool:
        try:
            from PIL import Image, ImageTk
        except ImportError:
            return False

        ph = self._phase
        bass = self._bass
        mid = self._mid
        treble = self._treble
        buf = bytearray(_GRID_W * _GRID_H * 3)
        idx = 0

        if preset == "Plasma Spiral":
            twist = 4.2 + bass * 3.8
            zoom = 6.5 + mid * 3.0
            for r, a in self._polar:
                v1 = _fast_sin(r * zoom - ph * 1.9 + a * 3.0 + _fast_sin(r * 3.0 + ph))
                v2 = _fast_sin(a * 2.0 + r * twist - ph * 1.3)
                v3 = _fast_sin((v1 + v2) * 1.4 + ph * 0.8 + treble * 2.5)
                fade = max(0.2, 1.0 - r * 0.25)
                red = int(max(0, min(255, (128 + 127 * v1) * fade)))
                grn = int(max(0, min(255, (128 + 127 * v2) * fade)))
                blu = int(max(0, min(255, (128 + 127 * v3) * fade)))
                buf[idx] = red
                buf[idx + 1] = grn
                buf[idx + 2] = blu
                idx += 3
        else:
            # Kaleidoscope
            folds = 6.0
            for r, a in self._polar:
                ka = abs(((a * folds / math.pi) % 2.0) - 1.0) * math.pi
                v1 = _fast_sin(r * (8.0 + bass * 5.0) - ph * 2.0 + _fast_sin(ka * 3.0 + ph))
                v2 = _fast_sin(ka * (4.0 + mid * 2.0) + r * 5.0 + ph * 1.4)
                v3 = _fast_sin((r - treble) * 10.0 - ph * 2.5 + ka)
                vign = max(0.15, 1.0 - r * 0.35)
                buf[idx] = int(max(0, min(255, (128 + 127 * v1) * vign)))
                buf[idx + 1] = int(max(0, min(255, (128 + 127 * v3) * vign)))
                buf[idx + 2] = int(max(0, min(255, (128 + 127 * v2) * vign)))
                idx += 3

        img = Image.frombytes("RGB", (_GRID_W, _GRID_H), bytes(buf)).resize((w, h), Image.BILINEAR)
        self._photo = ImageTk.PhotoImage(img)
        self.delete("vector")
        if self._img_id is None:
            self._img_id = self.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            self.itemconfigure(self._img_id, image=self._photo)
        return True

    def _draw_starfield(self, w: int, h: int, playing: bool):
        self.delete("all")
        self._img_id = None
        cx, cy = w * 0.5, h * 0.5
        speed = 0.02 + (self._bass * 0.07 if playing else 0.006)
        colors = ("#38bdf8", "#4ade80", "#f472b6")
        ring_r = min(w, h) * (0.14 + self._bass * 0.16)
        self.create_oval(
            cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r,
            outline="#338ced", width=2, tags="vector",
        )
        for st in self._stars:
            st[2] -= speed
            if st[2] <= 0.04:
                st[0] = random.uniform(-1.0, 1.0)
                st[1] = random.uniform(-1.0, 1.0)
                st[2] = 1.0
            px = cx + (st[0] / st[2]) * (w * 0.48)
            py = cy + (st[1] / st[2]) * (h * 0.48)
            if 0 <= px <= w and 0 <= py <= h:
                sz = max(1.5, (1.0 - st[2]) * (4.0 + self._treble * 4.0))
                self.create_oval(px - sz, py - sz, px + sz, py + sz, fill=colors[st[3]], outline="", tags="vector")

    def _draw_mirror_spectrum(self, w: int, h: int, bands: list[float], wave_pts: list[float], playing: bool):
        self.delete("all")
        self._img_id = None
        mid_y = h * 0.5
        n = len(bands)
        pad = 24
        usable_w = max(60, w - pad * 2)
        gap = 6
        bar_w = max(8, (usable_w - gap * (n - 1)) // n)
        max_h = h * 0.40

        for i, val in enumerate(bands):
            x0 = pad + i * (bar_w + gap)
            x1 = x0 + bar_w
            bh = max(3, int(val * max_h))
            color = "#ff3855" if val > 0.78 else ("#f5d020" if val > 0.48 else "#22e668")
            self.create_rectangle(x0, mid_y - bh, x1, mid_y - 2, fill=color, outline="", tags="vector")
            self.create_rectangle(x0, mid_y + 2, x1, mid_y + bh, fill="#1f6feb", outline="", tags="vector")

        coords = []
        for i, v in enumerate(wave_pts):
            x = pad + usable_w * (i / max(1, len(wave_pts) - 1))
            y = mid_y - v * (h * 0.25 if playing else 2.0)
            coords.extend((x, y))
        if len(coords) >= 4:
            self.create_line(*coords, fill="#ffffff", width=2, smooth=True, tags="vector")


class VisualizerPage:
    """Full-area Visualizer tab for gui.App (matching PlaylistsPage / CatalogPage interface)."""

    def __init__(self, app, bar_parent, body_parent):
        self.app = app
        saved_preset = app.lib.get_setting("visualizer_preset", PRESETS[0])
        self.preset_var = tk.StringVar(value=saved_preset if saved_preset in PRESETS else PRESETS[0])
        self._fs_win = None
        self._fs_canvas = None

        self.bar = bar = ttk.Frame(bar_parent)
        ttk.Label(bar, text="Preset", style="Dim.TLabel").pack(side="left")
        ttk.Button(bar, text="◀", style="Side.TButton", width=3, command=lambda: self._step(-1)).pack(side="left", padx=(6, 2))
        self.preset_box = ttk.Combobox(
            bar, textvariable=self.preset_var, values=PRESETS, state="readonly", width=18
        )
        self.preset_box.pack(side="left")
        self.preset_box.bind("<<ComboboxSelected>>", lambda _e: self._save_preset())
        ttk.Button(bar, text="▶", style="Side.TButton", width=3, command=lambda: self._step(1)).pack(side="left", padx=(2, 10))
        ttk.Button(bar, text="Fullscreen (F11)", style="Side.TButton", command=self.toggle_fullscreen).pack(side="left")

        self.track_label = ttk.Label(bar, textvariable=app.now_title, style="Dim.TLabel")
        self.track_label.pack(side="right", padx=(8, 0))

        self.frame = frame = ttk.Frame(body_parent)
        self.canvas = _VisualizerCanvas(
            frame,
            app,
            get_preset=self.preset_var.get,
            on_toggle_fs=self.toggle_fullscreen,
        )
        self.canvas.pack(fill="both", expand=True)
        # MainArea._show_view calls page.tree.focus_set()
        self.tree = self.canvas
        app.bind("<F11>", lambda _e: self.toggle_fullscreen() if app.view.get() == "visualizer" else None, add="+")

    def _save_preset(self):
        self.app.lib.set_setting("visualizer_preset", self.preset_var.get())

    def _step(self, delta: int):
        cur = self.preset_var.get()
        idx = PRESETS.index(cur) if cur in PRESETS else 0
        self.preset_var.set(PRESETS[(idx + delta) % len(PRESETS)])
        self._save_preset()

    def refresh(self):
        if self.app.view.get() == "visualizer":
            self.canvas.start()
        else:
            self.canvas.stop()

    def restyle(self):
        pass

    def toggle_fullscreen(self):
        if self._fs_win is not None and self._fs_win.winfo_exists():
            if self._fs_canvas is not None:
                self._fs_canvas.stop()
            self._fs_win.destroy()
            self._fs_win = None
            self._fs_canvas = None
            if self.app.view.get() == "visualizer":
                self.canvas.start()
            return

        self.canvas.stop()
        win = tk.Toplevel(self.app)
        win.title("Music Library — Visualizer")
        win.configure(bg="#05060a")
        try:
            win.attributes("-fullscreen", True)
        except tk.TclError:
            win.geometry("1280x720")
        fs = _VisualizerCanvas(
            win,
            self.app,
            get_preset=self.preset_var.get,
            on_toggle_fs=self.toggle_fullscreen,
        )
        fs.pack(fill="both", expand=True)
        win.bind("<Escape>", lambda _e: self.toggle_fullscreen())
        win.bind("<Left>", lambda _e: self._step(-1))
        win.bind("<Right>", lambda _e: self._step(1))
        win.protocol("WM_DELETE_WINDOW", self.toggle_fullscreen)
        self._fs_win = win
        self._fs_canvas = fs
        fs.start()
        win.focus_set()
