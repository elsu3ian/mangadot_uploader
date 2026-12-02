"""Offline tests for QtWebEngine login, settings auto-refresh toggle, and mid-upload prompt."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
APP_BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_BUNDLE))

import requests
from PySide6.QtWidgets import QApplication, QDialog

from mangadot_app import config as config_mod
from mangadot_app import tokens
from mangadot_app.gui import web_login_dialog
from mangadot_app.gui.login_screen import LoginScreen
from mangadot_app.gui.settings_dialog import StartupSettingsDialog
from mangadot_app.gui.upload_progress_screen import (
    UploadProgressScreen,
    _MidUploadAuthRecoveryDialog,
)


def _sample_files():
    return [{
        "filepath": r"C:\comics\ch01.cbz",
        "filename": "ch01.cbz",
        "number": 1.0,
        "title": "Ch 1",
        "size": 2048,
        "language": "en",
    }]


class WebLoginAndAutoRefreshTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        cache_dir = Path(self._tmp.name) / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        for attr, val in {
            "CACHE_DIR": cache_dir,
            "CONFIG_PATH": cache_dir / ".mangadot_uploader.json",
            "DB_PATH": cache_dir / "upload_history_db.json",
            "PAUSED_UPLOAD_PATH": cache_dir / "paused_upload.json",
        }.items():
            p = patch.object(config_mod, attr, val)
            p.start()
            self.addCleanup(p.stop)
        web_login_dialog._COOKIE_MAP.clear()

    def test_settings_auto_refresh_toggle_persists_and_survives_theme_update(self):
        self.assertFalse(config_mod.get_auto_refresh_web_session())
        self.assertFalse(config_mod.get_auto_refresh_web_prompted())

        dlg = StartupSettingsDialog(stay_open_on_accept=True)
        try:
            self.assertFalse(dlg.auto_refresh_web_checkbox.isChecked())
            dlg.auto_refresh_web_checkbox.setChecked(True)
            dlg.apply_theme_colors()
            dlg._finish_accept("", (True, None))
            self.assertTrue(config_mod.get_auto_refresh_web_session())
        finally:
            dlg.close()

        dlg2 = StartupSettingsDialog(stay_open_on_accept=True)
        try:
            self.assertTrue(dlg2.auto_refresh_web_checkbox.isChecked())
        finally:
            dlg2.close()

    def test_cookie_application_clears_bearer_and_filters_domains(self):
        self.assertTrue(web_login_dialog._is_mangadot_domain("mangadot.net"))
        self.assertTrue(web_login_dialog._is_mangadot_domain(".mangadot.net"))
        self.assertFalse(web_login_dialog._is_mangadot_domain("evil.example"))

        sess = requests.Session()
        sess.headers["Authorization"] = "Bearer mdot_old_1234"
        cookies = [
            {"name": "__Secure-mangadot_session", "value": "sess_abc", "domain": ".mangadot.net", "path": "/"},
            {"name": "cf_clearance", "value": "cf_xyz", "domain": ".mangadot.net", "path": "/"},
        ]
        web_login_dialog.apply_cookies_to_session(sess, cookie_list=cookies, user_agent="TestUA/1.0")
        self.assertNotIn("Authorization", sess.headers)
        self.assertEqual(sess.headers.get("User-Agent"), "TestUA/1.0")
        self.assertEqual(sess.cookies.get("__Secure-mangadot_session"), "sess_abc")
        self.assertEqual(sess.cookies.get("cf_clearance"), "cf_xyz")

    def test_has_saved_web_session_checks_temp_profile_dir(self):
        self.assertFalse(web_login_dialog.has_saved_web_session())
        pdir = config_mod.web_profile_dir()
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "Cookies").write_bytes(b"sqlite")
        self.assertTrue(web_login_dialog.has_saved_web_session())

    def test_authenticate_with_webengine_prefers_silent_when_saved_then_falls_back(self):
        sess = requests.Session()
        with patch.object(web_login_dialog, "is_webengine_available", return_value=True), \
             patch.object(web_login_dialog, "has_saved_web_session", return_value=True), \
             patch.object(web_login_dialog, "try_silent_web_refresh", return_value=(
                 {"username": "silent_user", "user_id": 7, "browser": "In-App Browser", "auth_mode": "browser"},
                 "ok",
             )) as mock_silent, \
             patch.object(web_login_dialog, "WebLoginDialog") as mock_dlg:
            winner, status = web_login_dialog.authenticate_with_webengine(sess, allow_silent=True)

        mock_silent.assert_called_once()
        mock_dlg.assert_not_called()
        self.assertEqual(status, "ok")
        self.assertEqual(winner["username"], "silent_user")

        # Silent fails -> interactive WebLoginDialog opens
        fake_dlg = MagicMock()
        fake_dlg.exec.return_value = QDialog.Accepted
        fake_dlg.winner = {"username": "interactive_user", "user_id": 9, "browser": "In-App Browser", "auth_mode": "browser"}
        with patch.object(web_login_dialog, "is_webengine_available", return_value=True), \
             patch.object(web_login_dialog, "has_saved_web_session", return_value=True), \
             patch.object(web_login_dialog, "try_silent_web_refresh", return_value=(None, "expired")), \
             patch.object(web_login_dialog, "WebLoginDialog", return_value=fake_dlg) as mock_dlg:
            winner2, status2 = web_login_dialog.authenticate_with_webengine(sess, allow_silent=True)

        mock_dlg.assert_called_once()
        self.assertEqual(status2, "ok")
        self.assertEqual(winner2["username"], "interactive_user")

    def test_login_screen_button_triggers_in_app_browser_login(self):
        ls = LoginScreen()
        emitted = []
        ls.login_succeeded.connect(lambda u, uid, s: emitted.append((u, uid, s)))
        try:
            with patch(
                "mangadot_app.gui.web_login_dialog.authenticate_with_webengine",
                return_value=(
                    {"username": "web_user", "user_id": 42, "browser": "In-App Browser", "auth_mode": "browser"},
                    "ok",
                ),
            ) as mock_auth:
                ls.browser_login_button.click()
                self.app.processEvents()

            mock_auth.assert_called_once()
            self.assertEqual(ls._auth_mode, "browser")
            self.assertEqual(ls._auth_label, "In-App Browser")
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0][0], "web_user")
            self.assertEqual(emitted[0][1], 42)
        finally:
            ls.stop_background_work()
            ls.close()

    def test_mid_upload_first_expiry_prompts_yes_enables_setting_and_auto_refreshes(self):
        sess = requests.Session()
        sess.cookies.set("__Secure-mangadot_session", "stale", domain=".mangadot.net")
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            up = UploadProgressScreen(_sample_files(), sess, 42, [], "chapter", "en", None, 1, current_user_id=1)
        try:
            up._upload_running = False
            up.stop_background_work()
            up._pause_requested = False
            up._on_batch_event("session_expired", {"status_code": 403, "is_cf_challenge": True, "reason": "CF"})

            # Simulate user clicking Yes on the QMessageBox prompt
            class _FakeMsgBox:
                Question = 1
                Yes = 16384
                No = 65536
                def __init__(self, *a, **kw):
                    self._yes = object()
                    self._no = object()
                def setIcon(self, *_a): pass
                def setWindowTitle(self, *_a): pass
                def setText(self, *_a): pass
                def addButton(self, role):
                    return self._yes if role == self.Yes else self._no
                def setDefaultButton(self, *_a): pass
                def exec(self): return 0
                def clickedButton(self): return self._yes

            recovered_calls = []
            up.auth_recovered.connect(lambda *args: recovered_calls.append(args))

            with patch("mangadot_app.gui.upload_progress_screen.QMessageBox", _FakeMsgBox), \
                 patch("mangadot_app.gui.web_login_dialog.is_webengine_available", return_value=True), \
                 patch(
                     "mangadot_app.gui.web_login_dialog.try_silent_web_refresh",
                     return_value=(
                         {"username": "refreshed_user", "user_id": 77, "browser": "In-App Browser", "auth_mode": "browser"},
                         "ok",
                     ),
                 ) as mock_silent, \
                 patch("mangadot_app.gui.upload_progress_screen._MidUploadAuthRecoveryDialog") as mock_dlg, \
                 patch.object(up, "_start_upload") as mock_resume:
                up._finish_upload_after_flush(["ch01.cbz"], True, {})

            self.assertTrue(config_mod.get_auto_refresh_web_prompted())
            self.assertTrue(config_mod.get_auto_refresh_web_session())
            mock_silent.assert_called_once()
            mock_dlg.assert_not_called()
            mock_resume.assert_called_once()
            self.assertEqual(up.current_user_id, 77)
            self.assertEqual(recovered_calls[0][1], "refreshed_user")
        finally:
            up.close()

    def test_mid_upload_first_expiry_no_only_prompts_once_then_uses_recovery_dialog(self):
        sess = requests.Session()
        sess.cookies.set("__Secure-mangadot_session", "stale", domain=".mangadot.net")
        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            up = UploadProgressScreen(_sample_files(), sess, 42, [], "chapter", "en", None, 1, current_user_id=1)
        try:
            up._upload_running = False
            up.stop_background_work()
            up._pause_requested = False

            prompt_count = []

            class _NoMsgBox:
                Question = 1
                Yes = 16384
                No = 65536
                def __init__(self, *a, **kw):
                    prompt_count.append(1)
                    self._no = object()
                    self._yes = object()
                def setIcon(self, *_a): pass
                def setWindowTitle(self, *_a): pass
                def setText(self, *_a): pass
                def addButton(self, role):
                    return self._yes if role == self.Yes else self._no
                def setDefaultButton(self, *_a): pass
                def exec(self): return 0
                def clickedButton(self): return self._no

            class _CancelRecoveryDlg:
                def __init__(self, *a, **kw):
                    self.recovered_auth = None
                def exec(self):
                    return QDialog.Rejected

            # First expiry prompts once and respects No
            up._on_batch_event("session_expired", {"status_code": 401, "is_cf_challenge": False, "reason": "401"})
            with patch("mangadot_app.gui.upload_progress_screen.QMessageBox", _NoMsgBox), \
                 patch("mangadot_app.gui.web_login_dialog.is_webengine_available", return_value=True), \
                 patch("mangadot_app.gui.web_login_dialog.try_silent_web_refresh") as mock_silent, \
                 patch("mangadot_app.gui.upload_progress_screen._MidUploadAuthRecoveryDialog", _CancelRecoveryDlg):
                up._finish_upload_after_flush(["ch01.cbz"], True, {})

            self.assertEqual(len(prompt_count), 1)
            self.assertTrue(config_mod.get_auto_refresh_web_prompted())
            self.assertFalse(config_mod.get_auto_refresh_web_session())
            mock_silent.assert_not_called()

            # Second expiry does NOT nag again
            up._on_batch_event("session_expired", {"status_code": 401, "is_cf_challenge": False, "reason": "401"})
            with patch("mangadot_app.gui.upload_progress_screen.QMessageBox", _NoMsgBox), \
                 patch("mangadot_app.gui.web_login_dialog.is_webengine_available", return_value=True), \
                 patch("mangadot_app.gui.upload_progress_screen._MidUploadAuthRecoveryDialog", _CancelRecoveryDlg):
                up._finish_upload_after_flush(["ch01.cbz"], True, {})

            self.assertEqual(len(prompt_count), 1)
        finally:
            up.close()

    def test_mid_upload_bearer_token_never_prompts_for_web_auto_refresh(self):
        t = tokens.add_token("Tok", "mdot_tok_secret_9999", verify=False)
        tokens.set_active_token_id(t["id"])
        sess = requests.Session()
        tokens.apply_token_to_session(sess, token_id=t["id"])

        with patch("mangadot_app.gui.upload_progress_screen._UploadWorker.run", lambda self: None):
            up = UploadProgressScreen(_sample_files(), sess, 42, [], "chapter", "en", None, 1, current_user_id=1)
        try:
            up._upload_running = False
            up.stop_background_work()
            up._pause_requested = False
            up._on_batch_event("session_expired", {"status_code": 401, "is_cf_challenge": False, "reason": "401"})

            class _CancelDlg:
                def __init__(self, *a, **kw):
                    self.recovered_auth = None
                def exec(self):
                    return QDialog.Rejected

            with patch("mangadot_app.gui.upload_progress_screen.QMessageBox") as mock_msg, \
                 patch("mangadot_app.gui.web_login_dialog.try_silent_web_refresh") as mock_silent, \
                 patch("mangadot_app.gui.upload_progress_screen._MidUploadAuthRecoveryDialog", _CancelDlg):
                up._finish_upload_after_flush(["ch01.cbz"], True, {})

            mock_msg.assert_not_called()
            mock_silent.assert_not_called()
        finally:
            up.close()

    def test_mid_upload_recovery_dialog_browser_button_uses_webengine(self):
        sess = requests.Session()
        dlg = _MidUploadAuthRecoveryDialog(sess, status_code=403, is_cf_challenge=True)
        try:
            with patch(
                "mangadot_app.gui.web_login_dialog.authenticate_with_webengine",
                return_value=(
                    {"username": "rec_web", "user_id": 55, "browser": "In-App Browser", "auth_mode": "browser"},
                    "ok",
                ),
            ):
                dlg.browser_button.click()
            self.assertEqual(dlg.result(), QDialog.Accepted)
            self.assertEqual(dlg.recovered_auth["username"], "rec_web")
            self.assertEqual(dlg.recovered_auth["auth_mode"], "browser")
        finally:
            dlg.close()


if __name__ == "__main__":
    unittest.main()
