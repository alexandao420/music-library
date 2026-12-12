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

from musiclib import visualizer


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


if __name__ == "__main__":
    unittest.main()
