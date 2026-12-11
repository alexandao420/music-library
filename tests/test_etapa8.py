import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from musiclib import hotkeys, player


class TestEtapa8(unittest.TestCase):
    def test_replaygain_db_parses_and_clamps(self):
        fake_easy = mock.MagicMock()
        fake_easy.tags = {"replaygain_track_gain": ["-6.02 dB"]}
        fake_easy.get.side_effect = lambda k: fake_easy.tags.get(k)

        fake_mutagen = types.ModuleType("mutagen")
        fake_mutagen.File = lambda path, easy=False: fake_easy if easy else None
        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            db = player._replaygain_db("song.mp3")
        self.assertAlmostEqual(db, -6.02, places=2)

        fake_easy.tags = {"replaygain_track_gain": ["-30.0 dB"]}
        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            self.assertEqual(player._replaygain_db("song.mp3"), -18.0)

        fake_easy.tags = {"replaygain_track_gain": ["+20.0 dB"]}
        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            self.assertEqual(player._replaygain_db("song.mp3"), 12.0)

    def test_effective_volume_applies_replaygain_when_normalize_on(self):
        p = player.Player()
        p.volume = 0.8
        p._track_gain_db = -6.0206  # ~0.5x linear gain
        p.normalize = False
        self.assertAlmostEqual(p._effective_volume(), 0.8, places=3)

        p.set_normalize(True)
        self.assertAlmostEqual(p._effective_volume(), 0.4, places=2)

    def test_media_keys_defined_in_hotkeys(self):
        actions = {a for a, _, _ in hotkeys.MEDIA_KEYS}
        self.assertEqual(actions, {"play_pause", "next", "previous", "stop"})
        self.assertIn("stop", hotkeys.ACTION_LABELS)


if __name__ == "__main__":
    unittest.main()
