"""Settings > Network & App > Clear cache."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QHBoxLayout, QMessageBox, QVBoxLayout

from .. import storage, util
from . import glass, theme, web_login_dialog
from .widgets import Backdrop, action_button, heading, hint_label


class ClearCacheDialog(QDialog):
    """After exec(), `cleared` holds the parts that were cleared."""

    def __init__(self, parent=None, busy=None):
        super().__init__(parent)
        glass.attach(self)
        self._busy = busy or (lambda: False)
        self.cleared = []
        self.setWindowTitle("MangaDot Uploader - Clear cache")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        backdrop = Backdrop()
        outer.addWidget(backdrop)
        layout = QVBoxLayout(backdrop)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        layout.addWidget(heading("Clear cache", "Choose what to remove from this computer. "
                                 "Your chapters and what you uploaded to MangaDot are not touched.", glyph="delete"))
        self.boxes = {}
        for part, label, detail in storage.PARTS:
            box = QCheckBox(label)
            box.setStyleSheet(theme.dark_input_style())
            box.toggled.connect(self._refresh)
            hint = hint_label(detail)
            hint.setContentsMargins(26, 0, 0, 4)
            layout.addWidget(box)
            layout.addWidget(hint)
            self.boxes[part] = box
        self.status = hint_label("")
        layout.addWidget(self.status)
        layout.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.all_button = action_button("Select all", "flat", "select_all")
        self.all_button.clicked.connect(self._toggle_all)
        row.addWidget(self.all_button)
        row.addStretch(1)
        self.close_button = action_button("Close", "secondary")
        self.close_button.clicked.connect(self.accept)
        row.addWidget(self.close_button)
        self.clear_button = action_button("Clear", "primary", "delete")
        self.clear_button.setAutoDefault(False)
        self.clear_button.clicked.connect(self._on_clear)
        row.addWidget(self.clear_button)
        layout.addLayout(row)

        self._show_sizes()
        self.boxes[storage.TEMPORARY].setChecked(True)
        self._refresh()
        self.setMinimumWidth(460)

    def selected(self):
        return [part for part, box in self.boxes.items() if box.isChecked()]

    def _show_sizes(self):
        for part, label, _detail in storage.PARTS:
            size = storage.size(part)
            self.boxes[part].setText(label if size is None else f"{label} ({util.fmt_size(size)})")

    def _refresh(self, *_):
        chosen = self.selected()
        self.clear_button.setEnabled(bool(chosen))
        self.all_button.setText("Select none" if len(chosen) == len(self.boxes) else "Select all")

    def _toggle_all(self):
        check = len(self.selected()) != len(self.boxes)
        for box in self.boxes.values():
            box.setChecked(check)

    def _confirmed(self, chosen):
        lost = [label for part, label, _detail in storage.PARTS if part in chosen and part != storage.TEMPORARY]
        if not lost:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Clear cache")
        box.setText("This removes for good:\n\n" + "\n".join(f"\u2022 {label}" for label in lost)
                    + "\n\nThis cannot be undone.")
        yes = box.addButton("Remove", QMessageBox.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.Cancel))
        box.exec()
        return box.clickedButton() is yes

    def _on_clear(self):
        chosen = self.selected()
        if self._busy():
            self.status.setText("An upload or the compressor is running. Clear the cache when it has finished.")
            return
        if not self._confirmed(chosen):
            return
        browser_in_use = False
        if storage.TEMPORARY in chosen or storage.LOGINS in chosen:
            browser_in_use = web_login_dialog.clear_loaded_profile(sign_out=storage.LOGINS in chosen)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            failed = [part for part in chosen if not storage.clear(part, browser_in_use)]
        finally:
            QApplication.restoreOverrideCursor()
        self.cleared += [part for part in chosen if part not in self.cleared]
        for box in self.boxes.values():
            box.setChecked(False)
        self._show_sizes()
        if failed:
            names = ", ".join(label for part, label, _detail in storage.PARTS if part in failed)
            self.status.setText(f"Some files are in use and could not be removed ({names}). "
                                "Close the uploader, open it again and retry.")
        elif storage.LOGINS in chosen:
            self.status.setText("Cleared. An uploader window that is already signed in stays so until you close it.")
        else:
            self.status.setText("Cleared.")
