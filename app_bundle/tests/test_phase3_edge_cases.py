import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication, QDialog

import main
from mangadot_app.gui.group_config_dialog import GroupConfigScreen, _GroupSearchWorker
from mangadot_app.gui.optimizer_progress_screen import OptimizerProgressScreen, _OptimizationWorker
from mangadot_app.gui.picker_screen import _CreateFromMangaBakaDialog
from mangadot_app.gui.summary_screen import SummaryScreen
from mangadot_app.gui.title_review_screen import TitleReviewScreen


class Phase3EdgeCasesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_set_scanlator_clears_stale_group_ids(self):
        files = [
            {
                "filepath": r"C:\comics\ch01.cbz",
                "filename": "ch01.cbz",
                "number": 1.0,
                "title": "Ch 1",
                "size": 100,
                "groups": ["Alpha"],
                "group_id": 10,
                "group_ids": [10, 20],
                "language": "en",
                "candidates": [],
                "shape_key": "k1",
            }
        ]
        tr = TitleReviewScreen(files, group_label="Alpha", preview_only=False)
        try:
            tr.table.selectRow(0)
            fake_dlg = MagicMock()
            fake_dlg.exec.return_value = QDialog.Accepted
            fake_dlg.scanlator_name = "Solo Translator"
            with patch("mangadot_app.gui.title_review_screen._ScanlatorPickerDialog", return_value=fake_dlg), \
                 patch("mangadot_app.gui.title_review_screen.QMessageBox"):
                tr._on_set_scanlator_selected()

            self.assertEqual(files[0]["scanlator"], "Solo Translator")
            self.assertEqual(files[0]["groups"], [])
            self.assertIsNone(files[0]["group_id"])
            self.assertEqual(files[0]["group_ids"], [])
        finally:
            tr.close()

    def test_mangabaka_view_existing_accepts_with_existing_title(self):
        dlg = _CreateFromMangaBakaDialog(MagicMock(), "")
        try:
            dlg._on_search_result_selected if hasattr(dlg, "_on_search_result_selected") else None
            dlg._busy(False)
            dlg._existing_id = 4321
            dlg._existing_title = "Existing Manga Title"
            with patch.object(QDialog, "accept") as mock_accept:
                dlg._on_view_existing()
                mock_accept.assert_called_once()
            self.assertTrue(dlg.viewed_existing)
            self.assertEqual(dlg.created_id, 4321)
            self.assertEqual(dlg.created_title, "Existing Manga Title")
        finally:
            dlg.stop_background_work()
            dlg.close()

    def test_summary_attribution_escapes_html_special_chars(self):
        screen = SummaryScreen(
            manga_id=10,
            upload_type="chapter",
            username="tester",
            group_label="<script>alert(1)</script> & Co",
            all_files=[{"filepath": "a.cbz", "filename": "a.cbz", "number": 1, "title": "One"}],
            failed_set=set(),
            elapsed=1.0,
        )
        try:
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp; Co", screen.attribution_label.text())
        finally:
            screen.close()

    def test_workers_handle_exceptions_and_none_session_gracefully(self):
        pw = main._ProfileFetchWorker(MagicMock(), "tester")
        pw_out = []
        pw.finished.connect(pw_out.append)
        with patch("main.net.fetch_profile_stats", side_effect=RuntimeError("boom")):
            pw.run()
        self.assertEqual(pw_out, [None])

        sw = main._SummaryDetailsWorker(MagicMock(), 1, "chapter", 2)
        sw_out = []
        sw.finished.connect(lambda *args: sw_out.append(args))
        with patch("main.net.fetch_manga_full_details", side_effect=RuntimeError("boom")):
            sw.run()
        self.assertEqual(sw_out, [(None, None, {})])

        gw = _GroupSearchWorker(None, "Alpha")
        gw_out = []
        gw.finished.connect(lambda *args: gw_out.append(args))
        gw.run()
        self.assertEqual(gw_out, [("Alpha", [], None)])

    def test_optimizer_init_error_emits_row_and_reports_failure(self):
        from mangadot_app import optimizer

        worker = _OptimizationWorker("C:\\does_not_matter", "standalone", False, False, False, 85, 80, 1)
        done_rows = []
        finished_args = []
        worker.file_done.connect(done_rows.append)
        worker.finished.connect(lambda d, res, e: finished_args.append((d, res, e)))
        with patch("mangadot_app.gui.optimizer_progress_screen.optimizer.ensure_optimizer_deps",
                   side_effect=optimizer.OptimizerError("missing binary")):
            worker.run()
        self.assertEqual(len(done_rows), 1)
        self.assertEqual(done_rows[0]["error"], "missing binary")
        self.assertEqual(len(finished_args), 1)

        opt_settings = type(
            "S",
            (),
            {
                "opt_mode": "standalone",
                "opt_pingo": False,
                "opt_replace": False,
                "opt_lossy": False,
                "opt_jpeg_q": 85,
                "opt_webp_q": 80,
                "opt_threads": 1,
            },
        )()
        with patch("mangadot_app.gui.optimizer_progress_screen._OptimizationWorker.run", lambda self: None):
            screen = OptimizerProgressScreen("C:\\does_not_matter", opt_settings)
        try:
            screen._on_file_done(done_rows[0])
            screen._on_finished("", done_rows, 0.0)
            self.assertIn("Optimization failed: missing binary", screen.status_label.text())
        finally:
            screen.stop_background_work()
            screen.close()

    def test_folder_reset_refinalizes_auto_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, "Alpha Scans")
            os.makedirs(sub)
            open(os.path.join(sub, "ch01.cbz"), "wb").close()
            screen = GroupConfigScreen(None, tmp)
            try:
                screen._active_target_name = "Alpha Scans"
                screen._skipped_folders.add("Alpha Scans")
                with patch.object(screen, "_finalize_auto_detection") as mock_fin:
                    screen._on_folder_reset()
                    mock_fin.assert_called_once()
            finally:
                screen.stop_background_work()
                screen.close()

    def test_login_screen_stop_background_work_suppresses_late_login_succeeded(self):
        from mangadot_app.gui.login_screen import LoginScreen
        with patch.object(LoginScreen, "_start_initial_auth", lambda self: None):
            ls = LoginScreen()
        try:
            emitted = []
            ls.login_succeeded.connect(lambda *a: emitted.append(a))
            ls.stop_background_work()
            ls._on_token_auth_finished(
                {"id": "t1", "name": "Tok", "masked": "mdot_a...b", "status": "valid", "username": "u", "user_id": 1},
                "",
            )
            ls._winner = {"username": "u", "user_id": 1, "browser": "In-App Browser", "auth_mode": "browser"}
            ls._on_continue()
            self.app.processEvents()
            self.assertEqual(emitted, [])
        finally:
            ls.close()


if __name__ == "__main__":
    unittest.main()
