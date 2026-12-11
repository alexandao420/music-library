import inspect
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import rapidfuzz  # noqa: F401
except ImportError:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 100 if a == b else 0)
    sys.modules["rapidfuzz"] = rf

try:
    import tkinter  # noqa: F401
except ImportError:
    tk = types.ModuleType("tkinter")
    sys.modules["tkinter"] = tk
    for sub in ("ttk", "messagebox", "filedialog", "simpledialog"):
        m = types.ModuleType(f"tkinter.{sub}")
        setattr(tk, sub, m)
        sys.modules[f"tkinter.{sub}"] = m

from musiclib import organizer
from musiclib.ui.library_tools import LibraryTools
from musiclib.ui.main_area import MainArea
from musiclib.ui.side_panel import SidePanel


class TestAuditFixes(unittest.TestCase):
    def test_library_tools_imports_fingerprint_from_parent(self):
        src_dedupe = inspect.getsource(LibraryTools.dedupe_audio)
        src_fp = inspect.getsource(LibraryTools.fingerprint_files)
        self.assertIn("from .. import fingerprint", src_dedupe)
        self.assertIn("from .. import fingerprint", src_fp)

    def test_organizer_handles_asf_unicode_attribute_album(self):
        class FakeASFAttr:
            def __str__(self):
                return "Minha Coletânea"

        fake_file = mock.MagicMock()
        fake_file.tags = {"album": [FakeASFAttr()], "date": ["2004"]}
        fake_file.get.side_effect = lambda k: fake_file.tags.get(k)

        fake_mutagen = types.ModuleType("mutagen")
        fake_mutagen.File = lambda path, easy=True: fake_file
        with mock.patch.dict(sys.modules, {"mutagen": fake_mutagen}):
            album, year = organizer._read_file_album_year(Path("song.wma"))
        self.assertEqual(album, "Minha Coletânea")
        self.assertEqual(year, "2004")

    def test_show_detail_accepts_optional_row_and_updates_preview(self):
        called = []

        class DummyApp(MainArea, SidePanel):
            def __init__(self):
                self.membership = {42: [("Rock", "alex")]}
                self.detail = mock.MagicMock()
                self.lib = mock.MagicMock()
                self.lib.MANUAL = "manual"
                self.lib.conn.execute.side_effect = [
                    mock.MagicMock(fetchone=lambda: {"duration": 185, "play_count": 2, "last_played": 1700000000}),
                    [("Rock",)],
                ]

            def _update_preview(self, row=None):
                called.append(row)

        app = DummyApp()
        row = {"id": 42, "title": "Song", "artist": "Band", "local_path": ""}
        app.show_detail(row)
        self.assertEqual(called, [row])
        app.detail.set.assert_called_once()


if __name__ == "__main__":
    unittest.main()
