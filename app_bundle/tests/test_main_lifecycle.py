"""Unit tests for opening and closing the uploader windows and Settings."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication
from mangadot_app import config as config_mod
from mangadot_app.gui.settings_dialog import SettingsDialog
import main


class MainLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        folder = Path(folder.name)
        for name, value in (("CACHE_DIR", folder), ("CONFIG_PATH", folder / "config.json"),
                            ("DB_PATH", folder / "history.json"), ("PAUSED_UPLOAD_PATH", folder / "paused.json")):
            self.patch(config_mod, name, value)
        self.quit = self.patch(self.app, "quit", MagicMock())
        self.patch(self.app, "_compressor_window", None, create=True)
        self.notifier = MagicMock()
        self.settings = SettingsDialog()
        self.addCleanup(self.settings.deleteLater)
        self.open_window = main._wire_app_lifecycle(self.app, self.settings, notifier=self.notifier)
        self.addCleanup(lambda: [w.close() for w in list(self.app._open_windows)])

    def patch(self, *args, **kwargs):
        patcher = patch.object(*args, **kwargs)
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def test_closing_the_last_window_closes_settings_and_quits(self):
        first, second = self.open_window(), self.open_window()
        first._open_settings("network")
        self.assertTrue(self.settings.isVisible())
        first.close()
        self.assertTrue(self.settings.isVisible())
        self.quit.assert_not_called()
        second.close()
        self.assertFalse(self.settings.isVisible())
        self.quit.assert_called_once()

    def test_an_open_compressor_keeps_the_app(self):
        self.app._compressor_window = MagicMock()
        self.open_window().close()
        self.quit.assert_not_called()

    def test_a_new_window_starts_what_was_asked_for(self):
        window = self.open_window()
        window.new_window_requested.emit("preview", [])
        self.assertEqual(len(self.app._open_windows), 2)
        self.assertTrue(self.app._open_windows[1]._is_dry_run)

    def test_about_to_quit_stops_notifier(self):
        self.app.aboutToQuit.emit()
        self.notifier.stop.assert_called()


if __name__ == "__main__":
    unittest.main()
