"""Light/dark ttk theme for the Tk front end (no third-party dependency)."""
import ctypes
import os
from tkinter import ttk

PALETTES = {
    "dark": dict(bg="#121212", surface="#1c1c1c", surface2="#262626", fg="#f2f2f2", fg2="#b5b5b5",
                 accent="#338ced", accent_fg="#ffffff", select="#25456e", stripe="#181818", border="#333333",
                 playing="#1d3a5c", field="#1c1c1c",
                 sb_trough="#161616", sb_thumb="#636b78", sb_hover="#848d9c", sb_arrow="#e0e5ee"),
    "light": dict(bg="#f3f3f3", surface="#ffffff", surface2="#e6e6e6", fg="#141414", fg2="#4f4f4f",
                  accent="#257de0", accent_fg="#ffffff", select="#cfe3fb", stripe="#f8f8f8", border="#d0d0d0",
                  playing="#dcebfc", field="#ffffff",
                  sb_trough="#e1e4e8", sb_thumb="#848c97", sb_hover="#5a6370", sb_arrow="#24292f"),
}
DEFAULT_FONT_SIZE = 12
FONT_SIZES = (("Normal (10 pt)", 10), ("Comfortable (12 pt)", 12), ("Large (14 pt)", 14))
FONT = ("Segoe UI", DEFAULT_FONT_SIZE)
FONT_BOLD = ("Segoe UI", DEFAULT_FONT_SIZE, "bold")


def apply(root, name="dark", font_size=None):
    """Configure every ttk style used by the app and return the palette."""
    global FONT, FONT_BOLD
    size = max(8, min(20, int(font_size or DEFAULT_FONT_SIZE)))
    FONT = ("Segoe UI", size)
    FONT_BOLD = ("Segoe UI", size, "bold")
    p = PALETTES.get(name, PALETTES["dark"])
    st = ttk.Style(root)
    st.theme_use("clam")
    root.configure(bg=p["bg"])
    root.option_add("*Font", FONT)
    root.option_add("*TCombobox*Listbox.background", p["surface"])
    root.option_add("*TCombobox*Listbox.foreground", p["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["accent_fg"])

    st.configure(".", background=p["bg"], foreground=p["fg"], fieldbackground=p["field"], bordercolor=p["border"],
                 lightcolor=p["bg"], darkcolor=p["bg"], troughcolor=p["surface2"], focuscolor=p["accent"],
                 font=FONT)
    st.configure("TFrame", background=p["bg"])
    st.configure("Card.TFrame", background=p["surface"])
    st.configure("TLabel", background=p["bg"], foreground=p["fg"])
    st.configure("Card.TLabel", background=p["surface"], foreground=p["fg"])
    st.configure("Dim.TLabel", background=p["bg"], foreground=p["fg2"])
    st.configure("CardDim.TLabel", background=p["surface"], foreground=p["fg2"])
    st.configure("Title.TLabel", background=p["surface"], foreground=p["fg"], font=("Segoe UI", size + 1, "bold"))
    st.configure("Section.TLabel", background=p["bg"], foreground=p["fg2"], font=("Segoe UI", max(9, size - 2), "bold"))
    st.configure("Status.TFrame", background=p["surface2"])
    st.configure("Horizontal.TProgressbar", background=p["accent"], troughcolor=p["surface"],
                 bordercolor=p["surface2"], lightcolor=p["accent"], darkcolor=p["accent"], thickness=10)
    st.configure("Status.TLabel", background=p["surface2"], foreground=p["fg2"], padding=(8, 3))
    # the menu bar: a row of flat menu buttons in the title bar's colour (see title_bar), no drop-down arrows
    st.configure("Menubar.TFrame", background=p["surface"])
    st.configure("Rule.TFrame", background=p["border"])
    st.layout("Menubar.TMenubutton", [("Menubutton.border", {"sticky": "nswe", "children": [
        ("Menubutton.padding", {"sticky": "nswe", "children": [("Menubutton.label", {"sticky": "nswe"})]})]})])
    flat = dict(bordercolor=p["surface"], lightcolor=p["surface"], darkcolor=p["surface"])
    st.configure("Menubar.TMenubutton", background=p["surface"], foreground=p["fg"], padding=(12, 6), relief="flat",
                 borderwidth=0, width=0, **flat)  # width 0: as wide as the label (ttk's default is 11 characters)
    hover = [("pressed", p["surface2"]), ("active", p["surface2"])]
    st.map("Menubar.TMenubutton", background=hover, bordercolor=hover, lightcolor=hover, darkcolor=hover,
           foreground=[("pressed", p["fg"]), ("active", p["fg"])])

    # Songs | Playlists: radio buttons drawn as one segmented switch, the chosen part in the accent colour
    st.layout("Seg.TRadiobutton", [("Radiobutton.border", {"sticky": "nswe", "children": [
        ("Radiobutton.padding", {"sticky": "nswe", "children": [("Radiobutton.label", {"sticky": "nswe"})]})]})])
    seg = dict(bordercolor=p["surface2"], lightcolor=p["surface2"], darkcolor=p["surface2"])
    st.configure("Seg.TRadiobutton", background=p["surface2"], foreground=p["fg2"], padding=(14, 4), relief="flat",
                 borderwidth=0, anchor="center", **seg)
    on = [("selected", p["accent"]), ("active", p["border"])]
    st.map("Seg.TRadiobutton", background=on, bordercolor=on, lightcolor=on, darkcolor=on,
           foreground=[("selected", p["accent_fg"]), ("active", p["fg"])])

    st.configure("TButton", background=p["surface2"], foreground=p["fg"], bordercolor=p["surface2"],
                 relief="flat", padding=(12, 6), focusthickness=0)
    st.map("TButton", background=[("pressed", p["accent"]), ("active", p["border"])],
           foreground=[("pressed", p["accent_fg"])])
    st.configure("Accent.TButton", background=p["accent"], foreground=p["accent_fg"], bordercolor=p["accent"],
                 font=FONT_BOLD)
    st.map("Accent.TButton", background=[("pressed", p["select"]), ("active", p["accent"])])
    st.configure("Side.TButton", background=p["surface2"], foreground=p["fg"], bordercolor=p["surface2"],
                 relief="flat", padding=(8, 3), focusthickness=0)
    st.map("Side.TButton", background=[("pressed", p["accent"]), ("active", p["border"])],
           foreground=[("pressed", p["accent_fg"])])
    st.configure("Tool.TButton", background=p["surface"], foreground=p["fg"], bordercolor=p["surface"],
                 padding=(8, 4), font=("Segoe UI Symbol", size + 3))
    st.map("Tool.TButton", background=[("active", p["surface2"])])
    st.configure("Toggle.TCheckbutton", background=p["surface"], foreground=p["fg2"], padding=(6, 4),
                 indicatorbackground=p["surface2"], indicatorforeground=p["accent"], upperbordercolor=p["border"],
                 lowerbordercolor=p["border"])
    st.map("Toggle.TCheckbutton", indicatorcolor=[("selected", p["accent"])])
    st.map("Toggle.TCheckbutton", foreground=[("selected", p["accent"])], background=[("active", p["surface"])])

    ind = dict(indicatorbackground=p["field"], indicatorforeground=p["accent"], upperbordercolor=p["border"],
               lowerbordercolor=p["border"], indicatorcolor=p["field"])
    st.configure("TCheckbutton", background=p["bg"], foreground=p["fg"], **ind)
    st.configure("TRadiobutton", background=p["bg"], foreground=p["fg"], **ind)
    st.map("TRadiobutton", indicatorcolor=[("selected", p["accent"])], indicatorbackground=[("selected", p["field"])])
    st.map("TCheckbutton", indicatorcolor=[("selected", p["accent"])])
    st.map("TRadiobutton", background=[("active", p["bg"])], foreground=[("selected", p["accent"])])
    st.map("TCheckbutton", background=[("active", p["bg"])])
    st.configure("TEntry", fieldbackground=p["field"], foreground=p["fg"], insertcolor=p["fg"], padding=4)
    st.configure("TCombobox", fieldbackground=p["field"], background=p["surface2"], foreground=p["fg"],
                 arrowcolor=p["fg"], padding=3)
    st.map("TCombobox", fieldbackground=[("readonly", p["field"])], foreground=[("readonly", p["fg"])],
           selectbackground=[("readonly", p["field"])], selectforeground=[("readonly", p["fg"])])
    st.configure("TLabelframe", background=p["bg"], bordercolor=p["border"])
    st.configure("TLabelframe.Label", background=p["bg"], foreground=p["fg2"])
    st.configure("TSeparator", background=p["border"])
    st.configure("TNotebook", background=p["bg"], bordercolor=p["border"], tabmargins=(0, 0, 0, 0))
    st.configure("TNotebook.Tab", background=p["surface2"], foreground=p["fg2"], padding=(14, 4),
                 bordercolor=p["border"])
    st.map("TNotebook.Tab", background=[("selected", p["surface"])], foreground=[("selected", p["accent"])])

    st.configure("Treeview", background=p["surface"], fieldbackground=p["surface"], foreground=p["fg"],
                 rowheight=max(26, int(size * 2.5) + 4), borderwidth=0, bordercolor=p["surface"])
    st.map("Treeview", background=[("selected", p["select"])], foreground=[("selected", p["fg"])])
    st.configure("Treeview.Heading", background=p["surface2"], foreground=p["fg2"], relief="flat",
                 padding=(8, 6), font=FONT_BOLD)
    st.map("Treeview.Heading", background=[("active", p["border"])])
    sb_cfg = dict(background=p["sb_thumb"], troughcolor=p["sb_trough"], arrowcolor=p["sb_arrow"],
                  bordercolor=p["border"], lightcolor=p["sb_thumb"], darkcolor=p["sb_thumb"],
                  gripcount=3, width=16, arrowsize=14)
    for sb_style in ("TScrollbar", "Vertical.TScrollbar", "Horizontal.TScrollbar"):
        st.configure(sb_style, **sb_cfg)
        st.map(sb_style,
               background=[("pressed", p["accent"]), ("active", p["sb_hover"])],
               lightcolor=[("pressed", p["accent"]), ("active", p["sb_hover"])],
               darkcolor=[("pressed", p["accent"]), ("active", p["sb_hover"])],
               arrowcolor=[("pressed", p["accent_fg"]), ("active", p["fg"])])
    st.configure("Horizontal.TScale", background=p["fg2"], troughcolor=p["surface2"], bordercolor=p["surface"],
                 lightcolor=p["fg2"], darkcolor=p["fg2"])
    st.map("Horizontal.TScale", background=[("active", p["accent"])], lightcolor=[("active", p["accent"])],
           darkcolor=[("active", p["accent"])])
    return p


def is_dark(p):
    r, g, b = (int(p["bg"][i:i + 2], 16) for i in (1, 3, 5))
    return 0.299 * r + 0.587 * g + 0.114 * b < 128


def colorref(color):
    """'#rrggbb' as a Windows COLORREF (0x00bbggrr)."""
    return int(color[5:7], 16) << 16 | int(color[3:5], 16) << 8 | int(color[1:3], 16)


DWMWA_DARK_MODE, DWMWA_DARK_MODE_OLD = 20, 19  # Windows 10 2004+ / 1809-1909
DWMWA_BORDER_COLOR, DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR = 34, 35, 36  # Windows 11
_win32 = {}


def _dll(name):
    if name not in _win32:
        dll = ctypes.WinDLL(name)  # a private copy: these argtypes must not leak into ctypes.windll
        if name == "dwmapi":
            dll.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
            dll.DwmSetWindowAttribute.restype = ctypes.c_long
        else:
            dll.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
        _win32[name] = dll
    return _win32[name]


def title_bar(win, p):
    """Paint the title bar and the 1px border of a toplevel in the palette's colours, so they read as one piece with
    the menu bar under them instead of a white strip above a dark window. Windows 11 takes the colours; Windows 10
    only switches the bar to dark or light; elsewhere it does nothing. Returns True when the colours took."""
    if os.name != "nt":
        return False
    try:
        dwm, user32 = _dll("dwmapi"), _dll("user32")
    except OSError:
        return False
    win.update_idletasks()  # Tk makes the frame window (the one with the title bar) only when it is first needed
    hwnd = int(win.wm_frame(), 16)

    def put(attr, value):
        v = ctypes.c_int(value)
        return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v)) == 0

    dark = int(is_dark(p))
    if not put(DWMWA_DARK_MODE, dark):
        put(DWMWA_DARK_MODE_OLD, dark)
    took = put(DWMWA_CAPTION_COLOR, colorref(p["surface"]))
    put(DWMWA_TEXT_COLOR, colorref(p["fg"]))
    put(DWMWA_BORDER_COLOR, colorref(p["border"]))
    # redraw the frame now: a window already on screen otherwise keeps the old bar until it is next activated
    swp_nosize, swp_nomove, swp_nozorder, swp_noactivate, swp_framechanged = 0x1, 0x2, 0x4, 0x10, 0x20
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                        swp_nosize | swp_nomove | swp_nozorder | swp_noactivate | swp_framechanged)
    return took


def style_listbox(widget, p):
    widget.configure(bg=p["surface"], fg=p["fg"], selectbackground=p["accent"], selectforeground=p["accent_fg"],
                     highlightthickness=1, highlightbackground=p["border"], highlightcolor=p["accent"],
                     relief="flat", borderwidth=0)


def style_text(widget, p):
    widget.configure(bg=p["surface"], fg=p["fg"], insertbackground=p["fg"], selectbackground=p["accent"],
                     relief="flat", highlightthickness=1, highlightbackground=p["border"])
