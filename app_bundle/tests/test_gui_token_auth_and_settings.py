"""Offline GUI tests for Upload Token LoginScreen, 3-tab StartupSettingsDialog,
MainWindow geometry/skip-profile, and mid-upload recovery.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP_BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_BUNDLE))

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QDialog

import main
from mangadot_app import config as config_mod
from mangadot_app import tokens
from mangadot_app.gui.login_screen import LoginScreen
from mangadot_app.gui.settings_dialog import StartupSettingsDialog
from mangadot_app.gui.upload_progress_screen import UploadProgressScreen


class GuiTokenAuthAndSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for attr, val in {
            "CACHE_DIR": Path(self._tmp.name),
            "CONFIG_PATH": Path(self._tmp.name) / ".mangadot_uploader.json",
            "DB_PATH": Path(self._tmp.name) / "upload_history_db.json",
            "PAUSED_UPLOAD_PATH": Path(self._tmp.name) / "paused_upload.json",
        }.items():
            p = patch.object(config_mod, attr, val)
            p.start()
            self.addCleanup(p.stop)

    def test_login_screen_never_auto_scans_browsers_when_no_token(self):
        with patch("mangadot_app.auth.try_all_browsers") as mock_scan, \
             patch("mangadot_app.gui.web_login_dialog.try_silent_web_refresh") as mock_silent, \
             patch("mangadot_app.gui.web_login_dialog.WebLoginDialog") as mock_web_dlg:
            ls = LoginScreen()
            try:
                self.app.processEvents()
                mock_scan.assert_not_called()
                mock_silent.assert_not_called()
                mock_web_dlg.assert_not_called()
                self.assertTrue(ls.add_token_box.isVisibleTo(ls))
                self.assertTrue(ls.fallback_box.isVisibleTo(ls))
            finally:
                ls.stop_background_work()
                ls.close()

    def test_login_screen_verifies_active_token_and_masks_secret(self):
        secret = "mdot_loginverify_secret_4321"
        tokens.add_token("PrimarySite", secret, verify=False)
        with patch("mangadot_app.auth.try_all_browsers") as mock_scan, \
             patch("mangadot_app.auth.validate_token", return_value=("tokuser", 55, "ok", 200)):
            ls = LoginScreen()
            emitted = []
            ls.login_succeeded.connect(lambda u, uid, s: emitted.append((u, uid, s)))
            try:
                # Drive completion synchronously
                entry = tokens.verify_token()
                ls._on_token_auth_finished(entry, "")
                self.app.processEvents()

                mock_scan.assert_not_called()
                self.assertEqual(len(emitted), 1)
                self.assertEqual(emitted[0][0], "tokuser")
                self.assertEqual(emitted[0][1], 55)
                self.assertEqual(emitted[0][2].headers.get("Authorization"), f"Bearer {secret}")
                self.assertNotIn(secret, ls.status_label.text())
                self.assertNotIn(secret, ls._auth_label)
                self.assertIn("mdot_logi...4321", ls._auth_label)
            finally:
                ls.stop_background_work()
                ls.close()

    def test_settings_dialog_has_3_tabs_skip_profile_and_window_reset(self):
        dlg = StartupSettingsDialog(stay_open_on_accept=True)
        try:
            self.assertEqual(dlg.tabs.count(), 3)
            self.assertIn("Account", dlg.tabs.tabText(0))
            self.assertIn("Network", dlg.tabs.tabText(1))
            self.assertIn("CBZ Optimizer", dlg.tabs.tabText(2))

            # Skip profile toggle persists on accept
            dlg.skip_profile_checkbox.setChecked(True)
            dlg._finish_accept("", (True, None))
            self.assertTrue(config_mod.get_skip_profile_screen())

            # Window size reset clears saved geometry and emits signal
            config_mod.save_window_geometry(1100, 700, maximized=True)
            reset_calls = []
            dlg.window_size_reset_requested.connect(lambda: reset_calls.append(True))
            dlg.reset_window_button.click()
            self.assertEqual(reset_calls, [True])
            self.assertIsNone(config_mod.get_window_geometry())
        finally:
            dlg.close()

    def test_main_window_geometry_memory_clamping_reset_and_skip_profile(self):
        config_mod.save_window_geometry(99999, 99999, maximized=False)
        settings = type(
            "S", (),
            {
                "launch_mode": "normal",
                "opt_mode": "disabled",
                "proxy_url": None,
                "proxy_no_verify": False,
                "debug_enabled": False,
                "skip_profile_screen": True,
            },
        )()
        with patch.object(LoginScreen, "_start_initial_auth", lambda self: None):
            mw = main.MainWindow(settings)
        try:
            screen = self.app.primaryScreen()
            avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
            self.assertLessEqual(mw.width(), avail.width())
            self.assertLessEqual(mw.height(), avail.height())

            # Reset window size clears saved geometry and calls _fit_to_screen
            mw.reset_window_size()
            self.assertIsNone(config_mod.get_window_geometry())

            # Skip profile screen advances straight to PickerScreen
            mw.login_screen._auth_mode = "token"
            mw.login_screen._auth_label = "Token: Main (mdot_abcd...wxyz)"
            mw.login_screen._winner = {"username": "alice", "user_id": 12, "auth_mode": "token"}
            with patch("main.config_mod.load_paused_upload", return_value=None), \
                 patch("main.PickerScreen") as mock_picker_cls:
                from PySide6.QtWidgets import QWidget
                stub_picker = QWidget()
                stub_picker.picker_finished = MagicMock()
                mock_picker_cls.return_value = stub_picker

                mw._on_login_succeeded("alice", 12, mw.login_screen.session)
                mock_picker_cls.assert_called_once()
                self.assertIn("alice", mw.step_strip.account.text())
                self.assertIn("mdot_abcd...wxyz", mw.step_strip.account.text())
        finally:
            mw.close()

    def test_mid_upload_401_marks_token_invalid_preserves_paused_and_syncs_mainwindow(self):
        old_secret = "mdot_old_expired_token_1111"
        new_secret = "mdot_new_valid_token_2222"
        t_old = tokens.add_token("OldTok", old_secret, verify=False)
        t_new = tokens.add_token("NewTok", new_secret, verify=False)
        tokens.set_active_token_id(t_old["id"])

        settings = type(
            "S", (),
            {
                "launch_mode": "dry_run",
                "opt_mode": "disabled",
                "proxy_url": None,
                "proxy_no_verify": False,
                "debug_enabled": False,
                "session": None,
                "username": "",
            },
        )()
        mw = main.MainWindow(settings)
        files = [{
            "filepath": r"C:\comics\ch01.cbz",
            "filename": "ch01.cbz",
            "number": 1.0,
            "title": "Ch 1",
            "size": 2048,
            "groups": ["Alpha"],
            "group_ids": [10],
            "group_id": 10,
            "language": "en",
        }]
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            up = UploadProgressScreen(files, mw.session, 42, [10], "chapter", "en", None, 2, current_user_id=1)
        try:
            up._upload_running = False
            up.stop_background_work()
            up._pause_requested = False
            tokens.apply_token_to_session(up.session, token_id=t_old["id"])
            up._live_hints["ch01.cbz"] = {
                "upload_location": "https://mangadot.net/api/tus/abc",
                "offset": 1024,
                "fully_uploaded": False,
            }
            up.auth_recovered.connect(mw._on_upload_auth_recovered)
            up._on_batch_event("session_expired", {"status_code": 401, "is_cf_challenge": False, "reason": "HTTP 401"})

            class _FakeRecoveryDlg:
                def __init__(self, session, status_code=None, is_cf_challenge=False, parent=None, login_ok=False):
                    tokens.apply_token_to_session(session, token_id=t_new["id"])
                    self.recovered_auth = {
                        "auth_mode": "token",
                        "username": "recovered_user",
                        "user_id": 88,
                        "auth_label": "Token: NewTok (mdot_new_...2222)",
                    }

                def exec(self):
                    return QDialog.Accepted

            with patch("mangadot_app.gui.upload_progress_screen._MidUploadAuthRecoveryDialog", _FakeRecoveryDlg), \
                 patch.object(up, "_start_upload") as mock_start:
                up._finish_upload_after_flush(["ch01.cbz"], True, {"ch01.cbz": "Paused"})

            # Old token marked invalid on 401
            self.assertEqual(tokens.get_token(t_old["id"])["status"], "invalid")

            # Byte-exact paused_upload.json preserved
            saved_paused = config_mod.load_paused_upload()
            self.assertIsNotNone(saved_paused)
            self.assertEqual(saved_paused["files"][0]["offset"], 1024)
            self.assertEqual(saved_paused["files"][0]["upload_location"], "https://mangadot.net/api/tus/abc")

            # MainWindow synced cleanly before resume
            self.assertEqual(mw.username, "recovered_user")
            self.assertEqual(mw.user_id, 88)
            self.assertEqual(mw.session.headers.get("Authorization"), f"Bearer {new_secret}")
            self.assertIn("recovered_user", mw.step_strip.account.text())
            self.assertNotIn(new_secret, mw.step_strip.account.text())
            mock_start.assert_called_once()
        finally:
            up.close()
            mw.close()

    def test_mid_upload_403_cf_marks_cf_challenge_not_invalid(self):
        secret = "mdot_cf_token_secret_3333"
        t = tokens.add_token("CFTok", secret, verify=False)
        tokens.set_active_token_id(t["id"])

        sess = config_mod and tokens and __import__("requests").Session()
        tokens.apply_token_to_session(sess, token_id=t["id"])
        files = [{
            "filepath": r"C:\comics\ch01.cbz",
            "filename": "ch01.cbz",
            "number": 1.0,
            "title": "Ch 1",
            "size": 1024,
            "language": "en",
        }]
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            up = UploadProgressScreen(files, sess, 42, [], "chapter", "en", None, 1)
        try:
            up._upload_running = False
            up.stop_background_work()
            up._pause_requested = False
            up._on_batch_event("session_expired", {"status_code": 403, "is_cf_challenge": True, "reason": "CF"})

            class _CancelDlg:
                def __init__(self, *a, **kw):
                    self.recovered_auth = None
                def exec(self):
                    return QDialog.Rejected

            with patch("mangadot_app.gui.upload_progress_screen._MidUploadAuthRecoveryDialog", _CancelDlg):
                up._finish_upload_after_flush(["ch01.cbz"], True, {})

            self.assertEqual(tokens.get_token(t["id"])["status"], "cf_challenge")
        finally:
            up.close()

    def test_refused_uploads_with_a_working_login_keep_the_token_status(self):
        from PySide6.QtWidgets import QLabel
        from mangadot_app.gui.upload_progress_screen import _MidUploadAuthRecoveryDialog

        secret = "mdot_ok_token_secret_4444"
        t = tokens.add_token("OkTok", secret, verify=False)
        tokens.set_active_token_id(t["id"])

        sess = config_mod and tokens and __import__("requests").Session()
        tokens.apply_token_to_session(sess, token_id=t["id"])
        files = [{
            "filepath": r"C:\comics\ch01.cbz",
            "filename": "ch01.cbz",
            "number": 1.0,
            "title": "Ch 1",
            "size": 1024,
            "language": "en",
        }]
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            up = UploadProgressScreen(files, sess, 42, [], "chapter", "en", None, 1)
        try:
            up._upload_running = False
            up.stop_background_work()
            up._pause_requested = False
            up._on_batch_event("session_expired", {"status_code": 401, "login_ok": True, "reason": "x"})

            shown = {}

            class _CancelDlg:
                def __init__(self, *a, **kw):
                    self.recovered_auth = None
                    shown.update(kw)
                def exec(self):
                    return QDialog.Rejected

            with patch("mangadot_app.gui.upload_progress_screen._MidUploadAuthRecoveryDialog", _CancelDlg):
                up._finish_upload_after_flush(["ch01.cbz"], True, {})

            self.assertEqual(tokens.get_token(t["id"])["status"], t["status"])
            self.assertTrue(shown["login_ok"])
            dlg = _MidUploadAuthRecoveryDialog(sess, status_code=401, login_ok=True)
            text = " ".join(w.text() for w in dlg.findChildren(QLabel))
            dlg.close()
            self.assertIn("login is still valid", text)
            self.assertNotIn("revoked", text)
        finally:
            up.close()


if __name__ == "__main__":
    unittest.main()
