"""Multi-series wizard host containers wrapping existing per-series screens.

Reuses GroupConfigScreen, SubsetPickerScreen, TitleReviewScreen,
UploadProgressScreen, and SummaryScreen inside a persistent SeriesSwitcherBar
+ QStackedWidget layout so single-series behavior stays untouched while
supporting N series end-to-end.
"""
from html import escape
import os

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QStackedWidget,
    QMessageBox, QFrame
)

from .. import config as config_mod
from .. import parser as parser_mod
from .. import uploader
from .. import util
from .group_config_dialog import GroupConfigScreen
from .subset_picker_screen import SubsetPickerScreen
from .title_review_screen import TitleReviewScreen
from .upload_progress_screen import UploadProgressScreen
from .summary_screen import SummaryScreen
from .widgets import (
    SeriesSwitcherBar, FooterBar, Card, StatCard, heading, hint_label,
    action_button, back_button, continue_button, ResponsiveRow,
)
from .theme import Color


def _stop_screens(screens):
    for screen in screens:
        if screen is not None and hasattr(screen, "stop_background_work"):
            screen.stop_background_work()


class MultiAttributionScreen(QWidget):
    """Wraps per-series GroupConfigScreens with a top switcher & apply-all shortcut."""

    configs_finished = Signal(list)
    back_requested = Signal()

    def __init__(self, session, jobs, parent=None):
        super().__init__(parent)
        self.session = session
        self.jobs = list(jobs)
        self._screens = []
        self._active_index = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        header_wrap = QWidget()
        hw = QVBoxLayout(header_wrap)
        hw.setContentsMargins(14, 10, 14, 0)
        hw.setSpacing(8)

        self.series_bar = SeriesSwitcherBar(
            title="Series attribution",
            reorderable=False,
            removable=False,
            show_add_button=False,
        )
        self.series_bar.series_selected.connect(self._on_series_selected)
        hw.addWidget(self.series_bar)

        shortcut_row = ResponsiveRow(spacing=8)
        self._shortcut_hint = hint_label(
            "Configure credit per series above, or copy the current series's uniform credit to the rest."
        )
        shortcut_row.addWidget(self._shortcut_hint, 1)
        self.apply_all_btn = action_button(
            "Apply current credit to all other series", "secondary", "people",
            "Copies this series's Individual scanlator or Uniform Group selection to every other series"
        )
        self.apply_all_btn.clicked.connect(self._on_apply_all_clicked)
        shortcut_row.addWidget(self.apply_all_btn)
        hw.addWidget(shortcut_row)
        root.addWidget(header_wrap)

        self.stack = QStackedWidget()
        for job in self.jobs:
            scr = GroupConfigScreen(self.session, job.folder, upload_type=job.upload_type)
            scr.set_footer_visible(False)
            self._screens.append(scr)
            self.stack.addWidget(scr)
        root.addWidget(self.stack, 1)

        footer_wrap = QWidget()
        fw = QHBoxLayout(footer_wrap)
        fw.setContentsMargins(14, 0, 14, 10)
        self.footer = FooterBar("Next: scan chapters and review titles across your queued series.")
        self.back_button = back_button()
        self.back_button.clicked.connect(self._on_back)
        self.footer.add_left(self.back_button)
        self.continue_button = continue_button()
        self.continue_button.clicked.connect(self._on_continue)
        self.footer.addWidget(self.continue_button)
        fw.addWidget(self.footer)
        root.addWidget(footer_wrap)

        self._refresh_bar()

    def _on_series_selected(self, idx: int):
        if 0 <= idx < len(self._screens):
            self._active_index = idx
            self.stack.setCurrentWidget(self._screens[idx])
            self._refresh_bar()

    def _refresh_bar(self):
        items = []
        ready = 0
        for job, scr in zip(self.jobs, self._screens):
            ok = scr.has_ready_attribution()
            if ok:
                ready += 1
            items.append({
                "title": job.target_label,
                "subtitle": f"{'Vol' if job.upload_type == 'volume' else 'Ch'} \u00b7 {job.language}",
                "state": "ready" if ok else "pending",
                "tooltip": job.folder,
            })
        self.series_bar.set_series(
            items,
            active_index=self._active_index,
            summary_text=f"{len(self.jobs)} series \u00b7 {ready}/{len(self.jobs)} attributed",
        )

    def _on_apply_all_clicked(self):
        if not (0 <= self._active_index < len(self._screens)):
            return
        src = self._screens[self._active_index]
        applied = 0
        for i, scr in enumerate(self._screens):
            if i == self._active_index:
                continue
            if scr.apply_uniform_attribution_from(src):
                applied += 1
        self._refresh_bar()
        if applied == 0:
            QMessageBox.information(
                self, "Nothing to copy",
                "Select an individual scanlator name or a uniform group on the current series first."
            )
        else:
            QMessageBox.information(
                self, "Applied",
                f"Applied current attribution to {applied} other series."
            )

    def _on_back(self):
        self.stop_background_work()
        self.back_requested.emit()

    def _on_continue(self):
        total = len(self.jobs)
        collected = []
        for idx, (job, scr) in enumerate(zip(self.jobs, self._screens)):
            self._on_series_selected(idx)
            prefix = f"[{idx + 1}/{total}: {job.target_label}] "
            cfg = scr.collect_and_validate_config(series_prefix=prefix)
            if cfg is None:
                self._refresh_bar()
                return
            collected.append(cfg)
        for job, cfg in zip(self.jobs, collected):
            job.group_config = cfg
        self.stop_background_work()
        self.configs_finished.emit(self.jobs)

    def apply_theme_colors(self):
        self.series_bar.apply_theme_colors()

    def stop_background_work(self):
        _stop_screens(self._screens)


class MultiSubsetScreen(QWidget):
    """Wraps per-series SubsetPickerScreens under a persistent SeriesSwitcherBar."""

    selection_finished = Signal(list)
    back_requested = Signal()

    def __init__(self, jobs, parent=None):
        super().__init__(parent)
        self.jobs = list(jobs)
        self._screens = []
        self._active_index = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        bar_wrap = QWidget()
        bw = QVBoxLayout(bar_wrap)
        bw.setContentsMargins(14, 10, 14, 0)
        self.series_bar = SeriesSwitcherBar(title="Choose files per series")
        self.series_bar.series_selected.connect(self._on_series_selected)
        bw.addWidget(self.series_bar)
        root.addWidget(bar_wrap)

        self.stack = QStackedWidget()
        for job in self.jobs:
            scr = SubsetPickerScreen(job.scanned_files, upload_type=job.upload_type)
            scr.set_footer_visible(False)
            self._screens.append(scr)
            self.stack.addWidget(scr)
        root.addWidget(self.stack, 1)

        footer_wrap = QWidget()
        fw = QHBoxLayout(footer_wrap)
        fw.setContentsMargins(14, 0, 14, 10)
        self.footer = FooterBar("Next: review titles, covers, and upload order.")
        self.back_button = back_button()
        self.back_button.clicked.connect(self._on_back)
        self.footer.add_left(self.back_button)
        self.continue_button = continue_button()
        self.continue_button.clicked.connect(self._on_continue)
        self.footer.addWidget(self.continue_button)
        fw.addWidget(self.footer)
        root.addWidget(footer_wrap)

        self._refresh_bar()

    def _on_series_selected(self, idx: int):
        if 0 <= idx < len(self._screens):
            self._active_index = idx
            self.stack.setCurrentWidget(self._screens[idx])
            self.series_bar.set_active_index(idx)

    def _refresh_bar(self):
        items = [
            {
                "title": job.target_label,
                "subtitle": f"{len(job.scanned_files)} file{'s' if len(job.scanned_files) != 1 else ''}",
                "state": "ready",
                "tooltip": job.folder,
            }
            for job in self.jobs
        ]
        self.series_bar.set_series(
            items,
            active_index=self._active_index,
            summary_text=f"{len(self.jobs)} series · select a series to trim its range",
        )

    def _on_back(self):
        self.stop_background_work()
        self.back_requested.emit()

    def _on_continue(self):
        chosen_per_job = []
        for idx, (_job, scr) in enumerate(zip(self.jobs, self._screens)):
            selected = scr.collect_selected_files()
            if selected is None:
                self._on_series_selected(idx)
                return
            chosen_per_job.append(selected)
        for job, selected in zip(self.jobs, chosen_per_job):
            job.scanned_files = selected
        self.selection_finished.emit(self.jobs)

    def apply_theme_colors(self):
        self.series_bar.apply_theme_colors()

    def stop_background_work(self):
        _stop_screens(self._screens)


class MultiReviewScreen(QWidget):
    """Wraps per-series TitleReviewScreens + lets the user set exact series upload order."""

    review_finished = Signal(list)
    back_requested = Signal()

    def __init__(self, jobs, session=None, preview_only=False, parent=None):
        super().__init__(parent)
        self.session = session
        self.preview_only = preview_only
        self.jobs = list(jobs)
        self._screens = []
        self._active_index = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        bar_wrap = QWidget()
        bw = QVBoxLayout(bar_wrap)
        bw.setContentsMargins(14, 10, 14, 0)
        self.series_bar = SeriesSwitcherBar(
            title="Review series & upload order",
            reorderable=True,
            removable=True,
        )
        self.series_bar.series_selected.connect(self._on_series_selected)
        self.series_bar.move_requested.connect(self._on_move_requested)
        self.series_bar.remove_requested.connect(self._on_remove_requested)
        bw.addWidget(self.series_bar)
        root.addWidget(bar_wrap)

        self.stack = QStackedWidget()
        for job in self.jobs:
            gc = job.group_config or {}
            group_label = gc.get("group_name", "-")
            scr = TitleReviewScreen(
                job.review_files or job.scanned_files,
                upload_type=job.upload_type,
                group_label=group_label,
                session=self.session,
                preview_only=self.preview_only,
                manga_id=job.manga_id,
                language=job.language,
            )
            scr.set_footer_visible(False)
            self._screens.append(scr)
            self.stack.addWidget(scr)
        root.addWidget(self.stack, 1)

        footer_wrap = QWidget()
        fw = QHBoxLayout(footer_wrap)
        fw.setContentsMargins(14, 0, 14, 10)
        self.footer = FooterBar(
            "Series upload one after another in the exact order shown above."
        )
        if not self.preview_only:
            self.back_button = back_button()
            self.back_button.setAutoDefault(False)
            self.back_button.clicked.connect(self.back_requested.emit)
            self.footer.add_left(self.back_button)

        if self.preview_only:
            self.proceed_button = action_button("Done", "primary", "check")
            self.proceed_button.setMinimumWidth(120)
            self.proceed_button.clicked.connect(lambda: self.review_finished.emit(self.jobs))
        else:
            self.proceed_button = continue_button("Proceed with upload", "upload")
            self.proceed_button.clicked.connect(self._on_proceed)
        self.footer.addWidget(self.proceed_button)
        fw.addWidget(self.footer)
        root.addWidget(footer_wrap)

        self._refresh_bar()

    def _on_series_selected(self, idx: int):
        if 0 <= idx < len(self._screens):
            self._active_index = idx
            self.stack.setCurrentWidget(self._screens[idx])
            self.series_bar.set_active_index(idx)

    def _on_move_requested(self, from_idx: int, to_idx: int):
        if not (0 <= from_idx < len(self.jobs) and 0 <= to_idx < len(self.jobs)):
            return
        job = self.jobs.pop(from_idx)
        scr = self._screens.pop(from_idx)
        self.jobs.insert(to_idx, job)
        self._screens.insert(to_idx, scr)
        self._active_index = to_idx
        self.stack.setCurrentWidget(scr)
        self._refresh_bar()

    def _on_remove_requested(self, idx: int):
        if len(self.jobs) <= 1 or not (0 <= idx < len(self.jobs)):
            return
        self.jobs.pop(idx)
        scr = self._screens.pop(idx)
        if hasattr(scr, "stop_background_work"):
            scr.stop_background_work()
        self.stack.removeWidget(scr)
        scr.deleteLater()
        self._active_index = min(self._active_index, len(self.jobs) - 1)
        self.stack.setCurrentWidget(self._screens[self._active_index])
        self._refresh_bar()

    def _refresh_bar(self):
        items = []
        total_files = 0
        for job, scr in zip(self.jobs, self._screens):
            cnt = len(scr.files)
            total_files += cnt
            items.append({
                "title": job.target_label,
                "subtitle": f"{cnt} {'vol' if job.upload_type == 'volume' else 'ch'} \u00b7 {job.language}",
                "state": "ready" if cnt > 0 else "pending",
                "tooltip": job.folder,
            })
        self.series_bar.set_series(
            items,
            active_index=self._active_index,
            summary_text=f"{len(self.jobs)} series \u00b7 {total_files} file(s) total \u00b7 use \u25c0 \u25b6 to reorder",
        )
        if not self.preview_only:
            self.proceed_button.setText(f"Proceed with upload ({len(self.jobs)} series)")

    def _on_proceed(self):
        total = len(self.jobs)
        for idx, (job, scr) in enumerate(zip(self.jobs, self._screens)):
            prefix = f"[{idx + 1}/{total}: {job.target_label}] "
            validated = scr.collect_and_validate_files(series_prefix=prefix)
            if validated is None:
                self._on_series_selected(idx)
                return
            job.review_files = list(validated)
            job.stitch_spreads = getattr(scr, "stitch_spreads", False)
            job.auto_volume_cover = bool(getattr(scr, "auto_volume_cover", False))
        self.review_finished.emit(list(self.jobs))

    def apply_theme_colors(self):
        self.series_bar.apply_theme_colors()

    def stop_background_work(self):
        _stop_screens(self._screens)


class _QueuedSeriesPlaceholder(QWidget):
    """Clean placeholder displayed when inspecting a not-yet-started queued series."""

    def __init__(self, job, position: int, total: int, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 12)
        outer.setSpacing(12)
        card = Card()
        card.layout().setSpacing(8)
        card.addWidget(heading(
            f"Queued ({position}/{total}): {escape(job.target_label)}",
            f"{len(job.review_files)} {'volume' if job.upload_type == 'volume' else 'chapter'}(s) "
            f"scheduled to upload automatically when earlier series finish.",
            glyph="clock",
        ))
        card.addWidget(hint_label(f"Folder: {job.folder}"))
        card.layout().addStretch(1)
        outer.addWidget(card)
        outer.addStretch(1)

    def stop_background_work(self):
        pass


class MultiUploadHostScreen(QWidget):
    """Runs queued series one at a time in order without stopping between series."""

    queue_finished = Signal(list)  # emits list[SeriesJob]
    auth_recovered = Signal(object, str, object, str)
    series_completed = Signal(object)  # emits SeriesJob immediately after each series finishes
    back_requested = Signal()  # cancelled with Back before anything was uploaded

    def __init__(self, jobs, session, threads: int, verify_timeout: int,
                 skip_verification: bool, current_user_id=None,
                 start_index: int = 0, resumed_first_state=None, parent=None):
        super().__init__(parent)
        self.jobs = list(jobs)
        self.session = session
        self.threads = threads
        self.verify_timeout = verify_timeout
        self.skip_verification = skip_verification
        self.current_user_id = current_user_id
        self._current_index = start_index
        self._resumed_first_state = resumed_first_state
        self.run_id = (resumed_first_state or {}).get("run") or config_mod.new_run()    # one saved upload for the whole queue
        config_mod.claim_run(self.run_id)
        self._user_clicked_tab = False
        self._screens = {}  # index -> QWidget (UploadProgressScreen or placeholder)
        self._stopped = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        bar_wrap = QWidget()
        bw = QVBoxLayout(bar_wrap)
        bw.setContentsMargins(14, 10, 14, 0)
        self.series_bar = SeriesSwitcherBar(title="Multi-series queue")
        self.series_bar.series_selected.connect(self._on_chip_clicked)
        bw.addWidget(self.series_bar)
        root.addWidget(bar_wrap)

        self.stack = QStackedWidget()
        for idx, job in enumerate(self.jobs):
            placeholder = _QueuedSeriesPlaceholder(job, idx + 1, len(self.jobs))
            self._screens[idx] = placeholder
            self.stack.addWidget(placeholder)
        root.addWidget(self.stack, 1)

        self._refresh_bar()
        QTimer.singleShot(0, lambda: self._start_series(self._current_index))

    def _on_chip_clicked(self, idx: int):
        if idx in self._screens:
            self._user_clicked_tab = True
            self.stack.setCurrentWidget(self._screens[idx])
            self.series_bar.set_active_index(idx)

    def _build_queue_context(self):
        return {
            "current_index": self._current_index,
            "threads": self.threads,
            "verify_timeout": self.verify_timeout,
            "skip_verification": self.skip_verification,
            "series_jobs": [j.to_queue_entry() for j in self.jobs],
        }

    def _persist_checkpoint_for_index(self, idx: int):
        if idx < 0 or idx >= len(self.jobs):
            return
        job = self.jobs[idx]
        gc = job.group_config or {}
        files = list(job.review_files or [])
        per_file_group_map, per_file_scanlator_map, per_file_language_map = parser_mod.build_upload_routing_maps(
            files, gc.get("per_file_group_map"), job.per_file_language_map or {}
        )
        batch_cfg = {
            "manga_id": job.manga_id,
            "manga_title": job.manga_title or job.display_name,
            "group_ids": gc.get("group_ids") or [],
            "upload_type": job.upload_type,
            "language": job.language,
            "scanlator_name": gc.get("scanlator_name"),
            "thread_count": self.threads,
            "per_file_group_map": per_file_group_map,
            "per_file_scanlator_map": per_file_scanlator_map,
            "per_file_language_map": per_file_language_map,
            "verify_timeout": self.verify_timeout,
            "current_user_id": self.current_user_id,
            "is_group_upload": gc.get("is_group_upload"),
            "skip_verification": self.skip_verification,
            "stitch_spreads": job.stitch_spreads,
            "auto_volume_cover": bool(job.auto_volume_cover),
            "queue_state": self._build_queue_context(),
        }
        checkpoint_files = [
            {
                "filename": f["filename"],
                "filepath": f["filepath"],
                "number": f["number"],
                "title": f.get("title"),
                "size": f["size"],
                "upload_location": None,
                "offset": 0,
                "fully_uploaded": False,
            }
            for f in files
        ]
        config_mod.save_paused_upload(batch_cfg, checkpoint_files, completed_files=[], run=self.run_id)

    def _start_series(self, idx: int):
        if self._stopped or idx >= len(self.jobs):
            config_mod.clear_paused_upload(self.run_id)
            self.queue_finished.emit(self.jobs)
            return

        self._current_index = idx
        job = self.jobs[idx]
        job.status = "uploading"
        gc = job.group_config or {}
        files = list(job.review_files or [])

        per_file_group_map, per_file_scanlator_map, per_file_language_map = parser_mod.build_upload_routing_maps(
            files, gc.get("per_file_group_map"), job.per_file_language_map or {}
        )
        job.last_per_file_group_map = per_file_group_map
        job.last_per_file_scanlator_map = per_file_scanlator_map
        job.last_per_file_language_map = per_file_language_map

        if self._resumed_first_state is not None:
            screen = UploadProgressScreen.for_resume(
                self._resumed_first_state,
                self.session,
                queue_auto_advance=True,
                queue_context=self._build_queue_context,
            )
            self._resumed_first_state = None
        else:
            self._persist_checkpoint_for_index(idx)
            screen = UploadProgressScreen(
                files,
                self.session,
                job.manga_id,
                gc.get("group_ids") or [],
                job.upload_type,
                job.language,
                gc.get("scanlator_name"),
                self.threads,
                per_file_group_map=per_file_group_map,
                verify_timeout=self.verify_timeout,
                current_user_id=self.current_user_id,
                is_group_upload=gc.get("is_group_upload"),
                per_file_scanlator_map=per_file_scanlator_map,
                per_file_language_map=per_file_language_map,
                manga_title=job.target_label,
                skip_verification=self.skip_verification,
                stitch_spreads=job.stitch_spreads,
                auto_volume_cover=job.auto_volume_cover,
                queue_auto_advance=True,
                queue_context=self._build_queue_context,
                run_id=self.run_id,
            )

        screen.back_requested.connect(self._on_child_back)
        screen.upload_finished.connect(
            lambda failed_set, elapsed, _i=idx: self._on_series_finished(_i, failed_set, elapsed)
        )
        screen.queue_paused.connect(
            lambda failed_set, elapsed, _i=idx: self._on_series_paused(_i, failed_set, elapsed)
        )
        screen.queue_resumed.connect(
            lambda _i=idx: self._on_series_resumed(_i)
        )
        screen.queue_cancelled.connect(
            lambda failed_set, elapsed, _i=idx: self._on_series_cancelled(_i, failed_set, elapsed)
        )
        if hasattr(screen, "auth_recovered"):
            screen.auth_recovered.connect(self._on_child_auth_recovered)

        old = self._screens.get(idx)
        stack_pos = self.stack.indexOf(old) if old is not None else -1
        if stack_pos >= 0:
            self.stack.insertWidget(stack_pos, screen)
            self.stack.removeWidget(old)
            old.deleteLater()
        else:
            self.stack.addWidget(screen)
        self._screens[idx] = screen
        self.stack.setCurrentWidget(screen)
        self._refresh_bar(active_index=idx)

    def _on_child_auth_recovered(self, session, username, user_id, auth_label):
        self.session = session
        if user_id is not None:
            self.current_user_id = user_id
        self.auth_recovered.emit(session, username, user_id, auth_label)

    def _on_series_finished(self, idx: int, failed_set, elapsed: float):
        if self._stopped or not (0 <= idx < len(self.jobs)):
            return
        job = self.jobs[idx]
        if job.status in ("paused", "cancelled"):
            # User paused or cancelled first and later clicked Done manually.
            self._stop_queue(idx, failed_set, elapsed)
            return

        job.failed_set = set(failed_set or ())
        job.elapsed = float(elapsed or 0.0)
        total = len(job.review_files or [])
        if not job.failed_set:
            job.status = "done"
        elif len(job.failed_set) < total:
            job.status = "partial"
        else:
            job.status = "failed"

        self.series_completed.emit(job)
        self._refresh_bar()

        next_idx = idx + 1
        if next_idx < len(self.jobs):
            QTimer.singleShot(0, lambda: self._start_series(next_idx))
        else:
            config_mod.clear_paused_upload(self.run_id)
            config_mod.release_run(self.run_id)
            self.queue_finished.emit(self.jobs)

    def _stop_queue(self, idx, failed_set, elapsed):
        """The queue ends here: the series that come after this one were not uploaded."""
        job = self.jobs[idx]
        saved = job.status == "paused"
        job.failed_set = set(failed_set or ())
        job.elapsed = float(elapsed or 0.0)
        job.saved_set = set(getattr(self._screens.get(idx), "saved_filenames", ()))
        for later in self.jobs[idx + 1:]:
            later.failed_set = {f["filename"] for f in later.review_files or []}
            later.saved_set = set(later.failed_set) if saved else set()
        self.series_completed.emit(job)
        config_mod.release_run(self.run_id)
        self.queue_finished.emit(self.jobs)

    def _on_child_back(self):
        """Back on the upload itself. Its summary, or the review when nothing was uploaded."""
        idx = self._current_index
        job, screen = self.jobs[idx], self._screens[idx]
        failed = set(screen._final_failed_set)
        if job.status not in ("paused", "cancelled"):
            job.status = "cancelled"
        if job.status == "cancelled" and idx == 0 and len(failed) >= len(job.review_files or []):
            config_mod.release_run(self.run_id)
            self.back_requested.emit()
        else:
            self._stop_queue(idx, failed, screen._final_elapsed)

    def _on_series_paused(self, idx: int, failed_set, elapsed: float):
        if not (0 <= idx < len(self.jobs)):
            return
        job = self.jobs[idx]
        job.status = "paused"
        job.failed_set = set(failed_set or ())
        job.elapsed = float(elapsed or 0.0)
        self._refresh_bar(active_index=idx)

    def _on_series_resumed(self, idx: int):
        if not (0 <= idx < len(self.jobs)):
            return
        self.jobs[idx].status = "uploading"
        self._refresh_bar(active_index=idx)

    def _on_series_cancelled(self, idx: int, failed_set, elapsed: float):
        if not (0 <= idx < len(self.jobs)):
            return
        job = self.jobs[idx]
        job.status = "cancelled"
        job.failed_set = set(failed_set or ())
        job.elapsed = float(elapsed or 0.0)
        for j in self.jobs[idx + 1:]:
            j.status = "cancelled"
            j.failed_set = {f["filename"] for f in j.review_files or []}
        config_mod.clear_paused_upload(self.run_id)
        self._refresh_bar(active_index=idx)

    def _refresh_bar(self, active_index: int = None):
        if active_index is None:
            active_index = self._current_index
        done_cnt = sum(1 for j in self.jobs if j.status in ("done", "partial"))
        items = []
        for idx, j in enumerate(self.jobs):
            st = j.status if j.status != "pending" else "queued"
            cnt = len(j.review_files or [])
            items.append({
                "title": j.target_label,
                "subtitle": f"{cnt} {'vol' if j.upload_type == 'volume' else 'ch'}",
                "state": st,
                "tooltip": f"{j.target_label}\nStatus: {st}\n{j.folder}",
            })
        self.series_bar.set_series(
            items,
            active_index=active_index,
            summary_text=f"Series {min(self._current_index + 1, len(self.jobs))} of {len(self.jobs)} \u00b7 {done_cnt} finished",
        )

    def apply_theme_colors(self):
        self.series_bar.apply_theme_colors()

    def stop_background_work(self):
        self._stopped = True
        _stop_screens(self._screens.values())


class MultiSummaryScreen(QWidget):
    """Aggregate + per-series post-upload Summary host."""

    done_requested = Signal()
    upload_again_requested = Signal()

    def __init__(self, jobs, username, parent=None):
        super().__init__(parent)
        self.jobs = list(jobs)
        self.username = username
        self._screens = []
        self._active_index = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        top_wrap = QWidget()
        tw = QVBoxLayout(top_wrap)
        tw.setContentsMargins(14, 10, 14, 0)
        tw.setSpacing(8)

        total_files = sum(len(j.review_files or []) for j in self.jobs)
        total_failed = sum(len(j.failed_set or ()) for j in self.jobs)
        total_uploaded = total_files - total_failed
        total_saved = sum(len(j.saved_set or ()) for j in self.jobs)
        total_failed -= total_saved
        total_elapsed = sum(float(j.elapsed or 0.0) for j in self.jobs)
        all_ok = total_uploaded == total_files
        stopped = any(j.status in ("paused", "cancelled") for j in self.jobs)

        tw.addWidget(heading(
            "Multi-series upload complete" if all_ok else "Multi-series upload paused" if total_saved
            else "Multi-series upload cancelled" if stopped else "Multi-series upload finished with errors",
            f"{total_uploaded} of {total_files} item(s) across {len(self.jobs)} series in {util.fmt_duration(total_elapsed)}.",
            glyph="check" if all_ok else "warning",
        ))

        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)
        stats_row.addWidget(StatCard(str(len(self.jobs)), "Series", kind="accent", glyph="folder", clickable=False), 1)
        stats_row.addWidget(StatCard(str(total_uploaded), "Uploaded", kind="success", glyph="check", clickable=False), 1)
        if total_saved:
            stats_row.addWidget(StatCard(str(total_saved), "Saved for later", kind="warning", glyph="pause", clickable=False), 1)
        if total_failed:
            stats_row.addWidget(StatCard(str(total_failed), "Not uploaded" if stopped else "Failed", kind="danger", glyph="error", clickable=False), 1)
        stats_row.addWidget(StatCard(util.fmt_duration(total_elapsed), "Total time", kind="neutral", glyph="clock", clickable=False), 1)
        tw.addLayout(stats_row)

        self.series_bar = SeriesSwitcherBar(title="Series summaries")
        self.series_bar.series_selected.connect(self._on_series_selected)
        tw.addWidget(self.series_bar)
        root.addWidget(top_wrap)

        self.stack = QStackedWidget()
        for job in self.jobs:
            gc = job.group_config or {}
            scr = SummaryScreen(
                job.manga_id,
                job.upload_type,
                self.username,
                gc.get("group_name", "-"),
                job.review_files or [],
                set(job.failed_set or ()),
                float(job.elapsed or 0.0),
                saved_set=set(job.saved_set or ()),
                cancelled=job.status == "cancelled",
                per_file_group_map=job.last_per_file_group_map,
                per_file_scanlator_map=job.last_per_file_scanlator_map,
                is_group_upload=gc.get("is_group_upload"),
                batch_group_ids=gc.get("group_ids") or [],
            )
            scr.set_footer_visible(False)
            self._screens.append(scr)
            self.stack.addWidget(scr)
        root.addWidget(self.stack, 1)

        footer_wrap = QWidget()
        fw = QHBoxLayout(footer_wrap)
        fw.setContentsMargins(14, 0, 14, 10)
        self.footer = FooterBar("Upload another folder or queue, or close the uploader.")
        self.upload_again_button = action_button("Upload again", "secondary", "refresh")
        self.upload_again_button.clicked.connect(self.upload_again_requested.emit)
        self.footer.add_left(self.upload_again_button)
        self.close_button = action_button("Done", "primary", "check")
        self.close_button.setMinimumWidth(120)
        self.close_button.clicked.connect(self.done_requested.emit)
        self.footer.addWidget(self.close_button)
        fw.addWidget(self.footer)
        root.addWidget(footer_wrap)

        self._refresh_bar()

    def _on_series_selected(self, idx: int):
        if 0 <= idx < len(self._screens):
            self._active_index = idx
            self.stack.setCurrentWidget(self._screens[idx])
            self.series_bar.set_active_index(idx)

    def _refresh_bar(self):
        items = [
            {
                "title": j.target_label,
                "subtitle": f"{len(j.review_files or []) - len(j.failed_set or ())}/{len(j.review_files or [])} ok",
                "state": "done" if not j.failed_set else ("partial" if len(j.failed_set) < len(j.review_files or []) else "failed"),
                "tooltip": j.folder,
            }
            for j in self.jobs
        ]
        self.series_bar.set_series(
            items,
            active_index=self._active_index,
            summary_text=f"{len(self.jobs)} series finished",
        )

    def set_series_details(self, index: int, details, cover_bytes, chapter_map):
        if 0 <= index < len(self._screens):
            self._screens[index].set_details(details, cover_bytes, chapter_map)

    def apply_theme_colors(self):
        self.series_bar.apply_theme_colors()

    def stop_background_work(self):
        _stop_screens(self._screens)
