import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from musiclib import player


class _FakeMedia:
    def __init__(self, path):
        self.path = path
        self.options = []

    def add_option(self, opt):
        self.options.append(opt)


class _FakeMediaPlayer:
    def __init__(self):
        self.media = None
        self.volume = 80
        self.time_ms = 0
        self.state = 3  # Playing
        self.paused = False
        self.stopped = False
        self.released = False

    def set_media(self, media):
        self.media = media

    def audio_set_volume(self, vol):
        self.volume = vol

    def play(self):
        self.stopped = False
        self.state = 3
        return 0

    def set_pause(self, flag):
        self.paused = bool(flag)
        self.state = 4 if self.paused else 3

    def stop(self):
        self.stopped = True
        self.state = 5

    def set_time(self, ms):
        self.time_ms = ms

    def get_time(self):
        return self.time_ms

    def get_state(self):
        return self.state

    def release(self):
        self.released = True


class _FakeInstance:
    def __init__(self, *args):
        self.mp = _FakeMediaPlayer()

    def media_new(self, path):
        return _FakeMedia(path)

    def media_player_new(self):
        return self.mp

    def release(self):
        pass


def _make_fake_vlc():
    mod = types.ModuleType("vlc")
    mod.Instance = lambda *args: _FakeInstance(*args)
    mod.State = types.SimpleNamespace(Playing=3, Paused=4, Stopped=5, Ended=6, Error=7)
    return mod


class PlayerBackendTests(unittest.TestCase):
    def setUp(self):
        player._VLC_CHECKED = None

    def test_vlc_plays_m4a_aac_wma_and_releases_handles(self):
        fake_vlc = _make_fake_vlc()
        with tempfile.TemporaryDirectory() as tmp:
            m4a = Path(tmp) / "song.m4a"
            aac = Path(tmp) / "song2.aac"
            wma = Path(tmp) / "song3.wma"
            for p in (m4a, aac, wma):
                p.write_bytes(b"fake")

            with mock.patch.dict(sys.modules, {"vlc": fake_vlc}), \
                 mock.patch.object(player, "_pygame_available", return_value=False):
                player._VLC_CHECKED = None
                self.assertTrue(player.available())
                self.assertTrue(player.is_playable(str(m4a)))
                self.assertTrue(player.is_playable(str(aac)))
                self.assertTrue(player.is_playable(str(wma)))

                events = []
                p = player.Player(
                    on_change=lambda r, st: events.append((r["id"] if r else None, st)),
                    on_unplayable=lambda r, why: self.fail(f"Unexpected unplayable: {why}"),
                )
                rows = [
                    {"id": 1, "artist": "A", "title": "M4A", "local_path": str(m4a), "duration": 120.0},
                    {"id": 2, "artist": "B", "title": "WMA", "local_path": str(wma), "duration": 90.0},
                ]
                self.assertTrue(p.set_queue(rows, 0))
                self.assertEqual(p._backend, "vlc")
                self.assertEqual(events[-1], (1, "playing"))

                p.set_volume(0.5)
                self.assertEqual(p._vlc_mp.volume, 50)

                p.seek(45.0)
                self.assertEqual(p._vlc_mp.time_ms, 45000)
                self.assertEqual(p.position(), 45.0)

                p.pause()
                self.assertTrue(p.paused)
                p.resume()
                self.assertFalse(p.paused)

                # Simulate track end -> advances to WMA track 2
                p._vlc_mp.state = fake_vlc.State.Ended
                p.tick()
                self.assertEqual(p.current["id"], 2)

                # let_go releases file handle for Windows move/delete
                self.assertTrue(p.let_go({str(wma)}))
                self.assertIsNone(p._vlc_mp.media)
                p.close()

    def test_m4a_reports_clear_reason_when_vlc_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            m4a = Path(tmp) / "song.m4a"
            m4a.write_bytes(b"fake")
            with mock.patch.object(player, "_vlc_available", return_value=False), \
                 mock.patch.object(player, "_pygame_available", return_value=True):
                reasons = []
                p = player.Player(on_unplayable=lambda r, why: reasons.append(why))
                ok = p.set_queue([{"id": 1, "artist": "A", "title": "T", "local_path": str(m4a), "duration": 10}], 0)
                self.assertFalse(ok)
                self.assertTrue(any("python-vlc" in r for r in reasons))


if __name__ == "__main__":
    unittest.main()
