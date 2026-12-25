"""Clear cache removes the chosen parts, and nothing else."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from mangadot_app import config, reminders, storage, tokens, updates
from mangadot_app.gui import theme, update_ui, web_login_dialog
from mangadot_app.gui.clear_cache_dialog import ClearCacheDialog
from mangadot_app.gui.settings_dialog import SettingsDialog

SECRET = "mdot_secret_to_forget_123456"


class ClearCacheTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Settings applies the saved theme to the whole app
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(theme.apply_theme, None, theme.get_theme_id())
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "cache"
        p = patch.object(config, "CACHE_DIR", self.cache)
        p.start()
        self.addCleanup(p.stop)
        for path in (config._effective_state_db_path("config"), config._effective_state_db_path("paused"),
                     config._effective_history_db_path()[0], *config._effective_history_db_path()[1],
                     reminders.default_path(), tokens._token_store_coords()[2], config.web_profile_dir()):
            self.assertTrue(Path(path).is_relative_to(self.root), path)     # never the real data
        self.junk = [self.write(n) for n in (
            "cache/crash.log", "cache/api_requests.log", "cache/api_requests.log.1", "cache/logs/failed_manga_1_x.txt",
            "cache/profile_images/me_avatar_1.img", "cache/profile_images/image_manifest.db",
            "web_profile/Cache/Cache_Data/f_1", "web_profile/Service Worker/CacheStorage/a/b")]
        self.cookies = self.write("web_profile/Cookies")
        self.unknown = self.write("cache/my notes.txt")
        self.legacy = {
            storage.PAUSED: self.write("cache/paused_upload.json"),
            storage.HISTORY: self.write("cache/upload_history_db.json"),
            storage.REMINDERS: self.write("cache/series_reminders.json"),
            storage.SETTINGS: self.write("cache/.mangadot_uploader.json"),
            storage.LOGINS: self.write("cache/upload_tokens.json"),
        }
        config.save_config({"theme": "nord", "threads": 9})
        config.save_paused_upload({"manga_id": "1"}, [{"filename": "a.cbz", "filepath": "a.cbz"}])
        config.save_db({"series": {"1": {"manga_id": 1, "title": "T"}}, "uploaded": {"k": [1, 2]}})
        reminders.save_reminder(reminders.new_reminder("T", "https://example.com/x", now=datetime(2026, 1, 1)))
        tokens.add_token("Main", SECRET, verify=False)

    def write(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
        return path

    def present(self):
        """The parts that still hold something."""
        found = {
            storage.TEMPORARY: any(p.exists() for p in self.junk),
            storage.PAUSED: config.load_paused_upload() is not None,
            storage.HISTORY: bool(config.load_db()["series"]) or bool(config.db_uploaded_numbers("k")),
            storage.REMINDERS: bool(reminders.all_reminders()),
            storage.SETTINGS: config.load_config().get("threads") == 9,
            storage.LOGINS: bool(tokens.load_tokens()["tokens"]) or self.cookies.exists(),
        }
        for part, path in self.legacy.items():
            self.assertEqual(path.exists(), found[part], path.name)
        return {part for part, there in found.items() if there}

    def test_each_part_is_cleared_alone(self):
        left = {part for part, _label, _detail in storage.PARTS}
        self.assertEqual(self.present(), left)
        for part, _label, _detail in storage.PARTS:
            self.assertTrue(storage.clear(part), part)
            left.discard(part)
            self.assertEqual(self.present(), left)
        self.assertTrue(self.unknown.exists())

    def test_everything_can_be_cleared_twice(self):
        for _ in range(2):
            for part, _label, _detail in storage.PARTS:
                self.assertTrue(storage.clear(part), part)
        self.assertEqual(self.present(), set())

    def test_a_removed_token_cannot_be_read_from_the_file(self):
        db = self.cache / "uploader_state.db"
        self.assertEqual(tokens.get_active_token()["token"], SECRET)
        if sys.platform == "win32":             # sealed, so nobody can read it there anyway
            self.assertNotIn(SECRET.encode(), db.read_bytes())
        storage.clear(storage.LOGINS)
        self.assertFalse([p for p in self.cache.glob("uploader_state.db*") if SECRET.encode() in p.read_bytes()])

    def test_an_open_log_is_emptied(self):
        with open(self.cache / "crash.log", "a", encoding="utf-8") as log:
            log.write("old lines")
            log.flush()
            self.assertTrue(storage.clear(storage.TEMPORARY))
            path = self.cache / "crash.log"
            self.assertEqual(path.read_text(encoding="utf-8") if path.exists() else "", "")
            log.write("later")

    def test_a_loaded_browser_keeps_its_folder(self):
        storage.clear(storage.TEMPORARY, browser_in_use=True)
        storage.clear(storage.LOGINS, browser_in_use=True)
        self.assertTrue(self.cookies.exists())
        self.assertEqual(tokens.load_tokens()["tokens"], {})

    def test_clearing_settings_does_not_look_like_an_update(self):
        storage.clear(storage.SETTINGS)
        self.assertIsNone(updates.claim_whats_new())

    def dialog(self, **kwargs):
        p = patch.object(web_login_dialog, "clear_loaded_profile", return_value=False)
        p.start()
        self.addCleanup(p.stop)
        return ClearCacheDialog(**kwargs)

    def test_only_temporary_files_are_ticked_and_need_no_question(self):
        dialog = self.dialog()
        self.assertEqual(dialog.selected(), [storage.TEMPORARY])
        with patch("mangadot_app.gui.clear_cache_dialog.QMessageBox") as box:
            dialog.clear_button.click()
        box.assert_not_called()
        self.assertEqual(dialog.cleared, [storage.TEMPORARY])
        self.assertEqual(self.present(), set(self.legacy))
        self.assertFalse(dialog.clear_button.isEnabled())

    def test_the_rest_needs_a_yes(self):
        dialog = self.dialog()
        dialog.all_button.click()
        self.assertEqual(len(dialog.selected()), len(storage.PARTS))
        with patch.object(ClearCacheDialog, "_confirmed", return_value=False):
            dialog.clear_button.click()
        self.assertEqual(len(self.present()), len(storage.PARTS))
        with patch.object(ClearCacheDialog, "_confirmed", return_value=True):
            dialog.clear_button.click()
        self.assertEqual(self.present(), set())

    def test_signing_out_of_the_loaded_browser_counts_as_signed_out(self):
        self.assertTrue(web_login_dialog.has_saved_web_session())
        with patch.object(web_login_dialog, "_SIGNED_OUT", False), \
                patch.object(web_login_dialog, "_SHARED_PROFILE", MagicMock()) as profile, \
                patch.object(web_login_dialog, "_is_valid", return_value=True):
            self.assertTrue(web_login_dialog.clear_loaded_profile(sign_out=False))
            self.assertTrue(web_login_dialog.has_saved_web_session())
            profile.cookieStore().deleteAllCookies.assert_not_called()
            web_login_dialog.clear_loaded_profile(sign_out=True)
            profile.cookieStore().deleteAllCookies.assert_called_once()
            self.assertFalse(web_login_dialog.has_saved_web_session())

    def test_the_button_in_settings(self):
        reason = ["An upload is running."]
        updater = update_ui.UpdateController(self.app, busy_reason=lambda: reason[0])
        self.addCleanup(updater.deleteLater)
        settings = SettingsDialog()
        settings.attach_updates(updater)
        with patch.object(web_login_dialog, "clear_loaded_profile", return_value=False), \
                patch.object(ClearCacheDialog, "exec", lambda dialog: dialog.clear_button.click()):
            settings.clear_cache_button.click()
            self.assertEqual(len(self.present()), len(storage.PARTS))
            self.assertNotEqual(settings.clear_cache_status.text(), "Cleared.")
            reason[0] = ""
            settings.clear_cache_button.click()
        self.assertEqual(self.present(), set(self.legacy))
        self.assertEqual(settings.clear_cache_status.text(), "Cleared.")

    def test_nothing_is_cleared_during_an_upload(self):
        dialog = self.dialog(busy=lambda: "An upload is running.")
        dialog.clear_button.click()
        self.assertEqual(dialog.cleared, [])
        self.assertIn("running", dialog.status.text())
        self.assertEqual(len(self.present()), len(storage.PARTS))

    def test_settings_window_does_not_save_the_old_values_again(self):
        settings = SettingsDialog()
        self.assertEqual(settings.theme_choice.current(), "nord")
        for part in (storage.SETTINGS, storage.LOGINS):
            storage.clear(part)
        settings._after_clearing([storage.SETTINGS, storage.LOGINS])
        self.assertEqual(settings.theme_choice.current(), "abyss")
        settings._on_accept()
        self.assertEqual(config.get_theme(), "abyss")


if __name__ == "__main__":
    unittest.main()
