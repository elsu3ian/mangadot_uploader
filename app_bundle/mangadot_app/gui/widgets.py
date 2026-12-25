"""Small reusable, pre-styled widgets shared across screens.

Keeping these in one place means every screen that needs a section
header, a card container, a status pill, etc. looks and behaves
identically instead of each screen inventing its own slightly
different version.
"""
import html
import os
from functools import lru_cache

from pathlib import Path

from PySide6.QtCore import Qt, Signal, QByteArray, QSize, QPointF, QPoint
from PySide6.QtGui import (QColor, QPainter, QPixmap, QIcon, QLinearGradient, QRadialGradient)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtCore import QRect
from PySide6.QtGui import QCursor, QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QLineEdit, QVBoxLayout, QHBoxLayout, QFrame,
    QSizePolicy, QToolButton, QBoxLayout, QGroupBox,
    QMessageBox, QLayout, QStyle
)

from . import glass, theme
from .theme import Color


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
    "cancel": "\uE711", "lightning": "\uE945", "bell": "\uEA8F", "calendar": "\uE787", "home": "\uE80F",
}
_LOGO = Path(__file__).resolve().parent.parent / "assets" / "mangadotnet-purple.svg"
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


def glyph_icon(name, color=Color.TEXT_SECONDARY, size=16, gap=0):
    """A crisp QIcon drawn from the icon font (an empty QIcon without the font), with `gap`
    empty pixels after it (before it when negative)."""
    key = (name, color, size, gap)
    if key in _glyph_icon_cache:
        return _glyph_icon_cache[key]
    ic = QIcon()
    ch = GLYPHS.get(name)
    if ch and icon_family():
        scale = 2
        pm = QPixmap((size + abs(gap)) * scale, size * scale)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setFont(glyph_font(int(size * scale * 0.86)))
        painter.setPen(QColor(color))
        painter.drawText(QRect(max(0, -gap) * scale, 0, size * scale, size * scale), Qt.AlignCenter, ch)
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


class GlyphTile(QLabel):
    """An icon on a softly tinted, rounded square. `color` is the name of a Color of the theme."""

    def __init__(self, name, color="ACCENT", pixel_size=20, size=40, parent=None):
        super().__init__(GLYPHS.get(name, "") if icon_family() else "", parent)
        self._color, self._pixel_size = color, pixel_size
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(size, size)
        self.apply_theme_colors()

    def apply_theme_colors(self):
        color = getattr(Color, self._color)
        r, g, b = theme._hex_to_rgb(color)
        self.setStyleSheet(_glyph_css(color, self._pixel_size) + " border: none;"
                           f" border-radius: {max(9, self.width() * 12 // 46)}px; background-color: rgba({r}, {g}, {b}, 34);")


class _ActionButton(QPushButton):
    """A button whose icon follows the theme, unless something else has set another icon."""

    _glyph = None

    def set_glyph(self, name, variant):
        gap = 0 if not self.text() else 4 if self.layoutDirection() == Qt.LeftToRight else -6
        icon = glyph_icon(name, _button_icon_color(variant), 16, gap)
        if not icon.isNull():
            self.setIcon(icon)
            self.setIconSize(QSize(16 + abs(gap), 16))
            self._glyph = name, variant, self.icon().cacheKey()

    def apply_theme_colors(self):
        if self._glyph and self.icon().cacheKey() == self._glyph[2]:
            self.set_glyph(*self._glyph[:2])


def _button_icon_color(variant):
    if variant == "primary":
        return theme.PRIMARY_TEXT
    if variant == "danger":
        return "#991b1b" if theme.is_light_theme() else "#ffd6d6"
    if variant == "flat":
        return Color.TEXT_SECONDARY
    return Color.TEXT_PRIMARY


def action_button(text, variant="secondary", glyph=None, tooltip=""):
    """The one button system: variant 'primary' (accent), 'secondary', 'danger' (red)
    or 'flat' (text only); optional icon glyph."""
    b = _ActionButton(text)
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
    """The primary 'next step' button, with the arrow after the text."""
    b = action_button(text, "primary")
    b.setLayoutDirection(Qt.RightToLeft)
    b.set_glyph(glyph, "primary")
    b.setMinimumWidth(140)
    return b


def back_button(text="Back"):
    return action_button(text, "flat", "back")


def choice_tile(text, glyph=None, subtitle=None):
    """A radio button drawn as a selectable card (QSS: QRadioButton[tile])."""
    from PySide6.QtWidgets import QRadioButton
    rb = QRadioButton(text if not subtitle else f"{text}\n{subtitle}")
    rb.setProperty("tile", "true")
    rb.setCursor(Qt.PointingHandCursor)
    if glyph:
        ic = glyph_icon(glyph, Color.ACCENT, 18, 8)
        if not ic.isNull():
            rb.setIcon(ic)
            rb.setIconSize(QSize(26, 18))
    rb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return rb


_HEADING_GLYPHS = (("sign in", "person"), ("before we start", "settings"), ("credit", "people"),
                   ("history", "history"), ("preview", "list"), ("review", "list"),
                   ("uploading", "upload"), ("finished", "check"), ("choose what", "library"),
                   ("choose", "select_all"), ("select", "select_all"))


class BrandLogo(QSvgWidget):
    """The MangaDot logo. Its white letters are dark in a light theme."""

    def __init__(self, height):
        super().__init__()
        self.setStyleSheet("background: transparent;")
        self.apply_theme_colors()
        size = self.renderer().defaultSize()
        self.setFixedSize(min(round(size.width() * height / max(1, size.height())), 160), height)

    def apply_theme_colors(self):
        picture = _LOGO.read_bytes()
        if theme.is_light_theme():
            picture = picture.replace(b'fill="white"', f'fill="{Color.TEXT_BRIGHT}"'.encode())
        self.load(QByteArray(picture))


def heading(text, subtitle=None, parent=None, glyph=None):
    """A page header: an icon tile, the title, and an optional muted
    subtitle. The glyph is picked from the title's words when not given."""
    wrap = QWidget(parent)
    layout = QHBoxLayout(wrap)
    layout.setContentsMargins(0, 0, 0, 2)
    layout.setSpacing(14)

    # title first: callers use wrap.findChild(QLabel) to reach the title label
    title = QLabel(text, wrap)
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
        layout.addWidget(GlyphTile(glyph, pixel_size=22, size=44), 0, Qt.AlignTop)

    col = QVBoxLayout()
    col.setSpacing(2)
    col.addWidget(title)
    if sub is not None:
        col.addWidget(sub)
    layout.addLayout(col, 1)
    return wrap


def align_headers(table, left=(), right=()):
    """Puts the titles of these columns over their text, instead of in the middle."""
    for columns, side in ((left, Qt.AlignLeft), (right, Qt.AlignRight)):
        for col in columns:
            table.horizontalHeaderItem(col).setTextAlignment(side | Qt.AlignVCenter)


def section_label(text, parent=None):
    """The title of a part of a card or dialog."""
    lbl = QLabel(text, parent)
    lbl.setProperty("role", "section")
    return lbl


def hint_label(text, parent=None):
    lbl = QLabel(text, parent)
    lbl.setProperty("role", "hint")
    lbl.setWordWrap(True)
    return lbl


class Card(QFrame):
    """Groups related controls right on the page background, without a box."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 4, 0, 4)
        self._layout.setSpacing(12)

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
        styles = {
            "neutral": (Color.BG_HOVER, Color.TEXT_SECONDARY),
            "info":    (Color.ACCENT_SOFT, Color.ACCENT),
            "success": (Color.SUCCESS_SOFT, Color.SUCCESS),
            "warning": (Color.WARNING_SOFT, Color.WARNING),
            "danger":  (Color.DANGER_SOFT, Color.DANGER),
            "violet":  (Color.VIOLET_SOFT, Color.VIOLET),
        }
        return styles.get(kind, styles["neutral"])

    def apply_theme_colors(self):
        self._apply(self._kind)
        self._render()

    def __init__(self, text="", kind="neutral", parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setTextFormat(Qt.RichText)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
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
        bg, fg = self._style_for(kind)
        self.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: none; "
            f"border-radius: 9px; padding: 3px 10px; font-size: 11px; font-weight: 600;"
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
        if state == "done":
            r, g, b = theme._hex_to_rgb(Color.SUCCESS)
            bg, fg = f"rgba({r}, {g}, {b}, 38)", Color.SUCCESS
        elif state == "current":
            bg, fg = Color.ACCENT, Color.TEXT_ON_ACCENT
        else:
            bg, fg = theme.GLASS_BG_HOVER, Color.TEXT_MUTED
        self.setStyleSheet(f"background-color: {bg}; color: {fg}; border: none; border-radius: 12px;"
                           " font-weight: 700; font-size: 11px;")
        self.setText("\u2713" if state == "done" else str(self.number))


class StepStrip(QFrame):
    """The window's left sidebar: MangaDot logo, the upload steps as a vertical
    stepper (done = green check, current = accent, upcoming = muted),
    and a footer with Upload History and the signed-in account.

    API kept from the old top strip: set_current(index), setVisible().
    The other signals come from its buttons."""
    STEPS = ["Sign in", "Manga", "Attribution", "Review", "Upload", "Done"]
    HINTS = ["Your MangaDot account", "Folder and series", "Group or scanlator", "Titles and numbers",
             "Sending chapters", "Summary"]
    home_requested = Signal()
    settings_requested = Signal()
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

        self._brand = QWidget()
        brow = QHBoxLayout(self._brand)
        brow.setContentsMargins(6, 0, 0, 0)
        brow.addWidget(BrandLogo(26))
        brow.addStretch(1)
        outer.addWidget(self._brand)
        self._brand_sub = QLabel("Uploader")
        self._brand_sub.setProperty("role", "hint")
        self._brand_sub.setContentsMargins(8, 2, 0, 14)
        outer.addWidget(self._brand_sub)
        self.home_button = self._footer_button("Start page", "home", "Back to the start page. Your upload stays as it is.")
        self.home_button.clicked.connect(self.home_requested)
        outer.addWidget(self.home_button)
        outer.addSpacing(6)

        self._badges = []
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
                outer.addSpacing(10)
        outer.addStretch(1)

        self.settings_button = self._footer_button("Settings", "settings", "Settings (Ctrl+,)")
        self.settings_button.clicked.connect(self.settings_requested)
        outer.addWidget(self.settings_button)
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

        self._account_warn = False
        self.account = QLabel("")
        self.account.setWordWrap(True)
        self.account.hide()
        outer.addWidget(self.account)
        self.set_current(0)

    @staticmethod
    def _footer_button(text, glyph, tooltip):
        button = QPushButton(text)
        button.setProperty("variant", "flat")
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tooltip)
        ic = glyph_icon(glyph, Color.TEXT_SECONDARY, 16, 6)
        if not ic.isNull():
            button.setIcon(ic)
            button.setIconSize(QSize(22, 16))
        button.setStyleSheet("text-align: left; padding-left: 12px;")
        return button

    def apply_theme_colors(self):
        self.set_current(getattr(self, "_current_index", 0))
        self._style_account()

    def _style_account(self):
        self.account.setStyleSheet(
            f"background: transparent; padding: 9px 12px; color: {Color.WARNING if self._account_warn else Color.TEXT_SECONDARY}; font-size: 12px;")

    def set_account(self, text, warn=False):
        """Who is signed in (or 'Preview: nothing is uploaded'), under the steps."""
        self._account_warn = bool(warn)
        self.account.setText(text)
        self._style_account()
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
        for button, text in ((self.home_button, "Start page"), (self.settings_button, "Settings"),
                             (self.whats_new_button, "What's new"), (self.history_button, "My uploads")):
            button.setText("" if compact else text)
            button.setStyleSheet(
                "text-align: center; padding: 4px 0 4px 6px;" if compact else "text-align: left; padding-left: 12px;"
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
                row.setStyleSheet(f"QFrame#stepRow {{ border: none; border-radius: 12px; background-color: {theme.accent_rgba(34)}; }}")
            else:
                badge.set_state("upcoming")
                label.setStyleSheet(f"color: {Color.TEXT_MUTED}; font-size: 13px; font-weight: 600;"
                                    " background: transparent;")
                row.setStyleSheet("QFrame#stepRow { background: transparent; border: none; }")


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
                layout.addWidget(GlyphTile(icon, pixel_size=26, size=56), 0, Qt.AlignHCenter)
                layout.addSpacing(6)
        elif icon:
            icon_lbl = QLabel(icon)
            icon_lbl.setAlignment(Qt.AlignCenter)
            icon_lbl.setStyleSheet("font-size: 32px;")
            layout.addWidget(icon_lbl)

        self.title_label = QLabel(title)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setProperty("role", "section")
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setAlignment(Qt.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setProperty("role", "hint")
        self.subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_label)

    def set_text(self, title, subtitle=""):
        self.title_label.setText(title)
        self.subtitle_label.setText(subtitle)
        self.subtitle_label.setVisible(bool(subtitle))


class TitledCard(QGroupBox):
    """A part of a page with a title and a thin line above it (see QGroupBox in theme.stylesheet())."""

    def __init__(self, title, object_name, parent=None):
        super().__init__(title, parent)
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
    """The row along the bottom of a screen, under a thin line: a muted note on the left,
    the screen's main buttons on the right."""

    def __init__(self, note="", parent=None):
        super().__init__(parent)
        self.setProperty("section", "true")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 10, 0, 2)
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
                    f"QToolButton {{ background-color: {theme.accent_rgba(42)}; "
                    f"color: {Color.TEXT_BRIGHT}; border: none; border-radius: 7px; "
                    f"padding: 5px 11px; font-size: 12px; font-weight: 600; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QToolButton {{ background-color: transparent; "
                    f"color: {Color.TEXT_SECONDARY}; border: none; border-radius: 7px; "
                    f"padding: 5px 11px; font-size: 12px; font-weight: 600; }}"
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
    _KINDS = {"success": "SUCCESS", "danger": "DANGER", "warning": "WARNING", "accent": "ACCENT"}

    def __init__(self, value="-", label="", kind="neutral", parent=None, glyph=None, clickable=True):
        super().__init__(parent)
        self.setProperty("card", "true")
        self.setObjectName("statCard")
        self._kind = kind
        self._active = False
        if clickable:
            self.setCursor(Qt.PointingHandCursor)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 10, 10, 10)
        outer.setSpacing(12)
        if glyph and icon_family():
            outer.addWidget(GlyphTile(glyph, self._KINDS.get(kind, "TEXT_SECONDARY"), 17, 36), 0, Qt.AlignVCenter)
        layout = QVBoxLayout()
        layout.setSpacing(1)
        outer.addLayout(layout, 1)

        self.value_label = QLabel(value)
        layout.addWidget(self.value_label)

        self.caption_label = QLabel(label)
        self.caption_label.setMinimumWidth(0)
        self.caption_label.setProperty("role", "hint")
        layout.addWidget(self.caption_label)
        self.apply_theme_colors()

    def apply_theme_colors(self):
        color = getattr(Color, self._KINDS.get(self._kind, "TEXT_BRIGHT"))
        self.value_label.setStyleSheet(f"color: {color}; font-size: 20px; font-weight: 700;")
        self._apply_frame_style()

    def _apply_frame_style(self):
        look = (f"background-color: {theme.accent_rgba(26)}; border: 1px solid {Color.ACCENT};" if self._active
                else f"background-color: {theme.GLASS_PANEL}; border: 1px solid {theme.GLASS_BORDER};")
        self.setStyleSheet(f"QFrame#statCard {{ {look} border-radius: {theme.RADIUS_LG}px; }}")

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


@lru_cache(maxsize=128)
def _svg_icon(name, color, size=18):
    """Renders one of _ICON_PATHS into a QIcon tinted with `color`, at
    `size`x`size` px. The upload table asks for the same few again and again."""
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
        if bool(enabled) != self.isEnabled():
            super().setEnabled(enabled)
            self._refresh_icon()

    def set_kind(self, kind, tooltip=None):
        """Swaps the glyph/tint in place - used to turn a row's Pause
        button into a Resume button (same slot in the layout) once that
        file reports paused, instead of swapping widgets."""
        if tooltip is not None:
            self.setToolTip(tooltip)
        if kind != self._kind:
            self._kind = kind
            self._refresh_icon()


# ==============================================================================
# Animated (WebP/GIF) image support
# ==============================================================================

class GroupPillWidget(QFrame):
    """Reusable visual pill for assigned groups with an optional delete (✕) button."""
    removed = Signal(dict)

    def __init__(self, group, removable=True, parent=None):
        super().__init__(parent)
        self.group = group
        self.setStyleSheet(f"QFrame {{ background-color: {theme.accent_rgba(34)}; border: none; border-radius: 12px; }}")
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
        root.setContentsMargins(0, 4, 0, 4)
        root.setSpacing(8)

        top = ResponsiveRow(breakpoint=520, spacing=8)

        left_meta = QWidget()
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
                    f"QPushButton {{ background-color: {theme.accent_rgba(26)}; "
                    f"color: {Color.TEXT_BRIGHT}; border: 1px solid {Color.ACCENT}; "
                    f"border-radius: 10px; padding: 4px 12px; font-weight: 600; font-size: 12px; }}"
                    f"QPushButton:hover {{ background-color: {theme.accent_rgba(48)}; }}"
                )
            else:
                color = {"success": Color.SUCCESS, "danger": Color.DANGER}.get(badge_role, Color.TEXT_SECONDARY)
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {theme.GLASS_BG}; color: {color}; border: 1px solid {theme.GLASS_BORDER}; "
                    f"border-radius: 10px; padding: 4px 12px; font-weight: 600; font-size: 12px; }}"
                    f"QPushButton:hover {{ border-color: {theme.accent_rgba(150)}; background-color: {theme.accent_rgba(18)}; }}"
                )

    def apply_theme_colors(self):
        self.setStyleSheet(
            "QPushButton#seriesMoveBtn { padding: 0px; min-height: 0px; font-size: 12px; }"
        )
        self._summary_label.setStyleSheet(f"color: {Color.TEXT_SECONDARY}; font-size: 12px; background: transparent;")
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