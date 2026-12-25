"""The update controller, banner, Settings controls and What's new window."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QMessageBox

import main
from mangadot_app import config as config_mod
from mangadot_app import updates, version
from mangadot_app.gui import update_ui, workers
from mangadot_app.gui.widgets import StepStrip
from mangadot_app.gui.settings_dialog import SettingsDialog
from mangadot_app.gui.upload_progress_screen import UploadProgressScreen

INFO = updates.UpdateInfo("9.9.9", notes="## [9.9.9]\n\n- Better", file_name="x.zip", size=1, sha256="0" * 64,
                          verified=True)


class UpdateUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.patch(config_mod, "CACHE_DIR", Path(tmp.name))
        self.addCleanup(self.finish_background_work)        # it may still have the database open
        self.patch(updates, "install_kind", lambda root=None: "folder")
        self.opened = []
        self.patch(update_ui.QDesktopServices, "openUrl", lambda url: self.opened.append(url.toString()))
        self.busy = ""
        self.quits = []
        self.updater = self.new_controller()

    def finish_background_work(self):
        workers.wait_all_active(10000)
        self.app.processEvents()

    def patch(self, target, name, value):
        p = patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def new_controller(self):
        return update_ui.UpdateController(None, lambda: self.busy, lambda: self.quits.append(1))

    def wait(self, condition):
        deadline = time.monotonic() + 10
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def settings(self):
        dialog = SettingsDialog()
        self.addCleanup(dialog.close)
        dialog.attach_updates(self.updater)
        return dialog

    def visible_buttons(self, banner):
        return [b.text() for b in banner.buttons if not b.isHidden()]

    def test_banner_for_a_folder_install(self):
        banner = update_ui.UpdateBanner(source=self.updater)
        self.assertTrue(banner.isHidden())
        self.updater._offer(INFO)
        self.assertFalse(banner.isHidden())
        self.assertIn("9.9.9", banner.title.text())
        self.assertEqual(self.visible_buttons(banner),
                         ["What's new", "Update and restart", "Later", "Skip this version"])

    def test_git_exe_and_unverified_updates_only_get_a_link(self):
        unverified = updates.UpdateInfo("9.9.9")
        for kind, info in (("git", INFO), ("frozen", INFO), ("other", INFO), ("folder", unverified)):
            with self.subTest(kind=kind), patch.object(updates, "install_kind", lambda root=None, k=kind: k), \
                    patch.object(updates, "prepare") as prepare:
                updater = self.new_controller()
                banner = update_ui.UpdateBanner(source=updater)
                updater._offer(info)
                self.opened.clear()
                self.assertEqual(banner.update_button.text(), "Open release page")
                banner.update_button.click()
                updater.update_and_restart()
                self.assertEqual(self.opened, [f"{version.RELEASES_URL}/tag/v9.9.9"])
                prepare.assert_not_called()
                self.assertEqual(self.quits, [])

    def test_later_and_skip_hide_every_banner_and_are_remembered(self):
        banners = [update_ui.UpdateBanner(source=self.updater) for _ in range(2)]
        self.updater._offer(INFO)
        banners[0].later_button.click()
        self.assertTrue(all(b.isHidden() for b in banners))
        self.assertFalse(updates.wants_notice(INFO))
        updates._update_prefs(update_snoozed_until=None)
        updater = self.new_controller()
        banner = update_ui.UpdateBanner(source=updater)
        updater._offer(INFO)
        banner.skip_button.click()
        self.assertTrue(banner.isHidden())
        self.assertFalse(updates.wants_notice(INFO))

    def test_manual_check_brings_back_a_skipped_version(self):
        updates.skip("9.9.9")
        dialog = self.settings()
        with patch.object(updates, "check", return_value=INFO) as check:
            dialog.proxy_input.setText("http://proxy:1")
            dialog.check_updates_button.click()
            self.wait(lambda: not self.updater.checking)
        check.assert_called_once_with("http://proxy:1", False)
        self.assertFalse(dialog.update_banner.isHidden())
        self.assertIn("9.9.9", dialog.update_status_label.text())
        self.assertTrue(dialog.check_updates_button.isEnabled())

    def test_manual_check_reports_problems_and_no_update(self):
        dialog = self.settings()
        with patch.object(updates, "check", side_effect=updates.UpdateError("Could not reach GitHub.")):
            dialog.check_updates_button.click()
            self.wait(lambda: not self.updater.checking)
        self.assertEqual(dialog.update_status_label.text(), "Could not reach GitHub.")
        with patch.object(updates, "check", return_value=None):
            dialog.check_updates_button.click()
            self.wait(lambda: not self.updater.checking)
        self.assertIn("newest version", dialog.update_status_label.text())

    def test_automatic_check(self):
        banner = update_ui.UpdateBanner(source=self.updater)
        with patch.object(updates, "check", side_effect=updates.UpdateError("offline")) as check:
            self.updater.start()                            # not known yet whether a proxy is needed
            check.assert_not_called()
            self.updater.settings_confirmed("http://proxy:1", True)
            self.wait(lambda: not self.updater.checking)
            check.assert_called_once_with("http://proxy:1", True)
        self.assertTrue(banner.isHidden())
        with patch.object(updates, "check", return_value=INFO) as check:
            self.updater.settings_confirmed(None, False)
            self.wait(lambda: not self.updater.checking)
            self.new_controller().start()
            check.assert_called()
        self.assertFalse(banner.isHidden())

    def test_checks_once_each_time_the_app_is_opened(self):
        updates.remember_proxy_use(None)
        with patch.object(updates, "check", return_value=None) as check:
            for opened in (1, 2, 3):                        # right after each other, on the same day
                app = self.new_controller()
                app.start()
                self.wait(lambda: not app.checking)
                app.settings_confirmed(None, False)         # signing in does not ask again
                self.assertFalse(app.checking)
                self.assertEqual(check.call_count, opened)
            updates.set_checks_enabled(False)
            self.new_controller().start()
            self.assertEqual(check.call_count, 3)

    def test_switch_in_settings(self):
        dialog = self.settings()
        dialog.update_check_checkbox.setChecked(False)
        with patch.object(updates, "check") as check:
            dialog._finish_accept("", (True, None))
            check.assert_not_called()
        self.assertFalse(updates.checks_enabled())
        self.assertFalse(self.updater.checking)

    def test_update_and_restart(self):
        self.updater._offer(INFO)
        with patch.object(updates, "prepare", return_value=Path("plan.json")), \
                patch.object(updates, "start_helper") as start:
            self.updater.update_and_restart()
            self.wait(lambda: self.quits)
        start.assert_called_once_with(Path("plan.json"), None)

    def test_never_during_an_upload(self):
        banner = update_ui.UpdateBanner(source=self.updater)
        self.updater._offer(INFO)
        self.busy = "An upload is running."
        with patch.object(updates, "prepare") as prepare:
            banner.update_button.click()
            prepare.assert_not_called()
        self.assertEqual(banner.detail.text(), "An upload is running.")

    def test_upload_started_during_the_download_is_not_interrupted(self):
        self.updater._offer(INFO)

        def prepare(*_args, **_kwargs):
            self.busy = "An upload is running."
            return Path("plan.json")
        with patch.object(updates, "prepare", prepare), patch.object(updates, "start_helper") as start:
            self.updater.update_and_restart()
            self.wait(lambda: self.updater.state == update_ui.READY)
            start.assert_not_called()
            self.assertEqual(self.quits, [])
            self.busy = ""
            self.updater.update_and_restart()
            start.assert_called_once()
        self.assertEqual(self.quits, [1])

    def test_failed_download_and_helper_keep_the_app_open(self):
        banner = update_ui.UpdateBanner(source=self.updater)
        self.updater._offer(INFO)
        with patch.object(updates, "prepare", side_effect=updates.UpdateError("No match.")):
            self.updater.update_and_restart()
            self.wait(lambda: self.updater.state == update_ui.AVAILABLE)
        self.assertEqual(banner.detail.text(), "No match.")
        with patch.object(updates, "prepare", return_value=Path("p")), \
                patch.object(updates, "start_helper", side_effect=updates.UpdateError("No helper.")):
            self.updater.update_and_restart()
            self.wait(lambda: self.updater.state == update_ui.READY)
        self.assertEqual(banner.detail.text(), "No helper.")
        self.assertEqual(self.quits, [])

    def test_notes_show_no_html_and_open_only_https(self):
        dialog = update_ui.WhatsNewDialog("- Good\n\n<img src='file:///x.png'>", "What's new")
        self.assertIn("Good", dialog.view.toPlainText())
        self.assertNotIn("<img", dialog.view.document().toHtml())
        for url in ("file:///C:/Windows/System32/calc.exe", "javascript:alert(1)", "http://x", "https://ok/"):
            update_ui.open_web_page(url)
        self.assertEqual(self.opened, ["https://ok/"])

    def test_whats_new_shows_the_newest_release_and_the_changelog(self):
        shown = []
        sidebar = StepStrip()
        sidebar.whats_new_requested.connect(lambda: update_ui.show_whats_new())
        layout = sidebar.layout()
        self.assertEqual(layout.indexOf(sidebar.whats_new_button) + 1, layout.indexOf(sidebar._history_row))

        def look(dialog):
            texts = [(dialog.title_label.text(), dialog.view.toPlainText().split("\n"))]
            for _ in range(2):
                dialog.changelog_button.click()
                texts.append((dialog.title_label.text(), dialog.view.toPlainText().split("\n")))
            self.assertEqual(texts[0], texts[2])
            shown.append(texts[:2])

        with patch.object(update_ui.WhatsNewDialog, "exec", look), \
                patch.object(updates, "release_notes", return_value="- Installed"), \
                patch.object(updates, "full_changelog", return_value="- All of it"), \
                patch.object(update_ui, "controller", return_value=None):
            sidebar.whats_new_button.click()
            newer = updates.UpdateInfo("99.0.0", notes="- Newest", verified=True)
            with patch.object(updates, "cached_update", return_value=newer):
                sidebar.whats_new_button.click()
        self.assertEqual(shown, [
            [(f"What's new in {version.__version__}", ["Installed"]), ("Changelog", ["All of it"])],
            [("What's new in 99.0.0", ["Newest"]), ("Changelog", ["99.0.0", "Newest", "All of it"])],
        ])

        sidebar.set_compact(True)
        self.assertEqual(sidebar.whats_new_button.text(), "")
        sidebar.set_compact(False)
        self.assertEqual(sidebar.whats_new_button.text(), "What's new")

    def test_startup_news(self):
        shown = []
        with patch.object(update_ui.WhatsNewDialog, "exec", lambda d: shown.append(d.view.toPlainText())), \
                patch.object(QMessageBox, "exec", lambda box: shown.append(box.text())), \
                patch.object(updates, "take_result", return_value=None), \
                patch.object(updates, "release_notes", return_value="- Fresh"):
            update_ui.show_startup_news()                   # new install
            self.assertEqual(shown, [])
            updates._update_prefs(whats_new_version="1.0.0")
            update_ui.show_startup_news()
            update_ui.show_startup_news()
            self.assertEqual(shown, ["Fresh"])
            with patch.object(updates, "take_result",
                              return_value={"status": "failed", "message": "It did not start."}):
                update_ui.show_startup_news()
        self.assertIn("It did not start.", shown[1])
        self.assertIn("still have version", shown[1])


class BusyTest(unittest.TestCase):
    """MainWindow.busy_reason() is what keeps an update away from running work."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = main.MainWindow(SimpleNamespace(
            proxy_url=None, proxy_no_verify=False, debug_enabled=False, opt_mode="disabled"))
        self.addCleanup(self.window.close)

    def test_upload(self):
        self.assertEqual(self.window.busy_reason(), "")
        files = [{"filename": "a.cbz", "filepath": "a.cbz", "number": 1, "size": 1, "title": ""}]
        with patch.object(UploadProgressScreen, "_start_upload", lambda *a, **k: None):
            screen = UploadProgressScreen(files, None, 1, [], "chapter", "en", None, 1)
        self.window.upload_progress_screen = screen
        self.assertEqual(self.window.busy_reason(), "")
        screen._upload_running = True
        self.assertIn("upload", self.window.busy_reason())


if __name__ == "__main__":
    unittest.main()
