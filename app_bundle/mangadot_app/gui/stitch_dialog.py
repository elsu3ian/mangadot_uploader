"""The preview for "Stitch double-page spreads": shows every page before the upload, with the pages
that seem to belong together stitched already. A click stitches a page to the next one, or takes a
pair apart. compressor.make_upload_copy() makes the real pages later, from what choice() returns.
"""
import concurrent.futures
import logging
import os
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QScrollArea, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from .. import compressor
from .. import parser as parser_mod
from . import glass, theme
from .theme import Color
from .widgets import EmptyState, FooterBar, SegmentedToggle, action_button, continue_button, heading, hint_label, open_centered

_stitch = compressor.compressor_stitch
_LOOK_HEIGHT = 300                  # enough to compare the edges of two pages


class _Chapter:
    """What is known about one file, and what was picked for it."""

    def __init__(self, info):
        self.key = info.get("norm_filepath") or parser_mod.norm_filepath(info["filepath"])
        self.path = info["filepath"]
        number = info.get("number")
        self.name = f"Chapter {parser_mod.fmt_num(number)}" if number is not None else info["filename"]
        self.pages = None           # [(name, size)] once it was looked through
        self.problem = ""
        self.found = {True: (set(), 0.0), False: (set(), 0.0)}      # by right-to-left: see find_pairs
        self.picked = None          # the user's own pairs, None while the found ones are used

    def pairs(self, right_to_left):
        return self.found[right_to_left][0] if self.picked is None else self.picked


class _Reader(QObject):
    """Reads chapters on its own threads, so the window never waits."""
    looked = Signal(object, object, str)            # chapter, (pages, found) or None, problem
    page_ready = Signal(int, int, QImage)           # which request, page number, picture

    def __init__(self):
        super().__init__()
        self._stop = threading.Event()
        self._folder = tempfile.TemporaryDirectory(prefix="mangadot-stitch-", ignore_cleanup_errors=True)
        self._zips, self._locks = {}, {}
        self._request = 0
        self._lookers = concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1))
        self._shower = concurrent.futures.ThreadPoolExecutor(1)

    def look_through(self, chapters):
        for chapter in chapters:
            self._locks[chapter.key] = threading.Lock()
        for chapter in chapters:
            self._lookers.submit(self._look, chapter)

    def show(self, chapter, height):
        """Sends the pages of one chapter. What an earlier call asked for is dropped."""
        self._request += 1
        self._shower.submit(self._show, chapter, height, self._request)
        return self._request

    def close(self):
        self._stop.set()
        self._request += 1
        for pool in (self._lookers, self._shower):
            pool.shutdown(wait=True, cancel_futures=True)
        self._folder.cleanup()

    def _zip(self, chapter):
        with self._locks[chapter.key]:
            if chapter.key not in self._zips:
                work = Path(self._folder.name) / str(len(self._zips))
                work.mkdir(exist_ok=True)
                self._zips[chapter.key] = compressor.comic_as_zip(chapter.path, work)
            return self._zips[chapter.key]

    def _look(self, chapter):
        try:
            pages, sides = [], []
            for name, size, small in compressor.small_pages(self._zip(chapter), _LOOK_HEIGHT, self._stop.is_set):
                pages.append((name, size))
                sides.append((size, _stitch.edges(small) if small is not None else (None, None)))
            if not pages:
                raise compressor.CompressorError("There are no pages in it.")
            self.looked.emit(chapter, (pages, {way: _stitch.find_pairs(sides, way) for way in (True, False)}), "")
        except compressor.Stopped:
            pass
        except Exception as e:
            logging.debug("stitch preview: %s: %s", chapter.path, e)
            self.looked.emit(chapter, None, str(e) or type(e).__name__)

    def _show(self, chapter, height, request):
        def stop():
            return self._stop.is_set() or request != self._request
        try:
            for i, (_name, _size, small) in enumerate(compressor.small_pages(self._zip(chapter), height, stop)):
                if small is not None:
                    self.page_ready.emit(request, i, QImage(small.tobytes(), *small.size, small.width * 3, QImage.Format_RGB888).copy())
        except Exception as e:                      # also Stopped
            logging.debug("stitch preview: showing %s ended: %r", chapter.path, e)


class PageGrid(QWidget):
    """The pages in reading order. Stitched ones are drawn as the one page they will be."""
    changed = Signal()
    HEIGHT, GAP, CAPTION = 210, 14, 22

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.sizes, self.pictures, self.pairs, self.right_to_left = [], {}, set(), True
        self._tiles, self._at = [], -1              # [(QRect, first page, pages)], the tile under the mouse or the keys

    def set_chapter(self, sizes, pairs, right_to_left):
        self.sizes, self.pictures = sizes, {}
        self._at = -1
        self.set_pairs(pairs, right_to_left)

    def set_pairs(self, pairs, right_to_left):
        self.pairs, self.right_to_left = set(pairs), right_to_left
        self._place()

    def set_picture(self, page, image):
        self.pictures[page] = QPixmap.fromImage(image)
        self.update()

    def can_join(self, page):
        return (page + 1 < len(self.sizes) and page + 1 not in self.pairs
                and _stitch.can_join(self.sizes[page], self.sizes[page + 1]))

    def toggle(self, tile):
        page = self._tiles[tile][1]
        if page in self.pairs:
            self.pairs.discard(page)
        elif self.can_join(page):
            self.pairs.add(page)
        else:
            return
        self._place()
        self.changed.emit()

    def _width(self, page):
        size = self.sizes[page]
        return max(60, min(self.HEIGHT * 2, round(self.HEIGHT * size[0] / size[1]))) if size else 140

    def _place(self):
        self._tiles, x, y, page = [], 2, 2, 0           # 2: room for the frame
        while page < len(self.sizes):
            count = 2 if page in self.pairs else 1
            width = sum(self._width(p) for p in range(page, page + count))
            if x > 2 and x + width + 2 > self.width():
                x, y = 2, y + self.HEIGHT + self.CAPTION + self.GAP
            self._tiles.append((QRect(x, y, width, self.HEIGHT), page, count))
            x += width + self.GAP
            page += count
        self._at = min(self._at, len(self._tiles) - 1)
        self.setMinimumHeight(y + self.HEIGHT + self.CAPTION + 4)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    # ---- drawing
    def _halves(self, tile):
        """[(place, page)] of a tile, from left to right."""
        place, page, count = tile
        if count == 1:
            return [(place, page)]
        order = (page + 1, page) if self.right_to_left else (page, page + 1)
        left = self._width(order[0])
        return [(QRect(place.x(), place.y(), left, place.height()), order[0]),
                (QRect(place.x() + left, place.y(), place.width() - left, place.height()), order[1])]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        caption = painter.font()
        caption.setPixelSize(12)
        painter.setFont(caption)
        with_next = 0 <= self._at < len(self._tiles) and self._tiles[self._at][2] == 1 and self.can_join(self._tiles[self._at][1])
        for i, tile in enumerate(self._tiles):
            place, page, count = tile
            if not place.adjusted(-4, -4, 4, self.CAPTION + 4).intersects(event.rect()):
                continue
            painter.setRenderHint(QPainter.Antialiasing, False)         # it would leave a line between two halves
            for half, number in self._halves(tile):
                painter.fillRect(half, QColor(Color.BG_RAISED))
                picture = self.pictures.get(number)
                if picture is not None:
                    painter.drawPixmap(half, picture)
                elif self.sizes[number] is None:
                    painter.setPen(QColor(Color.TEXT_MUTED))
                    painter.drawText(half, Qt.AlignCenter | Qt.TextWordWrap, "Can't be shown")
            painter.setRenderHint(QPainter.Antialiasing)
            here = i == self._at or (with_next and i == self._at + 1)
            pen = QPen(QColor(Color.ACCENT if count == 2 or (here and with_next) else Color.BORDER), 2 if count == 2 or here else 1)
            if here and with_next:
                pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(place.adjusted(-1, -1, 1, 1), 4, 4)
            painter.setPen(QColor(Color.ACCENT if count == 2 else Color.TEXT_SECONDARY))
            painter.drawText(QRect(place.x(), place.bottom() + 4, place.width(), self.CAPTION - 4), Qt.AlignCenter,
                             f"{page + 1} + {page + 2}" if count == 2 else str(page + 1))
        painter.end()

    # ---- mouse and keys
    def _tile_at(self, point):
        return next((i for i, (place, _p, _c) in enumerate(self._tiles) if place.adjusted(0, 0, 0, self.CAPTION).contains(point)), -1)

    def _tip(self, tile):
        if tile < 0:
            return ""
        _place, page, count = self._tiles[tile]
        if count == 2:
            return f"Click to take pages {page + 1} and {page + 2} apart"
        if self.can_join(page):
            return f"Click to stitch pages {page + 1} and {page + 2}"
        return "This page can't be stitched to the next one"

    def _go_to(self, tile):
        if tile != self._at:
            self._at = tile
            self.setCursor(Qt.PointingHandCursor if tile >= 0 and (self._tiles[tile][2] == 2 or self.can_join(self._tiles[tile][1]))
                           else Qt.ArrowCursor)
            self.update()

    def mouseMoveEvent(self, event):
        self._go_to(self._tile_at(event.position().toPoint()))

    def leaveEvent(self, _event):
        self._go_to(-1)

    def mousePressEvent(self, event):
        tile = self._tile_at(event.position().toPoint())
        if event.button() == Qt.LeftButton and tile >= 0:
            self.toggle(tile)

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            QToolTip.showText(event.globalPos(), self._tip(self._tile_at(event.pos())), self)
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        step = {Qt.Key_Right: 1, Qt.Key_Left: -1}.get(event.key())
        if step and self._tiles:
            self._go_to(max(0, min(len(self._tiles) - 1, self._at + step)))
            scroll = self.parent().parent() if self.parent() is not None else None
            if isinstance(scroll, QScrollArea):
                middle = self._tiles[self._at][0].center()
                scroll.ensureVisible(middle.x(), middle.y(), 60, self.HEIGHT // 2 + 30)
        elif event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and self._at >= 0:
            self.toggle(self._at)
        else:
            super().keyPressEvent(event)


class StitchDialog(QDialog):
    def __init__(self, files, title="", remembered=None, parent=None):
        """remembered: what memory() returned when the same chapters were shown before."""
        super().__init__(parent)
        self.setWindowTitle(f"Stitch pages: {title}" if title else "Stitch pages")
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.WindowMaximizeButtonHint)
        glass.attach(self)
        self.chapters = [_Chapter(f) for f in files]
        self._way_picked = False                    # the reading direction, by the user
        self._left = 0
        self._request = -1
        self._reader = _Reader()
        self._reader.looked.connect(self._on_looked)
        self._reader.page_ready.connect(self._on_page)
        self._build_ui(title)
        way, picked = remembered or (None, {})
        if way is not None:
            self._way_picked = True
            self.direction.set_current(way)
        for chapter in self.chapters:
            chapter.picked = set(picked[chapter.key]) if chapter.key in picked else None
        self._left = len(self.chapters)
        self._refresh()
        self._reader.look_through(self.chapters)
        self.list.setCurrentRow(0)
        open_centered(self, 1080, 720)

    def _build_ui(self, title):
        body = QHBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(236)
        column = QVBoxLayout(side)
        column.setContentsMargins(14, 16, 14, 14)
        column.setSpacing(10)
        column.addWidget(heading("Stitch pages", glyph="book"))
        if title:
            series = hint_label(title)
            series.setTextFormat(Qt.PlainText)
            column.addWidget(series)
        self.list = QListWidget()
        self.list.setObjectName("nav")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for chapter in self.chapters:
            item = QListWidgetItem(chapter.name)
            item.setToolTip(os.path.basename(chapter.path))
            self.list.addItem(item)
        self.list.currentRowChanged.connect(self._show_chapter)
        column.addWidget(self.list, 1)
        body.addWidget(side)

        page = QVBoxLayout()
        page.setContentsMargins(18, 16, 18, 10)
        page.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = QLabel()
        self.title.setProperty("role", "heading")
        top.addWidget(self.title, 1)
        self.direction = SegmentedToggle([(True, "Right to left"), (False, "Left to right")], current=True)
        self.direction.setToolTip("How the series is read. In a manga the first page of a pair is on the right.")
        self.direction.changed.connect(self._on_direction)
        top.addWidget(self.direction)
        page.addLayout(top)
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.help = hint_label("")
        tools.addWidget(self.help, 1)
        self.found_button = action_button("Use found pairs", "flat", "refresh", "Back to the pairs that were found in this chapter")
        self.found_button.clicked.connect(lambda: self._pick(None))
        self.none_button = action_button("Take all apart", "flat", "close", "Stitch nothing in this chapter")
        self.none_button.clicked.connect(lambda: self._pick(set()))
        tools.addWidget(self.found_button)
        tools.addWidget(self.none_button)
        page.addLayout(tools)

        self.grid = PageGrid()
        self.grid.changed.connect(lambda: self._pick(set(self.grid.pairs)))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        around = QVBoxLayout(holder)
        around.setContentsMargins(3, 3, 8, 3)
        around.addWidget(self.grid)
        around.addStretch(1)
        scroll.setWidget(holder)
        self.scroll = scroll
        self.empty = EmptyState("image", "", "")
        self.views = QStackedWidget()
        self.views.addWidget(scroll)
        self.views.addWidget(self.empty)
        page.addWidget(self.views, 1)

        self.footer = FooterBar("")
        self.cancel_button = action_button("Cancel", "flat")
        self.cancel_button.clicked.connect(self.reject)
        self.footer.addWidget(self.cancel_button)
        self.continue_button = continue_button()
        self.continue_button.setAutoDefault(False)
        self.continue_button.clicked.connect(self.accept)
        self.footer.addWidget(self.continue_button)
        page.addWidget(self.footer)
        body.addLayout(page, 1)
        for button in (self.found_button, self.none_button, self.cancel_button):
            button.setAutoDefault(False)

    # ---- what was picked
    @property
    def right_to_left(self):
        return self.direction.current()

    def choice(self):
        """What to upload, for the stitch_spreads of a batch: see compressor.stitch_choice()."""
        made = {}
        for chapter in self.chapters:
            if chapter.problem:
                made[chapter.key] = True
            elif pairs := sorted(chapter.pairs(self.right_to_left)):
                names = [name for name, _size in chapter.pages]
                made[chapter.key] = {"pairs": [[names[i], names[i + 1]] for i in pairs], "rtl": self.right_to_left}
        return made

    def memory(self):
        return self.right_to_left, {c.key: set(c.picked) for c in self.chapters if c.picked is not None}

    def count(self):
        return sum(len(c.pairs(self.right_to_left)) for c in self.chapters if c.pages)

    def _current(self):
        return self.chapters[self.list.currentRow()] if 0 <= self.list.currentRow() < len(self.chapters) else None

    def _pick(self, pairs):
        chapter = self._current()
        if chapter is not None and chapter.pages:
            chapter.picked = pairs
            self._refresh()

    def _on_direction(self, _way):
        self._way_picked = True
        self._refresh()

    # ---- what is shown
    def _on_looked(self, chapter, seen, problem):
        self._left -= 1
        if seen is None:
            chapter.problem = problem
        else:
            chapter.pages, chapter.found = seen
            if chapter.picked is not None:          # from before: only what still fits
                chapter.picked = {i for i in chapter.picked if i + 1 < len(chapter.pages)}
        if not self._way_picked:
            sure = {way: sum(c.found[way][1] for c in self.chapters) for way in (True, False)}
            self.direction.set_current(sure[True] >= sure[False])
        if chapter is self._current():
            self._show_chapter()
        self._refresh()

    def _show_chapter(self, _row=0):
        chapter = self._current()
        if chapter is None:
            return
        self.title.setText(chapter.name)
        self.views.setCurrentWidget(self.scroll if chapter.pages else self.empty)
        if chapter.pages:
            self.grid.set_chapter([size for _name, size in chapter.pages], chapter.pairs(self.right_to_left), self.right_to_left)
            self.scroll.verticalScrollBar().setValue(0)
            self._request = self._reader.show(chapter, round(PageGrid.HEIGHT * self.devicePixelRatioF()))
        elif chapter.problem:
            self.empty.set_text("This chapter can't be shown", f"{chapter.problem.rstrip('.')}. MangaDot will look for its double pages itself.")
        else:
            self.empty.set_text("Looking through the pages…")
        self._refresh()

    def _on_page(self, request, page, image):
        if request == self._request:
            self.grid.set_picture(page, image)

    def _refresh(self):
        way = self.right_to_left
        for row, chapter in enumerate(self.chapters):
            pairs = len(chapter.pairs(way))
            state = ("Looking…" if chapter.pages is None and not chapter.problem else "MangaDot decides" if chapter.problem
                     else f"{pairs} stitched" if pairs else "Nothing stitched")
            self.list.item(row).setText(f"{chapter.name}\n{state}")
            self.list.item(row).setForeground(QColor(Color.TEXT_PRIMARY if pairs or not chapter.pages else Color.TEXT_SECONDARY))
        chapter = self._current()
        ready = chapter is not None and bool(chapter.pages)
        if ready:
            self.grid.set_pairs(chapter.pairs(way), way)
        self.help.setText("Click a page to stitch it to the next one. Click a stitched pair to take it apart." if ready else "")
        self.found_button.setVisible(ready and chapter.picked is not None and chapter.picked != chapter.found[way][0])
        self.none_button.setVisible(ready and bool(chapter.pairs(way)))
        used = sum(1 for c in self.chapters if c.pages and c.pairs(way))
        total = self.count()
        self.footer.note.setText(
            f"Looking for double pages, {len(self.chapters) - self._left} of {len(self.chapters)} done…" if self._left else
            f"{total} double page{'' if total == 1 else 's'} in {used} of {len(self.chapters)} chapter{'' if len(self.chapters) == 1 else 's'}."
            if total else "Nothing will be stitched.")
        self.continue_button.setEnabled(not self._left)

    def apply_theme_colors(self):
        self._refresh()
        self.grid.update()

    def done(self, result):
        self._reader.close()
        super().done(result)
