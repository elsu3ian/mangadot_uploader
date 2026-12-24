"""The compressor's other windows: before and after, crop, trim, and history."""
import datetime
import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox, QSlider,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import compressor, compressor_history
from ..util import fmt_size
from . import glass, theme
from .theme import Color
from .widgets import Backdrop, SegmentedToggle, StatCard, action_button, hint_label, section_label


def clock(seconds) -> str:
    """75.5 as "1:15.5"."""
    tenths = round(seconds * 10)
    minutes, tenths = divmod(tenths, 600)
    hours, minutes = divmod(minutes, 60)
    text = f"{hours}:{minutes:02}:{tenths // 10:02}" if hours else f"{minutes}:{tenths // 10:02}"
    return f"{text}.{tenths % 10}" if tenths % 10 else text


class CompareView(QWidget):
    """Two pictures: on top of each other with a line to drag between them, or side by
    side. Zooming and moving always goes for both."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setMouseTracking(True)
        self._before = self._after = QImage()
        self._split, self._zoom, self._shift, self._grab = 0.5, 1.0, QPointF(0, 0), None
        self._beside = False

    def set_side_by_side(self, on):
        self._beside = on
        self._zoom, self._shift = 1.0, QPointF(0, 0)
        self.update()

    def set_images(self, before, after, keep_view=False):
        self._before, self._after = before, after
        if not keep_view:
            self._zoom, self._shift = 1.0, QPointF(0, 0)
        self.update()

    def _places(self):
        """[(picture, the part of the window it is in)]"""
        if not self._beside:
            line = self.width() * self._split
            return [(self._before, QRectF(0, 0, line, self.height())),
                    (self._after, QRectF(line, 0, self.width() - line, self.height()))]
        half = (self.width() - 6) / 2
        return [(self._before, QRectF(0, 0, half, self.height())),
                (self._after, QRectF(half + 6, 0, half, self.height()))]

    def _picture_rect(self, image=None, room=None):
        size = (image or self._before).size()
        if size.isEmpty():
            return QRectF()
        room = room if self._beside and room is not None else QRectF(self.rect())
        fit = min(room.width() / size.width(), room.height() / size.height(), 1.0) * self._zoom
        width, height = size.width() * fit, size.height() * fit
        return QRectF(room.center().x() - width / 2 + self._shift.x(), room.center().y() - height / 2 + self._shift.y(),
                      width, height)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(Color.BG_APP))
        if self._before.isNull() or self._after.isNull():
            return
        # Over each other both take the first one's place, or a smaller copy would not match.
        for image, room in self._places():
            rect = self._picture_rect(image if self._beside else self._before, room)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, rect.width() < image.width() * 2)
            painter.setClipRect(room)
            painter.drawImage(rect, image)
        painter.setClipping(False)
        if self._beside:
            painter.fillRect(QRectF(self.width() / 2 - 1, 0, 2, self.height()), QColor(Color.ACCENT))
        else:
            line = self.width() * self._split
            painter.setPen(QPen(QColor(Color.ACCENT), 2))
            painter.drawLine(QPointF(line, 0), QPointF(line, self.height()))
            painter.setBrush(QColor(Color.ACCENT))
            painter.setRenderHint(QPainter.Antialiasing)
            painter.drawEllipse(QPointF(line, self.height() / 2), 7, 7)
        for text, x in (("Before", 10), ("After", self.width() / 2 + 13 if self._beside else self.width() - 62)):
            box = QRectF(x, 10, 52, 22)
            painter.fillRect(box, QColor(0, 0, 0, 170))
            painter.setPen(QColor("white"))
            painter.drawText(box, Qt.AlignCenter, text)

    def wheelEvent(self, event):
        old = self._zoom
        self._zoom = max(1.0, min(16.0, old * (1.25 if event.angleDelta().y() > 0 else 0.8)))
        centre = QPointF(self.width() / 2, self.height() / 2)
        if self._beside:
            centre = next((room.center() for _image, room in self._places() if room.contains(event.position())), centre)
        spot = event.position() - centre
        self._shift = spot - (spot - self._shift) * (self._zoom / old) if self._zoom > 1.0 else QPointF(0, 0)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self._beside:
            self._move_line(event.position().x())
        else:
            self._grab = event.position() - self._shift

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton and not self._beside:
            self._move_line(event.position().x())
        elif event.buttons() and self._grab is not None and self._zoom > 1.0:
            self._shift = event.position() - self._grab
            self.update()

    def _move_line(self, x):
        self._split = max(0.0, min(1.0, x / max(1, self.width())))
        self.update()


def _to_qimage(im):
    im = im.convert("RGBA")
    return QImage(im.tobytes(), im.width, im.height, im.width * 4, QImage.Format_RGBA8888).copy()


def _dialog_body(dialog):
    glass.attach(dialog)
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    backdrop = Backdrop()
    outer.addWidget(backdrop)
    layout = QVBoxLayout(backdrop)
    layout.setContentsMargins(14, 14, 14, 12)
    layout.setSpacing(10)
    dialog.setStyleSheet(theme.dark_input_style())
    return layout


class _PagedDialog(QDialog):
    """A dialog with back and next buttons for the pages of a comic."""

    def __init__(self, title, parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        room = self.screen().availableGeometry()
        self.resize(min(980, room.width() - 60), min(760, room.height() - 80))
        # A rar or 7z is unpacked here once, for as long as the dialog is open.
        self._work = tempfile.TemporaryDirectory(prefix="mangadot_view_", ignore_cleanup_errors=True)
        self.finished.connect(lambda _code: self._work.cleanup())
        self._page = 0
        self.back_button = action_button("", "secondary", "back", "Previous page")
        self.back_button.clicked.connect(lambda: self.show_page(self._page - 1))
        self.next_button = action_button("", "secondary", "forward", "Next page")
        self.next_button.clicked.connect(lambda: self.show_page(self._page + 1))

    def _open(self, path, name):
        work = Path(self._work.name) / name
        work.mkdir()
        return compressor.comic_as_zip(path, work)

    def _turn_to(self, page, count):
        self._page = max(0, min(count - 1, page))
        self.back_button.setEnabled(self._page > 0)
        self.next_button.setEnabled(self._page < count - 1)
        self.back_button.setVisible(count > 1)
        self.next_button.setVisible(count > 1)


class CompareDialog(_PagedDialog):
    """`result` needs a source and an output: any two pictures, comics or videos. `start`
    is where in a source video the output starts."""

    def __init__(self, result, parent=None):
        super().__init__(f"Before and after: {result.source.name}", parent)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._source, self._output = self._open(result.source, "before"), self._open(result.output, "after")
            before, after = compressor.list_pages(self._source), compressor.list_pages(self._output)
            self._film = [self._is_film(path) for path in (self._source, self._output)]
            if self._film[0]:                       # the same moments of both
                start = getattr(result, "start", 0.0)
                self._pages = [(f"{start + float(moment or 0):.3f}", moment) for moment in after]
            else:
                self._pages = self._pairs(before, after)
        finally:
            QApplication.restoreOverrideCursor()
        layout = _dialog_body(self)
        self.view = CompareView()
        layout.addWidget(self.view, 1)
        self.info = hint_label("")
        layout.addWidget(self.info)
        row = QHBoxLayout()
        self.changes_check = QCheckBox("Show what changed")
        self.changes_check.setToolTip("Marks every changed pixel in red (D)")
        self.changes_check.toggled.connect(self._draw)
        self.colours_check = QCheckBox("Colours only")
        self.colours_check.setToolTip("Only marks where the colour changed, not the brightness (C)")
        self.colours_check.toggled.connect(self._draw)
        self.layout_toggle = SegmentedToggle([("line", "Sliding line"), ("beside", "Side by side")], CompareDialog.layout_used)
        self.layout_toggle.setToolTip("Switch with S")
        self.layout_toggle.changed.connect(self._set_layout)
        row.addWidget(self.back_button)
        row.addWidget(self.next_button)
        row.addWidget(self.changes_check)
        row.addWidget(self.colours_check)
        row.addStretch(1)
        row.addWidget(self.layout_toggle)
        layout.addLayout(row)
        self._pictures, self._text = None, ""
        self.show_page(0)

    layout_used = "line"            # for as long as the program runs

    def _set_layout(self, layout):
        CompareDialog.layout_used = layout
        self._draw(fresh=True)

    @staticmethod
    def _is_film(path):
        return Path(path).suffix.lower() in compressor.VIDEO_EXTS and not Path(path).is_dir()

    @staticmethod
    def _pairs(before, after):
        """Which pages belong together. A double page that was cut goes with both halves."""
        if len(before) != len(after):
            by_name = {name.rsplit(".", 1)[0]: name for name in before}
            stems = [(name.rsplit(".", 1)[0], name) for name in after]
            pairs = [(by_name.get(stem) or by_name.get(stem.rsplit("_", 1)[0]), name) for stem, name in stems]
            if all(source for source, _name in pairs):
                return pairs
        return list(zip(before, after))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_D and self.changes_check.isEnabled():
            self.changes_check.toggle()
        elif event.key() == Qt.Key_C and self.colours_check.isEnabled():
            self.colours_check.toggle()
        elif event.key() == Qt.Key_S and self.layout_toggle.isEnabled():
            layout = "line" if self.layout_toggle.current() == "beside" else "beside"
            self.layout_toggle.set_current(layout)
            self._set_layout(layout)
        elif event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.show_page(self._page + (1 if event.key() == Qt.Key_Right else -1))
        else:
            super().keyPressEvent(event)

    def show_page(self, page):
        count = len(self._pages)
        if not count:
            self.info.setText("There are no pages to show.")
            return
        self._turn_to(page, count)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            source_page, output_page = self._pages[self._page]
            before, size_before = compressor.load_page(self._source, source_page)
            after, size_after = compressor.load_page(self._output, output_page)
            alike = "" if before.size == after.size else f" · {before.width} x {before.height} → {after.width} x {after.height}"
            matched = compressor.line_up(before, after)
            if matched:
                alike = f" · {compressor.similarity(*matched):.1f}% alike{alike}"
        except compressor.CompressorError as e:
            self.info.setText(str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._pictures, self._matched = (before, after), matched
        self.layout_toggle.setEnabled(bool(matched))    # turned or stretched: only side by side makes sense
        where = f"Page {self._page + 1} of {count} · " if count > 1 else ""
        if count > 1 and any(self._film):
            where = f"At {clock(float(output_page or source_page or 0))} · "
        names = [Path(path).suffix[1:].upper() for path in (source_page if not self._film[0] and source_page else self._source,
                                                            output_page if not self._film[1] and output_page else self._output)]
        self._text = f"{where}{names[0]} {fmt_size(size_before)} → {names[1]} {fmt_size(size_after)}{alike}"
        self._draw(fresh=True)

    def _draw(self, *_args, fresh=False):
        if self._pictures is None:
            return
        beside = self.layout_toggle.current() == "beside" or not self._matched
        changes = self.changes_check.isChecked() and bool(self._matched)
        self.changes_check.setEnabled(bool(self._matched))
        self.colours_check.setEnabled(changes)
        before, after = self._matched if self._matched and (changes or not beside) else self._pictures
        if changes:
            after = compressor.change_map(before, after, self.colours_check.isChecked())
        if fresh:
            self.view.set_side_by_side(beside)
        self.info.setText(self._text + ("\nScroll to zoom, drag to move. Both move together." if beside else
                                        "\nDrag the line to compare, scroll to zoom, drag with the right button to move."))
        self.view.set_images(_to_qimage(before), _to_qimage(after), keep_view=not fresh)


class CropView(QWidget):
    """A picture with a rectangle to drag. `crop` is (left, top, right, bottom), 0 to 1."""

    EDGE = 12
    SMALLEST = 0.05

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setMouseTracking(True)
        self._image, self.crop, self._grab = QImage(), (0.0, 0.0, 1.0, 1.0), None
        self.changed = lambda: None
        self.only_shows = False                     # no rectangle

    def set_image(self, image):
        self._image = image
        self.update()

    def set_crop(self, crop):
        self.crop = tuple(crop) or (0.0, 0.0, 1.0, 1.0)
        self.update()
        self.changed()

    def _picture(self):
        size = self._image.size()
        if size.isEmpty():
            return QRectF()
        margin = 14
        fit = min((self.width() - 2 * margin) / size.width(), (self.height() - 2 * margin) / size.height())
        width, height = size.width() * fit, size.height() * fit
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def _box(self):
        rect, (left, top, right, bottom) = self._picture(), self.crop
        return QRectF(rect.x() + left * rect.width(), rect.y() + top * rect.height(),
                      (right - left) * rect.width(), (bottom - top) * rect.height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(Color.BG_APP))
        rect, box = self._picture(), self._box()
        if rect.isEmpty():
            return
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(rect, self._image)
        if self.only_shows:
            return
        shade = QColor(0, 0, 0, 165)
        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), box.top() - rect.top()), shade)
        painter.fillRect(QRectF(rect.left(), box.bottom(), rect.width(), rect.bottom() - box.bottom()), shade)
        painter.fillRect(QRectF(rect.left(), box.top(), box.left() - rect.left(), box.height()), shade)
        painter.fillRect(QRectF(box.right(), box.top(), rect.right() - box.right(), box.height()), shade)
        painter.setPen(QPen(QColor(Color.ACCENT), 2))
        painter.drawRect(box)
        painter.setBrush(QColor(Color.ACCENT))
        for x in (box.left(), box.center().x(), box.right()):
            for y in (box.top(), box.center().y(), box.bottom()):
                if QPointF(x, y) != box.center():
                    painter.drawRect(QRectF(x - 4, y - 4, 8, 8))

    def _sides_at(self, spot):
        box, near = self._box(), self.EDGE
        if not box.adjusted(-near, -near, near, near).contains(spot):
            return ""
        sides = "".join(name for name, distance in (
            ("l", spot.x() - box.left()), ("r", spot.x() - box.right()),
            ("t", spot.y() - box.top()), ("b", spot.y() - box.bottom())) if abs(distance) <= near)
        return sides or "move"

    def mousePressEvent(self, event):
        sides = self._sides_at(event.position())
        if sides and event.button() == Qt.LeftButton:
            self._grab = sides, event.position(), self.crop

    def mouseReleaseEvent(self, _event):
        self._grab = None

    def mouseMoveEvent(self, event):
        rect = self._picture()
        if self._grab is None or rect.isEmpty():
            sides = self._sides_at(event.position())
            self.setCursor(Qt.SizeAllCursor if sides == "move" else Qt.ArrowCursor if not sides else
                           Qt.SizeHorCursor if sides in ("l", "r") else Qt.SizeVerCursor if sides in ("t", "b") else
                           Qt.SizeFDiagCursor if sides in ("lt", "rb") else Qt.SizeBDiagCursor)
            return
        sides, start, (left, top, right, bottom) = self._grab
        x = (event.position().x() - start.x()) / rect.width()
        y = (event.position().y() - start.y()) / rect.height()
        if sides == "move":
            x, y = max(-left, min(1 - right, x)), max(-top, min(1 - bottom, y))
            left, right, top, bottom = left + x, right + x, top + y, bottom + y
        if "l" in sides:
            left = max(0.0, min(right - self.SMALLEST, left + x))
        if "r" in sides:
            right = min(1.0, max(left + self.SMALLEST, right + x))
        if sides != "move" and "t" in sides:
            top = max(0.0, min(bottom - self.SMALLEST, top + y))
        if "b" in sides:
            bottom = min(1.0, max(top + self.SMALLEST, bottom + y))
        self.set_crop((left, top, right, bottom))


class CropDialog(_PagedDialog):
    """Sets the part of a picture to keep. A comic is cropped the same way on every page."""

    def __init__(self, path, crop=(), parent=None):
        super().__init__(f"Crop: {Path(path).name}", parent)
        self._path = self._open(path, "comic")
        self._pages = compressor.list_pages(self._path)
        layout = _dialog_body(self)
        self.view = CropView()
        layout.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.info = hint_label("")
        self.all_check = QCheckBox("Use it for every file in the list")
        reset = action_button("Reset", "flat")
        reset.clicked.connect(lambda: self.view.set_crop(()))
        cancel = action_button("Cancel", "secondary")
        cancel.clicked.connect(self.reject)
        done = action_button("Crop", "primary", "check")
        done.clicked.connect(self.accept)
        for widget in (self.back_button, self.next_button):
            row.addWidget(widget)
        row.addWidget(self.info, 1)
        for widget in (self.all_check, reset, cancel, done):
            row.addWidget(widget)
        layout.addLayout(row)
        self._size = (0, 0)
        self.view.changed = self._show_size
        self.view.set_crop(crop)
        self.show_page(0)

    def show_page(self, page):
        if not self._pages:
            self.info.setText("There are no pages to show.")
            return
        self._turn_to(page, len(self._pages))
        try:
            picture, _size = compressor.load_page(self._path, self._pages[self._page])
        except compressor.CompressorError as e:
            self.info.setText(str(e))
            return
        self._size = picture.size
        self.view.set_image(_to_qimage(picture))
        self._show_size()

    def _show_size(self):
        left, top, right, bottom = self.view.crop
        width, height = self._size
        pages = f"Page {self._page + 1} of {len(self._pages)}, all are cropped alike\n" if len(self._pages) > 1 else ""
        self.info.setText(f"{pages}{width} x {height} → {round((right - left) * width)} x {round((bottom - top) * height)}")

    def crop(self):
        """() when the whole picture is kept."""
        crop = tuple(round(v, 4) for v in self.view.crop)
        return () if crop == (0, 0, 1, 1) else crop


class TrimDialog(QDialog):
    """Sets which part of a video or GIF to keep, and saves single frames of it."""

    def __init__(self, path, span=(0.0, 0.0), parent=None):
        super().__init__(parent)
        self._path = Path(path)
        try:
            self.seconds = compressor.compressor_video.look(path).seconds
        except (compressor.compressor_video.VideoError, OSError) as e:
            raise compressor.CompressorError(str(e)) from e
        self.setWindowTitle(f"Trim: {self._path.name}")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        room = self.screen().availableGeometry()
        self.resize(min(860, room.width() - 60), min(680, room.height() - 80))
        layout = _dialog_body(self)
        self.view = CropView()
        self.view.only_shows = True
        self.view.setEnabled(False)
        layout.addWidget(self.view, 1)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, max(1, round(self.seconds * 100)))
        layout.addWidget(self.slider)
        # Reading a frame takes a moment, so only the one the slider stops at is read.
        self._wait = QTimer(self, singleShot=True, interval=120)
        self._wait.timeout.connect(self._show_frame)
        self.slider.valueChanged.connect(lambda _value: self._wait.start())
        row = QHBoxLayout()
        self.start_edit, self.end_edit = QLineEdit(clock(span[0])), QLineEdit(clock(span[1] or self.seconds))
        for text, edit in (("Start here", self.start_edit), ("End here", self.end_edit)):
            button = action_button(text, "secondary")
            button.clicked.connect(lambda _checked=False, edit=edit: edit.setText(clock(self.position())))
            edit.setMaximumWidth(90)
            edit.textChanged.connect(self._check)
            row.addWidget(button)
            row.addWidget(edit)
        self.info = hint_label("")
        row.addWidget(self.info, 1)
        layout.addLayout(row)
        row = QHBoxLayout()
        frame = action_button("Save this frame", "secondary", "image", "Saves the picture above as a PNG beside the video")
        frame.clicked.connect(self._save_frame)
        row.addWidget(frame)
        row.addStretch(1)
        cancel = action_button("Cancel", "secondary")
        cancel.clicked.connect(self.reject)
        self.done_button = action_button("Trim", "primary", "check")
        self.done_button.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.done_button)
        layout.addLayout(row)
        self.slider.setValue(round(span[0] * 100))
        self._check()
        self._show_frame()

    def position(self):
        # The very end has no frame of its own.
        return min(self.slider.value() / 100, max(0.0, self.seconds - 0.05))

    def _show_frame(self):
        try:
            picture, _size = compressor.load_page(self._path, f"{self.position():.3f}")
        except compressor.CompressorError as e:
            self.info.setText(str(e))
            return
        self.view.set_image(_to_qimage(picture))

    def span(self):
        """(start, end) in seconds, 0 as the end for all the rest; None when it makes no sense."""
        try:
            start, end = (compressor.compressor_video.parse_time(edit.text()) for edit in (self.start_edit, self.end_edit))
        except ValueError:
            return None
        if end >= self.seconds - 0.06:
            end = 0.0
        return (start, end) if start < (end or self.seconds) else None

    def _check(self):
        span = self.span()
        self.done_button.setEnabled(span is not None)
        self.info.setText("Use times such as 1:15.5, the start before the end." if span is None else
                          f"Keeps {clock((span[1] or self.seconds) - span[0])} of {clock(self.seconds)}")

    def _save_frame(self):
        try:
            self.info.setText(f"Saved {compressor.save_frame(self._path, self.position()).name}")
        except (compressor.compressor_video.VideoError, OSError) as e:
            self.info.setText(f"Could not save it: {e}")


class _DayChart(QWidget):
    """Saved bytes a day, for the last 30 days."""

    DAYS = 30

    def __init__(self, entries, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(130)
        self.setMouseTracking(True)
        today = datetime.date.today()
        self._days = [today - datetime.timedelta(days=self.DAYS - 1 - i) for i in range(self.DAYS)]
        saved = dict.fromkeys(self._days, 0)
        for entry in entries:
            day = datetime.date.fromtimestamp(entry["time"])
            if day in saved:
                saved[day] += entry["before"] - entry["after"]
        self._saved = [saved[day] for day in self._days]

    def _bar(self, i):
        slot, room = self.width() / self.DAYS, self.height() - 22
        height = max(2.0, room * self._saved[i] / max(1, *self._saved))
        return QRectF(i * slot + slot * 0.15, room - height, slot * 0.7, height)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        for i, saved in enumerate(self._saved):
            painter.setBrush(QColor(Color.ACCENT) if saved else theme.accent_qcolor(45))
            painter.drawRoundedRect(self._bar(i), 3, 3)
        painter.setPen(QColor(Color.TEXT_MUTED))
        line = QRectF(0, self.height() - 18, self.width(), 18)
        painter.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, f"{self._days[0]:%d %b}")
        painter.drawText(line, Qt.AlignRight | Qt.AlignVCenter, "Today")

    def mouseMoveEvent(self, event):
        i = max(0, min(self.DAYS - 1, int(event.position().x() * self.DAYS / max(1, self.width()))))
        self.setToolTip(f"{self._days[i]:%d %B}: {fmt_size(self._saved[i])} saved")


class HistoryDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Compressor history")
        room = self.screen().availableGeometry()
        self.resize(min(820, room.width() - 60), min(640, room.height() - 80))
        entries = compressor_history.load()
        before, after = sum(e["before"] for e in entries), sum(e["after"] for e in entries)
        layout = _dialog_body(self)
        cards = QHBoxLayout()
        for value, label, kind, glyph in (
                (f"{len(entries):,}", "Files", "neutral", "image"),
                (fmt_size(before - after), "Saved in total", "accent", "save"),
                (f"{100 * (before - after) / before:.0f}%" if before else "0%", "Smaller", "success", "check")):
            cards.addWidget(StatCard(value, label, kind, glyph=glyph, clickable=False), 1)
        layout.addLayout(cards)
        layout.addWidget(section_label("Saved in the last 30 days"))
        layout.addWidget(_DayChart(entries))
        self.table = QTableWidget(len(entries), 5)
        self.table.setHorizontalHeaderLabels(["Date", "File", "Before", "After", "Saved"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        for col in range(5):
            header.setSectionResizeMode(col, QHeaderView.Stretch if col == 1 else QHeaderView.ResizeToContents)
        for row, e in enumerate(reversed(entries)):
            when = datetime.datetime.fromtimestamp(e["time"])
            cells = (f"{when:%d %b %Y}", e["name"], fmt_size(e["before"]), fmt_size(e["after"]),
                     f"{100 * (e['before'] - e['after']) / max(1, e['before']):.0f}%")
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col > 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if col == 1:
                    item.setToolTip(str(Path(e.get("folder", "")) / e["name"]))
                self.table.setItem(row, col, item)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(hint_label("Each file counts once, at the most it was ever saved. This list stays on your PC."), 1)
        clear = action_button("Clear history", "flat", "delete")
        clear.setEnabled(bool(entries))
        clear.clicked.connect(self._clear)
        row.addWidget(clear)
        close = action_button("Close", "secondary")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        layout.addLayout(row)

    def _clear(self):
        if QMessageBox.question(self, "Clear history", "Remove every entry from this list? Your files aren't touched.") \
                == QMessageBox.Yes:
            compressor_history.clear()
            self.accept()
