"""The standalone image compressor and converter. Needs no login.

Opened from Settings, or on its own with `main.py --compressor [files]`. The work
itself is in compressor.py; this file is the list, the options and the before/after
viewer.
"""
import concurrent.futures
import os
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QScrollArea, QSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import compressor
from .. import config as config_mod
from ..util import fmt_size
from . import theme, thread_is_running, workers
from .theme import Color
from .widgets import Backdrop, action_button, heading, hint_label, section_label

_MODES = (
    ("lossless", "Lossless", "Identical pixels, as small as they get."),
    ("visual", "Looks the same", "Much smaller. Lossy, but at a quality where you shouldn't see a difference."),
    ("quality", "Choose quality", "Lossy at the quality you set."),
    ("target", "Fit a size", "Each file is made to fit. Lossless if that is enough, then lower quality, then fewer pixels."),
)
_FORMATS = (("best", "Best (smallest)"), ("keep", "Keep the format"), ("webp", "WebP"), ("avif", "AVIF"),
            ("jpeg", "JPEG"), ("png", "PNG"), ("jxl", "JPEG XL"))
_EFFORTS = (("fast", "Fast"), ("normal", "Normal"), ("max", "Maximum (slow)"))
_TURNS = ((0, "Don't turn"), (90, "Turn right"), (180, "Upside down"), (270, "Turn left"))
_SHADES = ((0, "Keep all"), (16, "16 shades"), (8, "8 shades"), (4, "4 shades"))
_CONFIG_KEY = "image_compressor"
_FILES_AT_ONCE = 3

COL_NAME, COL_BEFORE, COL_AFTER, COL_SAVED, COL_STATUS = range(5)


class _CompressWorker(workers.AbortableWorker):
    page_done = Signal(int, int, int)
    file_done = Signal(int, object)
    finished = Signal(bool)

    def __init__(self, jobs, options, out_dir):
        super().__init__()
        self._jobs = jobs               # [(row, path)]
        self._options = options
        self._out_dir = out_dir

    def run(self):
        def one(row, path):
            if self.abort_event.is_set():
                return
            try:
                result = compressor.process_file(
                    path, self._options, self._out_dir,
                    progress=lambda done, total: self.page_done.emit(row, done, total),
                    stop=self.abort_event.is_set)
            except compressor.Stopped:
                return
            self.file_done.emit(row, result)

        try:
            with concurrent.futures.ThreadPoolExecutor(_FILES_AT_ONCE) as pool:
                for job in [pool.submit(one, row, path) for row, path in self._jobs]:
                    job.result()
        finally:
            self.finished.emit(self.abort_event.is_set())


class CompareView(QWidget):
    """Two pictures on top of each other with a line to drag between them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setMouseTracking(True)
        self._before = self._after = QImage()
        self._split, self._zoom, self._shift, self._grab = 0.5, 1.0, QPointF(0, 0), None

    def set_images(self, before, after):
        self._before, self._after = before, after
        self._zoom, self._shift = 1.0, QPointF(0, 0)
        self.update()

    def _picture_rect(self):
        size = self._before.size()
        if size.isEmpty():
            return QRectF()
        fit = min(self.width() / size.width(), self.height() / size.height(), 1.0) * self._zoom
        width, height = size.width() * fit, size.height() * fit
        return QRectF((self.width() - width) / 2 + self._shift.x(), (self.height() - height) / 2 + self._shift.y(),
                      width, height)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(Color.BG_APP))
        rect = self._picture_rect()
        if rect.isEmpty():
            return
        painter.setRenderHint(QPainter.SmoothPixmapTransform, rect.width() < self._before.width() * 2)
        line = self.width() * self._split
        for image, left, right in ((self._before, 0, line), (self._after, line, self.width())):
            painter.setClipRect(QRectF(left, 0, right - left, self.height()))
            painter.drawImage(rect, image)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(Color.ACCENT), 2))
        painter.drawLine(QPointF(line, 0), QPointF(line, self.height()))
        for text, x in (("Before", 10), ("After", self.width() - 62)):
            box = QRectF(x, 10, 52, 22)
            painter.fillRect(box, QColor(0, 0, 0, 170))
            painter.setPen(QColor("white"))
            painter.drawText(box, Qt.AlignCenter, text)

    def wheelEvent(self, event):
        old = self._zoom
        self._zoom = max(1.0, min(16.0, old * (1.25 if event.angleDelta().y() > 0 else 0.8)))
        centre = QPointF(self.width() / 2, self.height() / 2)
        spot = event.position() - centre
        self._shift = spot - (spot - self._shift) * (self._zoom / old) if self._zoom > 1.0 else QPointF(0, 0)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._move_line(event.position().x())
        else:
            self._grab = event.position() - self._shift

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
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


class CompareDialog(QDialog):
    def __init__(self, result, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Before and after: {result.source.name}")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.resize(900, 720)
        self._result = result
        self._before = compressor.list_pages(result.source)
        self._after = compressor.list_pages(result.output)
        layout = QVBoxLayout(self)
        self.view = CompareView()
        layout.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.back_button = action_button("", "secondary", "back", "Previous page")
        self.back_button.clicked.connect(lambda: self.show_page(self._page - 1))
        self.next_button = action_button("", "secondary", "forward", "Next page")
        self.next_button.clicked.connect(lambda: self.show_page(self._page + 1))
        self.info = hint_label("")
        row.addWidget(self.back_button)
        row.addWidget(self.next_button)
        row.addWidget(self.info, 1)
        layout.addLayout(row)
        self._page = 0
        self.show_page(0)

    def show_page(self, page):
        count = min(len(self._before), len(self._after))
        if not count:
            self.info.setText("There are no pages to show.")
            return
        self._page = max(0, min(count - 1, page))
        self.back_button.setEnabled(self._page > 0)
        self.next_button.setEnabled(self._page < count - 1)
        self.back_button.setVisible(count > 1)
        self.next_button.setVisible(count > 1)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            before, size_before = compressor.load_page(self._result.source, self._before[self._page])
            after, size_after = compressor.load_page(self._result.output, self._after[self._page])
            alike = f" · {compressor.similarity(before, after):.1f}% alike" if before.size == after.size else ""
        except compressor.CompressorError as e:
            self.info.setText(str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.view.set_images(_to_qimage(before), _to_qimage(after))
        where = f"Page {self._page + 1} of {count} · " if count > 1 else ""
        self.info.setText(f"{where}{fmt_size(size_before)} → {fmt_size(size_after)}{alike}\n"
                          "Drag the line to compare, scroll to zoom, drag with the right button to move.")


class CompressorWindow(QWidget):
    def __init__(self, files=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("MangaDot Image Compressor")
        self.setAcceptDrops(True)
        self._files, self._results = [], {}
        self._thread = self._worker = None
        self._close_when_done = False
        self._build_ui()
        self._load_options()
        self._refresh()
        self.add_paths(files)
        room = self.screen().availableGeometry()
        self.resize(min(1080, room.width() - 40), min(720, room.height() - 60))

    # ---- building
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        backdrop = Backdrop()
        outer.addWidget(backdrop)
        page = QVBoxLayout(backdrop)
        page.setContentsMargins(18, 14, 18, 14)
        page.setSpacing(10)
        page.addWidget(heading("Image compressor", "Make images and comics smaller, or convert them. "
                               "Your originals are never changed.", glyph="image"))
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
        self.stop_button = action_button("Stop", "danger", "stop")
        self.stop_button.clicked.connect(self._stop)
        row.addWidget(self.stop_button)
        self.start_button = action_button("Compress", "primary", "lightning")
        self.start_button.setMinimumWidth(140)
        self.start_button.clicked.connect(self._start)
        row.addWidget(self.start_button)
        page.addLayout(row)

    def _build_list(self):
        column = QVBoxLayout()
        column.setSpacing(8)
        buttons = QHBoxLayout()
        self.add_button = action_button("Add files", "secondary", "add")
        self.add_button.clicked.connect(self._pick_files)
        self.folder_button = action_button("Add folder", "secondary", "folder")
        self.folder_button.clicked.connect(self._pick_folder)
        self.clear_button = action_button("Clear list", "flat", "delete")
        self.clear_button.clicked.connect(self._clear)
        for button in (self.add_button, self.folder_button, self.clear_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.compare_button = action_button("Compare", "secondary", "search", "See before and after side by side")
        self.compare_button.clicked.connect(self._compare)
        self.open_button = action_button("Open folder", "secondary", "open")
        self.open_button.clicked.connect(self._open_folder)
        buttons.addWidget(self.compare_button)
        buttons.addWidget(self.open_button)
        column.addLayout(buttons)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["File", "Before", "After", "Saved", "Result"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        for col in (COL_BEFORE, COL_AFTER, COL_SAVED):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.Interactive)
        self.table.setColumnWidth(COL_STATUS, 210)
        self.table.itemSelectionChanged.connect(self._refresh)
        self.table.itemDoubleClicked.connect(lambda _item: self._compare())
        column.addWidget(self.table, 1)
        self.drop_hint = hint_label("Drop images, comics (cbz, zip, cb7, cbr) or whole folders here.")
        self.drop_hint.setAlignment(Qt.AlignCenter)
        column.addWidget(self.drop_hint)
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

        form.addWidget(section_label("Compression"))
        self.mode_combo = self._combo([(value, label) for value, label, _ in _MODES])
        self.mode_combo.setMinimumHeight(32)
        form.addWidget(self.mode_combo)
        self.mode_hint = hint_label("")
        form.addWidget(self.mode_hint)
        self.quality_spin = self._spin(1, 100, 82)
        self.quality_box = QWidget()
        box = QVBoxLayout(self.quality_box)
        box.setContentsMargins(0, 0, 0, 0)
        field("Quality (1 to 100)", self.quality_spin, box)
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
        self.format_combo = field("Save as", self._combo([f for f in _FORMATS if f[0] in ("best", "keep", *writable)]))
        self.effort_combo = field("Effort", self._combo(_EFFORTS))
        self.bigger_check = QCheckBox("Convert even if the file gets bigger")
        form.addWidget(self.bigger_check)

        form.addSpacing(6)
        form.addWidget(section_label("Advanced"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        self.width_spin = self._spin(0, 65535, 0, " px", "No limit")
        self.height_spin = self._spin(0, 65535, 0, " px", "No limit")
        self.turn_combo = self._combo(_TURNS)
        self.shades_combo = self._combo(_SHADES)
        self.saving_spin = self._spin(0, 90, 0, " %", "Any")
        for i, (label, widget) in enumerate((("Largest width", self.width_spin), ("Largest height", self.height_spin),
                                             ("Turn", self.turn_combo), ("B&W pages", self.shades_combo),
                                             ("Smallest saving", self.saving_spin))):
            cell = QVBoxLayout()
            cell.setSpacing(3)
            field(label, widget, cell)
            grid.addLayout(cell, i // 2, i % 2)
        form.addLayout(grid)
        self.trim_check = QCheckBox("Cut off plain borders")
        self.metadata_check = QCheckBox("Keep metadata (camera, author...)")
        form.addWidget(self.trim_check)
        form.addWidget(self.metadata_check)

        form.addSpacing(6)
        form.addWidget(section_label("Save to"))
        self.out_label = hint_label("")
        form.addWidget(self.out_label)
        row = QHBoxLayout()
        self.out_button = action_button("Choose folder", "secondary", "folder")
        self.out_button.clicked.connect(self._pick_out_dir)
        self.out_reset = action_button("Default", "flat")
        self.out_reset.clicked.connect(lambda: self._set_out_dir(""))
        row.addWidget(self.out_button)
        row.addWidget(self.out_reset)
        row.addStretch(1)
        form.addLayout(row)
        form.addStretch(1)
        self._set_out_dir("")

        self.mode_combo.currentIndexChanged.connect(self._refresh)
        self.format_combo.currentIndexChanged.connect(self._refresh)
        self.options_panel = content
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        scroll.setFixedWidth(330)
        return scroll

    # ---- options
    def options(self):
        fmt = self.format_combo.currentData()
        return compressor.Options(
            mode=self.mode_combo.currentData(), fmt=fmt, quality=self.quality_spin.value(),
            target_bytes=int(self.target_spin.value() * 1024 * 1024), effort=self.effort_combo.currentData(),
            max_width=self.width_spin.value(), max_height=self.height_spin.value(),
            rotate=self.turn_combo.currentData(), trim=self.trim_check.isChecked(),
            bw_shades=self.shades_combo.currentData(), keep_metadata=self.metadata_check.isChecked(),
            min_saving=self.saving_spin.value(),
            allow_bigger=self.bigger_check.isChecked() and fmt not in ("best", "keep"))

    def _controls(self):
        return {"mode": self.mode_combo, "format": self.format_combo, "effort": self.effort_combo,
                "turn": self.turn_combo, "shades": self.shades_combo, "quality": self.quality_spin,
                "target": self.target_spin, "width": self.width_spin, "height": self.height_spin,
                "saving": self.saving_spin, "bigger": self.bigger_check, "trim": self.trim_check,
                "metadata": self.metadata_check}

    def _load_options(self):
        saved = config_mod.load_config().get(_CONFIG_KEY)
        if not isinstance(saved, dict):
            return
        for key, widget in self._controls().items():
            value = saved.get(key)
            if value is None:
                continue
            if isinstance(widget, QComboBox):
                widget.setCurrentIndex(max(0, widget.findData(value)))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(value, (int, float)):
                widget.setValue(value if isinstance(widget, QDoubleSpinBox) else int(value))
        self._set_out_dir(str(saved.get("folder") or ""))

    def _save_options(self):
        values = {"folder": self._out_dir}
        for key, widget in self._controls().items():
            values[key] = (widget.currentData() if isinstance(widget, QComboBox) else
                           widget.isChecked() if isinstance(widget, QCheckBox) else widget.value())
        config_mod.remember_setting_force(_CONFIG_KEY, values)

    def _set_out_dir(self, folder):
        self._out_dir = folder
        self.out_label.setText(folder or 'A "compressed" folder beside each file')
        self.out_reset.setVisible(bool(folder))

    def _pick_out_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "Save to", self._out_dir)
        if folder:
            self._set_out_dir(folder)

    # ---- the list
    def is_running(self):
        return self._thread is not None and thread_is_running(self._thread)

    def add_paths(self, paths):
        if self.is_running() or not paths:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            known = {os.path.normcase(str(p)) for p in self._files}
            found = [p for p in compressor.find_files(paths) if os.path.normcase(str(p)) not in known]
        finally:
            QApplication.restoreOverrideCursor()
        for path in found:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._files.append(path)
            name = QTableWidgetItem(path.name)
            name.setToolTip(str(path))
            self.table.setItem(row, COL_NAME, name)
            self._show_waiting(row)
        self._refresh()
        if not found:
            self.summary.setText("No new images or comics there.")

    def _show_waiting(self, row):
        try:
            size = fmt_size(self._files[row].stat().st_size)
        except OSError:
            size = "–"
        for col, text in ((COL_BEFORE, size), (COL_AFTER, "–"), (COL_SAVED, "–"), (COL_STATUS, "Waiting")):
            self._set_cell(row, col, text)

    def _set_cell(self, row, col, text, colour=None):
        item = QTableWidgetItem(text)
        if col == COL_STATUS:
            item.setToolTip(text)
        elif col != COL_NAME:
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if colour:
            item.setForeground(QColor(colour))
        self.table.setItem(row, col, item)

    def _pick_files(self):
        patterns = " ".join(f"*{ext}" for ext in compressor.IMAGE_EXTS + compressor.ARCHIVE_EXTS)
        files, _ = QFileDialog.getOpenFileNames(self, "Add files", "", f"Images and comics ({patterns})")
        self.add_paths(files)

    def _pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add folder")
        if folder:
            self.add_paths([folder])

    def _clear(self):
        self._files, self._results = [], {}
        self.table.setRowCount(0)
        self._refresh()

    def _selected_result(self):
        row = self.table.currentRow()
        return self._results.get(row) if self.table.selectedItems() else None

    def _compare(self):
        result = self._selected_result()
        if result is None or result.output is None:
            return
        try:
            CompareDialog(result, self).exec()
        except compressor.CompressorError as e:
            self.summary.setText(str(e))

    def _open_folder(self):
        result = self._selected_result() or next((r for r in self._results.values() if r.output), None)
        if result is not None and result.output is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.output.parent)))

    def _refresh(self, *_):
        running = self.is_running()
        mode = self.mode_combo.currentData()
        self.mode_hint.setText(next(hint for value, _label, hint in _MODES if value == mode))
        self.quality_box.setVisible(mode == "quality")
        self.target_box.setVisible(mode == "target")
        self.bigger_check.setEnabled(self.format_combo.currentData() not in ("best", "keep"))
        for widget in (self.options_panel, self.add_button, self.folder_button):
            widget.setEnabled(not running)
        self.clear_button.setEnabled(bool(self._files) and not running)
        self.start_button.setEnabled(bool(self._files) and not running and compressor.available())
        self.stop_button.setVisible(running)
        result = self._selected_result()
        self.compare_button.setEnabled(result is not None and result.output is not None)
        self.open_button.setEnabled(any(r.output for r in self._results.values()))
        self.drop_hint.setVisible(not self._files)
        if not compressor.available():
            self.summary.setText("Pillow is not installed, so images can't be compressed.")
        elif not running and not self._results:
            self.summary.setText(f"{len(self._files)} file(s) ready." if self._files else "")

    # ---- running
    def _start(self):
        if self.is_running() or not self._files:
            return
        self._save_options()
        self._results = {}
        for row in range(len(self._files)):
            self._show_waiting(row)
        self.progress.setRange(0, len(self._files))
        self.progress.setValue(0)
        self.progress.show()
        self.summary.setText("Compressing...")
        worker = _CompressWorker(list(enumerate(self._files)), self.options(), self._out_dir or None)
        worker.page_done.connect(self._on_page_done)
        worker.file_done.connect(self._on_file_done)
        self._thread, self._worker = workers.run_worker(worker, on_finished=self._on_finished, owner=self)
        self._refresh()

    def _stop(self):
        if self.is_running():
            self._worker.abort_event.set()
            self.stop_button.setEnabled(False)
            self.summary.setText("Stopping...")

    def _on_page_done(self, row, done, total):
        if row not in self._results and total > 1:
            self._set_cell(row, COL_STATUS, f"Page {done} of {total}")

    def _on_file_done(self, row, result):
        self._results[row] = result
        self.progress.setValue(len(self._results))
        if result.error:
            self._set_cell(row, COL_STATUS, result.error, Color.DANGER)
        elif result.output is None:
            self._set_cell(row, COL_STATUS, result.how)
        else:
            self._set_cell(row, COL_AFTER, fmt_size(result.after))
            change = 100 * (result.before - result.after) / max(1, result.before)
            self._set_cell(row, COL_SAVED, f"{change:.1f}%" if change >= 0 else f"+{-change:.1f}%",
                           Color.SUCCESS if change >= 0 else Color.WARNING)
            self._set_cell(row, COL_STATUS, result.how)
        self._refresh()

    def _on_finished(self, stopped):
        self._thread = self._worker = None
        self.progress.hide()
        self.stop_button.setEnabled(True)
        for row in range(len(self._files)):
            if row not in self._results:
                self._show_waiting(row)
        results = self._results.values()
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
        if event.mimeData().hasUrls() and not self.is_running():
            event.acceptProposedAction()

    def dropEvent(self, event):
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
        self._save_options()
        super().closeEvent(event)


def open_compressor(files=()):
    """Shows the one compressor window, making it first if needed."""
    app = QApplication.instance()
    window = getattr(app, "_compressor_window", None)
    if window is None:
        window = app._compressor_window = CompressorWindow()
    window.setStyleSheet(theme.dark_input_style())      # again: the theme may have changed
    window.add_paths(files)
    window.showNormal()
    window.raise_()
    window.activateWindow()
    return window


def compressor_is_running() -> bool:
    window = getattr(QApplication.instance(), "_compressor_window", None)
    return window is not None and window.is_running()
