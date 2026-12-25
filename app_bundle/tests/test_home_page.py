"""The start page, and what the main window does with it: signing in, going back, resuming."""
import datetime
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

import main
from mangadot_app import config as config_mod
from mangadot_app import tokens, updates
from mangadot_app.gui import home_page, profile_page
from mangadot_app.gui.home_page import SIGNED_IN, SIGNED_OUT, SIGNING_IN
from mangadot_app.gui.login_screen import LoginScreen
from mangadot_app.gui.picker_screen import PickerScreen


class _Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name, value in (("CACHE_DIR", self.folder), ("CONFIG_PATH", self.folder / "config.json"),
                            ("DB_PATH", self.folder / "history.json"), ("PAUSED_UPLOAD_PATH", self.folder / "paused.json")):
            self.patch(config_mod, name, value)

    def patch(self, *args, **kwargs):
        patcher = patch.object(*args, **kwargs)
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value


class RecentTest(_Case):
    def test_when(self):
        today = datetime.date(2026, 1, 1)
        for stamp, wanted in (("2026-01-01 10:00:00", "Today"), ("2025-12-31 23:59:00", "Yesterday"),
                              ("2025-12-12 08:00:00", "12 Dec 2025"), ("Historical", ""), (None, "")):
            self.assertEqual(home_page.when(stamp, today), wanted)
        self.assertEqual(home_page.when("2026-03-05", datetime.date(2026, 6, 1)), "5 Mar")

    def test_newest_first_and_dated_only(self):
        rows = {str(i): {"title": f"S{i}", "total_chapters": i, "last_uploaded_at": f"2024-01-{i:02d} 10:00:00"}
                for i in range(1, 10)}
        rows["x"] = {"title": "Old", "last_uploaded_at": "Historical"}
        self.patch(config_mod, "load_series_history", lambda: rows)
        found = home_page.recent_series()
        self.assertEqual([r[0] for r in found], ["S9", "S8", "S7", "S6", "S5", "S4"])
        self.assertEqual(found[0][1:], (9, "9 Jan 2024"))
        page = home_page.HomePage()
        self.assertEqual(page.recent.count(), 6)
        first = page.recent.itemAt(0).widget()
        page.refresh()                                  # nothing new: the same rows stay
        self.assertIs(page.recent.itemAt(0).widget(), first)
        rows.clear()
        page.refresh()
        self.assertEqual(page.recent.count(), 1)


class _WindowCase(_Case):
    def setUp(self):
        super().setUp()
        self.verify = self.patch(LoginScreen, "_verify_token_id")        # no network
        self.popup = self.patch(main.MainWindow, "_show_login_popup")
        self.profile = self.patch(profile_page.net, "fetch_profile_stats", return_value=None)
        config_mod.set_skip_profile_screen(True)                         # ProfileTest is about it
        self.settings = MagicMock(proxy_url=None, proxy_no_verify=False, debug_enabled=False)
        self.window = main.MainWindow(self.settings)
        self.addCleanup(self.window.close)
        self.home = self.window.home_page
        self.new_windows = []
        self.window.new_window_requested.connect(lambda *a: self.new_windows.append(a))

    def sign_in(self, name="alice"):
        login = self.window.login_screen
        login._winner = {"username": name, "user_id": 12, "browser": "Token: Main"}
        login._auth_label = "Token: Main (mdot_abcd...wxyz)"
        login.login_succeeded.emit(name, 12, login.session)

    def token(self, secret="mdot_test_secret_1234"):
        return tokens.add_token("Main", secret, verify=False)

    def current(self):
        return self.window.stack.currentWidget()


class MainWindowTest(_WindowCase):
    def test_opens_on_the_start_page_and_signs_in_by_itself(self):
        self.token()
        self.assertIs(self.current(), self.home)
        self.assertTrue(self.window.step_strip.isHidden())
        self.verify.assert_not_called()
        self.window.begin()
        self.verify.assert_called_once()
        self.assertEqual(self.home.account_state, SIGNING_IN)
        self.sign_in()
        self.assertEqual((self.home.account_state, self.home.account_name.text()), (SIGNED_IN, "alice"))
        self.assertIs(self.current(), self.home)
        self.popup.assert_not_called()

    def test_without_a_token_it_asks_only_when_needed(self):
        self.window.begin()
        self.assertEqual(self.home.account_state, SIGNED_OUT)
        self.popup.assert_not_called()
        self.home.upload_tile.click()
        self.popup.assert_called_once()
        self.sign_in()
        self.assertIsInstance(self.current(), PickerScreen)
        self.assertFalse(self.window.step_strip.isHidden())
        self.assertIn("alice", self.window.step_strip.account.text())
        self.assertEqual(self.window.session, self.window._account.session)

    def test_closing_the_sign_in_window_forgets_the_upload(self):
        self.window.begin()
        self.home.upload_tile.click()
        self.window.login_screen.reject()
        self.sign_in()
        self.assertIs(self.current(), self.home)

    def test_a_dropped_folder_reaches_the_picker(self):
        self.token()
        self.window.begin()
        handle = self.patch(PickerScreen, "_handle_folder_paths")
        self.home.upload_requested.emit(["C:/x"])           # still signing in
        self.assertIs(self.current(), self.home)
        self.sign_in()
        handle.assert_called_once_with(["C:/x"])

    def test_preview_needs_no_login(self):
        self.home.preview_link.click()
        self.assertIsInstance(self.current(), PickerScreen)
        self.assertTrue(self.window._is_dry_run)
        self.assertNotIn("Authorization", self.window.session.headers)

    def test_going_home_and_back(self):
        self.home.preview_link.click()
        picker = self.current()
        self.window.step_strip.home_button.click()          # nothing chosen yet
        self.assertTrue(self.home.continue_link.isHidden())
        self.window._show(picker)
        picker._selected_folder = "C:/x"
        self.window.step_strip.home_button.click()
        self.assertIs(self.current(), self.home)
        self.assertEqual(self.home.continue_link.text(), "Back to your preview")
        self.home.uploads_button.click()                    # another page in between
        self.assertTrue(self.window.step_strip.isHidden())
        self.window.my_uploads_page.back_button.click()
        self.home.continue_link.click()
        self.assertIs(self.current(), picker)
        self.assertFalse(self.window.step_strip.isHidden())

    def test_a_begun_upload_is_not_dropped_without_asking(self):
        self.home.preview_link.click()
        picker = self.current()
        picker._selected_folder = "C:/x"
        self.window._go_home()
        answer = self.patch(self.window, "_may_start_over", MagicMock(return_value=False))
        self.home.preview_link.click()
        self.assertIs(self.current(), self.home)
        answer.return_value = None
        self.home.preview_link.click()
        self.assertEqual(self.new_windows, [("preview", [])])
        self.assertIs(self.window._unfinished, picker)
        answer.return_value = True
        self.home.preview_link.click()
        self.assertIsNot(self.current(), picker)
        self.assertTrue(self.home.continue_link.isHidden())

    def test_during_an_upload_another_one_gets_its_own_window(self):
        self.patch(self.window, "busy_reason", lambda: "busy")
        self.home.upload_requested.emit(["C:/x"])
        self.assertEqual(self.new_windows, [("upload", ["C:/x"])])

    def test_the_end_of_a_preview(self):
        self.home.preview_link.click()
        self.current()._selected_folder = "C:/x"
        self.patch(main.QMessageBox, "information")
        self.window._on_review_finished([])
        self.assertIs(self.current(), self.home)
        self.assertTrue(self.home.continue_link.isHidden())

    def test_paused_upload(self):
        paused = {"batch_config": {"manga_id": 1}, "files": [{}]}
        self.patch(config_mod, "load_paused_upload", lambda **_kwargs: paused)
        clear = self.patch(config_mod, "clear_paused_upload")
        self.window._refresh_home()
        self.assertFalse(self.home.resume_link.isHidden())
        self.window.begin()
        self.sign_in()
        for role, stays, cleared in ((QMessageBox.RejectRole, True, 0), (QMessageBox.NoRole, False, 1)):
            self.patch(QMessageBox, "exec", lambda box: None)
            self.patch(QMessageBox, "clickedButton",
                       lambda box, role=role: next(b for b in box.buttons() if box.buttonRole(b) == role))
            self.home.upload_tile.click()
            self.assertEqual((self.current() is self.home, clear.call_count), (stays, cleared))

    def test_only_uploads_of_other_windows_are_hidden(self):
        config_mod.clear_paused_upload()
        for run in ("theirs", "mine"):
            config_mod.save_paused_upload({"manga_id": run}, [{"filename": "a"}], run=run)
            config_mod.claim_run(run)
            self.addCleanup(config_mod.release_run, run)
        self.window._refresh_home()
        self.assertTrue(self.home.resume_link.isHidden())
        screen = self.window.upload_progress_screen = QWidget()
        screen.run_id, screen._thread, screen._inline_resume_threads, screen._upload_running = "mine", None, (), False
        self.window._refresh_home()
        self.assertFalse(self.home.resume_link.isHidden())
        self.assertEqual(self.window._paused_upload()["run"], "mine")
        screen._upload_running = True
        self.window._refresh_home()
        self.assertTrue(self.home.resume_link.isHidden())
        self.window.upload_progress_screen = None
        config_mod.release_run("theirs")
        self.assertEqual(self.window._paused_upload()["run"], "theirs")

    def test_changing_the_token_signs_in_again(self):
        self.token()
        self.window.begin()
        self.sign_in()
        self.window.settings_closed()                       # nothing changed
        self.assertEqual(self.home.account_state, SIGNED_IN)
        other = self.token("mdot_other_secret_9999")
        tokens.set_active_token_id(other["id"])
        self.window.settings_closed()
        self.assertEqual(self.home.account_state, SIGNING_IN)
        self.assertEqual(self.verify.call_count, 2)

    def test_waits_for_the_proxy(self):
        self.token()
        updates.remember_proxy_use("http://proxy:1")
        self.window.begin()
        self.verify.assert_not_called()
        self.home.upload_tile.click()
        self.settings.show_page.assert_called_once_with("network")
        self.verify.assert_not_called()
        self.settings.proxy_url = "http://proxy:1"
        self.window.settings_closed()
        self.verify.assert_called_once()
        self.sign_in()
        self.assertIsInstance(self.current(), PickerScreen)

    def test_my_uploads_uses_the_saved_token_before_signing_in(self):
        self.token("mdot_history_secret_9999")
        self.settings.proxy_url = "http://127.0.0.1:8888"
        self.home.uploads_button.click()
        session = self.window.my_uploads_page.history.session
        self.assertEqual(session.headers["Authorization"], "Bearer mdot_history_secret_9999")
        self.assertEqual(session.proxies["https"], "http://127.0.0.1:8888")

    def test_account_button(self):
        self.window.begin()
        self.home.account_button.click()
        self.popup.assert_called_once()
        self.sign_in()
        self.assertIs(self.current(), self.home)
        self.home.account_button.click()
        page = self.window.profile_page
        self.assertIs(self.current(), page)
        page.settings_button.click()
        self.settings.show_page.assert_called_once_with("account")
        page.back_button.click()
        self.assertIs(self.current(), self.home)
        self.home.account_button.click()
        self.assertIs(self.current(), page)                  # not loaded again
        page.continue_button.click()
        self.assertIsInstance(self.current(), PickerScreen)


class ProfileTest(_WindowCase):
    """The profile page after signing in."""
    PROFILE = {"username": "alice", "display_name": "<b>Alice</b>", "role": "UPLOADER", "rank": "Reader", "bio": "Hi",
               "level": 7, "series": 1234, "tracked": 5, "read_here": 6, "streak": 2, "followers": 3, "following": 4,
               "completed": 9, "avatar_url": None, "cover_url": None}

    def setUp(self):
        super().setUp()
        config_mod.set_skip_profile_screen(False)
        self.work = self.patch(profile_page.workers, "run_callable")
        self.token()
        self.window.begin()
        self.sign_in()

    def test_shown_once_before_the_first_upload(self):
        handle = self.patch(PickerScreen, "_handle_folder_paths")
        self.home.upload_requested.emit(["C:/x"])
        self.assertIs(self.current(), self.window.profile_page)
        self.assertTrue(self.window.step_strip.isHidden())
        handle.assert_not_called()
        self.window.profile_page.continue_button.click()
        handle.assert_called_once_with(["C:/x"])
        self.assertIsInstance(self.current(), PickerScreen)
        self.window._go_home()
        self.home.upload_tile.click()
        self.assertIsInstance(self.current(), PickerScreen)

    def test_a_begun_upload_survives_a_look_at_the_profile(self):
        self.window._profile_seen = True
        self.home.upload_tile.click()
        picker = self.current()
        picker._selected_folder = "C:/x"
        self.window._go_home()
        self.home.account_button.click()
        self.window.profile_page.back_button.click()
        self.assertFalse(self.home.continue_link.isHidden())
        self.home.continue_link.click()
        self.assertIs(self.current(), picker)

    def test_another_login_drops_the_page(self):
        self.home.account_button.click()
        self.assertIs(self.current(), self.window.profile_page)
        self.token("mdot_other_secret_5678")
        tokens.set_active_token_id(tokens.list_tokens()[-1]["id"])
        self.window.settings_closed()
        self.assertIsNone(self.window.profile_page)
        self.assertIs(self.current(), self.home)
        self.assertFalse(self.window._profile_seen)

    def test_what_it_shows(self):
        self.home.account_button.click()
        page = self.window.profile_page
        page._on_profile(self.PROFILE)
        self.assertEqual((page.name.text(), page.rank.text(), page.bio.text()), ("<b>Alice</b>", "Uploader  ·  Reader", "Hi"))
        self.assertEqual({k: c.value_label.text() for k, c in page.numbers.items()},
                         {"series": "1,234", "tracked": "5", "read_here": "6", "level": "7", "streak": "2"})
        self.assertIn("3 followers", page.note.text())
        page._on_profile(None)
        self.assertIn("could not be loaded", page.note.text())
        self.assertTrue(page.continue_button.isEnabled())

    def test_pictures(self):
        self.home.account_button.click()
        page = self.window.profile_page
        page._on_profile({**self.PROFILE, "avatar_url": "https://x/a.gif", "cover_url": "https://x/c.png"})
        self.assertEqual([call.args[2] for call in self.work.call_args_list[-2:]], ["https://x/a.gif", "https://x/c.png"])
        still, moving = io.BytesIO(), io.BytesIO()
        colors = [Image.new("RGB", (60, 30), c) for c in ("red", "blue")]
        colors[0].save(still, "PNG")
        colors[0].save(moving, "GIF", save_all=True, append_images=colors[1:], duration=50)
        page._on_picture(page.cover, still.getvalue())
        page._on_picture(page.avatar, moving.getvalue())
        self.assertIsNone(page.cover._movie)
        self.assertEqual(page.avatar._movie.frameCount(), 2)
        page.resize(900, 600)
        middle = page.cover.grab().toImage()
        self.assertEqual(middle.pixelColor(middle.width() // 2, middle.height() // 2).name(), "#ff0000")
        page.stop_background_work()
        self.assertIsNone(page.avatar._movie)

    def test_pictures_are_kept_on_disk(self):
        data = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(data, "PNG")
        fetch = self.patch(profile_page.net, "fetch_image_bytes", side_effect=[data.getvalue(), b"<html>", None])
        for _ in range(2):
            self.assertEqual(profile_page.fetch_picture(None, "https://x/1.png"), data.getvalue())
        self.assertEqual(fetch.call_count, 1)
        self.assertIsNone(profile_page.fetch_picture(None, "https://x/2.png"))      # not a picture
        self.assertIsNone(profile_page.fetch_picture(None, "https://x/3.png"))
        self.assertEqual(len(list((self.folder / "profile_images").iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
