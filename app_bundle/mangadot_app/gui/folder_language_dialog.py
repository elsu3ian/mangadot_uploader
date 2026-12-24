"""Asks which language each group subfolder is in, for group folders whose
name carries no language tag ('Asura Scans' rather than 'Asura Scans [EN]')."""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QGridLayout, QLabel, QComboBox, QDialogButtonBox, QPushButton,
    QFrame, QHBoxLayout, QScrollArea, QWidget,
)

from .. import util
from ..parser import LOOSE_FILES_KEY
from . import glass, theme
from .theme import Color
from .widgets import (hint_label, section_label, attach_combo_dots_overlay, heading, action_button,
                      back_button, continue_button, glyph_label, TitledCard)


_COMBO_STYLE = f"""
    QComboBox {{
        background-color: {theme.INPUT_BG};
        border: 1px solid {Color.ACCENT_SOFT_BORDER};
        border-radius: 8px;
        padding: 7px 30px 7px 10px;
        color: {Color.TEXT_PRIMARY};
    }}
    QComboBox::down-arrow {{
        image: none;
        width: 0px;
        height: 0px;
    }}
    QComboBox:focus {{
        border: 1px solid {Color.ACCENT};
    }}
"""


def _language_combo(selected):
    combo = QComboBox()
    combo.setStyleSheet(_COMBO_STYLE)
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(10)
    for code, name in util.LANGUAGES:
        combo.addItem(f"{name} ({code})", code)
    idx = combo.findData(selected)
    combo.setCurrentIndex(idx if idx >= 0 else 0)
    attach_combo_dots_overlay(combo)
    return combo


class FolderLanguageDialog(QDialog):
    """folders: [(folder_name, file_count)]. After accept(),
    `languages` is {folder_name: language_code}."""

    def __init__(self, folders, default_language, parent=None):
        super().__init__(parent)
        glass.attach(self)
        self.setWindowTitle("Language of folders")
        self.languages = {}
        self._combos = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(heading(
            "Language of folders",
            "These have no language tag. Pick the language of each one. "
            "(Name a folder like 'Asura Scans [EN]' and it won't be asked.)",
            glyph="globe",
        ))

        # set every folder at once
        all_strip = QFrame()
        all_strip.setProperty("glass", "info")
        row = QGridLayout(all_strip)
        row.setContentsMargins(12, 8, 8, 8)
        row.setHorizontalSpacing(10)
        cap = QLabel("Set all to")
        cap.setProperty("role", "muted")
        self.all_combo = _language_combo(default_language)
        apply_all = action_button("Apply to all", "secondary", "check")
        apply_all.setAutoDefault(False)
        apply_all.clicked.connect(self._apply_all)
        row.addWidget(cap, 0, 0)
        row.addWidget(self.all_combo, 0, 1)
        row.addWidget(apply_all, 0, 2)
        row.setColumnStretch(1, 1)
        layout.addWidget(all_strip)

        # one row per folder, scrolling when there are many
        card = TitledCard("Per folder", "perFolderCard")
        rows = QWidget()
        grid = QGridLayout(rows)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for i, (name, count) in enumerate(folders):
            files_text = f"{count} file{'s' if count != 1 else ''}"
            loose = name == LOOSE_FILES_KEY
            grid.addWidget(glyph_label("list" if loose else "folder", Color.ACCENT, 15), i, 0)
            label = QLabel(f"{'Files outside folders' if loose else name}"
                           f"  <span style='color:{Color.TEXT_MUTED};'>{files_text}</span>")
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            combo = _language_combo(default_language)
            grid.addWidget(label, i, 1)
            grid.addWidget(combo, i, 2)
            self._combos[name] = combo
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        scroll.setWidget(rows)
        card.addWidget(scroll)
        layout.addWidget(card, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        back = back_button()
        back.setAutoDefault(False)
        back.clicked.connect(self.reject)
        ok = continue_button()
        ok.setDefault(True)
        ok.clicked.connect(self._on_accept)
        buttons.addWidget(back)
        buttons.addWidget(ok)
        layout.addLayout(buttons)
        self.setMinimumWidth(460)
        self.resize(560, min(330 + 46 * len(folders), 640))

    def _apply_all(self):
        code = self.all_combo.currentData()
        for combo in self._combos.values():
            combo.setCurrentIndex(combo.findData(code))

    def _on_accept(self):
        self.languages = {name: combo.currentData() for name, combo in self._combos.items()}
        self.accept()
