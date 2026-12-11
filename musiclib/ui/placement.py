"""Where the desktop app's window opens: the size and place it had last time, kept on a screen that still exists."""
import os
import re

_GEOMETRY = re.compile(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$")
FRAME = (16, 40)  # room for the window frame and title bar around the size Tk reports (its inside)


def fit_geometry(text, area_at, min_size=(1000, 640)):
    """The Tk geometry to open the window with, from `text`, the one saved last time ("1280x780+100+50").

    The same size and place while that place is on a screen; moved (and shrunk if it has to be) to fit in the work
    area of that screen (not under the taskbar); only the size when its screen is gone, say a monitor that was
    unplugged, so the window does not open where nobody can see it. None when `text` is not a saved geometry.
    area_at(x, y) gives the (left, top, right, bottom) work area of the screen holding that point, or None."""
    m = _GEOMETRY.match(text or "")
    if not m:
        return None
    w, h, x, y = map(int, m.groups())
    w, h = max(w, min_size[0]), max(h, min_size[1])
    area = area_at(x + w // 2, y + 10)  # the middle of the title bar, which is what one grabs to move it
    if area is None:
        return f"{w}x{h}"
    left, top, right, bottom = area
    w = max(min(w, right - left - FRAME[0]), min_size[0])
    h = max(min(h, bottom - top - FRAME[1]), min_size[1])
    x = max(min(x, right - w - FRAME[0]), left)
    y = max(min(y, bottom - h - FRAME[1]), top)
    return f"{w}x{h}+{x}+{y}"


def work_area_at(root, x, y):
    """The (left, top, right, bottom) work area of the screen that holds point (x, y), or None if no screen does.
    Every monitor counts on Windows; elsewhere only the screen Tk knows."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                            ("dwFlags", wintypes.DWORD)]

            user32 = ctypes.WinDLL("user32")
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = wintypes.HMONITOR
            user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
            monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), 0)  # 0: MONITOR_DEFAULTTONULL
            if not monitor:
                return None
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(info)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                r = info.rcWork
                return (r.left, r.top, r.right, r.bottom)
        except Exception:
            pass
    w, h = root.winfo_screenwidth(), root.winfo_screenheight()
    return (0, 0, w, h) if 0 <= x < w and 0 <= y < h else None
