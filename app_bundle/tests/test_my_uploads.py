"""Tests for the My uploads page, the reminder dialog and the reminder notifier."""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from mangadot_app import reminders as R
from mangadot_app.gui.my_uploads_screen import MyUploadsPage, ReminderDialog
from mangadot_app.gui.reminder_notifier import ReminderNotifier, notification_text

CREATED = datetime(2026, 11, 26, 10, 0)    # earlier the same day: only today's slots count
NOW = datetime(2026, 11, 26, 19, 0)          # Thursday, after the 18:00 slot


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class _TempFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = Path(self.dir) / R.FILE_NAME
        self.clock = Clock(NOW)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def add(self, title, time="18:00", url="https://example.org/series/x", **kw):
        rem = R.new_reminder(title, url, kw.pop("manga_id", None), now=CREATED)
        rem.update(time=time, **kw)
        return R.save_reminder(rem, self.path, now=CREATED)


class ReminderDialogTest(_TempFile):
    def test_save_new_reminder(self):
        dlg = ReminderDialog(R.new_reminder(now=NOW), path=self.path, clock=self.clock)
        dlg.title_input.setText("Nano Machine")
        dlg.url_input.setText("https://example.org/series/nano")
        dlg.radio_weekdays.click()
        self.assertTrue(dlg.weekday_row.isVisibleTo(dlg))
        self.assertFalse(dlg.every_row.isVisibleTo(dlg))
        for i in (0, 3):
            dlg.weekday_checks[i].setChecked(True)
        dlg._on_save()
        self.assertEqual(dlg.result(), QDialog.Accepted)
        saved = R.all_reminders(self.path)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["repeat"], "weekdays")
        self.assertEqual(saved[0]["weekdays"], [0, 3])
        self.assertEqual(R.describe(saved[0]), f"Mon, Thu at {saved[0]['time']}")

    def test_bad_link_is_not_saved(self):
        dlg = ReminderDialog(R.new_reminder(now=NOW), path=self.path, clock=self.clock)
        dlg.title_input.setText("Nano Machine")
        dlg.url_input.setText("example.org/no-scheme")
        dlg._on_save()
        self.assertIn("http", dlg.error_label.text())
        self.assertEqual(R.all_reminders(self.path), [])

    def test_every_n_days_gets_an_anchor(self):
        dlg = ReminderDialog(R.new_reminder(now=NOW), path=self.path, clock=self.clock)
        dlg.title_input.setText("S")
        dlg.url_input.setText("https://example.org/s")
        dlg.radio_every.click()
        dlg.every_spin.setValue(3)
        dlg._on_save()
        saved = R.all_reminders(self.path)[0]
        self.assertEqual((saved["every_days"], saved["anchor"]), (3, "2026-11-26"))


class MyUploadsPageTest(_TempFile):
    def page(self):
        return MyUploadsPage(username="", path=self.path, clock=self.clock)

    def test_empty(self):
        page = self.page()
        self.assertEqual(page.rem_stack.currentIndex(), 0)
        self.assertFalse(page.due_box.isVisibleTo(page))

    def test_due_box_and_mark_done(self):
        due = self.add("Due one", time="18:00")
        self.add("Later one", time="21:00")
        page = self.page()
        counts = []
        page.due_count_changed.connect(counts.append)
        self.assertEqual(page.table.rowCount(), 2)
        self.assertTrue(page.due_box.isVisibleTo(page))
        page._mark_done(due["id"])
        self.assertFalse(page.due_box.isVisibleTo(page))
        self.assertEqual(counts, [0])
        self.assertEqual(R.due_reminders(NOW, self.path), [])

    def test_edit_row_keeps_id(self):
        rem = self.add("A")
        page = self.page()
        with patch.object(ReminderDialog, "exec", return_value=QDialog.Rejected) as exec_:
            page._edit_row(0)
        exec_.assert_called_once()
        with patch("mangadot_app.gui.my_uploads_screen.ReminderDialog") as dlg_cls:
            dlg_cls.return_value.exec.return_value = QDialog.Rejected
            page._edit_row(0)
            passed = dlg_cls.call_args[0][0]
        self.assertEqual(passed["id"], rem["id"])
        self.assertTrue(passed["_existing"])

    def test_remind_from_series_reuses_existing_reminder(self):
        rem = self.add("Tower", manga_id=555)
        page = self.page()
        page.view_toggle.set_current("series")
        page._show_view("series")
        with patch("mangadot_app.gui.my_uploads_screen.ReminderDialog") as dlg_cls:
            dlg_cls.return_value.exec.return_value = QDialog.Rejected
            page._new_for_series({"manga_id": 555, "title": "Tower"})
            self.assertEqual(dlg_cls.call_args[0][0]["id"], rem["id"])
            page._new_for_series({"manga_id": 777, "title": "New series"})
            fresh = dlg_cls.call_args[0][0]
        self.assertNotEqual(fresh["id"], rem["id"])
        self.assertEqual((fresh["title"], fresh["manga_id"]), ("New series", 777))
        self.assertEqual(page.views.currentIndex(), 0)       # back on the reminders view

    def test_delete_asks_first(self):
        self.add("A")
        page = self.page()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            page._delete_row(0)
        self.assertEqual(len(R.all_reminders(self.path)), 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page._delete_row(0)
        self.assertEqual(R.all_reminders(self.path), [])
        self.assertEqual(page.rem_stack.currentIndex(), 0)

    def test_history_manage_needs_an_account(self):
        with patch("mangadot_app.gui.upload_history_dialog.config_mod.get_all_tracked_series", return_value=[]):
            page = self.page()
        self.assertFalse(page.history.btn_open_uploads.isEnabled())


class ReminderNotifierTest(_TempFile):
    def notifier(self):
        self.delivered = []
        return ReminderNotifier(self.app, deliver=self.delivered.append, clock=self.clock, path=self.path)

    def test_notifies_once_per_slot(self):
        self.add("A")
        n = self.notifier()
        counts = []
        n.due_count_changed.connect(counts.append)
        n.check()
        n.check()
        self.assertEqual([[r["title"] for r in batch] for batch in self.delivered], [["A"]])
        self.assertEqual(counts, [1])
        self.assertEqual(n.due_count(), 1)
        self.clock.now = datetime(2026, 11, 27, 18, 1)      # next day's slot
        n.check()
        self.assertEqual(len(self.delivered), 2)

    def test_delivery_error_does_not_break_the_check(self):
        self.add("A")
        n = ReminderNotifier(self.app, deliver=MagicMock(side_effect=RuntimeError("no tray")),
                             clock=self.clock, path=self.path)
        with self.assertLogs("mangadot_app.gui.reminder_notifier", "ERROR"):
            n.check()
        self.assertEqual(n.due_count(), 1)

    def test_nothing_due(self):
        self.add("Later", time="21:00")
        n = self.notifier()
        n.check()
        self.assertEqual(self.delivered, [])
        self.assertEqual(n.due_count(), 0)

    def test_notification_text(self):
        one = R.new_reminder("Nano", "https://example.org/n", now=CREATED)
        self.assertIn("Nano", notification_text([one])[0])
        many = [dict(one, title=f"S{i}") for i in range(6)]
        title, msg = notification_text(many)
        self.assertEqual(title, "6 series to upload")
        self.assertIn("and 2 more", msg)


class MainWindowMyUploadsTest(_TempFile):
    def test_open_and_back(self):
        import main
        settings = MagicMock()
        settings.launch_mode = "dry_run"
        settings.opt_mode = "off"
        with patch("mangadot_app.reminders.default_path", return_value=self.path):
            window = main.MainWindow(settings)
            before = window.stack.currentWidget()
            window._open_upload_history()
            page = window.my_uploads_page
            self.assertIs(window.stack.currentWidget(), page)
            window._open_upload_history()                   # again: same page, refreshed
            self.assertIs(window.my_uploads_page, page)
            page.back_button.click()
            self.assertIs(window.stack.currentWidget(), before)
            self.assertIsNone(window.my_uploads_page)
            self.assertEqual(window.stack.indexOf(page), -1)
            window.close()

    def test_sync_status_updates_footer_in_series_view(self):
        from mangadot_app.gui.my_uploads_screen import MyUploadsPage
        page = MyUploadsPage(username="tester", path=self.path, clock=self.clock)
        try:
            page._show_view("series")
            page.history._on_sync_progress(2, 5, "Solo Leveling")
            self.assertEqual(page._footer.note.text(), "Syncing [2/5]: Solo Leveling...")
            page._show_view("reminders")
            page.history._on_sync_progress(3, 5, "Other Series")
            self.assertEqual(page._footer.note.text(), "Reminders show while the uploader is open.")
        finally:
            page.stop_background_work()
            page.close()


if __name__ == "__main__":
    unittest.main()
