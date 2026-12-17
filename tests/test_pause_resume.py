def test_fix_tags_resume_cursor_uses_list_position():
    added = {}
    if "tkinter" not in sys.modules:
        tk = types.ModuleType("tkinter")
        for sub in ("ttk", "messagebox", "filedialog", "simpledialog"):
            m = types.ModuleType(f"tkinter.{sub}")
            setattr(tk, sub, m)
            sys.modules[f"tkinter.{sub}"] = m
            added[f"tkinter.{sub}"] = m
        sys.modules["tkinter"] = tk
        added["tkinter"] = tk
    if "rapidfuzz" not in sys.modules:
        try:
            import rapidfuzz  # noqa: F401
        except ImportError:
            rf = types.ModuleType("rapidfuzz")
            fuzz = types.ModuleType("rapidfuzz.fuzz")
            fuzz.ratio = lambda a, b: 0
            fuzz.token_sort_ratio = lambda a, b: 0
            rf.fuzz = fuzz
            sys.modules["rapidfuzz"] = rf
            sys.modules["rapidfuzz.fuzz"] = fuzz
            added["rapidfuzz"] = rf
            added["rapidfuzz.fuzz"] = fuzz

    try:
        from musiclib.ui import fix_tags_dialog as ftd

        class _Store:
            def __init__(self):
                self.data = {}

            def get_setting(self, k, d=""):
                return self.data.get(k, d)

            def set_setting(self, k, v):
                if v is None:
                    self.data.pop(k, None)
                else:
                    self.data[k] = v

        dlg = object.__new__(ftd.FixTagsDialog)
        dlg.win = None
        dlg.app = types.SimpleNamespace(lib=_Store())
        # Intentionally unsorted by ID (alphabetical order simulation)
        rows = [{"id": 50}, {"id": 10}, {"id": 99}, {"id": 3}]
        dlg.app.lib.set_setting(dlg._resume_key("Unmatched only"), "10")

        with mock.patch.object(ftd.messagebox, "askyesnocancel", return_value=True, create=True):
            res = dlg._apply_resume_cursor(rows, "Unmatched only", "Test")
        assert [r["id"] for r in res] == [99, 3]
    finally:
        for k in added:
            sys.modules.pop(k, None)


