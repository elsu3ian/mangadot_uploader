import os
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication

from mangadot_app.gui.upload_progress_screen import UploadProgressScreen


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
        }
    ]


class UploadProgressLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_back_button_re_enabled_after_pause_and_emits_back_cleanly(self):
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            screen = UploadProgressScreen(_sample_files(), MagicMock(), 1, [10], "chapter", "en", None, 2)
        try:
            screen._upload_running = False
            screen.stop_background_work()
            screen._pause_requested = True
            screen.back_button.setEnabled(False)
            screen.cancel_button.setEnabled(False)

            screen._handle_paused([])
            self.assertTrue(screen.back_button.isEnabled())

            emitted = []
            screen.back_requested.connect(lambda: emitted.append(True))
            with patch("mangadot_app.gui.upload_progress_screen.QMessageBox") as mock_msg:
                screen._on_back_clicked()
                mock_msg.assert_not_called()
            self.assertEqual(emitted, [True])
        finally:
            screen.close()


if __name__ == "__main__":
    unittest.main()
