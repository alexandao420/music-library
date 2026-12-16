"""Full-size MilkDrop / AVS-inspired audio visualizer tab and fullscreen view."""
from __future__ import annotations

import math
import random
import time
import tkinter as tk
from tkinter import ttk

try:
    import numpy as np

    _HAS_NUMPY = True
except ImportError:
    np = None
    _HAS_NUMPY = False

try:
    from PIL import Image, ImageTk

    _HAS_PIL = True
except ImportError:
    Image = ImageTk = None
    _HAS_PIL = False

from . import visualizer

PRESETS = (
    "Plasma Spiral",
    "Aurora Waves",
    "Circular Orbit",
    "Kaleidoscope",
    "Oscilloscope Lissajous",
    "Neon Matrix",
    "Starfield Tunnel",
    "3D Terrain",
    "Fireworks Pulse",
    "Mirror Spectrum",
)
_PIXEL_PRESETS = frozenset({"Plasma Spiral", "Aurora Waves", "Kaleidoscope", "Neon Matrix"})
_CYCLE_INTERVALS = ("10s", "15s", "20s", "30s", "45s", "60s")
_TRANSITION_SECS = 1.8
_GRID_W = 256 if _HAS_NUMPY else 144
_GRID_H = 192 if _HAS_NUMPY else 108
_BG_RGB = (5, 6, 10)
_SIN_LUT = [math.sin(2.0 * math.pi * i / 256.0) for i in range(256)]
_NUM_STARS = 110


def _fast_sin(v: float) -> float:
    return _SIN_LUT[int(v * 40.74366543152521) & 255]


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _fade_hex(hex_color: str, alpha: float) -> str:
    """Blend a #RRGGBB color toward the dark background (#05060a) by alpha in [0, 1]."""
    if alpha >= 0.995:
        return hex_color
    a = max(0.0, min(1.0, alpha))
    c = hex_color.lstrip("#")
    r = int(int(c[0:2], 16) * a + _BG_RGB[0] * (1.0 - a))
    g = int(int(c[2:4], 16) * a + _BG_RGB[1] * (1.0 - a))
    b = int(int(c[4:6], 16) * a + _BG_RGB[2] * (1.0 - a))
    return f"#{r:02x}{g:02x}{b:02x}"


def _parse_interval(label: str) -> float:
    s = (label or "").strip().rstrip("sS")
    try:
        return max(5.0, float(s))
    except ValueError:
        return 20.0


class _VisualizerCanvas(tk.Canvas):
    """Reusable full-size reactive canvas with MilkDrop feedback shaders, crisp Winamp overlays & crossfades."""

    def __init__(self, master, app, get_preset, on_toggle_fs=None, get_auto_cycle=None, on_auto_next=None):
        super().__init__(master, bg="#05060a", highlightthickness=0, borderwidth=0, cursor="hand2")
        self.app = app
        self._get_preset = get_preset
        self._on_toggle_fs = on_toggle_fs
        self._get_auto_cycle = get_auto_cycle or (lambda: (False, 20.0))
        self._on_auto_next = on_auto_next
        self._active = False
        self._after_id = None
        self._phase = 0.0
        self._bass = 0.0
        self._mid = 0.0
        self._treble = 0.0
        self._prev_bass = 0.0
        self._beat = 0.0
        self._photo = None
        self._img_id = None
        self._fb = None

        # Harmonic transition & auto-cycle state
        self._cur_preset = get_preset()
        self._prev_preset: str | None = None
        self._blend = 1.0
        self._last_tick_t = time.monotonic()
        self._cycle_elapsed = 0.0

        # Precompute 2D NumPy grids (fast path) and scalar tables (fallback path)
        if _HAS_NUMPY:
            y_idx, x_idx = np.mgrid[0:_GRID_H, 0:_GRID_W].astype(np.float32)
            self._nx = (x_idx - _GRID_W * 0.5) / (_GRID_W * 0.5)
            self._ny = (y_idx - _GRID_H * 0.5) / (_GRID_H * 0.5)
            self._nr = np.hypot(self._nx, self._ny)
            self._na = np.arctan2(self._ny, self._nx)
            self._fb = np.zeros((_GRID_H, _GRID_W, 3), dtype=np.float32)
        else:
            cx, cy = _GRID_W * 0.5, _GRID_H * 0.5
            polar = []
            norm_xy = []
            for y in range(_GRID_H):
                dy = (y - cy) / cy
                for x in range(_GRID_W):
                    dx = (x - cx) / cx
                    polar.append((math.hypot(dx, dy), math.atan2(dy, dx)))
                    norm_xy.append((dx, dy))
            self._polar = polar
            self._norm_xy = norm_xy

        # Reusable object pools for fixed-count vector presets & Winamp overlay
        self._star_ring_id = self.create_oval(0, 0, 0, 0, width=2, state="hidden", tags="pooled")
        self._star_ids = [
            self.create_oval(0, 0, 0, 0, outline="", state="hidden", tags="pooled") for _ in range(_NUM_STARS)
        ]
        self._lissajous_a_id = self.create_line(0, 0, 0, 0, width=3, smooth=True, state="hidden", tags="pooled")
        self._lissajous_b_id = self.create_line(0, 0, 0, 0, width=2, smooth=True, state="hidden", tags="pooled")
        self._spec_top_ids: list[int] = []
        self._spec_bot_ids: list[int] = []
        self._spec_wave_id = self.create_line(0, 0, 0, 0, width=2, smooth=True, state="hidden", tags="pooled")
        self._overlay_halo_id = self.create_oval(0, 0, 0, 0, width=2, state="hidden", tags="overlay")
        self._overlay_wave_id = self.create_line(0, 0, 0, 0, width=2, smooth=True, state="hidden", tags="overlay")
        self._overlay_glow_id = self.create_line(0, 0, 0, 0, width=5, smooth=True, state="hidden", tags="overlay")
        self._idle_text_id = self.create_text(
            0, 0, text="", fill="#9ca3af", font=("Segoe UI", 12, "bold"), state="hidden", tags="idle"
        )

        # Starfield particles: [x, y, z, color_idx]
        rng = random.Random(42)
        self._stars = [
            [rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(0.05, 1.0), i % 3]
            for i in range(_NUM_STARS)
        ]
        # Fireworks particles: [x, y, vx, vy, life, color]
        self._sparks: list[list] = []
        self._rng = rng

        self.bind("<Double-1>", lambda _e: self._on_toggle_fs() if self._on_toggle_fs else None)

    def start(self):
        if self._active:
            return
        self._active = True
        self._last_tick_t = time.monotonic()
        self._schedule()

    def stop(self):
        self._active = False
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def reset_cycle_timer(self):
        self._cycle_elapsed = 0.0

    def _schedule(self):
        if self._active and self.winfo_exists():
            delay = 16 if (_HAS_NUMPY and _HAS_PIL) else 33
            self._after_id = self.after(delay, self._tick)

    def _hide_pooled(self):
        self.itemconfigure("pooled", state="hidden")
        self.itemconfigure("overlay", state="hidden")
        self.itemconfigure("idle", state="hidden")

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
        self._prev_bass = self._bass
        self._bass = bass if bass > self._bass else self._bass * 0.86 + bass * 0.14
        self._mid = mid if mid > self._mid else self._mid * 0.88 + mid * 0.12
        self._treble = treble if treble > self._treble else self._treble * 0.86 + treble * 0.14
        kick = max(0.0, min(1.0, (bass - self._prev_bass) * 5.2)) if playing else 0.0
        self._beat = max(kick, self._beat * 0.82)
        return playing, bands, wave_pts

    def _update_transition(self, dt: float, playing: bool):
        auto_on, interval = self._get_auto_cycle()
        if playing and auto_on and self._on_auto_next is not None:
            self._cycle_elapsed += dt
            beat_ready = (self._bass - self._prev_bass) > 0.08
            if self._cycle_elapsed >= interval or (self._cycle_elapsed >= interval * 0.88 and beat_ready):
                self._cycle_elapsed = 0.0
                self._on_auto_next()

        target = self._get_preset()
        if target != self._cur_preset:
            self._prev_preset = self._cur_preset
            self._cur_preset = target
            self._blend = 0.0

        if self._prev_preset is not None:
            self._blend += dt / _TRANSITION_SECS
            if self._blend >= 1.0:
                self._blend = 1.0
                self._prev_preset = None

    def _tick(self):
        if not self._active or not self.winfo_exists():
            return
        now = time.monotonic()
        dt = max(0.008, min(0.25, now - self._last_tick_t))
        self._last_tick_t = now

        playing, bands, wave_pts = self._audio_metrics()
        w = max(120, self.winfo_width())
        h = max(90, self.winfo_height())

        if not playing:
            self._render_idle(w, h)
            self._schedule()
            return

        # Advance phase strictly in proportion to audio energy while music is playing
        fps_scale = dt * 24.0
        speed = (0.035 + self._bass * 0.15 + self._beat * 0.09) * fps_scale
        self._phase += speed

        self._update_transition(dt, playing)

        alpha = _smoothstep(self._blend)
        prev = self._prev_preset
        cur = self._cur_preset

        if prev is not None and alpha < 0.995:
            self._render_blended(prev, cur, alpha, w, h, bands, wave_pts, playing)
        else:
            self._render_single(cur, 1.0, w, h, bands, wave_pts, playing)

        self._schedule()

    def _render_idle(self, w: int, h: int):
        """Hold/dim cleanly when stopped or paused instead of animating without music."""
        self.delete("vector")
        self._hide_pooled()
        paused = self.app.player.current is not None and self.app.player.paused
        if not paused:
            self._clear_pixel_layer()
            if self._fb is not None:
                self._fb.fill(0.0)
        msg = "Paused — press Play to resume" if paused else "Nothing playing — play a track to start the visualizer"
        self.coords(self._idle_text_id, w * 0.5, h * 0.5)
        self.itemconfigure(self._idle_text_id, text=msg, state="normal")
        self.tag_raise(self._idle_text_id)

    def _render_single(self, preset: str, alpha: float, w: int, h: int, bands, wave_pts, playing: bool):
        self.delete("vector")
        self._hide_pooled()
        if preset in _PIXEL_PRESETS:
            if self._draw_pixel_presets(preset, None, alpha, w, h, bands, playing):
                self._draw_winamp_overlay(w, h, bands, wave_pts, alpha)
                return
        self._clear_pixel_layer()
        self._draw_vector_preset(preset, alpha, w, h, bands, wave_pts, playing, use_pool=True)

    def _render_blended(self, prev: str, cur: str, alpha: float, w: int, h: int, bands, wave_pts, playing: bool):
        prev_px = prev in _PIXEL_PRESETS
        cur_px = cur in _PIXEL_PRESETS
        if prev_px and cur_px:
            self.delete("vector")
            self._hide_pooled()
            if self._draw_pixel_presets(prev, cur, alpha, w, h, bands, playing):
                self._draw_winamp_overlay(w, h, bands, wave_pts, 1.0)
                return
        if prev_px or cur_px:
            px_name = cur if cur_px else prev
            px_alpha = alpha if cur_px else (1.0 - alpha)
            vec_name = prev if cur_px else cur
            vec_alpha = (1.0 - alpha) if cur_px else alpha
            self.delete("vector")
            self._hide_pooled()
            drew_px = self._draw_pixel_presets(px_name, None, px_alpha, w, h, bands, playing)
            if drew_px:
                self._draw_vector_preset(vec_name, vec_alpha, w, h, bands, wave_pts, playing, use_pool=True)
                return

        self.delete("vector")
        self._hide_pooled()
        self._clear_pixel_layer()
        self._draw_vector_preset(prev, 1.0 - alpha, w, h, bands, wave_pts, playing, use_pool=False)
        self._draw_vector_preset(cur, alpha, w, h, bands, wave_pts, playing, use_pool=True)

    def _clear_pixel_layer(self):
        if self._img_id is not None:
            self.delete(self._img_id)
            self._img_id = None
            self._photo = None

    def _draw_winamp_overlay(self, w: int, h: int, bands: list[float], wave_pts: list[float], alpha: float):
        """Crisp native-resolution Winamp oscilloscope & beat halo layered over MilkDrop shaders."""
        cx, cy = w * 0.5, h * 0.5
        halo_r = min(w, h) * (0.15 + self._bass * 0.16 + self._beat * 0.08)
        halo_col = _fade_hex("#60a5fa" if self._beat < 0.45 else "#f472b6", alpha * (0.45 + self._bass * 0.5))
        self.coords(self._overlay_halo_id, cx - halo_r, cy - halo_r, cx + halo_r, cy + halo_r)
        self.itemconfigure(self._overlay_halo_id, outline=halo_col, width=2 + int(self._beat * 2), state="normal")
        self.tag_raise(self._overlay_halo_id)

        pad = max(24, w * 0.08)
        usable_w = max(80.0, w - pad * 2)
        amp = h * (0.14 + self._mid * 0.16 + self._beat * 0.06)
        coords = []
        n = max(1, len(wave_pts) - 1)
        for i, v in enumerate(wave_pts):
            x = pad + usable_w * (i / n)
            y = cy - v * amp
            coords.extend((x, y))
        if len(coords) >= 4:
            glow_col = _fade_hex("#38bdf8", alpha * 0.42)
            core_col = _fade_hex("#f8fafc", alpha * 0.92)
            self.coords(self._overlay_glow_id, *coords)
            self.itemconfigure(self._overlay_glow_id, fill=glow_col, state="normal")
            self.coords(self._overlay_wave_id, *coords)
            self.itemconfigure(self._overlay_wave_id, fill=core_col, state="normal")
            self.tag_raise(self._overlay_glow_id)
            self.tag_raise(self._overlay_wave_id)

    def _render_pixel_array_np(self, preset: str, bands: list[float]):
        """Vectorized NumPy MilkDrop-style shader computation."""
        ph = self._phase
        bass = self._bass
        mid = self._mid
        treble = self._treble
        beat = self._beat
        r, a = self._nr, self._na
        out = np.empty((_GRID_H, _GRID_W, 3), dtype=np.float32)

        if preset == "Plasma Spiral":
            twist = 4.2 + bass * 4.5 + beat * 1.5
            zoom = 6.5 + mid * 3.5
            v1 = np.sin(r * zoom - ph * 2.1 + a * 3.0 + np.sin(r * 3.0 + ph))
            v2 = np.sin(a * 2.0 + r * twist - ph * 1.4)
            v3 = np.sin((v1 + v2) * 1.4 + ph * 0.9 + treble * 3.0)
            fade = np.clip((1.05 + beat * 0.25) - r * 0.28, 0.15, 1.0)
            out[..., 0] = np.clip((128.0 + 127.0 * v1) * fade, 0, 255)
            out[..., 1] = np.clip((128.0 + 127.0 * v2) * fade, 0, 255)
            out[..., 2] = np.clip((128.0 + 127.0 * v3) * fade, 0, 255)
        elif preset == "Aurora Waves":
            dx, dy = self._nx, self._ny
            sway = 1.6 + mid * 2.4
            shimmer = 4.0 + treble * 5.0
            b_arr = np.asarray(bands, dtype=np.float32)
            b_idx = np.clip(((dx * 0.5 + 0.5) * len(bands)).astype(np.int32), 0, len(bands) - 1)
            bval = b_arr[b_idx]
            wave_y = np.sin(dx * 3.2 + ph * 1.2) * (0.34 + bass * 0.15) + np.sin(dx * 6.5 - ph * 0.8) * 0.16
            glow = np.maximum(0.0, 1.0 - np.abs(dy - wave_y) * (2.5 - bass * 0.9 - beat * 0.4))
            curtain = 0.5 + 0.5 * np.sin(dx * sway * 4.0 + dy * shimmer - ph * 1.9)
            intensity = glow * (0.40 + 0.55 * curtain + bval * 0.65)
            out[..., 0] = np.clip(intensity * (45.0 + treble * 170.0), 0, 255)
            out[..., 1] = np.clip(intensity * (205.0 + bass * 50.0), 0, 255)
            out[..., 2] = np.clip(intensity * (150.0 + mid * 105.0) + glow * 55.0, 0, 255)
        elif preset == "Neon Matrix":
            scale = 7.0 + bass * 5.0 + beat * 2.0
            grid = np.abs(np.sin((r * scale) - ph * 2.5)) * np.abs(np.sin(a * 6.0 + ph * 0.9))
            pulse = 0.5 + 0.5 * np.sin(r * 12.0 - ph * 3.4 + treble * 3.2)
            edge = np.clip((1.0 + beat * 0.2) - r * 0.32, 0.12, 1.0)
            out[..., 0] = np.clip((30.0 + 225.0 * grid * pulse) * edge, 0, 255)
            out[..., 1] = np.clip((20.0 + 200.0 * (1.0 - grid) * (0.4 + mid)) * edge, 0, 255)
            out[..., 2] = np.clip((80.0 + 175.0 * pulse) * edge, 0, 255)
        else:
            ka = np.abs(((a * 6.0 / math.pi) % 2.0) - 1.0) * math.pi
            v1 = np.sin(r * (8.0 + bass * 5.5 + beat * 2.0) - ph * 2.1 + np.sin(ka * 3.0 + ph))
            v2 = np.sin(ka * (4.0 + mid * 2.2) + r * 5.0 + ph * 1.4)
            v3 = np.sin((r - treble) * 10.0 - ph * 2.6 + ka)
            vign = np.clip((1.0 + beat * 0.2) - r * 0.34, 0.15, 1.0)
            out[..., 0] = np.clip((128.0 + 127.0 * v1) * vign, 0, 255)
            out[..., 1] = np.clip((128.0 + 127.0 * v3) * vign, 0, 255)
            out[..., 2] = np.clip((128.0 + 127.0 * v2) * vign, 0, 255)

        return out

    def _apply_milkdrop_feedback(self, live_rgb):
        """Zoom/warp previous frame slightly outward on bass/beats and blend for silky MilkDrop motion trails."""
        if self._fb is None:
            return live_rgb.astype(np.uint8)
        zoom = 0.965 - min(0.035, self._bass * 0.025 + self._beat * 0.02)
        ys = np.clip(((self._ny * zoom + 1.0) * 0.5 * (_GRID_H - 1)).astype(np.int32), 0, _GRID_H - 1)
        xs = np.clip(((self._nx * zoom + 1.0) * 0.5 * (_GRID_W - 1)).astype(np.int32), 0, _GRID_W - 1)
        warped = self._fb[ys, xs]
        decay = 0.68 + min(0.18, self._bass * 0.15)
        blended = warped * decay + live_rgb * (1.0 - decay * 0.65)
        np.clip(blended, 0.0, 255.0, out=self._fb)
        return self._fb.astype(np.uint8)

    def _render_pixel_buffer_scalar(self, preset: str, bands: list[float]) -> bytearray:
        """Pure-Python fallback when NumPy is unavailable."""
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
                buf[idx] = int(max(0, min(255, (128 + 127 * v1) * fade)))
                buf[idx + 1] = int(max(0, min(255, (128 + 127 * v2) * fade)))
                buf[idx + 2] = int(max(0, min(255, (128 + 127 * v3) * fade)))
                idx += 3
        elif preset == "Aurora Waves":
            sway = 1.6 + mid * 2.2
            shimmer = 4.0 + treble * 4.5
            for dx, dy in self._norm_xy:
                band_i = min(len(bands) - 1, max(0, int((dx * 0.5 + 0.5) * len(bands))))
                bval = bands[band_i]
                wave_y = _fast_sin(dx * 3.2 + ph * 1.1) * 0.38 + _fast_sin(dx * 6.5 - ph * 0.7) * 0.16
                dist = abs(dy - wave_y)
                glow = max(0.0, 1.0 - dist * (2.6 - bass * 0.9))
                curtain = 0.5 + 0.5 * _fast_sin(dx * sway * 4.0 + dy * shimmer - ph * 1.8)
                intensity = glow * (0.45 + 0.55 * curtain + bval * 0.55)
                buf[idx] = int(max(0, min(255, intensity * (45 + treble * 150))))
                buf[idx + 1] = int(max(0, min(255, intensity * (210 + bass * 45))))
                buf[idx + 2] = int(max(0, min(255, intensity * (150 + mid * 105) + glow * 45)))
                idx += 3
        elif preset == "Neon Matrix":
            scale = 7.0 + bass * 4.5
            for r, a in self._polar:
                grid = abs(_fast_sin((r * scale) - ph * 2.4)) * abs(_fast_sin(a * 6.0 + ph * 0.9))
                pulse = 0.5 + 0.5 * _fast_sin(r * 12.0 - ph * 3.2 + treble * 3.0)
                edge = max(0.12, 1.0 - r * 0.30)
                buf[idx] = int(max(0, min(255, (30 + 225 * grid * pulse) * edge)))
                buf[idx + 1] = int(max(0, min(255, (20 + 200 * (1.0 - grid) * (0.4 + mid)) * edge)))
                buf[idx + 2] = int(max(0, min(255, (80 + 175 * pulse) * edge)))
                idx += 3
        else:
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

        return buf

    def _draw_pixel_presets(
        self, preset_a: str, preset_b: str | None, alpha: float, w: int, h: int, bands: list[float], playing: bool
    ) -> bool:
        if not _HAS_PIL:
            return False

        # Always use BILINEAR (never BOX) when upscaling so edges stay smooth instead of blocky
        resample = getattr(Image, "Resampling", Image).BILINEAR

        if _HAS_NUMPY:
            arr_a = self._render_pixel_array_np(preset_a, bands)
            if preset_b is not None:
                arr_b = self._render_pixel_array_np(preset_b, bands)
                a_clamped = max(0.0, min(1.0, alpha))
                live = arr_a * (1.0 - a_clamped) + arr_b * a_clamped
            elif alpha < 0.995:
                a_clamped = max(0.0, min(1.0, alpha))
                bg = np.array(_BG_RGB, dtype=np.float32)
                live = bg * (1.0 - a_clamped) + arr_a * a_clamped
            else:
                live = arr_a
            arr = self._apply_milkdrop_feedback(live)
            img = Image.fromarray(arr, mode="RGB").resize((w, h), resample)
        else:
            buf_a = self._render_pixel_buffer_scalar(preset_a, bands)
            img = Image.frombytes("RGB", (_GRID_W, _GRID_H), bytes(buf_a))
            if preset_b is not None:
                buf_b = self._render_pixel_buffer_scalar(preset_b, bands)
                img_b = Image.frombytes("RGB", (_GRID_W, _GRID_H), bytes(buf_b))
                img = Image.blend(img, img_b, max(0.0, min(1.0, alpha)))
            elif alpha < 0.995:
                dark = Image.new("RGB", (_GRID_W, _GRID_H), _BG_RGB)
                img = Image.blend(dark, img, max(0.0, min(1.0, alpha)))
            img = img.resize((w, h), resample)

        self._photo = ImageTk.PhotoImage(img)
        if self._img_id is None:
            self._img_id = self.create_image(0, 0, anchor="nw", image=self._photo)
            self.tag_lower(self._img_id)
        else:
            self.itemconfigure(self._img_id, image=self._photo)
        return True

    def _draw_vector_preset(
        self, preset: str, alpha: float, w: int, h: int, bands, wave_pts, playing: bool, *, use_pool: bool = True
    ):
        if preset == "Starfield Tunnel":
            self._draw_starfield(w, h, playing, alpha, use_pool=use_pool)
        elif preset == "Circular Orbit":
            self._draw_circular_orbit(w, h, bands, playing, alpha)
        elif preset == "Oscilloscope Lissajous":
            self._draw_lissajous(w, h, wave_pts, playing, alpha, use_pool=use_pool)
        elif preset == "3D Terrain":
            self._draw_terrain(w, h, bands, wave_pts, playing, alpha)
        elif preset == "Fireworks Pulse":
            self._draw_fireworks(w, h, playing, alpha)
        else:
            self._draw_mirror_spectrum(w, h, bands, wave_pts, playing, alpha, use_pool=use_pool)

    def _draw_starfield(self, w: int, h: int, playing: bool, alpha: float = 1.0, *, use_pool: bool = True):
        cx, cy = w * 0.5, h * 0.5
        speed = 0.008 + (self._bass * 0.030 + self._beat * 0.025 if playing else 0.0)
        colors = tuple(_fade_hex(c, alpha) for c in ("#38bdf8", "#4ade80", "#f472b6"))
        ring_r = min(w, h) * (0.14 + self._bass * 0.16 + self._beat * 0.06)
        ring_col = _fade_hex("#338ced", alpha)

        if use_pool:
            self.coords(self._star_ring_id, cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r)
            self.itemconfigure(self._star_ring_id, outline=ring_col, state="normal")
        else:
            self.create_oval(
                cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r, outline=ring_col, width=2, tags="vector"
            )

        for idx, st in enumerate(self._stars):
            st[2] -= speed
            if st[2] <= 0.04:
                st[0] = self._rng.uniform(-1.0, 1.0)
                st[1] = self._rng.uniform(-1.0, 1.0)
                st[2] = 1.0
            px = cx + (st[0] / st[2]) * (w * 0.48)
            py = cy + (st[1] / st[2]) * (h * 0.48)
            if 0 <= px <= w and 0 <= py <= h:
                sz = max(1.5, (1.0 - st[2]) * (4.0 + self._treble * 4.5))
                if use_pool:
                    sid = self._star_ids[idx]
                    self.coords(sid, px - sz, py - sz, px + sz, py + sz)
                    self.itemconfigure(sid, fill=colors[st[3]], state="normal")
                else:
                    self.create_oval(
                        px - sz, py - sz, px + sz, py + sz, fill=colors[st[3]], outline="", tags="vector"
                    )

    def _draw_circular_orbit(self, w: int, h: int, bands: list[float], playing: bool, alpha: float = 1.0):
        cx, cy = w * 0.5, h * 0.5
        base_r = min(w, h) * (0.18 + self._bass * 0.07 + self._beat * 0.04)
        max_ext = min(w, h) * 0.25
        n = len(bands)
        rot = self._phase * 0.55

        total_rays = n * 2
        for i in range(total_rays):
            val = bands[i % n]
            ang = rot + (2.0 * math.pi * i / total_rays)
            r0 = base_r
            r1 = base_r + max(6.0, val * max_ext)
            x0, y0 = cx + math.cos(ang) * r0, cy + math.sin(ang) * r0
            x1, y1 = cx + math.cos(ang) * r1, cy + math.sin(ang) * r1
            col = "#f472b6" if val > 0.72 else ("#38bdf8" if val > 0.40 else "#4ade80")
            self.create_line(x0, y0, x1, y1, fill=_fade_hex(col, alpha), width=4, capstyle="round", tags="vector")

        for k in range(6):
            ang = -rot * 1.4 + k * (math.pi / 3.0)
            orb_r = base_r * (0.55 + 0.25 * math.sin(self._phase + k))
            ox, oy = cx + math.cos(ang) * orb_r, cy + math.sin(ang) * orb_r
            sz = 4.0 + self._treble * 6.0
            self.create_oval(
                ox - sz, oy - sz, ox + sz, oy + sz,
                fill=_fade_hex("#facc15", alpha), outline="", tags="vector",
            )

        self.create_oval(
            cx - base_r, cy - base_r, cx + base_r, cy + base_r,
            outline=_fade_hex("#60a5fa", alpha), width=2, tags="vector",
        )

    def _draw_lissajous(self, w: int, h: int, wave_pts: list[float], playing: bool, alpha: float = 1.0, *, use_pool: bool = True):
        cx, cy = w * 0.5, h * 0.5
        amp_x = w * (0.34 + self._mid * 0.08 + self._beat * 0.04)
        amp_y = h * (0.34 + self._bass * 0.08 + self._beat * 0.04)
        fx = 2.0 + int(self._bass * 2.0)
        fy = 3.0 + int(self._treble * 2.0)

        pts_a = []
        pts_b = []
        steps = 96
        wn = max(1, len(wave_pts))
        for i in range(steps + 1):
            t = 2.0 * math.pi * i / steps
            w_mod = wave_pts[i % wn] * (0.30 if playing else 0.0)
            x1 = cx + math.sin(fx * t + self._phase) * amp_x * (1.0 + w_mod)
            y1 = cy + math.sin(fy * t + self._phase * 0.7) * amp_y * (1.0 - w_mod)
            pts_a.extend((x1, y1))

            x2 = cx + math.sin((fx + 1) * t - self._phase * 0.8) * amp_x * 0.65
            y2 = cy + math.cos(fy * t + self._phase * 1.1) * amp_y * 0.65
            pts_b.extend((x2, y2))

        col_a = _fade_hex("#38bdf8", alpha)
        col_b = _fade_hex("#f472b6", alpha)
        if use_pool:
            self.coords(self._lissajous_a_id, *pts_a)
            self.itemconfigure(self._lissajous_a_id, fill=col_a, state="normal")
            self.coords(self._lissajous_b_id, *pts_b)
            self.itemconfigure(self._lissajous_b_id, fill=col_b, state="normal")
        else:
            self.create_line(*pts_a, fill=col_a, width=3, smooth=True, tags="vector")
            self.create_line(*pts_b, fill=col_b, width=2, smooth=True, tags="vector")

    def _draw_terrain(self, w: int, h: int, bands: list[float], wave_pts: list[float], playing: bool, alpha: float = 1.0):
        horizon_y = h * 0.34
        rows = 12
        cols = 14
        cx = w * 0.5
        scroll = (self._phase * 0.6) % 1.0

        sun_r = min(w, h) * (0.11 + self._bass * 0.06 + self._beat * 0.03)
        self.create_oval(
            cx - sun_r, horizon_y - sun_r, cx + sun_r, horizon_y + sun_r,
            fill=_fade_hex("#f43f5e", alpha * 0.55), outline=_fade_hex("#fbbf24", alpha), width=2, tags="vector",
        )

        grid_pts: list[list[tuple[float, float]]] = []
        for r in range(rows):
            depth = (r + scroll) / rows
            persp = depth * depth
            y_base = horizon_y + persp * (h - horizon_y)
            span_w = w * (0.22 + persp * 0.95)
            row_pts = []
            for c in range(cols):
                u = (c / (cols - 1)) - 0.5
                b_idx = min(len(bands) - 1, int(abs(u * 2.0) * (len(bands) - 1)))
                hill = bands[b_idx] * (1.0 - abs(u) * 0.3) * (36.0 + persp * 68.0)
                if not playing:
                    hill = 0.0
                x = cx + u * span_w
                y = y_base - hill
                row_pts.append((x, y))
            grid_pts.append(row_pts)

        line_col = _fade_hex("#22d3ee", alpha)
        cross_col = _fade_hex("#a855f7", alpha * 0.85)
        for r, r_pts in enumerate(grid_pts):
            flat = [coord for pt in r_pts for coord in pt]
            self.create_line(*flat, fill=line_col, width=2 if r > rows // 2 else 1, tags="vector")
        for c in range(cols):
            col_flat = [coord for r_pts in grid_pts for coord in r_pts[c]]
            self.create_line(*col_flat, fill=cross_col, width=1, tags="vector")

    def _draw_fireworks(self, w: int, h: int, playing: bool, alpha: float = 1.0):
        if playing and (
            (self._bass - self._prev_bass > 0.08 and len(self._sparks) < 220)
            or (len(self._sparks) < 24 and int(self._phase * 10) % 15 == 0)
        ):
            bx = self._rng.uniform(w * 0.2, w * 0.8)
            by = self._rng.uniform(h * 0.2, h * 0.7)
            col = self._rng.choice(("#38bdf8", "#f472b6", "#facc15", "#4ade80", "#fb923c"))
            count = 18
            for k in range(count):
                ang = (2.0 * math.pi * k / count) + self._rng.uniform(-0.15, 0.15)
                spd = self._rng.uniform(2.0, 6.5 + self._bass * 6.0)
                self._sparks.append([bx, by, math.cos(ang) * spd, math.sin(ang) * spd, 1.0, col])

        alive = []
        for sp in self._sparks:
            sp[0] += sp[2]
            sp[1] += sp[3]
            sp[2] *= 0.96
            sp[3] = sp[3] * 0.96 + 0.12
            sp[4] -= 0.020
            if sp[4] > 0.02 and 0 <= sp[0] <= w and 0 <= sp[1] <= h:
                alive.append(sp)
                sz = max(1.5, sp[4] * 4.5)
                c = _fade_hex(sp[5], sp[4] * alpha)
                self.create_oval(sp[0] - sz, sp[1] - sz, sp[0] + sz, sp[1] + sz, fill=c, outline="", tags="vector")
        self._sparks = alive

    def _draw_mirror_spectrum(
        self, w: int, h: int, bands: list[float], wave_pts: list[float], playing: bool, alpha: float = 1.0, *, use_pool: bool = True
    ):
        mid_y = h * 0.5
        n = len(bands)
        pad = 24
        usable_w = max(60, w - pad * 2)
        gap = 6
        bar_w = max(8, (usable_w - gap * (n - 1)) // n)
        max_h = h * 0.40
        bot_col = _fade_hex("#1f6feb", alpha)

        if use_pool and len(self._spec_top_ids) != n:
            for item_id in self._spec_top_ids + self._spec_bot_ids:
                self.delete(item_id)
            self._spec_top_ids = [
                self.create_rectangle(0, 0, 0, 0, outline="", state="hidden", tags="pooled") for _ in range(n)
            ]
            self._spec_bot_ids = [
                self.create_rectangle(0, 0, 0, 0, outline="", state="hidden", tags="pooled") for _ in range(n)
            ]

        for i, val in enumerate(bands):
            x0 = pad + i * (bar_w + gap)
            x1 = x0 + bar_w
            bh = max(3, int(val * max_h))
            raw_col = "#ff3855" if val > 0.78 else ("#f5d020" if val > 0.48 else "#22e668")
            top_col = _fade_hex(raw_col, alpha)

            if use_pool:
                top_id = self._spec_top_ids[i]
                bot_id = self._spec_bot_ids[i]
                self.coords(top_id, x0, mid_y - bh, x1, mid_y - 2)
                self.itemconfigure(top_id, fill=top_col, state="normal")
                self.coords(bot_id, x0, mid_y + 2, x1, mid_y + bh)
                self.itemconfigure(bot_id, fill=bot_col, state="normal")
            else:
                self.create_rectangle(x0, mid_y - bh, x1, mid_y - 2, fill=top_col, outline="", tags="vector")
                self.create_rectangle(x0, mid_y + 2, x1, mid_y + bh, fill=bot_col, outline="", tags="vector")

        coords = []
        for i, v in enumerate(wave_pts):
            x = pad + usable_w * (i / max(1, len(wave_pts) - 1))
            y = mid_y - v * (h * 0.25 if playing else 0.0)
            coords.extend((x, y))
        if len(coords) >= 4:
            wave_col = _fade_hex("#ffffff", alpha)
            if use_pool:
                self.coords(self._spec_wave_id, *coords)
                self.itemconfigure(self._spec_wave_id, fill=wave_col, state="normal")
            else:
                self.create_line(*coords, fill=wave_col, width=2, smooth=True, tags="vector")


class VisualizerPage:
    """Full-area Visualizer tab for gui.App (matching PlaylistsPage / CatalogPage interface)."""

    def __init__(self, app, bar_parent, body_parent):
        self.app = app
        saved_preset = app.lib.get_setting("visualizer_preset", PRESETS[0])
        self.preset_var = tk.StringVar(value=saved_preset if saved_preset in PRESETS else PRESETS[0])
        saved_auto = app.lib.get_setting("visualizer_auto_cycle", "0") == "1"
        self.auto_cycle_var = tk.BooleanVar(value=saved_auto)
        saved_secs = app.lib.get_setting("visualizer_cycle_secs", "20s")
        self.cycle_secs_var = tk.StringVar(value=saved_secs if saved_secs in _CYCLE_INTERVALS else "20s")
        self._fs_win = None
        self._fs_canvas = None

        self.bar = bar = ttk.Frame(bar_parent)
        ttk.Label(bar, text="Preset", style="Dim.TLabel").pack(side="left")
        ttk.Button(bar, text="◀", style="Side.TButton", width=3, command=lambda: self._step(-1)).pack(side="left", padx=(6, 2))
        self.preset_box = ttk.Combobox(
            bar, textvariable=self.preset_var, values=PRESETS, state="readonly", width=22
        )
        self.preset_box.pack(side="left")
        self.preset_box.bind("<<ComboboxSelected>>", lambda _e: self._on_manual_select())
        ttk.Button(bar, text="▶", style="Side.TButton", width=3, command=lambda: self._step(1)).pack(side="left", padx=(2, 10))

        ttk.Checkbutton(
            bar, text="Auto-cycle", variable=self.auto_cycle_var, command=self._save_cycle_opts
        ).pack(side="left")
        self.cycle_box = ttk.Combobox(
            bar, textvariable=self.cycle_secs_var, values=_CYCLE_INTERVALS, state="readonly", width=5
        )
        self.cycle_box.pack(side="left", padx=(4, 10))
        self.cycle_box.bind("<<ComboboxSelected>>", lambda _e: self._save_cycle_opts())

        ttk.Button(bar, text="Fullscreen (F11)", style="Side.TButton", command=self.toggle_fullscreen).pack(side="left")

        self.track_label = ttk.Label(bar, textvariable=app.now_title, style="Dim.TLabel")
        self.track_label.pack(side="right", padx=(8, 0))

        self.frame = frame = ttk.Frame(body_parent)
        self.canvas = _VisualizerCanvas(
            frame,
            app,
            get_preset=self.preset_var.get,
            on_toggle_fs=self.toggle_fullscreen,
            get_auto_cycle=self._auto_cycle_cfg,
            on_auto_next=lambda: self._step(1, reset_timer=False),
        )
        self.canvas.pack(fill="both", expand=True)
        # MainArea._show_view calls page.tree.focus_set()
        self.tree = self.canvas
        app.bind("<F11>", lambda _e: self.toggle_fullscreen() if app.view.get() == "visualizer" else None, add="+")

    def _set_mini_visualizer_suspended(self, suspended: bool):
        mini = getattr(self.app, "visualizer", None)
        if mini is not None and hasattr(mini, "set_suspended"):
            mini.set_suspended(suspended)

    def _auto_cycle_cfg(self) -> tuple[bool, float]:
        return bool(self.auto_cycle_var.get()), _parse_interval(self.cycle_secs_var.get())

    def _save_preset(self):
        self.app.lib.set_setting("visualizer_preset", self.preset_var.get())

    def _save_cycle_opts(self):
        self.app.lib.set_setting("visualizer_auto_cycle", "1" if self.auto_cycle_var.get() else "0")
        self.app.lib.set_setting("visualizer_cycle_secs", self.cycle_secs_var.get())
        if getattr(self, "canvas", None) is not None:
            self.canvas.reset_cycle_timer()
        if getattr(self, "_fs_canvas", None) is not None:
            self._fs_canvas.reset_cycle_timer()

    def _on_manual_select(self):
        self._save_preset()
        if getattr(self, "canvas", None) is not None:
            self.canvas.reset_cycle_timer()
        if getattr(self, "_fs_canvas", None) is not None:
            self._fs_canvas.reset_cycle_timer()

    def _step(self, delta: int, *, reset_timer: bool = True):
        cur = self.preset_var.get()
        idx = PRESETS.index(cur) if cur in PRESETS else 0
        self.preset_var.set(PRESETS[(idx + delta) % len(PRESETS)])
        self._save_preset()
        if reset_timer:
            if getattr(self, "canvas", None) is not None:
                self.canvas.reset_cycle_timer()
            if getattr(self, "_fs_canvas", None) is not None:
                self._fs_canvas.reset_cycle_timer()

    def refresh(self):
        fs_active = self._fs_win is not None and self._fs_win.winfo_exists()
        if self.app.view.get() == "visualizer" and not fs_active:
            self._set_mini_visualizer_suspended(True)
            self.canvas.start()
        else:
            self.canvas.stop()
            self._set_mini_visualizer_suspended(fs_active)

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
                self._set_mini_visualizer_suspended(True)
                self.canvas.start()
            else:
                self._set_mini_visualizer_suspended(False)
            return

        self.canvas.stop()
        self._set_mini_visualizer_suspended(True)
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
            get_auto_cycle=self._auto_cycle_cfg,
            on_auto_next=lambda: self._step(1, reset_timer=False),
        )
        fs.pack(fill="both", expand=True)
        win.bind("<Escape>", lambda _e: self.toggle_fullscreen())
        win.bind("<F11>", lambda _e: self.toggle_fullscreen())
        win.bind("<Left>", lambda _e: self._step(-1))
        win.bind("<Right>", lambda _e: self._step(1))
        win.protocol("WM_DELETE_WINDOW", self.toggle_fullscreen)
        self._fs_win = win
        self._fs_canvas = fs
        fs.start()
        win.focus_set()