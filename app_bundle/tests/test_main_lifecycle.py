"""Unit tests for MainWindow and StartupSettingsDialog lifecycle wiring."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication
from mangadot_app.gui.settings_dialog import StartupSettingsDialog
import main


class MainLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_closing_last_main_window_closes_minimized_settings_and_quits(self):
        settings = StartupSettingsDialog(stay_open_on_accept=True)
        settings.launch_mode = "dry_run"
        notifier = MagicMock()

        main._wire_app_lifecycle(self.app, settings, notifier=notifier)
        settings.show()

        with patch.object(self.app, "quit") as mock_quit:
            settings.dry_run_button.click()
            self.assertEqual(len(self.app._open_windows), 1)
            win = self.app._open_windows[0]

            # Simulate settings having auto-minimized after focus
            settings.showMinimized()
            win.close()

            self.assertEqual(len(self.app._open_windows), 0)
            self.assertFalse(settings.isVisible())
            mock_quit.assert_called_once()

    def test_closing_one_of_two_windows_keeps_settings_open(self):
        settings = StartupSettingsDialog(stay_open_on_accept=True)
        notifier = MagicMock()

        main._wire_app_lifecycle(self.app, settings, notifier=notifier)
        settings.show()

        with patch.object(self.app, "quit") as mock_quit:
            settings.dry_run_button.click()
            settings.dry_run_button.click()
            self.assertEqual(len(self.app._open_windows), 2)
            w1, w2 = self.app._open_windows

            settings.showMinimized()
            w1.close()
            self.assertEqual(len(self.app._open_windows), 1)
            self.assertTrue(settings.isVisible())
            mock_quit.assert_not_called()

            w2.close()
            self.assertEqual(len(self.app._open_windows), 0)
            self.assertFalse(settings.isVisible())
            mock_quit.assert_called_once()

    def test_about_to_quit_stops_notifier(self):
        settings = StartupSettingsDialog(stay_open_on_accept=True)
        notifier = MagicMock()
        main._wire_app_lifecycle(self.app, settings, notifier=notifier)
        self.app.aboutToQuit.emit()
        notifier.stop.assert_called()
        settings.close()


if __name__ == "__main__":
    unittest.main()
