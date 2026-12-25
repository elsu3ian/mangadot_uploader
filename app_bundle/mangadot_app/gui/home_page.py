"""The start page: who is signed in, what you can do, and what you uploaded last.

It only shows things and says what was clicked. main.MainWindow does the work.
"""
import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from .. import config as config_mod
from . import theme
from .theme import Color
from .widgets import BrandLogo, GLYPHS, ResponsiveRow, action_button, hint_label, icon_family

SIGNED_OUT, SIGNING_IN, SIGNED_IN = "out", "busy", "in"
_RECENT = 6


class _Tile(QPushButton):
    """A button with a layout in it, so it can hold an icon and several texts."""

    def __init__(self, name):
        super().__init__()
        self.setObjectName(name)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    minimumSizeHint = sizeHint


class _Title(QLabel):
    """One line that ends in dots where there is no room for the rest."""

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("name")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def paintEvent(self, _event):
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.end()


def _label(text="", name="", role=""):
    label = QLabel(text)
    label.setObjectName(name)
    if role:
        label.setProperty("role", role)
    label.setAttribute(Qt.WA_TransparentForMouseEvents)     # the click belongs to the tile
    return label


def when(stamp, today=None):
    """A saved upload time in words: Today, Yesterday, 12 Dec, 12 Dec 2024."""
    try:
        day = datetime.date.fromisoformat(str(stamp)[:10])
    except ValueError:
        return ""
    today = today or datetime.date.today()
    if day >= today:
        return "Today"
    if day == today - datetime.timedelta(days=1):
        return "Yesterday"
    return f"{day.day} {day:%b}" + (f" {day.year}" if day.year != today.year else "")


def recent_series(limit=_RECENT):
    """[(title, chapters, when)] of the series uploaded last, newest first."""
    found = [s for s in config_mod.load_series_history().values() if when(s.get("last_uploaded_at"))]
    found.sort(key=lambda s: str(s["last_uploaded_at"]), reverse=True)
    return [(str(s.get("title") or f"Manga #{s.get('manga_id')}"),
             int(s.get("total_chapters") or len(s.get("uploaded_chapters") or [])), when(s["last_uploaded_at"]))
            for s in found[:limit]]


class HomePage(QWidget):
    upload_requested = Signal(list)         # the dropped folders, or an empty list
    compress_requested = Signal()
    preview_requested = Signal()
    resume_requested = Signal()
    continue_requested = Signal()
    account_requested = Signal()
    settings_requested = Signal()
    uploads_requested = Signal()
    whats_new_requested = Signal()
    new_window_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._hot = False
        self._paused = False
        self._series = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        holder = QWidget()
        scroll.setWidget(holder)
        around = QHBoxLayout(holder)
        around.setContentsMargins(24, 16, 24, 16)
        around.addStretch(1)
        column_box = QWidget()
        column_box.setMaximumWidth(940)
        around.addWidget(column_box, 100)
        around.addStretch(1)
        page = QVBoxLayout(column_box)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(14)

        page.addLayout(self._build_top())
        page.addSpacing(18)
        page.addWidget(_label("What do you want to do?", role="heading"))
        page.addWidget(self._build_tiles())
        page.addLayout(self._build_links())
        page.addSpacing(10)
        page.addLayout(self._build_recent())
        page.addStretch(1)
        self.set_account(SIGNED_OUT)
        self.apply_theme_colors()
        self.refresh()

    # ---- building
    def _build_top(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(BrandLogo(30))
        row.addStretch(1)
        self.account_button = chip = _Tile("chip")
        inside = QHBoxLayout(chip)
        inside.setContentsMargins(8, 6, 14, 6)
        inside.setSpacing(10)
        self.account_badge = _label("", "badge")
        self.account_badge.setAlignment(Qt.AlignCenter)
        self.account_badge.setFixedSize(32, 32)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.account_name = _label("", "name")
        self.account_detail = _label("", "detail")
        texts.addWidget(self.account_name)
        texts.addWidget(self.account_detail)
        inside.addWidget(self.account_badge)
        inside.addLayout(texts)
        chip.clicked.connect(self.account_requested)
        row.addWidget(chip)
        self.settings_button = action_button("Settings", "secondary", "settings", "Ctrl+,")
        self.settings_button.clicked.connect(self.settings_requested)
        row.addWidget(self.settings_button)
        return row

    def _tile(self, name, glyph, title, text, signal):
        tile = _Tile(name)
        inside = QVBoxLayout(tile)
        inside.setContentsMargins(20, 20, 20, 20)
        inside.setSpacing(4)
        icon = _label(GLYPHS[glyph] if icon_family() else "", "tileIcon")
        icon.setAlignment(Qt.AlignCenter)
        icon.setFixedSize(46, 46)
        inside.addWidget(icon)
        inside.addSpacing(8)
        inside.addWidget(_label(title, "tileTitle"))
        hint = _label(text, "detail")
        hint.setWordWrap(True)
        inside.addWidget(hint)
        tile.clicked.connect(signal)
        tile.setAccessibleName(title)
        return tile, hint

    def _build_tiles(self):
        row = ResponsiveRow(breakpoint=560, spacing=14)
        self.upload_tile, self.upload_hint = self._tile(
            "mainTile", "upload", "Upload chapters", "", lambda: self.upload_requested.emit([]))
        self.compress_tile, _ = self._tile(
            "tile", "image", "Compress or convert", "Images, comics and videos. No account needed.", self.compress_requested)
        row.addWidget(self.upload_tile, 1)
        row.addWidget(self.compress_tile, 1)
        return row

    def _build_links(self):
        row = QHBoxLayout()
        row.setSpacing(6)

        def link(text, glyph, signal, tip, variant="flat"):
            button = action_button(text, variant, glyph, tip)
            button.clicked.connect(signal)
            row.addWidget(button)
            return button

        self.continue_link = link("Back to your upload", "back", self.continue_requested, "Go on where you were", "primary")
        self.resume_link = link("Resume paused upload", "play", self.resume_requested, "", "secondary")
        self.preview_link = link("Preview without uploading", "flask", self.preview_requested,
                                 "See how your files are read, without signing in or uploading (dry run)")
        self.window_link = link("New window", "add", self.new_window_requested, "Upload another series at the same time (Ctrl+N)")
        self.news_link = link("What's new", "info", self.whats_new_requested, "The newest release and the changelog")
        row.addStretch(1)
        self.continue_link.hide()
        self.resume_link.hide()
        return row

    def _build_recent(self):
        column = QVBoxLayout()
        column.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(_label("Recent uploads", "listTitle"))
        head.addStretch(1)
        self.uploads_button = action_button("My uploads", "flat", "library", "Everything you uploaded, and your upload reminders")
        self.uploads_button.clicked.connect(self.uploads_requested)
        head.addWidget(self.uploads_button)
        column.addLayout(head)
        self.recent_box = QFrame()
        self.recent_box.setProperty("glass", "true")
        self.recent = QVBoxLayout(self.recent_box)
        self.recent.setContentsMargins(6, 6, 6, 6)
        self.recent.setSpacing(0)
        column.addWidget(self.recent_box)
        return column

    # ---- what it shows
    def refresh(self):
        """Reads what may have changed while another screen was open."""
        series = recent_series()
        if series == self._series:
            return                          # also keeps the rows while one is being clicked
        self._series = series
        while self.recent.count():
            self.recent.takeAt(0).widget().deleteLater()
        for title, chapters, day in series:
            row = _Tile("row")
            inside = QHBoxLayout(row)
            inside.setContentsMargins(12, 9, 12, 9)
            inside.setSpacing(16)
            row.setToolTip(title)
            inside.addWidget(_Title(title), 1)
            inside.addWidget(_label(f"{chapters} chapter{'' if chapters == 1 else 's'}" if chapters else "", "detail"))
            day_label = _label(day, "detail")
            day_label.setMinimumWidth(74)
            day_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            inside.addWidget(day_label)
            row.clicked.connect(self.uploads_requested)
            self.recent.addWidget(row)
        if not series:
            empty = hint_label("Series you upload will show up here.")
            empty.setContentsMargins(12, 12, 12, 12)
            self.recent.addWidget(empty)

    def set_account(self, state, name="", detail=""):
        self.account_state = state
        texts = {SIGNED_OUT: ("Sign in", "Needed for uploading"), SIGNING_IN: ("Signing in…", "Checking your account"),
                 SIGNED_IN: ("", "")}[state]
        self.account_name.setText(name or texts[0])
        self.account_detail.setText(detail or texts[1])
        self.account_badge.setText(name[:1].upper() if state == SIGNED_IN else GLYPHS["person"] if icon_family() else "")
        self.account_badge.setProperty("letter", "true" if state == SIGNED_IN else "false")
        self.account_badge.style().unpolish(self.account_badge)
        self.account_badge.style().polish(self.account_badge)
        self.account_button.updateGeometry()
        self.upload_hint.setText("Pick a folder, or drop it here." if state != SIGNED_OUT else
                                 "Pick a folder, or drop it here. You sign in first.")

    def set_unfinished(self, text):
        """What the user can go back to, "" for nothing."""
        self.continue_link.setText(text)
        self.continue_link.setVisible(bool(text))
        self.set_paused(self._paused)

    def set_paused(self, paused):
        self._paused = paused
        self.resume_link.setVisible(paused and self.continue_link.isHidden())

    def set_due_count(self, count):
        self.uploads_button.setText(f"My uploads ({count} due)" if count else "My uploads")

    def apply_theme_colors(self):
        edge = f"1px solid {theme.GLASS_BORDER}"
        icon = f"font-family: '{icon_family()}';" if icon_family() else ""
        main = f"2px dashed {Color.ACCENT}" if self._hot else f"1px solid {Color.ACCENT}"
        self.setStyleSheet(f"""
            QPushButton#tile, QPushButton#mainTile {{ text-align: left; border-radius: 16px; border: {edge};
                background-color: {theme.GLASS_PANEL}; padding: 0; }}
            QPushButton#mainTile {{ border: {main}; background-color: {theme.accent_rgba(48 if self._hot else 26)}; }}
            QPushButton#tile:hover, QPushButton#tile:focus {{ border: 1px solid {theme.accent_rgba(150)};
                background-color: {theme.accent_rgba(18)}; }}
            QPushButton#mainTile:hover, QPushButton#mainTile:focus {{ background-color: {theme.accent_rgba(48)}; }}
            QPushButton#chip {{ min-height: 46px; border-radius: 12px; border: {edge}; background-color: {theme.GLASS_BG}; padding: 0; }}
            QPushButton#chip:hover, QPushButton#chip:focus {{ border: 1px solid {theme.accent_rgba(150)}; }}
            QPushButton#row {{ border: 1px solid transparent; border-radius: 9px; background: transparent; padding: 0; }}
            QPushButton#row:hover, QPushButton#row:focus {{ background-color: {theme.accent_rgba(24)}; }}
            QLabel#tileIcon {{ {icon} font-size: 22px; color: {Color.ACCENT}; border-radius: 12px;
                background-color: {theme.accent_rgba(34)}; }}
            QLabel#badge {{ {icon} font-size: 15px; color: {Color.ACCENT}; border-radius: 16px;
                background-color: {theme.accent_rgba(40)}; }}
            QLabel#badge[letter="true"] {{ font-family: '{theme.base_font().family()}'; font-weight: 700; }}
            QLabel#tileTitle {{ font-size: 16px; font-weight: 700; color: {Color.TEXT_BRIGHT}; }}
            QLabel#listTitle {{ font-size: 14px; font-weight: 700; color: {Color.TEXT_BRIGHT}; }}
            QLabel#name {{ font-weight: 600; color: {Color.TEXT_PRIMARY}; }}
            QLabel#detail {{ font-size: 12px; color: {Color.TEXT_SECONDARY}; }}""")

    # ---- dropping folders
    def _set_hot(self, hot):
        self._hot = hot
        self.apply_theme_colors()

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
            self._set_hot(True)

    def dragLeaveEvent(self, _event):
        self._set_hot(False)

    def dropEvent(self, event):
        self._set_hot(False)
        event.acceptProposedAction()
        self.upload_requested.emit([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
