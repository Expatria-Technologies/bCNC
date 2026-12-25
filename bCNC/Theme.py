"""Look of bCNC: light or dark theme, and touch screen sizing.

Both are options of CAM > Config > CNC ("Dark theme", "Touch screen
sizing") and apply at the next start:

- preload(), before the window is built: colors of the ribbon and of the
  canvas, double size icons and larger fonts for touch.
- apply(root), once it is built: palette, ttk style, and the colors set in
  the code of the widgets (bCNC sets many explicitly, e.g. background="White")
  mapped to the dark ones. Toplevel windows opened later are mapped when
  they show.

Light is bCNC as it always was: nothing is changed.
"""

import tkinter
from tkinter import font as tkfont
from tkinter import ttk

import Utils

LIGHT = "light"
DARK = "dark"

# Palette of the dark theme
BG = "#2b2d30"  # windows
BG2 = "#3a3d41"  # buttons, ribbon
FIELD = "#1e1f22"  # entries, lists
FG = "#dfe1e5"
FG_DIM = "#8c9096"
SELECT = "#2f65ca"
ACCENT = "#4c8df6"

# Colors bCNC sets in its code -> dark ones. Lower case names and #rrggbb
MAP = {
    "white": FIELD,
    "#ffffff": FIELD,
    "#e6e2e0": BG2,  # Ribbon._BACKGROUND
    "#b6b2b0": "#4a4d52",  # Ribbon._BACKGROUND_GROUP
    "#a6a2a0": "#26282b",  # disabled
    "#b0c0c0": "#3b4a4d",  # group colors
    "#a0c0a0": "#3b4d3b",
    "#b0c0a0": "#434d3b",
    "#d9d9d9": BG,  # Tk default background
    "#ececec": BG,
    "systembuttonface": BG2,
    "lightyellow": "#5b5a33",
    "#c0ffc0": "#2f5f37",
    "lightgray": "#4a4d52",
    "gray90": BG2,
    "black": FG,
    "#000000": FG,
    "darkblue": "#8fb4ff",
    "blue": ACCENT,
    "darkred": "#ff8a80",
    "#c8f0c8": "#2f5f37",  # ATC page: active tool
    "#ffe4cc": "#5c4630",  # ATC page: pocket
    "#ffd27f": "#6b5326",  # operator prompt
    "#f4f4f4": "#33363a",  # settings rows
    "#fff2b3": "#5b5a33",  # changed setting
    "#ffc8c8": "#6b3434",  # refused setting
    "#404040": "#b8bbc0",  # setting descriptions
}
COLOR_OPTIONS = ("background", "foreground", "activebackground",
                 "activeforeground", "selectbackground", "selectforeground",
                 "highlightbackground", "highlightcolor", "insertbackground",
                 "troughcolor", "disabledforeground", "selectcolor",
                 "readonlybackground", "disabledbackground")

# Canvas defaults of each theme (CNCCanvas.customColors keys)
CANVAS = {
    DARK: {
        "canvas.backgroundUp": "#24272b",
        "canvas.backgroundDown": "#33414d",
        "canvas.enable": "#e6e6e6",
        "canvas.disable": "#5a5d62",
        "canvas.axestext": "#d0d0d0",
        "canvas.grid": "#4a4d52",
        "canvas.select": "#4da3ff",
        "canvas.select2": "#2fb3b3",
        "canvas.process": "#4cd964",
        "canvas.move": "#2fb3b3",
        "canvas.rapid": "#7a7d82",
    },
}

TOUCH_SCALE = 1.4  # fonts

name = LIGHT
touch = False


# -----------------------------------------------------------------------------
def load():
    global name, touch
    name = DARK if Utils.getBool("CNC", "darktheme", False) else LIGHT
    touch = Utils.getBool("CNC", "touch", False)
    return name


def dark():
    return name == DARK


def color(value):
    """A color of the code in the current theme"""
    if name != DARK or not isinstance(value, str):
        return value
    return MAP.get(value.lower(), value)


# -----------------------------------------------------------------------------
def preload():
    """Before the main window is built"""
    load()
    _canvasDefaults()
    import Ribbon
    import tkExtra

    if name != DARK:
        return
    for attr in ("_BACKGROUND_DISABLE", "_BACKGROUND", "_BACKGROUND_GROUP",
                 "_BACKGROUND_GROUP2", "_BACKGROUND_GROUP3",
                 "_BACKGROUND_GROUP4", "_ACTIVE_COLOR",
                 "_LABEL_SELECT_COLOR"):
        setattr(Ribbon, attr, color(getattr(Ribbon, attr)))
    tkExtra.GLOBAL_CONTROL_BACKGROUND = FIELD
    if hasattr(tkExtra, "GLOBAL_FONT_COLOR"):
        tkExtra.GLOBAL_FONT_COLOR = FG


def _canvasDefaults():
    """The canvas colors left at the defaults of one theme get the ones of
    the other, so switching back and forth keeps own colors"""
    import CNCCanvas

    light = {key: getattr(CNCCanvas, "DEFAULT_" + info["color"])
             for key, info in CNCCanvas.customColors.items()}
    mine = dict(light)
    mine.update(CANVAS.get(name, {}))
    for key, info in CNCCanvas.customColors.items():
        setattr(CNCCanvas, "DEFAULT_" + info["color"], mine[key])
        defaults = {light[key].lower(), CANVAS[DARK].get(
            key, light[key]).lower()}
        value = Utils.getStr("Color", key, None)
        if value is None or value.strip().lower() in defaults:
            Utils.setStr("Color", key, mine[key])
            setattr(CNCCanvas, info["color"], mine[key])


# -----------------------------------------------------------------------------
def apply(root):
    """Once the main window is built"""
    if touch:
        # Every named font, those of bCNC's [Font] (ribbon, DRO...) and of
        # Tk: the widgets follow
        for fname in tkfont.names(root):
            try:
                f = tkfont.nametofont(fname)
                size = int(f.cget("size"))
                f.configure(size=round(size * TOUCH_SCALE) or size)
            except (tkinter.TclError, ValueError):
                pass
        root.option_add("*Scrollbar.width", 26)
        style = ttk.Style(root)
        style.configure("Treeview", rowheight=34)
        style.configure("TScrollbar", arrowsize=24)
        style.configure("Vertical.TScrollbar", width=26)
        style.configure("Horizontal.TScrollbar", width=26)
    if name != DARK:
        return
    root.tk_setPalette(
        background=BG, foreground=FG, activeBackground=BG2,
        activeForeground=FG, selectBackground=SELECT,
        selectForeground="white", highlightBackground=BG,
        highlightColor=ACCENT, disabledForeground=FG_DIM,
        insertBackground=FG, troughColor=FIELD, selectColor=FIELD)
    _ttk(root)
    recolor(root)
    root.bind_class("Toplevel", "<Map>", _mapped, add="+")


def _ttk(root):
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tkinter.TclError:
        pass
    style.configure(".", background=BG, foreground=FG, fieldbackground=FIELD,
                    troughcolor=FIELD, bordercolor="#1a1b1e",
                    lightcolor=BG2, darkcolor=BG, insertcolor=FG,
                    selectbackground=SELECT, selectforeground="white")
    style.map(".", background=[("active", BG2), ("disabled", BG)],
              foreground=[("disabled", FG_DIM)])
    style.configure("Treeview", background=FIELD, fieldbackground=FIELD,
                    foreground=FG)
    style.map("Treeview", background=[("selected", SELECT)],
              foreground=[("selected", "white")])
    style.configure("Treeview.Heading", background=BG2, foreground=FG)
    style.configure("TCombobox", fieldbackground=FIELD, background=BG2,
                    foreground=FG, arrowcolor=FG)
    style.map("TCombobox", fieldbackground=[("readonly", FIELD)],
              foreground=[("readonly", FG)])
    style.configure("TScrollbar", background=BG2, troughcolor=FIELD,
                    arrowcolor=FG)
    style.configure("TNotebook", background=BG)
    style.configure("TNotebook.Tab", background=BG2, foreground=FG)
    style.map("TNotebook.Tab", background=[("selected", BG)])
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", FG)


def _mapped(event):
    try:
        if not getattr(event.widget, "_themed", False):
            event.widget._themed = True
            recolor(event.widget)
    except Exception:
        pass


def _bright(widget):
    try:
        r, g, b = widget.winfo_rgb(widget.cget("background"))
    except (tkinter.TclError, ValueError):
        return False
    return (0.299 * r + 0.587 * g + 0.114 * b) / 65535 > 0.6


def recolor(widget):
    """Map the colors the code set on widget and its children"""
    if name != DARK:
        return
    try:
        children = widget.winfo_children()
    except tkinter.TclError:
        return
    if widget.winfo_class() != "Canvas":  # the canvas draws its own
        for opt in COLOR_OPTIONS:
            try:
                value = widget.cget(opt)
            except (tkinter.TclError, ValueError):
                continue
            new = MAP.get(str(value).lower())
            if new is None or new == value:
                continue
            if opt == "foreground" and _bright(widget):
                continue  # black on a status color (yellow...) stays
            try:
                widget.configure(**{opt: new})
            except tkinter.TclError:
                pass
    for child in children:
        recolor(child)
