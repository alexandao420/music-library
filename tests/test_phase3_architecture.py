"""Phase 3 tests: FTS5 search, service layer (library_audit, app_state), and silent-except guard."""
from __future__ import annotations

from pathlib import Path
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

try:
    import rapidfuzz  # noqa: F401
except ImportError:
    _rf = types.ModuleType("rapidfuzz")
    _rf.fuzz = types.SimpleNamespace(
        token_set_ratio=lambda a, b: 100 if a == b else 0,
        token_sort_ratio=lambda a, b: 100 if a == b else 0,
    )
    sys.modules.setdefault("rapidfuzz", _rf)

from musiclib import db
from musiclib.services import AppState, EventBus, library_audit


class TestFts5Search(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "fts.db"
        self.lib = db.Library(self.db_path)

    def tearDown(self):
        self.lib.close()
        self._tmp.cleanup()

    def test_fts_search_diacritics_triggers_and_pagination(self):
        self.assertTrue(self.lib.fts_available)
        with self.lib.tx():
            t1 = self.lib.upsert_track("Chico Buarque", "Construção")
            t2 = self.lib.upsert_track("Novos Baianos", "Preta Pretinha")
            t3 = self.lib.upsert_track("Chico Science", "Maracatu Atômico")
            self.lib.conn.execute("UPDATE tracks SET album='Construção', genre='MPB' WHERE id=?", (t1,))
            self.lib.conn.execute("UPDATE tracks SET album='Acabou Chorare', genre='MPB' WHERE id=?", (t2,))
            self.lib.conn.execute("UPDATE tracks SET album='Da Lama ao Caos', genre='Manguebeat' WHERE id=?", (t3,))

        # Diacritic-insensitive search via FTS5 unicode61 remove_diacritics 2
        res = self.lib.search_tracks_fts("construcao")
        self.assertEqual([r["id"] for r in res], [t1])

        # Genre / album search + pagination
        mpb_all = self.lib.search_tracks_fts("MPB")
        self.assertEqual(len(mpb_all), 2)
        mpb_page = self.lib.search_tracks_fts("MPB", limit=1, offset=1)
        self.assertEqual(len(mpb_page), 1)

        # Trigger sync on UPDATE
        self.lib.update_track_metadata(t3, artist="Chico Science", title="A Cidade")
        self.assertEqual([r["id"] for r in self.lib.search_tracks_fts("Cidade")], [t3])
        self.assertEqual(self.lib.search_tracks_fts("Maracatu"), [])

        # Trigger sync on DELETE
        with self.lib.tx():
            self.lib.conn.execute("DELETE FROM tracks WHERE id=?", (t1,))
        self.assertEqual(self.lib.search_tracks_fts("construcao"), [])

        # Rebuild index works cleanly
        self.assertTrue(self.lib.rebuild_fts_index())

    def test_search_fallback_without_fts5(self):
        with self.lib.tx():
            t1 = self.lib.upsert_track("Dire Straits", "Telegraph Road")
        self.lib.fts_available = False
        res = self.lib.search_tracks_fts("Telegraph")
        self.assertEqual([r["id"] for r in res], [t1])


class TestServicesLayer(unittest.TestCase):
    def test_format_file_size(self):
        self.assertEqual(library_audit.format_file_size(0), "0 B")
        self.assertEqual(library_audit.format_file_size(512), "512 B")
        self.assertEqual(library_audit.format_file_size(2048), "2.0 KB")
        self.assertEqual(library_audit.format_file_size(3 * 1024 * 1024), "3.0 MB")

    def test_trash_invalid_tracks_updates_db_and_respects_leftovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "lib.db"
            lib = db.Library(db_path)
            try:
                with lib.tx():
                    t1 = lib.upsert_track("A", "Bad1", local_path=str(Path(tmp) / "bad1.mp3"))
                    t2 = lib.upsert_track("B", "Bad2", local_path=str(Path(tmp) / "bad2.mp3"))
                chosen = [
                    {"track_id": t1, "local_path": str(Path(tmp) / "bad1.mp3")},
                    {"track_id": t2, "local_path": str(Path(tmp) / "bad2.mp3")},
                ]
                released = []
                with mock.patch.object(library_audit.backup, "backup_database") as mock_bk, \
                     mock.patch.object(library_audit.files, "trash", return_value=[chosen[1]["local_path"]]):
                    res = library_audit.trash_invalid_tracks(
                        lib,
                        str(db_path),
                        chosen,
                        remove_from_library=True,
                        release_paths_fn=lambda ps: released.extend(ps),
                    )
                mock_bk.assert_called_once()
                self.assertEqual(len(released), 2)
                self.assertEqual([it["track_id"] for it in res.gone_items], [t1])
                self.assertEqual(res.left_paths, {chosen[1]["local_path"]})
                # t1 removed from DB, t2 kept because it failed to trash
                self.assertIsNone(lib.conn.execute("SELECT id FROM tracks WHERE id=?", (t1,)).fetchone())
                self.assertIsNotNone(lib.conn.execute("SELECT id FROM tracks WHERE id=?", (t2,)).fetchone())
            finally:
                lib.close()

    def test_app_state_and_event_bus(self):
        st = AppState(theme_name="light", font_size=12)
        self.assertEqual(st.theme_name, "light")
        self.assertFalse(st.busy)

        bus = EventBus()
        seen = []
        unsub = bus.subscribe("library.changed", lambda count: seen.append(count))
        bus.subscribe("library.changed", lambda _c: (_ for _ in ()).throw(RuntimeError("boom")))
        called = bus.emit("library.changed", 42)
        self.assertEqual(seen, [42])
        self.assertEqual(called, 1)  # failing listener isolated, healthy listener ran

        unsub()
        bus.emit("library.changed", 99)
        self.assertEqual(seen, [42])


class TestNoSilentExceptInCriticalModules(unittest.TestCase):
    def test_hardened_modules_have_no_silent_except_pass(self):
        root = Path(__file__).resolve().parent.parent / "musiclib"
        pat = re.compile(r"except\s+Exception(?:\s+as\s+\w+)?\s*:\s*\n\s*pass\b")
        hardened = (
            "player.py",
            "download.py",
            "tag_fixer.py",
            "tag_lookup.py",
            "tray.py",
            "visualizer.py",
            "presence.py",
            "hotkeys.py",
            "cli.py",
        )
        for name in hardened:
            text = (root / name).read_text(encoding="utf-8")
            self.assertIsNone(pat.search(text), f"Silent except Exception: pass found in musiclib/{name}")


if __name__ == "__main__":
    unittest.main()
