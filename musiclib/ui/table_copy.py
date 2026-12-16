"""Reusable copy-to-clipboard support (Ctrl+C and context menu items) for Treeview & SongTable widgets."""
from __future__ import annotations

try:
    import tkinter as tk
    _TCL_ERR = getattr(tk, 'TclError', Exception)
except ImportError:  # pragma: no cover - headless test environments
    tk = None
    _TCL_ERR = Exception


def column_id_from_ref(columns, col_ref: str | None, displaycolumns=None) -> str | None:
    """Resolve a Tk `identify_column` reference ('#0', '#1', ...) to a column ID or '#0'."""
    if not col_ref:
        return None
    if col_ref == "#0":
        return "#0"
    if col_ref.startswith("#"):
        try:
            idx = int(col_ref[1:]) - 1
        except ValueError:
            return None
        if idx < 0:
            return None
        cols = list(columns or ())
        if displaycolumns and displaycolumns != ("#all",) and displaycolumns != "#all":
            cols = [c for c in displaycolumns if c in cols]
        return cols[idx] if idx < len(cols) else None
    return col_ref if col_ref in (columns or ()) else None


def cell_text(tree, iid: str, col_id: str | None) -> str:
    """Return the stripped string text of a single Treeview/SongTable cell."""
    if not iid or not col_id:
        return ""
    if col_id == "#0":
        return str(tree.item(iid, "text") or "").strip()
    try:
        return str(tree.set(iid, col_id) or "").strip()
    except (_TCL_ERR, KeyError, IndexError):
        return ""


def row_text(tree, iid: str, *, include_tree_col: bool = False) -> str:
    """Return tab-separated text for all columns of `iid`."""
    if not iid:
        return ""
    parts = []
    if include_tree_col:
        parts.append(str(tree.item(iid, "text") or "").strip())
    try:
        vals = tree.set(iid)
        if isinstance(vals, dict):
            cols = list(tree["columns"] or ())
            parts.extend(str(vals.get(c, "") or "").strip() for c in cols)
        else:
            parts.extend(str(v or "").strip() for v in (tree.item(iid, "values") or ()))
    except (_TCL_ERR, KeyError):
        vals = tree.item(iid, "values") or ()
        parts.extend(str(v or "").strip() for v in vals)
    return "\t".join(p for p in parts if p)


def selection_text(tree, *, col_id: str | None = None, include_tree_col: bool = False) -> str:
    """Return clipboard text for the current selection (single clicked cell, or full row(s))."""
    sel = list(tree.selection() or ())
    if not sel:
        focus_iid = tree.focus()
        if focus_iid:
            sel = [focus_iid]
    if not sel:
        return ""
    if len(sel) == 1 and col_id:
        val = cell_text(tree, sel[0], col_id)
        if val:
            return val
    lines = [row_text(tree, iid, include_tree_col=include_tree_col) for iid in sel]
    return "\n".join(line for line in lines if line)


def short_label(text: str, max_len: int = 34) -> str:
    """Shorten text for a compact context-menu label."""
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def copy_to_clipboard(widget, text: str, status_var=None) -> bool:
    """Copy `text` to the system clipboard and optionally update `status_var`."""
    if not text:
        return False
    widget.clipboard_clear()
    widget.clipboard_append(text)
    if status_var is not None:
        preview = short_label(text.replace("\n", " / "), 48)
        status_var.set(f"Copied: {preview}")
    return True


def add_copy_menu_items(
    menu,
    tree,
    event_x: int,
    event_y: int,
    *,
    status_var=None,
    include_tree_col: bool = False,
) -> bool:
    """Append 'Copy <cell>' and 'Copy row(s)' items to `menu`. Returns True if any item was added."""
    iid = tree.identify_row(event_y)
    col_ref = tree.identify_column(event_x)
    try:
        disp = tree["displaycolumns"]
    except (_TCL_ERR, KeyError):
        disp = None
    col_id = column_id_from_ref(tree["columns"], col_ref, disp)

    sel = list(tree.selection() or ())
    if not sel and iid:
        sel = [iid]

    added = False
    target_iid = iid or (sel[0] if sel else "")
    c_val = cell_text(tree, target_iid, col_id) if (target_iid and col_id) else ""
    if c_val:
        menu.add_command(
            label=f"Copy '{short_label(c_val)}'",
            command=lambda t=c_val: copy_to_clipboard(tree, t, status_var),
        )
        added = True

    if sel:
        rows_txt = "\n".join(
            line for line in (row_text(tree, item, include_tree_col=include_tree_col) for item in sel) if line
        )
        if rows_txt and rows_txt != c_val:
            lbl = "Copy row" if len(sel) == 1 else f"Copy {len(sel)} rows"
            menu.add_command(
                label=lbl,
                command=lambda t=rows_txt: copy_to_clipboard(tree, t, status_var),
            )
            added = True
    return added


def enable_table_copy(
    tree,
    *,
    status_var=None,
    menu_factory=None,
    bind_right_click: bool = False,
    include_tree_col: bool = False,
):
    """Enable Ctrl+C (cell or row copy) and optional right-click Copy menu on `tree`."""
    state = {"col_id": None}

    def _remember_col(event):
        try:
            disp = tree["displaycolumns"]
        except (_TCL_ERR, KeyError):
            disp = None
        state["col_id"] = column_id_from_ref(tree["columns"], tree.identify_column(event.x), disp)

    def _on_copy(_event=None):
        txt = selection_text(tree, col_id=state["col_id"], include_tree_col=include_tree_col)
        if txt:
            copy_to_clipboard(tree, txt, status_var)
            return "break"
        return None

    tree.bind("<Button-1>", _remember_col, add="+")
    tree.bind("<Button-3>", _remember_col, add="+")
    tree.bind("<Control-c>", _on_copy, add="+")
    tree.bind("<Control-C>", _on_copy, add="+")

    if bind_right_click and menu_factory is not None:
        def _popup(event):
            iid = tree.identify_row(event.y)
            if not iid:
                return
            if iid not in (tree.selection() or ()):
                try:
                    tree.selection_set(iid)
                except _TCL_ERR:
                    pass
            m = menu_factory()
            if add_copy_menu_items(m, tree, event.x, event.y, status_var=status_var, include_tree_col=include_tree_col):
                m.post(event.x_root, event.y_root)

        tree.bind("<Button-3>", _popup, add="+")
