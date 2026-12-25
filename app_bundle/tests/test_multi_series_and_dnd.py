"""Offline tests for drag-and-drop folder selection and multi-series queue workflow."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

from PySide6.QtCore import Qt, QUrl, QMimeData, QPointF
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QListWidgetItem

from mangadot_app import config as config_mod
from mangadot_app import parser as parser_mod
from mangadot_app.batch_job import SeriesJob
from mangadot_app.gui.group_config_dialog import GroupConfigScreen
from mangadot_app.gui.picker_screen import PickerScreen
from mangadot_app.gui.multi_step_hosts import (
    MultiAttributionScreen,
    MultiReviewScreen,
    MultiUploadHostScreen,
    MultiSummaryScreen,
)
from mangadot_app.gui.upload_progress_screen import UploadProgressScreen
from mangadot_app.gui.widgets import FlowLayout, SeriesSwitcherBar


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication([])
    return app


def _touch_cbz(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"PK\x05\x06" + b"\x00" * 18)


class FolderClassificationTests(unittest.TestCase):
    def test_single_flat_folder_returns_single(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solo Leveling"
            _touch_cbz(root / "ch001.cbz")
            _touch_cbz(root / "ch002.cbz")

            res = parser_mod.classify_folder_drop([str(root)])
            self.assertEqual(res["mode"], "single")
            self.assertEqual(os.path.normpath(res["folder"]), os.path.normpath(str(root)))

    def test_multiple_folders_returns_multi_without_ambiguity(self):
        with tempfile.TemporaryDirectory() as tmp:
            s1 = Path(tmp) / "Series B"
            s2 = Path(tmp) / "Series A"
            _touch_cbz(s1 / "ch001.cbz")
            _touch_cbz(s2 / "ch001.cbz")

            res = parser_mod.classify_folder_drop([str(s1), str(s2)])
            self.assertEqual(res["mode"], "multi")
            self.assertEqual(
                [os.path.basename(p) for p in res["series_folders"]],
                ["Series A", "Series B"],
            )

    def test_parent_with_group_subfolders_is_ambiguous_suggesting_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "My Manga"
            _touch_cbz(root / "Asura Scans" / "ch001.cbz")
            _touch_cbz(root / "Flame Scans" / "ch002.cbz")
            _touch_cbz(root / "optimized" / "ch001.cbz")
            _touch_cbz(root / "compressed" / "ch001.cbz")
            _touch_cbz(root / ".hidden" / "ch001.cbz")

            res = parser_mod.classify_folder_drop([str(root)])
            self.assertEqual(res["mode"], "ambiguous")
            self.assertEqual(res["suggested"], "group")
            names = [n for n, _p, _c in res["subfolders"]]
            self.assertEqual(names, ["Asura Scans", "Flame Scans"])

    def test_parent_with_nested_series_subfolders_suggests_series(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Downloads"
            _touch_cbz(root / "Solo Leveling" / "Asura Scans" / "ch001.cbz")
            _touch_cbz(root / "Overgeared" / "EN" / "ch001.cbz")
            _touch_cbz(root / "Overgeared" / "EN" / "ch002.cbz")

            res = parser_mod.classify_folder_drop([str(root)])
            self.assertEqual(res["mode"], "ambiguous")
            self.assertTrue(res["has_nested_subfolders"])
            self.assertEqual(res["suggested"], "series")
            counts = {n: c for n, _p, c in res["subfolders"]}
            self.assertEqual(counts, {"Overgeared": 2, "Solo Leveling": 1})

    def test_files_only_returns_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "ch001.cbz"
            _touch_cbz(f)
            res = parser_mod.classify_folder_drop([str(f)])
            self.assertEqual(res["mode"], "invalid")


class PickerDragDropAndMultiSeriesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def _drop_paths(self, widget, paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        pos = QPointF(20, 20)
        enter = QDragEnterEvent(pos.toPoint(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        widget.dragEnterEvent(enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        widget.dropEvent(drop)
        self.assertTrue(drop.isAccepted())

    def test_single_folder_drop_populates_selected_folder_and_keeps_bar_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            series = Path(tmp) / "Cool Manga"
            _touch_cbz(series / "ch001.cbz")

            picker = PickerScreen(session=None, username="tester")
            self.assertTrue(picker.acceptDrops())
            self._drop_paths(picker, [series])

            self.assertFalse(picker.series_bar.isVisible())
            self.assertEqual(os.path.normpath(picker._selected_folder), os.path.normpath(str(series)))
            self.assertEqual(os.path.normpath(picker.folder_label.text()), os.path.normpath(str(series)))
            picker.stop_background_work()
            picker.deleteLater()

    def test_ambiguous_parent_drop_prompts_and_respects_group_vs_series_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / "Library"
            _touch_cbz(parent / "Series One [ES]" / "ch001.cbz")
            _touch_cbz(parent / "Series Two" / "vol01.cbz")

            picker = PickerScreen(session=None, username="tester")

            with mock.patch("mangadot_app.gui.picker_screen.prompt_folder_structure_choice", return_value="group") as p_mock:
                self._drop_paths(picker, [parent])
                p_mock.assert_called_once()
                self.assertFalse(picker.series_bar.isVisible())
                self.assertEqual(os.path.normpath(picker._selected_folder), os.path.normpath(str(parent)))

            with mock.patch("mangadot_app.gui.picker_screen.prompt_folder_structure_choice", return_value="series") as p_mock:
                self._drop_paths(picker, [parent])
                p_mock.assert_called_once()
                self.assertEqual(len(picker._series_jobs), 2)
                self.assertFalse(picker.series_bar.isHidden())

            picker.stop_background_work()
            picker.deleteLater()

    def test_multi_series_per_series_upload_type_language_and_global_settings_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            s1 = Path(tmp) / "Alpha Manga"
            s2 = Path(tmp) / "es" / "Beta Manga"
            _touch_cbz(s1 / "ch001.cbz")
            _touch_cbz(s2 / "vol01.cbz")

            picker = PickerScreen(session=None, username="tester")
            # Drop 2 folders directly -> no prompt
            with mock.patch("mangadot_app.gui.picker_screen.prompt_folder_structure_choice") as p_mock:
                self._drop_paths(picker, [s1, s2])
                p_mock.assert_not_called()

            self.assertEqual(len(picker._series_jobs), 2)
            self.assertEqual(picker._series_jobs[0].language, "en")
            self.assertEqual(picker._series_jobs[1].language, "es")

            # Series 1: set Upload as = volume, language = ja, match manga ID 101
            idx_vol = picker.upload_type_combo.findText("volume")
            picker.upload_type_combo.setCurrentIndex(idx_vol)
            picker._apply_lang_code("ja")
            picker._on_lang_changed()
            item1 = QListWidgetItem("Alpha Manga")
            item1.setData(Qt.UserRole, {"id": 101, "title": "Alpha Manga"})
            picker._on_manga_selected(item1)

            # Switch to Series 2 -> confirm Upload as is still chapter & language is es
            picker._on_series_chip_selected(1)
            self.assertEqual(picker.upload_type_combo.currentText(), "chapter")
            self.assertEqual(picker._current_lang_code(), "es")
            item2 = QListWidgetItem("Beta Manga")
            item2.setData(Qt.UserRole, {"id": 202, "title": "Beta Manga"})
            picker._on_manga_selected(item2)

            # Switch back to Series 1 -> confirm volume + ja preserved
            picker._on_series_chip_selected(0)
            self.assertEqual(picker.upload_type_combo.currentText(), "volume")
            self.assertEqual(picker._current_lang_code(), "ja")

            # Global settings apply to whole queue
            picker.thread_spinner.setValue(4)
            picker.timeout_spinner.setValue(75)
            picker.skip_verify_cb.setChecked(True)
            picker.radio_preset.setChecked(True)

            emitted = []
            picker.multi_picker_finished.connect(lambda *args: emitted.append(args))
            picker._on_continue()

            self.assertEqual(len(emitted), 1)
            jobs, threads, naming, _regex, _strip, timeout, skip_verify = emitted[0]
            self.assertEqual([j.manga_id for j in jobs], [101, 202])
            self.assertEqual([j.upload_type for j in jobs], ["volume", "chapter"])
            self.assertEqual([j.language for j in jobs], ["ja", "es"])
            self.assertEqual(threads, 4)
            self.assertEqual(naming, "preset")
            self.assertEqual(timeout, 75)
            self.assertTrue(skip_verify)

            picker.stop_background_work()
            picker.deleteLater()


class MultiSeriesWizardAndQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_multi_attribution_apply_all_and_review_reordering(self):
        with tempfile.TemporaryDirectory() as tmp:
            s1 = Path(tmp) / "First Series"
            s2 = Path(tmp) / "Second Series"
            _touch_cbz(s1 / "ch001.cbz")
            _touch_cbz(s2 / "ch001.cbz")

            f1 = {
                "filename": "ch001.cbz",
                "filepath": str(s1 / "ch001.cbz"),
                "number": 1.0,
                "title": "Chapter 1",
                "size": 100,
                "candidates": [("Preset", "Chapter 1")],
                "language": "en",
                "groups": [],
            }
            f2 = {
                "filename": "ch001.cbz",
                "filepath": str(s2 / "ch001.cbz"),
                "number": 1.0,
                "title": "Chapter 1",
                "size": 120,
                "candidates": [("Preset", "Chapter 1")],
                "language": "ja",
                "groups": [],
            }

            j1 = SeriesJob(folder=str(s1), display_name="First Series", manga_id=10, manga_title="First", language="en", scanned_files=[f1], review_files=[f1])
            j2 = SeriesJob(folder=str(s2), display_name="Second Series", manga_id=20, manga_title="Second", language="ja", scanned_files=[f2], review_files=[f2])

            attr = MultiAttributionScreen(session=None, jobs=[j1, j2])
            scr0 = attr._screens[0]
            scr0.individual_radio.setChecked(True)
            scr0.scanlator_input.setText("SoloUploader")
            # Copy uniform credit to Series 2 directly
            self.assertTrue(attr._screens[1].apply_uniform_attribution_from(scr0))

            collected = []
            attr.configs_finished.connect(lambda js: collected.append(js))
            attr._on_continue()
            self.assertEqual(len(collected), 1)
            self.assertEqual(j1.group_config["scanlator_name"], "SoloUploader")
            self.assertEqual(j2.group_config["scanlator_name"], "SoloUploader")
            attr.stop_background_work()
            attr.deleteLater()

            # Now test Review reordering swaps exact emission order
            review = MultiReviewScreen(jobs=[j1, j2], session=None)
            review._on_move_requested(0, 1)  # swap j1 to second, j2 to first
            ordered_out = []
            review.review_finished.connect(lambda js: ordered_out.append(js))
            review._on_proceed()
            self.assertEqual(len(ordered_out), 1)
            self.assertEqual([j.manga_id for j in ordered_out[0]], [20, 10])
            review.stop_background_work()
            review.deleteLater()

    def test_sequential_upload_queue_continues_past_non_auth_failure_and_serializes_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            s1 = Path(tmp) / "QueueA"
            s2 = Path(tmp) / "QueueB"
            _touch_cbz(s1 / "ch001.cbz")
            _touch_cbz(s1 / "ch002.cbz")
            _touch_cbz(s2 / "ch001.cbz")

            f1a = {"filename": "ch001.cbz", "filepath": str(s1 / "ch001.cbz"), "number": 1.0, "title": "Ch 1", "size": 50, "language": "en"}
            f1b = {"filename": "ch002.cbz", "filepath": str(s1 / "ch002.cbz"), "number": 2.0, "title": "Ch 2", "size": 50, "language": "en"}
            f2a = {"filename": "ch001.cbz", "filepath": str(s2 / "ch001.cbz"), "number": 1.0, "title": "Ch 1", "size": 60, "language": "ja"}

            gc = {"is_group_upload": False, "group_ids": [], "scanlator_name": "Me", "group_name": "Me"}
            j1 = SeriesJob(folder=str(s1), display_name="QueueA", manga_id=101, manga_title="QueueA", language="en", group_config=gc, review_files=[f1a, f1b])
            j2 = SeriesJob(folder=str(s2), display_name="QueueB", manga_id=202, manga_title="QueueB", language="ja", group_config=gc, review_files=[f2a])

            # Roundtrip serialization check
            restored = SeriesJob.from_queue_entry(j1.to_queue_entry())
            self.assertEqual(restored.manga_id, 101)
            self.assertEqual(len(restored.review_files), 2)

            launch_order = []

            def fake_start_upload(screen_self, files=None, already_done_files=None):
                launch_order.append(screen_self.manga_id)
                screen_self._upload_start = 0.0
                screen_self._status_by_filename = {f["filename"]: "success" for f in files}
                if screen_self.manga_id == 101:
                    screen_self._finish_upload_after_flush({"ch002.cbz"}, False, {"ch002.cbz": "timeout"})
                else:
                    screen_self._finish_upload_after_flush(set(), False, {})

            with mock.patch.object(UploadProgressScreen, "_start_upload", fake_start_upload), \
                 mock.patch("mangadot_app.uploader.write_failed_log", return_value=None) as log_mock, \
                 mock.patch.object(config_mod, "clear_paused_upload") as clear_mock:
                host = MultiUploadHostScreen([j1, j2], session=None, threads=2, verify_timeout=10, skip_verification=False)
                completed_events = []
                finished_queue = []
                host.series_completed.connect(lambda j: completed_events.append(j.manga_id))
                host.queue_finished.connect(lambda js: finished_queue.append(js))

                for _ in range(30):
                    self.app.processEvents()
                    if finished_queue:
                        break

                self.assertEqual(launch_order, [101, 202])
                self.assertEqual(completed_events, [101, 202])
                self.assertEqual(len(finished_queue), 1)
                self.assertEqual(j1.status, "partial")
                self.assertEqual(j1.failed_set, {"ch002.cbz"})
                self.assertEqual(j2.status, "done")
                self.assertEqual(j2.failed_set, set())
                log_mock.assert_called_once()
                self.assertTrue(clear_mock.called)

                summary = MultiSummaryScreen(finished_queue[0], username="tester")
                self.assertEqual(len(summary._screens), 2)
                summary.stop_background_work()
                summary.deleteLater()
                host.stop_background_work()
                host.deleteLater()

    def test_series_switcher_bar_uses_flow_layout_and_reuses_chips(self):
        bar = SeriesSwitcherBar(title="Queue", reorderable=True, removable=True, show_add_button=True)
        self.assertIsInstance(bar._strip_layout, FlowLayout)
        self.assertEqual(bar._move_left_btn.text(), "\u25c0")
        self.assertEqual(bar._move_right_btn.text(), "\u25b6")
        self.assertEqual(bar._move_left_btn.objectName(), "seriesMoveBtn")
        self.assertEqual(bar._move_right_btn.objectName(), "seriesMoveBtn")
        self.assertIn("QPushButton#seriesMoveBtn { padding: 0px;", bar.styleSheet())
        from PySide6.QtWidgets import QStyle, QStyleOptionButton
        bar.resize(720, 120)
        bar.ensurePolished()
        opt = QStyleOptionButton()
        bar._move_right_btn.initStyleOption(opt)
        cr = bar._move_right_btn.style().subElementRect(QStyle.SE_PushButtonContents, opt, bar._move_right_btn)
        self.assertGreaterEqual(cr.width(), 24)
        self.assertGreaterEqual(cr.height(), 18)
        bar.set_series([
            {"title": "Alpha", "subtitle": "Ch · en", "state": "ready"},
            {"title": "Beta", "subtitle": "Ch · en", "state": "pending"},
        ], active_index=0)
        self.assertEqual(len(bar._chip_buttons), 2)
        first_ids = [id(b) for b in bar._chip_buttons]
        self.assertIn("1. Alpha", bar._chip_buttons[0].text())

        bar.set_series([
            {"title": "Alpha Updated", "subtitle": "Ch · en", "state": "done"},
            {"title": "Beta", "subtitle": "Ch · en", "state": "uploading"},
        ], active_index=1)
        self.assertEqual([id(b) for b in bar._chip_buttons], first_ids)
        self.assertTrue(bar._chip_buttons[1].isChecked())
        bar.deleteLater()

    def test_group_config_assigned_pills_hidden_when_empty_and_below_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch_cbz(root / "ch001.cbz")
            screen = GroupConfigScreen(session=None, directory=str(root))
            self.assertFalse(hasattr(screen, "pills_scroll"))
            self.assertIsInstance(screen.pills_layout, FlowLayout)
            self.assertTrue(screen.assigned_section.isHidden())

            # Assigned section sits directly inside right column layout below search_results_list.
            parent_layout = screen.assigned_section.parentWidget().layout()
            idx_results = parent_layout.indexOf(screen.search_results_list)
            idx_assigned = parent_layout.indexOf(screen.assigned_section)
            self.assertGreater(idx_assigned, idx_results)

            screen._apply_group_choice_to_target({"id": 1026, "name": "Asura"})
            self.assertFalse(screen.assigned_section.isHidden())
            screen._on_clear_fallback_groups()
            self.assertTrue(screen.assigned_section.isHidden())
            screen.stop_background_work()
            screen.deleteLater()


if __name__ == "__main__":
    unittest.main()
