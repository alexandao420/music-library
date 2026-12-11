"""The window and the desktop around it: its icon, where it opens, the tray icon and the global hotkeys."""
import os
import tkinter as tk

from .. import hotkeys, tray
from .common import _fmt


class Desktop:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _set_icon(self):
        try:
            if os.name == "nt":
                self.iconbitmap(default=str(tray.ICON_PATH))
            else:
                self._icon_img = tk.PhotoImage(file=str(tray.ICON_PATH.with_suffix(".png")))
                self.iconphoto(True, self._icon_img)
        except tk.TclError:
            pass

    def _init_tray(self):
        self.tray = tray.Tray(lambda action: self.q.put(("tray", action)), key=tray.instance_key(self.db_path))
        self.close_to_tray = tk.BooleanVar(value=self.lib.get_setting("close_to_tray", "1") == "1")
        self._tray_told = False
        self.tray.start()

    def _toggle_close_to_tray(self):
        self.lib.set_setting("close_to_tray", "1" if self.close_to_tray.get() else "0")

    def _on_window_close(self):
        if self.close_to_tray.get() and self.tray.running:
            self.hide_window()
        else:
            self._close()

    def hide_window(self):
        self.withdraw()
        if not self._tray_told:
            self._tray_told = True
            self.tray.notify("musiclib is still running", "The music keeps playing. Click the tray icon to open the "
                             "window again, or right-click it to quit.")

    def show_window(self):
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()

    def toggle_window(self):
        if self.state() == "withdrawn" or self.state() == "iconic" or not self.winfo_viewable():
            self.show_window()
        else:
            self.hide_window()

    def _tray_action(self, action):
        if action == "toggle_window":
            self.toggle_window()
        elif action == "show_window":  # musiclib was started again on this library
            self.show_window()
        elif action == "quit":
            self._close()
        else:
            self._hotkey(action)

    def _tray_tooltip(self, row, state):
        if not getattr(self, "tray", None):
            return
        text = "musiclib"
        if row is not None:
            text = ("" if state == "playing" else "(paused) ") + _fmt(row)
        self.tray.set_tooltip(text[:120])

    def _init_hotkeys(self):
        self.hotkeys = hotkeys.GlobalHotkeys(lambda action: self.q.put(("hotkey", action)))
        self.hotkeys_on = tk.BooleanVar(value=self.lib.get_setting("global_hotkeys", "1") == "1")
        if self.hotkeys_on.get():
            self._start_hotkeys()

    def _start_hotkeys(self):
        if not hotkeys.supported():
            return self.status.set("Global hotkeys need Windows; Ctrl+Alt+arrows still work while this window has focus")
        self.hotkeys.start()
        if self.hotkeys.failed:
            self.status.set("Hotkeys not available (another program uses them): " + ", ".join(self.hotkeys.failed))

    def _toggle_hotkeys(self):
        on = self.hotkeys_on.get()
        self.lib.set_setting("global_hotkeys", "1" if on else "0")
        if on:
            self._start_hotkeys()
            if not self.hotkeys.failed and hotkeys.supported():
                self.status.set("Global hotkeys on: Ctrl+Alt+Up play/pause, Right next, Left previous, Down random")
        else:
            self.hotkeys.stop()
            self.status.set("Global hotkeys off (the same keys still work while this window has focus)")

    def _hotkey(self, action):
        handlers = {"play_pause": self.toggle_play, "next": self.player.next, "previous": self.player.previous,
                    "random": self.random_pick, "stop": self.player.stop}
        if action in handlers:
            handlers[action]()
            self.status.set(f"Hotkey: {hotkeys.ACTION_LABELS[action]}")

    def _window_changed(self, event):
        """Keep the window's last normal size and place (what a maximized window goes back to) for next time."""
        if event.widget is not self:
            return
        state = self.state()
        if state == "normal":
            self._window_geometry, self._window_zoomed = self.geometry(), False
        elif state == "zoomed":
            self._window_zoomed = True
