"""The update banner, the What's new window, and the controller behind them.

One UpdateController lives on the application (like ReminderNotifier). Every
window shows its own UpdateBanner; they all follow the controller, so a choice
made in one window shows in the others.
"""
import logging

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QTextBrowser, QVBoxLayout,
)

from .. import updates, version
from . import glass, theme, workers
from .theme import Color
from .widgets import Backdrop, action_button, GlyphTile, heading

logger = logging.getLogger(__name__)

IDLE, AVAILABLE, DOWNLOADING, READY, INSTALLING = "idle", "available", "downloading", "ready", "installing"


def controller():
    """The running app's controller, or None (tests, tools)."""
    return getattr(QApplication.instance(), "_update_controller", None)


def open_web_page(url):
    url = QUrl(url)
    if url.scheme() == "https":
        QDesktopServices.openUrl(url)


class _PrepareWorker(workers.AbortableWorker):
    progress = Signal(int, int)
    finished = Signal(object, str)      # plan path or None, error text ('' when cancelled)

    def __init__(self, info, proxy_url, proxy_no_verify):
        super().__init__()
        self._args = (info, proxy_url, proxy_no_verify)
        self._last_percent = -1

    def _report(self, done, total):
        percent = done * 100 // max(1, total)
        if percent != self._last_percent:
            self._last_percent = percent
            self.progress.emit(done, total)

    def run(self):
        info, proxy_url, proxy_no_verify = self._args
        try:
            plan = updates.prepare(info, proxy_url=proxy_url, proxy_no_verify=proxy_no_verify,
                                   progress=self._report, cancelled=self.abort_event.is_set)
        except updates.UpdateCancelled:
            self.finished.emit(None, "")
        except updates.UpdateError as e:
            self.finished.emit(None, str(e))
        except Exception as e:
            logger.exception("updates: preparing the update failed")
            self.finished.emit(None, f"The update could not be prepared: {e}")
        else:
            self.finished.emit(plan, "")


def _check(proxy_url, proxy_no_verify):
    """(update or None, error text)"""
    try:
        return updates.check(proxy_url, proxy_no_verify), ""
    except updates.UpdateError as e:
        return None, str(e)
    except Exception as e:
        logger.exception("updates: check failed")
        return None, f"The update check failed: {e}"


class UpdateController(QObject):
    """`busy_reason()` returns why the app must not be closed now ('' when it
    may), and `quit_app()` closes it."""
    changed = Signal()                          # banner state
    check_finished = Signal(object, str)        # update or None, error text

    def __init__(self, parent=None, busy_reason=None, quit_app=None):
        super().__init__(parent)
        self._busy_reason = busy_reason or (lambda: "")
        self._quit_app = quit_app or QApplication.quit
        self.kind = updates.install_kind()
        self.info = None
        self.state = IDLE
        self.message = ""
        self.progress = 0
        self.checking = False
        self._checked = False                   # the automatic check runs once each time the app is opened
        self._hidden = False
        self._plan = None
        self._worker = None
        self._proxy = (None, False)

    def busy(self):
        """Why nothing may be interrupted or cleared right now, '' when it may."""
        return self._busy_reason()

    # -- checking ------------------------------------------------------------
    def start(self):
        """The check at startup. Someone who uses a proxy types it in Settings
        each time, so for them, and the first time, it waits for `settings_confirmed`:
        until Done is clicked there or someone is signed in."""
        self._offer(updates.cached_update())
        if updates.may_check_before_settings():
            self._automatic_check()

    def settings_confirmed(self, proxy_url, proxy_no_verify):
        self._proxy = (proxy_url or None, bool(proxy_no_verify))
        updates.remember_proxy_use(proxy_url)
        self._automatic_check()

    def _automatic_check(self):
        if not self.checking and not self._checked and updates.checks_enabled():
            self._checked = True
            self._run_check(self._on_automatic_result)

    def check_now(self, proxy_url=None, proxy_no_verify=False):
        """The button in Settings: always asks, and brings back a skipped version."""
        if self.checking or self.state in (DOWNLOADING, INSTALLING):
            return
        self._proxy = (proxy_url or None, bool(proxy_no_verify))
        self._run_check(self._on_manual_result)

    def _run_check(self, on_result):
        self.checking = True
        workers.run_callable(_check, *self._proxy, on_finished=on_result, owner=self)

    def _on_automatic_result(self, result):
        self.checking = False
        info, error = result
        if error:
            logger.info("updates: %s", error)       # offline and similar: say nothing
            self._checked = False
            return
        if self.state in (IDLE, AVAILABLE):
            self._offer(info)

    def _on_manual_result(self, result):
        self.checking = False
        info, error = result
        if info is not None:
            self._hidden = False
            if self.state in (IDLE, AVAILABLE) or self.info != info:
                self._plan = None
                self._set(AVAILABLE, info=info)
        self.check_finished.emit(info, error)

    def _offer(self, info):
        if info is not None and updates.wants_notice(info):
            self._set(AVAILABLE, info=info)

    def _set(self, state, message="", info=None):
        self.state = state
        self.message = message
        if info is not None:
            self.info = info
        self.changed.emit()

    # -- what the banner shows -------------------------------------------------
    def visible(self):
        return self.info is not None and self.state != IDLE and not self._hidden

    def can_install(self):
        return self.kind == "folder" and self.info is not None and self.info.verified

    def later(self):
        updates.snooze()
        self._hidden = True
        self.changed.emit()

    def skip(self):
        updates.skip(self.info.version)
        self._hidden = True
        self.changed.emit()

    # -- installing ------------------------------------------------------------
    def update_and_restart(self):
        if self.state == READY:
            self._install()
            return
        if self.state != AVAILABLE or not self.can_install():
            return
        busy = self._busy_reason()
        if busy:
            self._set(AVAILABLE, busy)
            return
        self.progress = 0
        self._set(DOWNLOADING)
        self._worker = _PrepareWorker(self.info, *self._proxy)
        self._worker.progress.connect(self._on_progress)
        workers.run_worker(self._worker, on_finished=self._on_prepared, owner=self)

    def cancel_download(self):
        if self._worker is not None:
            self._worker.abort()

    def stop(self):
        """App exit: let a download end quickly."""
        self.cancel_download()

    def _on_progress(self, done, total):
        self.progress = done * 100 // max(1, total)
        self.changed.emit()

    def _on_prepared(self, plan, error):
        self._worker = None
        if plan is None:
            self._set(AVAILABLE, error)
            return
        self._plan = plan
        self._install()

    def _install(self):
        # Checked again: an upload may have been started during the download.
        busy = self._busy_reason()
        if busy:
            self._set(READY, busy)
            return
        self._set(INSTALLING)
        try:
            updates.start_helper(self._plan, self._proxy[0])
        except updates.UpdateError as e:
            self._set(READY, str(e))
            return
        self._quit_app()


class UpdateBanner(QFrame):
    """One line across the top of a window, two when the window is narrow.
    Hidden while there is nothing to say."""
    height_changed = Signal()
    BREAKPOINT = 900

    def __init__(self, parent=None, source=None):
        super().__init__(parent)
        self.setProperty("glass", "true")
        self._source = source if source is not None else controller()
        self._layout = QBoxLayout(QBoxLayout.TopToBottom, self)
        self._layout.setContentsMargins(12, 8, 12, 8)
        self._layout.setSpacing(6)
        info_row = QHBoxLayout()
        info_row.setSpacing(12)
        self._tile = GlyphTile("download", pixel_size=17, size=36)
        info_row.addWidget(self._tile, 0, Qt.AlignVCenter)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.title = QLabel("")
        self.title.setWordWrap(True)
        self.detail = QLabel("")
        self.detail.setProperty("role", "hint")
        self.detail.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        texts.addWidget(self.title)
        texts.addWidget(self.detail)
        texts.addWidget(self.bar)
        info_row.addLayout(texts, 1)
        self._layout.addLayout(info_row, 1)

        self.notes_button = self._button("What's new", "secondary", self._show_notes)
        self.update_button = self._button("Update and restart", "primary", self._on_update)
        self.later_button = self._button("Later", "flat", lambda: self._source.later())
        self.skip_button = self._button("Skip this version", "flat", lambda: self._source.skip())
        self.cancel_button = self._button("Cancel", "flat", lambda: self._source.cancel_download())
        self.buttons = (self.notes_button, self.update_button, self.later_button,
                        self.skip_button, self.cancel_button)
        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        button_row.addStretch(1)
        for button in self.buttons:
            button_row.addWidget(button, 0, Qt.AlignVCenter)
        self._layout.addLayout(button_row)

        self.apply_theme_colors()
        self.setVisible(False)
        if self._source is not None:
            self._source.changed.connect(self.refresh)
            self.refresh()

    @staticmethod
    def _button(text, variant, on_click):
        button = action_button(text, variant)
        button.setProperty("compact", "true")
        button.setMinimumHeight(32)
        button.clicked.connect(lambda _checked=False: on_click())
        return button

    def resizeEvent(self, event):
        wide = event.size().width() >= self.BREAKPOINT
        self._layout.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
        super().resizeEvent(event)

    def apply_theme_colors(self):
        self.title.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; font-weight: 600; background: transparent;")

    def refresh(self):
        source = self._source
        was_visible = not self.isHidden()
        visible = source.visible()
        if visible:
            self._fill(source)
        self.setVisible(visible)
        if visible != was_visible:
            self.height_changed.emit()

    def _fill(self, source):
        info, state = source.info, source.state
        installable = source.can_install()
        self.title.setText(f"MangaDot Uploader {info.version} is available")
        if state == DOWNLOADING:
            detail = f"Downloading and checking the update ({source.progress}%)"
        elif state == INSTALLING:
            detail = "Closing to install the update. The uploader opens again by itself."
        elif source.message:
            detail = source.message
        elif state == READY:
            detail = "Downloaded and ready to install."
        elif installable and info.requirements_changed:
            detail = f"You have {version.__version__}. This update also installs Python packages, which can take a few minutes."
        elif installable:
            detail = f"You have {version.__version__}. The uploader closes and opens again by itself."
        elif source.kind == "git":
            detail = f"You have {version.__version__} in a git checkout. Use git pull to update."
        else:
            detail = f"You have {version.__version__}. Download the new version from the release page."
        self.detail.setText(detail)
        self.bar.setVisible(state == DOWNLOADING)
        self.bar.setValue(source.progress)
        choosing = state in (AVAILABLE, READY)
        self.notes_button.setVisible(choosing and bool(info.notes))
        self.update_button.setText("Update and restart" if installable else "Open release page")
        self.update_button.setVisible(choosing)
        self.later_button.setVisible(choosing)
        self.skip_button.setVisible(choosing)
        self.cancel_button.setVisible(state == DOWNLOADING)

    def _on_update(self):
        if self._source.can_install():
            self._source.update_and_restart()
        else:
            open_web_page(self._source.info.page_url)

    def _show_notes(self):
        info = self._source.info
        _news_about(info, self.window()).exec()


class _NotesView(QTextBrowser):
    """Release notes as text: loads no pictures or files, opens only https links."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenLinks(False)
        self.anchorClicked.connect(lambda url: open_web_page(url.toString()))

    def loadResource(self, _kind, _url):
        return None


class WhatsNewDialog(QDialog):
    """The notes of one release. "Full changelog" shows all versions in the same window."""

    def __init__(self, notes, title, page_url=None, parent=None, subtitle="MangaDot Uploader release notes",
                 unreleased_here=""):
        """`unreleased_here`: notes of a version the installed changelog does not know yet."""
        super().__init__(parent)
        glass.attach(self)
        self._notes = notes or "The release notes are on the release page."
        self._title = title
        self._changelog = "\n\n".join(filter(None, (unreleased_here, updates.full_changelog())))
        self._showing_all = False
        self.setWindowTitle("MangaDot Uploader - What's new")
        page_url = page_url or f"{version.RELEASES_URL}/tag/v{version.__version__}"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        backdrop = Backdrop()
        outer.addWidget(backdrop)
        layout = QVBoxLayout(backdrop)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        header = heading(title, subtitle, glyph="info")
        self.title_label = header.findChild(QLabel)
        layout.addWidget(header)
        self.view = _NotesView()
        self._show_text(self._notes)
        layout.addWidget(self.view, 1)
        row = QHBoxLayout()
        row.setSpacing(10)
        release_button = action_button("Open release page", "flat", "open")
        release_button.clicked.connect(lambda: open_web_page(page_url))
        self.changelog_button = action_button("Full changelog", "secondary", "list")
        self.changelog_button.setAutoDefault(False)
        self.changelog_button.clicked.connect(self._toggle_changelog)
        row.addWidget(self.changelog_button)
        row.addWidget(release_button)
        row.addStretch(1)
        close_button = action_button("Close", "primary")
        close_button.setDefault(True)
        close_button.clicked.connect(self.accept)
        row.addWidget(close_button)
        layout.addLayout(row)
        self.changelog_button.setVisible(bool(self._changelog))
        self.apply_theme_colors()
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(760, int(screen.width() * 0.9)), min(620, int(screen.height() * 0.85)))

    def _show_text(self, markdown):
        self.view.document().setMarkdown(
            markdown, QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML)
        self.view.moveCursor(QTextCursor.Start)

    def _toggle_changelog(self):
        self._showing_all = not self._showing_all
        self._show_text(self._changelog if self._showing_all else self._notes)
        self.title_label.setText("Changelog" if self._showing_all else self._title)
        self.changelog_button.setText("Only this release" if self._showing_all else "Full changelog")

    def apply_theme_colors(self):
        self.view.setStyleSheet(
            f"QTextBrowser {{ background-color: {theme.INPUT_BG}; border: 1px solid {theme.GLASS_BORDER};"
            f" border-radius: {theme.RADIUS_MD}px; padding: 10px; color: {Color.TEXT_PRIMARY}; }}")


def _news_about(info, parent):
    """The notes of a version that is not installed yet."""
    notes = info.notes
    if notes and not updates.changelog_sections(notes):
        notes = f"## {info.version}\n\n{notes}"
    return WhatsNewDialog(info.notes, f"What's new in {info.version}", info.page_url, parent,
                          subtitle=f"New version available. You have {version.__version__}.", unreleased_here=notes)


def show_whats_new(parent=None):
    """The newest release: the available update when one is known, else this version."""
    source = controller()
    info = (source.info if source is not None else None) or updates.cached_update()
    if info is not None and info.notes and updates.is_newer(info.version, version.__version__):
        _news_about(info, parent).exec()
    else:
        show_this_version(parent)


def show_this_version(parent=None, since=None):
    """This version's notes, plus those of any version skipped on the way from `since`."""
    title = f"What's new in {version.__version__}"
    WhatsNewDialog(updates.release_notes(since), title, parent=parent, subtitle=f"You have version {version.__version__}.").exec()


def show_startup_news(parent=None):
    """Once, right after an update: what changed, or why the update was undone."""
    result = updates.take_result() if updates.install_kind() == "folder" else None
    previous = updates.claim_whats_new()
    if result and result.get("status") != "updated":
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(parent)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Update not installed")
        undone = "" if result.get("status") == "broken" else \
            f"\n\nYou still have version {version.__version__}, and nothing else changed."
        box.setText(f"{result.get('message') or 'The update could not be installed.'}{undone}")
        box.setInformativeText(f"Details are in {updates.install_root() / updates.WORK_DIR / 'helper.log'}")
        box.exec()
    elif previous is not None:
        show_this_version(parent, since=previous or None)
