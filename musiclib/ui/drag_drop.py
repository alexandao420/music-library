"""Drag and drop with plain mouse events and a floating label (no extra package): songs onto playlists and the queue,
and reordering a playlist or the queue."""
import tkinter as tk

from .common import _fmt


class DragDrop:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _init_drag(self):
        self._press = None        # (row id, x_root, y_root) of the mouse-down on the song list
        self._press_keep = None   # row id when the press must keep a multi-selection alive
        self._qpress = None       # index of the queue entry under the mouse-down
        self._drag = None         # {"rows": [...], "src": "tree"|"queue", "index": int} while dragging
        self._ghost = None
        self._ghost_label = None
        self._drop_line = tk.Frame(self.tree, height=2, bg=self.p["accent"])
        self._queue_line = tk.Frame(self.queue_list, height=2, bg=self.p["accent"])
        self.tree.bind("<ButtonPress-1>", self._tree_press)
        self.tree.bind("<B1-Motion>", self._tree_motion)
        self.tree.bind("<ButtonRelease-1>", self._tree_release)
        self.tree.bind("<Alt-Up>", lambda e: self._nudge(-1))
        self.tree.bind("<Alt-Down>", lambda e: self._nudge(1))
        self.queue_list.bind("<ButtonPress-1>", self._queue_press, add="+")
        self.queue_list.bind("<B1-Motion>", self._queue_motion)
        self.queue_list.bind("<ButtonRelease-1>", self._queue_release, add="+")
        self.bind_all("<Escape>", lambda e: self._drag_end() if self._drag else None, add="+")

    def _reorder_state(self):
        """(allowed, why not). Rows can be dragged into a new order in a playlist you made, sorted by #,
        with nothing filtered out (otherwise the places between rows would be ambiguous)."""
        pl = self._playlist_arg()
        if not pl or not self.lib.is_manual(pl):
            return False, "Only playlists you made can be reordered"
        if self._sort != ("order", False):
            return False, "Sort by # to reorder"
        if (self.show.get() != "all" or self.search.get().strip() or self.owner.get() != "(all)"
                or len(self.tree.get_children()) != len(self._rank)):
            return False, "Clear the filters to reorder"
        return True, ""

    def _tree_press(self, e):
        self._press = self._press_keep = None
        iid = self.tree.identify_row(e.y)
        if not iid or self.tree.identify_region(e.x, e.y) not in ("cell", "tree"):
            return None
        self._press = (iid, e.x_root, e.y_root)
        sel = self.tree.selection()
        if not (e.state & 0x0005) and iid in sel and len(sel) > 1:
            self._press_keep = iid
            return "break"  # a plain click would collapse the selection; keep it in case this becomes a drag
        return None

    def _tree_motion(self, e):
        if self._press is None:
            return None
        iid, x0, y0 = self._press
        if self._drag is None:
            if abs(e.x_root - x0) + abs(e.y_root - y0) < 8:
                return "break"
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            rows = self._selected_rows()
            if not rows:
                return "break"
            self._drag = {"rows": rows, "src": "tree"}
        self._drag_move(e.x_root, e.y_root)
        return "break"

    def _tree_release(self, e):
        keep, self._press_keep = self._press_keep, None
        self._press = None
        if self._drag is not None and self._drag["src"] == "tree":
            rows = self._drag["rows"]
            target = self._drop_target(e.x_root, e.y_root)
            self._drag_end()
            self._drop(rows, target)
            return "break"
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)  # it was a plain click on one of several selected rows
            self.tree.focus(keep)
            return "break"
        return None

    def _queue_press(self, e):
        i = self.queue_list.nearest(e.y)
        box = self.queue_list.bbox(i) if i >= 0 and self.queue_list.size() else None
        self._qpress = (i, e.y_root) if box and box[1] <= e.y <= box[1] + box[3] else None

    def _queue_motion(self, e):
        if self._qpress is not None:
            i, y0 = self._qpress
            if self._drag is None and abs(e.y_root - y0) >= 6 and i < len(self.player.up_next):
                self._drag = {"rows": [self.player.up_next[i]], "src": "queue", "index": i}
            if self._drag is not None:
                self._drag_move(e.x_root, e.y_root)
        return "break"  # also stops the list from extending its selection while the mouse moves

    def _queue_release(self, e):
        drag, self._qpress = self._drag, None
        if drag is None or drag["src"] != "queue":
            return
        target = self._drop_target(e.x_root, e.y_root)
        self._drag_end()
        if target and target[0] == "queue":
            new = self.player.move_up_next_to(drag["index"], target[1])
            self.queue_list.selection_clear(0, "end")
            self.queue_list.selection_set(new)
        else:
            self._drop(drag["rows"], target)

    def _over(self, widget, x_root, y_root):
        """Pointer position relative to `widget`, or None when the pointer is not over it."""
        if not widget.winfo_viewable():  # on a tab that is not showing
            return None
        x, y = x_root - widget.winfo_rootx(), y_root - widget.winfo_rooty()
        return (x, y) if 0 <= x < widget.winfo_width() and 0 <= y < widget.winfo_height() else None

    def _drop_target(self, x_root, y_root):
        """What a drop here would do: ("queue", index), ("playlist", name), ("reorder", before_id|None),
        ("noreorder", why) or None."""
        pos = self._over(self.queue_list, x_root, y_root)
        if pos is not None:
            n = self.queue_list.size()
            i = self.queue_list.nearest(pos[1]) if n else 0
            box = self.queue_list.bbox(i) if n else None
            if box and pos[1] > box[1] + box[3]:
                i = n
            elif box and pos[1] > box[1] + box[3] / 2:
                i += 1
            return ("queue", i)
        pos = self._over(self.pl_list, x_root, y_root)
        if pos is not None and self.pl_list.size():
            i = self.pl_list.nearest(pos[1])
            box = self.pl_list.bbox(i)
            if box and box[1] <= pos[1] <= box[1] + box[3]:
                return ("playlist", self._pl_names[i]) if self._pl_names[i] in self._pl_manual else None
            return None
        pos = self._over(self.tree, x_root, y_root)
        if pos is not None and self._drag and self._drag["src"] == "tree":
            ok, why = self._reorder_state()
            if not ok:
                return ("noreorder", why)
            row = self.tree.identify_row(pos[1])
            if not row:
                return ("reorder", None)
            x, y, w, h = self.tree.bbox(row)
            if pos[1] > y + h / 2:
                nxt = self.tree.next(row)
                return ("reorder", int(nxt) if nxt else None)
            return ("reorder", int(row))
        return None

    def _drag_move(self, x_root, y_root):
        rows = self._drag["rows"]
        target = self._drop_target(x_root, y_root)
        n = len(rows)
        what = f"{n} songs" if n != 1 else _fmt(rows[0])
        hint = ""
        if target:
            kind = target[0]
            hint = {"queue": "  →  add to queue", "reorder": "  →  move here",
                    "playlist": f"  →  add to '{target[1]}'" if kind == "playlist" else "",
                    "noreorder": f"  ({target[1]})"}[kind]
        self._ghost_show(what + hint, x_root, y_root)
        self._drop_marks(target)
        if self._over(self.tree, x_root, y_root) is not None and self._drag["src"] == "tree":  # scroll near the edges
            y = y_root - self.tree.winfo_rooty()
            if y < 24:
                self.tree.yview_scroll(-1, "units")
            elif y > self.tree.winfo_height() - 24:
                self.tree.yview_scroll(1, "units")

    def _drop_marks(self, target):
        """The insertion line in the song list / queue, and the highlighted playlist."""
        self._drop_line.place_forget()
        self._queue_line.place_forget()
        for i in range(self.pl_list.size()):
            self.pl_list.itemconfigure(i, background=self.p["field"], foreground=self.p["fg"])
        if not target:
            return
        kind, arg = target
        if kind == "reorder":
            kids = self.tree.get_children()
            if arg is None:
                box = self.tree.bbox(kids[-1]) if kids else None
                y = box[1] + box[3] if box else 0
            else:
                box = self.tree.bbox(str(arg))
                y = box[1] if box else 0
            self._drop_line.place(x=0, y=y, relwidth=1)
            self._drop_line.lift()
        elif kind == "queue":
            n = self.queue_list.size()
            box = self.queue_list.bbox(min(arg, n - 1)) if n else None
            y = (box[1] + (box[3] if arg >= n else 0)) if box else 0
            self._queue_line.place(x=0, y=y, relwidth=1)
            self._queue_line.lift()
        elif kind == "playlist":
            i = self._pl_names.index(arg)
            self.pl_list.itemconfigure(i, background=self.p["accent"], foreground=self.p["accent_fg"])

    def _ghost_show(self, text, x_root, y_root):
        if self._ghost is None:
            g = tk.Toplevel(self)
            g.overrideredirect(True)
            try:
                g.attributes("-topmost", True)
                g.attributes("-alpha", 0.92)
            except tk.TclError:
                pass
            self._ghost_label = tk.Label(g, bg=self.p["accent"], fg=self.p["accent_fg"], padx=10, pady=4)
            self._ghost_label.pack()
            self._ghost = g
        self._ghost_label.configure(text=text)
        self._ghost.geometry(f"+{x_root + 16}+{y_root + 12}")

    def _drag_end(self):
        self._drag = None
        if self._ghost is not None:
            self._ghost.destroy()
            self._ghost = self._ghost_label = None
        self._drop_marks(None)

    def _drop(self, rows, target):
        if not target:
            return
        kind, arg = target
        if kind == "queue":
            self._queue_add(rows, "last", at=arg)
        elif kind == "playlist":
            self.add_to_playlist(arg, rows)
        elif kind == "reorder":
            self._move_rows([r["id"] for r in rows], arg)
        elif kind == "noreorder":
            self.status.set(arg + " (playlist you made, sorted by #, nothing filtered)")

    def _move_rows(self, ids, before_id):
        pl = self._playlist_arg()
        ok, why = self._reorder_state()
        if not ok:
            return self.status.set(why)
        top = self.tree.yview()[0]
        if self.lib.move_in_playlist(pl, ids, before_id):
            self.refresh()
            self.tree.yview_moveto(top)
            self.status.set(f"Moved {len(ids)} song(s) in '{pl}'")

    def _nudge(self, delta):
        """Alt+Up / Alt+Down: move the selected songs one place."""
        ok, why = self._reorder_state()
        if not ok:
            self.status.set(why)
            return "break"
        kids = list(self.tree.get_children())
        chosen = set(self.tree.selection())
        idx = [i for i, k in enumerate(kids) if k in chosen]
        if not idx:
            return "break"
        if delta < 0:
            if idx[0] == 0:
                return "break"
            before = kids[idx[0] - 1]
        else:
            if idx[-1] >= len(kids) - 1:
                return "break"
            before = kids[idx[-1] + 2] if idx[-1] + 2 < len(kids) else None
        self._move_rows([int(kids[i]) for i in idx], int(before) if before else None)
        return "break"

    def move_selected(self, where):
        """Context menu: "top" or "bottom"."""
        kids = list(self.tree.get_children())
        if kids:
            self._move_rows([r["id"] for r in self._selected_rows()], int(kids[0]) if where == "top" else None)
