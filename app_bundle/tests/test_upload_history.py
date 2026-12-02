"""Unit tests for UploadHistoryDialog and rich series tracking.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure offscreen Qt
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication

from mangadot_app import config as config_mod
from mangadot_app import net
from mangadot_app.gui.upload_history_dialog import UploadHistoryDialog, _ApiSyncWorker


class UploadHistoryDialogTest(unittest.TestCase):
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

    def test_dialog_creation_and_search_filter(self):
        # Seed test data in isolated TemporaryDirectory DB
        config_mod.db_record_series(
            manga_id=98765,
            title="Tower of Testing",
            alt_titles=["Testing Tower", "Sinui Tap"],
            origin="KR",
            groups=["Official"],
            chapters_pushed=[1, 2, 3],
            username="elsu"
        )

        dialog = UploadHistoryDialog(username="elsu")
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.table.rowCount() > 0)

        # Search for unique title
        dialog.search_input.setText("Tower of Testing")
        self.assertEqual(dialog.table.rowCount(), 1)

        # Search for ID
        dialog.search_input.setText("98765")
        self.assertEqual(dialog.table.rowCount(), 1)

        # Search for non-existent text
        dialog.search_input.setText("NonExistentStringXYZ123")
        self.assertEqual(dialog.table.rowCount(), 0)

        # Clear search
        dialog.search_input.setText("")
        self.assertTrue(dialog.table.rowCount() > 0)

    def test_picker_screen_upload_history_button(self):
        from mangadot_app.gui.picker_screen import PickerScreen
        picker = PickerScreen(username="elsu")
        self.assertTrue(hasattr(picker, "btn_upload_history"))
        self.assertEqual(picker.username, "elsu")
        picker.close()

    def test_api_sync_worker_cloud_uploads_and_nested_groups(self):
        mock_uploads = [
            {
                "manga_id": 55555,
                "manga_title": "Sample Sync Series",
                "chapter_number": "10",
                "type": "chapter",
                "language": "en",
                "groups": [{"id": 10, "name": "Asura Scans"}],
            },
            {
                "manga_id": 55555,
                "manga_title": "Sample Sync Series",
                "chapter_number": "11",
                "type": "chapter",
                "language": "en",
                "groups": [{"id": 10, "name": "Asura Scans"}],
            }
        ]
        done_args = []
        with patch("mangadot_app.net.fetch_my_series", return_value={"supported": False, "series": [], "totals": {}}), \
             patch("mangadot_app.net.fetch_my_uploads", return_value=mock_uploads) as mock_fetch, \
             patch("mangadot_app.net.fetch_manga_full_details", return_value={"title": "Sample Sync Series", "origin": "KR"}):
            worker = _ApiSyncWorker(series_list=[], session=MagicMock(), username="elsu")
            worker.finished.connect(lambda msg, err: done_args.append((msg, err)))
            worker.run()

        self.assertIsNone(mock_fetch.call_args.kwargs.get("max_pages"))
        self.assertEqual(mock_fetch.call_args.kwargs.get("sort"), "date_desc")
        self.assertEqual(len(done_args), 1)
        self.assertFalse(done_args[0][1])
        series = config_mod.get_all_tracked_series()
        cloud_m = next((s for s in series if s.get("manga_id") == 55555), None)
        self.assertIsNotNone(cloud_m)
        self.assertEqual(cloud_m["title"], "Sample Sync Series")
        self.assertEqual(cloud_m["groups"], ["Asura Scans"])
        self.assertIn("10", cloud_m.get("uploaded_chapters", []))
        self.assertIn("11", cloud_m.get("uploaded_chapters", []))

    def test_sync_from_mine_series_populates_site_stats_and_panel_kpis(self):
        from mangadot_app.gui.upload_history_dialog import UploadHistoryPanel
        fake_series = {
            "supported": True,
            "totals": {"uploads": 320, "series": 2, "chapters": 310, "volumes": 10, "approved": 300, "pending": 15, "rejected": 5},
            "series": [
                {"manga_id": 1001, "title": "Alpha", "manga_photo": "/a.jpg", "uploads": 200, "chapters": 195, "volumes": 5, "pending": 10, "rejected": 2, "ch_min": 1, "ch_max": 195, "languages": ["en"], "last_upload": "2026-12-01T12:00:00Z"},
                {"manga_id": 1002, "title": "Beta", "manga_photo": "", "uploads": 120, "chapters": 115, "volumes": 5, "pending": 5, "rejected": 3, "ch_min": 1, "ch_max": 115, "languages": ["en"], "last_upload": "2026-11-30T09:00:00Z"},
            ],
        }
        with patch("mangadot_app.net.fetch_my_series", return_value=fake_series), \
             patch("mangadot_app.net.fetch_manga_full_details", return_value={"title": "Alpha", "origin": "KR", "alt_titles": ["Alpha Alt"]}):
            worker = _ApiSyncWorker(series_list=[], session=MagicMock(), username="elsu")
            worker.run()

        panel = UploadHistoryPanel(username="elsu")
        self.assertEqual(panel.stat_series.value_label.text(), "2")
        self.assertEqual(panel.stat_chapters.value_label.text(), "320")
        self.assertEqual(panel.pill_approved.text(), "300 approved")
        self.assertEqual(panel.pill_pending.text(), "15 pending")
        self.assertEqual(panel.pill_rejected.text(), "5 rejected")
        panel.close()

    def test_legacy_uploaded_stub_persists_when_enriched(self):
        db = config_mod.load_db()
        db["uploaded"]["43959|chapter|en|2797"] = [1, 2]
        config_mod.save_db(db)

        config_mod.db_update_series_metadata(43959, {"title": "Real Manga Title", "origin": "JP"})
        series = config_mod.get_all_tracked_series()
        row = next((s for s in series if s.get("manga_id") == 43959), None)
        self.assertIsNotNone(row)
        self.assertEqual(row["title"], "Real Manga Title")
        self.assertEqual(row["origin"], "JP")
        self.assertEqual(row["uploaded_chapters"], ["1", "2"])

    def test_sync_auth_error_surfaces_clearly(self):
        done_args = []
        with patch("mangadot_app.net.fetch_my_series", side_effect=net.SessionExpiredError("HTTP 401 (bad token)", status_code=401)):
            worker = _ApiSyncWorker(series_list=[], session=MagicMock(), username="elsu")
            worker.finished.connect(lambda msg, err: done_args.append((msg, err)))
            worker.run()
        self.assertEqual(len(done_args), 1)
        self.assertTrue(done_args[0][1])
        self.assertIn("401", done_args[0][0])

    def test_fetch_my_uploads_uncapped_pagination_uses_date_desc(self):
        mock_sess = MagicMock()
        with patch("mangadot_app.net.fetch_uploads_page", side_effect=[
            {"uploads": [{"id": 1}], "pagination": {"total_pages": 2}},
            {"uploads": [{"id": 2}], "pagination": {"total_pages": 2}},
        ]) as mock_page:
            items = net.fetch_my_uploads(mock_sess, max_pages=None, sort="date_desc")
        self.assertEqual(len(items), 2)
        self.assertEqual(mock_page.call_count, 2)
        self.assertEqual(mock_page.call_args.kwargs.get("sort"), "date_desc")

    def test_pagination_caps_table_rows_and_live_theme_updates_in_place(self):
        from mangadot_app.gui import theme
        db = config_mod.load_db()
        for idx in range(250):
            db["series"][str(10000 + idx)] = {
                "manga_id": 10000 + idx,
                "title": f"Series #{idx}",
                "alt_titles": [f"Alt #{idx}"],
                "origin": "KR",
                "groups": ["Official"],
                "uploaded_chapters": ["1"],
                "total_chapters": 1,
                "last_uploaded_at": f"2026-12-01 00:{idx % 60:02d}:00",
            }
        config_mod.save_db(db)

        dialog = UploadHistoryDialog(username="elsu")
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.table.rowCount(), 100)
        self.assertTrue(dialog._pager_row.isVisibleTo(dialog))
        self.assertFalse(dialog.btn_prev_page.isEnabled())
        self.assertTrue(dialog.btn_next_page.isEnabled())

        dialog.btn_next_page.click()
        self.assertEqual(dialog.table.rowCount(), 100)
        self.assertTrue(dialog.btn_prev_page.isEnabled())
        dialog.btn_next_page.click()
        self.assertEqual(dialog.table.rowCount(), 50)
        self.assertFalse(dialog.btn_next_page.isEnabled())

        # Rapidly switch themes while dialog is open with populated rows
        orig_theme = theme.get_theme_id()
        try:
            for tid in ("amoled", "catppuccin_mocha", "catppuccin_latte", "dracula", "rose_pine"):
                theme.apply_theme(self.app, tid, persist=False)
                self.app.processEvents()
            self.assertEqual(dialog.table.rowCount(), 50)
        finally:
            theme.apply_theme(self.app, orig_theme, persist=False)

    def test_sync_button_rotates_icon_while_running_and_resets_on_finish(self):
        from PySide6.QtCore import QSize
        dialog = UploadHistoryDialog(session=MagicMock(), username="elsu")
        self.addCleanup(dialog.close)
        panel = dialog.panel

        with patch("mangadot_app.gui.upload_history_dialog.workers.run_worker", return_value=(None, MagicMock())):
            panel._on_sync_from_api()

        self.assertFalse(panel.btn_sync.isEnabled())
        self.assertEqual(panel.btn_sync.text(), "Syncing\u2026")
        self.assertTrue(panel._sync_spin_timer.isActive())
        self.assertEqual(len(panel._sync_spin_frames), 12)
        self.assertEqual(panel._sync_spin_index, 0)
        pm0 = panel.btn_sync.icon().pixmap(QSize(16, 16))

        panel._advance_sync_spinner()
        self.assertEqual(panel._sync_spin_index, 1)
        pm1 = panel.btn_sync.icon().pixmap(QSize(16, 16))
        self.assertEqual(pm0.size(), pm1.size())

        panel._on_sync_finished("Synced", False)
        self.assertFalse(panel._sync_spin_timer.isActive())
        self.assertTrue(panel.btn_sync.isEnabled())
        self.assertEqual(panel.btn_sync.text(), "Sync from MangaDot")

    def test_sync_without_session_uses_active_token_instead_of_bare_requests_session(self):
        from mangadot_app import tokens
        tokens.add_token("Main", "mdot_token_sync_1234", verify=False)
        toks = tokens.list_tokens()
        data = tokens.load_tokens()
        data["tokens"][toks[0]["id"]]["username"] = "elsu"
        data["tokens"][toks[0]["id"]]["status"] = "valid"
        tokens.save_tokens(data)

        captured_worker = {}

        def _fake_run_worker(worker, **_kwargs):
            captured_worker["session"] = worker.session
            return (None, worker)

        dialog = UploadHistoryDialog(session=None, username="")
        self.addCleanup(dialog.close)
        panel = dialog.panel
        with patch("mangadot_app.gui.upload_history_dialog.workers.run_worker", side_effect=_fake_run_worker):
            panel._on_sync_from_api()

        sess = captured_worker.get("session")
        self.assertIsNotNone(sess)
        self.assertEqual(sess.headers.get("Authorization"), "Bearer mdot_token_sync_1234")
        self.assertIn("Mozilla/", sess.headers.get("User-Agent", ""))
        self.assertEqual(panel.username, "elsu")
        self.assertEqual(panel.stat_user.value_label.text(), "elsu")
        panel._on_sync_finished("Done", False)

    def test_sync_without_session_or_auth_refuses_bare_request(self):
        dialog = UploadHistoryDialog(session=None, username="")
        self.addCleanup(dialog.close)
        panel = dialog.panel
        with patch("mangadot_app.gui.web_login_dialog.has_saved_web_session", return_value=False), \
             patch("mangadot_app.gui.upload_history_dialog.QMessageBox.information") as mock_info, \
             patch("mangadot_app.gui.upload_history_dialog.workers.run_worker") as mock_run:
            panel._on_sync_from_api()

        mock_run.assert_not_called()
        mock_info.assert_called_once()
        self.assertIn("Not signed in", panel.status_label.text())

        # Direct _ApiSyncWorker fallback also fails cleanly rather than issuing an unauthenticated HTTP call
        done_args = []
        with patch("mangadot_app.net.fetch_my_series") as mock_fetch:
            worker = _ApiSyncWorker(series_list=[], session=None, username="")
            worker.finished.connect(lambda msg, err: done_args.append((msg, err)))
            worker.run()
        mock_fetch.assert_not_called()
        self.assertEqual(len(done_args), 1)
        self.assertTrue(done_args[0][1])
        self.assertIn("Not signed in", done_args[0][0])


if __name__ == "__main__":
    unittest.main()
