"""MangaDot Uploader - GUI entry point."""
import sys

if __name__ == "__main__":
    # A small helper process that shrinks PNG pages (see compressor.py), not the app.
    if sys.argv[1:] == ["--png-helper"]:
        from mangadot_app.compressor import png_helper
        sys.exit(png_helper())
    # Before PySide6 is loaded: an update may be replacing it right now.
    from mangadot_app import update_helper
    update_helper.guard_startup()
    if "--compressor" in sys.argv[1:]:      # only the image compressor, no login
        import compressor_app
        sys.exit(compressor_app.main())

import os
import time
import logging
import traceback
import datetime
import faulthandler
from pathlib import Path
from types import SimpleNamespace
import shiboken6

from PySide6.QtCore import QPoint, Qt, QTimer, QThread, QObject, Signal, QEvent, qInstallMessageHandler, QtMsgType
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QStackedWidget, QMessageBox, QWidget, QHBoxLayout,
    QVBoxLayout, QSpacerItem, QSizePolicy, QDialog
)

from mangadot_app.gui import glass, theme
from mangadot_app.gui import thread_is_running
from mangadot_app.gui.widgets import Backdrop, StepStrip
from mangadot_app.gui.home_page import HomePage, SIGNED_IN, SIGNED_OUT, SIGNING_IN
from mangadot_app.gui.profile_page import ProfilePage
from mangadot_app.gui.picker_screen import PickerScreen
from mangadot_app.gui.subset_picker_screen import SubsetPickerScreen
from mangadot_app.gui.login_screen import LoginScreen
from mangadot_app.gui.group_config_dialog import GroupConfigScreen
from mangadot_app.gui.folder_language_dialog import FolderLanguageDialog
from mangadot_app.gui.title_review_screen import TitleReviewScreen
from mangadot_app.gui.upload_progress_screen import UploadProgressScreen
from mangadot_app.gui.settings_dialog import SettingsDialog
from mangadot_app.gui.update_ui import UpdateBanner
from mangadot_app.gui.compressor_window import open_compressor
from mangadot_app.gui.summary_screen import SummaryScreen
from mangadot_app.gui.multi_step_hosts import (
    MultiAttributionScreen, MultiSubsetScreen, MultiReviewScreen,
    MultiUploadHostScreen, MultiSummaryScreen,
)
from mangadot_app.batch_job import SeriesJob
from mangadot_app import parser as parser_mod
from mangadot_app import debugging
from mangadot_app import config as config_mod
from mangadot_app import net
from mangadot_app import tokens
from mangadot_app import updates

_STEP_MANGA = 1
_STEP_ATTRIBUTION = 2
_STEP_REVIEW = 3
_STEP_UPLOAD = 4
_STEP_DONE = 5

# Crash log path: CACHE_DIR is guaranteed writable (config.py already
# writes its own JSON files there), unlike the exe's own install
# directory, which can be read-only (e.g. under Program Files). A
# --windowed/--noconsole build has nowhere else for an uncaught
# exception's traceback to go - without this it just vanishes with the
# window, which is exactly what made the "second simultaneous upload"
# crash impossible to diagnose from a bug report alone.
CRASH_LOG_PATH = config_mod.CACHE_DIR / "crash.log"

# faulthandler dumps every thread's Python-level call stack straight to
# a file the instant SIGSEGV/SIGABRT/SIGFPE/SIGBUS/SIGILL fires - this
# is DIFFERENT from (and complementary to) _install_crash_handler()
# below. sys.excepthook/threading.excepthook only ever see a genuine
# Python exception object; a native-level crash (e.g. a Qt/C++
# use-after-free, or a crash inside a C extension) never raises one -
# the process just dies - so those hooks stay silent and crash.log
# never gets written for this class of bug. This is exactly the gap
# that made the "crashes with an empty crash.log" report undiagnosable
# from sys.excepthook alone: no Python exception ever existed to catch.
# faulthandler's file handle needs to stay open for the process's
# entire lifetime (it writes directly at signal-handler time, which
# cannot safely reopen a file), so it's kept as a module-level global
# rather than a local closed after setup.
_FAULT_LOG_PATH = config_mod.CACHE_DIR / "fault.log"
_fault_log_file = None


def _install_fault_handler():
    global _fault_log_file
    _FAULT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    _fault_log_file = open(_FAULT_LOG_PATH, "a", encoding="utf-8")
    _fault_log_file.write(
        f"\n{'=' * 70}\n{datetime.datetime.now().isoformat()} - fault handler armed\n{'=' * 70}\n"
    )
    _fault_log_file.flush()
    faulthandler.enable(file=_fault_log_file, all_threads=True)




def _install_crash_handler():
    """Routes every uncaught exception on the main thread AND on any
    QThread worker to CRASH_LOG_PATH, then lets the default handler run
    afterward (still prints to stderr when a console is attached, and
    still lets Qt/Python do whatever it would normally do on an unhandled
    exception - this only adds a durable record, it doesn't change
    behavior otherwise).

    sys.excepthook alone only covers the main thread. A worker QThread's
    run() raising an uncaught exception goes through
    threading.excepthook instead (Python 3.8+) - PySide6's QThread.run()
    is invoked via Python's threading machinery under the hood, so both
    hooks are needed to actually catch "the crash happened in a
    background upload/profile-fetch thread" cases, which is
    exactly the shape most of this app's crashes are likely to take.
    """
    import threading

    CRASH_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

    def _write_crash(exc_type, exc_value, exc_tb, thread_name="MainThread"):
        try:
            with open(CRASH_LOG_PATH, "a", encoding="utf-8") as f:
                f.write("=" * 70 + "\n")
                f.write(f"{datetime.datetime.now().isoformat()} - unhandled exception on {thread_name}\n")
                f.write("=" * 70 + "\n")
                traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
                f.write("\n")
        except Exception:
            # If we can't even write the crash log, don't let that
            # itself become a second unhandled exception during
            # exception handling - just fall through to the default
            # hooks below, which still print to stderr if a console is
            # attached.
            pass

    _default_excepthook = sys.excepthook

    def _main_thread_hook(exc_type, exc_value, exc_tb):
        _write_crash(exc_type, exc_value, exc_tb, thread_name="MainThread")
        _default_excepthook(exc_type, exc_value, exc_tb)

    sys.excepthook = _main_thread_hook

    _default_thread_excepthook = threading.excepthook

    def _thread_hook(args):
        _write_crash(args.exc_type, args.exc_value, args.exc_traceback,
                     thread_name=(args.thread.name if args.thread else "UnknownThread"))
        _default_thread_excepthook(args)

    threading.excepthook = _thread_hook

    _default_unraisablehook = getattr(sys, "unraisablehook", None)

    def _unraisable_hook(unraisable):
        _write_crash(
            unraisable.exc_type,
            unraisable.exc_value,
            unraisable.exc_traceback,
            thread_name=f"Unraisable({getattr(unraisable, 'err_msg', '') or 'slot/destructor'})",
        )
        if _default_unraisablehook is not None:
            _default_unraisablehook(unraisable)

    if hasattr(sys, "unraisablehook"):
        sys.unraisablehook = _unraisable_hook

    def _qt_msg_handler(msg_type, context, message):
        if msg_type in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            try:
                loc = ""
                if context and getattr(context, "file", None):
                    loc = f" [{context.file}:{getattr(context, 'line', 0)}]"
                with open(CRASH_LOG_PATH, "a", encoding="utf-8") as f:
                    f.write("=" * 70 + "\n")
                    f.write(f"{datetime.datetime.now().isoformat()} - Qt {msg_type.name}{loc}\n")
                    f.write("=" * 70 + "\n")
                    f.write(f"{message}\n\n")
            except Exception:
                pass
        if _prev_qt_handler is not None:
            try:
                _prev_qt_handler(msg_type, context, message)
            except Exception:
                pass

    _prev_qt_handler = qInstallMessageHandler(_qt_msg_handler)



# ==============================================================================
# 🧠 WORKERS & GUI LOGIC
# ==============================================================================

class _SummaryDetailsWorker(QObject):
    finished = Signal(object, object, dict)

    def __init__(self, session, manga_id, upload_type, user_id):
        super().__init__()
        self.session = session
        self.manga_id = manga_id
        self.upload_type = upload_type
        self.user_id = user_id

    def run(self):
        try:
            details = net.fetch_manga_full_details(self.manga_id, self.session)

            cover_bytes = None
            if details and details.get("cover_url"):
                cover_bytes = net.fetch_image_bytes(self.session, details["cover_url"])

            chapter_map = net.build_uploaded_chapter_map(
                self.session, self.manga_id, self.upload_type, self.user_id
            )
        except Exception as exc:
            logging.warning("Summary details fetch failed: %s", exc)
            details, cover_bytes, chapter_map = None, None, {}

        self.finished.emit(details, cover_bytes, chapter_map)


class MainWindow(QMainWindow):
    window_closed = Signal(object)
    new_window_requested = Signal(str, list)        # what to start in it ("", "upload", "preview"), dropped folders
    signed_in = Signal()

    def __init__(self, settings):
        super().__init__()
        glass.attach(self)
        self.setWindowTitle("MangaDot Uploader")
        self.setMinimumSize(760, 500)
        self.settings = settings
        self.session = None
        self.username = None
        self.user_id = None
        self.upload_progress_screen = None
        self.group_config_screen = None
        self.picker_screen = None
        self.subset_picker_screen = None
        self.summary_screen = None
        self.title_review_screen = None
        self.multi_attribution_screen = None
        self.multi_subset_screen = None
        self.multi_review_screen = None
        self.multi_upload_screen = None
        self.multi_summary_screen = None
        self.login_screen = None
        self.my_uploads_page = None
        self._my_uploads_return = None
        self.profile_page = None
        self._profile_seen = False          # it is shown once after each sign-in
        self._after_profile = None          # what its Continue button does
        self._chapter_map = {}
        self._summary_thread = None
        self._summary_worker = None
        self._multi_summary_threads = []
        self._multi_summary_workers = []
        self._multi_jobs = []
        self._last_per_file_group_map = {}
        self._last_per_file_scanlator_map = {}
        self._last_per_file_language_map = {}
        self._manga_title = None
        self._manga_id = None
        # Populated by the mixed-language popup in _scan_and_pick_subset
        # when the user chooses "Use detected languages" - maps
        # norm_filepath -> detected language code for files that got a
        # confirmed per-file language. A file with no entry here falls
        # back to self._lang (the dropdown default), same convention as
        # per_file_group_map/per_file_scanlator_map already use.
        self._per_file_language_map = {}
        self._lang = "en"
        self._upload_type = "chapter"
        self._group_label = None
        self._group_config = {}

        self._is_dry_run = False            # True for "Preview without uploading"
        self._account = None                # who is signed in: username, user_id, session, label, detail
        self._signed_in_with = None         # the login and connection that account belongs to
        self._pending = None                # what to do once someone is signed in
        self._unfinished = None             # the screen "Back to your upload" on the start page leads to

        central = Backdrop()                 # gradient + soft light behind the glass panels
        outer_layout = QHBoxLayout(central)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # left: the step sidebar (logo, steps, Upload History, account), not on the start page
        self.step_strip = StepStrip()
        self.step_strip.home_requested.connect(self._go_home)
        self.step_strip.settings_requested.connect(self._open_settings)
        self.step_strip.history_requested.connect(self._open_upload_history)
        self.step_strip.whats_new_requested.connect(self._show_whats_new)
        self.home_page = HomePage()
        self._connect_home_page()
        notifier = getattr(QApplication.instance(), "_reminder_notifier", None)
        if notifier is not None:                       # due-reminder count
            for place in (self.step_strip, self.home_page):
                notifier.due_count_changed.connect(place.set_due_count)
                place.set_due_count(notifier.due_count())
        outer_layout.addWidget(self.step_strip)

        # right: the current screen
        content = QVBoxLayout()
        content.setContentsMargins(10, 6, 10, 4)
        # Not part of the stack: it stays while screens change or are rebuilt.
        self.update_banner = UpdateBanner()
        content.addWidget(self.update_banner)
        self.stack = QStackedWidget()
        content.addWidget(self.stack, 1)
        outer_layout.addLayout(content, 1)
        self.setCentralWidget(central)
        self._restoring_geometry = True
        self._geometry_dirty = False
        self._resize_save_timer = QTimer(self)
        self._resize_save_timer.setSingleShot(True)
        self._resize_save_timer.setInterval(300)
        self._resize_save_timer.timeout.connect(self._save_window_geometry)
        self._apply_initial_window_geometry()
        self._restoring_geometry = False

        self._show(self.home_page)
        QShortcut(QKeySequence("Ctrl+,"), self, self._open_settings)
        QShortcut(QKeySequence("Ctrl+N"), self, lambda: self.new_window_requested.emit("", []))

    # -------------------------------------------------------------- start page
    def _connect_home_page(self):
        home = self.home_page
        home.upload_requested.connect(self._request_upload)
        home.preview_requested.connect(self._request_preview)
        home.compress_requested.connect(lambda: open_compressor())
        home.continue_requested.connect(self._back_to_unfinished)
        home.resume_requested.connect(lambda: self._when_signed_in(self._offer_resume_if_paused))
        home.account_requested.connect(self._on_account_clicked)
        home.settings_requested.connect(self._open_settings)
        home.uploads_requested.connect(self._open_upload_history)
        home.whats_new_requested.connect(self._show_whats_new)
        home.new_window_requested.connect(lambda: self.new_window_requested.emit("", []))

    def begin(self, action="", folders=()):
        """Called once the window is open: signs in, in the background, and starts `action`."""
        if self._waits_for_proxy():
            self.home_page.set_account(SIGNED_OUT, detail="Enter your proxy first")
        else:
            self._begin_sign_in()
        if action == "upload":
            self._request_upload(list(folders))
        elif action == "preview":
            self._request_preview()

    def _refresh_home(self):
        self.home_page.set_paused(self._paused_upload() is not None)
        self.home_page.refresh()

    def _paused_upload(self):
        """The newest saved upload that no other window has on its screen. This window's own
        counts unless it is running."""
        screens = () if self.busy_reason() else (self.upload_progress_screen, self.multi_upload_screen)
        return config_mod.load_paused_upload(
            mine=[s.run_id for s in screens if s is not None and shiboken6.isValid(s) and hasattr(s, "run_id")])

    def _worth_keeping(self, screen):
        if screen in (None, self.home_page, self.profile_page, self.summary_screen, self.multi_summary_screen):
            return False
        if screen is self.picker_screen:
            return bool(screen._selected_folder or screen._series_jobs)
        return True

    def _go_home(self, keep=True):
        """Shows the start page. An upload that was begun stays as it is, and can be gone back to."""
        current = self.stack.currentWidget()
        if current is self.my_uploads_page and current is not None:
            current = self._my_uploads_return
            self._drop_my_uploads_page()
        if current is not self.home_page and current is not self.profile_page:
            self._unfinished = current if keep and self._worth_keeping(current) else None
            self.home_page.set_unfinished(
                "" if self._unfinished is None else "Back to your preview" if self._is_dry_run
                else "Back to your running upload" if self.busy_reason() else "Back to your upload")
        self._show(self.home_page)

    def _back_to_unfinished(self):
        screen = self._unfinished
        self._forget_unfinished()
        if screen is not None and self.stack.indexOf(screen) != -1:
            self._show(screen)

    def _forget_unfinished(self):
        self._unfinished = None
        self.home_page.set_unfinished("")

    def _may_start_over(self):
        """Starting something new closes what was begun in this window."""
        if self._unfinished is None:
            return True
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Question)
        msg.setWindowTitle("Start over?")
        msg.setText("You have begun something in this window that isn't finished.")
        msg.setInformativeText("Starting something new closes it. To keep it, use a new window.")
        over = msg.addButton("Start over", QMessageBox.AcceptRole)
        other = msg.addButton("Use a new window", QMessageBox.ActionRole)
        msg.setDefaultButton(msg.addButton(QMessageBox.Cancel))
        msg.exec()
        if msg.clickedButton() is over:
            return True
        return None if msg.clickedButton() is other else False

    def _request(self, action, folders, start):
        may = None if self.busy_reason() else self._may_start_over()
        if may is None:
            self.new_window_requested.emit(action, folders)
        elif may:
            start()

    def _request_upload(self, folders):
        self._request("upload", folders, lambda: self._when_signed_in(lambda: self._start_upload(folders)))

    def _request_preview(self):
        self._request("preview", [], self._start_preview)

    def _start_upload(self, folders):
        if self._offer_resume_if_paused():
            return

        def choose():
            self._use_account()
            self._advance_to_manga_picker()
            if folders:
                self.picker_screen._handle_folder_paths(folders)
        if self._profile_seen or config_mod.get_skip_profile_screen():
            choose()
        else:
            self._open_profile(lambda: self._when_signed_in(choose))

    def _start_preview(self):
        self._is_dry_run = True
        self.session = net.create_base_session(
            self.settings.proxy_url, self.settings.proxy_no_verify, self.settings.debug_enabled)
        self.username = "Preview"
        self.user_id = "0"
        self.step_strip.set_account("Preview: nothing is uploaded", warn=True)
        self._advance_to_manga_picker()

    def _use_account(self):
        """What follows is done as the signed-in user."""
        self._is_dry_run = False
        self.session = self._account.session
        self.username = self._account.username
        self.user_id = self._account.user_id
        self._show_account()

    def _show_account(self):
        who = self._account
        self.home_page.set_account(SIGNED_IN, who.username, who.detail)
        self.step_strip.set_account(f"Signed in as {who.username}" + (f"\n{who.label}" if who.label else ""))

    # ----------------------------------------------------------------- profile
    def _open_profile(self, then):
        """Shows who is signed in. Continue does `then`."""
        self._after_profile = then
        self._profile_seen = True
        if self.profile_page is None:
            who = self._account
            page = self.profile_page = ProfilePage(who.session, who.username, who.detail)
            page.back_requested.connect(self._go_home)
            page.settings_requested.connect(lambda: self._open_settings("account"))
            page.continue_requested.connect(lambda: self._after_profile())
        self._show(self.profile_page)

    def _drop_profile_page(self):
        page, self.profile_page = self.profile_page, None
        self._profile_seen = False
        if page is None:
            return
        if self.stack.currentWidget() is page:
            self._show(self.home_page)
        page.stop_background_work()
        self.stack.removeWidget(page)
        page.deleteLater()

    # ---------------------------------------------------------------- settings
    def _open_settings(self, page=""):
        if page:
            self.settings.show_page(page)
        self.settings.showNormal()
        self.settings.raise_()
        self.settings.activateWindow()

    def settings_closed(self):
        """Signs in again if the login or the connection was changed."""
        self._refresh_home()
        if self._waits_for_proxy():
            self._pending = None
        elif self._unfinished is None and self._cycle_is_over() and self._login_key() != self._signed_in_with:
            self._begin_sign_in()

    def _cycle_is_over(self):
        current = self.stack.currentWidget()
        return not self._worth_keeping(self._my_uploads_return if current is self.my_uploads_page else current)

    def _fit_to_screen(self):
        """Open at a comfortable size, but never larger than the screen's free
        area (taskbar excluded) - small laptop screens included."""
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1240, 760)
            return
        avail = screen.availableGeometry()
        w = max(760, min(1280, int(avail.width() * 0.92)))
        h = max(500, min(820, int(avail.height() * 0.88)))
        self.resize(w, h)
        self.move(avail.x() + (avail.width() - w) // 2, avail.y() + max(0, (avail.height() - h) // 2 - 12))

    def _apply_initial_window_geometry(self):
        """Restores remembered MainWindow size & maximized state (clamped to screen bounds)."""
        saved = config_mod.get_window_geometry()
        if not saved:
            self._fit_to_screen()
            return
        screen = QApplication.primaryScreen()
        if screen is None:
            if saved.get("width") and saved.get("height"):
                self.resize(max(760, saved["width"]), max(500, saved["height"]))
            else:
                self._fit_to_screen()
        else:
            avail = screen.availableGeometry()
            if saved.get("width") and saved.get("height"):
                w = max(760, min(avail.width(), int(saved["width"])))
                h = max(500, min(avail.height(), int(saved["height"])))
                self.resize(w, h)
                self.move(avail.x() + (avail.width() - w) // 2, avail.y() + max(0, (avail.height() - h) // 2))
            else:
                self._fit_to_screen()
        if saved.get("maximized"):
            self.setWindowState(self.windowState() | Qt.WindowMaximized)

    def _save_window_geometry(self):
        if not getattr(self, "_geometry_dirty", False):
            return
        maximized = self.isMaximized()
        norm = self.normalGeometry() if (maximized and self.normalGeometry().isValid()) else self.geometry()
        w = max(760, norm.width())
        h = max(500, norm.height())
        config_mod.save_window_geometry(w, h, maximized=maximized)
        self._geometry_dirty = False

    def reset_window_size(self):
        """Resets MainWindow back to _fit_to_screen() and clears saved geometry."""
        timer = getattr(self, "_resize_save_timer", None)
        if timer is not None:
            timer.stop()
        self._geometry_dirty = False
        self._restoring_geometry = True
        try:
            config_mod.clear_window_geometry()
            self.setWindowState(self.windowState() & ~Qt.WindowMaximized)
            self._fit_to_screen()
        finally:
            self._restoring_geometry = False

    def resizeEvent(self, event):
        # narrow window: the step sidebar shows its badges only
        strip = getattr(self, "step_strip", None)
        if strip is not None:
            strip.set_compact(event.size().width() < 1000)
        if not getattr(self, "_restoring_geometry", False) and self.isVisible() and not self.isMinimized():
            self._geometry_dirty = True
            timer = getattr(self, "_resize_save_timer", None)
            if timer is not None:
                timer.start()
        super().resizeEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() \
                and getattr(self, "stack", None) is not None and self.stack.currentWidget() is self.home_page:
            self._refresh_home()            # an upload may have ended in another window
        if (event.type() == QEvent.WindowStateChange
                and not getattr(self, "_restoring_geometry", False)
                and self.isVisible()
                and not self.isMinimized()):
            self._geometry_dirty = True
            timer = getattr(self, "_resize_save_timer", None)
            if timer is not None:
                timer.start()
        super().changeEvent(event)

    def _show_whats_new(self):
        from mangadot_app.gui.update_ui import show_whats_new
        show_whats_new(self)

    def _open_upload_history(self):
        """Show the My uploads page (reminders + upload history) in place of
        the current screen; its Back button returns to that screen. Built
        fresh each time so it has the current session and account."""
        from mangadot_app.gui.my_uploads_screen import MyUploadsPage
        old = self.my_uploads_page
        current = self.stack.currentWidget()
        if old is not None:
            if current is old:
                old.refresh()
                return
            self._drop_my_uploads_page()
        if self._account is not None:
            session, username = self._account.session, self._account.username
        elif self._waits_for_proxy():
            session, username = None, ""
        else:                                   # not signed in (yet): the saved token is enough to look
            session, info = tokens.build_active_token_session(
                proxy_url=self.settings.proxy_url, proxy_no_verify=self.settings.proxy_no_verify,
                debug_enabled=self.settings.debug_enabled)
            username = (info or {}).get("username") or ""
        page = MyUploadsPage(session=session, username=username)
        page.back_requested.connect(self._close_my_uploads)
        notifier = getattr(QApplication.instance(), "_reminder_notifier", None)
        if notifier is not None:
            page.due_count_changed.connect(lambda _n: notifier.refresh_count())
            notifier.due_count_changed.connect(page.refresh)
        self.my_uploads_page = page
        self._my_uploads_return = current
        self._show(page)

    def _close_my_uploads(self):
        back = self._my_uploads_return
        self._show(back if back is not None and self.stack.indexOf(back) != -1 else self.home_page)
        self._drop_my_uploads_page()

    def _drop_my_uploads_page(self):
        page = self.my_uploads_page
        if page is None:
            return
        page.stop_background_work()
        self.stack.removeWidget(page)
        page.deleteLater()
        self.my_uploads_page = None

    _TRACKED_SCREEN_ATTRS = (
        "login_screen", "upload_progress_screen", "group_config_screen",
        "picker_screen", "subset_picker_screen",
        "summary_screen", "title_review_screen", "my_uploads_page", "profile_page",
        "multi_attribution_screen", "multi_subset_screen", "multi_review_screen",
        "multi_upload_screen", "multi_summary_screen",
    )

    def _teardown_screens(self):
        """Stops every screen's background work before the window closes, so that no
        thread sends a signal to a screen that is already gone."""
        for screen_attr in self._TRACKED_SCREEN_ATTRS:
            screen = getattr(self, screen_attr, None)
            if screen is not None and hasattr(screen, "stop_background_work"):
                screen.stop_background_work()

        if self._summary_thread is not None and thread_is_running(self._summary_thread):
            self._summary_thread.quit()
            self._summary_thread.wait(3000)
        for t in list(getattr(self, "_multi_summary_threads", ()) or ()):
            if thread_is_running(t):
                t.quit()
                t.wait(2000)
        self._multi_summary_threads = []
        self._multi_summary_workers = []

    def busy_reason(self):
        """What must not be interrupted by an update right now ('' when nothing)."""
        uploads = [self.upload_progress_screen]
        multi = self.multi_upload_screen
        if multi is not None and shiboken6.isValid(multi):
            uploads += multi.findChildren(UploadProgressScreen)
        for screen in uploads:
            if screen is None or not shiboken6.isValid(screen):
                continue
            threads = [screen._thread, *screen._inline_resume_threads]
            if screen._upload_running or any(t is not None and thread_is_running(t) for t in threads):
                return "An upload is running. Update when it has finished."
        return ""

    def closeEvent(self, event):
        timer = getattr(self, "_resize_save_timer", None)
        if timer is not None:
            timer.stop()
        if getattr(self, "_geometry_dirty", False):
            self._save_window_geometry()
        self._teardown_screens()
        super().closeEvent(event)
        self.window_closed.emit(self)

    def _set_step(self, index):
        self.step_strip.set_current(index)

    def _show(self, widget):
        if self.stack.indexOf(widget) == -1:
            self.stack.addWidget(widget)
        self.stack.setCurrentWidget(widget)
        at_home = widget is self.home_page
        self.step_strip.setVisible(not at_home and widget is not self.profile_page and not (
            widget is self.my_uploads_page and self._my_uploads_return is self.home_page))
        if at_home:
            self._refresh_home()

    # -------------------------------------------------------------------- login
    def _waits_for_proxy(self):
        """A proxy was used last time. It isn't saved, so nothing is sent without it."""
        return not self.settings.proxy_url and updates.proxy_was_used()

    def _login_key(self):
        token = tokens.get_active_token() or {}
        return (token.get("id"), token.get("token"), self.settings.proxy_url,
                self.settings.proxy_no_verify, self.settings.debug_enabled)

    def _begin_sign_in(self):
        """Tries the saved token without a window. That one only opens if someone is needed."""
        self._drop_login_screen()
        self._drop_profile_page()
        self._account = None
        self._signed_in_with = self._login_key()
        self.home_page.set_account(SIGNING_IN)
        login = self.login_screen = LoginScreen(
            parent=self,
            proxy_url=self.settings.proxy_url,
            proxy_no_verify=self.settings.proxy_no_verify,
            debug_enabled=self.settings.debug_enabled
        )
        login.login_succeeded.connect(self._on_login_succeeded)
        login.content_resized.connect(lambda: self._position_popup_centered(login))
        login.input_needed.connect(self._on_login_needs_input)
        login.rejected.connect(self._on_login_popup_closed)
        if login.needs_input:                   # no saved token
            self._on_login_needs_input()

    def _drop_login_screen(self):
        login, self.login_screen = self.login_screen, None
        if login is not None:
            login.rejected.disconnect(self._on_login_popup_closed)
            login.stop_background_work()
            login.close()
            login.deleteLater()

    def _on_login_needs_input(self):
        self.home_page.set_account(SIGNED_OUT, detail="Your saved login didn't work" if tokens.get_active_token() else "")
        if self._pending is not None:
            self._show_login_popup()

    def _on_login_popup_closed(self):
        self._pending = None

    def _on_account_clicked(self):
        if self._account is not None:
            self._open_profile(lambda: self._request_upload([]))
        else:
            self._when_signed_in(lambda: None)

    def _when_signed_in(self, action):
        """Runs `action` now, or as soon as someone is signed in."""
        if self._account is not None and self._signed_in_with == self._login_key():
            action()
            return
        self._pending = action
        if self._waits_for_proxy():
            self._open_settings("network")
            return
        if self.login_screen is None or self._account is not None or self._signed_in_with != self._login_key():
            self._begin_sign_in()               # shows the window if it is needed
        elif self.login_screen.needs_input:
            self._show_login_popup()
        QTimer.singleShot(500, self._show_slow_login)

    def _show_slow_login(self):
        if self._pending is not None and self.login_screen is not None and not self.login_screen.isVisible():
            self._show_login_popup()

    def _show_login_popup(self):
        self._position_popup_centered(self.login_screen)
        self.login_screen.show()
        self.login_screen.raise_()
        self.login_screen.activateWindow()

    def _position_popup_centered(self, dialog):
        if hasattr(dialog, "_resize_to_content"):
            dialog._resize_to_content()
        else:
            dialog.adjustSize()
        main_geo = self.geometry()
        x = main_geo.x() + (main_geo.width() - dialog.width()) // 2
        y = main_geo.y() + (main_geo.height() - dialog.height()) // 2
        dialog.move(max(x, 0), max(y, 0))

    def _on_login_succeeded(self, username, user_id, session):
        login = self.login_screen
        detail = (login._winner or {}).get("browser") or "Signed in"
        self._account = SimpleNamespace(username=username, user_id=user_id, session=session,
                                        label=login._auth_label, detail=detail)
        self._signed_in_with = self._login_key()
        action, self._pending = self._pending, None
        self._drop_login_screen()
        self._show_account()
        self.signed_in.emit()
        if action is not None:
            action()

    def _offer_resume_if_paused(self):
        """If there is a paused upload, asks whether to resume it. True means the caller is
        done: it was resumed, or the user wants to do neither. False means there is
        nothing paused, or no longer, and something new can start."""
        paused_state = self._paused_upload()
        if paused_state is None:
            return False

        bc = paused_state.get("batch_config", {})
        files = paused_state.get("files", [])
        paused_at = paused_state.get("paused_at")
        age_str = self._format_paused_age(paused_at) if paused_at else "an unknown time ago"
        qstate = bc.get("queue_state") if isinstance(bc, dict) else None
        is_multi_queue = bool(
            isinstance(qstate, dict)
            and isinstance(qstate.get("series_jobs"), list)
            and len(qstate["series_jobs"]) > 1
        )

        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Question)
        msg.setWindowTitle("Resume paused upload?")
        if is_multi_queue:
            q_idx = int(qstate.get("current_index", 0) or 0)
            q_total = len(qstate["series_jobs"])
            msg.setText(
                f"You have a paused multi-series queue from {age_str} "
                f"(Series {min(q_idx + 1, q_total)} of {q_total}, "
                f"{len(files)} file(s) remaining in current series).\n\n"
                f"Resume the remaining queue now, or delete it?"
            )
        else:
            msg.setText(
                f"You have a paused upload from {age_str} "
                f"({len(files)} file(s) remaining, manga ID {bc.get('manga_id', '?')}).\n\n"
                f"Resume it now, or delete it?"
            )
        resume_btn = msg.addButton("Resume upload", QMessageBox.YesRole)
        delete_btn = msg.addButton("Delete it", QMessageBox.NoRole)
        msg.addButton("Not now", QMessageBox.RejectRole)
        msg.setDefaultButton(resume_btn)
        msg.exec()

        if msg.clickedButton() == delete_btn:
            config_mod.clear_paused_upload(paused_state.get("run"))
            self._refresh_home()
            return False
        if msg.clickedButton() != resume_btn:
            return True

        self._cleanup_previous_upload_cycle()
        self._use_account()

        if is_multi_queue:
            jobs = [SeriesJob.from_queue_entry(entry) for entry in qstate["series_jobs"]]
            q_idx = max(0, min(int(qstate.get("current_index", 0) or 0), len(jobs) - 1))
            self._multi_jobs = jobs
            self._threads = int(qstate.get("threads") or bc.get("thread_count", 4))
            self._verify_timeout = int(qstate.get("verify_timeout") or bc.get("verify_timeout", 60))
            self._skip_verification = bool(qstate.get("skip_verification", bc.get("skip_verification", False)))
            self._set_step(_STEP_UPLOAD)
            self.multi_upload_screen = MultiUploadHostScreen(
                jobs,
                self.session,
                self._threads,
                self._verify_timeout,
                self._skip_verification,
                current_user_id=self.user_id,
                start_index=q_idx,
                resumed_first_state=paused_state,
            )
            self.multi_upload_screen.series_completed.connect(self._on_multi_series_completed)
            self.multi_upload_screen.queue_finished.connect(self._on_multi_queue_finished)
            self.multi_upload_screen.back_requested.connect(self._leave_resumed_upload)
            self.multi_upload_screen.auth_recovered.connect(self._on_upload_auth_recovered)
            self._show(self.multi_upload_screen)
            return True

        bc = paused_state["batch_config"]
        self._manga_id = bc["manga_id"]
        # Paused-upload state never persisted the manga title (only its
        # id), so there's nothing to show here without an extra network
        # fetch - UploadProgressScreen/SummaryScreen just fall back to
        # the manga_id-only label in this one path.
        self._manga_title = None
        self._upload_type = bc["upload_type"]
        self._lang = bc.get("language")
        self._group_label = "Resumed upload"
        self._group_config = {
            "is_group_upload": bc.get("is_group_upload"),
            "group_ids": bc.get("group_ids") or [],
            "scanlator_name": bc.get("scanlator_name"),
            "per_file_group_map": bc.get("per_file_group_map"),
        }
        self._last_per_file_group_map = bc.get("per_file_group_map") or {}
        self._last_per_file_scanlator_map = bc.get("per_file_scanlator_map") or {}
        self._last_per_file_language_map = bc.get("per_file_language_map") or {}
        self._per_file_language_map = dict(self._last_per_file_language_map)
        # With the ones that were uploaded before the pause: they count in the summary and the history.
        resumed_files = [*paused_state["files"], *(paused_state.get("completed_files") or ())]
        for f in resumed_files:
            if not f.get("language"):
                norm_path = (
                    f.get("norm_filepath")
                    or (parser_mod.norm_filepath(f["filepath"]) if f.get("filepath") else None)
                )
                f["language"] = (
                    (self._last_per_file_language_map.get(norm_path) if norm_path else None)
                    or self._lang
                )
        # _on_upload_finished normally reads all_files from
        # self.title_review_screen.files - which is None on this path,
        # since resuming skips that screen entirely. Standing in a
        # lightweight object with just the attribute it actually reads
        # avoids needing a parallel copy of _on_upload_finished's logic
        # just for the resume case.
        class _ResumedFilesStandIn:
            """Not a QObject - deliberately. This only exists to satisfy
            _on_upload_finished's getattr(self.title_review_screen,
            "files", []) read, since the resume path skips the real
            TitleReviewScreen entirely. deleteLater() is a no-op stub
            (not the real QObject deferred-deletion mechanism) because
            _cleanup_previous_upload_cycle() and _teardown_screens()
            unconditionally call it on every tracked screen attribute,
            including this one - without this stub, starting a second
            upload cycle (e.g. "Upload Again") after a resumed session
            would raise AttributeError."""
            def __init__(self, files):
                self.files = files
            def deleteLater(self):
                pass
        self.title_review_screen = _ResumedFilesStandIn(resumed_files)

        self._set_step(_STEP_UPLOAD)
        self.upload_progress_screen = UploadProgressScreen.for_resume(paused_state, self.session)
        self.upload_progress_screen.upload_finished.connect(self._on_upload_finished)
        self.upload_progress_screen.back_requested.connect(self._leave_resumed_upload)
        if hasattr(self.upload_progress_screen, "auth_recovered"):
            self.upload_progress_screen.auth_recovered.connect(self._on_upload_auth_recovered)
        self._show(self.upload_progress_screen)
        return True

    def _leave_resumed_upload(self):
        """Back on an upload that was resumed: there is no review to go back to."""
        self._record_uploaded_so_far()
        self._go_home(keep=False)
        self._refresh_home()

    def _record_uploaded_so_far(self):
        """For an upload that is left without its summary."""
        screen = self.upload_progress_screen
        if screen is not None:
            self._record_finished_series(
                self._manga_id, self._manga_title, getattr(self, "_manga_details", None), self._upload_type, self._lang,
                self._group_config, getattr(self.title_review_screen, "files", []), set(screen._final_failed_set),
                self._last_per_file_scanlator_map, self._last_per_file_language_map, self._last_per_file_group_map)

    @staticmethod
    def _format_paused_age(paused_at):
        seconds = max(0, time.time() - paused_at)
        if seconds < 60:
            return "less than a minute ago"
        minutes = int(seconds // 60)
        if minutes < 60:
            return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
        hours = int(minutes // 60)
        if hours < 24:
            return f"{hours} hour{'s' if hours != 1 else ''} ago"
        days = int(hours // 24)
        return f"{days} day{'s' if days != 1 else ''} ago"

    def _advance_to_manga_picker(self):
        self._cleanup_previous_upload_cycle()
        self._set_step(_STEP_MANGA)
        self.picker_screen = PickerScreen(session=self.session, username=self.username)
        self.picker_screen.picker_finished.connect(self._on_picker_finished)
        if hasattr(self.picker_screen, "multi_picker_finished"):
            self.picker_screen.multi_picker_finished.connect(self._on_multi_picker_finished)
        self._show(self.picker_screen)

    def _cleanup_previous_upload_cycle(self):
        """Removes and deletes screens left over from a completed upload
        cycle when starting a new one."""
        self._forget_unfinished()
        for t in list(getattr(self, "_multi_summary_threads", ()) or ()):
            if thread_is_running(t):
                t.quit()
                t.wait(2000)
        self._multi_summary_threads = []
        self._multi_summary_workers = []
        self._multi_jobs = []

        cycle_attrs = (
            "picker_screen", "group_config_screen", "subset_picker_screen",
            "title_review_screen", "upload_progress_screen",
            "summary_screen",
            "multi_attribution_screen", "multi_subset_screen", "multi_review_screen",
            "multi_upload_screen", "multi_summary_screen",
        )
        for attr in cycle_attrs:
            screen = getattr(self, attr, None)
            if screen is None:
                continue
            if hasattr(screen, "stop_background_work"):
                screen.stop_background_work()
            if isinstance(screen, QWidget) and self.stack.indexOf(screen) != -1:
                self.stack.removeWidget(screen)
            screen.deleteLater()
            setattr(self, attr, None)

    # ------------------------------------------------------------------ picker
    def _on_picker_finished(self, folder, manga_id, manga_title, lang, threads, upload_type,
                             chapter_naming, custom_regex, strip_groups, verify_timeout,
                             skip_verification):
        self._folder = folder
        self._manga_id = manga_id
        self._manga_title = manga_title or None
        self._lang = lang
        self._threads = threads
        self._upload_type = upload_type
        self._chapter_naming = chapter_naming or "extract"
        self._custom_regex = custom_regex or None
        self._advanced_strip = strip_groups
        self._verify_timeout = verify_timeout
        self._skip_verification = skip_verification
        self._manga_details = getattr(self.picker_screen, "selected_manga_details", None)

        self.session.headers.update({"Referer": f"https://mangadot.net/manga/{manga_id}/upload"})

        self._set_step(_STEP_ATTRIBUTION)
        self.group_config_screen = GroupConfigScreen(self.session, folder, upload_type=self._upload_type)
        self.group_config_screen.config_finished.connect(self._on_group_config_finished)
        self.group_config_screen.back_requested.connect(
            lambda: (self._set_step(_STEP_MANGA), self._show(self.picker_screen))
        )
        self._show(self.group_config_screen)

    def _on_group_config_finished(self, group_config):
        self._group_config = group_config
        self._group_label = group_config.get("group_name", "-")

        self._scan_and_pick_subset()

    # ------------------------------------------------------------------ scan
    def _scan_and_resolve_files(self, folder, upload_type, default_lang, manga_id, group_config,
                                chapter_naming, custom_regex, advanced_strip, series_prefix=""):
        """Shared directory scan + drift/tag/language/already-uploaded resolution.

        Returns `(files, per_file_language_map)` or `(None, None)` if cancelled or empty.
        """
        custom_renames, custom_extractor = parser_mod.parse_custom_regex_input(custom_regex)

        files, errors = parser_mod.scan_directory_files(
            folder,
            upload_type=upload_type,
            chapter_naming=chapter_naming,
            custom_regex=custom_extractor,
            custom_renames=custom_renames,
            strip_groups=group_config.get("strip_bracket_groups", False) or advanced_strip,
        )

        if errors:
            QMessageBox.warning(self, f"{series_prefix}Some files were skipped", series_prefix + "\n".join(errors[:10]))
        if not files:
            QMessageBox.critical(
                self, f"{series_prefix}No files found",
                f"{series_prefix}No {upload_type} archives (.cbz/.zip) found in:\n{folder}"
            )
            return None, None

        if upload_type == "chapter":
            drift = parser_mod.detect_episode_drift(files)
            if drift:
                msg = QMessageBox(self)
                msg.setWindowTitle(f"{series_prefix}Numbering Conflict Detected")
                msg.setText(
                    f"{series_prefix}Filename sequence and Episode labels disagree "
                    "(this can happen after a season reset or inserted specials).\n\n"
                    f"{len(drift['conflicts'])} file(s) affected.\n"
                    f"Example: '{drift['example_filename']}'\n"
                    f" -> File Index: {drift['example_file_index']:g}\n"
                    f" -> Episode Label: {drift['example_episode_label']:g}\n\n"
                    "How should these be sorted on MangaDot?"
                )
                cont_btn = msg.addButton(f"Continuous (Use Ch {drift['example_file_index']:g})", QMessageBox.AcceptRole)
                msg.addButton(f"Trust Labels (Use Ch {drift['example_episode_label']:g})", QMessageBox.AcceptRole)
                msg.exec()

                mode = "continuous" if msg.clickedButton() == cont_btn else "reset"
                parser_mod.apply_episode_drift_correction(files, mode)
                files.sort(key=lambda x: x["number"])

        approved_tags = group_config.get("approved_tags")
        if approved_tags is not None:
            parser_mod.apply_tag_filter_to_files(files, approved_tags)

        parser_mod.finalize_file_entries(files)

        skipped_paths = {parser_mod.norm_filepath(p) for p in (group_config.get("skipped_paths") or [])}
        if skipped_paths:
            files = [f for f in files if (f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"])) not in skipped_paths]
            if not files:
                QMessageBox.information(self, f"{series_prefix}Nothing left", f"{series_prefix}Every folder was skipped, so there is nothing to upload.")
                return None, None
        folder_scanlators = group_config.get("per_file_scanlator_map") or {}
        for f in files:
            scan = folder_scanlators.get(f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"]))
            if scan:
                f["scanlator"] = scan
                f["groups"] = []

        per_file_language_map = {}

        folder_chosen_langs = {}
        untagged_folders = parser_mod.untagged_group_folders(files)
        if untagged_folders:
            dlg = FolderLanguageDialog(untagged_folders, default_lang, self)
            if series_prefix:
                dlg.setWindowTitle(f"{series_prefix}{dlg.windowTitle()}")
            if dlg.exec() != QDialog.Accepted:
                return None, None
            folder_chosen_langs = parser_mod.apply_folder_languages(files, dlg.languages)

        detected_lang_map = parser_mod.detect_languages_from_files(
            [f for f in files
             if (f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"])) not in folder_chosen_langs]
        )
        if parser_mod.is_languages_mixed(detected_lang_map, dropdown_default=default_lang):
            tagged = {k: v for k, v in detected_lang_map.items() if v}
            untagged_paths = {k for k, v in detected_lang_map.items() if v is None}
            distinct_detected = set(tagged.values())

            breakdown = parser_mod.summarize_language_counts(tagged)
            if len(distinct_detected) > 1:
                lines = [f"{series_prefix}These files appear to be in different languages:\n\n{breakdown}"]
                title = f"{series_prefix}Multiple Languages Detected"
            else:
                lines = [
                    f"{series_prefix}Detected a language tag that differs from your dropdown selection ({default_lang}):\n\n{breakdown}"
                ]
                title = f"{series_prefix}Detected Language Differs From Default"
            if untagged_paths:
                lines.append(
                    f"\n{len(untagged_paths)} file(s) had no language tag detected."
                )

            msg = QMessageBox(self)
            msg.setWindowTitle(title)
            msg.setText("\n".join(lines))
            use_detected_btn = msg.addButton("Use Detected", QMessageBox.YesRole)
            msg.addButton(f"Use {default_lang} (default)", QMessageBox.NoRole)
            skip_btn = None
            if untagged_paths:
                skip_btn = msg.addButton("Skip Untagged", QMessageBox.DestructiveRole)
            layout = msg.layout()
            spacer = QSpacerItem(480, 0, QSizePolicy.Minimum, QSizePolicy.Expanding)
            layout.addItem(spacer, layout.rowCount(), 0, 1, layout.columnCount())
            msg.exec()

            clicked = msg.clickedButton()
            if clicked == skip_btn:
                files = [
                    f for f in files
                    if (f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"])) not in untagged_paths
                ]
                per_file_language_map = tagged
                if not files:
                    QMessageBox.information(
                        self, f"{series_prefix}Nothing left",
                        f"{series_prefix}All files were skipped (no language tag detected)."
                    )
                    return None, None
            elif clicked == use_detected_btn:
                per_file_language_map = tagged

        per_file_language_map.update(
            {p: lang for p, lang in folder_chosen_langs.items() if lang and lang != default_lang}
        )

        if files:
            uploaded = {}           # what was uploaded before, for each group or scanlator
            skip_candidates = []
            for f in files:
                key = config_mod.file_target_key(
                    manga_id, upload_type, default_lang, group_config, f, group_config.get("per_file_group_map"),
                    group_config.get("per_file_scanlator_map"), per_file_language_map)
                if key not in uploaded:
                    uploaded[key] = config_mod.db_uploaded_numbers(key)
                if config_mod._chapter_number_key(f["number"]) in uploaded[key]:
                    skip_candidates.append(f)
            if skip_candidates:
                msg = QMessageBox(self)
                msg.setWindowTitle(f"{series_prefix}Already Uploaded")
                msg.setText(
                    f"{series_prefix}{len(skip_candidates)} file(s) match numbers already recorded as uploaded to "
                    "this exact target (manga/type/language/group) from a previous run.\n\n"
                    "Do you want to skip them?"
                )
                yes_btn = msg.addButton("Skip already uploaded", QMessageBox.YesRole)
                msg.addButton("Keep all", QMessageBox.NoRole)
                msg.exec()

                if msg.clickedButton() == yes_btn:
                    skip_names = {f["filename"] for f in skip_candidates}
                    files = [f for f in files if f["filename"] not in skip_names]
                    if not files:
                        QMessageBox.information(self, f"{series_prefix}Nothing left", f"{series_prefix}All files in this batch were already recorded as uploaded.")
                        return None, None

        return files, per_file_language_map

    def _prepare_files_for_review(self, files, group_config, per_file_language_map, default_lang):
        """Seed resolved per-file language and group attribution fields for TitleReviewScreen."""
        pf_lang = per_file_language_map or {}
        for f in files:
            norm_path = f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"])
            f["language"] = pf_lang.get(norm_path) or default_lang

        gc = group_config or {}
        pf_group_map = gc.get("per_file_group_map") or {}
        pf_group_names = gc.get("per_file_group_names") or {}
        default_ids = gc.get("group_ids") or []
        default_name = gc.get("group_name")
        default_names = [default_name] if (default_name and default_name != "Multiple / Auto-Detected") else []

        for f in files:
            path = f.get("filepath", "")
            norm_p = f.get("norm_filepath") or (parser_mod.norm_filepath(path) if path else "")
            norm_path = os.path.normpath(path) if path else ""
            f_ids = (
                pf_group_map.get(path)
                or (pf_group_map.get(norm_p) if norm_p else None)
                or (pf_group_map.get(norm_path) if norm_path else None)
            )
            f_names = (
                pf_group_names.get(path)
                or (pf_group_names.get(norm_p) if norm_p else None)
                or (pf_group_names.get(norm_path) if norm_path else None)
            )

            if f_ids is not None:
                f["group_ids"] = list(f_ids) if isinstance(f_ids, (list, tuple)) else [f_ids]
                f["group_id"] = f["group_ids"][0] if f["group_ids"] else None
            elif not f.get("scanlator") and default_ids:
                f["group_ids"] = list(default_ids)
                f["group_id"] = default_ids[0]
            else:
                f["group_ids"] = []
                f["group_id"] = None

            if f_names is not None:
                f["groups"] = list(f_names) if isinstance(f_names, (list, tuple)) else [f_names]
            elif not f.get("scanlator") and default_names:
                f["groups"] = list(default_names)
            else:
                f["groups"] = []
        return files

    def _scan_and_pick_subset(self):
        files, pf_lang = self._scan_and_resolve_files(
            self._folder, self._upload_type, self._lang, self._manga_id,
            self._group_config, self._chapter_naming, self._custom_regex,
            self._advanced_strip,
        )
        if not files:
            self._show(self.group_config_screen)
            return

        self._per_file_language_map = pf_lang or {}
        self._scanned_files = files

        if len(files) <= 3:
            self._load_title_review(files)
            return

        self.subset_picker_screen = SubsetPickerScreen(files, upload_type=self._upload_type)
        self.subset_picker_screen.selection_finished.connect(self._load_title_review)
        self.subset_picker_screen.back_requested.connect(
            lambda: self._show(self.group_config_screen)
        )
        self._show(self.subset_picker_screen)

    def _load_title_review(self, files):
        self._set_step(_STEP_REVIEW)
        self._prepare_files_for_review(files, self._group_config, self._per_file_language_map, self._lang)

        self.title_review_screen = TitleReviewScreen(
            files, upload_type=self._upload_type, group_label=self._group_label, session=self.session,
            preview_only=self._is_dry_run, manga_id=self._manga_id, language=self._lang
        )
        self.title_review_screen.review_finished.connect(self._on_review_finished)
        self.title_review_screen.back_requested.connect(self._back_to_subset_or_group)
        self._show(self.title_review_screen)

    def _back_to_subset_or_group(self):
        if self.subset_picker_screen is not None:
            self._show(self.subset_picker_screen)
        else:
            self._show(self.group_config_screen)

    def _on_review_finished(self, files):
        if self._is_dry_run:
            QMessageBox.information(self, "Preview finished", "Everything went through. No files were uploaded.")
            self._go_home(keep=False)
            return

        gc = self._group_config
        self._set_step(_STEP_UPLOAD)

        per_file_group_map, per_file_scanlator_map, per_file_language_map = parser_mod.build_upload_routing_maps(
            files, gc.get("per_file_group_map"), self._per_file_language_map
        )
        self._last_per_file_group_map = per_file_group_map
        self._last_per_file_scanlator_map = per_file_scanlator_map
        self._last_per_file_language_map = per_file_language_map

        # Back in the review after a pause: this upload takes the place of the one that was saved.
        earlier = getattr(self.upload_progress_screen, "run_id", None)
        stitch_spreads = getattr(self.title_review_screen, "stitch_spreads", False)
        auto_volume_cover = getattr(self.title_review_screen, "auto_volume_cover", False)

        self.upload_progress_screen = UploadProgressScreen(
            files, self.session, self._manga_id, gc.get("group_ids") or [], self._upload_type,
            self._lang, gc.get("scanlator_name"), self._threads,
            per_file_group_map=per_file_group_map,
            verify_timeout=self._verify_timeout,
            current_user_id=self.user_id,
            is_group_upload=gc.get("is_group_upload"),
            per_file_scanlator_map=per_file_scanlator_map,
            per_file_language_map=per_file_language_map,
            manga_title=self._manga_title,
            skip_verification=self._skip_verification,
            stitch_spreads=stitch_spreads,
            auto_volume_cover=auto_volume_cover,
            run_id=earlier if isinstance(earlier, str) else None,
        )
        self.upload_progress_screen.upload_finished.connect(self._on_upload_finished)
        self.upload_progress_screen.back_requested.connect(self._on_upload_back_requested)
        if hasattr(self.upload_progress_screen, "auth_recovered"):
            self.upload_progress_screen.auth_recovered.connect(self._on_upload_auth_recovered)
        self._show(self.upload_progress_screen)

    def _on_upload_auth_recovered(self, session, username, user_id, auth_label):
        """Syncs updated auth credentials and sidebar label back from mid-upload recovery."""
        self.session = session
        if username:
            self.username = username
        if user_id is not None:
            self.user_id = user_id
        if username:
            self._account = SimpleNamespace(username=username, user_id=self.user_id, session=session,
                                            label=auth_label, detail="Signed in")
            self._signed_in_with = self._login_key()
            self._show_account()

    def _on_upload_back_requested(self):
        self._set_step(_STEP_REVIEW)
        if isinstance(self.title_review_screen, TitleReviewScreen):
            self._record_uploaded_so_far()
            self.title_review_screen.keep_files(self.upload_progress_screen._final_failed_set)
        # title_review_screen is always set by this point - it's the only
        # path that leads into the upload screen - so this is the normal
        # case. The elif/else are defensive fallbacks only.
        if self.title_review_screen is not None:
            self._show(self.title_review_screen)
        elif self.subset_picker_screen is not None:
            self._show(self.subset_picker_screen)
        else:
            self._show(self.group_config_screen)

    def _record_finished_series(self, manga_id, manga_title, manga_details, upload_type, default_lang,
                                group_config, all_files, failed_set, per_file_scanlator_map,
                                per_file_language_map, per_file_group_map=None):
        uploaded_files = [f for f in all_files if f["filename"] not in failed_set]
        if not uploaded_files:
            return
        gc = group_config or {}
        target_buckets = {}
        for f in uploaded_files:
            norm_path = (
                f.get("norm_filepath")
                or (parser_mod.norm_filepath(f["filepath"]) if f.get("filepath") else None)
            )
            lang = (
                f.get("language")
                or (per_file_language_map.get(norm_path) if norm_path else None)
                or default_lang
            )
            key = config_mod.file_target_key(
                manga_id, upload_type, lang, gc, {**f, "norm_filepath": norm_path, "language": lang},
                per_file_group_map or gc.get("per_file_group_map"), per_file_scanlator_map)
            target_buckets.setdefault(key, []).append(f)

        meta = manga_details or {}
        groups = []
        group_label = gc.get("group_name")
        if group_label and group_label != "-":
            groups.append(group_label)
        if per_file_scanlator_map:
            for sc in per_file_scanlator_map.values():
                if sc and sc not in groups:
                    groups.append(sc)

        config_mod.db_record_batch_completion(
            target_buckets,
            {
                "manga_id": manga_id,
                "title": manga_title or meta.get("title"),
                "alt_titles": meta.get("alt_titles") or ([meta.get("alt_title")] if meta.get("alt_title") else []),
                "origin": meta.get("origin"),
                "groups": groups,
                "chapters_pushed": [f.get("number") for f in uploaded_files],
                "username": self.username,
                "cover_url": meta.get("cover_url"),
                "mangadot_url": f"https://mangadot.net/manga/{manga_id}",
                "user_uploads_url": f"https://mangadot.net/user/{self.username}/uploads?series={manga_id}" if self.username else None,
            },
        )

    def _on_upload_finished(self, failed_set, elapsed):
        self._set_step(_STEP_DONE)
        all_files = getattr(self.title_review_screen, "files", [])

        self._record_finished_series(
            self._manga_id, self._manga_title, getattr(self, "_manga_details", None),
            self._upload_type, self._lang, self._group_config,
            all_files, failed_set, self._last_per_file_scanlator_map,
            self._last_per_file_language_map, self._last_per_file_group_map,
        )

        # 1. Initialize the UI strictly with data (no network session passed)
        self.summary_screen = SummaryScreen(
            self._manga_id, self._upload_type, self.username,
            self._group_label, all_files, failed_set, elapsed,
            per_file_group_map=self._last_per_file_group_map,
            per_file_scanlator_map=self._last_per_file_scanlator_map,
            is_group_upload=self._group_config.get("is_group_upload"),
            batch_group_ids=self._group_config.get("group_ids") or [],
            saved_set=set(getattr(self.upload_progress_screen, "saved_filenames", None) or ()),
            cancelled=getattr(self.upload_progress_screen, "_cancel_requested", False) is True,
        )
        self.summary_screen.done_requested.connect(self._go_home)
        self.summary_screen.upload_again_requested.connect(self._advance_to_manga_picker)
        self._show(self.summary_screen)

        # 2. Spin up the backend worker natively in the orchestrator
        self._summary_thread = QThread()
        self._summary_worker = _SummaryDetailsWorker(
            self.session, self._manga_id, self._upload_type, self.user_id
        )
        self._summary_worker.moveToThread(self._summary_thread)
        self._summary_thread.started.connect(self._summary_worker.run)

        # 3. Pipe the background data directly to the UI when it's done
        self._summary_worker.finished.connect(self.summary_screen.set_details)
        self._summary_worker.finished.connect(self._summary_thread.quit)
        self._summary_worker.finished.connect(self._summary_worker.deleteLater)
        self._summary_thread.finished.connect(self._summary_thread.deleteLater)
        self._summary_thread.start()

    # ------------------------------------------------------------------ multi-series flow
    def _on_multi_picker_finished(self, jobs, threads, chapter_naming, custom_regex,
                                  strip_groups, verify_timeout, skip_verification):
        self._multi_jobs = list(jobs)
        self._threads = threads
        self._chapter_naming = chapter_naming or "extract"
        self._custom_regex = custom_regex or None
        self._advanced_strip = strip_groups
        self._verify_timeout = verify_timeout
        self._skip_verification = skip_verification

        self._set_step(_STEP_ATTRIBUTION)
        self.multi_attribution_screen = MultiAttributionScreen(self.session, self._multi_jobs)
        self.multi_attribution_screen.configs_finished.connect(self._on_multi_attribution_finished)
        self.multi_attribution_screen.back_requested.connect(
            lambda: (self._set_step(_STEP_MANGA), self._show(self.picker_screen))
        )
        self._show(self.multi_attribution_screen)

    def _on_multi_attribution_finished(self, jobs):
        self._multi_jobs = list(jobs)
        self._scan_and_pick_subset_multi()

    def _scan_and_pick_subset_multi(self):
        valid_jobs = []
        total = len(self._multi_jobs)
        for idx, job in enumerate(self._multi_jobs):
            prefix = f"[{idx + 1}/{total}: {job.target_label}] "
            naming = self._chapter_naming if job.upload_type == "chapter" else "extract"
            files, pf_lang = self._scan_and_resolve_files(
                job.folder,
                job.upload_type,
                job.language,
                job.manga_id,
                job.group_config or {},
                naming,
                self._custom_regex,
                self._advanced_strip,
                series_prefix=prefix,
            )
            if not files:
                continue
            job.scanned_files = files
            job.per_file_language_map = pf_lang or {}
            valid_jobs.append(job)

        if not valid_jobs:
            self._show(self.multi_attribution_screen)
            return

        self._multi_jobs = valid_jobs
        if any(len(j.scanned_files) > 3 for j in self._multi_jobs):
            self.multi_subset_screen = MultiSubsetScreen(self._multi_jobs)
            self.multi_subset_screen.selection_finished.connect(self._load_multi_title_review)
            self.multi_subset_screen.back_requested.connect(
                lambda: self._show(self.multi_attribution_screen)
            )
            self._show(self.multi_subset_screen)
        else:
            self.multi_subset_screen = None
            self._load_multi_title_review(self._multi_jobs)

    def _load_multi_title_review(self, jobs):
        self._set_step(_STEP_REVIEW)
        self._multi_jobs = list(jobs)
        for job in self._multi_jobs:
            files = list(job.scanned_files or [])
            self._prepare_files_for_review(
                files, job.group_config or {}, job.per_file_language_map or {}, job.language
            )
            job.review_files = files

        self.multi_review_screen = MultiReviewScreen(
            self._multi_jobs, session=self.session, preview_only=self._is_dry_run
        )
        self.multi_review_screen.review_finished.connect(self._on_multi_review_finished)
        self.multi_review_screen.back_requested.connect(
            lambda: self._show(
                self.multi_subset_screen if self.multi_subset_screen is not None
                else self.multi_attribution_screen
            )
        )
        self._show(self.multi_review_screen)

    def _on_multi_review_finished(self, jobs):
        if self._is_dry_run:
            QMessageBox.information(
                self, "Preview finished",
                f"All {len(jobs)} series went through. No files were uploaded."
            )
            self._go_home(keep=False)
            return

        self._multi_jobs = list(jobs)
        self._set_step(_STEP_UPLOAD)
        self.multi_upload_screen = MultiUploadHostScreen(
            self._multi_jobs,
            self.session,
            self._threads,
            self._verify_timeout,
            self._skip_verification,
            current_user_id=self.user_id,
        )
        self.multi_upload_screen.series_completed.connect(self._on_multi_series_completed)
        self.multi_upload_screen.queue_finished.connect(self._on_multi_queue_finished)
        self.multi_upload_screen.auth_recovered.connect(self._on_upload_auth_recovered)
        self.multi_upload_screen.back_requested.connect(self._back_to_multi_review)
        self._show(self.multi_upload_screen)

    def _back_to_multi_review(self):
        self._set_step(_STEP_REVIEW)
        self._show(self.multi_review_screen)

    def _on_multi_series_completed(self, job):
        self._record_finished_series(
            job.manga_id,
            job.manga_title,
            job.manga_details,
            job.upload_type,
            job.language,
            job.group_config or {},
            job.review_files or [],
            job.failed_set or set(),
            job.last_per_file_scanlator_map or {},
            job.last_per_file_language_map or {},
            job.last_per_file_group_map or {},
        )

    def _on_multi_queue_finished(self, jobs):
        self._multi_jobs = list(jobs)
        self._set_step(_STEP_DONE)
        self.multi_summary_screen = MultiSummaryScreen(self._multi_jobs, self.username)
        self.multi_summary_screen.done_requested.connect(self._go_home)
        self.multi_summary_screen.upload_again_requested.connect(self._advance_to_manga_picker)
        self._show(self.multi_summary_screen)

        self._multi_summary_threads = []
        self._multi_summary_workers = []
        for idx, job in enumerate(self._multi_jobs):
            thread = QThread()
            worker = _SummaryDetailsWorker(self.session, job.manga_id, job.upload_type, self.user_id)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.finished.connect(
                lambda details, cover_bytes, chapter_map, _i=idx: (
                    self.multi_summary_screen.set_series_details(_i, details, cover_bytes, chapter_map)
                    if self.multi_summary_screen is not None and shiboken6.isValid(self.multi_summary_screen)
                    else None
                )
            )
            worker.finished.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            self._multi_summary_threads.append(thread)
            self._multi_summary_workers.append(worker)
            thread.start()


def _hide_child_consoles():
    """Frozen (PyInstaller --windowed) Windows builds only.

    A windowed exe has no console of its own, so every console program it
    spawns (7z.exe, tasklist, taskkill, wmic, powershell, ...) gets a
    brand-new console window that flashes on screen. Rather than touching
    every subprocess call site, default CREATE_NO_WINDOW onto any Popen
    that doesn't already pass its own creationflags. The browser launches
    in auth.py pass CREATE_NEW_PROCESS_GROUP, so they are left alone.
    Does nothing when running from source, so dev runs are unchanged.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    import subprocess
    _orig_init = subprocess.Popen.__init__

    def _init(self, *args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        _orig_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _init


def _wire_app_lifecycle(app, settings, notifier=None):
    """Connects the one Settings window, the uploader windows and the reminders. Returns
    the function that opens an uploader window. Closing the last one quits, unless the
    compressor is still open."""
    if notifier is not None:
        app.aboutToQuit.connect(notifier.stop)
    from mangadot_app.gui import workers, web_login_dialog
    app.aboutToQuit.connect(web_login_dialog.shutdown_shared_web_profile)
    app.aboutToQuit.connect(lambda: workers.wait_all_active(1500))

    app._open_windows = []

    def _on_main_window_closed(win):
        if win in app._open_windows:
            app._open_windows.remove(win)
        if app._open_windows:
            return
        if shiboken6.isValid(settings):
            settings.close()
        compressor_window = getattr(app, "_compressor_window", None)
        if compressor_window is None or not compressor_window.isVisible():
            app.quit()

    def _on_signed_in():
        updater = getattr(app, "_update_controller", None)
        if updater is not None:             # the connection works like this, so updates can use it too
            updater.settings_confirmed(settings.proxy_url, settings.proxy_no_verify)

    def open_window(action="", folders=()):
        window = MainWindow(settings)
        window.window_closed.connect(_on_main_window_closed)
        window.new_window_requested.connect(open_window)
        window.signed_in.connect(_on_signed_in)
        if app._open_windows and not window.isMaximized():      # not exactly on top of the last one
            window.move(window.pos() + QPoint(30, 30) * len(app._open_windows))
        app._open_windows.append(window)
        window.show()
        window.raise_()
        window.activateWindow()
        window.begin(action, folders)
        return window

    def _on_settings_confirmed():
        if settings.debug_enabled:
            debugging.enable_debug_logging()

    def _on_settings_closed(_result):
        for window in list(app._open_windows):
            window.settings_closed()

    def _on_window_size_reset():
        for window in list(app._open_windows):
            window.reset_window_size()

    settings.settings_confirmed.connect(_on_settings_confirmed)
    settings.finished.connect(_on_settings_closed)
    settings.window_size_reset_requested.connect(_on_window_size_reset)
    return open_window


def _wire_updates(app, settings):
    """Creates the update controller and connects it to Settings and to the open windows."""
    from mangadot_app.gui.update_ui import UpdateController

    from mangadot_app.gui.compressor_window import compressor_is_running

    def _busy_reason():
        if compressor_is_running():
            return "The image compressor is running. Update when it has finished."
        return next((reason for w in list(app._open_windows) if (reason := w.busy_reason())), "")

    def _quit_for_update():
        for w in list(app._open_windows):
            w.close()
        settings.close()
        app.quit()

    updater = UpdateController(app, busy_reason=_busy_reason, quit_app=_quit_for_update)
    app._update_controller = updater
    app.aboutToQuit.connect(updater.stop)
    settings.attach_updates(updater)
    return updater


def main():
    _hide_child_consoles()
    _install_fault_handler()
    _install_crash_handler()

    # Silence harmless Qt font-db fallback probing warnings for rare scripts
    # when primary UI fonts delegate to Windows fallback faces.
    from PySide6.QtCore import QLoggingCategory
    QLoggingCategory.setFilterRules("qt.text.font.db=false\nqt.qpa.fonts=false")

    app = QApplication(sys.argv)
    app.setApplicationName("MangaDot Uploader")
    from mangadot_app.gui import install_gui_thread_gc
    install_gui_thread_gc(app)   # free Qt objects on the GUI thread only
    
    from PySide6.QtGui import QIcon
    icon_path = Path(__file__).resolve().parent / "mangadot_app" / "assets" / "favicon.ico"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    app.setStyle("Fusion")
    app.setFont(theme.base_font())
    theme.apply_theme(app)

    # Upload reminders: checked every minute while the app is open, on every
    # screen. Clicking a notification opens My uploads in the newest window.
    from mangadot_app.gui.reminder_notifier import ReminderNotifier
    app._reminder_notifier = ReminderNotifier(app)

    def _open_my_uploads_from_notification():
        windows = [w for w in getattr(app, "_open_windows", []) if w.isVisible()]
        if not windows:
            return
        window = windows[-1]
        window.showNormal()
        window.raise_()
        window.activateWindow()
        window._open_upload_history()

    app._reminder_notifier.open_requested.connect(_open_my_uploads_from_notification)
    app._reminder_notifier.start()

    settings = SettingsDialog()
    open_window = _wire_app_lifecycle(app, settings, notifier=app._reminder_notifier)
    updater = _wire_updates(app, settings)
    window = open_window()

    def _once_running():
        from mangadot_app import update_helper, version
        from mangadot_app.gui.update_ui import show_startup_news
        update_helper.report_started(version.__version__)
        updater.start()
        show_startup_news(window)

    QTimer.singleShot(0, _once_running)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()