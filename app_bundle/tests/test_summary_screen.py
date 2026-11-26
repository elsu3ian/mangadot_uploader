import os
import sys
import unittest

from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mangadot_app.gui.summary_screen import COL_GROUP, SummaryScreen
from mangadot_app.parser import norm_filepath


class SummaryScreenAttributionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_scanlator_override_shown_in_single_batch_group_upload(self):
        filepath = os.path.join("C:\\comics", "ch01.cbz")
        norm = norm_filepath(filepath)
        file_entry = {
            "filepath": filepath,
            "filename": "ch01.cbz",
            "number": 1,
            "title": "One",
        }

        screen = SummaryScreen(
            manga_id=100,
            upload_type="Chapter",
            username="tester",
            group_label="Main Group",
            all_files=[file_entry],
            failed_set=set(),
            elapsed=1.2,
            per_file_group_map={},
            per_file_scanlator_map={norm: "Custom Scan"},
            is_group_upload=True,
            batch_group_ids=[10],
        )
        try:
            self.assertEqual(
                screen._attribution_display_for(file_entry),
                "Scanlator: Custom Scan",
            )
            self.assertEqual(
                screen.uploaded_table.item(0, COL_GROUP).text(),
                "Scanlator: Custom Scan",
            )
        finally:
            screen.close()

    def test_scanlator_override_from_file_entry_shown_in_mixed_group_upload(self):
        filepath = os.path.join("C:\\comics", "ch02.cbz")
        file_entry = {
            "filepath": filepath,
            "filename": "ch02.cbz",
            "number": 2,
            "title": "Two",
            "scanlator": "Solo Translator",
        }

        screen = SummaryScreen(
            manga_id=100,
            upload_type="Chapter",
            username="tester",
            group_label="Multiple / Auto-Detected",
            all_files=[file_entry],
            failed_set=set(),
            elapsed=1.2,
            per_file_group_map={},
            per_file_scanlator_map={},
            is_group_upload=True,
            batch_group_ids=[],
        )
        try:
            self.assertEqual(
                screen._attribution_display_for(file_entry),
                "Scanlator: Solo Translator",
            )
            self.assertEqual(
                screen.uploaded_table.item(0, COL_GROUP).text(),
                "Scanlator: Solo Translator",
            )
        finally:
            screen.close()

    def test_group_override_batch_and_unresolved_fallbacks(self):
        f_override = {
            "filepath": os.path.join("C:\\comics", "ch03.cbz"),
            "filename": "ch03.cbz",
            "number": 3,
            "title": "Three",
            "groups": ["Alt Group"],
        }
        f_batch = {
            "filepath": os.path.join("C:\\comics", "ch04.cbz"),
            "filename": "ch04.cbz",
            "number": 4,
            "title": "Four",
        }
        f_unresolved = {
            "filepath": os.path.join("C:\\comics", "ch05.cbz"),
            "filename": "ch05.cbz",
            "number": 5,
            "title": "Five",
        }

        screen_batch = SummaryScreen(
            manga_id=100,
            upload_type="Chapter",
            username="tester",
            group_label="Main Group",
            all_files=[f_override, f_batch],
            failed_set=set(),
            elapsed=1.0,
            per_file_group_map={norm_filepath(f_override["filepath"]): [22]},
            per_file_scanlator_map={},
            is_group_upload=True,
            batch_group_ids=[10],
        )
        screen_mixed = SummaryScreen(
            manga_id=100,
            upload_type="Chapter",
            username="tester",
            group_label="Multiple / Auto-Detected",
            all_files=[f_unresolved],
            failed_set=set(),
            elapsed=1.0,
            per_file_group_map={},
            per_file_scanlator_map={},
            is_group_upload=True,
            batch_group_ids=[],
        )
        try:
            self.assertEqual(screen_batch._attribution_display_for(f_override), "Alt Group")
            self.assertEqual(screen_batch._attribution_display_for(f_batch), "Main Group")
            self.assertEqual(screen_mixed._attribution_display_for(f_unresolved), "No group (unresolved)")
        finally:
            screen_batch.close()
            screen_mixed.close()


if __name__ == "__main__":
    unittest.main()
