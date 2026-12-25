"""Your MangaDot profile: cover, picture, name and numbers. Shown after signing in, before the
first upload, unless that is turned off in Settings. Your name on the start page opens it too.
"""
import hashlib
import logging
import os
import tempfile

from PySide6.QtCore import QBuffer, QByteArray, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QMovie, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from .. import config as config_mod
from .. import net
from . import theme, workers
from .theme import Color
from .widgets import (BrandLogo, FooterBar, ResponsiveRow, StatCard, StatusPill, action_button, back_button,
                      continue_button, hint_label)

_KEPT_PICTURES = 10


def fetch_profile(session, username):
    try:
        return net.fetch_profile_stats(session, username=username)
    except Exception as exc:
        logging.warning("Profile fetch failed: %s", exc)
        return None


def fetch_picture(session, url):
    """The bytes of a profile picture, or None. They are kept on disk under their address:
    MangaDot gives a changed picture a new one."""
    folder = config_mod.CACHE_DIR / "profile_images"
    file = folder / f"{hashlib.sha256(url.encode('utf-8')).hexdigest()[:24]}.img"
    try:
        return file.read_bytes()
    except OSError:
        pass
    data = net.fetch_image_bytes(session, url)
    if not data or QImage.fromData(data).isNull():
        return None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=folder, prefix=".img_", suffix=".tmp")
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, file)
        for old in sorted(folder.glob("*.img"), key=os.path.getmtime, reverse=True)[_KEPT_PICTURES:]:
            old.unlink()
    except OSError as exc:
        logging.debug("Profile picture not kept: %s", exc)
    return data


def _number(value):
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


class _Picture(QWidget):
    """A picture that fills its place, with round corners. Animated ones play while they can be
    seen. Before there is one: a soft tint, with `letter` on it."""

    def __init__(self, radius, letter=""):
        super().__init__()
        self._radius, self._letter = radius, letter
        self._still = self._scaled = self._movie = None

    def set_data(self, data):
        self.stop()
        self._source = QBuffer(self)
        self._source.setData(QByteArray(data))
        movie = QMovie(self._source, QByteArray(), self)
        if movie.frameCount() > 1:
            self._movie = movie
            movie.frameChanged.connect(lambda _frame: self.update())
            movie.start()
            movie.setPaused(not self.isVisible())
        else:
            movie.deleteLater()
            picture = QPixmap()
            self._still = picture if picture.loadFromData(data) else None
            self._scaled = None
        self.update()

    def stop(self):
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None

    def showEvent(self, event):
        super().showEvent(event)
        if self._movie is not None:
            self._movie.setPaused(False)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._movie is not None:
            self._movie.setPaused(True)

    def _frame(self, size):
        if self._movie is not None:
            return self._movie.currentPixmap().scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        if self._still is not None and (self._scaled is None or self._scaled[0] != size):
            self._scaled = size, self._still.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        return self._scaled[1] if self._still is not None else None

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        place = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(place, self._radius, self._radius)
        size = self.size() * self.devicePixelRatioF()
        frame = self._frame(size)
        accent = QColor(Color.ACCENT)
        if frame is None or frame.isNull():
            painter.fillPath(shape, QColor(Color.BG_RAISED))
            tint = QLinearGradient(place.topLeft(), place.bottomRight())
            for at, alpha in ((0, 70), (1, 18)):
                accent.setAlpha(alpha)
                tint.setColorAt(at, accent)
            painter.fillPath(shape, tint)
            if self._letter:
                font = self.font()
                font.setPixelSize(self.height() * 2 // 5)
                font.setBold(True)
                painter.setFont(font)
                painter.setPen(QColor(Color.ACCENT))
                painter.drawText(place, Qt.AlignCenter, self._letter)
        else:
            painter.setClipPath(shape)
            cut = QRectF((frame.width() - size.width()) / 2, (frame.height() - size.height()) / 2, size.width(), size.height())
            painter.drawPixmap(QRectF(self.rect()), frame, cut)
            painter.setClipping(False)
        accent.setAlpha(60)
        painter.setPen(QPen(accent, 1))
        painter.drawPath(shape)
        painter.end()


class ProfilePage(QWidget):
    back_requested = Signal()
    settings_requested = Signal()
    continue_requested = Signal()

    def __init__(self, session, username, detail="", parent=None):
        super().__init__(parent)
        self._session, self._stopped = session, False
        around = QHBoxLayout(self)
        around.setContentsMargins(24, 16, 24, 8)
        around.addStretch(1)
        column_box = QWidget()
        column_box.setMaximumWidth(940)
        around.addWidget(column_box, 100)
        around.addStretch(1)
        column = QVBoxLayout(column_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)

        top = QHBoxLayout()
        top.addWidget(BrandLogo(30))
        top.addStretch(1)
        top.addWidget(StatusPill(detail or "Signed in", "success"), 0, Qt.AlignVCenter)
        column.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        column.addWidget(scroll, 1)
        page_box = QWidget()
        scroll.setWidget(page_box)
        page = QVBoxLayout(page_box)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(16)
        page.addLayout(self._build_head(username))
        self.bio = QLabel()
        self.bio.setTextFormat(Qt.PlainText)
        self.bio.setWordWrap(True)
        self.bio.setProperty("role", "subheading")
        self.bio.hide()
        page.addWidget(self.bio)
        page.addWidget(self._build_numbers())
        self.note = hint_label("Loading your profile…")
        page.addWidget(self.note)
        page.addStretch(1)

        self.footer = FooterBar("Next: choose what to upload.")
        self.back_button = back_button()
        self.back_button.clicked.connect(self.back_requested)
        self.footer.add_left(self.back_button)
        self.settings_button = action_button("Account settings", "secondary", "settings",
                                             "Tokens, and whether this page is shown after signing in")
        self.settings_button.clicked.connect(self.settings_requested)
        self.footer.addWidget(self.settings_button)
        self.continue_button = continue_button()
        self.continue_button.clicked.connect(self.continue_requested)
        self.footer.addWidget(self.continue_button)
        column.addWidget(self.footer)
        workers.run_callable(fetch_profile, session, username, on_finished=self._on_profile)

    def _build_head(self, username):
        """The cover, with the picture over its lower edge and the name beside that."""
        head = QGridLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setHorizontalSpacing(18)
        head.setVerticalSpacing(0)
        self.cover = _Picture(theme.RADIUS_LG)
        self.cover.setMinimumHeight(220)
        self.avatar = _Picture(20, username[:1].upper())
        self.avatar.setFixedSize(108, 108)
        self.name = QLabel(username)
        self.name.setTextFormat(Qt.PlainText)
        self.name.setProperty("role", "heading")
        self.rank = QLabel()
        self.rank.setTextFormat(Qt.PlainText)
        self.rank.setProperty("role", "accent")
        names = QVBoxLayout()
        names.setContentsMargins(0, 10, 0, 0)
        names.setSpacing(2)
        names.addWidget(self.name)
        names.addWidget(self.rank)
        names.addStretch(1)
        head.addWidget(self.cover, 0, 0, 2, 3)
        head.addWidget(self.avatar, 1, 1, 2, 1)
        head.addLayout(names, 2, 2)
        head.setColumnMinimumWidth(0, 2)
        head.setColumnStretch(2, 1)
        head.setRowMinimumHeight(0, 176)
        head.setRowMinimumHeight(1, 44)
        head.setRowMinimumHeight(2, 64)
        return head

    def _build_numbers(self):
        row = ResponsiveRow(breakpoint=480, spacing=12)
        self.numbers = {}
        for key, caption, glyph, kind in (("series", "Series", "library", "accent"), ("tracked", "Tracked", "list", "neutral"),
                                          ("read_here", "Read here", "check", "success"), ("level", "Level", "speed", "neutral"),
                                          ("streak", "Day streak", "clock", "warning")):
            self.numbers[key] = card = StatCard("–", caption, kind=kind, glyph=glyph, clickable=False)
            row.addWidget(card, 1)
        return row

    def _on_profile(self, profile):
        if self._stopped:
            return
        if not profile:
            self.note.setText("Your profile could not be loaded right now. You can still upload.")
            return
        name = profile.get("display_name") or profile.get("username")
        if name:
            self.name.setText(name)
        self.rank.setText("  ·  ".join(str(part) for part in ((profile.get("role") or "").capitalize(), profile.get("rank")) if part))
        self.bio.setText(profile.get("bio") or "")
        self.bio.setVisible(bool(profile.get("bio")))
        for key, card in self.numbers.items():
            card.set_value("–" if key == "level" and profile.get("level") is None else _number(profile.get(key)))
        more = [f"{_number(profile.get('followers'))} followers", f"{_number(profile.get('following'))} following"]
        if profile.get("completed"):
            more.append(f"{_number(profile['completed'])} series completed")
        self.note.setText("  ·  ".join(more))
        for url, place in ((profile.get("avatar_url"), self.avatar), (profile.get("cover_url"), self.cover)):
            if url:
                workers.run_callable(fetch_picture, self._session, url, owner=self,
                                     on_finished=lambda data, place=place: self._on_picture(place, data))

    def _on_picture(self, place, data):
        if data and not self._stopped:
            place.set_data(data)

    def apply_theme_colors(self):
        self.avatar.update()
        self.cover.update()

    def stop_background_work(self):
        """What is still loading is not shown any more."""
        self._stopped = True
        self.avatar.stop()
        self.cover.stop()
