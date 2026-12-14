"""The cleanup in tests/__init__.py: no test leaves its windows to the next one."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6
from PySide6.QtWidgets import QApplication, QPushButton, QWidget


def _window_that_keeps_itself_alive():
    window = QWidget()
    button = QPushButton(window)
    button.clicked.connect(lambda: window.close())
    return window


class WindowCleanupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_windows_are_deleted_after_the_test_that_made_them(self):
        made = []

        class Inner(unittest.TestCase):
            def runTest(self):
                made.append(_window_that_keeps_itself_alive())
                made[0].close()

        older = _window_that_keeps_itself_alive()
        result = unittest.TestResult()
        Inner().run(result)

        self.assertTrue(result.wasSuccessful())
        self.assertFalse(shiboken6.isValid(made[0]))
        self.assertTrue(shiboken6.isValid(older))


if __name__ == "__main__":
    unittest.main()
