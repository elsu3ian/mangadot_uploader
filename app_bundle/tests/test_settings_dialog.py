"""Unit tests for StartupSettingsDialog dry-run and confirm behavior."""
import os
import sys
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QDialog
from mangadot_app.gui.settings_dialog import StartupSettingsDialog


class StartupSettingsDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dry_run_emits_settings_confirmed_when_stay_open_on_accept(self):
        dlg = StartupSettingsDialog(stay_open_on_accept=True)
        confirmed = []
        finished = []
        dlg.settings_confirmed.connect(lambda: confirmed.append(True))
        dlg.finished.connect(finished.append)

        dlg.dry_run_button.click()

        self.assertEqual(dlg.launch_mode, "dry_run")
        self.assertEqual(dlg.opt_mode, "disabled")
        self.assertEqual(confirmed, [True])
        self.assertEqual(finished, [])
        dlg.close()

    def test_dry_run_accepts_modal_dialog_when_not_stay_open(self):
        dlg = StartupSettingsDialog(stay_open_on_accept=False)
        confirmed = []
        finished = []
        dlg.settings_confirmed.connect(lambda: confirmed.append(True))
        dlg.finished.connect(finished.append)

        dlg.dry_run_button.click()

        self.assertEqual(dlg.launch_mode, "dry_run")
        self.assertEqual(confirmed, [])
        self.assertEqual(finished, [QDialog.Accepted])
        dlg.close()


if __name__ == "__main__":
    unittest.main()
