"""Choices on the picker, title and review screens are still there the next time."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from mangadot_app import config
from mangadot_app.gui.picker_screen import PickerScreen
from mangadot_app.gui.subset_picker_screen import SubsetPickerScreen
from mangadot_app.gui.title_review_screen import TitleReviewScreen


def _file(number, title):
    return {
        "filepath": f"ch{number}.cbz", "filename": f"ch{number}.cbz", "number": float(number), "title": title,
        "size": 1, "language": "en", "candidates": [("Full", title)], "shape_key": "k",
    }


class SavedChoicesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        p = patch.object(config, "CONFIG_PATH", self.folder / "config.json")
        p.start()
        self.addCleanup(p.stop)

    def state(self, picker):
        return (
            picker.upload_type_combo.currentText(), picker._current_lang_code(), picker.thread_spinner.value(),
            picker.timeout_spinner.value(), picker.skip_verify_cb.isChecked(), picker._current_chapter_naming(),
            picker.naming_group.checkedId(), picker.regex_input.text(), picker.strip_groups_cb.isChecked(),
        )

    def choose(self, picker):
        picker.upload_type_combo.setCurrentText("volume")
        picker.lang_combo.setCurrentIndex(picker.lang_combo.findData("fr"))
        picker.thread_spinner.setValue(9)
        picker.timeout_spinner.setValue(120)
        picker.skip_verify_cb.setChecked(True)
        picker.radio_advanced.click()
        picker.regex_input.setText("a->b")
        picker.regex_input.editingFinished.emit()
        picker.strip_groups_cb.setChecked(True)

    def test_picker_choices_are_saved_without_continue(self):
        picker = PickerScreen()
        self.assertEqual(self.state(picker), ("chapter", "en", 5, 60, False, "extract", 1, "", False))
        self.choose(picker)

        again = PickerScreen()
        self.assertEqual(self.state(again), ("volume", "fr", 9, 120, True, "extract", 2, "a->b", True))
        self.assertFalse(again.timeout_spinner.isEnabled())
        self.assertTrue(again.naming_card.isHidden())
        self.assertFalse(again.advanced_panel.isHidden())

    def test_choices_can_be_taken_back(self):
        picker = PickerScreen()
        self.choose(picker)
        picker.skip_verify_cb.setChecked(False)
        picker.upload_type_combo.setCurrentText("chapter")
        picker.radio_preset.click()
        picker.regex_input.clear()
        picker.regex_input.editingFinished.emit()

        self.assertEqual(self.state(PickerScreen()), ("chapter", "fr", 9, 120, False, "preset", 0, "", True))

    def test_damaged_settings_fall_back(self):
        config.save_config({"upload_type": "x", "verify_timeout": "x", "chapter_naming_mode": "x", "threads": "x"})
        self.assertEqual(self.state(PickerScreen()), ("chapter", "en", 6, 60, False, "extract", 1, "", False))

    def test_guessed_language_does_not_replace_the_chosen_one(self):
        picker = PickerScreen()
        picker.lang_combo.setCurrentIndex(picker.lang_combo.findData("fr"))
        (self.folder / "es").mkdir()
        picker._enter_single_series_mode(str(self.folder / "es"))
        self.assertEqual(picker._current_lang_code(), "es")
        picker.selected_manga_id = 5
        picker._on_continue()

        self.assertEqual(PickerScreen()._current_lang_code(), "fr")

    def test_one_series_of_a_queue_does_not_change_the_defaults(self):
        for name in ("A", "B"):
            (self.folder / name).mkdir()
        picker = PickerScreen()
        picker._enter_multi_series_mode([str(self.folder / "A"), str(self.folder / "B")])
        picker.upload_type_combo.setCurrentText("volume")
        picker.lang_combo.setCurrentIndex(picker.lang_combo.findData("fr"))

        self.assertEqual((picker._series_jobs[0].upload_type, picker._series_jobs[0].language), ("volume", "fr"))
        self.assertEqual(self.state(PickerScreen())[:2], ("chapter", "en"))

    def test_restoring_the_choices_opens_no_window(self):
        config.save_config({"chapter_naming_mode": 2})
        shown = []

        class Spy(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow():
                    shown.append(obj)
                return False

        spy = Spy()
        self.app.installEventFilter(spy)
        try:
            picker = PickerScreen()
        finally:
            self.app.removeEventFilter(spy)
        self.assertNotIn(picker.naming_card, shown)
        self.assertNotIn(picker.advanced_panel, shown)

    def test_stitch_spreads_is_saved(self):
        for choice in (True, False):
            review = TitleReviewScreen([_file(1, "T")])
            review.stitch_spreads_check.setChecked(choice)
            again = TitleReviewScreen([_file(1, "T")])
            self.assertIs(again.stitch_spreads, choice)

    def test_title_for_some_files_shows_in_the_row(self):
        files = [_file(n, "Old") for n in range(1, 5)]
        screen = SubsetPickerScreen(files)
        self.assertEqual(screen.naming_list.count(), 1)

        class Picked:
            result_title, result_kind = "New", "custom"

            def __init__(self, *args, **kwargs):
                pass

            def exec(self):
                return QDialog.Accepted

        with patch("mangadot_app.gui.subset_picker_screen._CandidatePickerDialog", Picked), \
                patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("3-4", True)):
            screen._on_naming_group_picked(screen.naming_list.item(0))

        self.assertEqual([f["title"] for f in files], ["Old", "Old", "New", "New"])
        row = screen.naming_list.itemWidget(screen.naming_list.item(0))
        texts = [label.property("full_text") or label.text() for label in row.findChildren(QLabel)]
        self.assertIn("<b>New</b>", texts)
        self.assertIn("2 of 4 changed, e.g. ch3.cbz", texts)


if __name__ == "__main__":
    unittest.main()
