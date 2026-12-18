"""Tests verifying dedupe ranks duplicates by real audio quality (codec, bitrate, cover-adjusted size)."""

import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

from musiclib import dedupe


def _fake_audio(info_cls_name, bitrate=0, sample_rate=44100, bits_per_sample=0, cover_bytes=0):
    info_cls = type(info_cls_name, (), {})
    info = info_cls()
    info.bitrate = bitrate
    info.sample_rate = sample_rate
    info.bits_per_sample = bits_per_sample

    audio = types.SimpleNamespace(info=info, pictures=[], tags=None)
    if cover_bytes:
        apic = types.SimpleNamespace(data=b"x" * cover_bytes)

        class _Tags:
            def getall(self, key):
                return [apic] if key == "APIC" else []

            def get(self, _key):
                return None

        audio.tags = _Tags()
    return audio


def test_score_prefers_largest_local_file_then_links_then_oldest():
    dedupe._QUALITY_CACHE.clear()
    with tempfile.TemporaryDirectory() as tmp:
        small = Path(tmp) / "small.mp3"
        large = Path(tmp) / "large.mp3"
        small.write_bytes(b"a" * 1000)
        large.write_bytes(b"b" * 5000)

        r_small_rich = {"id": 1, "local_path": str(small), "spotify_url": "https://sp", "youtube_url": "https://yt"}
        r_large_plain = {"id": 2, "local_path": str(large), "spotify_url": None, "youtube_url": None}
        r_missing = {"id": 0, "local_path": None, "spotify_url": "https://sp", "youtube_url": "https://yt"}

        fake_mutagen = types.ModuleType("mutagen")
        fake_mutagen.File = lambda _p: None
        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            assert max([r_missing, r_small_rich, r_large_plain], key=dedupe._score)["id"] == 2

            same = Path(tmp) / "same.mp3"
            same.write_bytes(b"c" * 5000)
            r_same_rich = {"id": 3, "local_path": str(same), "spotify_url": "https://sp", "youtube_url": None}
            assert max([r_large_plain, r_same_rich], key=dedupe._score)["id"] == 3


def test_score_prefers_flac_over_wav_and_ignores_huge_cover_art():
    dedupe._QUALITY_CACHE.clear()
    with tempfile.TemporaryDirectory() as tmp:
        flac = Path(tmp) / "song.flac"
        wav = Path(tmp) / "song.wav"
        mp3_big_cover = Path(tmp) / "low_cover.mp3"
        mp3_320 = Path(tmp) / "hq.mp3"
        flac.write_bytes(b"0" * 20000)
        wav.write_bytes(b"0" * 50000)
        mp3_big_cover.write_bytes(b"0" * 12000)  # 12 KB file with 10 KB cover
        mp3_320.write_bytes(b"0" * 8000)

        meta = {
            str(flac): _fake_audio("StreamInfoFLAC", sample_rate=44100, bits_per_sample=16),
            str(wav): _fake_audio("WAVEInfo", sample_rate=44100, bits_per_sample=16),
            str(mp3_big_cover): _fake_audio("MPEGInfo", bitrate=128000, sample_rate=44100, cover_bytes=10000),
            str(mp3_320): _fake_audio("MPEGInfo", bitrate=320000, sample_rate=44100),
        }
        fake_mutagen = types.ModuleType("mutagen")
        fake_mutagen.File = lambda p: meta.get(p)

        r_flac = {"id": 1, "local_path": str(flac), "spotify_url": None, "youtube_url": None}
        r_wav = {"id": 2, "local_path": str(wav), "spotify_url": None, "youtube_url": None}
        r_low = {"id": 3, "local_path": str(mp3_big_cover), "spotify_url": None, "youtube_url": None}
        r_320 = {"id": 4, "local_path": str(mp3_320), "spotify_url": None, "youtube_url": None}

        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            assert max([r_wav, r_flac], key=dedupe._score)["id"] == 1
            assert max([r_low, r_320], key=dedupe._score)["id"] == 4
            assert max([r_320, r_flac], key=dedupe._score)["id"] == 1
            assert dedupe.describe_audio_quality(str(flac)) == "FLAC 16b/44.1k"
            assert dedupe.describe_audio_quality(str(mp3_320)) == "MP3 320k"


def test_score_accounts_for_modern_codec_efficiency():
    dedupe._QUALITY_CACHE.clear()
    with tempfile.TemporaryDirectory() as tmp:
        opus = Path(tmp) / "song.opus"
        mp3 = Path(tmp) / "song.mp3"
        opus.write_bytes(b"0" * 3000)
        mp3.write_bytes(b"0" * 5000)

        meta = {
            str(opus): _fake_audio("OggOpusInfo", bitrate=160000, sample_rate=48000),  # ~256k MP3 equiv
            str(mp3): _fake_audio("MPEGInfo", bitrate=192000, sample_rate=44100),
        }
        fake_mutagen = types.ModuleType("mutagen")
        fake_mutagen.File = lambda p: meta.get(p)

        r_opus = {"id": 1, "local_path": str(opus), "spotify_url": None, "youtube_url": None}
        r_mp3 = {"id": 2, "local_path": str(mp3), "spotify_url": None, "youtube_url": None}

        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            assert max([r_mp3, r_opus], key=dedupe._score)["id"] == 1
            assert dedupe.describe_audio_quality(str(opus)) == "OPUS 160k"
