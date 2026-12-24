"""Small reusable, pre-styled widgets shared across screens.

Keeping these in one place means every screen that needs a section
header, a card container, a status pill, etc. looks and behaves
identically instead of each screen inventing its own slightly
different version.
"""
import html
import logging
import os
import threading
import shiboken6

from pathlib import Path

from PySide6.QtCore import Qt, Signal, QUrl, QObject, QByteArray, QSize, QBuffer, QPointF, QPoint
from PySide6.QtGui import (QColor, QPainter, QPixmap, QIcon, QMovie, QPainterPath, QLinearGradient,
                           QRadialGradient)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtCore import QEvent, QRect
from PySide6.QtGui import QCursor, QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QLineEdit, QVBoxLayout, QHBoxLayout, QFrame,
    QGraphicsDropShadowEffect, QSizePolicy, QToolButton, QBoxLayout, QGroupBox,
    QScrollArea, QMessageBox, QLayout, QStyle
)

from . import glass, theme, thread_is_running, workers
from .theme import Color
from .. import net
from .. import image_cache

_GLOSSY_CYAN_BUTTON_STYLE = """
QPushButton {
    color: #eafffb;
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(103, 232, 249, 70), stop:1 rgba(103, 232, 249, 30));
    border: 1px solid rgba(103, 232, 249, 120);
    border-top: 1px solid rgba(190, 248, 255, 160);
    border-radius: 10px;
    font-weight: 600;
    font-size: 13px;
    padding: 6px 18px;
}
QPushButton:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(103, 232, 249, 95), stop:1 rgba(103, 232, 249, 50));
    border: 1px solid rgba(103, 232, 249, 180);
    border-top: 1px solid rgba(210, 252, 255, 200);
}
QPushButton:pressed {
    background-color: rgba(103, 232, 249, 85);
    border: 1px solid rgba(103, 232, 249, 190);
}
QPushButton:disabled {
    color: rgba(234, 255, 251, 90);
    background-color: rgba(103, 232, 249, 14);
    border: 1px solid rgba(103, 232, 249, 40);
}
"""


class DialogSafeLineEdit(QLineEdit):
    """A QLineEdit for use inside a QDialog that has its own 'submit'
    button (e.g. a search box next to a Search button, sitting above an
    OK/Accept button row).

    Qt's QDialog has a fallback: if no widget claims Return/Enter as its
    default action, the dialog itself will activate an accept-role
    button on Enter - even when that key press already triggered this
    field's own returnPressed signal. That means a plain QLineEdit's
    Enter key can fire *both* its own handler (e.g. "search") and the
    dialog's accept button (e.g. "confirm") in the same keystroke.

    This subclass marks the Return/Enter key event as handled after its
    normal QLineEdit behavior (including emitting returnPressed) runs,
    so it doesn't also bubble up to the dialog's default-button
    fallback. Connect to `returnPressed` exactly as you would with a
    normal QLineEdit.
    """

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()


def apply_glass_cyan_button(button):
    r, g, b = theme._hex_to_rgb(Color.ACCENT)
    hr, hg, hb = theme._hex_to_rgb(Color.ACCENT_HOVER)
    light = theme.is_light_theme()
    button.setStyleSheet(f"""
QPushButton {{
    color: {theme.PRIMARY_TEXT};
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba({r}, {g}, {b}, {225 if light else 70}), stop:1 rgba({r}, {g}, {b}, {195 if light else 30}));
    border: 1px solid rgba({r}, {g}, {b}, {245 if light else 120});
    border-top: 1px solid rgba({min(255, hr + 40)}, {min(255, hg + 40)}, {min(255, hb + 40)}, {200 if light else 160});
    border-radius: 10px;
    font-weight: 600;
    font-size: 13px;
    padding: 6px 18px;
}}
QPushButton:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba({hr}, {hg}, {hb}, {245 if light else 95}), stop:1 rgba({hr}, {hg}, {hb}, {215 if light else 50}));
    border: 1px solid rgba({hr}, {hg}, {hb}, {255 if light else 180});
    border-top: 1px solid rgba({min(255, hr + 55)}, {min(255, hg + 55)}, {min(255, hb + 55)}, {230 if light else 200});
}}
QPushButton:pressed {{
    background-color: rgba({r}, {g}, {b}, {210 if light else 85});
    border: 1px solid rgba({r}, {g}, {b}, {255 if light else 190});
}}
QPushButton:disabled {{
    color: {"rgba(255, 255, 255, 175)" if light else "rgba(234, 255, 251, 90)"};
    background-color: rgba({r}, {g}, {b}, {70 if light else 14});
    border: 1px solid rgba({r}, {g}, {b}, {90 if light else 40});
}}
""")
    glow = QGraphicsDropShadowEffect(button)
    glow.setBlurRadius(24)
    glow.setOffset(0, 0)
    glow.setColor(theme.accent_qcolor(130))
    button.setGraphicsEffect(glow)

    def _sync_glow(enabled, _glow=glow):
        _glow.setColor(theme.accent_qcolor(130 if enabled else 25))

    original_set_enabled = button.setEnabled

    def _set_enabled(enabled, _orig=original_set_enabled):
        _orig(enabled)
        _sync_glow(enabled)

    button.setEnabled = _set_enabled
    _sync_glow(button.isEnabled())
    return button


# ==============================================================================
# Icons from the Windows icon font (Segoe Fluent Icons on Windows 11, Segoe MDL2
# Assets on Windows 10 - same code points). No image files; on a computer
# without the font the icons are simply left out.
# ==============================================================================
GLYPHS = {
    "search": "\uE721", "library": "\uE8F1", "people": "\uE716", "person": "\uE77B",
    "list": "\uE8FD", "upload": "\uE898", "download": "\uE896", "check": "\uE73E",
    "settings": "\uE713", "history": "\uE81C", "speed": "\uEC4A", "select_all": "\uE8B3",
    "folder": "\uE838", "back": "\uE72B", "forward": "\uE72A", "open": "\uE8A7",
    "edit": "\uE70F", "refresh": "\uE72C", "add": "\uE710", "flask": "\uE9A1",
    "info": "\uE946", "warning": "\uE7BA", "close": "\uE711", "link": "\uE71B",
    "globe": "\uE774", "sync": "\uE895", "pause": "\uE769", "play": "\uE768", "stop": "\uE71A",
    "delete": "\uE74D", "filter": "\uE71C", "sort": "\uE8CB", "clock": "\uE823", "error": "\uE783",
    "tag": "\uE8EC", "book": "\uE82D", "image": "\uEB9F", "save": "\uE74E", "copy": "\uE8C8",
    "cancel": "\uE711", "lightning": "\uE945", "bell": "\uEA8F", "calendar": "\uE787",
}
_ICON_FAMILIES = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
_icon_family = None
_glyph_icon_cache = {}
_rotating_glyph_cache = {}


def icon_family():
    """The icon font's family name, or '' when this computer has none."""
    global _icon_family
    if _icon_family is None:
        fams = set(QFontDatabase.families())
        _icon_family = next((f for f in _ICON_FAMILIES if f in fams), "")
    return _icon_family


def glyph_font(pixel_size):
    fam = icon_family()
    f = QFont(fam) if fam else theme.base_font()
    f.setPixelSize(pixel_size)
    return f


def glyph_icon(name, color=Color.TEXT_SECONDARY, size=16):
    """A crisp QIcon drawn from the icon font (an empty QIcon without the font)."""
    key = (name, color, size)
    if key in _glyph_icon_cache:
        return _glyph_icon_cache[key]
    ic = QIcon()
    ch = GLYPHS.get(name)
    if ch and icon_family():
        scale = 2
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setFont(glyph_font(int(size * scale * 0.86)))
        painter.setPen(QColor(color))
        painter.drawText(QRect(0, 0, size * scale, size * scale), Qt.AlignCenter, ch)
        painter.end()
        pm.setDevicePixelRatio(scale)
        ic = QIcon(pm)
    _glyph_icon_cache[key] = ic
    return ic


def rotating_glyph_frames(name="sync", color=Color.ACCENT, size=16, frames=12):
    """Pre-rendered centered rotated QIcon frames (no bounding-box wobble;
    registered on both Normal and Disabled icon states so disabled buttons
    keep an unmistakable live rotation)."""
    fam = icon_family()
    ch = GLYPHS.get(name)
    key = (name, color, size, frames, bool(ch and fam))
    cached = _rotating_glyph_cache.get(key)
    if cached is not None:
        return cached

    from PySide6.QtGui import QPen
    scale = 2
    dim = size * scale
    half = dim / 2.0
    out = []
    for step in range(max(1, frames)):
        angle = (360.0 * step) / max(1, frames)
        pm = QPixmap(dim, dim)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(half, half)
        painter.rotate(angle)
        painter.translate(-half, -half)
        if ch and fam:
            painter.setFont(glyph_font(int(dim * 0.86)))
            painter.setPen(QColor(color))
            painter.drawText(QRect(0, 0, dim, dim), Qt.AlignCenter, ch)
        else:
            pen = QPen(QColor(color), max(2.0, dim * 0.11), Qt.SolidLine, Qt.RoundCap)
            painter.setPen(pen)
            pad = int(dim * 0.2)
            arc_rect = QRect(pad, pad, dim - pad * 2, dim - pad * 2)
            painter.drawArc(arc_rect, 30 * 16, 250 * 16)
        painter.end()
        pm.setDevicePixelRatio(scale)
        ic = QIcon()
        ic.addPixmap(pm, QIcon.Normal)
        ic.addPixmap(pm, QIcon.Disabled)
        out.append(ic)
    _rotating_glyph_cache[key] = out
    return out


def _glyph_css(color, pixel_size):
    # the font goes in the style sheet too: a style sheet set on a parent
    # would otherwise reset the label to the normal text font
    return f"font-family: '{icon_family()}'; font-size: {pixel_size}px; color: {color};"


def glyph_label(name, color=Color.TEXT_SECONDARY, pixel_size=18):
    lb = QLabel(GLYPHS.get(name, "") if icon_family() else "")
    lb.setFont(glyph_font(pixel_size))
    lb.setStyleSheet(_glyph_css(color, pixel_size) + " background: transparent; border: none;")
    lb.setAlignment(Qt.AlignCenter)
    return lb


def glyph_tile(name, color=None, pixel_size=20, size=40, round_=False):
    """An icon in a small tinted glass tile (a circle when round_)."""
    fg = color or Color.ACCENT
    lb = glyph_label(name, fg, pixel_size)
    lb.setFixedSize(size, size)
    radius = size // 2 if round_ else max(8, size // 4)
    lb.setStyleSheet(_glyph_css(fg, pixel_size) +
                     f" border-radius: {radius}px; border: 1px solid {theme.accent_rgba(75)};"
                     f" background-color: {theme.accent_rgba(22)};")
    return lb


class _ActionButton(QPushButton):
    """A button whose icon follows the theme, unless something else has set another icon."""

    _glyph = None

    def set_glyph(self, name, variant):
        icon = glyph_icon(name, _button_icon_color(variant), 16)
        if not icon.isNull():
            self.setIcon(icon)
            self.setIconSize(QSize(16, 16))
            self._glyph = name, variant, self.icon().cacheKey()

    def apply_theme_colors(self):
        if self._glyph and self.icon().cacheKey() == self._glyph[2]:
            self.set_glyph(*self._glyph[:2])


class GlowButton(_ActionButton):
    """Glossy primary button with a soft theme-tinted glow that dims while disabled
    (follows the enabled state through changeEvent, no setEnabled patching)."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._glow = QGraphicsDropShadowEffect(self)
        self._glow.setBlurRadius(22)
        self._glow.setOffset(0, 0)
        self.setGraphicsEffect(self._glow)
        self._sync_glow()

    def _sync_glow(self):
        alpha = (150 if theme.is_light_theme() else 120) if self.isEnabled() else 0
        self._glow.setColor(theme.accent_qcolor(alpha))

    def apply_theme_colors(self):
        super().apply_theme_colors()
        self._sync_glow()

    def changeEvent(self, event):
        if event.type() == QEvent.EnabledChange:
            self._sync_glow()
        super().changeEvent(event)


def _button_icon_color(variant):
    if variant == "primary":
        return theme.PRIMARY_TEXT
    if variant == "danger":
        return "#991b1b" if theme.is_light_theme() else "#ffd6d6"
    if variant == "flat":
        return Color.TEXT_SECONDARY
    return Color.TEXT_PRIMARY


def action_button(text, variant="secondary", glyph=None, tooltip=""):
    """The one button system: variant 'primary' (glowing accent), 'secondary'
    (glass), 'danger' (red glass) or 'flat' (text only); optional icon glyph."""
    b = GlowButton(text) if variant == "primary" else _ActionButton(text)
    if variant != "secondary":
        b.setProperty("variant", variant)
    if glyph:
        b.set_glyph(glyph, variant)
    if tooltip:
        b.setToolTip(tooltip)
    b.setCursor(Qt.PointingHandCursor)
    b.setMinimumHeight(38)
    return b


def continue_button(text="Continue", glyph="forward"):
    """The primary 'next step' button: glowing, with the arrow after the text."""
    b = action_button("  " + text, "primary", glyph)
    b.setLayoutDirection(Qt.RightToLeft)
    b.setMinimumWidth(140)
    return b


def back_button(text="Back"):
    return action_button(text, "flat", "back")


def choice_tile(text, glyph=None, subtitle=None):
    """A radio button drawn as a selectable glass tile (QSS: QRadioButton[tile])."""
    from PySide6.QtWidgets import QRadioButton
    rb = QRadioButton(text if not subtitle else f"{text}\n{subtitle}")
    rb.setProperty("tile", "true")
    rb.setCursor(Qt.PointingHandCursor)
    if glyph:
        ic = glyph_icon(glyph, Color.ACCENT, 18)
        if not ic.isNull():
            rb.setIcon(ic)
            rb.setIconSize(QSize(18, 18))
    rb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return rb


_HEADING_GLYPHS = (("sign in", "person"), ("before we start", "settings"), ("credit", "people"),
                   ("history", "history"), ("preview", "list"), ("review", "list"),
                   ("uploading", "upload"), ("finished", "check"), ("choose what", "library"),
                   ("choose", "select_all"), ("select", "select_all"))


def heading(text, subtitle=None, parent=None, glyph=None):
    """A page header: a glowing icon tile, the title, and an optional muted
    subtitle. The glyph is picked from the title's words when not given."""
    wrap = QWidget(parent)
    layout = QHBoxLayout(wrap)
    layout.setContentsMargins(0, 0, 0, 2)
    layout.setSpacing(14)

    # title first: callers use wrap.findChild(QLabel) to reach the title label
    title = QLabel(text)
    title.setProperty("role", "heading")
    title.setWordWrap(True)
    sub = None
    if subtitle:
        sub = QLabel(subtitle)
        sub.setProperty("role", "subheading")
        sub.setWordWrap(True)

    if glyph is None:
        low = (text or "").lower()
        glyph = next((g for key, g in _HEADING_GLYPHS if key in low), "upload")
    if icon_family():
        tile = QFrame()
        tile.setFixedSize(44, 44)
        sr, sg, sb, _sa = theme.GLOW_SECONDARY
        light = theme.is_light_theme()
        tile.setStyleSheet(
            f"QFrame {{ border-radius: 12px; border: 1px solid {theme.accent_rgba(180 if light else 90)};"
            " background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,"
            f" stop:0 {theme.accent_rgba(220 if light else 60)}, stop:1 rgba({sr}, {sg}, {sb}, {130 if light else 34})); }}"
        )
        tl = QVBoxLayout(tile)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(glyph_label(glyph, theme.PRIMARY_TEXT, 20))
        layout.addWidget(tile, 0, Qt.AlignTop)

    col = QVBoxLayout()
    col.setSpacing(2)
    col.addWidget(title)
    if sub is not None:
        col.addWidget(sub)
    layout.addLayout(col, 1)
    return wrap


def section_label(text, parent=None):
    """Small caps-style section label, e.g. 'NETWORK & DEBUGGING'."""
    lbl = QLabel(text.upper(), parent)
    lbl.setProperty("role", "section")
    return lbl


def hint_label(text, parent=None):
    lbl = QLabel(text, parent)
    lbl.setProperty("role", "hint")
    lbl.setWordWrap(True)
    return lbl


class Card(QFrame):
    """A softly elevated container used to group related controls."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("card", "true")
        self._layout = QVBoxLayout(self)
        
        # Increased internal padding to match the softer, borderless aesthetic
        self._layout.setContentsMargins(24, 20, 24, 20) 
        self._layout.setSpacing(12)

        # Glass look comes from QFrame[card="true"] in theme.stylesheet() (translucent
        # fill + hairline border with a brighter top edge). No drop shadow: a shadow
        # effect re-renders everything inside the card through a pixmap on every
        # repaint, which blurs text on scaled screens and costs time on busy tables.

    def layout(self):
        return self._layout

    def addWidget(self, w):
        self._layout.addWidget(w)

    def addLayout(self, l):
        self._layout.addLayout(l)


class Backdrop(QWidget):
    """The window background behind the glass panels: a dark vertical gradient with
    two soft light spots (cyan top right, violet bottom left). Children stay
    transparent (see theme.stylesheet()), so every screen sits on it.

    In a glass window only the light spots are drawn, glass.py fills the rest."""

    def paintEvent(self, _event):
        p = QPainter(self)
        r = self.rect()
        if not glass.is_glass(self):
            g = QLinearGradient(0, 0, 0, r.height())
            g.setColorAt(0, QColor(theme.BACKDROP_TOP))
            g.setColorAt(1, QColor(theme.BACKDROP_BOTTOM))
            p.fillRect(r, g)
        for (cx, cy, rad), rgba in (((r.width() * 0.92, r.height() * 0.02, max(r.width(), 600) * 0.55),
                                     theme.GLOW_CYAN),
                                    ((r.width() * 0.18, r.height() * 1.02, max(r.width(), 600) * 0.5),
                                     theme.GLOW_VIOLET)):
            rg = QRadialGradient(QPointF(cx, cy), rad)
            rg.setColorAt(0, QColor(*rgba))
            rg.setColorAt(1, QColor(rgba[0], rgba[1], rgba[2], 0))
            p.fillRect(r, rg)
        p.end()


def open_centered(window, width, height):
    """Gives a new window this size, or less on a small screen, in the middle of the
    screen the person is working on."""
    active = QApplication.activeWindow()
    screen = active.screen() if active is not None else QGuiApplication.screenAt(QCursor.pos()) or window.screen()
    room, title = screen.availableGeometry(), 32
    width, height = min(width, room.width() - 40), min(height, room.height() - title - 30)
    window.setGeometry(room.x() + (room.width() - width) // 2, room.y() + title + (room.height() - title - height) // 2, width, height)


class Divider(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.HLine)
        self.setFixedHeight(1)
        self.apply_theme_colors()

    def apply_theme_colors(self):
        self.setStyleSheet(f"background-color: {Color.BORDER_SOFT}; border: none;")


class VDivider(QFrame):
    """Vertical counterpart to Divider - a thin vertical rule used to split
    a card into two side-by-side panels (e.g. search/results on the left,
    a preview on the right) instead of stacking them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.VLine)
        self.setFixedWidth(1)
        self.apply_theme_colors()

    def apply_theme_colors(self):
        self.setStyleSheet(f"background-color: {Color.BORDER_SOFT}; border: none;")


class StatusPill(QLabel):
    _MAX_CHARS = 28

    @classmethod
    def _style_for(cls, kind):
        light = theme.is_light_theme()
        styles = {
            "neutral": (Color.BG_HOVER, Color.TEXT_SECONDARY, Color.BORDER),
            "info":    (Color.ACCENT_SOFT, Color.ACCENT, Color.ACCENT_SOFT_BORDER),
            "success": (Color.SUCCESS_SOFT, Color.SUCCESS, "#86efac" if light else "#215c3c"),
            "warning": (Color.WARNING_SOFT, Color.WARNING, "#fcd34d" if light else "#5c4a1a"),
            "danger":  (Color.DANGER_SOFT, Color.DANGER, "#fca5a5" if light else "#5c2c2c"),
            "violet":  (Color.VIOLET_SOFT, Color.VIOLET, Color.VIOLET_SOFT_BORDER),
        }
        return styles.get(kind, styles["neutral"])

    def apply_theme_colors(self):
        self._apply(self._kind)
        self._render()

    def __init__(self, text="", kind="neutral", parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setTextFormat(Qt.RichText)
        self._kind = kind
        self._full_text = text
        self._detail = ""
        self._apply(kind)
        self._style_applied = True
        self._set_display_text(text)

    def _set_display_text(self, text):
        # text is always the plain (no-detail) status string here - the
        # dim byte-count fragment is layered on separately in
        # _render(), so truncation math (_MAX_CHARS) only ever has to
        # reason about plain status text, not markup.
        self._full_text = text
        self._render()

    def _render(self):
        # Truncate against the plain status text alone, so a long
        # detail string (e.g. "1024.00/2048.00MB") can never eat into
        # the status label's own character budget or get counted
        # towards the "..." cutoff.
        if len(self._full_text) > self._MAX_CHARS:
            shown = self._full_text[: self._MAX_CHARS - 1].rstrip() + "\u2026"
            self.setToolTip(self._full_text)
        else:
            shown = self._full_text
            self.setToolTip("")

        shown_html = html.escape(shown)
        if self._detail:
            # Detail (e.g. "20/40MB") rendered in a visibly dimmer color
            # than the pill's own foreground, so it reads as secondary,
            # in-progress information rather than part of the status
            # word itself.
            super().setText(
                f'{shown_html} <span style="color:{Color.TEXT_DISABLED};">'
                f'{html.escape(self._detail)}</span>'
            )
        else:
            super().setText(shown_html)

    def setText(self, text):
        self._set_display_text(text)

    def text(self):
        return self._full_text

    def set_detail(self, detail):
        """Set (or clear, with '' / None) the dim inline fragment shown
        after the status text - e.g. a live '20/40MB' readout while a
        file is uploading. Cleared automatically by set_kind() whenever
        the pill moves to a terminal state (success/danger), since a
        finished or failed row has no "so far" byte count left to show."""
        self._detail = detail or ""
        self._render()

    def detail(self):
        return self._detail

    def _apply(self, kind):
        bg, fg, border = self._style_for(kind)
        self.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
            f"border-radius: 9px; padding: 2px 10px; font-size: 11px; font-weight: 600;"
        )

    def set_kind(self, kind, text=None, detail=None):
        # _apply() rebuilds and reapplies this pill's whole stylesheet,
        # which forces Qt's style engine to reparse + repolish this
        # widget. On a big batch, nearly every tick calls set_kind()
        # with the SAME kind as last time (e.g. "uploading" ->
        # "uploading" with just a new percentage) - restyling on every
        # one of those was pure waste, and with ~150 rows all getting
        # their first tick within the same burst at upload start, that
        # waste compounded into severe native call-stack pressure in
        # Qt's style engine (observed as a Windows stack-overflow crash
        # right at the start of large batches, never at ~20 files).
        # Only reapply the stylesheet when the kind actually changes.
        if kind != self._kind or not self._style_applied:
            self._apply(kind)
            self._style_applied = True
        self._kind = kind
        if kind in ("success", "danger"):
            # Terminal states: the file is done or failed, there's no
            # "so far" byte count left to show, and a stale "40/40MB"
            # sitting next to "Uploaded" would just be visual noise.
            self._detail = ""
        elif detail is not None:
            self._detail = detail
        if text is not None:
            self._full_text = text
        self._render()


class StepBadge(QLabel):
    """A small numbered/labelled pill used in a horizontal progress strip
    ('1 Login  ->  2 Manga  ->  3 Attribution  ->  ...')."""

    def __init__(self, number, text, parent=None):
        super().__init__(parent)
        self.setText(f"{number}")
        self._text = text
        self.number = number
        self._state = "upcoming"
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(24, 24)
        self.set_state("upcoming")

    def apply_theme_colors(self):
        self.set_state(self._state)

    def set_state(self, state):
        # state: 'upcoming' | 'current' | 'done'
        self._state = state
        light = theme.is_light_theme()
        if state == "done":
            done_bg = "rgba(22, 163, 74, 34)" if light else "rgba(74, 222, 128, 40)"
            done_fg = "#166534" if light else "#c9f7da"
            done_bdr = "rgba(22, 163, 74, 150)" if light else "rgba(74, 222, 128, 150)"
            self.setStyleSheet(
                f"background-color: {done_bg}; color: {done_fg}; "
                f"border: 1px solid {done_bdr}; border-radius: 12px; "
                "font-weight: 700; font-size: 11px;"
            )
            self.setText("\u2713")
        elif state == "current":
            r, g, b = theme._hex_to_rgb(Color.ACCENT)
            hr, hg, hb = theme._hex_to_rgb(Color.ACCENT_HOVER)
            self.setStyleSheet(
                "background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                f"stop:0 rgba({r}, {g}, {b}, {235 if light else 120}), stop:1 rgba({r}, {g}, {b}, {195 if light else 55})); "
                f"color: {theme.PRIMARY_TEXT}; border: 1px solid rgba({min(255, hr + 40)}, {min(255, hg + 40)}, {min(255, hb + 40)}, 200); border-radius: 12px; "
                "font-weight: 700; font-size: 11px;"
            )
            self.setText(str(self.number))
        else:
            self.setStyleSheet(
                f"background-color: {theme.GLASS_BG}; color: {Color.TEXT_MUTED}; "
                f"border: 1px solid {theme.GLASS_BORDER}; border-radius: 12px; "
                f"font-weight: 700; font-size: 11px;"
            )
            self.setText(str(self.number))
        glow = self.graphicsEffect()
        if state == "current":
            if glow is None:
                glow = QGraphicsDropShadowEffect(self)
                glow.setBlurRadius(18)
                glow.setOffset(0, 0)
                self.setGraphicsEffect(glow)
            glow.setColor(theme.accent_qcolor(150))
        elif glow is not None:
            glow.setColor(QColor(0, 0, 0, 0))


class StepStrip(QFrame):
    """The window's left sidebar: MangaDot logo, the upload steps as a vertical
    stepper (done = green check, current = glowing cyan, upcoming = muted),
    and a footer with Upload History and the signed-in account.

    API kept from the old top strip: set_current(index), setVisible().
    history_requested and whats_new_requested come from the footer's buttons."""
    STEPS = ["Sign in", "Manga", "Attribution", "Review", "Upload", "Done"]
    HINTS = ["Your MangaDot account", "Folder and series", "Group or scanlator", "Titles and numbers",
             "Sending chapters", "Summary"]
    history_requested = Signal()
    whats_new_requested = Signal()
    WIDE, COMPACT = 236, 72

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(self.WIDE)
        self.compact = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 18, 14, 14)
        outer.setSpacing(4)

        logo = Path(__file__).resolve().parent.parent / "assets" / "mangadotnet-purple.svg"
        self._brand = QWidget()
        brow = QHBoxLayout(self._brand)
        brow.setContentsMargins(6, 0, 0, 0)
        if logo.is_file():
            brand = QSvgWidget(str(logo))
            size = brand.renderer().defaultSize()
            h = 26
            w = int(size.width() * h / size.height()) if size.height() > 0 else 130
            brand.setFixedSize(min(w, 160), h)
            brand.setStyleSheet("background: transparent;")
            brow.addWidget(brand)
        brow.addStretch(1)
        outer.addWidget(self._brand)
        self._brand_sub = QLabel("UPLOADER")
        self._brand_sub.setProperty("role", "section")
        self._brand_sub.setContentsMargins(8, 2, 0, 14)
        outer.addWidget(self._brand_sub)

        self._badges = []
        self._connectors = []
        self._rows = []
        for i, name in enumerate(self.STEPS):
            row = QFrame()
            row.setObjectName("stepRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(12)
            badge = StepBadge(i + 1, name)
            texts = QVBoxLayout()
            texts.setSpacing(0)
            label = QLabel(name)
            hint = QLabel(self.HINTS[i])
            hint.setStyleSheet(f"color: {Color.TEXT_MUTED}; font-size: 11px; background: transparent;")
            texts.addWidget(label)
            texts.addWidget(hint)
            rl.addWidget(badge, 0, Qt.AlignVCenter)
            rl.addLayout(texts, 1)
            row.setToolTip(f"{name}: {self.HINTS[i]}")
            outer.addWidget(row)
            self._badges.append((badge, label))
            self._rows.append((row, label, hint))
            if i < len(self.STEPS) - 1:
                conn = QFrame()
                conn.setFixedSize(2, 10)
                holder = QHBoxLayout()
                holder.setContentsMargins(31, 0, 0, 0)
                holder.addWidget(conn)
                holder.addStretch(1)
                outer.addLayout(holder)
                self._connectors.append(conn)
        outer.addStretch(1)

        self.whats_new_button = self._footer_button("What's new", "info", "The newest release and the changelog")
        self.whats_new_button.clicked.connect(self.whats_new_requested)
        outer.addWidget(self.whats_new_button)

        # My uploads (series history + reminders), with a count of due reminders
        self._history_row = QHBoxLayout()
        self._history_row.setContentsMargins(0, 0, 0, 0)
        self._history_row.setSpacing(4)
        self.history_button = self._footer_button("My uploads", "library", "Your uploaded series and upload reminders")
        self.history_button.clicked.connect(self.history_requested)
        self._history_row.addWidget(self.history_button, 1)
        self.due_badge = QLabel("")
        self.due_badge.setAlignment(Qt.AlignCenter)
        self.due_badge.setMinimumWidth(18)
        self.due_badge.setFixedHeight(20)
        self.due_badge.setStyleSheet(
            f"background-color: {Color.WARNING}; color: #1a1300; border-radius: 10px;"
            " font-size: 11px; font-weight: 700; padding: 0 6px;")
        self.due_badge.setVisible(False)
        self._history_row.addWidget(self.due_badge, 0, Qt.AlignVCenter)
        outer.addLayout(self._history_row)

        self.account = QLabel("")
        self.account.setWordWrap(True)
        self.account.setStyleSheet(
            f"background-color: {theme.GLASS_BG}; border: 1px solid {theme.GLASS_BORDER}; border-radius: 10px;"
            f" padding: 8px 10px; color: {Color.TEXT_SECONDARY}; font-size: 12px;")
        self.account.hide()
        outer.addWidget(self.account)
        self.set_current(0)

    @staticmethod
    def _footer_button(text, glyph, tooltip):
        button = QPushButton(text)
        button.setProperty("variant", "flat")
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tooltip)
        ic = glyph_icon(glyph, Color.TEXT_SECONDARY, 16)
        if not ic.isNull():
            button.setIcon(ic)
        button.setStyleSheet("text-align: left; padding-left: 12px;")
        return button

    def apply_theme_colors(self):
        self.set_current(getattr(self, "_current_index", 0))
        if hasattr(self, "account"):
            color = Color.WARNING if getattr(self, "_account_warn", False) else Color.TEXT_SECONDARY
            self.account.setStyleSheet(
                f"background-color: {theme.GLASS_BG}; border: 1px solid {theme.GLASS_BORDER}; border-radius: 10px;"
                f" padding: 8px 10px; color: {color}; font-size: 12px;"
            )

    def set_account(self, text, warn=False):
        """Who is signed in (or 'Dry run - nothing is uploaded'), under the steps."""
        self._account_warn = bool(warn)
        self.account.setText(text)
        color = Color.WARNING if warn else Color.TEXT_SECONDARY
        self.account.setStyleSheet(
            f"background-color: {theme.GLASS_BG}; border: 1px solid {theme.GLASS_BORDER}; border-radius: 10px;"
            f" padding: 8px 10px; color: {color}; font-size: 12px;")
        self.account.setVisible(bool(text) and not self.compact)

    def set_due_count(self, count):
        """How many upload reminders are due (hidden at 0)."""
        self.due_badge.setText(str(count) if count else "")
        self.due_badge.setVisible(bool(count))
        self.due_badge.setToolTip(f"{count} upload reminder{'s' if count != 1 else ''} due" if count else "")

    def set_compact(self, compact):
        """Badges only, for narrow windows (the page gets the room)."""
        if compact == self.compact:
            return
        self.compact = compact
        self.setFixedWidth(self.COMPACT if compact else self.WIDE)
        self._brand.setVisible(not compact)
        self._brand_sub.setVisible(not compact)
        for row, label, hint in self._rows:
            label.setVisible(not compact)
            hint.setVisible(not compact)
        for button, text in ((self.whats_new_button, "What's new"), (self.history_button, "My uploads")):
            button.setText("" if compact else text)
            button.setStyleSheet(
                "text-align: center; padding: 4px;" if compact else "text-align: left; padding-left: 12px;"
            )
        self._history_row.setSpacing(2 if compact else 4)
        self.due_badge.setStyleSheet(
            f"background-color: {Color.WARNING}; color: #1a1300; border-radius: 9px;"
            + (" font-size: 10px; font-weight: 700; padding: 0 4px;" if compact
               else " font-size: 11px; font-weight: 700; padding: 0 6px;")
        )
        self.account.setVisible(bool(self.account.text()) and not compact)

    def set_current(self, index):
        self._current_index = index
        light = theme.is_light_theme()
        for i, (badge, label) in enumerate(self._badges):
            row = self._rows[i][0]
            if i < index:
                badge.set_state("done")
                label.setStyleSheet(f"color: {Color.TEXT_SECONDARY}; font-size: 13px; font-weight: 600;"
                                    " background: transparent;")
                row.setStyleSheet("QFrame#stepRow { background: transparent; border: none; }")
            elif i == index:
                badge.set_state("current")
                label.setStyleSheet(f"color: {Color.TEXT_BRIGHT}; font-size: 13px; font-weight: 700;"
                                    " background: transparent;")
                row.setStyleSheet(
                    f"QFrame#stepRow {{ border-radius: 12px; border: 1px solid {theme.accent_rgba(120 if light else 90)};"
                    " background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
                    f" stop:0 {theme.accent_rgba(45 if light else 55)}, stop:1 {theme.accent_rgba(10)}); }}"
                )
            else:
                badge.set_state("upcoming")
                label.setStyleSheet(f"color: {Color.TEXT_MUTED}; font-size: 13px; font-weight: 600;"
                                    " background: transparent;")
                row.setStyleSheet("QFrame#stepRow { background: transparent; border: none; }")
        for i, conn in enumerate(self._connectors):
            done_conn = "rgba(22, 163, 74, 150)" if light else "rgba(74, 222, 128, 150)"
            color = done_conn if i < index else theme.GLASS_BORDER
            conn.setStyleSheet(f"background-color: {color}; border-radius: 1px;")


class EmptyState(QWidget):
    """A centred placeholder: an icon (a GLYPHS name, or any text such as an
    emoji), a title and a muted line of help."""

    def __init__(self, icon="", title="Nothing here yet", subtitle="", parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(6)

        if icon in GLYPHS:
            if icon_family():
                icon_lbl = glyph_tile(icon, Color.ACCENT, 26, 58, round_=True)
                layout.addWidget(icon_lbl, 0, Qt.AlignHCenter)
        elif icon:
            icon_lbl = QLabel(icon)
            icon_lbl.setAlignment(Qt.AlignCenter)
            icon_lbl.setStyleSheet("font-size: 32px;")
            layout.addWidget(icon_lbl)

        self.title_label = QLabel(title)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(f"color: {Color.TEXT_SECONDARY}; font-weight: 600; font-size: 13px;")
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setAlignment(Qt.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setStyleSheet(f"color: {Color.TEXT_MUTED}; font-size: 11px;")
        self.subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_label)

    def set_text(self, title, subtitle=""):
        self.title_label.setText(title)
        self.subtitle_label.setText(subtitle)
        self.subtitle_label.setVisible(bool(subtitle))


class TitledCard(QGroupBox):
    """A glass card with an accent caption (the look comes from QGroupBox in
    theme.stylesheet(): translucent fill, hairline border, bright top edge)."""

    def __init__(self, title, object_name, parent=None):
        super().__init__(title.upper(), parent)
        self.setObjectName(object_name)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)

    def layout(self):
        return self._layout

    def addWidget(self, w):
        self._layout.addWidget(w)

    def addLayout(self, l):
        self._layout.addLayout(l)


class ResponsiveRow(QWidget):
    """Puts its widgets side by side while it is at least `breakpoint` px wide
    and stacks them when it is narrower, so nothing runs off the window."""

    def __init__(self, breakpoint=860, spacing=12, parent=None):
        super().__init__(parent)
        self._breakpoint = breakpoint
        self._box = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(spacing)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def addWidget(self, widget, stretch=1):
        self._box.addWidget(widget, stretch)

    def is_stacked(self):
        return self._box.direction() == QBoxLayout.TopToBottom

    def _stacked_height(self, use_min=False):
        heights = []
        for i in range(self._box.count()):
            w = self._box.itemAt(i).widget()
            if w is not None and not w.isHidden():
                heights.append((w.minimumSizeHint() if use_min else w.sizeHint()).height())
        if not heights:
            return 0
        return sum(heights) + self._box.spacing() * (len(heights) - 1)

    def resizeEvent(self, event):
        direction = (QBoxLayout.LeftToRight if event.size().width() >= self._breakpoint
                     else QBoxLayout.TopToBottom)
        if self._box.direction() != direction:
            self._box.setDirection(direction)
            self._box.invalidate()
            self.updateGeometry()
        super().resizeEvent(event)

    def sizeHint(self):
        sup = super().sizeHint()
        if self.is_stacked():
            return QSize(sup.width(), self._stacked_height(use_min=False))
        return sup

    def minimumSizeHint(self):
        w = 0
        for i in range(self._box.count()):
            widget = self._box.itemAt(i).widget()
            if widget is not None and not widget.isHidden():
                w = max(w, widget.minimumSizeHint().width())
        h = self._stacked_height(use_min=False) if self.is_stacked() else super().minimumSizeHint().height()
        return QSize(w, h)


class FooterBar(QFrame):
    """The glass bar along the bottom of a screen: a muted note on the left,
    the screen's main buttons on the right."""

    def __init__(self, note="", parent=None):
        super().__init__(parent)
        self.setProperty("glass", "true")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(16, 8, 10, 8)
        self._row.setSpacing(10)
        self.note = QLabel(note)
        self.note.setProperty("role", "muted")
        self.note.setWordWrap(True)
        self.note.setMinimumWidth(0)
        self._row.addWidget(self.note, 1)

    def addWidget(self, widget):
        self._row.addWidget(widget, 0, Qt.AlignVCenter)

    def add_left(self, widget):
        """Put a widget before the note (e.g. Back or Cancel)."""
        self._row.insertWidget(self._row.indexOf(self.note), widget, 0, Qt.AlignVCenter)


class SegmentedToggle(QWidget):
    """Compact multi-option toggle rendered as a single pill-shaped strip
    with one highlighted segment - e.g. 'Chapter #' / 'Upload time' for
    the upload table's sort mode. Deliberately not a QButtonGroup of
    separate QPushButtons: those'd need per-button style juggling to
    look like one continuous control, where this just draws N adjacent
    QToolButtons inside a single bordered QFrame and lets each one's
    :checked state (via setCheckable/setChecked, one-exclusive by hand)
    carry the active-segment styling.

    options: list of (value, label) pairs. value is whatever's passed
    to changed(value) and current(); label is the button text.
    """
    changed = Signal(object)

    def __init__(self, options, current=None, parent=None):
        super().__init__(parent)
        self._options = options
        self._current = current if current is not None else options[0][0]
        self._buttons = {}
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        frame = QFrame()
        frame.setObjectName("segmentedToggle")
        self._frame = frame
        self._apply_frame_style()
        row = QHBoxLayout(frame)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)

        for value, label in options:
            btn = QToolButton()
            btn.setText(label)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setAutoRaise(True)
            btn.clicked.connect(lambda _checked, v=value: self._select(v))
            row.addWidget(btn)
            self._buttons[value] = btn

        outer.addWidget(frame)
        self._refresh_styles()
        self.setMinimumHeight(max(28, self.sizeHint().height()))

    def _apply_frame_style(self):
        self._frame.setStyleSheet(
            f"QFrame#segmentedToggle {{ background-color: {theme.INPUT_BG}; "
            f"border: 1px solid {theme.GLASS_BORDER}; border-radius: 10px; }}"
        )

    def apply_theme_colors(self):
        self._apply_frame_style()
        self._refresh_styles()

    def minimumSizeHint(self):
        return self.sizeHint()

    def _refresh_styles(self):
        for value, btn in self._buttons.items():
            active = value == self._current
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    f"QToolButton {{ background-color: {Color.ACCENT_SOFT}; "
                    f"color: {Color.ACCENT}; border: none; border-radius: 6px; "
                    f"padding: 4px 10px; font-size: 11px; font-weight: 600; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QToolButton {{ background-color: transparent; "
                    f"color: {Color.TEXT_SECONDARY}; border: none; border-radius: 6px; "
                    f"padding: 4px 10px; font-size: 11px; font-weight: 600; }}"
                    f"QToolButton:hover {{ color: {Color.TEXT_PRIMARY}; }}"
                )

    def _select(self, value):
        if value == self._current:
            # Clicking the already-active segment shouldn't re-emit
            # changed() - nothing actually changed, and callers that
            # rebuild the table on every changed() signal would do a
            # pointless relayout.
            self._refresh_styles()
            return
        self._current = value
        self._refresh_styles()
        self.changed.emit(value)

    def current(self):
        return self._current

    def set_current(self, value):
        if value == self._current:
            return
        self._current = value
        self._refresh_styles()


class StatCard(QFrame):
    """One clickable KPI tile ('119 DONE' etc). Clicking toggles this
    card as the active status filter for the upload table (see
    UploadProgressScreen._on_stat_card_clicked): clicking an inactive
    card filters the table down to just that status; clicking the
    already-active card clears the filter back to All. set_active()
    only ever changes the border/background - the label and value text
    are untouched, so a card can be re-styled as active/inactive at any
    time without losing whatever count set_value() last drew there."""
    clicked = Signal()

    def __init__(self, value="-", label="", kind="neutral", parent=None, glyph=None, clickable=True):
        super().__init__(parent)
        self.setProperty("card", "true")
        self.setObjectName("statCard")
        self._kind = kind
        self._active = False
        if clickable:
            self.setCursor(Qt.PointingHandCursor)
        self._apply_frame_style()

        color = {
            "success": Color.SUCCESS,
            "danger": Color.DANGER,
            "warning": Color.WARNING,
            "accent": Color.ACCENT,
        }.get(kind, Color.TEXT_PRIMARY)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)
        if glyph and icon_family():
            outer.addWidget(glyph_tile(glyph, color, 16, 34, round_=True), 0, Qt.AlignVCenter)
        layout = QVBoxLayout()
        layout.setSpacing(1)
        outer.addLayout(layout, 1)

        self.value_label = QLabel(value)
        self.value_label.setStyleSheet(f"color: {color}; font-size: 22px; font-weight: 700;")
        layout.addWidget(self.value_label)

        self.caption_label = QLabel(label.upper())
        self.caption_label.setMinimumWidth(0)
        self.caption_label.setStyleSheet(
            f"color: {Color.TEXT_MUTED}; font-size: 10px; font-weight: 600; letter-spacing: 0.5px;"
        )
        layout.addWidget(self.caption_label)

    def _kind_color(self):
        return {
            "success": Color.SUCCESS,
            "danger": Color.DANGER,
            "warning": Color.WARNING,
            "accent": Color.ACCENT,
        }.get(self._kind, Color.TEXT_PRIMARY)

    def apply_theme_colors(self):
        color = self._kind_color()
        self.value_label.setStyleSheet(f"color: {color}; font-size: 22px; font-weight: 700;")
        self.caption_label.setStyleSheet(
            f"color: {Color.TEXT_MUTED}; font-size: 10px; font-weight: 600; letter-spacing: 0.5px;"
        )
        self._apply_frame_style()

    def _apply_frame_style(self):
        if self._active:
            self.setStyleSheet(
                f"QFrame#statCard {{ background-color: {theme.accent_rgba(32)}; "
                f"border: 1px solid {Color.ACCENT}; border-radius: 14px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#statCard {{ background-color: {theme.GLASS_PANEL}; "
                f"border: 1px solid {theme.GLASS_BORDER}; border-top: 1px solid {theme.GLASS_HILITE}; "
                f"border-radius: 14px; }}"
            )

    def set_value(self, value):
        self.value_label.setText(str(value))

    def set_active(self, active: bool):
        if active == self._active:
            return
        self._active = active
        self._apply_frame_style()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class _AvatarWorker(QObject):
    finished = Signal(object)
    
    def __init__(self, url, session=None):
        super().__init__()
        self.url = url
        self.session = session
        
    def run(self):
        data = net.fetch_image_bytes(self.session, self.url)
        self.finished.emit(data)


class ProfileCardWidget(QFrame):
    profile_ready = Signal()  
    _AVATAR_SIZE = 72

    def __init__(self, profile=None, fallback_username="", session=None, parent=None):
        super().__init__(parent)
        self.session = session 
        self.setProperty("card", "true")
        self.setObjectName("profileCard")
        self.apply_theme_colors()
        self.setMaximumWidth(640)
        self._avatar_thread = None
        self._avatar_worker = None
        self._fallback_username = fallback_username

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)

        top_row = QHBoxLayout()
        top_row.setSpacing(14)

    def apply_theme_colors(self):
        self.setStyleSheet(
            f"QFrame#profileCard {{ background-color: {theme.accent_rgba(20)}; "
            f"border: 2px solid {Color.ACCENT_SOFT_BORDER}; border-radius: {theme.RADIUS_MD}px; }}"
        )

        self.avatar_label = QLabel()
        self.avatar_label.setFixedSize(self._AVATAR_SIZE, self._AVATAR_SIZE)
        self.avatar_label.setAlignment(Qt.AlignCenter)
        self.avatar_label.setStyleSheet(
            f"background-color: {Color.BG_HOVER}; border-radius: {self._AVATAR_SIZE // 2}px;"
        )
        top_row.addWidget(self.avatar_label)

        name_col = QVBoxLayout()
        name_col.setSpacing(4)

        self.name_label = QLabel(fallback_username or "Loading profile\u2026")
        self.name_label.setStyleSheet(
            f"color: {Color.TEXT_PRIMARY}; font-size: 18px; font-weight: 700;"
        )
        name_col.addWidget(self.name_label)

        self.role_pill = StatusPill("", "violet")
        self.role_pill.setVisible(False)
        name_col.addWidget(self.role_pill, alignment=Qt.AlignLeft)

        top_row.addLayout(name_col, 1)
        top_row.setAlignment(Qt.AlignVCenter)
        layout.addLayout(top_row)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)
        self.tracked_stat = StatCard("-", "Tracked")
        self.chapters_stat = StatCard("-", "Chapters Read")
        self.completed_stat = StatCard("-", "Completed")
        self.streak_stat = StatCard("-", "Streak")
        for card in (self.tracked_stat, self.chapters_stat, self.completed_stat, self.streak_stat):
            stats_row.addWidget(card)
        layout.addLayout(stats_row)

        self.fallback_hint = hint_label(
            "Signed in, but couldn't load your profile details right now. "
            "You can still continue."
        )
        self.fallback_hint.setVisible(False)
        layout.addWidget(self.fallback_hint)

        if profile:
            self.set_profile(profile)

    def set_fetch_failed(self):
        self.name_label.setText(self._fallback_username or "")
        self.fallback_hint.setVisible(True)
        self.profile_ready.emit()

    def set_profile(self, profile):
        """profile: dict shaped like net.fetch_profile_stats()'s return value."""
        display_name = profile.get("display_name") or profile.get("username") or ""
        self.name_label.setText(display_name)

        role = profile.get("role") or ""
        if role:
            level = profile.get("level")
            self.role_pill.setText(f"{role} \u00b7 Lv {level}" if level is not None else role)
            self.role_pill.setVisible(True)
        else:
            self.role_pill.setVisible(False)

        self.tracked_stat.set_value(profile.get("manga_tracked", 0))
        self.chapters_stat.set_value(profile.get("chapters_read", 0))
        self.completed_stat.set_value(profile.get("manga_completed", 0))
        self.streak_stat.set_value(profile.get("streak", 0))
        self.profile_ready.emit()

        avatar_url = profile.get("avatar_url")
        if avatar_url:
            self._load_avatar(avatar_url)

    def _load_avatar(self, url):
        worker = _AvatarWorker(url, session=self.session)
        self._avatar_thread, self._avatar_worker = workers.run_worker(
            worker, on_finished=self._on_avatar_loaded
        )

    def stop_background_work(self):
        if self._avatar_thread is not None and thread_is_running(self._avatar_thread):
            self._avatar_thread.quit()
            self._avatar_thread.wait(2000)

    def _on_avatar_loaded(self, data):
        if data:
            pixmap = QPixmap()
            if pixmap.loadFromData(data) and not pixmap.isNull():
                self.avatar_label.setPixmap(circular_pixmap(pixmap, self._AVATAR_SIZE))


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    return widget


def make_primary(button):
    button.setProperty("variant", "primary")
    return _repolish(button)


def make_danger(button):
    button.setProperty("variant", "danger")
    return _repolish(button)


def make_flat(button):
    button.setProperty("variant", "flat")
    return _repolish(button)


def make_flat_link(button, color=None, hover_color=None, bold=False):
    """A borderless, background-less text-only button - the 'Dry Run' look.

    Used directly for Dry Run (crimson) and as the new standing style for
    every Continue button going forward (default flat color, bold=True).
    Pass color/hover_color to override the default flat text color (e.g.
    crimson for Dry Run).
    """
    text_color = color or Color.TEXT_SECONDARY
    hover = hover_color or Color.TEXT_PRIMARY
    weight = 700 if bold else 600
    button.setCursor(Qt.PointingHandCursor)
    button.setStyleSheet(f"""
        QPushButton {{
            background: transparent;
            border: none;
            color: {text_color};
            padding: 6px 10px;
            font-weight: {weight};
        }}
        QPushButton:hover {{
            color: {hover};
        }}
        QPushButton:disabled {{
            color: {Color.TEXT_DISABLED};
        }}
    """)
    return button


# ==============================================================================
# Icon buttons — small SVG-glyph controls (pause / resume / cancel / etc.)
# with a hover-only tooltip and no permanent text label. Used for both the
# global upload-screen controls and per-row controls, so it lives here
# rather than in upload_progress_screen.py - any screen needing a compact
# icon-only action button should reuse this instead of hand-rolling one.
# ==============================================================================

# Raw SVG source per glyph, using `currentColor` so a single string can be
# recolored per-state (normal/hover/disabled) just by changing the fill
# passed to _svg_icon() - no need for multiple copies of each path.
_ICON_PATHS = {
    # Pause: two vertical bars
    "pause": '<path d="M8 5h3v14H8zM13 5h3v14h-3z"/>',
    # Resume/play: right-pointing triangle
    "resume": '<path d="M8 5l11 7-11 7z"/>',
    # Cancel/stop: filled square
    "cancel": '<path d="M6 6h12v12H6z"/>',
    # Chevron used for compact menu triggers (row action button)
    "more": '<path d="M12 7a1.6 1.6 0 110-3.2A1.6 1.6 0 0112 7zm0 6.6a1.6 1.6 0 110-3.2 1.6 1.6 0 010 3.2zM12 20.2a1.6 1.6 0 110-3.2 1.6 1.6 0 010 3.2z"/>',
}


def _svg_icon(name, color, size=18):
    """Renders one of _ICON_PATHS into a QIcon tinted with `color`, at
    `size`x`size` px. Rebuilt on demand rather than cached, since these
    are tiny and only re-rendered when a button's enabled/hover state
    actually changes (a handful of times per session, not per frame)."""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'width="{size}" height="{size}" fill="{color}">{_ICON_PATHS[name]}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return QIcon(pixmap)


class IconButton(QToolButton):
    """A small, borderless, circular icon-only button - SVG glyph, no
    visible text, with the label shown only as a hover tooltip. Used for
    Pause/Resume/Cancel wherever a full text QPushButton would be too
    heavy (the global upload-screen action row, and per-row controls in
    the upload table).

    kind selects both the SVG glyph (from _ICON_PATHS) and the tint:
    'pause'/'resume' use the accent cyan, 'cancel' uses danger red, so a
    cancel button always reads as destructive at a glance without extra
    styling at each call site.
    """

    @classmethod
    def _tint_for(cls, kind):
        return {
            "pause":  (Color.ACCENT, Color.ACCENT_HOVER),
            "resume": (Color.ACCENT, Color.ACCENT_HOVER),
            "cancel": (Color.DANGER, "#ff8a8a"),
            "more":   (Color.TEXT_SECONDARY, Color.TEXT_PRIMARY),
        }.get(kind, (Color.TEXT_SECONDARY, Color.TEXT_PRIMARY))

    def __init__(self, kind, tooltip, size=32, icon_size=16, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._size = size
        self._icon_size = icon_size
        self.setToolTip(tooltip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(size, size)
        self.setIconSize(QSize(icon_size, icon_size))
        self.setAutoRaise(True)
        self.apply_theme_colors()

    def apply_theme_colors(self):
        self._refresh_icon()
        self.setStyleSheet(f"""
            QToolButton {{
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: {self._size // 2}px;
            }}
            QToolButton:hover {{
                background-color: {Color.BG_HOVER};
                border: 1px solid {Color.BORDER};
            }}
            QToolButton:pressed {{
                background-color: {Color.BG_PRESSED};
            }}
            QToolButton:disabled {{
                background-color: transparent;
            }}
        """)

    def _refresh_icon(self):
        normal, _hover = self._tint_for(self._kind)
        color = normal if self.isEnabled() else Color.TEXT_DISABLED
        self.setIcon(_svg_icon(self._kind, color, size=self._icon_size))

    def setEnabled(self, enabled):
        super().setEnabled(enabled)
        self._refresh_icon()

    def set_kind(self, kind, tooltip=None):
        """Swaps the glyph/tint in place - used to turn a row's Pause
        button into a Resume button (same slot in the layout) once that
        file reports paused, instead of swapping widgets."""
        self._kind = kind
        if tooltip is not None:
            self.setToolTip(tooltip)
        self._refresh_icon()


class GlassBox(QFrame):
    """The bordered, translucent-tinted panel originally built for the Dry
    Run callout - a QFrame with an rgba background tint and a 2px solid
    border, corners rounded at RADIUS_MD. Reused for any button that should
    sit inside this same box shape (Dry Run in crimson, Continue in cyan),
    with only the tint/border color swapped between call sites so the two
    boxes read as a matched pair rather than two different components.
    """

    def __init__(self, tint_rgba, border_color, parent=None):
        super().__init__(parent)
        self.setObjectName("glassBox")
        self.setStyleSheet(f"""
            QFrame#glassBox {{
                background-color: {tint_rgba};
                border: 2px solid {border_color};
                border-radius: {theme.RADIUS_MD}px;
            }}
        """)


def circular_pixmap(source: QPixmap, size: int) -> QPixmap:
    """Returns a circular-cropped copy of source, scaled to size x size."""
    scaled = source.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    result = QPixmap(size, size)
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    path_rect = result.rect()
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addEllipse(0, 0, size, size)
    painter.setClipPath(path)
    x = (size - scaled.width()) // 2
    y = (size - scaled.height()) // 2
    painter.drawPixmap(x, y, scaled)
    painter.end()
    return result

def attach_combo_dots_overlay(combo):
    """Injects the custom cyan dots overlay to fix the invisible arrow bug."""
    dots = QLabel("\u22ef", combo)
    dots.setAttribute(Qt.WA_TransparentForMouseEvents)
    dots.setAlignment(Qt.AlignCenter)
    dots.setStyleSheet(
        f"color: {Color.ACCENT}; background: transparent; font-size: 15px; font-weight: 700;"
    )

    def _position_dots():
        w = combo.width()
        h = combo.height()
        dots.setFixedSize(28, h)
        dots.move(w - 28, 0)
        dots.show()
        dots.raise_()

    class _ComboResizeFilter(QObject):
        def eventFilter(_self, watched, event):
            if event.type() in (event.Type.Resize, event.Type.Show, event.Type.Polish):
                _position_dots()
            return False

    resize_filter = _ComboResizeFilter(combo)
    combo._dots_resize_filter = resize_filter
    combo.installEventFilter(resize_filter)
    _position_dots()
    return dots


# ==============================================================================
# Animated (WebP/GIF) image support
# ==============================================================================

def _looks_animated(data: bytes) -> bool:
    """Cheap sniff for whether raw image bytes are an animated WebP or GIF,
    without fully decoding them first. Static images (a plain PNG-in-WebP
    frame, a JPEG, etc.) should never pay for a QMovie - a QPixmap is both
    cheaper and doesn't leave a running timer around.
    """
    if not data:
        return False
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        # An animated WebP carries an 'ANIM' chunk in its RIFF container.
        return b"ANIM" in data[:200] or b"ANIM" in data
    if data[:6] in (b"GIF87a", b"GIF89a"):
        # Multiple Image Descriptor blocks (0x2C) => more than one frame.
        return data.count(b"\x2c") > 1
    return False


class AnimatedImageLabel(QLabel):
    """A QLabel that plays animated WebP/GIF bytes via QMovie, and falls
    back to a plain QPixmap for static images. Supports an optional
    rounded-rect (or fully circular) clip mask applied every frame.

    This exists because the site's avatars and cover photos can be
    animated WebPs, and Qt's default pixmap loading only ever shows the
    first frame - QMovie is Qt's actual animation driver and (confirmed
    on this PySide6 build) supports both 'gif' and 'webp'.
    """

    def __init__(self, width: int, height: int, radius: int = 0, parent=None):
        super().__init__(parent)
        self._w = width
        self._h = height
        self._radius = radius  # 0 = square corners, width//2 with width==height = circle
        self._movie = None
        self._raw_frame = None
        self.setFixedSize(width, height)
        self.setAlignment(Qt.AlignCenter)
        self.setScaledContents(False)

    def set_radius(self, radius: int):
        self._radius = radius
        if self._raw_frame is not None:
            self._apply_frame(self._raw_frame)

    def set_target_size(self, width: int, height: int):
        """Update the size frames are scaled/cropped into, and re-render
        the current frame at the new size. setFixedSize() alone only
        changes the widget's on-screen size - it does NOT change what
        size _apply_frame() scales into, so without this a resized label
        keeps rendering into whatever size it was constructed with.
        """
        if width <= 0 or height <= 0:
            return
        self._w = width
        self._h = height
        self.setFixedSize(width, height)
        if self._raw_frame is not None:
            self._apply_frame(self._raw_frame)

    def set_bytes(self, data: bytes):
        """Load new image bytes, animated or static."""
        self._stop_movie()

        if not data:
            self.clear()
            self._raw_frame = None
            return

        if _looks_animated(data):
            movie = QMovie(self)
            fmt = b"WEBP" if data[:4] == b"RIFF" else b"GIF"
            movie.setFormat(fmt)
            self._movie_buffer = QByteArray(data)  # keep alive - QMovie doesn't own it
            self._qbuffer = QBuffer(self._movie_buffer)
            self._qbuffer.open(QBuffer.ReadOnly)
            movie.setDevice(self._qbuffer)
            movie.setCacheMode(QMovie.CacheAll)
            # isValid() alone isn't enough - it can return True for data
            # QMovie recognizes the container/header of but can't actually
            # decode any frames from (confirmed: truncated/corrupt WebP
            # bytes come back isValid()=True, frameCount()=0). A movie
            # with zero frames would just show nothing while silently
            # "succeeding", so frameCount() > 0 is the real check.
            if movie.isValid() and movie.frameCount() != 0:
                self._movie = movie
                movie.frameChanged.connect(self._on_frame_changed)
                movie.start()
                logging.debug(
                    "AnimatedImageLabel: playing %s animation, %d bytes, %d frame(s)",
                    fmt.decode(), len(data), movie.frameCount(),
                )
                return
            # QMovie rejected the data, or accepted it but found no
            # frames - log why, then fall through to the static-image
            # path as a best-effort fallback (it'll only show frame 1,
            # but that's better than nothing).
            logging.warning(
                "AnimatedImageLabel: QMovie could not play %s data (%d bytes) - "
                "valid=%s frameCount=%d error=%s; falling back to static frame",
                fmt.decode(), len(data), movie.isValid(), movie.frameCount(),
                movie.lastErrorString(),
            )

        pixmap = QPixmap()
        if pixmap.loadFromData(data) and not pixmap.isNull():
            self._apply_frame(pixmap)
        else:
            logging.warning(
                "AnimatedImageLabel: QPixmap could not decode %d bytes "
                "(header=%r) - leaving label blank",
                len(data), data[:16],
            )
            self.clear()

    def _on_frame_changed(self, _frame_index):
        if self._movie is not None:
            self._apply_frame(self._movie.currentPixmap())

    def _apply_frame(self, pixmap: QPixmap):
        self._raw_frame = pixmap
        scaled = pixmap.scaled(
            self._w, self._h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
        )
        if self._radius <= 0:
            # Center-crop to exact size with square corners.
            result = QPixmap(self._w, self._h)
            result.fill(Qt.transparent)
            painter = QPainter(result)
            painter.setRenderHint(QPainter.Antialiasing)
            x = (self._w - scaled.width()) // 2
            y = (self._h - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            painter.end()
            self.setPixmap(result)
            return

        result = QPixmap(self._w, self._h)
        result.fill(Qt.transparent)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(0, 0, self._w, self._h, self._radius, self._radius)
        painter.setClipPath(path)
        x = (self._w - scaled.width()) // 2
        y = (self._h - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)
        painter.end()
        self.setPixmap(result)

    def _stop_movie(self):
        if self._movie is not None:
            if shiboken6.isValid(self._movie):
                self._movie.stop()
                try:
                    self._movie.frameChanged.disconnect(self._on_frame_changed)
                except RuntimeError:
                    pass
                self._movie.deleteLater()
            self._movie = None

    def stop(self):
        self._stop_movie()


class _BannerImageWorker(QObject):
    """Fetches avatar + cover bytes off the UI thread.

    Runs both fetches concurrently (two threads) rather than one after
    the other, and emits each image's signal the moment THAT fetch
    finishes rather than waiting for both - avatar and cover are
    independent images from independent URLs, so there's no reason a
    slow cover fetch should hold up an avatar that already arrived (or
    vice versa). Previously this fetched avatar_bytes then cover_bytes
    sequentially and only emitted once, at the end, with both - on the
    sign-in screen that showed up as the whole profile card's text
    rendering immediately (see set_profile) while the avatar and cover
    both stayed blank for however long the SLOWER of the two images
    took, even if the other had already downloaded."""
    avatar_ready = Signal(object)
    cover_ready = Signal(object)
    finished = Signal()  # no payload - run_worker's thread-teardown wiring needs this

    def __init__(self, avatar_url, cover_url, session=None):
        super().__init__()
        self.avatar_url = avatar_url
        self.cover_url = cover_url
        self.session = session
        self._aborted = threading.Event()

    def abort(self):
        self._aborted.set()

    def run(self):
        threads = []
        if self.avatar_url:
            t = threading.Thread(target=self._fetch_and_emit, args=(self.avatar_url, self.avatar_ready), daemon=True)
            t.start()
            threads.append(t)
        if self.cover_url:
            t = threading.Thread(target=self._fetch_and_emit, args=(self.cover_url, self.cover_ready), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        if not self._aborted.is_set() and shiboken6.isValid(self):
            self.finished.emit()

    def _fetch_and_emit(self, url, signal):
        if self._aborted.is_set():
            return
        data = net.fetch_image_bytes(self.session, url)
        if not self._aborted.is_set() and shiboken6.isValid(self):
            signal.emit(data)


class ProfileBannerWidget(QFrame):
    """Full-bleed profile banner matching the site's own profile header:
    a cover photo (animation-capable) filling the whole widget, a dark
    gradient fade toward the bottom, and the avatar/name/stats/bio laid
    over it in the site's own arrangement.

    This is a separate widget from ProfileCardWidget on purpose - that
    one stays a small boxed card wherever it's already used; this one is
    for the "takes up the whole page" placement.
    """
    profile_ready = Signal()

    _AVATAR_SIZE = 96
    _AVATAR_RADIUS = 18
    _MIN_HEIGHT = 340

    def __init__(self, profile=None, fallback_username="", session=None, parent=None):
        super().__init__(parent)
        self.session = session
        self._fallback_username = fallback_username
        self._image_thread = None
        self._image_worker = None
        self._pending_cache_username = ""

        self.setObjectName("profileBanner")
        self.setMinimumHeight(self._MIN_HEIGHT)
        self.setStyleSheet(
            f"QFrame#profileBanner {{ background-color: {Color.BG_BASE}; "
            f"border: 1px solid {Color.BORDER}; border-radius: {theme.RADIUS_MD}px; }}"
        )
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # Cover photo fills the whole frame; the gradient and the
        # text/avatar overlay are layered on top of it as manually
        # positioned children (kept in sync with the frame's size in
        # resizeEvent AND set once here at construction time, so there's
        # no window where cover_label sits at its stale 10x10 default
        # geometry before the widget has ever been resized/shown).
        #
        # A QStackedLayout(StackAll) was tried here instead and reverted:
        # confirmed by direct pixel testing that Qt does not actually
        # alpha-composite translucent StackAll layers on top of each
        # other - the top layer's stylesheet background painted fully
        # opaque regardless of its rgba alpha, hiding everything below
        # it. Manual child widgets with real geometry render correctly
        # (also confirmed via grab()/render() pixel sampling), so that's
        # what's kept here.
        self.cover_label = AnimatedImageLabel(10, 10, radius=0, parent=self)
        self.cover_label.setStyleSheet(f"background-color: {Color.BG_RAISED}; border: none;")

        self._gradient_overlay = QWidget(self)
        self._gradient_overlay.setAttribute(Qt.WA_TransparentForMouseEvents)
        # Deliberately NOT setting WA_TranslucentBackground here - confirmed
        # by direct testing that it silently prevents this widget's rgba()
        # qlineargradient stylesheet from painting its varying alpha at all
        # (every stop's alpha effectively became "fully see-through",
        # collapsing the whole dark-light-dark fade to nothing). The
        # gradient's own per-stop alpha values already make it non-opaque
        # where it needs to be, so this attribute isn't needed here the
        # way it is for overlay/header (which have no gradient of their
        # own and rely on it to avoid painting an opaque background).
        self._apply_gradient_style()

        self.overlay = QWidget(self)
        # Same reasoning as _gradient_overlay above: force this to be
        # genuinely transparent so it can't silently paint an opaque
        # background over cover_label on platforms/styles where an
        # unstyled QWidget doesn't default to transparent.
        self.overlay.setAttribute(Qt.WA_TranslucentBackground)
        self.overlay.setStyleSheet("background: transparent;")
        self._overlay_layout = QVBoxLayout(self.overlay)
        self._overlay_base_bottom_margin = 20
        self._overlay_layout.setContentsMargins(24, 0, 24, self._overlay_base_bottom_margin)
        self._overlay_layout.setSpacing(0)
        self._overlay_layout.addStretch(3)
        overlay_layout = self._overlay_layout  # local alias, rest of __init__ unchanged below

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(18)
        bottom_row.setAlignment(Qt.AlignBottom)

        self.avatar_label = AnimatedImageLabel(
            self._AVATAR_SIZE, self._AVATAR_SIZE, radius=self._AVATAR_RADIUS
        )
        self.avatar_label.setStyleSheet(
            f"background-color: {Color.BG_HOVER}; border-radius: {self._AVATAR_RADIUS}px;"
        )

        text_col = QVBoxLayout()
        text_col.setSpacing(6)

        self.kicker_label = QLabel((fallback_username and "READER") or "")
        self.kicker_label.setStyleSheet(
            "color: rgba(232,236,241,0.45); font-size: 11px; font-weight: 500; "
            "letter-spacing: 3px; background: transparent;"
        )
        text_col.addWidget(self.kicker_label)

        self.name_label = QLabel(fallback_username or "Loading profile\u2026")
        self.name_label.setStyleSheet(
            "color: #ffffff; font-size: 34px; font-weight: 900; background: transparent;"
        )
        text_col.addWidget(self.name_label)

        self.stats_label = QLabel("")
        self.stats_label.setTextFormat(Qt.RichText)
        self.stats_label.setStyleSheet(
            "color: rgba(232,236,241,0.7); font-size: 14px; background: transparent;"
        )
        text_col.addWidget(self.stats_label)

        self.social_label = QLabel("")
        self.social_label.setTextFormat(Qt.RichText)
        self.social_label.setStyleSheet(
            "color: rgba(232,236,241,0.45); font-size: 12px; background: transparent;"
        )
        text_col.addWidget(self.social_label)

        text_col.addSpacing(4)

        self.bio_pill = QLabel("")
        self.bio_pill.setWordWrap(True)
        self.bio_pill.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.bio_pill.setStyleSheet(
            "color: rgba(232,236,241,0.85); font-size: 12px; background: rgba(0,0,0,0.35); "
            "border-radius: 14px; padding: 7px 14px;"
        )
        self.bio_pill.setVisible(False)
        text_col.addWidget(self.bio_pill)

        bottom_row.addWidget(self.avatar_label, alignment=Qt.AlignBottom)
        bottom_row.addLayout(text_col, 1)
        overlay_layout.addLayout(bottom_row)

        self.fallback_hint = hint_label(
            "Signed in, but couldn't load your profile details right now. "
            "You can still continue."
        )
        self.fallback_hint.setVisible(False)
        self.fallback_hint.setStyleSheet(
            self.fallback_hint.styleSheet() + " background: transparent;"
        )
        overlay_layout.addWidget(self.fallback_hint)
        overlay_layout.addStretch(1)
        self.cover_label.lower()
        self._gradient_overlay.stackUnder(self.overlay)
        self.overlay.raise_()
        self._sync_layer_geometry()

        if profile:
            self.set_profile(profile)

    def _apply_gradient_style(self):
        self._gradient_overlay.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(8,8,10,175), "
            "stop:0.12 rgba(8,8,10,80), "
            "stop:0.25 rgba(8,8,10,15), "
            "stop:0.45 rgba(8,8,10,40), "
            "stop:0.65 rgba(8,8,10,130), "
            "stop:0.85 rgba(8,8,10,210), "
            "stop:1 rgba(8,8,10,245));"
        )

    def _sync_layer_geometry(self):
        rect = self.contentsRect()
        if rect.width() <= 0 or rect.height() <= 0:
            return
        self.cover_label.set_target_size(rect.width(), rect.height())
        self.cover_label.set_radius(int(theme.RADIUS_MD))
        self.cover_label.move(rect.topLeft())
        self._gradient_overlay.setGeometry(rect)
        self.overlay.setGeometry(rect)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_layer_geometry()

    def reserve_bottom_space(self, extra_px: int):
        """Adds extra_px of bottom margin on top of the banner's own base
        margin, so content (currently just the bio pill) never lays out
        underneath something floating on top of the banner from outside
        - e.g. ProfileLoginPage's Continue button. Safe to call before
        the widget has a real size; the layout re-flows on the next
        resizeEvent/show.
        """
        margins = self._overlay_layout.contentsMargins()
        self._overlay_layout.setContentsMargins(
            margins.left(), margins.top(), margins.right(),
            self._overlay_base_bottom_margin + max(0, extra_px)
        )

    def set_fetch_failed(self):
        self.name_label.setText(self._fallback_username or "")
        self.fallback_hint.setVisible(True)
        self.profile_ready.emit()

    def set_profile(self, profile):
        """profile: dict shaped like net.fetch_profile_stats()'s return value."""
        display_name = profile.get("display_name") or profile.get("username") or ""
        self.name_label.setText(html.escape(display_name))
        role = (profile.get("role") or "READER").upper()
        rank = html.escape(profile.get("rank") or "")
        self.kicker_label.setTextFormat(Qt.RichText)
        kicker_text = f"<span style='color:#a855f7; font-weight:700;'>\u25c6 {html.escape(role)}</span>"
        if rank:
            kicker_text += f"  \u00b7  <span style='color:#38bdf8; font-weight:600;'>{rank}</span>"
        self.kicker_label.setText(kicker_text)

        series = profile.get("series", 0)
        tracked = profile.get("tracked", 0)
        read_here = profile.get("read_here", 0)
        completed = profile.get("completed") or profile.get("manga_completed") or 0
        level = profile.get("level")
        streak = profile.get("streak", 0)

        parts = [
            f"<b style='color:#ffffff;'>{series:,}</b> series",
            f"<b style='color:#ffffff;'>{tracked:,}</b> tracked",
            f"<b style='color:#ffffff;'>{read_here:,}</b> read here",
        ]
        if completed:
            parts.append(f"<b style='color:#ffffff;'>{completed:,}</b> completed")
        if level is not None:
            parts.append(f"Lv <b style='color:#ffffff;'>{level}</b>")
        if streak:
            parts.append(f"<span style='color:#fbbf24;'>\U0001f525 {streak} day streak</span>")
        self.stats_label.setText("  \u00b7  ".join(parts))

        followers = profile.get("followers", 0)
        following = profile.get("following", 0)
        self.social_label.setText(
            f"<b style='color:#ffffff;'>{followers:,}</b> followers    <b style='color:#ffffff;'>{following:,}</b> following"
        )

        bio = profile.get("bio", "")
        if bio:
            self.bio_pill.setText(html.escape(bio))
            self.bio_pill.setVisible(True)
        else:
            self.bio_pill.setVisible(False)

        self.profile_ready.emit()

        avatar_url = profile.get("avatar_url")
        cover_url = profile.get("cover_url")
        username = profile.get("username") or ""
        if avatar_url or cover_url:
            self._load_images(username, avatar_url, cover_url)

    def _load_images(self, username, avatar_url, cover_url):
        # Cache check is synchronous disk I/O but deliberately not
        # farmed off to a worker thread - it's a local file read, not a
        # network call, so it's fast enough to not be worth the
        # complexity, and doing it inline means a fully-cached profile
        # (the common case: same user signing in again) paints
        # immediately with zero network round-trip and zero perceived
        # delay, instead of still going through the same worker-thread
        # dance as a cold fetch. See image_cache.get_cached's docstring
        # for why matching the URL is sufficient to guarantee the
        # cached bytes are still the CURRENT picture, not a stale one.
        cached_avatar, cached_cover = image_cache.get_cached(username, avatar_url, cover_url)
        if cached_avatar:
            self.avatar_label.set_bytes(cached_avatar)
        if cached_cover:
            self.cover_label.set_bytes(cached_cover)

        # Only fetch over the network whatever the cache didn't have -
        # a cache hit on one image (e.g. cover changed but avatar
        # didn't) shouldn't force a redundant re-download of the other.
        fetch_avatar_url = None if cached_avatar else avatar_url
        fetch_cover_url = None if cached_cover else cover_url
        if not fetch_avatar_url and not fetch_cover_url:
            logging.debug("ProfileBannerWidget: both images served from cache for %r, no fetch needed", username)
            return

        logging.debug(
            "ProfileBannerWidget: fetching images - avatar_url=%r cover_url=%r (cache covered: avatar=%s cover=%s)",
            fetch_avatar_url, fetch_cover_url, bool(cached_avatar), bool(cached_cover),
        )
        self._pending_cache_username = username
        worker = _BannerImageWorker(fetch_avatar_url, fetch_cover_url, session=self.session)
        # Connecting straight to self's bound methods (not through
        # run_worker's on_finished/_MainThreadRelay machinery) is safe
        # here specifically because self is a real QObject with genuine
        # GUI-thread affinity (a QFrame that's never moved to another
        # thread) - see _MainThreadRelay's docstring in workers.py for
        # why that distinction matters: Qt's AutoConnection can tell a
        # bound QObject method needs queuing across threads, but can't
        # tell that for a bare function/lambda, which is the case the
        # relay exists to handle.
        worker.avatar_ready.connect(self._on_avatar_ready)
        worker.cover_ready.connect(self._on_cover_ready)
        self._image_thread, self._image_worker = workers.run_worker(
            worker, on_finished=None
        )

    def _on_avatar_ready(self, avatar_bytes):
        if not shiboken6.isValid(self):
            return
        logging.debug(
            "ProfileBannerWidget: avatar arrived - %s",
            f"{len(avatar_bytes)} bytes" if avatar_bytes else "None/empty",
        )
        if avatar_bytes:
            self.avatar_label.set_bytes(avatar_bytes)
            worker = getattr(self, "_image_worker", None)
            url = worker.avatar_url if (worker is not None and shiboken6.isValid(worker)) else None
            if url:
                image_cache.store(self._pending_cache_username, "avatar", url, avatar_bytes)

    def _on_cover_ready(self, cover_bytes):
        if not shiboken6.isValid(self):
            return
        logging.debug(
            "ProfileBannerWidget: cover arrived - %s",
            f"{len(cover_bytes)} bytes" if cover_bytes else "None/empty",
        )
        if cover_bytes:
            self.cover_label.set_bytes(cover_bytes)
            worker = getattr(self, "_image_worker", None)
            url = worker.cover_url if (worker is not None and shiboken6.isValid(worker)) else None
            if url:
                image_cache.store(self._pending_cache_username, "cover", url, cover_bytes)

    def stop_background_work(self):
        worker = getattr(self, "_image_worker", None)
        if worker is not None and shiboken6.isValid(worker) and hasattr(worker, "abort"):
            worker.abort()
        if self._image_thread is not None and thread_is_running(self._image_thread):
            self._image_thread.quit()
            self._image_thread.wait(2000)
        self.avatar_label.stop()
        self.cover_label.stop()


class ProfileLoginPage(QWidget):
    """Full-window post-login page: the ProfileBannerWidget fills the
    entire page edge-to-edge, with the brand/status-pill header and the
    Continue button floating as transparent overlays on top of it (top
    and bottom respectively) rather than sitting in the layout as their
    own boxed rows above/below the banner.

    main.py only needs to construct this, connect continue_clicked and
    profile_ready, and call set_profile()/set_fetch_failed() on it - all
    the overlay positioning and widget wiring lives here so main.py stays
    an orchestrator instead of doing layout work.
    """
    continue_clicked = Signal()
    profile_ready = Signal()

    def __init__(self, logo_path, username="", browser_name="", session=None, parent=None):
        super().__init__(parent)

        self.banner = ProfileBannerWidget(fallback_username=username, session=session, parent=self)
        self.banner.profile_ready.connect(self._on_profile_ready)

        # --- floating header: brand + "Logged in as..." pill -----------
        self.header = QWidget(self)
        # Same fix as ProfileBannerWidget's overlay/gradient widgets: force
        # genuine transparency so this can't silently paint an opaque
        # background over the banner underneath it.
        self.header.setAttribute(Qt.WA_TranslucentBackground)
        self.header.setStyleSheet("background: transparent;")
        header_layout = QVBoxLayout(self.header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(10)
        header_layout.setAlignment(Qt.AlignHCenter)

        brand_widget = QSvgWidget(str(logo_path))
        brand_widget.setFixedSize(160, 32)  # matches the official SVG's 1000:201 aspect ratio
        header_layout.addWidget(brand_widget, alignment=Qt.AlignHCenter)

        confirmation_text = (
            f"Logged in as {username} via {browser_name}" if browser_name
            else f"Logged in as {username}"
        )
        self.confirmation_pill = StatusPill(confirmation_text, "success")
        header_layout.addWidget(self.confirmation_pill, alignment=Qt.AlignHCenter)

        # --- floating footer: Continue button --------------------------
        self.continue_box = QWidget(self)   # floating holder for the button
        continue_box_layout = QHBoxLayout(self.continue_box)
        continue_box_layout.setContentsMargins(0, 0, 0, 0)
        self.continue_button = continue_button()
        self.continue_button.setEnabled(False)  # enabled once profile_ready fires
        self.continue_button.clicked.connect(self.continue_clicked.emit)
        continue_box_layout.addWidget(self.continue_button)

        self.header.raise_()
        self.continue_box.raise_()

    def _on_profile_ready(self):
        self.continue_button.setEnabled(True)
        self.profile_ready.emit()

    def set_profile(self, profile):
        self.banner.set_profile(profile)

    def set_fetch_failed(self):
        self.banner.set_fetch_failed()

    def stop_background_work(self):
        self.banner.stop_background_work()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        rect = self.contentsRect()
        margin = 20
        self.banner.setGeometry(rect)

        self.header.adjustSize()
        header_x = (rect.width() - self.header.width()) // 2
        self.header.move(header_x, margin)
        self.header.raise_()

        self.continue_box.adjustSize()
        cont_x = (rect.width() - self.continue_box.width()) // 2
        cont_y = rect.height() - self.continue_box.height() - margin
        self.continue_box.move(cont_x, cont_y)
        self.continue_box.raise_()
        self.banner.reserve_bottom_space(self.continue_box.height() + margin)


class GroupPillWidget(QFrame):
    """Reusable visual pill for assigned groups with an optional delete (✕) button."""
    removed = Signal(dict)

    def __init__(self, group, removable=True, parent=None):
        super().__init__(parent)
        self.group = group
        self.setStyleSheet(
            f"QFrame {{ background-color: {Color.ACCENT_SOFT}; "
            f"border: 1px solid {Color.ACCENT_SOFT_BORDER}; "
            f"border-radius: 12px; }}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 8 if removable else 10, 3)
        layout.setSpacing(6)

        name = group.get("name") or (f"ID {group.get('id')}" if group.get("id") else "Unknown")
        lbl = QLabel(name)
        lbl.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; font-weight: 600; font-size: 12px; background: transparent; border: none;")
        layout.addWidget(lbl)

        if removable:
            del_btn = QPushButton("✕")
            del_btn.setToolTip("Remove group")
            del_btn.setFixedSize(16, 16)
            del_btn.setCursor(Qt.PointingHandCursor)
            del_btn.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; padding: 0px; margin: 0px; "
                f"color: {Color.TEXT_SECONDARY}; font-size: 11px; font-weight: bold; text-align: center; }}"
                f"QPushButton:hover {{ color: {Color.DANGER}; }}"
            )
            del_btn.clicked.connect(lambda *_: self.removed.emit(self.group))
            layout.addWidget(del_btn)


_GroupPillWidget = GroupPillWidget


class FlowLayout(QLayout):
    """Wrapping horizontal layout that reflows items across rows based on available width."""

    def __init__(self, parent=None, margin=0, hSpacing=6, vSpacing=6):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(margin, margin, margin, margin)
        self.hSpace = hSpacing
        self.vSpace = vSpacing

    def addItem(self, item):
        self._items.append(item)

    def horizontalSpacing(self):
        return self.hSpace if self.hSpace >= 0 else self.smartSpacing(QStyle.PM_LayoutHorizontalSpacing)

    def verticalSpacing(self):
        return self.vSpace if self.vSpace >= 0 else self.smartSpacing(QStyle.PM_LayoutVerticalSpacing)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.doLayout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.doLayout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def doLayout(self, rect, testOnly):
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            wid = item.widget()
            space_x = self.horizontalSpacing()
            if space_x == -1 and wid is not None:
                space_x = wid.style().layoutSpacing(QSizePolicy.PushButton, QSizePolicy.PushButton, Qt.Horizontal)
            space_y = self.verticalSpacing()
            if space_y == -1 and wid is not None:
                space_y = wid.style().layoutSpacing(QSizePolicy.PushButton, QSizePolicy.PushButton, Qt.Vertical)
            space_x = max(0, space_x)
            space_y = max(0, space_y)

            hint = item.sizeHint()
            next_x = x + hint.width() + space_x
            if next_x - space_x > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y = y + line_height + space_y
                next_x = x + hint.width() + space_x
                line_height = 0

            if not testOnly:
                item.setGeometry(QRect(QPoint(x, y), hint))

            x = next_x
            line_height = max(line_height, hint.height())

        return y + line_height - rect.y() + m.bottom()

    def smartSpacing(self, pm):
        parent = self.parent()
        if not parent:
            return -1
        if parent.isWidgetType():
            return parent.style().pixelMetric(pm, None, parent)
        return parent.spacing()


class SeriesSwitcherBar(QFrame):
    """Compact responsive switcher bar for multi-series workflows.

    Chips wrap cleanly via FlowLayout across rows on narrow windows and update
    in-place to avoid widget teardown churn during status changes.
    """

    series_selected = Signal(int)
    move_requested = Signal(int, int)
    remove_requested = Signal(int)
    add_folder_requested = Signal()

    _STATE_BADGE = {
        "ready": ("\u2713", "success"),
        "done": ("\u2713", "success"),
        "uploading": ("\u2b06", "accent"),
        "partial": ("\u26a0", "warning"),
        "paused": ("\u23f8", "warning"),
        "failed": ("\u2715", "danger"),
        "cancelled": ("\u2715", "muted"),
        "queued": ("\u23f3", "muted"),
        "pending": ("\u2022", "warning"),
    }

    def __init__(self, title="Series queue", reorderable=False, removable=False,
                 show_add_button=False, parent=None):
        super().__init__(parent)
        self.setObjectName("seriesSwitcherBar")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._title_text = title
        self._reorderable = reorderable
        self._removable = removable
        self._show_add_button = show_add_button
        self._items = []
        self._active_index = 0
        self._chip_buttons = []
        self._chip_style_cache = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 14, 10)
        root.setSpacing(8)

        top = ResponsiveRow(breakpoint=520, spacing=8)

        left_meta = QWidget()
        left_meta.setStyleSheet("background: transparent;")
        lm = QHBoxLayout(left_meta)
        lm.setContentsMargins(0, 0, 0, 0)
        lm.setSpacing(8)
        self._title_label = section_label(title)
        lm.addWidget(self._title_label)
        self._summary_label = QLabel("")
        self._summary_label.setProperty("role", "muted")
        self._summary_label.setWordWrap(True)
        lm.addWidget(self._summary_label, 1)
        top.addWidget(left_meta, 1)

        actions_wrap = QWidget()
        actions_wrap.setStyleSheet("background: transparent;")
        aw = QHBoxLayout(actions_wrap)
        aw.setContentsMargins(0, 0, 0, 0)
        aw.setSpacing(6)

        self._move_left_btn = action_button("\u25c0", "secondary", tooltip="Move selected series earlier in upload order")
        self._move_left_btn.setObjectName("seriesMoveBtn")
        self._move_left_btn.setFixedSize(34, 30)
        self._move_left_btn.clicked.connect(lambda: self._emit_move(-1))
        self._move_left_btn.setVisible(reorderable)
        aw.addWidget(self._move_left_btn)

        self._move_right_btn = action_button("\u25b6", "secondary", tooltip="Move selected series later in upload order")
        self._move_right_btn.setObjectName("seriesMoveBtn")
        self._move_right_btn.setFixedSize(34, 30)
        self._move_right_btn.clicked.connect(lambda: self._emit_move(1))
        self._move_right_btn.setVisible(reorderable)
        aw.addWidget(self._move_right_btn)

        self._remove_btn = action_button("Remove", "flat", "close", "Remove the active series from this queue")
        self._remove_btn.setMinimumHeight(30)
        self._remove_btn.clicked.connect(self._emit_remove)
        self._remove_btn.setVisible(removable)
        aw.addWidget(self._remove_btn)

        self._add_btn = action_button("Add folder", "secondary", "folder", "Add another series folder to this queue")
        self._add_btn.setMinimumHeight(30)
        self._add_btn.clicked.connect(self.add_folder_requested.emit)
        self._add_btn.setVisible(show_add_button)
        aw.addWidget(self._add_btn)

        top.addWidget(actions_wrap, 0)
        root.addWidget(top)

        self._strip_host = QWidget()
        self._strip_host.setStyleSheet("background: transparent;")
        self._strip_layout = FlowLayout(self._strip_host, margin=0, hSpacing=6, vSpacing=6)
        root.addWidget(self._strip_host)

        self.apply_theme_colors()

    def _emit_move(self, delta: int):
        new_idx = self._active_index + delta
        if 0 <= self._active_index < len(self._items) and 0 <= new_idx < len(self._items):
            self.move_requested.emit(self._active_index, new_idx)

    def _emit_remove(self):
        if 0 <= self._active_index < len(self._items) and len(self._items) > 1:
            self.remove_requested.emit(self._active_index)

    def set_summary(self, text: str):
        self._summary_label.setText(text or "")

    def set_series(self, items, active_index: int = 0, summary_text: str = None):
        """Populate/update switcher chips from SeriesJob instances or dicts."""
        norm = []
        for entry in (items or []):
            if isinstance(entry, dict):
                norm.append({
                    "title": entry.get("title") or "Series",
                    "subtitle": entry.get("subtitle") or "",
                    "state": entry.get("state") or "pending",
                    "tooltip": entry.get("tooltip") or "",
                })
            else:
                state = getattr(entry, "status", None) or ("ready" if getattr(entry, "is_matched", False) else "pending")
                sub = f"{getattr(entry, 'upload_type', 'chapter')} \u00b7 {getattr(entry, 'language', 'en')}"
                norm.append({
                    "title": getattr(entry, "target_label", None) or getattr(entry, "display_name", "Series"),
                    "subtitle": sub,
                    "state": state,
                    "tooltip": getattr(entry, "folder", ""),
                })
        self._items = norm
        self._active_index = max(0, min(active_index, len(norm) - 1)) if norm else 0

        if summary_text is not None:
            self._summary_label.setText(summary_text)
        else:
            ready_cnt = sum(1 for it in norm if it["state"] in ("ready", "done"))
            self._summary_label.setText(
                f"{len(norm)} series \u00b7 {ready_cnt}/{len(norm)} ready" if norm else ""
            )

        self._sync_chips()
        self._sync_action_buttons()

    def set_active_index(self, active_index: int):
        if not self._items:
            return
        self._active_index = max(0, min(active_index, len(self._items) - 1))
        self._restyle_chips()
        self._sync_action_buttons()

    def _sync_action_buttons(self):
        n = len(self._items)
        self._move_left_btn.setVisible(self._reorderable and n > 1)
        self._move_right_btn.setVisible(self._reorderable and n > 1)
        self._move_left_btn.setEnabled(self._active_index > 0)
        self._move_right_btn.setEnabled(self._active_index < n - 1)
        self._remove_btn.setVisible(self._removable and n > 1)
        self._remove_btn.setEnabled(n > 1)

    def _format_chip_label(self, idx: int, info: dict) -> tuple[str, str]:
        badge, _role = self._STATE_BADGE.get(info["state"], ("\u2022", "muted"))
        title = str(info.get("title") or "Series")
        if len(title) > 28:
            title = title[:26].rstrip() + "\u2026"
        text = f"{badge}  {idx + 1}. {title}"
        sub = info.get("subtitle") or ""
        tip_parts = [str(info.get("title") or "Series")]
        if sub:
            tip_parts.append(sub)
        if info.get("tooltip"):
            tip_parts.append(str(info["tooltip"]))
        return text, "\n".join(tip_parts)

    def _sync_chips(self):
        """Update existing buttons in-place when count matches to prevent widget churn."""
        if len(self._chip_buttons) != len(self._items):
            while self._strip_layout.count() > 0:
                item = self._strip_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
            self._chip_buttons = []
            self._chip_style_cache = {}
            for idx, info in enumerate(self._items):
                text, tip = self._format_chip_label(idx, info)
                btn = QPushButton(text)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setCheckable(True)
                btn.setFixedHeight(32)
                btn.setToolTip(tip)
                btn.clicked.connect(lambda _checked=False, i=idx: self.series_selected.emit(i))
                self._strip_layout.addWidget(btn)
                self._chip_buttons.append(btn)
        else:
            for idx, (btn, info) in enumerate(zip(self._chip_buttons, self._items)):
                text, tip = self._format_chip_label(idx, info)
                if btn.text() != text:
                    btn.setText(text)
                if btn.toolTip() != tip:
                    btn.setToolTip(tip)

        self._restyle_chips()
        self._strip_host.updateGeometry()

    def _restyle_chips(self):
        r, g, b = theme._hex_to_rgb(Color.ACCENT)
        for idx, btn in enumerate(self._chip_buttons):
            active = (idx == self._active_index)
            state = self._items[idx]["state"] if idx < len(self._items) else "pending"
            if btn.isChecked() != active:
                btn.blockSignals(True)
                btn.setChecked(active)
                btn.blockSignals(False)

            _, badge_role = self._STATE_BADGE.get(state, ("\u2022", "muted"))
            cache_key = (active, badge_role, Color.ACCENT, theme.INPUT_BG)
            if self._chip_style_cache.get(idx) == cache_key:
                continue
            self._chip_style_cache[idx] = cache_key

            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: rgba({r}, {g}, {b}, 42); "
                    f"color: {Color.TEXT_PRIMARY}; border: 1.5px solid {Color.ACCENT}; "
                    f"border-radius: 10px; padding: 4px 12px; font-weight: 700; font-size: 12px; }}"
                    f"QPushButton:hover {{ background-color: rgba({r}, {g}, {b}, 58); }}"
                )
            else:
                accent_hint = {
                    "success": Color.SUCCESS,
                    "warning": Color.WARNING,
                    "danger": Color.DANGER,
                    "accent": Color.ACCENT,
                }.get(badge_role, theme.GLASS_BORDER)
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {theme.INPUT_BG}; "
                    f"color: {Color.TEXT_SECONDARY}; border: 1px solid {accent_hint if badge_role in ('success', 'warning', 'danger', 'accent') else theme.GLASS_BORDER}; "
                    f"border-radius: 10px; padding: 4px 12px; font-weight: 500; font-size: 12px; }}"
                    f"QPushButton:hover {{ border-color: {Color.ACCENT_SOFT_BORDER}; color: {Color.TEXT_PRIMARY}; }}"
                )

    def apply_theme_colors(self):
        self.setStyleSheet(
            f"QFrame#seriesSwitcherBar {{ background-color: {theme.GLASS_BG}; "
            f"border: 1px solid {theme.GLASS_BORDER}; border-radius: {theme.RADIUS_LG}px; }}\n"
            "QPushButton#seriesMoveBtn { padding: 0px; min-height: 0px; font-size: 12px; }"
        )
        self._summary_label.setStyleSheet(f"color: {Color.TEXT_MUTED}; font-size: 11px; background: transparent;")
        self._chip_style_cache = {}
        self._restyle_chips()


def prompt_folder_structure_choice(parent, root_folder: str, subfolders, suggested: str = "group"):
    """Ask whether detected subfolders inside `root_folder` are Group/Language
    folders for a single series or separate Series folders for multi-series upload.

    Returns 'group', 'series', or None (cancelled).
    """
    folder_name = os.path.basename(os.path.normpath(root_folder)) or root_folder
    preview_lines = [f"  \u2022 {name} ({count} file{'s' if count != 1 else ''})" for name, _p, count in subfolders[:8]]
    if len(subfolders) > 8:
        preview_lines.append(f"  \u2026 and {len(subfolders) - 8} more")
    listing = "\n".join(preview_lines)

    msg = QMessageBox(parent)
    msg.setIcon(QMessageBox.Question)
    msg.setWindowTitle("Subfolders detected")
    msg.setText(
        f"\u201c{folder_name}\u201d contains {len(subfolders)} subfolder(s) with archives:\n\n"
        f"{listing}\n\n"
        "Are these subfolders Group / Language folders for a single series, "
        "or separate Series folders?"
    )
    msg.setInformativeText(
        "\u2022 Group / Language folders: keeps everything on the single-series flow.\n"
        "\u2022 Separate Series folders: queues each subfolder as its own series (upload one after another)."
    )
    group_btn = msg.addButton("Group / Language folders (1 Series)", QMessageBox.AcceptRole)
    series_btn = msg.addButton(f"Series folders ({len(subfolders)} Series)", QMessageBox.AcceptRole)
    cancel_btn = msg.addButton("Cancel", QMessageBox.RejectRole)
    msg.setDefaultButton(series_btn if suggested == "series" else group_btn)
    msg.exec()

    clicked = msg.clickedButton()
    if clicked == series_btn:
        return "series"
    if clicked == group_btn:
        return "group"
    if clicked == cancel_btn:
        return None
    return None