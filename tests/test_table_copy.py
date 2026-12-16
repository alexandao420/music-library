import unittest

from musiclib.ui import table_copy


class _FakeMenu:
    def __init__(self):
        self.items = []

    def add_command(self, **kw):
        self.items.append(("command", kw))


class _FakeTree:
    def __init__(self, columns, rows, *, selection=(), focus="", displaycolumns="#all", row_map=None, col_map=None):
        self._columns = tuple(columns)
        self._rows = rows  # iid -> {"text": str, "values": dict[col, str]}
        self._selection = tuple(selection)
        self._focus = focus
        self._displaycolumns = displaycolumns
        self._row_map = row_map or {}
        self._col_map = col_map or {}
        self.copied = []

    def __getitem__(self, key):
        if key == "columns":
            return self._columns
        if key == "displaycolumns":
            return self._displaycolumns
        raise KeyError(key)

    def item(self, iid, option=None):
        entry = self._rows[iid]
        if option == "text":
            return entry.get("text", "")
        if option == "values":
            return tuple(entry["values"].get(c, "") for c in self._columns)
        return entry

    def set(self, iid, col=None):
        vals = self._rows[iid]["values"]
        if col is None:
            return dict(vals)
        return vals.get(col, "")

    def selection(self):
        return self._selection

    def focus(self):
        return self._focus

    def identify_row(self, y):
        return self._row_map.get(y, "")

    def identify_column(self, x):
        return self._col_map.get(x, "")

    def clipboard_clear(self):
        self.copied.clear()

    def clipboard_append(self, text):
        self.copied.append(text)


class TestTableCopy(unittest.TestCase):
    def test_column_id_from_ref_handles_tree_and_displaycolumns(self):
        cols = ("artist", "title", "album")
        self.assertEqual(table_copy.column_id_from_ref(cols, "#0"), "#0")
        self.assertEqual(table_copy.column_id_from_ref(cols, "#1"), "artist")
        self.assertEqual(table_copy.column_id_from_ref(cols, "#3"), "album")
        self.assertEqual(table_copy.column_id_from_ref(cols, "#2", displaycolumns=("album", "title")), "title")
        self.assertIsNone(table_copy.column_id_from_ref(cols, "#9"))

    def test_selection_text_single_cell_vs_multi_row(self):
        rows = {
            "1": {"text": "Green Day", "values": {"artist": "Green Day", "title": "Basket Case", "album": "Dookie"}},
            "2": {"text": "Nirvana", "values": {"artist": "Nirvana", "title": "Lithium", "album": "Nevermind"}},
        }
        tree_single = _FakeTree(("artist", "title", "album"), rows, selection=("1",))
        self.assertEqual(table_copy.selection_text(tree_single, col_id="artist"), "Green Day")
        self.assertEqual(table_copy.selection_text(tree_single), "Green Day\tBasket Case\tDookie")

        tree_multi = _FakeTree(("artist", "title", "album"), rows, selection=("1", "2"))
        self.assertEqual(
            table_copy.selection_text(tree_multi, col_id="artist"),
            "Green Day\tBasket Case\tDookie\nNirvana\tLithium\tNevermind",
        )

    def test_add_copy_menu_items_adds_cell_and_row_commands(self):
        rows = {
            "1": {"text": "Green Day", "values": {"artist": "Green Day", "title": "Welcome to Paradise"}},
        }
        tree = _FakeTree(
            ("artist", "title"),
            rows,
            selection=("1",),
            row_map={10: "1"},
            col_map={50: "#2"},
        )
        menu = _FakeMenu()
        added = table_copy.add_copy_menu_items(menu, tree, 50, 10)
        self.assertTrue(added)
        labels = [kw["label"] for _, kw in menu.items]
        self.assertEqual(labels, ["Copy 'Welcome to Paradise'", "Copy row"])
        menu.items[0][1]["command"]()
        self.assertEqual(tree.copied, ["Welcome to Paradise"])


if __name__ == "__main__":
    unittest.main()
