    def test_media_keys_defined_in_hotkeys(self):
        actions = {a for a, _, _ in hotkeys.MEDIA_KEYS}
        self.assertEqual(actions, {"play_pause", "next", "previous", "stop"})
        self.assertIn("stop", hotkeys.ACTION_LABELS)


if __name__ == "__main__":
    unittest.main()
