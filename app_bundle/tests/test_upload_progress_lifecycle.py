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

    def test_stop_background_work_stops_and_waits_inline_resume_threads(self):
        import threading
        from PySide6.QtCore import QObject, QThread, Signal

        class _FakeInlineWorker(QObject):
            finished = Signal()

            def __init__(self, stop_event):
                super().__init__()
                self.stop_event = stop_event
                self.paused_called = False
                self.abort_called = False

            def pause(self):
                self.paused_called = True
                self.stop_event.set()

            def abort(self):
                self.abort_called = True
                self.stop_event.set()

            def run(self):
                self.stop_event.wait(2.0)
                self.finished.emit()

        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            screen = UploadProgressScreen(_sample_files(), MagicMock(), 1, [10], "chapter", "en", None, 2)
        try:
            screen._upload_running = False
            screen.stop_background_work()

            stop_event = threading.Event()
            thread = QThread()
            worker = _FakeInlineWorker(stop_event)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.finished.connect(thread.quit)
            screen._inline_resume_threads.add(thread)
            screen._inline_resume_workers[thread] = worker
            thread.start()

            screen.stop_background_work()
            self.assertTrue(worker.paused_called)
            self.assertFalse(thread.isRunning())
        finally:
            screen.close()


if __name__ == "__main__":
    unittest.main()
