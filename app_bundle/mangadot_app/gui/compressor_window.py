"""The standalone image, comic and video compressor and converter. Needs no login.

Opened from Settings, or as an app of its own by compressor_app.py. The work itself
is in compressor.py; this file is the list and the options, and compressor_dialogs.py
has the before and after, crop and history windows.
"""
import concurrent.futures
import dataclasses
import datetime
import os
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QMimeData, QRectF, QSize, QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea,
    QSlider, QSpinBox, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from .. import compressor, compressor_history
from .. import config as config_mod
from ..util import fmt_size
from . import glass, theme, thread_is_running, workers
from .compressor_dialogs import CompareDialog, CropDialog, HistoryDialog, TrimDialog, clock
from .theme import Color
from .widgets import (
    Backdrop, Divider, EmptyState, StatCard, action_button, glyph_icon, heading, hint_label, open_centered, section_label,
)

_MODES = (
    ("lossless", "Lossless", "check", "Identical pixels, as small as they get."),
    ("visual", "Looks the same", "image", "Much smaller. Lossy, but at a quality where you shouldn't see a difference."),
    ("quality", "Choose quality", "settings", "Lossy at the quality you set."),
    ("target", "Fit a size", "speed",
     "Each file is made to fit. Lossless if that is enough, then lower quality, then fewer pixels."),
    ("convert", "Convert to another format", "refresh",
     "Every image becomes the format you pick, even if that makes it larger. Pixels stay the same where the format and "
     "the original allow it, and the quality counts for the rest."),
)
_FORMATS = (("best", "Best (smallest)"), ("keep", "Keep the format"), ("webp", "WebP"), ("avif", "AVIF"),
            ("jpeg", "JPEG"), ("png", "PNG"), ("jxl", "JPEG XL"))
_LOOKS = (("closest", "Closest"), ("normal", "Normal"), ("smaller", "Smaller files"))
_NEARLY = ((0, "None"), (1, "By 1 of 255"), (2, "By 2 of 255"), (4, "By 4 of 255"))
_SMART = (("", "Off"), ("gentle", "Gentle"), ("balanced", "Balanced"), ("strong", "Strong"))
_METADATA = (("none", "Remove"), ("no-location", "No location"), ("keep", "Keep"))
_CODECS = (("h264", "H.264"), ("h265", "H.265"), ("av1", "AV1"))
_AUDIO = (("keep", "Keep"), ("mono", "Mono"), ("mute", "Remove"))
_INTO = (("", "Keep as it is"), ("mp4", "MP4"), ("gif", "GIF"), ("webp", "WebP"), ("jxl", "JPEG XL"))
_EFFORTS = (("fast", "Fast"), ("normal", "Normal"), ("max", "Maximum (slow)"))
_TURNS = ((0, "Don't turn"), (90, "Turn right"), (180, "Upside down"), (270, "Turn left"))
_MIRRORS = (("", "Don't mirror"), ("mirror", "Left to right"), ("flip", "Top to bottom"), ("both", "Both ways"))
_SHADES = ((0, "Keep all"), (16, "16 shades"), (8, "8 shades"), (4, "4 shades"))
_SPLITS = (("", "Keep"), ("rtl", "Cut, right to left"), ("ltr", "Cut, left to right"))
_PAGES = ("Compress", "Picture", "Video", "More")
_PAGE_OPTIONS = (               # what "Reset this page" sets back, by the names in _controls()
    ("quality", "target", "look", "nearly", "format", "effort"),
    ("trim", "exact", "width", "height", "turn", "mirror", "shape", "shades", "split", "smart"),
    ("codec", "into", "fps", "film_width", "audio", "kbps", "gpu", "screen", "tracks", "opus"),
    ("saving", "metadata", "jobs", "bigger", "sharp", "rgb"))
_CONFIG_KEY = "image_compressor"
_FILES_AT_ONCE = 3
_THUMB = 44

COL_NAME, COL_BEFORE, COL_AFTER, COL_SAVED, COL_STATUS = range(5)
_DETAIL = Qt.UserRole + 1       # the file's second line
_SHARE = Qt.UserRole + 2        # 0 to 1: how full the cell's bar is


class _CompressWorker(workers.AbortableWorker):
    page_done = Signal(int, int, int)
    file_done = Signal(int, object)
    finished = Signal(bool)

    def __init__(self, jobs, out_dir, replace_originals=False):
        super().__init__()
        self._jobs = jobs               # [(row, path, options, subfolder)]
        self._out_dir = out_dir
        self._replace = replace_originals
        self.paused = False

    def _stopping(self):
        """Asked between pages. While paused it doesn't return, so nothing new starts."""
        while self.paused and not self.abort_event.is_set():
            time.sleep(0.1)
        return self.abort_event.is_set()

    def run(self):
        def one(row, path, options, subfolder):
            if self._stopping():
                return
            try:
                result = compressor.process_file(
                    path, options, Path(self._out_dir) / subfolder if self._out_dir else None,
                    progress=lambda done, total: self.page_done.emit(row, done, total),
                    stop=self._stopping, replace_original=self._replace)
            except compressor.Stopped:
                return
            self.file_done.emit(row, result)

        try:
            with concurrent.futures.ThreadPoolExecutor(_FILES_AT_ONCE) as pool:
                for job in [pool.submit(one, *job) for job in self._jobs]:
                    job.result()
        finally:
            self.finished.emit(self.abort_event.is_set())


class _ThumbnailWorker(workers.AbortableWorker):
    ready = Signal(str, bytes, int, int)
    finished = Signal()

    def __init__(self, paths, size):
        super().__init__()
        self._paths, self._size = paths, size

    def run(self):
        def one(path):
            return path, None if self.abort_event.is_set() else compressor.thumbnail(path, self._size)

        try:
            with concurrent.futures.ThreadPoolExecutor(_FILES_AT_ONCE) as pool:
                for path, im in pool.map(one, self._paths):
                    if im is not None:
                        self.ready.emit(str(path), im.tobytes(), im.width, im.height)
        finally:
            self.finished.emit()


class _RowPainter(QStyledItemDelegate):
    """Draws the file cell (thumbnail, name, details) and the cells with a small bar."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, share, column = opt.text, index.data(_SHARE), index.column()
        if column != COL_NAME and share is None:
            super().paint(painter, option, index)
            return
        opt.text, opt.icon = "", type(opt.icon)()
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        area = QRectF(opt.rect).adjusted(10, 5, -8, -5)
        if column == COL_NAME:
            picture = index.data(Qt.DecorationRole)
            frame = QRectF(area.left(), area.center().y() - _THUMB / 2, _THUMB, _THUMB)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.accent_qcolor(22))
            painter.drawRoundedRect(frame, 6, 6)
            if isinstance(picture, QPixmap) and not picture.isNull():
                size = picture.size().scaled(_THUMB, _THUMB, Qt.KeepAspectRatio)
                spot = QRectF(frame.center().x() - size.width() / 2, frame.center().y() - size.height() / 2,
                              size.width(), size.height())
                painter.drawPixmap(spot, picture, QRectF(picture.rect()))
            else:
                icon = glyph_icon("image", Color.TEXT_MUTED, 18)
                icon.paint(painter, frame.toRect().adjusted(13, 13, -13, -13))
            left = frame.right() + 10
            line = QRectF(left, area.top(), area.right() - left, area.height() / 2)
            bold = QFont(opt.font)
            bold.setWeight(QFont.DemiBold)
            self._line(painter, bold, Color.TEXT_PRIMARY, line, text, Qt.ElideMiddle, Qt.AlignLeft | Qt.AlignBottom)
            self._line(painter, opt.font, Color.TEXT_MUTED, line.translated(0, area.height() / 2),
                       index.data(_DETAIL) or "", Qt.ElideMiddle, Qt.AlignLeft | Qt.AlignTop)
        else:
            colour = index.data(Qt.ForegroundRole)
            colour = colour.color() if colour is not None else QColor(Color.ACCENT)
            bar = QRectF(area.left(), area.bottom() - 8, area.width(), 4)
            self._line(painter, opt.font, colour if column == COL_SAVED else Color.TEXT_SECONDARY,
                       QRectF(area.left(), area.top(), area.width(), area.height() - 10), text, Qt.ElideRight,
                       Qt.AlignLeft | Qt.AlignVCenter)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.accent_qcolor(35))
            painter.drawRoundedRect(bar, 2, 2)
            painter.setBrush(colour)
            painter.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * max(0.0, min(1.0, share)), 4), 2, 2)
        painter.restore()

    @staticmethod
    def _line(painter, font, colour, rect, text, elide, align):
        painter.setFont(font)
        painter.setPen(QColor(colour))
        painter.drawText(rect, align, painter.fontMetrics().elidedText(text, elide, int(rect.width())))


class _FileTable(QTableWidget):
    """Finished rows can be dragged out, to a folder or another program."""

    def __init__(self, window):
        super().__init__(0, 5)
        self._window = window
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)

    def mimeData(self, _items):
        return self._window.output_urls()


class _DropArea(QFrame):
    """What the list shows while it is empty."""

    def __init__(self, buttons):
        super().__init__()
        self.setObjectName("dropArea")
        self.set_hot(False)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(16)
        missing = [text for text, there in (("7-Zip for cbr, rar, cb7 and 7z", compressor.has_7zip()),
                                            ("ffmpeg for videos", compressor.compressor_video.available())) if not there]
        more = f"\nInstall {' and '.join(missing)}." if missing else ""
        empty = EmptyState("image", "Drop images, comics, videos or whole folders here",
                           "PNG, JPEG, WebP, AVIF, HEIC, GIF, BMP, TIFF, PSD, cbz, cbr, zip, mp4, mkv and many more.\n"
                           "You can also paste with Ctrl+V." + more)
        for label in (empty.title_label, empty.subtitle_label):
            label.setWordWrap(False)
        layout.addWidget(empty)
        row = QHBoxLayout()
        row.setAlignment(Qt.AlignCenter)
        for button in buttons:
            row.addWidget(button)
        layout.addLayout(row)

    def set_hot(self, hot):
        self.setStyleSheet(
            f"QFrame#dropArea {{ border: 2px dashed {Color.ACCENT if hot else theme.accent_rgba(90)}; border-radius: 16px; "
            f"background-color: {theme.accent_rgba(30 if hot else 8)}; }}")


class _Pages(QWidget):
    """The options in pages, with a button for each on top. A dot marks a page where
    something is set, so that nothing that changes the files is out of sight."""

    def __init__(self, titles):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        bar = QFrame()
        bar.setObjectName("pageBar")
        bar.setStyleSheet(
            f"QFrame#pageBar {{ background-color: {theme.INPUT_BG}; border: 1px solid {theme.GLASS_BORDER}; border-radius: 10px; }}"
            f"QPushButton {{ border: none; border-radius: 7px; background: transparent; color: {Color.TEXT_SECONDARY}; "
            f"font-size: 12px; font-weight: 600; padding: 6px 2px; }}"
            f"QPushButton:hover {{ color: {Color.TEXT_PRIMARY}; background-color: {theme.GLASS_BG}; }}"
            f"QPushButton:focus {{ border: 1px solid {theme.accent_rgba(140)}; }}"
            f"QPushButton:checked {{ color: {Color.TEXT_PRIMARY}; background-color: {theme.accent_rgba(55)}; }}")
        row = QHBoxLayout(bar)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self._stack = QStackedWidget()
        self._group = QButtonGroup(self)
        self._titles, self.forms, self._resets, self._scrolls = titles, [], [], []
        for i, title in enumerate(titles):
            button = QPushButton(title)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(f"Ctrl+{i + 1}")
            self._group.addButton(button, i)
            row.addWidget(button, 1)
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(0, 0, 6, 0)
            column.setSpacing(7)
            form = QVBoxLayout()
            form.setSpacing(7)
            column.addLayout(form)
            reset = QPushButton("Reset this page")
            reset.setProperty("variant", "flat")
            reset.setCursor(Qt.PointingHandCursor)
            column.addWidget(reset, 0, Qt.AlignLeft)
            column.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            self._stack.addWidget(scroll)
            self.forms.append(form)
            self._resets.append(reset)
        self._group.idClicked.connect(self.show_page)
        layout.addWidget(bar)
        layout.addWidget(self._stack, 1)
        self.show_page(0)

    def show_page(self, i):
        self._group.button(i).setChecked(True)
        self._stack.setCurrentIndex(i)

    def current(self):
        return self._stack.currentIndex()

    def on_reset(self, i, slot):
        self._resets[i].clicked.connect(slot)

    def mark(self, i, changed):
        self._group.button(i).setText(self._titles[i] + (" •" if changed else ""))
        self._resets[i].setVisible(changed)


class CompressorWindow(QWidget):
    def __init__(self, files=(), parent=None):
        super().__init__(parent)
        glass.attach(self)
        self.setWindowTitle("MangaDot Image Compressor")
        self.setAcceptDrops(True)
        self.theme_id = theme.get_theme_id()
        self._files, self._results = [], {}         # results by row
        self._crops, self._spans = {}, {}           # by path; a span is (start, end) in seconds
        self._recent = []                           # what was compared last, newest first
        self._subfolders = {}                       # by path: where it was below the folder that was added
        self._replaced, self._replacing = {}, False
        self._thread = self._worker = None
        self._thumb_thread = self._thumb_worker = None
        self._thumb_queue, self._thumbs = [], {}    # pictures by path
        self._close_when_done = False
        self._build_ui()
        self._defaults = {key: self._value(widget) for key, widget in self._controls().items()}
        self._load_options()
        self._refresh()
        self.add_paths(files)
        open_centered(self, 1220, 800)

    # ---- building
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        backdrop = Backdrop()
        outer.addWidget(backdrop)
        page = QVBoxLayout(backdrop)
        page.setContentsMargins(18, 14, 18, 14)
        page.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(heading("Image compressor", "Make images, comics and videos smaller, or convert them. "
                              "Your originals are kept unless you choose to replace them.", glyph="image"), 1)
        self.history_button = action_button("History", "secondary", "history", "What you have saved so far (Ctrl+H)")
        self.history_button.clicked.connect(lambda: HistoryDialog(self).exec())
        top.addWidget(self.history_button, 0, Qt.AlignVCenter)
        page.addLayout(top)
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addLayout(self._build_list(), 1)
        body.addWidget(self._build_options())
        page.addLayout(body, 1)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(20)
        self.progress.setFormat("%v / %m files")
        self.progress.hide()
        page.addWidget(self.progress)
        row = QHBoxLayout()
        self.summary = QLabel()
        self.summary.setProperty("role", "subheading")
        self.summary.setWordWrap(True)
        row.addWidget(self.summary, 1)
        self.pause_button = action_button("Pause", "secondary", "pause")
        self.pause_button.clicked.connect(self._pause)
        row.addWidget(self.pause_button)
        self.stop_button = action_button("Stop", "danger", "stop")
        self.stop_button.clicked.connect(self._stop)
        row.addWidget(self.stop_button)
        self.start_button = action_button("Compress", "primary", "lightning", "Ctrl+Enter")
        self.start_button.setMinimumWidth(150)
        self.start_button.clicked.connect(self._start)
        row.addWidget(self.start_button)
        page.addLayout(row)
        for keys, slot in ((QKeySequence.Paste, self._paste), (QKeySequence.Open, self._pick_files),
                           ("Ctrl+Shift+O", self._pick_folder), ("Ctrl+Return", self.start_button.click),
                           ("Ctrl+Enter", self.start_button.click), ("Ctrl+H", self.history_button.click),
                           *((f"Ctrl+{i + 1}", lambda i=i: self.pages.show_page(i)) for i in range(len(_PAGES)))):
            QShortcut(QKeySequence(keys), self, slot)

    def _button(self, text, variant, glyph, slot, tip=""):
        button = action_button(text, variant, glyph, tip)
        button.clicked.connect(slot)
        return button

    def _build_list(self):
        column = QVBoxLayout()
        column.setSpacing(10)
        buttons = QHBoxLayout()
        self.add_button = self._button("Add files", "secondary", "add", self._pick_files, "Ctrl+O")
        self.folder_button = self._button("Add folder", "secondary", "folder", self._pick_folder, "Ctrl+Shift+O")
        pack_tip = "Turn a folder of images into a cbz. Every subfolder with images becomes its own cbz."
        self.pack_button = self._button("Folder to cbz", "secondary", "book", self._pick_image_folder, pack_tip)
        self.clear_button = self._button("Clear", "flat", "delete", self._clear, "Take everything off the list")
        self.cut_button = self._button("Trim", "secondary", "clock", self._cut, "Choose the part of the video to keep")
        self.crop_button = self._button("Crop", "secondary", "edit", self._crop, "Choose the part of the picture to keep")
        self.compare_button = self._button("Compare", "secondary", "search", self._compare,
                                           "Before and after (Enter). Select two files to compare them with each other.")
        self.open_button = self._button("Open folder", "secondary", "open", self._open_folder)
        for button in (self.add_button, self.folder_button, self.pack_button, self.clear_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        for button in (self.cut_button, self.crop_button, self.compare_button, self.open_button):
            buttons.addWidget(button)
        column.addLayout(buttons)

        self.table = _FileTable(self)
        self.table.setHorizontalHeaderLabels(["File", "Before", "After", "Saved", "Result"])
        self.table.setItemDelegate(_RowPainter(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(_THUMB + 14)
        self.table.setIconSize(QSize(_THUMB, _THUMB))
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        self.table.horizontalHeaderItem(COL_NAME).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.horizontalHeaderItem(COL_STATUS).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        for col, width in ((COL_BEFORE, 88), (COL_AFTER, 88), (COL_SAVED, 92), (COL_STATUS, 176)):
            self.table.setColumnWidth(col, width)
        self.table.itemSelectionChanged.connect(self._refresh)
        self.table.itemDoubleClicked.connect(lambda _item: self._compare())
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_menu)
        remove = QShortcut(QKeySequence.Delete, self.table, self._remove_selected)
        remove.setContext(Qt.WidgetShortcut)
        for key in (Qt.Key_Return, Qt.Key_Enter):
            QShortcut(QKeySequence(key), self.table, self._compare).setContext(Qt.WidgetShortcut)
        self.drop_area = _DropArea((self._button("Add files", "primary", "add", self._pick_files),
                                    self._button("Add folder", "secondary", "folder", self._pick_folder, "Ctrl+Shift+O"),
                                    self._button("Folder to cbz", "secondary", "book", self._pick_image_folder, pack_tip)))
        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_area)
        self.stack.addWidget(self.table)
        column.addWidget(self.stack, 1)

        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.files_card = StatCard("0", "Files done", "neutral", glyph="list", clickable=False)
        self.before_card = StatCard("–", "Before", "neutral", glyph="image", clickable=False)
        self.after_card = StatCard("–", "After", "accent", glyph="save", clickable=False)
        self.saved_card = StatCard("–", "Change", "success", glyph="check", clickable=False)
        for card in (self.files_card, self.before_card, self.after_card, self.saved_card):
            cards.addWidget(card, 1)
        self.cards = QWidget()
        cards.setContentsMargins(0, 0, 0, 0)
        self.cards.setLayout(cards)
        column.addWidget(self.cards)
        return column

    def _combo(self, choices):
        combo = QComboBox()
        # Two sit side by side in a narrow panel, whatever their longest choice is.
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(6)
        for value, label in choices:
            combo.addItem(label, value)
            combo.setItemData(combo.count() - 1, label, Qt.ToolTipRole)
        return combo

    def _spin(self, low, high, value, suffix="", zero=""):
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setSuffix(suffix)
        spin.setSpecialValueText(zero)
        return spin

    def _build_modes(self):
        tiles = QWidget()
        grid = QGridLayout(tiles)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self.mode_group = QButtonGroup(self)
        self._mode_buttons = {}
        for i, (value, label, glyph, hint) in enumerate(_MODES):
            tile = QPushButton(label)
            tile.setCheckable(True)
            tile.setCursor(Qt.PointingHandCursor)
            tile.setToolTip(hint)
            tile.setIcon(glyph_icon(glyph, Color.ACCENT, 16))
            tile.setMinimumHeight(40)
            tile.setStyleSheet(
                f"QPushButton {{ text-align: left; padding: 6px 9px; border-radius: 10px; font-size: 12px; font-weight: 600; "
                f"color: {Color.TEXT_SECONDARY}; background-color: {theme.INPUT_BG}; border: 1px solid {theme.GLASS_BORDER}; }}"
                f"QPushButton:hover {{ border-color: {theme.accent_rgba(140)}; }}"
                f"QPushButton:checked {{ color: {Color.TEXT_PRIMARY}; background-color: {theme.accent_rgba(40)}; "
                f"border: 1px solid {Color.ACCENT}; }}")
            self.mode_group.addButton(tile, i)
            self._mode_buttons[value] = tile
            grid.addWidget(tile, i // 2, i % 2, 1, 2 if value == "convert" else 1)
        self._mode_buttons["lossless"].setChecked(True)
        self.mode_group.idToggled.connect(lambda _id, on: on and self._refresh())
        return tiles

    def _build_options(self):
        content = QFrame()
        content.setProperty("glass", "true")
        content.setFixedWidth(356)
        panel = QVBoxLayout(content)
        panel.setContentsMargins(12, 12, 12, 12)
        panel.setSpacing(7)
        self.pages = _Pages(_PAGES)
        panel.addWidget(self.pages, 1)
        form, picture, video, more = self.pages.forms

        def field(label, widget, layout):
            text = QLabel(label)
            text.setProperty("role", "muted")
            layout.addWidget(text)
            widget.setMinimumHeight(32)
            layout.addWidget(widget)
            return widget

        def pairs(layout, fields):
            grid = QGridLayout()
            grid.setHorizontalSpacing(8)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            for i, (label, widget) in enumerate(fields):
                cell = QVBoxLayout()
                cell.setSpacing(3)
                field(label, widget, cell)
                grid.addLayout(cell, i // 2, i % 2)
            layout.addLayout(grid)

        form.addWidget(self._build_modes())
        self.mode_hint = hint_label("")
        form.addWidget(self.mode_hint)
        self.quality_spin = self._spin(1, 100, 82)
        self.quality_spin.setFixedWidth(70)
        self.quality_slider = QSlider(Qt.Horizontal)
        self.quality_slider.setRange(1, 100)
        self.quality_slider.setValue(82)
        self.quality_slider.valueChanged.connect(self.quality_spin.setValue)
        self.quality_spin.valueChanged.connect(self.quality_slider.setValue)
        self.quality_box = QWidget()
        box = QHBoxLayout(self.quality_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.quality_slider, 1)
        box.addWidget(self.quality_spin)
        form.addWidget(self.quality_box)
        self.target_spin = QDoubleSpinBox()
        self.target_spin.setRange(0.01, 5000)
        self.target_spin.setDecimals(2)
        self.target_spin.setValue(1.0)
        self.target_spin.setSuffix(" MB")
        self.target_box = QWidget()
        box = QVBoxLayout(self.target_box)
        box.setContentsMargins(0, 0, 0, 0)
        field("Largest size per file", self.target_spin, box)
        form.addWidget(self.target_box)
        self.look_combo = self._combo(_LOOKS)
        self.nearly_combo = self._combo(_NEARLY)
        self.nearly_combo.setToolTip("Lets pixels be off by a hair, where nobody can see it. Black and white pages get 10 to 20% smaller.")
        self.look_box, self.nearly_box = QWidget(), QWidget()
        for holder, label, combo in ((self.look_box, "How close", self.look_combo),
                                     (self.nearly_box, "Allowed difference", self.nearly_combo)):
            box = QVBoxLayout(holder)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(3)
            field(label, combo, box)
            form.addWidget(holder)
        self._writable = compressor.output_formats() if compressor.available() else []
        self._others = compressor.other_formats() if compressor.available() else []
        self.format_combo = self._combo([f for f in _FORMATS if f[0] in ("best", "keep", *self._writable)])
        self.effort_combo = self._combo(_EFFORTS)
        pairs(form, (("Save as", self.format_combo), ("Effort", self.effort_combo)))

        self.width_spin = self._spin(0, 65535, 0, " px", "No limit")
        self.height_spin = self._spin(0, 65535, 0, " px", "No limit")
        self.turn_combo = self._combo(_TURNS)
        self.mirror_combo = self._combo(_MIRRORS)
        self.shape_edit = QLineEdit()
        self.shape_edit.setPlaceholderText("Such as 2:3")
        self.shape_edit.setToolTip("Stretches every picture to these proportions. Leave it empty to keep the shape.")
        self.shape_edit.textChanged.connect(self._refresh)
        self.shades_combo = self._combo(_SHADES)
        self.split_combo = self._combo(_SPLITS)
        self.split_combo.setToolTip("Cuts the double pages of comics in two, in the order they are read. Manga reads right to left.")
        self.smart_combo = self._combo(_SMART)
        self.smart_combo.setToolTip("Shrinks each picture to the size its own detail needs. "
                                    "Good for scans that were enlarged. Sharp pages stay as they are.")
        self.trim_check = QCheckBox("Cut off plain borders and black bars")
        self.exact_check = QCheckBox("Crop JPEGs to the exact pixel")
        self.exact_check.setToolTip("A JPEG is cropped without any loss, but only in steps of 8 or 16 pixels. "
                                    "With this it is cropped exactly, and has to be compressed again.")
        picture.addWidget(self.trim_check)
        picture.addWidget(self.exact_check)
        pairs(picture, (("Largest width", self.width_spin), ("Largest height", self.height_spin),
                        ("Turn", self.turn_combo), ("Mirror", self.mirror_combo),
                        ("Stretch to", self.shape_edit), ("B&W pages", self.shades_combo),
                        ("Double pages", self.split_combo), ("Smart resize", self.smart_combo)))
        self._build_video_options(video, pairs)

        self.saving_spin = self._spin(0, 90, 0, " %", "Any")
        field("Smallest saving", self.saving_spin, more)
        self.bigger_check = QCheckBox("Convert even if the file gets bigger")
        self.metadata_combo = self._combo(_METADATA)
        self.jobs_spin = self._spin(0, 64, 0, "", "Automatic")
        pairs(more, (("Camera, author, place", self.metadata_combo), ("Images at once", self.jobs_spin)))
        self.sharp_check = QCheckBox("Keep coloured edges sharp (WebP)")
        self.sharp_check.setChecked(True)
        self.sharp_check.setToolTip("Lossy WebP blurs coloured letters and lines a little. Pages where that shows get a correction.")
        self.rgb_check = QCheckBox("Keep grey pictures in colour format")
        self.rgb_check.setToolTip("Grey pictures are stored without colour, which is smaller. A few programs can't show that.")
        for check in (self.bigger_check, self.sharp_check, self.rgb_check):
            more.addWidget(check)

        panel.addWidget(Divider())
        panel.addWidget(section_label("Save to"))
        self.out_label = hint_label("")
        panel.addWidget(self.out_label)
        row = QHBoxLayout()
        self.out_button = self._button("Choose folder", "secondary", "folder", self._pick_out_dir)
        self.out_reset = self._button("Default", "flat", None, lambda: self._set_out_dir(""))
        row.addWidget(self.out_button)
        row.addWidget(self.out_reset)
        row.addStretch(1)
        panel.addLayout(row)
        self.replace_check = QCheckBox("Replace the original files")
        self.replace_check.setToolTip("The results take the place of your files, which go to the Recycle Bin. "
                                      "You are asked before it starts.")
        self.replace_check.toggled.connect(self._refresh)
        panel.addWidget(self.replace_check)
        self._set_out_dir("")

        self.format_combo.currentIndexChanged.connect(self._refresh)
        for i, keys in enumerate(_PAGE_OPTIONS):
            self.pages.on_reset(i, lambda _=False, keys=keys: self._reset(keys))
        for widget in self._controls().values():
            changed = (widget.currentIndexChanged if isinstance(widget, QComboBox) else widget.toggled if isinstance(widget, QCheckBox)
                       else widget.textChanged if isinstance(widget, QLineEdit) else widget.valueChanged)
            changed.connect(self._mark_pages)
        self.options_panel = content
        return content

    def _build_video_options(self, form, pairs):
        self.codec_combo, self.audio_combo, self.into_combo = (self._combo(c) for c in (_CODECS, _AUDIO, _INTO))
        self.codec_combo.setToolTip("H.264 plays anywhere. H.265 is smaller and AV1 the smallest, but older devices can't play them.")
        self.into_combo.setToolTip("Makes an animation of a video, or a video of a GIF")
        self.kbps_spin = self._spin(0, 512, 0, " kbit/s", "Automatic")
        self.fps_spin = self._spin(0, 120, 0, " a second", "As it is")
        self.film_width_spin = self._spin(0, 7680, 0, " px", "As it is")
        pairs(form, (("Video format", self.codec_combo), ("Turn into", self.into_combo), ("Frames", self.fps_spin),
                     ("Width", self.film_width_spin), ("Sound", self.audio_combo), ("Sound quality", self.kbps_spin)))
        self.gpu_check = QCheckBox("Use the graphics card")
        self.gpu_check.setToolTip("Much faster, but the file is larger for the same look")
        self.screen_check = QCheckBox("It is a recording of a screen")
        self.tracks_check = QCheckBox("Keep every audio track")
        self.opus_check = QCheckBox("Sound as Opus (smaller)")
        for check in (self.gpu_check, self.screen_check, self.tracks_check, self.opus_check):
            form.addWidget(check)
        form.insertWidget(0, hint_label("For videos and animated pictures." if compressor.compressor_video.available() else
                                        compressor.compressor_video.NO_FFMPEG + ", then open this window again."))

    # ---- options
    def mode(self):
        return _MODES[self.mode_group.checkedId()][0]

    def set_mode(self, mode):
        self._mode_buttons.get(mode, self._mode_buttons["lossless"]).setChecked(True)

    def options(self):
        """Raises ValueError when the shape can't be understood."""
        fmt, mirror = self.format_combo.currentData(), self.mirror_combo.currentData()
        video = compressor.VideoOptions(
            codec=self.codec_combo.currentData(), gpu=self.gpu_check.isChecked(), screen=self.screen_check.isChecked(),
            audio=self.audio_combo.currentData(), audio_kbps=self.kbps_spin.value(), all_tracks=self.tracks_check.isChecked(),
            opus=self.opus_check.isChecked(), into=self.into_combo.currentData(), fps=self.fps_spin.value(),
            width=self.film_width_spin.value())
        return compressor.Options(
            mode=self.mode(), fmt=fmt, quality=self.quality_spin.value(),
            target_bytes=int(self.target_spin.value() * 1024 * 1024), effort=self.effort_combo.currentData(),
            max_width=self.width_spin.value(), max_height=self.height_spin.value(),
            smart_resize=self.smart_combo.currentData(), split=self.split_combo.currentData(), rotate=self.turn_combo.currentData(),
            mirror=mirror in ("mirror", "both"), flip=mirror in ("flip", "both"),
            shape=compressor.parse_shape(self.shape_edit.text()), trim=self.trim_check.isChecked(),
            bw_shades=self.shades_combo.currentData(), metadata=self.metadata_combo.currentData(),
            look=self.look_combo.currentData(), near_lossless=self.nearly_combo.currentData(),
            sharp_colour=self.sharp_check.isChecked(), keep_rgb=self.rgb_check.isChecked(),
            exact_crop=self.exact_check.isChecked(), video=video, min_saving=self.saving_spin.value(),
            allow_bigger=self.bigger_check.isChecked() and fmt not in ("best", "keep"))

    def _controls(self):
        return {"format": self.format_combo, "effort": self.effort_combo, "turn": self.turn_combo,
                "mirror": self.mirror_combo, "shape": self.shape_edit, "smart": self.smart_combo, "split": self.split_combo,
                "shades": self.shades_combo, "quality": self.quality_spin, "target": self.target_spin,
                "width": self.width_spin, "height": self.height_spin, "saving": self.saving_spin,
                "bigger": self.bigger_check, "trim": self.trim_check, "metadata": self.metadata_combo,
                "look": self.look_combo, "nearly": self.nearly_combo, "sharp": self.sharp_check, "rgb": self.rgb_check,
                "exact": self.exact_check, "jobs": self.jobs_spin, "codec": self.codec_combo, "into": self.into_combo,
                "audio": self.audio_combo, "kbps": self.kbps_spin, "fps": self.fps_spin, "film_width": self.film_width_spin,
                "gpu": self.gpu_check, "screen": self.screen_check, "tracks": self.tracks_check, "opus": self.opus_check}

    def _load_options(self):
        saved = config_mod.load_config().get(_CONFIG_KEY)
        if not isinstance(saved, dict):
            return
        self.set_mode(saved.get("mode"))
        self._fill_formats()
        for key, widget in self._controls().items():
            value = saved.get(key)
            if value is None:
                continue
            if isinstance(value, bool):         # these two were checkboxes once
                value = {"smart": "balanced" if value else "", "metadata": "keep" if value else "none"}.get(key, value)
            self._set_value(widget, value)
        self._set_out_dir(str(saved.get("folder") or ""))

    @staticmethod
    def _value(widget):
        return (widget.currentData() if isinstance(widget, QComboBox) else widget.isChecked() if isinstance(widget, QCheckBox) else
                widget.text() if isinstance(widget, QLineEdit) else widget.value())

    @staticmethod
    def _set_value(widget, value):
        if isinstance(widget, QComboBox):
            widget.setCurrentIndex(max(0, widget.findData(value)))
        elif isinstance(widget, QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QLineEdit):
            widget.setText(str(value))
        elif isinstance(value, (int, float)):
            widget.setValue(value if isinstance(widget, QDoubleSpinBox) else int(value))

    def _reset(self, keys):
        controls = self._controls()
        for key in keys:
            self._set_value(controls[key], self._defaults[key])

    def _mark_pages(self, *_):
        if not hasattr(self, "_defaults"):
            return
        controls = self._controls()
        for i, keys in enumerate(_PAGE_OPTIONS):
            # Converting has no "Best", so there the format is always another one.
            self.pages.mark(i, any(self._value(controls[key]) != self._defaults[key] for key in keys
                                   if key != "format" or self.mode() != "convert"))

    def _save_options(self):
        values = {"folder": self._out_dir, "mode": self.mode(),
                  **{key: self._value(widget) for key, widget in self._controls().items()}}
        config_mod.remember_setting_force(_CONFIG_KEY, values)

    def _set_out_dir(self, folder):
        self._out_dir = folder
        self._refresh_out_label()
        self.out_reset.setVisible(bool(folder))

    def _refresh_out_label(self):
        self.out_label.setText("In place of the originals" if self.replace_check.isChecked() else
                               self._out_dir or 'A "compressed" folder beside each file')

    def _pick_out_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "Save to", self._out_dir)
        if folder:
            self._set_out_dir(folder)

    # ---- the list
    def is_running(self):
        return self._thread is not None and thread_is_running(self._thread)

    def add_paths(self, paths, pack=False):
        """Adds the images and comics in `paths`, or with `pack` the folders of images."""
        if self.is_running() or not paths:
            return
        def find(paths):
            if pack:
                return compressor.find_image_folders(paths)
            places = compressor.find_files_in(paths)
            self._subfolders.update(places)
            return places

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            known = {os.path.normcase(str(p)) for p in self._files}
            found = [p for p in find(paths) if os.path.normcase(str(p)) not in known]
        finally:
            QApplication.restoreOverrideCursor()
        for path in found:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._files.append(path)
            self._show_waiting(row)
        self._refresh()
        self._load_thumbnails(found)
        if not found:
            self.summary.setText("No new folders with images there." if pack else "No new images, comics or videos there.")

    def _show_waiting(self, row):
        path = self._files[row]
        folder = path.is_dir()
        try:
            size = f"{len(compressor.list_pages(path))} image(s)" if folder else fmt_size(path.stat().st_size)
        except OSError:
            size = "–"
        name = QTableWidgetItem(f"{path.name} (folder)" if folder else path.name)
        name.setToolTip(str(path))
        kind = "Folder to cbz" if folder else path.suffix[1:].upper()
        name.setData(_DETAIL, f"{kind} · {'cropped · ' if self._crops.get(path) else ''}{self._span_text(path)}{path.parent}")
        if path in self._thumbs:
            name.setData(Qt.DecorationRole, self._thumbs[path])
        self.table.setItem(row, COL_NAME, name)
        for col, text in ((COL_BEFORE, size), (COL_AFTER, "–"), (COL_SAVED, "–"), (COL_STATUS, "Waiting")):
            self._set_cell(row, col, text)

    def _span_text(self, path):
        start, end = self._spans.get(path) or (0, 0)
        return f"{clock(start)} to {clock(end) if end else 'the end'} · " if start or end else ""

    def _set_cell(self, row, col, text, colour=None, share=None, tip=""):
        item = QTableWidgetItem(text)
        if col == COL_STATUS:
            item.setToolTip(tip or text)
        else:
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if colour:
            item.setForeground(QColor(colour))
        if share is not None:
            item.setData(_SHARE, float(share))
        self.table.setItem(row, col, item)

    def _load_thumbnails(self, paths=()):
        self._thumb_queue += [p for p in paths if p not in self._thumbs]
        if self._thumb_worker is not None or not self._thumb_queue:
            return
        batch, self._thumb_queue = self._thumb_queue, []
        worker = _ThumbnailWorker(batch, round(_THUMB * self.devicePixelRatioF()))
        worker.ready.connect(self._on_thumbnail)
        self._thumb_thread, self._thumb_worker = workers.run_worker(worker, on_finished=self._on_thumbnails_done, owner=self)

    def _on_thumbnail(self, name, data, width, height):
        path = Path(name)
        picture = QPixmap.fromImage(QImage(data, width, height, width * 4, QImage.Format_RGBA8888))
        self._thumbs[path] = picture
        if path in self._files:
            item = self.table.item(self._files.index(path), COL_NAME)
            if item is not None:
                item.setData(Qt.DecorationRole, picture)

    def _on_thumbnails_done(self):
        self._thumb_thread = self._thumb_worker = None
        self._load_thumbnails()

    def _pick_files(self):
        kinds = (compressor.ALL_IMAGE_EXTS, compressor.ARCHIVE_EXTS, compressor.VIDEO_EXTS)
        filters = [f"{name} ({' '.join(f'*{ext}' for ext in exts)})" for name, exts in
                   (("Everything", sum(kinds, ())), ("Images", kinds[0]), ("Comics", kinds[1]), ("Videos", kinds[2]))]
        files, _ = QFileDialog.getOpenFileNames(self, "Add files", "", ";;".join(filters))
        self.add_paths(files)

    def _pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add folder")
        if folder:
            self.add_paths([folder])

    def _pick_image_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Folder to cbz")
        if folder:
            self.add_paths([folder], pack=True)

    def _paste(self):
        """Adds copied files, or a copied picture after saving it in the Pictures folder."""
        copied = QApplication.clipboard().mimeData()
        if self.is_running() or copied is None:
            return
        files = [Path(url.toLocalFile()) for url in copied.urls() if url.isLocalFile()]
        if files:
            self.add_paths(files)
        elif copied.hasImage():
            folder = Path(QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)) / "MangaDot Compressor"
            path = folder / f"Pasted {datetime.datetime.now():%Y-%m-%d %H.%M.%S.%f}.png"
            try:
                folder.mkdir(parents=True, exist_ok=True)
                saved = QApplication.clipboard().image().save(str(path), "PNG")
            except OSError:
                saved = False
            if saved:
                self.add_paths([path])
            else:
                self.summary.setText("The pasted picture could not be saved.")

    def _selected_rows(self):
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def _remove_selected(self):
        gone = set(self._selected_rows())
        if self.is_running() or not gone:
            return
        kept = [row for row in range(len(self._files)) if row not in gone]
        self._results = {new: self._results[old] for new, old in enumerate(kept) if old in self._results}
        self._files = [self._files[row] for row in kept]
        for row in sorted(gone, reverse=True):
            self.table.removeRow(row)
        self._refresh()

    def _clear(self):
        self._files, self._results, self._replaced, self._crops, self._thumbs = [], {}, {}, {}, {}
        self._spans, self._subfolders = {}, {}
        self._thumb_queue = []
        self.table.setRowCount(0)
        self._refresh()

    def _show_menu(self, spot):
        rows = self._selected_rows()
        if not rows:
            return
        menu = QMenu(self)
        made = self.output_urls().hasUrls()
        for text, slot, usable in (
                ("Compare", self._compare, self.compare_button.isEnabled()),
                ("Crop...", self._crop, self.crop_button.isEnabled()),
                ("Trim...", self._cut, self.cut_button.isEnabled()),
                ("Do these first", self._move_up, not self.is_running() and len(rows) < len(self._files)),
                ("Copy the result", lambda: QApplication.clipboard().setMimeData(self.output_urls()), made),
                ("Open the result's folder", self._open_folder, made),
                ("Take off the list", self._remove_selected, not self.is_running())):
            menu.addAction(text, slot).setEnabled(usable)
        recent = menu.addMenu("Recent comparisons")
        for pair in self._recent:
            recent.addAction(f"{pair.source.name} and {pair.output.name}", lambda pair=pair: self._show_comparison(pair))
        recent.setEnabled(bool(self._recent))
        menu.exec(self.table.viewport().mapToGlobal(spot))

    def _move_up(self):
        """Puts the selected rows at the top, where the work starts."""
        rows = self._selected_rows()
        order = rows + [row for row in range(len(self._files)) if row not in rows]
        self._files = [self._files[row] for row in order]
        self._results = {new: self._results[old] for new, old in enumerate(order) if old in self._results}
        for row in range(len(self._files)):
            self._show_waiting(row)
            if row in self._results:
                self._show_result(row, self._results[row])
        self.table.clearSelection()
        self._refresh()

    def output_urls(self):
        """The results of the selected rows, for the clipboard or for dragging."""
        made = [self._results[r].output for r in self._selected_rows() if r in self._results]
        data = QMimeData()
        if any(made):                   # an empty list would still count as having files
            data.setUrls([QUrl.fromLocalFile(str(p)) for p in made if p])
        return data

    def _selected_result(self):
        rows = self._selected_rows()
        return self._results.get(rows[0]) if rows else None

    def _comparison(self):
        """What Compare would show: the two selected files, or one file before and after."""
        rows = self._selected_rows()
        if len(rows) == 2:
            source, output = (self._files[row] for row in rows)
            return SimpleNamespace(source=source, output=output, start=0.0) if source.exists() and output.exists() else None
        result = self._selected_result() if len(rows) == 1 else None
        # A replaced original is gone, so there is nothing to compare with.
        if result is None or result.output is None or result.output == result.source or not result.source.exists():
            return None
        return result

    def _is_film(self, row):
        return self._files[row].suffix.lower() in (*compressor.VIDEO_EXTS, ".gif") and not self._files[row].is_dir()

    def _cut(self):
        rows = [row for row in self._selected_rows() if self._is_film(row)]
        if self.is_running() or not rows:
            return
        try:
            dialog = TrimDialog(self._files[rows[0]], self._spans.get(self._files[rows[0]], (0.0, 0.0)), self)
        except compressor.CompressorError as e:
            self.summary.setText(str(e))
            return
        if dialog.exec():
            self.set_span(rows, dialog.span())

    def set_span(self, rows, span):
        for row in rows:
            self._spans[self._files[row]] = span
            self._results.pop(row, None)
            self._show_waiting(row)
        self._refresh()

    def _compare(self):
        pair = self._comparison()
        if pair is not None:
            self._show_comparison(pair)

    def _show_comparison(self, pair):
        if not (pair.source.exists() and pair.output.exists()):
            self.summary.setText("One of those two files is gone.")
            return
        others = [p for p in self._recent if (p.source, p.output) != (pair.source, pair.output)]
        self._recent = [pair, *others][:10]
        try:
            CompareDialog(pair, self).exec()
        except compressor.CompressorError as e:
            self.summary.setText(str(e))

    def _crop(self):
        rows = self._selected_rows()
        if self.is_running() or not rows:
            return
        try:
            dialog = CropDialog(self._files[rows[0]], self._crops.get(self._files[rows[0]], ()), self)
        except compressor.CompressorError as e:
            self.summary.setText(str(e))
            return
        if dialog.exec():
            self.set_crop(range(len(self._files)) if dialog.all_check.isChecked() else rows, dialog.crop())

    def set_crop(self, rows, crop):
        for row in rows:
            self._crops[self._files[row]] = crop
            self._results.pop(row, None)
            self._show_waiting(row)
        self._refresh()

    def _open_folder(self):
        result = self._selected_result() or next((r for r in self._results.values() if r.output), None)
        if result is not None and result.output is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.output.parent)))

    def _refresh(self, *_):
        running = self.is_running()
        mode = self.mode()
        self.mode_hint.setText(next(hint for value, _label, _glyph, hint in _MODES if value == mode))
        self._fill_formats()
        self._mark_pages()
        fmt = self.format_combo.currentData()
        # Only what a format can lose needs a quality.
        self.quality_box.setVisible(mode == "quality" or (mode == "convert" and fmt in ("jpeg", "webp", "avif", "jxl", "jp2", "heic", "pdf")))
        self.look_box.setVisible(mode == "visual")
        self.nearly_box.setVisible(mode == "lossless")
        self.target_box.setVisible(mode == "target")
        self.bigger_check.setEnabled(fmt not in ("best", "keep") and mode != "convert")
        replacing = self.replace_check.isChecked()
        self.out_button.setEnabled(not replacing)
        self.out_reset.setEnabled(not replacing)
        self._refresh_out_label()
        for widget in (self.options_panel, self.add_button, self.folder_button, self.pack_button):
            widget.setEnabled(not running)
        some = bool(self._files)
        self.stack.setCurrentWidget(self.table if some else self.drop_area)
        for widget in (self.cards, self.add_button, self.folder_button, self.pack_button, self.clear_button, self.crop_button, self.cut_button,
                       self.compare_button, self.open_button):
            widget.setVisible(some)
        self.clear_button.setEnabled(not running)
        self.crop_button.setEnabled(bool(self._selected_rows()) and not running)
        self.cut_button.setEnabled(any(self._is_film(row) for row in self._selected_rows()) and not running)
        self.cut_button.setVisible(any(self._is_film(row) for row in range(len(self._files))))
        self.compare_button.setEnabled(self._comparison() is not None)
        self.start_button.setText("Convert" if mode == "convert" else "Compress")
        self.open_button.setEnabled(any(r.output for r in self._results.values()))
        self.start_button.setEnabled(some and not running and compressor.available())
        self.start_button.setVisible(not running)
        self.stop_button.setVisible(running)
        self.pause_button.setVisible(running)
        self._refresh_cards()
        if not compressor.available():
            self.summary.setText("Pillow is not installed, so images can't be compressed.")
        elif not running and not self._results:
            self.summary.setText(f"{len(self._files)} file(s) ready." if some else "")

    def _fill_formats(self):
        """Convert offers every format, the other modes only those that make files smaller."""
        converting = self.mode() == "convert"
        wanted = [f for f in _FORMATS if f[0] in self._writable or (not converting and f[0] in ("best", "keep"))]
        if converting:
            wanted += [(f, "JPEG XL" if f == "jxl" else compressor.OTHER_FORMATS[f][2]) for f in self._others]
        if [self.format_combo.itemData(i) for i in range(self.format_combo.count())] == [value for value, _label in wanted]:
            return
        chosen = self.format_combo.currentData()
        self.format_combo.blockSignals(True)
        self.format_combo.clear()
        for value, label in wanted:
            self.format_combo.addItem(label, value)
        self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(chosen)))
        self.format_combo.blockSignals(False)

    def _refresh_cards(self):
        results = self._results.values()
        before, after = sum(r.before for r in results), sum(r.after for r in results)
        self.files_card.set_value(f"{len(self._results)} / {len(self._files)}")
        self.before_card.set_value(fmt_size(before) if results else "–")
        self.after_card.set_value(fmt_size(after) if results else "–")
        share = 100 * (before - after) / before if before else 0
        self.saved_card.set_value(f"{-share:+.1f}%" if before else "–")

    # ---- running
    def _start(self):
        if self.is_running() or not self._files:
            return
        try:
            options = self.options()
        except ValueError:
            self.summary.setText('"Stretch to" must be a shape such as 2:3, or empty.')
            return
        replacing = self.replace_check.isChecked()
        if replacing and not self._confirm_replace():
            return
        self._save_options()
        # After an earlier run with "replace", the new files are the ones to work on,
        # and they are cropped already.
        self._files = [self._replaced.get(path, path) for path in self._files]
        for new in self._replaced.values():
            self._crops.pop(new, None)
            self._spans.pop(new, None)
        self._replaced = {}
        self._results = {}
        for row in range(len(self._files)):
            self._show_waiting(row)
        self.progress.setRange(0, len(self._files))
        self.progress.setValue(0)
        self.progress.show()
        self.summary.setText("Compressing...")
        compressor.set_images_at_once(self.jobs_spin.value())
        jobs = []
        for row, path in enumerate(self._files):
            start, end = self._spans.get(path, (0.0, 0.0))
            own = dataclasses.replace(options, crop=self._crops.get(path, ()),
                                      video=dataclasses.replace(options.video, start=start, end=end))
            jobs.append((row, path, own, self._subfolders.get(path, Path())))
        worker = _CompressWorker(jobs, self._out_dir or None, replacing)
        self._replacing = replacing
        worker.page_done.connect(self._on_page_done)
        worker.file_done.connect(self._on_file_done)
        self._thread, self._worker = workers.run_worker(worker, on_finished=self._on_finished, owner=self)
        self._refresh()

    def _confirm_replace(self):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Replace the original files")
        box.setText(f"The results will take the place of the {len(self._files)} file(s) in the list. "
                    "The originals go to the Recycle Bin." +
                    ("\n\nThis mode lowers the quality." if self.mode() not in ("lossless", "convert") else "") +
                    "\n\nFolders of images are never removed.")
        yes = box.addButton("Replace", QMessageBox.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.Cancel))
        box.exec()
        return box.clickedButton() is yes

    def _pause(self):
        if self.is_running():
            self._set_paused(not self._worker.paused)

    def _set_paused(self, paused):
        self._worker.paused = paused
        self.pause_button.setText("Continue" if paused else "Pause")
        self.pause_button.setIcon(glyph_icon("play" if paused else "pause", Color.TEXT_PRIMARY, 16))
        self.summary.setText("Paused. Pages that were already started are finished first." if paused else "Compressing...")

    def _stop(self):
        if self.is_running():
            self._worker.abort_event.set()
            self.stop_button.setEnabled(False)
            self.pause_button.setEnabled(False)
            self.summary.setText("Stopping...")

    def _on_page_done(self, row, done, total):
        if row not in self._results and total > 1:
            text = f"{done}%" if self._is_film(row) else f"Page {done} of {total}"
            self._set_cell(row, COL_STATUS, text, share=done / total)

    def _on_file_done(self, row, result):
        self._results[row] = result
        if self._replacing and result.output is not None and not result.source.is_dir():
            self._replaced[result.source] = result.output
            if result.source in self._thumbs:
                self._thumbs[result.output] = self._thumbs[result.source]
        self.progress.setValue(len(self._results))
        self._show_result(row, result)
        self._refresh()

    def _show_result(self, row, result):
        if result.error:
            self._set_cell(row, COL_STATUS, result.error, Color.DANGER)
        elif result.output is None:
            self._set_cell(row, COL_STATUS, result.how)
        else:
            self._set_cell(row, COL_AFTER, fmt_size(result.after))
            change = 100 * (result.before - result.after) / max(1, result.before)
            self._set_cell(row, COL_SAVED, f"{change:.1f}%" if change >= 0 else f"+{-change:.1f}%",
                           Color.SUCCESS if change >= 0 else Color.WARNING, share=max(0.0, change / 100))
            tried = "\n".join(f"{how}: {fmt_size(size)}" for how, size in result.tried)
            self._set_cell(row, COL_STATUS, result.how, tip=f"{result.how}\n\nTried:\n{tried}" if tried else "")

    def _on_finished(self, stopped):
        self._thread = self._worker = None
        self.progress.hide()
        self.stop_button.setEnabled(True)
        self.pause_button.setEnabled(True)
        self.pause_button.setText("Pause")
        self.pause_button.setIcon(glyph_icon("pause", Color.TEXT_PRIMARY, 16))
        for row in range(len(self._files)):
            if row not in self._results:
                self._show_waiting(row)
        results = self._results.values()
        compressor_history.record(results)
        made = [r for r in results if r.output]
        before, after = sum(r.before for r in results), sum(r.after for r in results)
        errors = sum(1 for r in results if r.error)
        parts = [f"{len(made)} of {len(self._files)} file(s) saved"]
        if before and made:
            parts.append(f"{fmt_size(before)} → {fmt_size(after)} ({100 * (before - after) / before:.1f}% smaller)"
                         if after <= before else f"{fmt_size(before)} → {fmt_size(after)}")
        if errors:
            parts.append(f"{errors} failed")
        self.summary.setText(("Stopped. " if stopped else "") + " · ".join(parts))
        self._refresh()
        if self._close_when_done:
            self.close()

    # ---- window
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and event.source() is None and not self.is_running():
            event.acceptProposedAction()
            self.drop_area.set_hot(True)

    def dragLeaveEvent(self, _event):
        self.drop_area.set_hot(False)

    def dropEvent(self, event):
        self.drop_area.set_hot(False)
        self.add_paths([Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()

    def closeEvent(self, event):
        if self.is_running():
            # The page being written has to finish first; the window closes after it.
            self._close_when_done = True
            self._stop()
            event.ignore()
            return
        self._close_when_done = False
        self._thumb_queue = []
        if self._thumb_worker is not None:
            self._thumb_worker.abort_event.set()
            if thread_is_running(self._thumb_thread):
                self._thumb_thread.quit()
                self._thumb_thread.wait(3000)
        self._save_options()
        super().closeEvent(event)


def open_compressor(files=()):
    """Shows the one compressor window, making it first if needed."""
    app = QApplication.instance()
    window = getattr(app, "_compressor_window", None)
    if window is not None and window.theme_id != theme.get_theme_id() and not window.is_running():
        window._save_options()              # the theme has changed: build it again in the new colours
        window.close()
        window.deleteLater()
        window = None
    if window is None:
        window = app._compressor_window = CompressorWindow()
        window.setStyleSheet(theme.dark_input_style())
    window.add_paths(files)
    window.showNormal()
    window.raise_()
    window.activateWindow()
    return window


def compressor_is_running() -> bool:
    window = getattr(QApplication.instance(), "_compressor_window", None)
    return window is not None and window.is_running()
