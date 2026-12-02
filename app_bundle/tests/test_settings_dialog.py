"""Unit tests for StartupSettingsDialog dry-run and confirm behavior."""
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
from mangadot_app import tokens
from mangadot_app.gui.settings_dialog import StartupSettingsDialog


class StartupSettingsDialogTest(unittest.TestCase):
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

    def test_open_upload_history_from_settings_uses_active_token_and_proxy(self):
        tokens.add_token("Primary", "mdot_settings_hist_9999", verify=False)
        toks = tokens.list_tokens()
        data = tokens.load_tokens()
        data["tokens"][toks[0]["id"]]["username"] = "elsu"
        data["tokens"][toks[0]["id"]]["status"] = "valid"
        tokens.save_tokens(data)

        dlg = StartupSettingsDialog(stay_open_on_accept=True)
        self.addCleanup(dlg.close)
        dlg.proxy_input.setText("http://127.0.0.1:8888")

        captured = {}

        class _FakeHistoryDialog:
            def __init__(self, parent=None, session=None, username=None):
                captured["session"] = session
                captured["username"] = username

            def exec(self):
                return QDialog.Accepted

        with patch("mangadot_app.gui.upload_history_dialog.UploadHistoryDialog", _FakeHistoryDialog):
            dlg._on_open_upload_history()

        sess = captured.get("session")
        self.assertIsNotNone(sess)
        self.assertEqual(sess.headers.get("Authorization"), "Bearer mdot_settings_hist_9999")
        self.assertIn("Mozilla/", sess.headers.get("User-Agent", ""))
        self.assertEqual(sess.proxies.get("https"), "http://127.0.0.1:8888")
        self.assertEqual(captured.get("username"), "elsu")


if __name__ == "__main__":
    unittest.main()
