import unittest

from musiclib.ui import tree_sort


class _FakeTree:
    def __init__(self):
        self._children = {"": []}
        self._items = {}
        self._headings = {}

    def insert(self, parent, idx, iid, text="", values=(), tags=()):
        self._children.setdefault(parent, []).append(iid)
        self._children.setdefault(iid, [])
        self._items[iid] = {"text": text, "values": list(values), "tags": tuple(tags)}
        if not hasattr(self, "_cols"):
            self._cols = [f"c{i}" for i in range(len(values))]

    def set_cols(self, cols):
        self._cols = list(cols)

    def get_children(self, parent=""):
        return tuple(self._children.get(parent, ()))

    def move(self, iid, parent, idx):
        cur = self._children[parent]
        cur.remove(iid)
        cur.insert(idx, iid)

    def item(self, iid, option=None, **kw):
        if kw:
            self._items[iid].update(kw)
            return
        if option is not None:
            return self._items[iid].get(option)
        return self._items[iid]

    def set(self, iid, col):
        idx = self._cols.index(col)
        return self._items[iid]["values"][idx]

    def heading(self, cid, **kw):
        self._headings.setdefault(cid, {}).update(kw)


class TestTreeSort(unittest.TestCase):
    def test_sort_key_handles_numbers_durations_sizes_and_accents(self):
        vals = ["10", "2", "1"]
        self.assertEqual(sorted(vals, key=lambda v: tree_sort.sort_key(v, numeric=True)), ["1", "2", "10"])

        times = ["1:02:00", "3:45", "12:10"]
        self.assertEqual(sorted(times, key=lambda v: tree_sort.sort_key(v, numeric=True)), ["3:45", "12:10", "1:02:00"])

        sizes = ["1.5 MB", "500 B", "2.0 KB"]
        self.assertEqual(sorted(sizes, key=lambda v: tree_sort.sort_key(v, numeric=True)), ["500 B", "2.0 KB", "1.5 MB"])

        words = ["Zebra", "Água", "Bola"]
        self.assertEqual(sorted(words, key=lambda v: tree_sort.sort_key(v, numeric=False)), ["Água", "Bola", "Zebra"])

    def test_enable_tree_sorting_toggles_ascending_and_descending(self):
        tree = _FakeTree()
        tree.set_cols(["artist", "songs"])
        tree.insert("", "end", "1", values=("Zeppelin", "12"), tags=("even",))
        tree.insert("", "end", "2", values=("AC/DC", "5"), tags=("odd",))
        tree.insert("", "end", "3", values=("Beatles", "20"), tags=("even",))

        click = tree_sort.enable_tree_sorting(
            tree,
            (("artist", "Artist"), ("songs", "Songs")),
            numeric_cols=("songs",),
        )

        # 1st click on songs -> ascending
        click("songs")
        self.assertEqual(tree.get_children(), ("2", "1", "3"))
        self.assertIn("▲", tree._headings["songs"]["text"])
        self.assertEqual(tree.item("2", "tags"), ("even",))
        self.assertEqual(tree.item("1", "tags"), ("odd",))

        # 2nd click on songs -> descending
        click("songs")
        self.assertEqual(tree.get_children(), ("3", "1", "2"))
        self.assertIn("▼", tree._headings["songs"]["text"])

        # Click another column -> starts ascending on that column
        click("artist")
        self.assertEqual(tree.get_children(), ("2", "3", "1"))
        self.assertIn("▲", tree._headings["artist"]["text"])
        self.assertEqual(tree._headings["songs"]["text"], "Songs")


if __name__ == "__main__":
    unittest.main()
