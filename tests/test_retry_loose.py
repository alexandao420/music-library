import importlib.util
import sys
import types
import unittest
from unittest import mock

# Provide minimal stubs when running headless without Tcl/Tk or rapidfuzz.
if "tkinter" not in sys.modules and importlib.util.find_spec("tkinter") is None:
    tk_stub = types.ModuleType("tkinter")
    tk_stub.TclError = Exception
    tk_stub.StringVar = lambda *a, **kw: None
    ttk_stub = types.ModuleType("tkinter.ttk")
    fd_stub = types.ModuleType("tkinter.filedialog")
    mb_stub = types.ModuleType("tkinter.messagebox")
    mb_stub.askyesno = lambda *a, **kw: True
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

from musiclib.ui.downloads import Downloads


class _DummyJob:
    cancel = None

    def __call__(self, *args, **kwargs):
        pass

    def count(self, *args, **kwargs):
        pass


class _DummyApp(Downloads):
    def __init__(self, rows, choose_alt=False):
        self.lib = mock.Mock()
        self.failed_log = "failed_downloads.json"
        self.membership = {}
        self._rows = rows
        self._choose_alt = choose_alt
        self._last_chooser_alt = False
        self.bg_calls = []
        self.confirm_kwargs = None
        self.chooser_kwargs = None

    def _smart_name(self):
        return None

    def _playlist_arg(self):
        return None

    def _ask_dest(self):
        return "/tmp/dest"

    def choose_tracks(self, rows, preselect=(), **kw):
        self.chooser_kwargs = kw
        self._last_chooser_alt = self._choose_alt
        return list(rows)

    def _confirm_download(self, n, dest, folders=0, loose=False):
        self.confirm_kwargs = dict(n=n, dest=dest, folders=folders, loose=loose)
        return True

    def run_bg(self, title, fn, cancellable=False):
        self.bg_calls.append((title, fn, cancellable))


class TestRetryLooseUI(unittest.TestCase):
    def setUp(self):
        self.rows = [{"id": 1, "artist": "blink-182", "title": "Fuck A Dog"}]
        self.todo = [(self.rows[0], {"error": "no convincing YouTube match"})]

    def test_retry_failed_passes_alt_label_and_strict_true_by_default(self):
        app = _DummyApp(self.rows, choose_alt=False)
        with mock.patch("musiclib.ui.downloads.dl.failed_rows", return_value=(self.todo, [])), \
             mock.patch("musiclib.ui.downloads.dl.failure_reason", return_value="no YouTube video matched well enough"), \
             mock.patch("musiclib.ui.downloads.dl.retry_failed", return_value=(1, [], 0)) as m_retry:
            app.retry_failed()
            self.assertEqual(app.chooser_kwargs.get("alt_label"), "Download (loose)")
            self.assertFalse(app.confirm_kwargs["loose"])
            title, fn, cancellable = app.bg_calls[0]
            self.assertEqual(title, "Retrying downloads")
            self.assertTrue(cancellable)
            fn(app.lib, _DummyJob())
            self.assertTrue(m_retry.call_args.kwargs["strict_match"])

    def test_retry_failed_uses_strict_false_when_retry_loose_chosen(self):
        app = _DummyApp(self.rows, choose_alt=True)
        with mock.patch("musiclib.ui.downloads.dl.failed_rows", return_value=(self.todo, [])), \
             mock.patch("musiclib.ui.downloads.dl.failure_reason", return_value="no YouTube video matched well enough"), \
             mock.patch("musiclib.ui.downloads.dl.retry_failed", return_value=(1, [], 0)) as m_retry:
            app.retry_failed()
            self.assertTrue(app.confirm_kwargs["loose"])
            title, fn, cancellable = app.bg_calls[0]
            self.assertEqual(title, "Retrying downloads (loose)")
            self.assertTrue(cancellable)
            fn(app.lib, _DummyJob())
            self.assertFalse(m_retry.call_args.kwargs["strict_match"])

    def test_confirm_download_mentions_loose_mode(self):
        app = _DummyApp(self.rows)
        with mock.patch("musiclib.ui.downloads.messagebox.askyesno", return_value=True) as m_ask:
            Downloads._confirm_download(app, 2, "/tmp/dest", loose=True)
            msg = m_ask.call_args.args[1]
            self.assertIn("Loose match is enabled", msg)


if __name__ == "__main__":
    unittest.main()
