"""Real glass: windows that show what is behind them, blurred by Windows itself.

A window joins in with `glass.attach(self)` at the start of its __init__. Which glass
is used comes from Settings, or from the color theme when Settings says so. It works
with every theme: the window is filled with the theme's own background, see-through.

  blur               what is behind the window, also while you work in another one
  acrylic            the same with the title bar included. Windows makes it plain while
                     another window is in use, as it does for its own apps
  mica, mica_alt     the colors of the desktop picture, title bar included

It needs Windows 11, and version 22H2 for the title bar and mica. Everywhere else, and when transparency is switched off in Windows, windows look as they
always did. Popups and menus are never glass, so that they stay readable.
"""
import ctypes
import sys

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter

from .. import config as config_mod
from . import theme
from .theme import Color

KINDS = (("blur", "Blur"), ("acrylic", "Acrylic"), ("mica", "Mica"), ("mica_alt", "Mica Alt"))
CHOICES = (("", "Same as the color theme"), ("off", "Off"), *KINDS)
_TINT = {"blur": 150, "acrylic": 145, "old_acrylic": 150, "mica": 70, "mica_alt": 40}      # how solid the background is, up to 255
_LIGHT_TINT = 50                # dark text needs a little more behind it

_DWM_DARK, _DWM_TITLE, _DWM_TITLE_TEXT, _DWM_BACKDROP = 20, 35, 36, 38
_COLOR_DEFAULT, _COLOR_NONE = -1, -2
_BACKDROP_NONE, _BACKDROP = 1, {"mica": 2, "acrylic": 3, "mica_alt": 4}
_ACCENT = {"blur": 3, "old_acrylic": 4}         # the older way, which leaves the title bar out
_ACCENT_ATTRIBUTE = 19

_windows = []                   # one _Glass for each window that joined in
_refreshing = False


class _Accent(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int), ("color", ctypes.c_uint), ("animation", ctypes.c_int)]


class _Attribute(ctypes.Structure):
    _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]


class _Margins(ctypes.Structure):
    _fields_ = [(side, ctypes.c_int) for side in ("left", "right", "top", "bottom")]


def supported() -> bool:
    return (sys.platform == "win32" and sys.getwindowsversion().build >= 22000
            and QGuiApplication.platformName() == "windows")


def _windows_setting(name) -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return True


def chosen() -> str:
    """The glass asked for by Settings or the theme, "" for none."""
    kind = config_mod.get_window_glass() or theme.THEMES[theme.get_theme_id()].get("glass", "")
    return kind if kind in dict(KINDS) else ""


def current() -> str:
    """The glass this PC can show now, "" for none."""
    kind = chosen()
    if not kind or not supported() or not _windows_setting("EnableTransparency"):
        return ""
    if kind in _BACKDROP and sys.getwindowsversion().build < 22621:
        return "old_acrylic"
    return kind


def is_glass(widget) -> bool:
    return bool(widget.window().property("glassKind"))


def attach(window):
    """Lets `window` be glass. Call it before the window is shown."""
    _windows.append(_Glass(window))


def refresh():
    """After a change in Settings: brings every open window up to date."""
    global _refreshing
    if _windows and not _refreshing:
        _refreshing = True
        # Not right now: a click in a list may still be on its way through the window.
        QTimer.singleShot(0, _refresh_now)


def _refresh_now():
    global _refreshing
    _refreshing = False
    kind = current()
    for item in list(_windows):
        item.set_kind(kind)


class _Glass(QObject):
    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._kind = ""
        window.destroyed.connect(lambda _obj=None, me=self: _windows.remove(me) if me in _windows else None)
        window.installEventFilter(self)
        self.set_kind(current())

    def eventFilter(self, _window, event):
        if self._kind:
            if event.type() == QEvent.Paint:
                self._paint()
            elif event.type() == QEvent.Show:
                self._ask_windows()
        return False

    def set_kind(self, kind):
        window, before = self._window, self._kind
        if kind == before:
            if kind:
                window.update()             # maybe in the colors of another theme
                self._ask_windows()
            return
        self._kind = kind
        window.setProperty("glassKind", kind)
        window.setAttribute(Qt.WA_TranslucentBackground, bool(kind))
        window.setAttribute(Qt.WA_NoSystemBackground, bool(kind))
        if window.windowHandle() is not None:
            # A window can only become see-through at its start, and one kind of glass
            # leaves traces in the next.
            self._start_over(window.windowHandle(), bool(kind))
        self._ask_windows()
        for widget in (window, *window.findChildren(QObject)):
            if widget.metaObject().className() == "Backdrop":
                widget.update()
        window.update()

    def _start_over(self, handle, see_through):
        """Gives the window a new native window in the same place. For the widgets nothing happens."""
        app = QGuiApplication.instance()
        shown, place, quits = handle.isVisible(), handle.geometry(), app.quitOnLastWindowClosed()
        normal = handle.windowStates() == Qt.WindowNoState
        app.setQuitOnLastWindowClosed(False)            # it is gone for a moment, which is not the end
        try:
            handle.destroy()
            form = handle.format()
            form.setAlphaBufferSize(8 if see_through else -1)
            handle.setFormat(form)
            handle.create()
            if normal:
                handle.setGeometry(place)
            if shown:
                handle.setVisible(True)
        finally:
            app.setQuitOnLastWindowClosed(quits)

    def _paint(self):
        window, light = self._window, theme.is_light_theme()
        solid = _TINT[self._kind] + (_LIGHT_TINT if light else 0)
        fill = QLinearGradient(0, 0, 0, window.height())
        for spot, color in ((0, theme.BACKDROP_TOP), (1, theme.BACKDROP_BOTTOM)):
            color = QColor(color)
            color.setAlpha(solid)
            fill.setColorAt(spot, color)
        painter = QPainter(window)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(window.rect(), fill)
        painter.end()

    def _ask_windows(self):
        if not supported() or self._window.windowHandle() is None:
            return
        kind, hwnd = self._kind, ctypes.c_void_p(int(self._window.winId()))
        dwm, user = ctypes.windll.dwmapi, ctypes.windll.user32

        def setting(key, value):
            value = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(hwnd, key, ctypes.byref(value), ctypes.sizeof(value))

        def windows_color(color):
            color = QColor(color)
            return color.blue() << 16 | color.green() << 8 | color.red()

        light = theme.is_light_theme() if kind else _windows_setting("AppsUseLightTheme")
        setting(_DWM_DARK, 0 if light else 1)
        setting(_DWM_TITLE, _COLOR_DEFAULT if not kind else _COLOR_NONE if kind in _BACKDROP else windows_color(theme.BACKDROP_TOP))
        setting(_DWM_TITLE_TEXT, windows_color(Color.TEXT_PRIMARY) if kind else _COLOR_DEFAULT)
        accent = _Accent(_ACCENT.get(kind, 0), 0, 0x01000000, 0)       # acrylic is not drawn with a color of 0
        asked = _Attribute(_ACCENT_ATTRIBUTE, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
        user.SetWindowCompositionAttribute(hwnd, ctypes.byref(asked))
        setting(_DWM_BACKDROP, _BACKDROP.get(kind, _BACKDROP_NONE))
        margins = _Margins(*[-1 if kind in _BACKDROP else 0] * 4)
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
