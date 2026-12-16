"""Filename and Title stay readable on the upload screen at every window size."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests
from unittest.mock import patch
from PySide6.QtWidgets import QApplication

from mangadot_app.gui.upload_progress_screen import COL_FILENAME, COL_TITLE, UploadProgressScreen


class UploadTableColumnsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        files = [{"filepath": rf"C:\comics\ch{i}.cbz", "filename": f"ch{i}.cbz", "number": float(i),
                  "title": f"Chapter {i}", "size": 1024, "language": "en"} for i in range(1, 40)]
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda worker: None):
            self.screen = UploadProgressScreen(files, requests.Session(), 42, [], "chapter", "en", None, 1)
        self.addCleanup(self.screen.close)
        self.addCleanup(self.screen.stop_background_work)
        self.screen.show()

    def widths(self, window):
        self.screen.resize(window, 700)
        for _ in range(3):
            self.app.processEvents()
        table = self.screen.table
        return table.columnWidth(COL_FILENAME), table.columnWidth(COL_TITLE)

    def test_title_is_visible_at_every_size(self):
        for window in (640, 800, 900, 980, 1100, 1400, 1900):
            filename, title = self.widths(window)
            self.assertGreaterEqual(filename, 100, window)
            self.assertGreaterEqual(title, 100, window)
            if window >= 980:
                self.assertEqual(self.screen.table.horizontalScrollBar().maximum(), 0, window)
        self.assertEqual(self.widths(1400)[0], 260)

    def test_a_dragged_filename_column_is_kept(self):
        self.widths(1400)
        self.screen.table.horizontalHeader().resizeSection(COL_FILENAME, 320)
        self.assertEqual(self.widths(1401)[0], 320)
        self.assertLess(self.widths(900)[0], 320)
        self.assertEqual(self.widths(1400)[0], 320)


if __name__ == "__main__":
    unittest.main()
