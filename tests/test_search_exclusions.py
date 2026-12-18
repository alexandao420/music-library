"""Tests for search exclusion terms (-word) and artist-presence directives (-noartist / has:artist / noartist)."""

import sys
import types

from musiclib.normalize import fold, has_words, search_words


def _load_main_area_mixin():
    """Import MainArea cleanly even in headless environments without tkinter."""
    added = {}
    if "tkinter" not in sys.modules:
        tk = types.ModuleType("tkinter")
        ttk = types.ModuleType("tkinter.ttk")
        mb = types.ModuleType("tkinter.messagebox")
        fd = types.ModuleType("tkinter.filedialog")
        sd = types.ModuleType("tkinter.simpledialog")
        tk.ttk = ttk
        tk.messagebox = mb
        tk.filedialog = fd
        tk.simpledialog = sd
        for name, mod in [
            ("tkinter", tk),
            ("tkinter.ttk", ttk),
            ("tkinter.messagebox", mb),
            ("tkinter.filedialog", fd),
            ("tkinter.simpledialog", sd),
        ]:
            sys.modules[name] = mod
            added[name] = mod
    try:
        from musiclib.ui.main_area import MainArea

        return MainArea
    finally:
        for name in added:
            sys.modules.pop(name, None)


def test_has_words_supports_exclusions_and_keeps_standalone_dash():
    sample = fold("Legião Urbana - Tempo Perdido (Live)")
    assert has_words(sample, search_words("legiao tempo"))
    assert not has_words(sample, search_words("legiao -live"))
    assert has_words(sample, search_words("legiao -remix"))
    assert not has_words(sample, search_words("-tempo"))
    assert has_words(sample, search_words("-karaoke"))
    # Standalone "-" stays a literal substring match, not an exclusion
    assert has_words(sample, search_words("legiao - perdido"))
    assert not has_words(fold("Legiao Urbana Tempo Perdido"), search_words("legiao - perdido"))


def test_main_area_search_filter_artist_directives():
    MainArea = _load_main_area_mixin()

    class _Var:
        def __init__(self, value=""):
            self._v = value

        def get(self):
            return self._v

    class _Dummy(MainArea):
        def __init__(self, query):
            self.search = _Var(query)
            self._hay = {}
            self._pl_fold = {}
            self.membership = {}

    rows = [
        {"id": 1, "artist": "", "title": "& Peter Tosh This Train"},
        {"id": 2, "artist": "   ", "title": "A Letra A"},
        {"id": 3, "artist": "Led Zeppelin", "title": "Kashmir"},
        {"id": 4, "artist": "Led Zeppelin", "title": "Kashmir [Alt 2]"},
        {"id": 5, "artist": "Legião Urbana", "title": "Tempo Perdido (Live)"},
    ]

    assert [r["id"] for r in _Dummy("")._search_filter(rows)] == [1, 2, 3, 4, 5]
    assert [r["id"] for r in _Dummy("-noartist")._search_filter(rows)] == [3, 4, 5]
    assert [r["id"] for r in _Dummy("has:artist")._search_filter(rows)] == [3, 4, 5]
    assert [r["id"] for r in _Dummy("noartist")._search_filter(rows)] == [1, 2]
    assert [r["id"] for r in _Dummy("missing:artist")._search_filter(rows)] == [1, 2]
    assert [r["id"] for r in _Dummy("-noartist -[alt")._search_filter(rows)] == [3, 5]
    assert [r["id"] for r in _Dummy("led -alt")._search_filter(rows)] == [3]
    assert [r["id"] for r in _Dummy("-noartist noartist")._search_filter(rows)] == []
