import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QGroupBox

import main
from mangadot_app import config as config_mod
from mangadot_app.gui import theme
from mangadot_app.gui.picker_screen import PickerScreen
from mangadot_app.gui.title_review_screen import TitleReviewScreen
from mangadot_app.gui.upload_progress_screen import UploadProgressScreen


def _mock_settings():
    return type(
        "S",
        (),
        {
            "opt_mode": "disabled",
            "proxy_url": None,
            "proxy_no_verify": False,
            "debug_enabled": False,
        },
    )()


def _sample_files():
    return [
        {
            "filepath": r"C:\comics\ch01.cbz",
            "filename": "ch01.cbz",
            "number": 1.0,
            "title": "Chapter One",
            "size": 1024,
            "groups": ["Alpha"],
            "group_ids": [10],
            "group_id": 10,
            "language": "en",
            "candidates": [("Full", "Chapter One")],
            "shape_key": "k1",
        }
    ]


class ResponsiveLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        for fname in ("segoeui.ttf", "segoeuib.ttf", "seguisb.ttf"):
            fp = os.path.join(r"C:\Windows\Fonts", fname)
            if os.path.isfile(fp):
                QFontDatabase.addApplicationFont(fp)
        cls.app.setFont(theme.base_font())
        cls.app.setStyleSheet(theme.stylesheet())

    def setUp(self):
        folder = tempfile.TemporaryDirectory()          # the window saves its size
        self.addCleanup(folder.cleanup)
        for name, value in (("CACHE_DIR", Path(folder.name)), ("CONFIG_PATH", Path(folder.name) / "config.json")):
            patcher = patch.object(config_mod, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_title_review_fits_narrow_main_window_without_clipping(self):
        mw = main.MainWindow(_mock_settings())
        tr = TitleReviewScreen(_sample_files(), group_label="Alpha", preview_only=False)
        mw._show(tr)
        mw.resize(760, 500)
        mw.show()
        self.app.processEvents()
        try:
            self.assertLessEqual(tr.minimumSizeHint().width(), mw.width() - mw.step_strip.width())
            right_edge = tr.redo_group_btn.mapTo(mw, tr.redo_group_btn.rect().bottomRight()).x()
            self.assertLessEqual(right_edge, mw.width())
            proceed_right = tr.proceed_button.mapTo(mw, tr.proceed_button.rect().bottomRight()).x()
            self.assertLessEqual(proceed_right, mw.width())
        finally:
            mw.close()

    def test_upload_progress_fits_narrow_main_window_and_stacks_controls(self):
        mw = main.MainWindow(_mock_settings())
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            up = UploadProgressScreen(_sample_files(), MagicMock(), 1, [10], "chapter", "en", None, 2)
            up._upload_running = False
            up.stop_background_work()
        mw._show(up)
        mw.resize(760, 500)
        mw.show()
        self.app.processEvents()
        try:
            self.assertLessEqual(up.minimumSizeHint().width(), mw.width() - mw.step_strip.width())
            self.assertTrue(up.filter_toggle.parentWidget().parentWidget().is_stacked())
            self.assertGreaterEqual(up.filter_toggle.height(), up.filter_toggle.minimumHeight())
            self.assertGreaterEqual(up.sort_toggle.height(), up.sort_toggle.minimumHeight())
        finally:
            mw.close()

    def test_picker_search_row_stays_compact_on_tall_window(self):
        mw = main.MainWindow(_mock_settings())
        picker = PickerScreen(session=None)
        mw._show(picker)
        mw.resize(1200, 880)
        mw.show()
        self.app.processEvents()
        try:
            search_card = picker.findChild(QGroupBox, "searchCard")
            self.assertIsNotNone(search_card)
            row_item = search_card.layout().itemAt(0)
            split_item = search_card.layout().itemAt(1)
            self.assertEqual(row_item.geometry().height(), picker.search_input.height())
            self.assertLessEqual(row_item.geometry().height(), 44)
            self.assertGreater(split_item.geometry().height(), 250)
        finally:
            picker.stop_background_work()
            mw.close()


if __name__ == "__main__":
    unittest.main()
