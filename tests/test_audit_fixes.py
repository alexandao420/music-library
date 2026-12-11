import inspect
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

if "rapidfuzz" not in sys.modules:
    rf = types.ModuleType("rapidfuzz")
    rf.fuzz = types.SimpleNamespace(token_sort_ratio=lambda a, b: 0)
    sys.modules["rapidfuzz"] = rf

tk = sys.modules.get("tkinter")
if tk is None:
    tk = types.ModuleType("tkinter")
    sys.modules["tkinter"] = tk
for sub in ("ttk", "messagebox", "filedialog", "simpledialog"):
    if not hasattr(tk, sub):
        m = types.ModuleType(f"tkinter.{sub}")
        setattr(tk, sub, m)
        sys.modules[f"tkinter.{sub}"] = m

from musiclib import organizer
from musiclib.ui.library_tools import LibraryTools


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
