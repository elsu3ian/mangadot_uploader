"""Unit tests for what Done and closing do in the Settings window."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QDialog
from mangadot_app import config as config_mod
from mangadot_app.gui.settings_dialog import SettingsDialog


class SettingsDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp_dir = Path(self._tmp.name)
        for attr, val in {
            "CACHE_DIR": tmp_dir,
            "CONFIG_PATH": tmp_dir / ".mangadot_uploader.json",
            "DB_PATH": tmp_dir / "upload_history_db.json",
            "PAUSED_UPLOAD_PATH": tmp_dir / "paused_upload.json",
        }.items():
            p = patch.object(config_mod, attr, val)
            p.start()
            self.addCleanup(p.stop)

    def dialog(self):
        dialog = SettingsDialog()
        self.addCleanup(dialog.close)
        self.confirmed = []
        dialog.settings_confirmed.connect(lambda: self.confirmed.append(True))
        return dialog

    def test_done_checks_the_proxy_and_then_uses_it(self):
        dialog = self.dialog()
        dialog.proxy_input.setText("http://127.0.0.1:8888")
        dialog.no_verify_checkbox.setChecked(True)
        with patch("mangadot_app.gui.settings_dialog.workers.run_callable",
                   lambda fn, *a, on_finished, **k: (on_finished((True, None)), (None, None))[1]):
            dialog.done_button.click()
        self.assertEqual((dialog.proxy_url, dialog.proxy_no_verify), ("http://127.0.0.1:8888", True))
        self.assertEqual(self.confirmed, [True])
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_closing_without_done_keeps_the_connection(self):
        dialog = self.dialog()
        dialog.show()
        dialog.proxy_input.setText("http://127.0.0.1:8888")
        dialog.debug_checkbox.setChecked(True)
        dialog.close()
        self.assertEqual((dialog.proxy_url, dialog.debug_enabled, self.confirmed), (None, False, []))
        self.assertEqual((dialog.proxy_input.text(), dialog.debug_checkbox.isChecked()), ("", False))

    def test_switches_are_saved_at_once(self):
        dialog = self.dialog()
        dialog.auto_refresh_web_checkbox.setChecked(True)
        dialog.mangadot_compression_cb.setChecked(False)
        self.assertTrue(config_mod.get_auto_refresh_web_session())
        self.assertFalse(config_mod.get_mangadot_compression())


if __name__ == "__main__":
    unittest.main()
