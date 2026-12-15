"""Drop-down and right-click menus drawn by the app itself, in the theme's colours.

Windows draws the frame of a Tk menu on its own, white and bevelled whatever the theme, so these menus are plain Tk
windows instead. A Menu is built with the same calls as tk.Menu (add_command, add_checkbutton, add_radiobutton,
add_cascade, add_separator, delete) and shown with post(x, y). While it is open it holds the pointer, like the list
of a ttk combobox: a click anywhere else closes it, and so does switching to another program.

Keys while a menu is open: Up/Down (Home/End) move, Return or space chooses, Right opens a submenu, Left and Escape
close one level, a letter jumps to the next entry that starts with it. A menu opened from a MenuBar also moves along
the bar with Left/Right, and pointing at another button of the bar opens that one, as in a native menu bar.
"""
import os
import tkinter as tk

from . import theme


class _Item:
    def __init__(self, kind, label="", command=None, state="normal", menu=None, variable=None, value=None,
                 accelerator=""):
        self.kind, self.label, self.command, self.state = kind, label, command, state
        self.menu, self.variable, self.value, self.accelerator = menu, variable, value, accelerator

    @property
    def enabled(self):
        return self.kind != "separator" and self.state != "disabled"

    def mark(self):
        try:
            if self.kind == "check":
                return "✓" if self.variable.get() else ""
            if self.kind == "radio":
                return "•" if self.variable.get() == self.value else ""
        except tk.TclError:
            pass
        return ""


class Menu:
    """The entries of a menu; post() shows it. `colors()` returns the palette to draw with, read on every post, so an
    open-later menu always matches the current theme. `postcommand` runs before each post (to fill the menu)."""

    def __init__(self, master, colors, postcommand=None):
        self.master, self.colors, self.postcommand = master, colors, postcommand
        self.items = []

    # ---- building, as with tk.Menu ----
    # `accelerator`: the key that does the same, shown dimmed at the right (it binds nothing)
    def add_command(self, label, command=None, state="normal", accelerator=""):
        self.items.append(_Item("command", label, command, state, accelerator=accelerator))

    def add_checkbutton(self, label, variable, command=None, state="normal", accelerator=""):
        self.items.append(_Item("check", label, command, state, variable=variable, accelerator=accelerator))

    def add_radiobutton(self, label, variable, value, command=None, state="normal", accelerator=""):
        self.items.append(_Item("radio", label, command, state, variable=variable, value=value,
                                accelerator=accelerator))

    def add_cascade(self, label, menu, state="normal"):
        self.items.append(_Item("cascade", label, None, state, menu=menu))

    def add_separator(self):
        self.items.append(_Item("separator"))

    def delete(self, first=0, last="end"):
        del self.items[first:None if last == "end" else last + 1]

    def labels(self):
        return [i.label for i in self.items if i.kind != "separator"]

    # ---- showing ----
    def post(self, x, y, keyboard=False, bar=None, button=None, on_close=None):
        """Open at screen position x, y (it moves to stay on the screen). `keyboard`: highlight the first entry, as
        when opened with a key. Returns the open menu (an OpenMenu)."""
        return OpenMenu(self, x, y, keyboard=keyboard, bar=bar, button=button, on_close=on_close)


def _work_area(widget, x, y):
    """(left, top, right, bottom) of the usable part of the screen at x, y: the monitor there, minus the taskbar."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                            ("dwFlags", wintypes.DWORD)]

            user32 = ctypes.WinDLL("user32")
            user32.MonitorFromPoint.argtypes, user32.MonitorFromPoint.restype = [wintypes.POINT, wintypes.DWORD], \
                ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2), ctypes.byref(info)):
                r = info.rcWork
                if r.left <= x <= r.right and r.top <= y <= r.bottom:
                    return r.left, r.top, r.right, r.bottom
        except Exception:
            pass
    try:
        vx, vy = widget.winfo_vrootx(), widget.winfo_vrooty()
        vw, vh = widget.winfo_vrootwidth(), widget.winfo_vrootheight()
        if vw > 0 and vh > 0 and vx <= x <= vx + vw and vy <= y <= vy + vh:
            return vx, vy, vx + vw, vy + vh
    except Exception:
        pass
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


def _win32_user32():
    """Return a configured user32 WinDLL on Windows, or None elsewhere."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        u = ctypes.WinDLL("user32")
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HMONITOR
        u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
        u.GetMonitorInfoW.restype = wintypes.BOOL
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL
        return u, ctypes, wintypes, MONITORINFO
    except Exception:
        return None


def _win32_widget_rect(widget):
    """Exact live Win32 screen (left, top, right, bottom) of a Tk widget, or None."""
    api = _win32_user32()
    if api is None:
        return None
    u, ctypes, wintypes, _ = api
    try:
        hwnd = widget.winfo_id()
        rect = wintypes.RECT()
        if u.GetWindowRect(hwnd, ctypes.byref(rect)):
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


def _win32_snap_toplevel(win, x, y, w=None, h=None):
    """Move/resize a Tk Toplevel via Win32 SetWindowPos so Windows multi-monitor DPI cannot shift it."""
    api = _win32_user32()
    if api is None:
        return False
    u, ctypes, wintypes, _ = api
    try:
        child_hwnd = win.winfo_id() if hasattr(win, "winfo_id") else int(win)
        hwnd = u.GetAncestor(child_hwnd, 2) or child_hwnd  # 2 = GA_ROOT
        topmost = wintypes.HWND(-1)
        flags = 0x0010 | 0x0040  # SWP_NOACTIVATE | SWP_SHOWWINDOW
        if w is None or h is None:
            flags |= 0x0001  # SWP_NOSIZE
            w, h = 0, 0
        u.SetWindowPos(hwnd, topmost, int(x), int(y), int(w), int(h), flags)
        # Re-apply once if Windows shifted the window during a cross-DPI monitor transition.
        cur = wintypes.RECT()
        if u.GetWindowRect(hwnd, ctypes.byref(cur)):
            if abs(cur.left - int(x)) > 1 or abs(cur.top - int(y)) > 1:
                u.SetWindowPos(hwnd, topmost, int(x), int(y), int(w), int(h), flags)
        return True
    except Exception:
        return False


class _Level:
    """One window of an open menu: the root menu, or a submenu next to its entry."""

    def __init__(self, owner, menu, parent):
        """`parent`: the app's window for the first level, the first level's window for a submenu (so the pointer
        grab of the first level covers it)."""
        self.owner, self.menu = owner, menu
        if menu.postcommand:
            menu.postcommand()
        p = owner.p
        self.win = win = tk.Toplevel(parent)
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
            win.transient(owner.app)  # not to the first menu: Windows never draws a window owned by a borderless one
        except tk.TclError:
            pass
        win.configure(bg=p["border"])  # shows as a 1px frame around the canvas
        self.canvas = tk.Canvas(win, bg=p["surface"], highlightthickness=0, borderwidth=0, takefocus=True)
        self.canvas.pack(padx=1, pady=1)
        self.body = tk.Frame(self.canvas, bg=p["surface"], pady=4)
        self._body_id = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.rows = []  # per item: the widgets of its row, or None for a separator
        self.active = None
        self.child = None  # (item index, _Level) of an open submenu
        for i, item in enumerate(menu.items):
            if item.kind == "separator":
                tk.Frame(self.body, bg=p["border"], height=1).pack(fill="x", padx=10, pady=4)
                self.rows.append(None)
                continue
            fg = p["fg"] if item.enabled else p["fg2"]
            row = tk.Frame(self.body, bg=p["surface"])
            row.pack(fill="x")
            mark = tk.Label(row, text=item.mark(), width=2, bg=p["surface"], fg=fg, font=theme.FONT)
            text = tk.Label(row, text=item.label, anchor="w", bg=p["surface"], fg=fg, font=theme.FONT, padx=4, pady=4)
            arrow = tk.Label(row, text="›" if item.kind == "cascade" else "", width=2, bg=p["surface"], fg=fg,
                             font=theme.FONT)
            mark.pack(side="left", padx=(6, 0))
            arrow.pack(side="right", padx=(0, 6))
            parts = (row, mark, text, arrow)
            if item.accelerator:
                accel = tk.Label(row, text=item.accelerator, bg=p["surface"], fg=p["fg2"], font=theme.FONT)
                accel.pack(side="right", padx=(24, 0))
                parts += (accel,)
            text.pack(side="left", fill="x", expand=True, padx=(0, 16))
            for w in parts:
                w.bind("<Enter>", lambda e, n=i: owner.entered(self, n))
                w.bind("<Motion>", lambda e, n=i: owner.entered(self, n))
                w.bind("<ButtonRelease-1>", lambda e, n=i: owner.choose(self, n))
            self.rows.append(parts)
        for w in (self.canvas, self.body):
            w.bind("<MouseWheel>", self._wheel)
        for parts in self.rows:
            for w in parts or ():
                w.bind("<MouseWheel>", self._wheel)

    def place(self, x, y, min_width=0, beside=None):
        """Show at x, y, kept on the screen. `beside`: (left, right) of the parent menu, for a submenu that has to
        open on the other side when there is no room on the right."""
        self.win.update_idletasks()
        w = max(self.body.winfo_reqwidth(), min_width)
        h = self.body.winfo_reqheight()
        left, top, right, bottom = _work_area(self.win, x, y)
        shown_h = min(h, max(120, bottom - top - 2))  # taller than the screen: the rest scrolls with the wheel or the keys
        self.canvas.configure(width=w, height=shown_h, scrollregion=(0, 0, w, h))
        self.canvas.itemconfigure(self._body_id, width=w)
        full_w, full_h = w + 2, shown_h + 2
        if left <= x <= right and top <= y <= bottom:
            if x + full_w > right:
                x = beside[0] - full_w + 2 if beside else right - full_w
            if y + full_h > bottom:
                y = bottom - full_h
            x, y = max(left, x), max(top, y)
        self.win.geometry(f"+{int(x)}+{int(y)}")
        self.win.update_idletasks()
        self.win.deiconify()
        self.win.lift()
        _win32_snap_toplevel(self.win, x, y)

    def highlight(self, n):
        p = self.owner.p
        for i, parts in enumerate(self.rows):
            if parts:
                bg = p["select"] if i == n else p["surface"]
                for w in parts:
                    w.configure(bg=bg)
        self.active = n
        if n is not None and self.rows[n]:
            self._scroll_to(self.rows[n][0])

    def _scroll_to(self, row):
        total = max(1, self.body.winfo_reqheight())
        top, bottom = (f * total for f in self.canvas.yview())
        y, h = row.winfo_y(), row.winfo_height()
        if y < top:
            self.canvas.yview_moveto(y / total)
        elif y + h > bottom:
            self.canvas.yview_moveto((y + h - (bottom - top)) / total)

    def _wheel(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def step(self, n, delta):
        """The next choosable entry from n in direction delta (wrapping), or None."""
        count = len(self.menu.items)
        for k in range(1, count + 1):
            i = ((n if n is not None else (-1 if delta > 0 else count)) + delta * k) % count
            if self.menu.items[i].enabled:
                return i
        return None

    def contains(self, x, y):
        w = self.win
        return w.winfo_rootx() <= x < w.winfo_rootx() + w.winfo_width() and \
            w.winfo_rooty() <= y < w.winfo_rooty() + w.winfo_height()


class OpenMenu:
    """A menu on the screen with its open submenus. The first window holds the pointer and the keyboard for all."""

    def __init__(self, menu, x, y, keyboard=False, bar=None, button=None, on_close=None):
        self.p = menu.colors()
        self.bar, self.button, self.on_close = bar, button, on_close
        self.closed = False
        master = menu.master
        try:
            self._prev_focus = master.focus_get()
        except (KeyError, tk.TclError):
            self._prev_focus = None
        self.app = master.winfo_toplevel()
        try:
            self._still = self.app.winfo_pointerxy()  # until the pointer moves, it does not pick entries
        except tk.TclError:
            self._still = None
        self.levels = [_Level(self, menu, self.app)]
        root = self.levels[0]
        self.keys = root.canvas  # takes the keyboard while the menu is open
        min_width = button.winfo_width() if button is not None else 160
        root.place(x, y, min_width=min_width)
        if keyboard:
            root.highlight(root.step(None, 1))
        win = root.win
        win.bind("<Map>", self._mapped)
        win.bind("<ButtonPress>", self._press_outside)
        win.bind("<Motion>", self._motion_outside)
        self._bind_keys(root)
        self._mapped(None)

    def _bind_keys(self, level):
        """The menu's keys, on every level: Windows may give the focus to a submenu as it shows."""
        c = level.canvas
        for seq, fn in (("<Up>", lambda e: self._move(-1)), ("<Down>", lambda e: self._move(1)),
                        ("<Home>", lambda e: self._move(1, start=True)), ("<End>", lambda e: self._move(-1, start=True)),
                        ("<Return>", lambda e: self._choose_active()), ("<KP_Enter>", lambda e: self._choose_active()),
                        ("<space>", lambda e: self._choose_active()), ("<Right>", lambda e: self._right()),
                        ("<Left>", lambda e: self._left()), ("<Escape>", lambda e: self._escape()),
                        ("<Tab>", lambda e: None)):
            c.bind(seq, lambda e, fn=fn: (fn(e), "break")[1])  # "break": not also the app's own keys
        c.bind("<Key>", self._letter)
        c.bind("<FocusOut>", lambda e: c.after_idle(self._focus_check) if not self.closed else None)

    # ---- pointer and focus ----
    def _mapped(self, event):
        win = self.levels[0].win if self.levels else None
        if self.closed or win is None or (event is not None and event.widget is not win) or not win.winfo_ismapped():
            return
        try:
            win.grab_set_global()  # as ttk's combobox list does: clicks anywhere come here first
        except tk.TclError:
            pass
        self.keys.focus_force()

    def _focus_check(self):
        if self.closed:
            return
        try:
            f = self.levels[0].win.focus_get()
        except (KeyError, tk.TclError):
            f = None
        root = str(self.levels[0].win)
        if f is None or not (str(f) == root or str(f).startswith(root + ".")):
            self.close()  # another program (or window) took the focus

    def _press_outside(self, event):
        root = self.levels[0].win if self.levels else None
        if root is None or event.widget is not root:
            return  # a click on an entry: its own binding handles it
        x, y = event.x_root, event.y_root
        if any(level.contains(x, y) for level in self.levels):
            return "break"
        target = self.bar.button_at(x, y) if self.bar else None
        self.close()
        if target is not None and target is not self.button:
            self.bar.open(target)  # a click on another menu of the bar opens that one
        return "break"

    def _motion_outside(self, event):
        root = self.levels[0].win if self.levels else None
        if root is None or event.widget is not root or not self.bar:
            return
        target = self.bar.button_at(event.x_root, event.y_root)
        if target is not None and target is not self.button:
            self.bar.open(target)  # sliding along the bar with a menu open moves to that menu

    # ---- entries ----
    def _level_index(self, level):
        return self.levels.index(level) if level in self.levels else None

    def _close_below(self, level):
        """Close the submenus opened from `level`."""
        i = self._level_index(level)
        if i is None:
            return
        for deeper in self.levels[i + 1:]:
            try:
                deeper.win.destroy()
            except tk.TclError:
                pass
        del self.levels[i + 1:]
        level.child = None

    def entered(self, level, n):
        """The pointer came onto (or moved on) entry n. Only a pointer that moved since the menu opened counts, as in
        a native menu: one opened from the keyboard under a resting pointer keeps its keyboard highlight. And only a
        pointer really on the entry: Tk also sends <Enter> when a grab starts, wherever the pointer is."""
        if self.closed or level not in self.levels:
            return
        try:
            where = level.win.winfo_pointerxy()
            under = level.win.winfo_containing(*where)
        except (KeyError, tk.TclError):
            return
        if where == self._still:
            return
        self._still = None
        if under is None or under not in level.rows[n]:
            return
        if level.active == n and level is self.levels[-1] and level.menu.items[n].kind != "cascade":
            return  # already highlighted
        self.hover(level, n)

    def hover(self, level, n):
        """Point at entry n: highlight it, and open it if it is a submenu."""
        if self.closed or level not in self.levels:
            return
        item = level.menu.items[n]
        if level.child and level.child[0] == n:
            level.highlight(n)
            self._close_below(level.child[1])
            return
        self._close_below(level)
        level.highlight(n if item.enabled else None)
        if item.kind == "cascade" and item.enabled:
            self._open_child(level, n)

    def _open_child(self, level, n, keyboard=False):
        item = level.menu.items[n]
        row = level.rows[n][0]
        child = _Level(self, item.menu, level.win)  # a child window: inside the pointer grab of the first one
        self.levels.append(child)
        level.child = (n, child)
        left = level.win.winfo_rootx()
        right = left + int(level.canvas.cget("width")) + 2  # winfo_width can lag behind a window just shown
        child.place(right - 2, row.winfo_rooty() - 5, beside=(left, right))
        self._bind_keys(child)
        if keyboard:
            child.highlight(child.step(None, 1))
        return child

    def choose(self, level, n):
        if self.closed or level not in self.levels:
            return
        item = level.menu.items[n]
        if not item.enabled:
            return
        if item.kind == "cascade":
            if not (level.child and level.child[0] == n):
                self._close_below(level)
                level.highlight(n)
                self._open_child(level, n, keyboard=True)
            return
        self.close()
        if item.kind == "check":
            item.variable.set(not item.variable.get())
        elif item.kind == "radio":
            item.variable.set(item.value)
        if item.command:
            item.command()

    # ---- keys (they act on the innermost open level) ----
    def _move(self, delta, start=False):
        level = self.levels[-1]
        level.highlight(level.step(None if start else level.active, delta))

    def _choose_active(self):
        level = self.levels[-1]
        if level.active is not None:
            self.choose(level, level.active)

    def _right(self):
        level = self.levels[-1]
        if level.active is not None and level.menu.items[level.active].kind == "cascade" \
                and level.menu.items[level.active].enabled:
            self._open_child(level, level.active, keyboard=True)
        elif self.bar and self.button is not None:
            self.bar.step(self.button, 1)

    def _left(self):
        if len(self.levels) > 1:
            self._close_below(self.levels[-2])
        elif self.bar and self.button is not None:
            self.bar.step(self.button, -1)

    def _escape(self):
        if len(self.levels) > 1:
            self._close_below(self.levels[-2])
        else:
            self.close()

    def _letter(self, event):
        if not event.char or not event.char.isprintable() or event.state & (0x4 | 0x8 | 0x20000):
            return None  # other keys and Ctrl/Alt combinations go on to the app (Alt + letter: another bar menu)
        level = self.levels[-1]
        items = level.menu.items
        start = level.active if level.active is not None else -1
        for k in range(1, len(items) + 1):
            i = (start + k) % len(items)
            if items[i].enabled and items[i].label.lower().startswith(event.char.lower()):
                level.highlight(i)
                break
        return "break"

    def close(self):
        if self.closed:
            return
        self.closed = True
        # The keyboard goes back first. Destroying the window that holds Tk's focus leaves Tk sure the whole app has
        # lost it, and since Windows never moved its own focus, no event tells Tk otherwise: every key is dropped.
        try:
            back = self._prev_focus
            (back if back is not None and back.winfo_exists() else self.app).focus_set()
        except tk.TclError:
            pass
        root = self.levels[0].win if self.levels else None
        try:
            if root is not None:
                root.grab_release()
                root.destroy()
        except tk.TclError:
            pass
        self.levels = []
        if self.on_close:
            self.on_close()


class MenuBar:
    """The row of menu buttons under the title bar: a click (or MenuBar.open from a key) opens a button's menu; with
    one open, pointing at another button or pressing Left/Right moves to that menu, a click on its own button closes
    it."""

    def __init__(self):
        self.entries = []  # (button, menu)
        self.current = None  # the OpenMenu

    def add(self, button, menu):
        self.entries.append((button, menu))
        button.bind("<ButtonPress-1>", lambda e: (self.toggle(button), "break")[1])

    def menu_of(self, button):
        return next(m for b, m in self.entries if b is button)

    def button_at(self, x, y):
        for b, _ in self.entries:
            if b.winfo_rootx() <= x < b.winfo_rootx() + b.winfo_width() and \
                    b.winfo_rooty() <= y < b.winfo_rooty() + b.winfo_height():
                return b
        return None

    def is_open(self):
        return self.current is not None and not self.current.closed

    def toggle(self, button):
        if self.is_open() and self.current.button is button:
            self.current.close()
        else:
            self.open(button)

    def open(self, button, keyboard=False, on_close=None):
        if self.is_open():
            self.current.close()
        try:
            button.state(["pressed"])
        except (AttributeError, tk.TclError):
            pass

        def closed():
            try:
                button.state(["!pressed"])
            except (AttributeError, tk.TclError):
                pass
            if on_close:
                on_close()

        rect = _win32_widget_rect(button)
        bx, by = (rect[0], rect[3]) if rect is not None else (
            button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        self.current = self.menu_of(button).post(bx, by, keyboard=keyboard, bar=self, button=button, on_close=closed)
        return self.current

    def step(self, button, delta):
        i = next(k for k, (b, _) in enumerate(self.entries) if b is button)
        self.open(self.entries[(i + delta) % len(self.entries)][0], keyboard=True)


def _reposition_combobox_popdown(cb, pop=None):
    """Keep ttk.Combobox dropdowns on the same monitor as the widget (multi-monitor / DPI fix)."""
    try:
        if not cb.winfo_exists():
            return
        if pop is None:
            pop = cb.tk.call("ttk::combobox::PopdownWindow", cb._w)
        if not int(cb.tk.call("winfo", "ismapped", pop)):
            return
        cb.update_idletasks()

        api = _win32_user32()
        if api is not None:
            u, ctypes, wintypes, MONITORINFO = api
            cb_hwnd = cb.winfo_id()
            pop_child = int(cb.tk.call("winfo", "id", pop), 0)
            pop_hwnd = u.GetAncestor(pop_child, 2) or pop_child
            cb_rect = wintypes.RECT()
            pop_rect = wintypes.RECT()
            if u.GetWindowRect(cb_hwnd, ctypes.byref(cb_rect)) and u.GetWindowRect(pop_hwnd, ctypes.byref(pop_rect)):
                hmon = u.MonitorFromWindow(cb_hwnd, 2)  # MONITOR_DEFAULTTONEAREST
                info = MONITORINFO()
                info.cbSize = ctypes.sizeof(info)
                if hmon and u.GetMonitorInfoW(hmon, ctypes.byref(info)):
                    mon = info.rcWork
                    left, top, right, bottom = mon.left, mon.top, mon.right, mon.bottom
                else:
                    left, top, right, bottom = _work_area(cb, cb_rect.left, cb_rect.top)
                cb_w = max(1, cb_rect.right - cb_rect.left)
                pop_h = pop_rect.bottom - pop_rect.top
                if pop_h <= 0:
                    pop_h = max(1, int(cb.tk.call("winfo", "reqheight", pop)))
                w = min(cb_w, max(cb_w, right - left)) if right > left else cb_w
                x = cb_rect.left
                y = cb_rect.bottom
                h = pop_h
                avail_below = max(0, bottom - y)
                avail_above = max(0, cb_rect.top - top)
                if y + h > bottom:
                    if avail_above >= h or avail_above > avail_below:
                        h = min(h, avail_above)
                        y = cb_rect.top - h
                    else:
                        h = min(h, avail_below)
                if x + w > right:
                    x = max(left, right - w)
                x = max(left, x)
                _win32_snap_toplevel(pop_hwnd, x, y, w, max(1, h))
                return

        cb_x, cb_y = cb.winfo_rootx(), cb.winfo_rooty()
        cb_w, cb_h = cb.winfo_width(), cb.winfo_height()
        x = cb_x
        y = cb_y + cb_h
        req_h = int(cb.tk.call("winfo", "reqheight", pop))
        left, top, right, bottom = _work_area(cb, cb_x, cb_y)
        w = cb_w
        h = req_h
        if left <= x <= right and top <= cb_y <= bottom:
            avail_below = max(0, bottom - y)
            avail_above = max(0, cb_y - top)
            if y + h > bottom:
                if avail_above >= h or avail_above > avail_below:
                    h = min(h, avail_above)
                    y = cb_y - h
                else:
                    h = min(h, avail_below)
            if x + w > right:
                x = max(left, right - w)
            x = max(left, x)
        cb.tk.call("wm", "geometry", pop, f"{int(w)}x{int(h)}+{int(x)}+{int(y)}")
    except Exception:
        pass


def fix_combobox_popdowns(root):
    """Hook ttk::combobox::Post (Tk 8.6 & 9.0) so dropdowns always stay on the widget's monitor."""
    def _on_post(cb_path):
        try:
            cb = root.nametowidget(cb_path)
        except Exception:
            return
        _reposition_combobox_popdown(cb)
        try:
            cb.after_idle(lambda c=cb: _reposition_combobox_popdown(c))
        except Exception:
            pass

    hooked = False
    try:
        root.tk.eval("catch {auto_load ::ttk::combobox::Post}")
        if root.tk.call("info", "procs", "::ttk::combobox::Post"):
            cmd = root.register(_on_post)
            root.tk.eval(
                "if {[info procs ::ttk::combobox::_OrigPost] eq \"\"} {"
                "    rename ::ttk::combobox::Post ::ttk::combobox::_OrigPost"
                "}\n"
                "proc ::ttk::combobox::Post {cb} {"
                "    ::ttk::combobox::_OrigPost $cb\n"
                f"    {cmd} $cb\n"
                "}"
            )
            hooked = True
    except Exception:
        pass

    if not hooked:
        def _schedule(event):
            w = getattr(event, "widget", None)
            if w is not None:
                root.after_idle(lambda cb=w: _reposition_combobox_popdown(cb))

        for seq in ("<ButtonPress-1>", "<KeyPress-Down>", "<Alt-KeyPress-Down>", "<KeyPress-F4>"):
            root.bind_class("TCombobox", seq, _schedule, add="+")
