import importlib.util
import sys
import types
import unittest

if "tkinter" not in sys.modules and importlib.util.find_spec("tkinter") is None:
    tk_stub = types.ModuleType("tkinter")
    tk_stub.TclError = Exception
    tk_stub.StringVar = lambda *a, **kw: None
    tk_stub.BooleanVar = lambda *a, **kw: None
    ttk_stub = types.ModuleType("tkinter.ttk")
    fd_stub = types.ModuleType("tkinter.filedialog")
    mb_stub = types.ModuleType("tkinter.messagebox")
    tk_stub.ttk = ttk_stub
    tk_stub.filedialog = fd_stub
    tk_stub.messagebox = mb_stub
    sys.modules["tkinter"] = tk_stub
    sys.modules["tkinter.ttk"] = ttk_stub
    sys.modules["tkinter.filedialog"] = fd_stub
    sys.modules["tkinter.messagebox"] = mb_stub

if "rapidfuzz" not in sys.modules and importlib.util.find_spec("rapidfuzz") is None:
    rf_stub = types.ModuleType("rapidfuzz")
    fuzz_stub = types.ModuleType("rapidfuzz.fuzz")
    fuzz_stub.token_set_ratio = lambda a, b, **kw: 0
    fuzz_stub.token_sort_ratio = lambda a, b, **kw: 0
    fuzz_stub.ratio = lambda a, b, **kw: 0
    rf_stub.fuzz = fuzz_stub
    sys.modules["rapidfuzz"] = rf_stub
    sys.modules["rapidfuzz.fuzz"] = fuzz_stub

from musiclib.ui.autofill_dialog import filter_autofill_rows


class TestAutofillFilter(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"id": 1, "artist": "Pitty", "title": "Máscara", "album": "Admirável Chip Novo", "year": "2003", "genre": "Rock", "local_path": "/m/1.mp3"},
            {"id": 2, "artist": "Ney Matogrosso", "title": "Máscara", "album": "", "year": "", "genre": "", "local_path": "/m/2.mp3"},
            {"id": 3, "artist": "Emicida", "title": "Teto De Vidro", "album": "Reativado", "year": "2023", "genre": "", "local_path": "/m/3.mp3"},
            {"id": 4, "artist": "Missing", "title": "Remote Only", "album": "", "year": "", "genre": "", "local_path": None},
        ]

    def test_excludes_non_local(self):
        res = filter_autofill_rows(self.rows, skip_checked=False)
        self.assertEqual([r["id"] for r in res], [1, 2, 3])

    def test_only_missing_metadata(self):
        res = filter_autofill_rows(self.rows, only_missing_meta=True, skip_checked=False)
        self.assertEqual([r["id"] for r in res], [2, 3])

    def test_skip_checked_ids(self):
        res = filter_autofill_rows(self.rows, skip_checked=True, checked_ids={1, 2})
        self.assertEqual([r["id"] for r in res], [3])

    def test_text_query_matches_artist_title_album(self):
        res = filter_autofill_rows(self.rows, query="emicida", skip_checked=False)
        self.assertEqual([r["id"] for r in res], [3])
        res2 = filter_autofill_rows(self.rows, query="admirável", skip_checked=False)
        self.assertEqual([r["id"] for r in res2], [1])


if __name__ == "__main__":
    unittest.main()
