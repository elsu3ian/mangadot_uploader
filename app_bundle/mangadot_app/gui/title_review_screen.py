"""Title review/editing screen."""
import re
import threading
import logging
import shiboken6
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTableWidget,
    QTableWidgetItem, QMenu, QDialog, QDialogButtonBox, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QAbstractItemView,
    QInputDialog, QStyledItemDelegate, QHeaderView, QSizePolicy, QComboBox,
    QFrame, QScrollArea, QCheckBox
)
from PySide6.QtGui import QColor, QAction, QFont
from .widgets import Card, align_headers, heading, section_label, hint_label, make_flat, make_flat_link, DialogSafeLineEdit, GroupPillWidget
from .widgets import (action_button, back_button, continue_button, FooterBar, glyph_icon,
                      glyph_label, ResponsiveRow)
from .. import parser as parser_mod
from .. import util
from .. import config as config_mod
from .. import net
from . import glass, theme
from .stitch_dialog import StitchDialog
from .theme import Color
from . import thread_is_running, workers
from .group_config_dialog import _ManualSearchWorker

COL_FILENAME = 0
COL_NUMBER = 1
COL_TITLE = 2
COL_LANGUAGE = 3
COL_GROUP = 4
COL_SIZE = 5

DUPLICATE_BG = QColor(Color.ROW_DUPLICATE)
ROW_HEIGHT = 34


class ReadOnlyDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        return None


class CompactCellEditDelegate(QStyledItemDelegate):
    """QLineEdit editor for in-table cell editing (Title/Number columns).

    The global QLineEdit stylesheet is tuned for normal-height form fields
    (7px vertical padding on top of a border), which is taller than this
    table's 34px rows. Without an override here, the *default* global-
    styled QLineEdit gets dropped into a cell only slightly taller than
    the text itself, so the padding eats into the glyphs and the box
    renders squashed/clipped mid-edit (worst on the Title column, since
    it holds the longest text). This delegate gives the editor its own
    minimal-padding style and pins it to the actual row height,
    independent of the global form-input QSS."""

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        editor.setStyleSheet(
            f"QLineEdit {{ background-color: {Color.BG_INPUT}; color: {Color.TEXT_PRIMARY}; "
            f"border: 1px solid {Color.ACCENT}; border-radius: 4px; padding: 1px 6px; }}"
        )
        return editor

    def updateEditorGeometry(self, editor, option, index):
        rect = option.rect
        editor.setGeometry(rect.x(), rect.y(), rect.width(), rect.height())


class _FindReplaceDialog(QDialog):
    def __init__(self, targets, scope_description, parent=None):
        super().__init__(parent)
        glass.attach(self)
        self.targets = targets
        self.setWindowTitle("Remove word/phrase")
        self.resize(480, 420)
        self.confirmed_pattern = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(hint_label(f"Applies to: {scope_description}"))

        self.pattern_input = QLineEdit()
        self.pattern_input.setPlaceholderText("Plain text, or a regex pattern")
        self.pattern_input.textChanged.connect(self._update_preview)
        layout.addWidget(self.pattern_input)

        self.preview_list = QListWidget()
        layout.addWidget(self.preview_list, 1)

        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        self.summary_label.setProperty("role", "muted")
        layout.addWidget(self.summary_label)

        buttons = QDialogButtonBox()
        buttons.addButton(QDialogButtonBox.Ok).setProperty("variant", "primary")
        buttons.addButton(QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _update_preview(self):
        self.preview_list.clear()
        text = self.pattern_input.text().strip()
        if not text:
            self.summary_label.setText("")
            return

        pattern = parser_mod.compile_removal_pattern(text)
        affected = 0
        for f in self.targets:
            new_title = parser_mod.apply_removal_pattern(pattern, f["title"])
            if new_title is not None and new_title != f["title"]:
                affected += 1
                if self.preview_list.count() < 8:
                    self.preview_list.addItem(QListWidgetItem(f"{f['filename']}"))
                    self.preview_list.addItem(QListWidgetItem(f"   \u2212 {f['title']}"))
                    self.preview_list.addItem(QListWidgetItem(f"   + {new_title}"))

        if affected == 0:
            self.summary_label.setText(f'No titles contain "{text}" \u2014 nothing to change.')
        else:
            extra = affected - min(affected, 8)
            suffix = f" (...and {extra} more)" if extra > 0 else ""
            self.summary_label.setText(f"This will change {affected} of {len(self.targets)} title(s).{suffix}")

    def _on_accept(self):
        text = self.pattern_input.text().strip()
        if not text:
            self.reject()
            return
        self.confirmed_pattern = parser_mod.compile_removal_pattern(text)
        self.accept()


class _CandidatePickerDialog(QDialog):
    def __init__(self, filename, candidates, parent=None, number=None):
        super().__init__(parent)
        glass.attach(self)
        self.candidates = candidates or [("Full title (as detected)", filename)]
        self.setWindowTitle(f"Select title for {filename}")
        self.resize(460, 360)
        self.number = number
        self.result_title = None
        self.result_kind = None
        self.result_pattern = None
        self.result_candidate_index = None
        self.result_pattern_text = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(10)
        self.list_widget = QListWidget()
        for i, (label, text) in enumerate(self.candidates):
            item = QListWidgetItem(f"{label}: {text}")
            item.setData(Qt.UserRole, ("candidate", text, i))
            self.list_widget.addItem(item)

        remove_item = QListWidgetItem("Remove word/phrase (regex)\u2026")
        remove_item.setData(Qt.UserRole, ("regex_remove", None, None))
        self.list_widget.addItem(remove_item)

        zeros_item = QListWidgetItem("Remove unnecessary leading zeros\u2026")
        zeros_item.setData(Qt.UserRole, ("strip_zeros", None, None))
        self.list_widget.addItem(zeros_item)

        custom_item = QListWidgetItem("Type my own\u2026")
        custom_item.setData(Qt.UserRole, ("custom", None, None))
        self.list_widget.addItem(custom_item)

        pattern_item = QListWidgetItem("Custom pattern (e.g. \u201cScene N\u201d)\u2026")
        pattern_item.setData(Qt.UserRole, ("custom_pattern", None, None))
        self.list_widget.addItem(pattern_item)

        self.list_widget.itemDoubleClicked.connect(self._on_item_chosen)
        layout.addWidget(self.list_widget)

        buttons = QDialogButtonBox()
        buttons.addButton(QDialogButtonBox.Ok).setProperty("variant", "primary")
        buttons.addButton(QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_item_chosen(self, item):
        self._resolve(item)
        if self.result_title is not None:
            self.accept()

    def _on_ok(self):
        item = self.list_widget.currentItem()
        if item is None:
            return
        self._resolve(item)
        if self.result_title is not None:
            self.accept()

    def _resolve(self, item):
        kind, value, index = item.data(Qt.UserRole)
        base_label, base_text = self.candidates[0]

        if kind == "candidate":
            self.result_title = value
            self.result_kind = "candidate"
            self.result_candidate_index = index
        elif kind == "strip_zeros":
            new_title = parser_mod.strip_leading_zeros_in_title(base_text)
            self.result_title = new_title
            self.result_kind = "strip_zeros"
        elif kind == "regex_remove":
            text, ok = QInputDialog.getText(
                self, "Remove word/phrase", "Enter word/phrase to remove (plain text, or a regex pattern):"
            )
            if not ok or not text.strip():
                return
            pattern = parser_mod.compile_removal_pattern(text.strip())
            new_title = parser_mod.apply_removal_pattern(pattern, base_text)
            if new_title is None:
                QMessageBox.warning(self, "Empty result", "Removing that would leave an empty title \u2014 try a narrower pattern.")
                return
            self.result_title = new_title
            self.result_kind = "regex_remove"
            self.result_pattern = pattern
        elif kind == "custom":
            text, ok = QInputDialog.getText(self, "Custom title", "Enter custom title:", text=base_text)
            if not ok or not text.strip():
                return
            self.result_title = text.strip()
            self.result_kind = "custom"
        elif kind == "custom_pattern":
            text, ok = QInputDialog.getText(
                self, "Custom pattern",
                "Enter a title pattern.\n\n"
                "Use N to mark where the chapter or volume number should appear,\n"
                "e.g. \u201cScene N\u201d, \u201cPage N\u201d, \u201cPart N: Awakening\u201d.\n\n"
                "If the pattern does not include N, the number will be appended\n"
                "automatically \u2014 for example, \u201cChapter\u201d becomes \u201cChapter 1\u201d, \u201cChapter 2\u201d, and so on:",
            )
            if not ok:
                return
            text = text.strip()
            if not text:
                return
            self.result_pattern_text = text
            self.result_title = parser_mod.apply_custom_number_pattern(text, self.number) if self.number is not None else text
            self.result_kind = "custom_pattern"


_GroupPillWidget = GroupPillWidget


class _GroupPickerDialog(QDialog):
    """Multi-group credit picker dialog. Allows searching MangaDot's group
    directory or entering numeric IDs to attach one or multiple groups (pills)
    to the target file(s) for joint scanlations / collaborations.
    """

    def __init__(self, session, targets_description, current_groups=None, current_group_ids=None, current_group=None, parent=None):
        super().__init__(parent)
        glass.attach(self)
        self.session = session
        self.selected_groups = []
        self._threads = []
        self._workers = []

        if current_groups:
            c_names = [current_groups] if isinstance(current_groups, str) else list(current_groups)
            c_ids = list(current_group_ids or [])
            for i, name in enumerate(c_names):
                gid = c_ids[i] if i < len(c_ids) else None
                if name:
                    self.selected_groups.append({"id": gid, "name": str(name).strip()})
        elif current_group_ids:
            for gid in current_group_ids:
                if gid:
                    self.selected_groups.append({"id": gid, "name": f"ID {gid}"})
        elif current_group:
            parts = [p.strip() for p in str(current_group).split(",") if p.strip()]
            for p in parts:
                self.selected_groups.append({"id": None, "name": p})

        self.setWindowTitle("Change group(s)")
        self.resize(480, 500)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(10)

        layout.addWidget(hint_label(f"Applies to: {targets_description}"))

        layout.addWidget(section_label("Assigned groups"))

        self.pills_container = QWidget()
        self.pills_layout = QHBoxLayout(self.pills_container)
        self.pills_layout.setContentsMargins(6, 4, 6, 4)
        self.pills_layout.setSpacing(8)
        self.pills_layout.setAlignment(Qt.AlignLeft)

        self.pills_scroll = QScrollArea()
        self.pills_scroll.setWidgetResizable(True)
        self.pills_scroll.setFrameShape(QFrame.NoFrame)
        self.pills_scroll.setObjectName("pills")
        self.pills_scroll.setStyleSheet(
            f"QScrollArea#pills {{ background-color: {theme.SUBTLE_BG}; border: none; border-radius: 12px; }}")
        self.pills_scroll.setFixedHeight(48)
        self.pills_scroll.setWidget(self.pills_container)
        layout.addWidget(self.pills_scroll)

        layout.addWidget(section_label("Add a group from MangaDot"))
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.search_input = DialogSafeLineEdit()
        self.search_input.setPlaceholderText("Search group by name, or enter numeric ID directly")
        self.search_input.returnPressed.connect(self._on_search)
        search_row.addWidget(self.search_input, 1)

        self.search_glass = QWidget()   # plain holder for the Search button
        self.search_glass.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        search_glass_layout = QHBoxLayout(self.search_glass)
        search_glass_layout.setContentsMargins(0, 0, 0, 0)
        self.search_button = action_button("Search", "primary", "search")
        self.search_button.setAutoDefault(False)
        self.search_button.setDefault(False)
        self.search_button.clicked.connect(self._on_search)
        search_glass_layout.addWidget(self.search_button)
        search_row.addWidget(self.search_glass)
        layout.addLayout(search_row)

        self.results_list = QListWidget()
        self.results_list.itemDoubleClicked.connect(self._on_result_picked)
        layout.addWidget(self.results_list, 1)

        self.feedback_label = QLabel("Double-click a search result to add it to the assigned groups.")
        self.feedback_label.setWordWrap(True)
        self.feedback_label.setProperty("role", "muted")
        layout.addWidget(self.feedback_label)

        buttons = QDialogButtonBox()
        accept_button = buttons.addButton("Apply groups", QDialogButtonBox.AcceptRole)
        accept_button.setAutoDefault(False)
        accept_button.setDefault(False)
        accept_button.setProperty("variant", "primary")

        clear_btn = action_button("Clear all", "flat")
        clear_btn.clicked.connect(self._on_clear_all)
        buttons.addButton(clear_btn, QDialogButtonBox.ActionRole)

        cancel_button = buttons.addButton(QDialogButtonBox.Cancel)
        cancel_button.setAutoDefault(False)
        cancel_button.setDefault(False)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._refresh_pills()

    def _refresh_pills(self):
        while self.pills_layout.count():
            item = self.pills_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not self.selected_groups:
            empty_lbl = QLabel("No groups assigned (upload with no group credit)")
            empty_lbl.setProperty("role", "hint")
            self.pills_layout.addWidget(empty_lbl)
        else:
            for g in self.selected_groups:
                pill = _GroupPillWidget(g)
                pill.removed.connect(self._on_remove_group)
                self.pills_layout.addWidget(pill)

        self.pills_layout.addStretch(1)

    def _on_remove_group(self, group):
        self.selected_groups = [
            g for g in self.selected_groups
            if not (g.get("id") == group.get("id") and g.get("name") == group.get("name"))
        ]
        self._refresh_pills()

    def _on_clear_all(self):
        self.selected_groups = []
        self._refresh_pills()
        self.feedback_label.setText("Cleared all groups.")
        self.feedback_label.setProperty("role", "muted")
        self.feedback_label.style().unpolish(self.feedback_label)
        self.feedback_label.style().polish(self.feedback_label)

    def _add_group_dict(self, group):
        gid = group.get("id")
        gname = group.get("name") or (f"ID {gid}" if gid else "")
        for existing in self.selected_groups:
            if gid and existing.get("id") == gid:
                return
            if gname and existing.get("name", "").lower() == gname.lower():
                return
        self.selected_groups.append({"id": gid, "name": gname})
        self._refresh_pills()
        self.feedback_label.setText(f"Added group: {gname}")
        self.feedback_label.setProperty("role", "success")
        self.feedback_label.style().unpolish(self.feedback_label)
        self.feedback_label.style().polish(self.feedback_label)

    def _on_search(self):
        query = self.search_input.text().strip()
        if not query:
            return

        if query.isdigit():
            self._add_group_dict({"id": int(query), "name": f"ID {query}"})
            self.search_input.clear()
            return

        if self.session is None:
            QMessageBox.warning(
                self, "Can't search right now",
                "No active session to search MangaDot's directory — enter the group's numeric ID instead."
            )
            return

        self.results_list.clear()
        self.results_list.addItem(QListWidgetItem(f"Searching for '{query}'…"))
        self.search_button.setEnabled(False)

        worker = _ManualSearchWorker(self.session, query)
        workers.prune_finished(self._threads, self._workers)
        thread, worker = workers.run_worker(worker, on_finished=self._on_search_finished)
        self._threads.append(thread)
        self._workers.append(worker)

    def _on_search_finished(self, query, results):
        self.search_button.setEnabled(True)
        self.results_list.clear()
        if not results:
            self.results_list.addItem(
                QListWidgetItem(f"No groups found for '{query}'. Try a different spelling, or enter numeric ID above.")
            )
            return
        for g in results:
            item = QListWidgetItem(f"{g['name']} (ID: {g['id']})")
            item.setData(Qt.UserRole, g)
            self.results_list.addItem(item)

    def _on_result_picked(self, item):
        group = item.data(Qt.UserRole)
        if not group:
            return
        self._add_group_dict(group)

    def _on_accept(self):
        self.accept()

    @property
    def resolved_group_name(self):
        return ", ".join(g["name"] for g in self.selected_groups if g.get("name")) if self.selected_groups else None

    @property
    def resolved_group_id(self):
        return self.selected_groups[0]["id"] if (self.selected_groups and self.selected_groups[0].get("id")) else None

    @property
    def resolved_group_names(self):
        return [g["name"] for g in self.selected_groups if g.get("name")]

    @property
    def resolved_group_ids(self):
        return [g["id"] for g in self.selected_groups if g.get("id") is not None]

    def closeEvent(self, event):
        for thread in self._threads:
            if thread_is_running(thread):
                thread.quit()
                thread.wait(2000)
        super().closeEvent(event)


class _ScanlatorPickerDialog(QDialog):
    def __init__(self, targets_description, parent=None):
        super().__init__(parent)
        glass.attach(self)
        self.scanlator_name = None
        self.setWindowTitle("Set individual scanlator")
        self.resize(380, 180)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(10)

        layout.addWidget(hint_label(f"Applies to: {targets_description}"))
        layout.addWidget(section_label("Scanlator name"))

        self.name_input = DialogSafeLineEdit()
        self.name_input.setPlaceholderText("Enter scanlator / uploader name")
        self.name_input.returnPressed.connect(self._on_accept)
        layout.addWidget(self.name_input)
        layout.addStretch(1)

        buttons = QDialogButtonBox()
        accept_button = buttons.addButton("Set scanlator", QDialogButtonBox.AcceptRole)
        accept_button.setAutoDefault(False)
        accept_button.setDefault(False)
        accept_button.setProperty("variant", "primary")
        cancel_button = buttons.addButton(QDialogButtonBox.Cancel)
        cancel_button.setAutoDefault(False)
        cancel_button.setDefault(False)

        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self):
        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "No name", "Please enter a scanlator name.")
            return
        self.scanlator_name = name
        self.accept()


class _LanguagePickerDialog(QDialog):
    """Compact language picker for re-pointing already-selected rows at a
    different language, same idea as _ScanlatorPickerDialog but backed by
    the fixed util.LANGUAGES list instead of free text - there's no
    directory to search (unlike group), just a closed set of ~39 known
    languages, so a plain editable combo (same widget/pattern as
    picker_screen.py's lang_combo on the Manga step) is enough."""

    def __init__(self, targets_description, current_language=None, parent=None):
        super().__init__(parent)
        glass.attach(self)
        self.resolved_language = None
        self.setWindowTitle("Change language")
        self.resize(380, 180)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(10)

        layout.addWidget(hint_label(f"Applies to: {targets_description}"))
        if current_language:
            layout.addWidget(hint_label(f"Current: {current_language}"))
        layout.addWidget(section_label("Language"))

        self.lang_combo = QComboBox()
        self.lang_combo.setEditable(True)
        for code, name in util.LANGUAGES:
            self.lang_combo.addItem(f"{name} ({code})", code)

        if current_language:
            match_idx = -1
            for i in range(self.lang_combo.count()):
                if self.lang_combo.itemData(i) == current_language:
                    match_idx = i
                    break
            if match_idx >= 0:
                self.lang_combo.setCurrentIndex(match_idx)
            else:
                self.lang_combo.setEditText(current_language)

        layout.addWidget(self.lang_combo)
        layout.addStretch(1)

        buttons = QDialogButtonBox()
        accept_button = buttons.addButton("Set language", QDialogButtonBox.AcceptRole)
        accept_button.setAutoDefault(False)
        accept_button.setDefault(False)
        accept_button.setProperty("variant", "primary")
        cancel_button = buttons.addButton(QDialogButtonBox.Cancel)
        cancel_button.setAutoDefault(False)
        cancel_button.setDefault(False)

        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self):
        current_idx = self.lang_combo.currentIndex()
        if current_idx >= 0 and self.lang_combo.itemText(current_idx) == self.lang_combo.currentText():
            code = self.lang_combo.itemData(current_idx)
        else:
            code = parser_mod.extract_lang_code_from_text(self.lang_combo.currentText())
        code = (code or "").strip()
        if not code:
            QMessageBox.warning(self, "No language selected", "Choose or enter a language first.")
            return
        self.resolved_language = code
        self.accept()


def _title_with_number(title, old, new):
    """A title that names the chapter's number follows it: "Chapter 1" becomes "Chapter 13"."""
    found = re.match(r"\s*(?:chapter|chap|ch|volume|vol|episode|ep)[\s.]*(\d+(?:\.\d+)?)(?![\d.]*\d)", title or "", re.IGNORECASE)
    if not found or float(found.group(1)) != float(old):
        return title
    return title[:found.start(1)] + parser_mod.fmt_num(new) + title[found.end(1):]


class TitleReviewScreen(QWidget):
    review_finished = Signal(list)
    back_requested = Signal()
    _remote_numbers_found = Signal(object)      # from the thread that asks MangaDot

    def __init__(self, files, upload_type="chapter", group_label=None, session=None, parent=None, preview_only=False, manga_id=None, language=None):
        """preview_only=True renders the same table/warnings but hides all
        editing tools and swaps the footer for a single 'Done' action that
        doesn't carry the files anywhere further — used by dry-run mode.

        session is optional: it's only needed to search MangaDot's group
        directory from the "Change group for selected" dialog. Without it
        (e.g. dry-run preview has none to give), that dialog still works
        via manual numeric group ID entry."""
        super().__init__(parent)
        self.files = files
        self.upload_type = upload_type
        self.group_label = group_label
        self.session = session
        self.preview_only = preview_only
        self.manga_id = manga_id
        self.language = language
        self._remote_numbers_found.connect(self._apply_remote_existing)
        self._stitches = None               # what was picked in the stitch preview
        self._stitch_memory = None          # what that preview starts with the next time
        self._build_ui()
        self._populate_table()
        self._apply_initial_column_widths()

        if not self.preview_only:
            self._restore_column_order()
            self._start_remote_existing_check()

        self._refresh_warnings()

    @property
    def stitch_spreads(self):
        """False, True, or what was picked in the preview: see compressor.stitch_choice()."""
        if not hasattr(self, "stitch_spreads_check") or not self.stitch_spreads_check.isChecked():
            return False
        if self.stitch_preview_check.isChecked() and self._stitches is not None:
            return self._stitches
        return True

    @property
    def auto_volume_cover(self):
        if hasattr(self, "auto_volume_cover_check") and self.upload_type == "volume":
            return self.auto_volume_cover_check.isChecked()
        return False

    def _sync_stitch_options(self):
        on = self.stitch_spreads_check.isChecked()
        self.stitch_preview_check.setVisible(on)
        self.stitch_pick_button.setVisible(on and self.stitch_preview_check.isChecked())

    def _pick_stitches(self, title=""):
        """Shows the stitch preview. False when it was cancelled."""
        dialog = StitchDialog(self.files, title, self._stitch_memory, self)
        accepted = dialog.exec() == QDialog.Accepted
        if accepted:
            self._stitches, self._stitch_memory = dialog.choice(), dialog.memory()
            count = dialog.count()
            self.stitch_pick_button.setText(f"Pick pages ({count} stitched)" if count else "Pick pages (none stitched)")
        dialog.deleteLater()
        return accepted

    def _start_remote_existing_check(self):
        if not self.session or not self.manga_id or self.preview_only:
            return

        def _worker():
            try:
                remote_numbers = net.fetch_remote_existing_numbers(
                    self.session, self.manga_id, self.upload_type, self.language
                )
                if remote_numbers and shiboken6.isValid(self):
                    self._remote_numbers_found.emit(remote_numbers)
            except Exception as e:
                logging.debug("_start_remote_existing_check error: %s", e)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()

    def _apply_remote_existing(self, remote_numbers):
        if not shiboken6.isValid(self):
            return
        found_count = 0
        for f in self.files:
            try:
                num = float(f.get("number", -1))
                key = str(int(num)) if num.is_integer() else format(num, "g")
                if key in remote_numbers:
                    f["already_on_site"] = True
                    found_count += 1
            except Exception:
                pass
        if found_count > 0:
            self._populate_table()
            if hasattr(self, "skip_existing_button"):
                self.skip_existing_button.setText(f"Skip {found_count} file(s) already on MangaDot")
                self.skip_existing_button.setVisible(True)

    def keep_files(self, names):
        """Back from an upload that was stopped: what was uploaded leaves the list."""
        self.files = [f for f in self.files if f["filename"] in names]
        self._populate_table()
        self._refresh_warnings()

    def _on_skip_existing_clicked(self):
        targets = [f for f in self.files if f.get("already_on_site")]
        if not targets:
            return
        target_ids = {id(t) for t in targets}
        self.files = [f for f in self.files if id(f) not in target_ids]
        if hasattr(self, "skip_existing_button"):
            self.skip_existing_button.setVisible(False)
        self._populate_table()
        self._refresh_warnings()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 10)
        outer.setSpacing(12)

        title = "Preview parsed files" if self.preview_only else "Review before uploading"
        subtitle = (
            "Preview: nothing will be uploaded. This is exactly how MangaDot will see your files."
            if self.preview_only else
            "Double-click a title to edit it, right-click for more options, or use the tools below."
        )
        outer.addWidget(heading(title, subtitle))

        # summary on the left, title tools on the right, wrapping on narrow widths
        tools = QFrame()
        tools_layout = QVBoxLayout(tools)
        tools_layout.setContentsMargins(0, 2, 0, 2)
        tools_layout.setSpacing(0)

        stats_row = ResponsiveRow(breakpoint=780, spacing=8)
        summary_wrap = QWidget()
        summary_box = QHBoxLayout(summary_wrap)
        summary_box.setContentsMargins(0, 0, 0, 0)
        summary_box.setSpacing(8)
        summary_box.addWidget(glyph_label("library", Color.ACCENT, 16))
        self.summary_label = QLabel("")
        self.summary_label.setMinimumWidth(0)
        self.summary_label.setProperty("role", "name")
        summary_box.addWidget(self.summary_label)
        summary_box.addStretch(1)
        stats_row.addWidget(summary_wrap, 1)

        if not self.preview_only:
            btn_wrap = QWidget()
            btn_box = QHBoxLayout(btn_wrap)
            btn_box.setContentsMargins(0, 0, 0, 0)
            btn_box.setSpacing(8)
            self.global_remove_btn = action_button("Remove phrase", "secondary", "edit",
                                                   "Remove a word or phrase from every title")
            self.global_remove_btn.clicked.connect(self._on_global_remove)
            self.ranged_remove_btn = action_button("Remove from selected", "secondary", "edit",
                                                   "Remove a word or phrase from the selected rows' titles")
            self.ranged_remove_btn.clicked.connect(self._on_ranged_remove)
            self.redo_group_btn = action_button("Redo selected", "secondary", "refresh",
                                                "Guess the selected rows' titles again")
            self.redo_group_btn.clicked.connect(self._on_redo_selected)
            for btn in (self.global_remove_btn, self.ranged_remove_btn, self.redo_group_btn):
                btn.setMinimumHeight(34)
                btn_box.addWidget(btn)
            btn_box.addStretch(1)
            stats_row.addWidget(btn_wrap, 0)
        tools_layout.addWidget(stats_row)
        outer.addWidget(tools)

        self.warning_label = QLabel("")
        self.warning_label.setWordWrap(True)
        self.warning_label.setProperty("role", "warning")
        self.warning_label.setProperty("notice", "warning")
        self.warning_label.setVisible(False)
        outer.addWidget(self.warning_label)

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["Filename", "Number", "Title", "Language", "Group", "Size"])
        align_headers(self.table, left=(COL_FILENAME, COL_TITLE, COL_LANGUAGE, COL_GROUP), right=(COL_SIZE,))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.table.setShowGrid(False)
        self.table.setFocusPolicy(Qt.StrongFocus)

        if self.preview_only:
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        else:
            self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)

        self.readonly_delegate = ReadOnlyDelegate(self.table)
        self.table.setItemDelegateForColumn(COL_FILENAME, self.readonly_delegate)
        self.table.setItemDelegateForColumn(COL_LANGUAGE, self.readonly_delegate)
        self.table.setItemDelegateForColumn(COL_GROUP, self.readonly_delegate)
        self.table.setItemDelegateForColumn(COL_SIZE, self.readonly_delegate)

        self.compact_edit_delegate = CompactCellEditDelegate(self.table)
        self.table.setItemDelegateForColumn(COL_NUMBER, self.compact_edit_delegate)
        self.table.setItemDelegateForColumn(COL_TITLE, self.compact_edit_delegate)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_FILENAME, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_NUMBER, QHeaderView.Fixed)
        header.setSectionResizeMode(COL_TITLE, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_LANGUAGE, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_GROUP, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_SIZE, QHeaderView.Fixed)
        header.setSectionsMovable(not self.preview_only)
        header.setHighlightSections(False)

        self.table.itemChanged.connect(self._on_item_changed)
        if not self.preview_only:
            self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
            self.table.setContextMenuPolicy(Qt.CustomContextMenu)
            self.table.customContextMenuRequested.connect(self._on_context_menu)

        outer.addWidget(self.table, 1)

        options_row = QHBoxLayout()
        options_row.setSpacing(16)

        if not self.preview_only:
            self.stitch_spreads_check = QCheckBox("Stitch double-page spreads")
            self.stitch_spreads_check.setCursor(Qt.PointingHandCursor)
            saved_stitch = bool(config_mod.load_config().get("stitch_spreads", False))
            self.stitch_spreads_check.setChecked(saved_stitch)
            self.stitch_spreads_check.toggled.connect(lambda v: config_mod.remember_setting_force("stitch_spreads", bool(v)))
            options_row.addWidget(self.stitch_spreads_check)

            self.stitch_preview_check = QCheckBox("Preview and pick the pages")
            self.stitch_preview_check.setCursor(Qt.PointingHandCursor)
            self.stitch_preview_check.setToolTip("Shows every page before the upload, so you decide which ones are stitched.\n"
                                                 "Off: MangaDot looks for the double pages itself.")
            self.stitch_preview_check.setChecked(bool(config_mod.load_config().get("stitch_preview", False)))
            self.stitch_preview_check.toggled.connect(lambda v: config_mod.remember_setting_force("stitch_preview", bool(v)))
            options_row.addWidget(self.stitch_preview_check)
            self.stitch_pick_button = action_button("Pick pages", "secondary", "book", "Open the preview now")
            self.stitch_pick_button.setAutoDefault(False)
            self.stitch_pick_button.clicked.connect(lambda: self._pick_stitches())
            options_row.addWidget(self.stitch_pick_button)
            for box in (self.stitch_spreads_check, self.stitch_preview_check):
                box.toggled.connect(self._sync_stitch_options)
            self._sync_stitch_options()

            self.auto_volume_cover_check = QCheckBox("Auto-set first page as volume cover")
            self.auto_volume_cover_check.setCursor(Qt.PointingHandCursor)
            self.auto_volume_cover_check.setChecked(True)
            if self.upload_type != "volume":
                self.auto_volume_cover_check.setVisible(False)
            options_row.addWidget(self.auto_volume_cover_check)

            options_row.addStretch(1)

            self.skip_existing_button = action_button("Skip files already on MangaDot", "secondary", "filter")
            self.skip_existing_button.setAutoDefault(False)
            self.skip_existing_button.setIcon(glyph_icon("filter", Color.WARNING, 16))
            self.skip_existing_button.setProperty("variant", "warning")
            self.skip_existing_button.setVisible(False)
            self.skip_existing_button.clicked.connect(self._on_skip_existing_clicked)
            options_row.addWidget(self.skip_existing_button)
            outer.addLayout(options_row)

        self.footer = FooterBar("Click Done to go back."
                           if self.preview_only else
                           "Select rows and press Delete to leave them out · right-click for more.")
        if not self.preview_only:
            self.back_button = back_button()
            self.back_button.setAutoDefault(False)
            self.back_button.clicked.connect(self.back_requested.emit)
            self.footer.add_left(self.back_button)

        if self.preview_only:
            self.proceed_button = action_button("Done", "primary", "check")
            self.proceed_button.setMinimumWidth(120)
            self.proceed_button.clicked.connect(lambda: self.review_finished.emit(self.files))
        else:
            self.proceed_button = continue_button("Proceed with upload", "upload")
            self.proceed_button.clicked.connect(self._on_proceed)
        self.footer.addWidget(self.proceed_button)
        outer.addWidget(self.footer)

        self._populating = False

    def set_footer_visible(self, visible: bool):
        if hasattr(self, "footer"):
            self.footer.setVisible(bool(visible))

    def _restore_column_order(self):
        """Restores column ORDER only (e.g. if the person dragged 'Group'
        before 'Title' last time) - never width. Widths are always
        recomputed fresh in _apply_initial_column_widths() from whatever
        files are actually in the table this run, so a Group column
        sized for a long group name last session can't stick around and
        clip a short one this session (or vice versa). Using
        QHeaderView.saveState()/restoreState() for this used to persist
        the whole header as one opaque blob, including widths - that's
        the bug that caused the Group column to stay stuck at a stale
        narrow width."""
        cfg = config_mod.load_config()
        order = cfg.get("review_table_column_order")
        if not order or len(order) != self.table.columnCount():
            return
        header = self.table.horizontalHeader()
        for target_visual_index, logical_index in enumerate(order):
            current_visual_index = header.visualIndex(logical_index)
            if current_visual_index != -1 and current_visual_index != target_visual_index:
                header.moveSection(current_visual_index, target_visual_index)

    def _apply_initial_column_widths(self):
        """Sets sane starting widths instead of relying on
        resizeColumnsToContents(), which fights Stretch-mode columns and
        produces unpredictable results (columns locking in too narrow,
        e.g. Group showing only 'W...' for 'WebToon') depending on what
        happened to be in the table at the moment it's called."""
        metrics = self.table.fontMetrics()

        filename_width = max(
            (metrics.horizontalAdvance(f["filename"]) for f in self.files), default=0
        )
        self.table.setColumnWidth(COL_FILENAME, min(max(filename_width + 32, 220), 460))

        group_width = max(
            (metrics.horizontalAdvance(", ".join(f["groups"]) if f.get("groups") else (self.group_label or "-"))
             for f in self.files), default=0
        )
        self.table.setColumnWidth(COL_GROUP, min(max(group_width + 28, 90), 220))

        lang_width = max(
            (metrics.horizontalAdvance(f.get("language") or "-") for f in self.files), default=0
        )
        self.table.setColumnWidth(COL_LANGUAGE, min(max(lang_width + 28, 104), 140))   # header "Language" fits

        self.table.setColumnWidth(COL_NUMBER, 90)
        self.table.setColumnWidth(COL_SIZE, 100)

    _TITLE_MIN_WIDTH = 220

    def _keep_title_visible(self):
        """In a narrow window the stretching Title column was squeezed to
        nothing by a wide Filename column. Narrow Filename (down to 160 px)
        until Title has at least _TITLE_MIN_WIDTH again."""
        table = getattr(self, "table", None)
        if table is None:
            return
        others = sum(table.columnWidth(c) for c in range(table.columnCount()) if c != COL_TITLE)
        title_room = table.viewport().width() - others
        if title_room < self._TITLE_MIN_WIDTH:
            fname = table.columnWidth(COL_FILENAME)
            table.setColumnWidth(COL_FILENAME, max(160, fname - (self._TITLE_MIN_WIDTH - title_room)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._keep_title_visible()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and not self.preview_only:
            self._remove_selected_rows()
        else:
            super().keyPressEvent(event)

    def _populate_table(self):
        self.table.blockSignals(True)
        try:
            self._populating = True
            self.table.clearContents()
            self.table.setRowCount(len(self.files))
            has_groups = True
            self.table.setColumnHidden(COL_GROUP, not has_groups)

            mono = theme.mono_font()

            for row, f in enumerate(self.files):
                display_name = f"[On MangaDot] {f['filename']}" if f.get("already_on_site") else f["filename"]
                filename_item = QTableWidgetItem(display_name)
                filename_item.setFlags(filename_item.flags() & ~Qt.ItemIsEditable)
                if f.get("already_on_site"):
                    filename_item.setForeground(QColor(Color.WARNING))
                    filename_item.setToolTip("This chapter or volume is already published or pending on MangaDot.")
                else:
                    filename_item.setForeground(QColor(Color.TEXT_SECONDARY))
                self.table.setItem(row, COL_FILENAME, filename_item)

                number_item = QTableWidgetItem(parser_mod.fmt_num(f["number"]))
                number_item.setTextAlignment(Qt.AlignCenter)
                number_item.setFont(mono)
                self.table.setItem(row, COL_NUMBER, number_item)

                title_item = QTableWidgetItem(f["title"] or "-")
                title_font = theme.base_font()
                title_font.setWeight(QFont.DemiBold)
                title_item.setFont(title_font)
                self.table.setItem(row, COL_TITLE, title_item)

                lang_item = QTableWidgetItem(f.get("language") or "-")
                lang_item.setFlags(lang_item.flags() & ~Qt.ItemIsEditable)
                lang_item.setForeground(QColor(Color.TEXT_MUTED))
                self.table.setItem(row, COL_LANGUAGE, lang_item)

                if f.get("scanlator"):
                    group_str = f"Scanlator: {f['scanlator']}"
                elif f.get("groups"):
                    group_str = ", ".join(f["groups"])
                elif f.get("group_ids") == [] or not f.get("group_ids"):
                    if self.group_label and self.group_label != "Multiple / Auto-Detected":
                        group_str = self.group_label
                    else:
                        group_str = "None (no group)"
                else:
                    group_str = self.group_label or "-"
                
                group_item = QTableWidgetItem(group_str)
                group_item.setFlags(group_item.flags() & ~Qt.ItemIsEditable)
                group_item.setForeground(QColor(Color.TEXT_MUTED))
                self.table.setItem(row, COL_GROUP, group_item)

                size_item = QTableWidgetItem(util.fmt_size(f["size"]))
                size_item.setFlags(size_item.flags() & ~Qt.ItemIsEditable)
                size_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                size_item.setForeground(QColor(Color.TEXT_MUTED))
                self.table.setItem(row, COL_SIZE, size_item)

        finally:
            self.table.blockSignals(False)
            self._populating = False
        self._update_summary()

    def _update_summary(self):
        total_size = sum(f["size"] for f in self.files)
        unit = "volume" if self.upload_type == "volume" else "chapter"
        unit_plural = f"{len(self.files)} {unit}{'s' if len(self.files) != 1 else ''}"
        self.summary_label.setText(f"{unit_plural}  \u00b7  {util.fmt_size(total_size)} total")

    def _refresh_warnings(self):
        missing = parser_mod.find_missing_numbers(self.files)
        dups = parser_mod.find_duplicate_numbers(self.files)

        messages = []
        if missing:
            term = "chapters" if self.upload_type == "chapter" else "volumes"
            if len(missing) <= 15:
                messages.append(f"Missing {term} in sequence: {', '.join(map(str, missing))}")
            else:
                messages.append(f"Missing {term}: {len(missing)} {term} missing between {missing[0]} and {missing[-1]}.")
        if dups:
            term = "number" if self.upload_type == "chapter" else "volume number"
            dup_desc = ", ".join(parser_mod.fmt_num(n) for n in sorted(dups))
            messages.append(f"Duplicate {term}(s): {dup_desc} (highlighted below)")

        if messages:
            self.warning_label.setText("   \u00b7   ".join(messages))
            self.warning_label.setVisible(True)
        else:
            self.warning_label.setVisible(False)
        self._highlight_duplicates(dups)

    def _highlight_duplicates(self, dups):
        dup_numbers = set(dups.keys())
        for row, f in enumerate(self.files):
            is_dup = f["number"] in dup_numbers
            for col in (COL_FILENAME, COL_NUMBER, COL_TITLE):
                item = self.table.item(row, col)
                if item is not None:
                    if is_dup:
                        item.setBackground(DUPLICATE_BG)
                    else:
                        item.setData(Qt.BackgroundRole, None)

    def _on_item_changed(self, item):
        if self._populating:
            return

        row = item.row()
        if row >= len(self.files) or row < 0:
            return

        f = self.files[row]

        if item.column() == COL_NUMBER:
            try:
                new_num = float(item.text())
                if not 0 <= new_num < 1_000_000:        # also not "nan"
                    raise ValueError
            except ValueError:
                self.table.blockSignals(True)
                try:
                    self._populating = True
                    item.setText(parser_mod.fmt_num(f["number"]))
                finally:
                    self.table.blockSignals(False)
                    self._populating = False
                QMessageBox.warning(self, "Invalid number", "Please enter a valid number (e.g. 0, 1.5, 12).")
                return

            if f["number"] != new_num:
                f["title"] = _title_with_number(f.get("title"), f["number"], new_num)
                f["number"] = new_num
                QTimer.singleShot(0, self._resort_and_refresh)

        elif item.column() == COL_TITLE:
            new_title = item.text().strip()
            if not new_title:
                self.table.blockSignals(True)
                try:
                    self._populating = True
                    item.setText(f["title"] or "-")
                finally:
                    self.table.blockSignals(False)
                    self._populating = False
                return
            f["title"] = new_title

    def _resort_and_refresh(self):
        self.files.sort(key=lambda x: x["number"])
        self._populate_table()
        self._refresh_warnings()

    def _selected_files(self):
        rows = sorted(set(idx.row() for idx in self.table.selectedIndexes()))
        return [self.files[r] for r in rows]

    def _remove_selected_rows(self):
        targets = self._selected_files()
        if not targets:
            return

        msg = QMessageBox(self)
        msg.setWindowTitle("Exclude files")
        msg.setText(f"Remove {len(targets)} file(s) from the upload queue?")
        yes_btn = msg.addButton(QMessageBox.Yes)
        msg.addButton(QMessageBox.No)
        msg.setDefaultButton(QMessageBox.No)
        msg.exec()

        if msg.clickedButton() == yes_btn:
            target_ids = {id(t) for t in targets}
            self.files = [f for f in self.files if id(f) not in target_ids]
            self._populate_table()
            self._refresh_warnings()

    def _on_context_menu(self, pos):
        item = self.table.itemAt(pos)
        if item is None:
            return
        row = item.row()

        selected_rows = {idx.row() for idx in self.table.selectionModel().selectedRows()}
        if row not in selected_rows:
            self.table.selectRow(row)

        menu = QMenu(self)
        if item.column() == COL_TITLE:
            pick_action = QAction("Pick title from candidates\u2026", self)
            pick_action.triggered.connect(lambda: self._open_candidate_picker(row))
            menu.addAction(pick_action)
        elif item.column() == COL_GROUP:
            edit_grp_action = QAction("Edit group(s) for this file\u2026", self)
            edit_grp_action.triggered.connect(lambda: self._edit_group_for_row(row))
            menu.addAction(edit_grp_action)
        elif item.column() == COL_LANGUAGE:
            edit_lang_action = QAction("Change language for this file\u2026", self)
            edit_lang_action.triggered.connect(lambda: self._edit_language_for_row(row))
            menu.addAction(edit_lang_action)

        language_action = QAction("Change language for selected\u2026", self)
        language_action.triggered.connect(self._on_change_language_selected)
        menu.addAction(language_action)

        group_action = QAction("Change group for selected\u2026", self)
        group_action.triggered.connect(self._on_change_group_selected)
        menu.addAction(group_action)

        scanlator_action = QAction("Set individual scanlator for selected\u2026", self)
        scanlator_action.triggered.connect(self._on_set_scanlator_selected)
        menu.addAction(scanlator_action)

        del_action = QAction("Exclude selected file(s) from upload", self)
        del_action.triggered.connect(self._remove_selected_rows)
        menu.addAction(del_action)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _on_cell_double_clicked(self, row, col):
        if self.preview_only or row < 0 or row >= len(self.files):
            return
        if col == COL_GROUP:
            self._edit_group_for_row(row)
        elif col == COL_LANGUAGE:
            self._edit_language_for_row(row)

    def _edit_group_for_row(self, row):
        if row < 0 or row >= len(self.files):
            return
        f = self.files[row]
        seed_groups = f.get("groups")
        seed_group_ids = f.get("group_ids")
        if not seed_groups and not seed_group_ids:
            if f.get("group_id"):
                seed_group_ids = [f["group_id"]]
            elif self.group_label and self.group_label != "-":
                seed_groups = [p.strip() for p in self.group_label.split(",") if p.strip()]
        elif not seed_group_ids and f.get("group_id"):
            seed_group_ids = [f["group_id"]]

        desc = f"{f['filename']}"
        dialog = _GroupPickerDialog(
            self.session, desc,
            current_groups=seed_groups,
            current_group_ids=seed_group_ids,
            parent=self
        )
        if dialog.exec() != QDialog.Accepted:
            return

        f["groups"] = list(dialog.resolved_group_names)
        f["group_ids"] = list(dialog.resolved_group_ids)
        f["group_id"] = dialog.resolved_group_id
        f["scanlator"] = None
        self._populate_table()

    def _edit_language_for_row(self, row):
        if row < 0 or row >= len(self.files):
            return
        f = self.files[row]
        desc = f"{f['filename']}"
        dialog = _LanguagePickerDialog(desc, current_language=f.get("language"), parent=self)
        if dialog.exec() != QDialog.Accepted or dialog.resolved_language is None:
            return
        f["language"] = dialog.resolved_language
        self._populate_table()

    def _on_change_language_selected(self):
        targets = self._selected_files()
        if not targets:
            QMessageBox.information(
                self, "No rows selected",
                "Select one or more rows in the table first (click a row, or drag to select several)."
            )
            return

        current_languages = {f.get("language") for f in targets if f.get("language")}
        current_language = current_languages.pop() if len(current_languages) == 1 else None

        desc = f"{len(targets)} selected row(s)"
        dialog = _LanguagePickerDialog(desc, current_language=current_language, parent=self)
        if dialog.exec() != QDialog.Accepted or dialog.resolved_language is None:
            return

        language = dialog.resolved_language
        for f in targets:
            f["language"] = language
        self._populate_table()
        QMessageBox.information(self, "Done", f"Updated language for {len(targets)} file(s) to \u201c{language}\u201d.")

    def _on_change_group_selected(self):
        targets = self._selected_files()
        if not targets:
            QMessageBox.information(
                self, "No rows selected",
                "Select one or more rows in the table first (click a row, or drag to select several)."
            )
            return

        seed_groups = None
        seed_group_ids = None
        first_groups = tuple(targets[0].get("groups") or [])
        if all(tuple(f.get("groups") or []) == first_groups for f in targets):
            seed_groups = targets[0].get("groups")
            seed_group_ids = targets[0].get("group_ids")
            if not seed_group_ids and targets[0].get("group_id"):
                seed_group_ids = [targets[0].get("group_id")]
            elif not seed_groups and self.group_label and self.group_label != "-":
                seed_groups = [p.strip() for p in self.group_label.split(",") if p.strip()]

        desc = f"{len(targets)} selected row(s)"
        dialog = _GroupPickerDialog(
            self.session, desc,
            current_groups=seed_groups,
            current_group_ids=seed_group_ids,
            parent=self
        )
        if dialog.exec() != QDialog.Accepted:
            return

        names = list(dialog.resolved_group_names)
        ids = list(dialog.resolved_group_ids)
        primary_id = dialog.resolved_group_id
        summary_name = dialog.resolved_group_name or "None (no group credit)"

        for f in targets:
            f["groups"] = list(names)
            f["group_ids"] = list(ids)
            f["group_id"] = primary_id
            f["scanlator"] = None
        self._populate_table()
        QMessageBox.information(self, "Done", f"Updated group for {len(targets)} file(s) to \u201c{summary_name}\u201d.")

    def _on_set_scanlator_selected(self):
        targets = self._selected_files()
        if not targets:
            QMessageBox.information(self, "No rows selected", "Select one or more rows in the table first (click a row, or drag to select several).")
            return

        desc = f"{len(targets)} selected row(s)"
        dialog = _ScanlatorPickerDialog(desc, parent=self)
        if dialog.exec() != QDialog.Accepted or dialog.scanlator_name is None:
            return

        for f in targets:
            f["scanlator"] = dialog.scanlator_name
            f["groups"] = []
            f["group_id"] = None
            f["group_ids"] = []
        self._populate_table()
        QMessageBox.information(self, "Done", f"Assigned {len(targets)} file(s) to scanlator \u201c{dialog.scanlator_name}\u201d.")

    def _open_candidate_picker(self, row):
        f = self.files[row]
        candidates = f.get("candidates") or [("Full title (as detected)", f["title"])]
        dialog = _CandidatePickerDialog(f["filename"], candidates, parent=self, number=f.get("number"))
        if dialog.exec() == QDialog.Accepted and dialog.result_title is not None:
            f["title"] = dialog.result_title
            self._populate_table()
            self._refresh_warnings()

    def _on_global_remove(self):
        dialog = _FindReplaceDialog(self.files, f"all {len(self.files)} title(s)", parent=self)
        if dialog.exec() == QDialog.Accepted and dialog.confirmed_pattern is not None:
            affected = 0
            for f in self.files:
                new_title = parser_mod.apply_removal_pattern(dialog.confirmed_pattern, f["title"])
                if new_title is not None:
                    if new_title != f["title"]:
                        affected += 1
                    f["title"] = new_title
            self._populate_table()
            self._refresh_warnings()
            QMessageBox.information(self, "Done", f"Updated {affected} title(s).")

    def _on_ranged_remove(self):
        targets = self._selected_files()
        if not targets:
            QMessageBox.information(
                self, "No rows selected",
                "Select one or more rows in the table first (click a row, or drag to select several)."
            )
            return
        dialog = _FindReplaceDialog(targets, f"{len(targets)} selected row(s)", parent=self)
        if dialog.exec() == QDialog.Accepted and dialog.confirmed_pattern is not None:
            affected = 0
            for f in targets:
                new_title = parser_mod.apply_removal_pattern(dialog.confirmed_pattern, f["title"])
                if new_title is not None:
                    if new_title != f["title"]:
                        affected += 1
                    f["title"] = new_title
            self._populate_table()
            self._refresh_warnings()
            QMessageBox.information(self, "Done", f"Updated {affected} title(s).")

    def _on_redo_selected(self):
        targets = self._selected_files()
        if not targets:
            QMessageBox.information(
                self, "No rows selected",
                "Select one or more rows in the table first (click a row, or drag to select several)."
            )
            return

        sample = targets[0]
        candidates = sample.get("candidates") or [("Full title (as detected)", sample["title"])]
        dialog = _CandidatePickerDialog(sample["filename"], candidates, parent=self, number=sample.get("number"))
        if dialog.exec() != QDialog.Accepted or dialog.result_title is None:
            return

        for f in targets:
            f_candidates = f.get("candidates") or [("Full title (as detected)", f["title"])]
            if dialog.result_kind == "custom":
                f["title"] = dialog.result_title
            elif dialog.result_kind == "custom_pattern":
                f["title"] = parser_mod.apply_custom_number_pattern(dialog.result_pattern_text, f.get("number"))
            elif dialog.result_kind == "regex_remove":
                f["title"] = parser_mod.apply_removal_pattern(dialog.result_pattern, f_candidates[0][1]) or f["title"]
            elif dialog.result_kind == "strip_zeros":
                f["title"] = parser_mod.strip_leading_zeros_in_title(f_candidates[0][1])
            else:
                idx = min(dialog.result_candidate_index, len(f_candidates) - 1)
                f["title"] = f_candidates[idx][1]

        self._populate_table()
        self._refresh_warnings()
        QMessageBox.information(self, "Done", f"Updated {len(targets)} title(s).")

    def collect_and_validate_files(self, series_prefix: str = ""):
        header = self.table.horizontalHeader()
        order = [header.logicalIndex(visual) for visual in range(self.table.columnCount())]

        cfg = config_mod.load_config()
        cfg["review_table_column_order"] = order
        cfg.pop("review_table_state", None)  # drop any legacy full-header blob from older saves
        config_mod.save_config(cfg)

        dups = parser_mod.find_duplicate_numbers(self.files)
        if dups:
            term = "number" if self.upload_type == "chapter" else "volume number"
            msg = QMessageBox(self)
            msg.setWindowTitle(f"{series_prefix}Duplicate numbers")
            msg.setText(f"{series_prefix}There are still duplicate {term}s. Upload anyway?\n\nDuplicated: {', '.join(parser_mod.fmt_num(n) for n in sorted(dups))}")
            yes_btn = msg.addButton(QMessageBox.Yes)
            msg.addButton(QMessageBox.No)
            msg.setDefaultButton(QMessageBox.No)
            msg.exec()
            if msg.clickedButton() != yes_btn:
                return None

        # shown on the way to the upload, unless the pages were picked with the button already
        if self.stitch_spreads is True and self.stitch_preview_check.isChecked() and self.files and not self._pick_stitches(
                series_prefix.strip(" []")):
            return None
        return self.files

    def _on_proceed(self):
        validated = self.collect_and_validate_files()
        if validated is not None:
            self.review_finished.emit(validated)

    def stop_background_work(self):
        pass  # no background threads on this screen