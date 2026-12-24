"""The standalone image compressor and converter. Needs no login.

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
from . import theme, thread_is_running, workers
from .compressor_dialogs import CompareDialog, CropDialog, HistoryDialog
from .theme import Color
from .widgets import Backdrop, EmptyState, StatCard, action_button, glyph_icon, heading, hint_label, section_label

_MODES = (
    ("lossless", "Lossless", "check", "Identical pixels, as small as they get."),
    ("visual", "Looks the same", "image", "Much smaller. Lossy, but at a quality where you shouldn't see a difference."),
    ("quality", "Choose quality", "settings", "Lossy at the quality you set."),
    ("target", "Fit a size", "speed",
     "Each file is made to fit. Lossless if that is enough, then lower quality, then fewer pixels."),
)
_FORMATS = (("best", "Best (smallest)"), ("keep", "Keep the format"), ("webp", "WebP"), ("avif", "AVIF"),
            ("jpeg", "JPEG"), ("png", "PNG"), ("jxl", "JPEG XL"))
_EFFORTS = (("fast", "Fast"), ("normal", "Normal"), ("max", "Maximum (slow)"))
_TURNS = ((0, "Don't turn"), (90, "Turn right"), (180, "Upside down"), (270, "Turn left"))
_MIRRORS = (("", "Don't mirror"), ("mirror", "Left to right"), ("flip", "Top to bottom"), ("both", "Both ways"))
_SHADES = ((0, "Keep all"), (16, "16 shades"), (8, "8 shades"), (4, "4 shades"))
_SPLITS = (("", "Keep"), ("rtl", "Cut, right to left"), ("ltr", "Cut, left to right"))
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
        self._jobs = jobs               # [(row, path, options)]
        self._out_dir = out_dir
        self._replace = replace_originals
        self.paused = False

    def _stopping(self):
        """Asked between pages. While paused it doesn't return, so nothing new starts."""
        while self.paused and not self.abort_event.is_set():
            time.sleep(0.1)
        return self.abort_event.is_set()

    def run(self):
        def one(row, path, options):
            if self._stopping():
                return
            try:
                result = compressor.process_file(
                    path, options, self._out_dir,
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
        more = "" if compressor.has_7zip() else "\nInstall 7-Zip to add cbr, rar, cb7 and 7z."
        empty = EmptyState("image", "Drop images, comics or whole folders here",
                           "PNG, JPEG, WebP, AVIF, GIF, BMP, TIFF, cbz, zip, cbr, rar, cb7 and 7z.\n"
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


class _Section(QWidget):
    """A part of the options that opens and closes with a click on its title."""

    def __init__(self, title, opened=False):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.button = QPushButton(title)
        self.button.setCheckable(True)
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setStyleSheet(
            f"QPushButton {{ text-align: left; border: none; border-radius: 0; border-top: 1px solid {theme.GLASS_BORDER}; background: transparent; "
            f"color: {Color.TEXT_SECONDARY}; font-weight: 600; padding: 9px 2px 5px 2px; }}"
            f"QPushButton:hover {{ color: {Color.ACCENT}; }}")
        self._title = title
        self.body = QWidget()
        self.form = QVBoxLayout(self.body)
        self.form.setContentsMargins(0, 0, 0, 6)
        self.form.setSpacing(7)
        layout.addWidget(self.button)
        layout.addWidget(self.body)
        self.button.toggled.connect(self._show)
        self.button.setChecked(opened)
        self._show(opened)

    def _show(self, opened):
        self.body.setVisible(opened)
        self.button.setText(f"{'▾' if opened else '▸'}  {self._title}")


class CompressorWindow(QWidget):
    def __init__(self, files=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("MangaDot Image Compressor")
        self.setAcceptDrops(True)
        self.theme_id = theme.get_theme_id()
        self._files, self._results = [], {}         # results by row
        self._crops = {}                            # by path
        self._replaced, self._replacing = {}, False
        self._thread = self._worker = None
        self._thumb_thread = self._thumb_worker = None
        self._thumb_queue, self._thumbs = [], {}    # pictures by path
        self._close_when_done = False
        self._build_ui()
        self._load_options()
        self._refresh()
        self.add_paths(files)
        room = self.screen().availableGeometry()
        self.resize(min(1220, room.width() - 40), min(780, room.height() - 60))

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
        top.addWidget(heading("Image compressor", "Make images and comics smaller, or convert them. "
                              "Your originals are kept unless you choose to replace them.", glyph="image"), 1)
        self.history_button = action_button("History", "secondary", "history", "What you have saved so far")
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
        self.start_button = action_button("Compress", "primary", "lightning")
        self.start_button.setMinimumWidth(150)
        self.start_button.clicked.connect(self._start)
        row.addWidget(self.start_button)
        page.addLayout(row)
        QShortcut(QKeySequence.Paste, self, self._paste)

    def _button(self, text, variant, glyph, slot, tip=""):
        button = action_button(text, variant, glyph, tip)
        button.clicked.connect(slot)
        return button

    def _build_list(self):
        column = QVBoxLayout()
        column.setSpacing(10)
        buttons = QHBoxLayout()
        self.add_button = self._button("Add files", "secondary", "add", self._pick_files)
        self.folder_button = self._button("Add folder", "secondary", "folder", self._pick_folder)
        pack_tip = "Turn a folder of images into a cbz. Every subfolder with images becomes its own cbz."
        self.pack_button = self._button("Folder to cbz", "secondary", "book", self._pick_image_folder, pack_tip)
        self.clear_button = self._button("Clear", "flat", "delete", self._clear, "Take everything off the list")
        self.crop_button = self._button("Crop", "secondary", "edit", self._crop, "Choose the part of the picture to keep")
        self.compare_button = self._button("Compare", "secondary", "search", self._compare,
                                           "Before and after. Select two files to compare them with each other.")
        self.open_button = self._button("Open folder", "secondary", "open", self._open_folder)
        for button in (self.add_button, self.folder_button, self.pack_button, self.clear_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        for button in (self.crop_button, self.compare_button, self.open_button):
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
        self.drop_area = _DropArea((self._button("Add files", "primary", "add", self._pick_files),
                                    self._button("Add folder", "secondary", "folder", self._pick_folder),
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
        self.saved_card = StatCard("–", "Smaller", "success", glyph="check", clickable=False)
        for card in (self.files_card, self.before_card, self.after_card, self.saved_card):
            cards.addWidget(card, 1)
        self.cards = QWidget()
        cards.setContentsMargins(0, 0, 0, 0)
        self.cards.setLayout(cards)
        column.addWidget(self.cards)
        return column

    def _combo(self, choices):
        combo = QComboBox()
        for value, label in choices:
            combo.addItem(label, value)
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
            grid.addWidget(tile, i // 2, i % 2)
        self._mode_buttons["lossless"].setChecked(True)
        self.mode_group.idToggled.connect(lambda _id, on: on and self._refresh())
        return tiles

    def _build_options(self):
        content = QFrame()
        content.setProperty("glass", "true")
        form = QVBoxLayout(content)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(7)

        def field(label, widget, layout=form):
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

        form.addWidget(section_label("Compression"))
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
        writable = compressor.output_formats() if compressor.available() else []
        self.format_combo = self._combo([f for f in _FORMATS if f[0] in ("best", "keep", *writable)])
        self.effort_combo = self._combo(_EFFORTS)
        pairs(form, (("Save as", self.format_combo), ("Effort", self.effort_combo)))

        self.picture_section = section = _Section("Size and shape")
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
        self.smart_check = QCheckBox("Smart resize")
        self.smart_check.setToolTip("Shrinks each picture to the size its own detail needs. "
                                    "Good for scans that were enlarged. Sharp pages stay as they are.")
        self.trim_check = QCheckBox("Cut off plain borders")
        section.form.addWidget(self.smart_check)
        section.form.addWidget(self.trim_check)
        pairs(section.form, (("Largest width", self.width_spin), ("Largest height", self.height_spin),
                             ("Turn", self.turn_combo), ("Mirror", self.mirror_combo),
                             ("Stretch to", self.shape_edit), ("B&W pages", self.shades_combo),
                             ("Double pages", self.split_combo)))
        form.addWidget(section)

        self.more_section = section = _Section("More options")
        self.saving_spin = self._spin(0, 90, 0, " %", "Any")
        field("Smallest saving", self.saving_spin, section.form)
        self.bigger_check = QCheckBox("Convert even if the file gets bigger")
        self.metadata_check = QCheckBox("Keep metadata (camera, author...)")
        section.form.addWidget(self.bigger_check)
        section.form.addWidget(self.metadata_check)
        form.addWidget(section)

        form.addSpacing(4)
        form.addWidget(section_label("Save to"))
        self.out_label = hint_label("")
        form.addWidget(self.out_label)
        row = QHBoxLayout()
        self.out_button = self._button("Choose folder", "secondary", "folder", self._pick_out_dir)
        self.out_reset = self._button("Default", "flat", None, lambda: self._set_out_dir(""))
        row.addWidget(self.out_button)
        row.addWidget(self.out_reset)
        row.addStretch(1)
        form.addLayout(row)
        self.replace_check = QCheckBox("Replace the original files")
        self.replace_check.setToolTip("The results take the place of your files, which go to the Recycle Bin. "
                                      "You are asked before it starts.")
        self.replace_check.toggled.connect(self._refresh)
        form.addWidget(self.replace_check)
        form.addStretch(1)
        self._set_out_dir("")

        self.format_combo.currentIndexChanged.connect(self._refresh)
        self.options_panel = content
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        scroll.setFixedWidth(344)
        return scroll

    # ---- options
    def mode(self):
        return _MODES[self.mode_group.checkedId()][0]

    def set_mode(self, mode):
        self._mode_buttons.get(mode, self._mode_buttons["lossless"]).setChecked(True)

    def options(self):
        """Raises ValueError when the shape can't be understood."""
        fmt, mirror = self.format_combo.currentData(), self.mirror_combo.currentData()
        return compressor.Options(
            mode=self.mode(), fmt=fmt, quality=self.quality_spin.value(),
            target_bytes=int(self.target_spin.value() * 1024 * 1024), effort=self.effort_combo.currentData(),
            max_width=self.width_spin.value(), max_height=self.height_spin.value(),
            smart_resize=self.smart_check.isChecked(), split=self.split_combo.currentData(), rotate=self.turn_combo.currentData(),
            mirror=mirror in ("mirror", "both"), flip=mirror in ("flip", "both"),
            shape=compressor.parse_shape(self.shape_edit.text()), trim=self.trim_check.isChecked(),
            bw_shades=self.shades_combo.currentData(), keep_metadata=self.metadata_check.isChecked(),
            min_saving=self.saving_spin.value(),
            allow_bigger=self.bigger_check.isChecked() and fmt not in ("best", "keep"))

    def _controls(self):
        return {"format": self.format_combo, "effort": self.effort_combo, "turn": self.turn_combo,
                "mirror": self.mirror_combo, "shape": self.shape_edit, "smart": self.smart_check, "split": self.split_combo,
                "shades": self.shades_combo, "quality": self.quality_spin, "target": self.target_spin,
                "width": self.width_spin, "height": self.height_spin, "saving": self.saving_spin,
                "bigger": self.bigger_check, "trim": self.trim_check, "metadata": self.metadata_check}

    def _load_options(self):
        saved = config_mod.load_config().get(_CONFIG_KEY)
        if not isinstance(saved, dict):
            return
        self.set_mode(saved.get("mode"))
        for key, widget in self._controls().items():
            value = saved.get(key)
            if value is None:
                continue
            if isinstance(widget, QComboBox):
                widget.setCurrentIndex(max(0, widget.findData(value)))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(value))
            elif isinstance(value, (int, float)):
                widget.setValue(value if isinstance(widget, QDoubleSpinBox) else int(value))
        # A setting that changes the picture must not hide in a closed section.
        self.picture_section.button.setChecked(self._picture_options_used())
        self._set_out_dir(str(saved.get("folder") or ""))

    def _picture_options_used(self):
        return bool(self.width_spin.value() or self.height_spin.value() or self.turn_combo.currentData()
                    or self.mirror_combo.currentData() or self.shape_edit.text() or self.shades_combo.currentData()
                    or self.split_combo.currentData() or self.smart_check.isChecked() or self.trim_check.isChecked())

    def _save_options(self):
        values = {"folder": self._out_dir, "mode": self.mode()}
        for key, widget in self._controls().items():
            values[key] = (widget.currentData() if isinstance(widget, QComboBox) else
                           widget.isChecked() if isinstance(widget, QCheckBox) else
                           widget.text() if isinstance(widget, QLineEdit) else widget.value())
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
        find = compressor.find_image_folders if pack else compressor.find_files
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
            self.summary.setText("No new folders with images there." if pack else "No new images or comics there.")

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
        name.setData(_DETAIL, f"{kind} · {'cropped · ' if self._crops.get(path) else ''}{path.parent}")
        if path in self._thumbs:
            name.setData(Qt.DecorationRole, self._thumbs[path])
        self.table.setItem(row, COL_NAME, name)
        for col, text in ((COL_BEFORE, size), (COL_AFTER, "–"), (COL_SAVED, "–"), (COL_STATUS, "Waiting")):
            self._set_cell(row, col, text)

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
        patterns = " ".join(f"*{ext}" for ext in compressor.IMAGE_EXTS + compressor.ARCHIVE_EXTS)
        files, _ = QFileDialog.getOpenFileNames(self, "Add files", "", f"Images and comics ({patterns})")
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
                ("Copy the result", lambda: QApplication.clipboard().setMimeData(self.output_urls()), made),
                ("Open the result's folder", self._open_folder, made),
                ("Take off the list", self._remove_selected, not self.is_running())):
            menu.addAction(text, slot).setEnabled(usable)
        menu.exec(self.table.viewport().mapToGlobal(spot))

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
            return SimpleNamespace(source=source, output=output) if source.exists() and output.exists() else None
        result = self._selected_result() if len(rows) == 1 else None
        # A replaced original is gone, so there is nothing to compare with.
        if result is None or result.output is None or result.output == result.source or not result.source.exists():
            return None
        return result

    def _compare(self):
        pair = self._comparison()
        if pair is None:
            return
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
        self.quality_box.setVisible(mode == "quality")
        self.target_box.setVisible(mode == "target")
        self.bigger_check.setEnabled(self.format_combo.currentData() not in ("best", "keep"))
        replacing = self.replace_check.isChecked()
        self.out_button.setEnabled(not replacing)
        self.out_reset.setEnabled(not replacing)
        self._refresh_out_label()
        for widget in (self.options_panel, self.add_button, self.folder_button, self.pack_button):
            widget.setEnabled(not running)
        some = bool(self._files)
        self.stack.setCurrentWidget(self.table if some else self.drop_area)
        for widget in (self.cards, self.add_button, self.folder_button, self.pack_button, self.clear_button, self.crop_button,
                       self.compare_button, self.open_button):
            widget.setVisible(some)
        self.clear_button.setEnabled(not running)
        self.crop_button.setEnabled(bool(self._selected_rows()) and not running)
        self.compare_button.setEnabled(self._comparison() is not None)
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

    def _refresh_cards(self):
        results = self._results.values()
        before, after = sum(r.before for r in results), sum(r.after for r in results)
        self.files_card.set_value(f"{len(self._results)} / {len(self._files)}")
        self.before_card.set_value(fmt_size(before) if results else "–")
        self.after_card.set_value(fmt_size(after) if results else "–")
        self.saved_card.set_value(f"{100 * (before - after) / before:.1f}%" if before else "–")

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
        self._replaced = {}
        self._results = {}
        for row in range(len(self._files)):
            self._show_waiting(row)
        self.progress.setRange(0, len(self._files))
        self.progress.setValue(0)
        self.progress.show()
        self.summary.setText("Compressing...")
        jobs = [(row, path, dataclasses.replace(options, crop=self._crops.get(path, ())))
                for row, path in enumerate(self._files)]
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
                    ("\n\nThis mode lowers the quality." if self.mode() != "lossless" else "") +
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
            self._set_cell(row, COL_STATUS, f"Page {done} of {total}", share=done / total)

    def _on_file_done(self, row, result):
        self._results[row] = result
        if self._replacing and result.output is not None and not result.source.is_dir():
            self._replaced[result.source] = result.output
            if result.source in self._thumbs:
                self._thumbs[result.output] = self._thumbs[result.source]
        self.progress.setValue(len(self._results))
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
        self._refresh()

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
