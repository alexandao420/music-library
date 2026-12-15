"""Notification-area (system tray) icon for the desktop app, Windows only (plain Win32 through ctypes).

The app hides its window into the tray when you press the close button, so the music keeps playing.

    left click / double click   show or hide the window
    right click                 menu: Show/Hide, Play/Pause, Next, Previous, Random pick, Quit

The icon lives on its own thread with its own hidden window (the same design as the global hotkeys); every action is
handed to `on_action(name)`, which must be thread safe (the app puts it on its queue). On other systems `start()`
does nothing and `supported()` is False.

The rest of the app's place in the Windows shell lives here too:
- set_app_id / enable_pinning: its own taskbar button, which right-click > Pin to taskbar pins as musiclib itself;
- first_instance / show_running: one window per library. Starting musiclib again (from a pin, say, while the window
  is hidden in the tray) brings the running window up instead of a second player on the same library.
"""
import hashlib
import os
import sys
import threading
import time
from pathlib import Path
from . import log as _log
_logger = _log.get_logger(__name__)

ICON_PATH = Path(__file__).resolve().parent / "assets" / "musiclib.ico"
LAUNCHER = Path(__file__).resolve().parent / "launch.py"
APP_ID = "musiclib.player"   # never change it: a pinned icon would stop matching the running window
DISPLAY_NAME = "Music Library"

# menu entries: (action, label); None is a separator
MENU = [("toggle_window", "Show / hide window"), None,
        ("play_pause", "Play / pause"), ("next", "Next"), ("previous", "Previous"), ("random", "Random pick"), None,
        ("quit", "Quit")]

WM_USER, WM_NULL, WM_DESTROY, WM_RBUTTONUP = 0x0400, 0x0000, 0x0002, 0x0205
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0201, 0x0202, 0x0203
WM_TRAY = WM_USER + 20
WM_SHOW = WM_USER + 21       # from a second launch on the same library: show the window
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
NIIF_INFO = 1
MF_STRING, MF_SEPARATOR = 0, 0x800
TPM_RETURNCMD, TPM_RIGHTBUTTON = 0x100, 0x2
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
SM_CXSMICON = 49


def supported():
    return os.name == "nt"


def set_app_id():
    """Give the process its own taskbar identity, so the taskbar shows the musiclib icon and not python's."""
    if not supported():
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        _logger.debug("Suppressed error in tray", exc_info=True)


# ---- taskbar pinning -------------------------------------------------------------------------------------------
# With its own ID (set_app_id) the window no longer pins as plain Python, but Windows only offers "Pin to taskbar" for
# it when the window also says how to start the app again: these PKEY_AppUserModel_* properties.
_FMTID_APP_USER_MODEL = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
PID_RELAUNCH_COMMAND, PID_RELAUNCH_ICON, PID_RELAUNCH_NAME, PID_ID = 2, 3, 4, 5


def relaunch_command(db_path):
    """What a pinned icon runs: this Python's windowless pythonw on launch.py (which works from any folder, installed
    or not) with the library the window has open."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return f'"{pythonw if pythonw.is_file() else exe}" "{LAUNCHER}" --db "{os.path.abspath(db_path)}"'


def enable_pinning(root, db_path):
    """Tag a Tk window so that right-click > Pin to taskbar on its taskbar button pins musiclib, with its name and
    icon, starting `relaunch_command`. The tags go on Tk's frame window (the one with the title bar), now and again
    should Tk ever replace it. Returns True when the window is tagged."""
    if not supported():
        return False
    values = [(PID_RELAUNCH_COMMAND, relaunch_command(db_path)), (PID_RELAUNCH_NAME, DISPLAY_NAME),
              (PID_RELAUNCH_ICON, f"{ICON_PATH},0"),
              (PID_ID, APP_ID)]  # the ID last: the taskbar reads the relaunch values when the window's ID is set
    tagged = set()

    def tag(event=None):
        if event is not None and str(event.widget) != str(root):
            return  # <Map> on the root also fires for every widget inside it
        try:
            hwnd = int(root.wm_frame(), 16)
            if hwnd not in tagged:
                with WindowProperties(hwnd) as props:
                    for pid, text in values:
                        props[pid] = text
                tagged.add(hwnd)
        except Exception:
            _logger.debug("Suppressed error in tray", exc_info=True)  # cosmetic: the window just can't be pinned

    root.update_idletasks()  # Tk makes the frame window only when it is first needed
    tag()
    root.bind("<Map>", tag, add="+")
    return bool(tagged)


class WindowProperties:
    """A window's shell property store, for the PKEY_AppUserModel_* strings: `props[pid] = text`, `props[pid]`."""

    def __init__(self, hwnd):
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            # only the VT_LPWSTR case; the last pointer pads the value union to the real size (24 bytes on x64)
            _fields_ = [("vt", wintypes.USHORT), ("r1", wintypes.WORD), ("r2", wintypes.WORD), ("r3", wintypes.WORD),
                        ("text", ctypes.c_wchar_p), ("pad", ctypes.c_void_p)]

        self._ct, self._key, self._var = ctypes, PROPERTYKEY, PROPVARIANT
        self._ole32 = ctypes.OleDLL("ole32")
        shell32 = ctypes.OleDLL("shell32")  # OleDLL: a failing HRESULT raises OSError
        self._fmtid = GUID()
        self._ole32.CLSIDFromString(_FMTID_APP_USER_MODEL, ctypes.byref(self._fmtid))
        iid = GUID()
        self._ole32.CLSIDFromString("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}", ctypes.byref(iid))  # IPropertyStore
        self._com = ctypes.windll.ole32.CoInitialize(None)  # S_OK / S_FALSE (already on) both need CoUninitialize
        self._store = ctypes.c_void_p()
        try:
            shell32.SHGetPropertyStoreForWindow(ctypes.c_void_p(hwnd), ctypes.byref(iid), ctypes.byref(self._store))
        except OSError:
            self._uninit()
            raise
        # IPropertyStore vtable: 0-2 IUnknown (2 Release), 3 GetCount, 4 GetAt, 5 GetValue, 6 SetValue, 7 Commit
        self._vtable = ctypes.cast(self._store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents

    def _call(self, index, *argtypes):
        ct = self._ct
        return ct.WINFUNCTYPE(ct.HRESULT, ct.c_void_p, *argtypes)(self._vtable[index])

    def __setitem__(self, pid, text):
        ct = self._ct
        value = self._var(vt=31, text=text)  # VT_LPWSTR; the store keeps its own copy
        self._call(6, ct.POINTER(self._key), ct.POINTER(self._var))(
            self._store, ct.byref(self._key(self._fmtid, pid)), ct.byref(value))

    def __getitem__(self, pid):
        ct = self._ct
        value = self._var()
        self._call(5, ct.POINTER(self._key), ct.POINTER(self._var))(
            self._store, ct.byref(self._key(self._fmtid, pid)), ct.byref(value))
        text = value.text if value.vt == 31 else None
        self._ole32.PropVariantClear(ct.byref(value))
        return text

    def _uninit(self):
        if self._com >= 0:
            self._ct.windll.ole32.CoUninitialize()
            self._com = -1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        ct = self._ct
        ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p)(self._vtable[2])(self._store)
        self._uninit()


# ---- one window per library --------------------------------------------------------------------------------------
_held = {}  # library key -> mutex handle, held for the life of the process


def instance_key(db_path):
    """A short id for a library, the same whichever way its path is spelled."""
    return hashlib.sha1(os.path.normcase(os.path.abspath(str(db_path))).encode("utf-8")).hexdigest()[:16]


def _tray_title(key):
    return f"musiclib tray {key}" if key else "musiclib tray"


def first_instance(db_path):
    """Claim the library for this process. False when another musiclib already has it open: then `show_running`
    brings that one up. Always True on other systems, where the close button quits instead of hiding the window."""
    if not supported():
        return True
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes, kernel32.CreateMutexW.restype = [ctypes.c_void_p, ctypes.c_int,
                                                                      ctypes.c_wchar_p], ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    key = instance_key(db_path)
    handle = kernel32.CreateMutexW(None, False, f"Local\\musiclib-{key}")
    if not handle:
        return True  # cannot tell: better a second window than none
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _held[key] = handle
    return True


def show_running(db_path, wait=5.0):
    """Ask the musiclib that has this library open to show its window and come to the front (its tray window takes
    the request). Waits up to `wait` seconds for that window, as the other copy may still be starting. False if it
    never appeared."""
    if not supported():
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.argtypes, user32.FindWindowW.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p], ctypes.c_void_p
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    user32.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    title = _tray_title(instance_key(db_path))
    deadline = time.monotonic() + wait
    while True:
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            # Windows lets only the program the user just started take the foreground: pass that on to the other one
            user32.AllowSetForegroundWindow(pid.value)
            return bool(user32.PostMessageW(hwnd, WM_SHOW, 0, 0))
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def message_box(text, title="musiclib"):
    """A plain Windows message box, for before (or without) a Tk window."""
    if supported():
        import ctypes

        user32 = ctypes.WinDLL("user32")
        user32.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        user32.MessageBoxW(None, text, title, 0x40)  # MB_ICONINFORMATION


class Tray:
    def __init__(self, on_action, icon_path=ICON_PATH, tooltip="musiclib", key=None):
        """`key`: the instance_key of the library, so that a second launch on it finds this icon's window."""
        self.on_action = on_action
        self.icon_path = str(icon_path)
        self.tooltip = tooltip
        self.key = key
        self.hwnd = None
        self._thread = None
        self._ready = threading.Event()
        self._hicon = None
        self._taskbar_created = 0
        self._post = None
        self._in_dblclick = False  # between the double-click message and the button release that ends it

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive() and bool(self.hwnd)

    def start(self, timeout=3.0):
        """Show the icon. Returns True when it is up."""
        if not supported() or self.running:
            return self.running
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="tray-icon", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self.running

    def stop(self):
        hwnd = self.hwnd
        if hwnd and self._post:
            self._post(hwnd, WM_DESTROY, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self.hwnd = None

    def set_tooltip(self, text):
        self.tooltip = text
        if self.running:
            self._notify(NIM_MODIFY, NIF_TIP)

    def notify(self, title, message):
        """A balloon / toast next to the icon."""
        if self.running:
            self._info = (title[:63], message[:255])
            self._notify(NIM_MODIFY, NIF_INFO)

    # ---- Win32 -----------------------------------------------------------------
    def _run(self):
        import ctypes
        from ctypes import wintypes

        # private DLL objects: the argument types below must not leak into other modules' calls (hotkeys.py)
        user32, kernel32, shell32 = (ctypes.WinDLL(n, use_last_error=True) for n in ("user32", "kernel32", "shell32"))
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                        ("hIconSm", wintypes.HICON)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                        ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                        ("szInfo", wintypes.WCHAR * 256), ("uTimeoutOrVersion", wintypes.UINT),
                        ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]

        V, I, U = ctypes.c_void_p, ctypes.c_int, wintypes.UINT       # 64-bit handles must not become 32-bit ints
        kernel32.GetModuleHandleW.argtypes, kernel32.GetModuleHandleW.restype = [wintypes.LPCWSTR], V
        user32.DefWindowProcW.argtypes, user32.DefWindowProcW.restype = [V, U, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes, user32.RegisterClassExW.restype = [V], wintypes.ATOM
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           I, I, I, I, V, V, V, V]
        user32.CreateWindowExW.restype = V
        user32.RegisterWindowMessageW.argtypes, user32.RegisterWindowMessageW.restype = [wintypes.LPCWSTR], U
        user32.GetMessageW.argtypes = [V, V, U, U]
        user32.TranslateMessage.argtypes = [V]
        user32.DispatchMessageW.argtypes, user32.DispatchMessageW.restype = [V], ctypes.c_ssize_t
        user32.PostMessageW.argtypes = [V, U, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostQuitMessage.argtypes = [I]
        user32.DestroyWindow.argtypes = [V]
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, V]
        user32.CreatePopupMenu.restype = V
        user32.AppendMenuW.argtypes = [V, U, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.DestroyMenu.argtypes = [V]
        user32.GetCursorPos.argtypes = [V]
        user32.SetForegroundWindow.argtypes = [V]
        user32.TrackPopupMenu.argtypes = [V, U, I, I, I, V, V]
        user32.LoadImageW.argtypes, user32.LoadImageW.restype = [V, wintypes.LPCWSTR, U, I, I, U], V
        user32.LoadIconW.argtypes, user32.LoadIconW.restype = [V, V], V
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, V]
        self._info = ("", "")
        self._post = user32.PostMessageW

        def nid(flags):
            d = NOTIFYICONDATAW()
            d.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            d.hWnd, d.uID, d.uFlags = self.hwnd, 1, flags
            if flags & NIF_MESSAGE:
                d.uCallbackMessage = WM_TRAY
            if flags & NIF_ICON:
                d.hIcon = self._hicon
            if flags & NIF_TIP:
                d.szTip = self.tooltip[:127]
            if flags & NIF_INFO:
                d.szInfoTitle, d.szInfo = self._info
                d.dwInfoFlags = NIIF_INFO
            return d

        def notify(op, flags):
            shell32.Shell_NotifyIconW(op, ctypes.byref(nid(flags)))

        self._notify = notify

        def menu():
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            hmenu = user32.CreatePopupMenu()
            for i, item in enumerate(MENU, 1):
                if item is None:
                    user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                else:
                    user32.AppendMenuW(hmenu, MF_STRING, i, item[1])
            user32.SetForegroundWindow(self.hwnd)          # required, or the menu never closes by clicking away
            cmd = user32.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
            user32.DestroyMenu(hmenu)
            if cmd > 0:
                self._emit(MENU[cmd - 1][0])

        def proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAY:
                event = lparam & 0xFFFF
                # a double click arrives as down, up, DBLCLK, up: the first up already toggled the window, so the
                # second must not toggle it back (the window would open and close again at once)
                if event == WM_LBUTTONDOWN:
                    self._in_dblclick = False
                elif event == WM_LBUTTONDBLCLK:
                    self._in_dblclick = True
                elif event == WM_LBUTTONUP:
                    if self._in_dblclick:
                        self._in_dblclick = False
                    else:
                        self._emit("toggle_window")
                elif event == WM_RBUTTONUP:
                    menu()
                return 0
            if msg == WM_SHOW:
                self._emit("show_window")
                return 0
            if msg == self._taskbar_created and msg:       # Explorer restarted: put the icon back
                notify(NIM_ADD, NIF_MESSAGE | NIF_ICON | NIF_TIP)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        proc_ref = WNDPROC(proc)          # keep a reference: the callback must outlive the window
        name = f"MusiclibTray_{os.getpid()}"
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = proc_ref, hinst, name
        user32.RegisterClassExW(ctypes.byref(wc))
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        hwnd = user32.CreateWindowExW(0, name, _tray_title(self.key), 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            self._ready.set()
            return
        self.hwnd = hwnd
        size = user32.GetSystemMetrics(SM_CXSMICON) or 16
        self._hicon = user32.LoadImageW(None, self.icon_path, IMAGE_ICON, size, size, LR_LOADFROMFILE) \
            or user32.LoadIconW(None, 32512)
        notify(NIM_ADD, NIF_MESSAGE | NIF_ICON | NIF_TIP)
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        notify(NIM_DELETE, 0)
        user32.DestroyWindow(hwnd)
        user32.UnregisterClassW(name, hinst)
        self.hwnd = None

    def _emit(self, action):
        try:
            self.on_action(action)
        except Exception:
            _logger.debug("Suppressed error in tray", exc_info=True)
