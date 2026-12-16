"""Winamp-style real-time spectrum analyzer & oscilloscope synchronized with playback."""
from __future__ import annotations

import math
import shutil
import struct
import subprocess
import threading
import tkinter as tk
import wave
from pathlib import Path
from . import log as _log

_logger = _log.get_logger(__name__)

BANDS = 16
FPS = 40
SAMPLE_RATE = 11025
HOP_SAMPLES = SAMPLE_RATE // FPS  # ~275 samples per 25ms frame
WAVE_POINTS = 32
MODES = ("winamp", "modern", "scope", "off")
MODE_LABELS = {
    "winamp": "Winamp",
    "modern": "Modern",
    "scope": "Scope",
    "off": "Off",
}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Precompute Goertzel coefficients for 16 log-spaced bands from 65 Hz to 4800 Hz
_WIN_N = 128
_FREQS = [65.0 * ((4800.0 / 65.0) ** (i / (BANDS - 1))) for i in range(BANDS)]
_GOERTZEL_COEFFS = [2.0 * math.cos(2.0 * math.pi * f / SAMPLE_RATE) for f in _FREQS]
_HANN = [0.5 * (1.0 - math.cos(2.0 * math.pi * n / (_WIN_N - 1))) for n in range(_WIN_N)]
_SEGS = 10


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def read_audio_info(path: str | Path | None) -> str:
    """Return '320 kbps · 44 kHz · stereo' using mutagen when available."""
    if not path:
        return ""
    try:
        import mutagen

        f = mutagen.File(str(path))
        if f is None or not getattr(f, "info", None):
            return ""
        info = f.info
        bits = []
        br = getattr(info, "bitrate", 0) or 0
        if br > 0:
            bits.append(f"{round(br / 1000)} kbps")
        sr = getattr(info, "sample_rate", 0) or 0
        if sr > 0:
            khz = sr / 1000.0
            bits.append(f"{int(khz) if khz.is_integer() else round(khz, 1)} kHz")
        ch = getattr(info, "channels", 0) or 0
        if ch == 1:
            bits.append("mono")
        elif ch >= 2:
            bits.append("stereo")
        return " · ".join(bits)
    except Exception:
        return ""


def _analyze_pcm_chunk(samples: list[float]) -> tuple[list[float], list[float]]:
    """Compute 16-band spectrum (0..1) and 32-point downsampled waveform (-1..1)."""
    n = len(samples)
    if n == 0:
        return [0.0] * BANDS, [0.0] * WAVE_POINTS

    # Waveform: 32 evenly spaced samples
    step = max(1, n // WAVE_POINTS)
    wave_pts = []
    for i in range(WAVE_POINTS):
        idx = min(n - 1, i * step)
        wave_pts.append(max(-1.0, min(1.0, samples[idx])))

    # Spectrum via Goertzel on first _WIN_N samples (Hann-windowed)
    win = samples[:_WIN_N]
    if len(win) < _WIN_N:
        win = win + [0.0] * (_WIN_N - len(win))
    windowed = [win[i] * _HANN[i] for i in range(_WIN_N)]

    bands = []
    for idx, coeff in enumerate(_GOERTZEL_COEFFS):
        s0 = s1 = s2 = 0.0
        for x in windowed:
            s0 = x + coeff * s1 - s2
            s2 = s1
            s1 = s0
        power = s1 * s1 + s2 * s2 - coeff * s1 * s2
        mag = math.sqrt(max(0.0, power)) / (_WIN_N * 0.25)
        # Mild high-frequency tilt + log compression for pleasant Winamp response
        boost = 1.0 + idx * 0.14
        val = math.log1p(mag * boost * 6.0) / math.log1p(6.0)
        bands.append(max(0.0, min(1.0, val)))

    return bands, wave_pts


class AudioSpectrum:
    """Streams PCM frames via ffmpeg (or wave for .wav) in a background thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._path: str | None = None
        self._frames: list[tuple[list[float], list[float]]] = []
        self._failed = False

    def clear(self):
        self._cancel.set()
        with self._lock:
            self._path = None
            self._frames = []
            self._failed = False

    def load(self, path: str | None):
        if not path:
            self.clear()
            return
        norm_path = str(path)
        with self._lock:
            if norm_path == self._path:
                return
        self._cancel.set()
        cancel = threading.Event()
        self._cancel = cancel
        with self._lock:
            self._path = norm_path
            self._frames = []
            self._failed = False

        threading.Thread(
            target=self._decode_worker,
            args=(norm_path, cancel),
            name="viz-decode",
            daemon=True,
        ).start()

    def _append_pcm_bytes(self, raw: bytes, buf: bytearray, cancel: threading.Event):
        buf.extend(raw)
        frame_bytes = HOP_SAMPLES * 2
        while len(buf) >= frame_bytes and not cancel.is_set():
            chunk = bytes(buf[:frame_bytes])
            del buf[:frame_bytes]
            ints = struct.unpack(f"<{HOP_SAMPLES}h", chunk)
            samples = [v / 32768.0 for v in ints]
            frame = _analyze_pcm_chunk(samples)
            with self._lock:
                self._frames.append(frame)

    def _decode_worker(self, path: str, cancel: threading.Event):
        exe = ffmpeg_path()
        if exe:
            proc = None
            try:
                proc = subprocess.Popen(
                    [exe, "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=NO_WINDOW,
                )
                buf = bytearray()
                while not cancel.is_set():
                    data = proc.stdout.read(HOP_SAMPLES * 2 * 4)
                    if not data:
                        break
                    self._append_pcm_bytes(data, buf, cancel)
                return
            except Exception:
                _logger.debug("Suppressed error in visualizer", exc_info=True)
            finally:
                if proc is not None:
                    try:
                        proc.kill()
                        proc.wait(timeout=1)
                    except Exception:
                        _logger.debug("Suppressed error in visualizer", exc_info=True)

        # Fallback: native .wav reading without ffmpeg
        if Path(path).suffix.lower() == ".wav":
            try:
                with wave.open(path, "rb") as w:
                    ch = w.getnchannels()
                    sw = w.getsampwidth()
                    sr = w.getframerate()
                    if sw == 2 and sr > 0:
                        hop = max(64, sr // FPS)
                        while not cancel.is_set():
                            raw = w.readframes(hop)
                            if not raw:
                                break
                            n_samples = len(raw) // (2 * ch)
                            if n_samples <= 0:
                                break
                            ints = struct.unpack(f"<{n_samples * ch}h", raw[:n_samples * ch * 2])
                            mono = [ints[i * ch] / 32768.0 for i in range(n_samples)]
                            frame = _analyze_pcm_chunk(mono)
                            with self._lock:
                                self._frames.append(frame)
                        return
            except Exception:
                _logger.debug("Suppressed error in visualizer", exc_info=True)

        with self._lock:
            self._failed = True

    def sample_at(self, pos_seconds: float, phase: float = 0.0) -> tuple[list[float], list[float]]:
        idx = max(0, int(pos_seconds * FPS))
        with self._lock:
            if idx < len(self._frames):
                return self._frames[idx]
            failed = self._failed

        if failed:
            # Gentle fallback animation if ffmpeg is missing/unreadable
            bands = [
                max(0.08, min(0.85, 0.35 + 0.30 * math.sin(phase * 3.1 + i * 0.55) * math.cos(phase * 1.7 - i * 0.25)))
                for i in range(BANDS)
            ]
            wave_pts = [0.4 * math.sin(phase * 5.0 + i * 0.45) for i in range(WAVE_POINTS)]
            return bands, wave_pts
        return [0.0] * BANDS, [0.0] * WAVE_POINTS


class WinampVisualizer(tk.Canvas):
    """Compact Winamp-style spectrum/oscilloscope canvas with pooled items."""

    def __init__(self, master, get_state, on_mode_change=None, mode="winamp", width=188, height=52):
        super().__init__(
            master,
            width=width,
            height=height,
            bg="#0a0c10",
            highlightthickness=1,
            highlightbackground="#2b2f38",
            borderwidth=0,
            cursor="hand2",
        )
        self._get_state = get_state  # returns (playing: bool, position_sec: float)
        self._on_mode_change = on_mode_change
        self.mode = mode if mode in MODES else "winamp"
        self.spectrum = AudioSpectrum()
        self._bars = [0.0] * BANDS
        self._peaks = [0.0] * BANDS
        self._peak_hold = [0] * BANDS
        self._phase = 0.0
        self._after_id = None
        self._suspended = False
        self._accent = "#338ced"
        self._fg2 = "#9a9a9a"

        # Pre-allocate reusable canvas primitives (zero delete/create per frame)
        self._canvas_w = width
        self._canvas_h = height
        self._off_text_id = self.create_text(
            width // 2, height // 2, text="VIZ OFF", fill=self._fg2, font=("Segoe UI", 8, "bold"), state="hidden"
        )
        self._scope_mid_id = self.create_line(4, height / 2.0, width - 4, height / 2.0, fill="#19222b", state="hidden")
        self._scope_line_id = self.create_line(0, 0, 0, 0, fill="#24f060", width=2, smooth=True, state="hidden")

        self._modern_bar_ids = [
            self.create_rectangle(0, 0, 0, 0, fill=self._accent, outline="", state="hidden") for _ in range(BANDS)
        ]
        self._peak_ids = [
            self.create_rectangle(0, 0, 0, 0, fill="#f5f5f5", outline="", state="hidden") for _ in range(BANDS)
        ]
        self._seg_ids: list[list[int]] = []
        for _ in range(BANDS):
            col_segs = []
            for s in range(_SEGS):
                color = "#ff3838" if s >= _SEGS - 2 else ("#f2d824" if s >= _SEGS - 4 else "#1ee64e")
                col_segs.append(self.create_rectangle(0, 0, 0, 0, fill=color, outline="", state="hidden"))
            self._seg_ids.append(col_segs)

        self._layout_geometry(width, height)
        self.bind("<Button-1>", lambda _e: self.cycle_mode())
        self._schedule()

    def _layout_geometry(self, w: int, h: int):
        """Precompute static X coordinates and segment Y slots."""
        self._canvas_w = w
        self._canvas_h = h
        self.coords(self._off_text_id, w // 2, h // 2)
        self.coords(self._scope_mid_id, 4, h / 2.0, w - 4, h / 2.0)

        pad_x, pad_y = 5, 4
        usable_w = w - pad_x * 2
        usable_h = h - pad_y * 2
        gap = 2
        bar_w = max(4, (usable_w - gap * (BANDS - 1)) // BANDS)
        seg_h = max(2, (usable_h - (_SEGS - 1)) // _SEGS)

        self._band_x: list[tuple[int, int]] = []
        self._seg_y: list[tuple[int, int]] = []
        for s in range(_SEGS):
            y1 = h - pad_y - s * (seg_h + 1)
            y0 = y1 - seg_h + 1
            self._seg_y.append((y0, y1))

        for i in range(BANDS):
            x0 = pad_x + i * (bar_w + gap)
            x1 = x0 + bar_w
            self._band_x.append((x0, x1))
            for s in range(_SEGS):
                y0, y1 = self._seg_y[s]
                self.coords(self._seg_ids[i][s], x0, y0, x1, y1)

    def set_suspended(self, suspended: bool):
        """Pause/resume rendering loop without clearing decoded spectrum (used when fullscreen/tab visualizer is active)."""
        suspended = bool(suspended)
        if self._suspended == suspended:
            return
        self._suspended = suspended
        if suspended:
            if self._after_id is not None:
                try:
                    self.after_cancel(self._after_id)
                except Exception:
                    _logger.debug("Suppressed error in visualizer", exc_info=True)
                self._after_id = None
        else:
            if self._after_id is None and self.winfo_exists():
                self._schedule()

    def set_palette(self, p: dict):
        self._accent = p.get("accent", "#338ced")
        self._fg2 = p.get("fg2", "#9a9a9a")
        self.configure(highlightbackground=p.get("border", "#2b2f38"))
        self.itemconfigure(self._off_text_id, fill=self._fg2)
        for bar_id in self._modern_bar_ids:
            self.itemconfigure(bar_id, fill=self._accent)

    def set_mode(self, mode: str):
        if mode in MODES:
            self.mode = mode
            self._draw()

    def cycle_mode(self):
        idx = (MODES.index(self.mode) + 1) % len(MODES)
        self.mode = MODES[idx]
        if self._on_mode_change:
            self._on_mode_change(self.mode)
        self._draw()

    def load(self, path: str | None):
        self._bars = [0.0] * BANDS
        self._peaks = [0.0] * BANDS
        self._peak_hold = [0] * BANDS
        self.spectrum.load(path)

    def stop(self):
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                _logger.debug("Suppressed error in visualizer", exc_info=True)
            self._after_id = None
        self.spectrum.clear()

    def _schedule(self):
        if not self._suspended and self.winfo_exists():
            self._after_id = self.after(1000 // FPS, self._tick)

    def _tick(self):
        self._after_id = None
        if self._suspended or not self.winfo_exists():
            return
        self._phase += 1.0 / FPS
        playing, pos = self._get_state()
        if self.mode != "off":
            if playing:
                target, wave_pts = self.spectrum.sample_at(pos, self._phase)
            else:
                target, wave_pts = [0.0] * BANDS, [0.0] * WAVE_POINTS

            decay = 0.84  # Adjusted for 40 FPS so falloff matches original 20 FPS feel
            for i in range(BANDS):
                t = target[i]
                if t >= self._bars[i]:
                    self._bars[i] = t
                else:
                    self._bars[i] = max(0.0, self._bars[i] * decay)

                if self._bars[i] >= self._peaks[i]:
                    self._peaks[i] = self._bars[i]
                    self._peak_hold[i] = 12
                elif self._peak_hold[i] > 0:
                    self._peak_hold[i] -= 1
                else:
                    self._peaks[i] = max(0.0, self._peaks[i] - 0.022)

            self._draw(wave_pts if playing else [0.0] * WAVE_POINTS)
        self._schedule()

    def _hide_all_layers(self):
        self.itemconfigure(self._off_text_id, state="hidden")
        self.itemconfigure(self._scope_mid_id, state="hidden")
        self.itemconfigure(self._scope_line_id, state="hidden")
        for i in range(BANDS):
            self.itemconfigure(self._modern_bar_ids[i], state="hidden")
            self.itemconfigure(self._peak_ids[i], state="hidden")
            for seg_id in self._seg_ids[i]:
                self.itemconfigure(seg_id, state="hidden")

    def _draw(self, wave_pts: list[float] | None = None):
        w = int(self.cget("width"))
        h = int(self.cget("height"))
        if w != self._canvas_w or h != self._canvas_h:
            self._layout_geometry(w, h)

        self._hide_all_layers()

        if self.mode == "off":
            self.itemconfigure(self._off_text_id, state="normal")
            return

        if self.mode == "scope":
            mid = h / 2.0
            self.itemconfigure(self._scope_mid_id, state="normal")
            pts = wave_pts or [0.0] * WAVE_POINTS
            coords = []
            for i, v in enumerate(pts):
                x = 4 + (w - 8) * (i / max(1, len(pts) - 1))
                y = mid - v * (h * 0.42)
                coords.extend((x, y))
            if len(coords) >= 4:
                self.coords(self._scope_line_id, *coords)
                self.itemconfigure(self._scope_line_id, state="normal")
            return

        pad_y = 4
        usable_h = h - pad_y * 2

        if self.mode == "modern":
            for i in range(BANDS):
                x0, x1 = self._band_x[i]
                val = self._bars[i]
                peak = self._peaks[i]
                bh = int(round(val * usable_h))
                if bh > 0:
                    bar_id = self._modern_bar_ids[i]
                    self.coords(bar_id, x0, h - pad_y - bh, x1, h - pad_y)
                    self.itemconfigure(bar_id, state="normal")
                if peak > 0.03:
                    py = h - pad_y - int(round(peak * usable_h))
                    pk_id = self._peak_ids[i]
                    self.coords(pk_id, x0, max(pad_y, py - 2), x1, max(pad_y, py))
                    self.itemconfigure(pk_id, fill="#e6f2ff", state="normal")
        else:
            for i in range(BANDS):
                x0, x1 = self._band_x[i]
                val = self._bars[i]
                peak = self._peaks[i]
                lit = int(round(val * _SEGS))
                col_segs = self._seg_ids[i]
                for s in range(lit):
                    self.itemconfigure(col_segs[s], state="normal")
                if peak > 0.04:
                    ps = min(_SEGS - 1, int(round(peak * (_SEGS - 1))))
                    py1 = h - pad_y - ps * (max(2, (usable_h - (_SEGS - 1)) // _SEGS) + 1)
                    py0 = py1 - 1
                    pk_id = self._peak_ids[i]
                    self.coords(pk_id, x0, py0, x1, py1 + 1)
                    self.itemconfigure(pk_id, fill="#f5f5f5", state="normal")