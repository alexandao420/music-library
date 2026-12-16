import math
import struct
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

try:
    import tkinter as tk
except ImportError:
    tk = types.ModuleType("tkinter")
    sys.modules["tkinter"] = tk
if not hasattr(tk, "Canvas"):
    tk.Canvas = object
if "tkinter.ttk" not in sys.modules:
    import importlib
    try:
        importlib.import_module("tkinter.ttk")
    except ImportError:
        sys.modules["tkinter.ttk"] = types.ModuleType("tkinter.ttk")

from musiclib import visualizer, visualizer_page


class TestVisualizer(unittest.TestCase):
    def test_analyze_pcm_chunk_detects_tone_over_silence(self):
        silence = [0.0] * visualizer.HOP_SAMPLES
        b_sil, w_sil = visualizer._analyze_pcm_chunk(silence)
        self.assertEqual(len(b_sil), visualizer.BANDS)
        self.assertEqual(len(w_sil), visualizer.WAVE_POINTS)
        self.assertEqual(max(b_sil), 0.0)

        tone = [
            0.8 * math.sin(2.0 * math.pi * 440.0 * i / visualizer.SAMPLE_RATE)
            for i in range(visualizer.HOP_SAMPLES)
        ]
        b_tone, w_tone = visualizer._analyze_pcm_chunk(tone)
        self.assertGreater(max(b_tone), 0.25)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in b_tone))
        self.assertTrue(all(-1.0 <= v <= 1.0 for v in w_tone))

    def test_audio_spectrum_decodes_wav_when_ffmpeg_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "tone.wav"
            with wave.open(str(wav_path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(8000)
                frames = b"".join(
                    struct.pack("<h", int(16000 * math.sin(2.0 * math.pi * 300.0 * i / 8000)))
                    for i in range(4000)
                )
                w.writeframes(frames)

            spec = visualizer.AudioSpectrum()
            with mock.patch.object(visualizer, "ffmpeg_path", return_value=None):
                spec._decode_worker(str(wav_path), spec._cancel)

            bands, wave_pts = spec.sample_at(0.1)
            self.assertEqual(len(bands), visualizer.BANDS)
            self.assertGreater(max(bands), 0.1)
            self.assertEqual(len(wave_pts), visualizer.WAVE_POINTS)

    def test_read_audio_info_formats_bitrate_and_samplerate(self):
        fake_file = mock.MagicMock()
        fake_file.info = types.SimpleNamespace(bitrate=320000, sample_rate=44100, channels=2)
        fake_mutagen = types.ModuleType("mutagen")
        fake_mutagen.File = lambda _p: fake_file
        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            info = visualizer.read_audio_info("song.mp3")
        self.assertEqual(info, "320 kbps · 44.1 kHz · stereo")

    def test_visualizer_page_presets_and_fast_sin(self):
        self.assertEqual(len(visualizer_page.PRESETS), 10)
        self.assertIn("Aurora Waves", visualizer_page.PRESETS)
        self.assertIn("Circular Orbit", visualizer_page.PRESETS)
        self.assertIn("Oscilloscope Lissajous", visualizer_page.PRESETS)
        self.assertIn("Neon Matrix", visualizer_page.PRESETS)
        self.assertIn("3D Terrain", visualizer_page.PRESETS)
        self.assertIn("Fireworks Pulse", visualizer_page.PRESETS)
        for angle in (0.0, math.pi / 4, math.pi / 2, math.pi, -math.pi / 3, 7.5):
            self.assertAlmostEqual(
                visualizer_page._fast_sin(angle), math.sin(angle), delta=0.03
            )

    def test_visualizer_page_step_cycles_presets_and_persists(self):
        calls = []
        fake_var = mock.MagicMock()
        state = {"val": "Plasma Spiral"}
        fake_var.get.side_effect = lambda: state["val"]
        fake_var.set.side_effect = lambda v: state.__setitem__("val", v)

        page = object.__new__(visualizer_page.VisualizerPage)
        page.preset_var = fake_var
        page.app = types.SimpleNamespace(
            lib=types.SimpleNamespace(set_setting=lambda k, v: calls.append((k, v)))
        )

        page._step(1)
        self.assertEqual(state["val"], visualizer_page.PRESETS[1])
        self.assertEqual(calls[-1], ("visualizer_preset", visualizer_page.PRESETS[1]))

        page._step(-2)
        self.assertEqual(state["val"], visualizer_page.PRESETS[-1])
        self.assertEqual(calls[-1], ("visualizer_preset", visualizer_page.PRESETS[-1]))



    def test_harmonic_fade_and_auto_cycle_transition(self):
        self.assertEqual(visualizer_page._fade_hex("#ffffff", 1.0), "#ffffff")
        self.assertEqual(visualizer_page._fade_hex("#ffffff", 0.0), "#05060a")
        self.assertAlmostEqual(visualizer_page._smoothstep(0.0), 0.0)
        self.assertAlmostEqual(visualizer_page._smoothstep(0.5), 0.5)
        self.assertAlmostEqual(visualizer_page._smoothstep(1.0), 1.0)

        state = {"preset": "Plasma Spiral", "auto_calls": 0}
        c = object.__new__(visualizer_page._VisualizerCanvas)
        c._get_preset = lambda: state["preset"]
        c._get_auto_cycle = lambda: (True, 10.0)
        c._on_auto_next = lambda: state.__setitem__("preset", "Aurora Waves")
        c._cur_preset = "Plasma Spiral"
        c._prev_preset = None
        c._blend = 1.0
        c._cycle_elapsed = 9.9
        c._bass = 0.2
        c._prev_bass = 0.2

        c._update_transition(0.2, playing=True)
        self.assertEqual(state["preset"], "Aurora Waves")
        self.assertEqual(c._prev_preset, "Plasma Spiral")
        self.assertEqual(c._cur_preset, "Aurora Waves")
        self.assertLess(c._blend, 1.0)

        c._update_transition(2.0, playing=True)
        self.assertIsNone(c._prev_preset)
        self.assertEqual(c._blend, 1.0)

    def test_visualizer_page_refresh_suspends_and_resumes_mini_visualizer(self):
        page = object.__new__(visualizer_page.VisualizerPage)
        states = []
        mini = types.SimpleNamespace(set_suspended=lambda v: states.append(v))
        canvas_calls = []
        page.canvas = types.SimpleNamespace(
            start=lambda: canvas_calls.append("start"),
            stop=lambda: canvas_calls.append("stop"),
        )
        page._fs_win = None
        view_state = {"v": "visualizer"}
        page.app = types.SimpleNamespace(
            view=types.SimpleNamespace(get=lambda: view_state["v"]),
            visualizer=mini,
        )

        page.refresh()
        self.assertEqual(states[-1], True)
        self.assertEqual(canvas_calls[-1], "start")

        view_state["v"] = "songs"
        page.refresh()
        self.assertEqual(states[-1], False)
        self.assertEqual(canvas_calls[-1], "stop")

    def test_visualizer_canvas_freezes_when_not_playing(self):
        c = object.__new__(visualizer_page._VisualizerCanvas)
        c._active = True
        c._last_tick_t = 0.0
        c._phase = 1.5
        c._bass = 0.5
        c._mid = 0.4
        c._treble = 0.3
        c._prev_bass = 0.5
        c._beat = 0.2
        c._fb = None
        c._img_id = None
        c._idle_text_id = 1
        c.app = types.SimpleNamespace(
            player=types.SimpleNamespace(current=None, paused=False, position=lambda: 0.0),
            visualizer=None,
        )
        c.winfo_exists = lambda: True
        c.winfo_width = lambda: 800
        c.winfo_height = lambda: 600
        c.delete = lambda *_a: None
        c.itemconfigure = lambda *_a, **_kw: None
        c.coords = lambda *_a: None
        c.tag_raise = lambda *_a: None
        c._schedule = lambda: None
        c._tick()
        self.assertEqual(c._phase, 1.5)

if __name__ == "__main__":
    unittest.main()
