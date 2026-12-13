"""Reusable column-header click sorting (ascending / descending) for ttk.Treeview tables."""
from __future__ import annotations

import re

from ..normalize import fold

_NUM_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(B|KB|MB|GB)?\s*$", re.IGNORECASE)
_TIME_RE = re.compile(r"^\s*(\d+):(\d{2})(?::(\d{2}))?\s*$")
_SIZE_MULT = {"": 1.0, "B": 1.0, "KB": 1024.0, "MB": 1024.0 ** 2, "GB": 1024.0 ** 3}


def sort_key(value, *, numeric: bool = False):
    """Return a comparable (type_rank, val) tuple so empty/mixed cells sort cleanly."""
    text = str(value or "").strip()
    if not text:
        return (1, 0.0 if numeric else "")

    if numeric:
        tm = _TIME_RE.match(text)
        if tm:
            a, b, c = tm.groups()
            if c is not None:
                secs = int(a) * 3600 + int(b) * 60 + int(c)
            else:
                secs = int(a) * 60 + int(b)
            return (0, float(secs))

        nm = _NUM_RE.match(text)
        if nm:
            num, unit = nm.groups()
            mult = _SIZE_MULT.get((unit or "").upper(), 1.0)
            return (0, float(num) * mult)

        # Fallback for numeric columns with non-numeric text (e.g. "—" or "?")
        return (1, fold(text))

    return (0, fold(text))


def _cell_value(tree, iid: str, col: str) -> str:
    if col == "#0":
        return str(tree.item(iid, "text") or "")
    return str(tree.set(iid, col) or "")


def sort_treeview(tree, col: str, *, reverse: bool = False, numeric: bool = False, sort_children: bool = False):
    """Sort top-level rows (and optionally child rows) of a ttk.Treeview in place."""
    def _sort_parent(parent: str):
        children = list(tree.get_children(parent))
        if not children:
            return
        children.sort(key=lambda iid: sort_key(_cell_value(tree, iid, col), numeric=numeric), reverse=reverse)
        for idx, iid in enumerate(children):
            tree.move(iid, parent, idx)
            tags = list(tree.item(iid, "tags") or ())
            if "even" in tags or "odd" in tags:
                new_tags = [t for t in tags if t not in ("even", "odd")]
                new_tags.append("even" if idx % 2 == 0 else "odd")
                tree.item(iid, tags=tuple(new_tags))
            if sort_children:
                _sort_parent(iid)

    _sort_parent("")


def enable_tree_sorting(tree, headings, *, numeric_cols=(), sort_children: bool = False):
    """Bind column headings on `tree` to toggle ascending (▲) and descending (▼) sorting."""
    num_set = set(numeric_cols)
    state = {"col": None, "rev": False}

    def _on_click(col_id: str):
        rev = (not state["rev"]) if state["col"] == col_id else False
        state["col"] = col_id
        state["rev"] = rev
        sort_treeview(tree, col_id, reverse=rev, numeric=(col_id in num_set), sort_children=sort_children)
        for cid, label in headings:
            arrow = ("  ▼" if rev else "  ▲") if cid == col_id else ""
            tree.heading(cid, text=f"{label}{arrow}")

    for cid, label in headings:
        tree.heading(cid, text=label, command=lambda c=cid: _on_click(c))

    return _on_click
