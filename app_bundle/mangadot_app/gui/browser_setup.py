"""Asks before it downloads the sign-in browser, and shows how far it is."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QProgressBar, QVBoxLayout

from .. import browser_part
from . import glass, workers
from .widgets import Backdrop, action_button, heading, hint_label


class _InstallWorker(workers.AbortableWorker):
    progress = Signal(int, int)         # MB so far and in total; 0, 0 while the files are unpacked
    finished = Signal(str)              # what went wrong, or ""

    def __init__(self, proxy_url):
        super().__init__()
        self._proxy_url = proxy_url
        self._last = None

    def _report(self, done, total):
        now = (done // 1_000_000, total // 1_000_000)
        if now != self._last:
            self._last = now
            self.progress.emit(*now)

    def run(self):
        try:
            error = browser_part.install(self._report, self.abort_event, self._proxy_url)
        except Exception as e:
            browser_part.logger.exception("browser part: the installation failed")
            error = f"The sign-in browser could not be installed: {e}"
        self.finished.emit(error)


class BrowserSetupDialog(QDialog):
    """Accepted once the browser is installed."""

    def __init__(self, proxy_url=None, parent=None):
        super().__init__(parent)
        glass.attach(self)
        self._proxy_url = proxy_url
        self._worker = None
        self._unpacking = False
        self.setWindowTitle("MangaDot Uploader - Sign-in browser")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        backdrop = Backdrop()
        outer.addWidget(backdrop)
        layout = QVBoxLayout(backdrop)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(heading("Download the sign-in browser?",
                                 "To sign in here without an Upload Token, the app needs a browser of its own.",
                                 glyph="globe"))
        self.status = hint_label(f"It is a {browser_part.DOWNLOAD_MB} MB download and takes {browser_part.DISK_MB} MB "
                                 "of space. This happens only once. With an Upload Token you don't need it.")
        layout.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setVisible(False)
        layout.addWidget(self.bar)
        layout.addStretch(1)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        self.cancel_button = action_button("Not now", "secondary")
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.cancel_button)
        self.download_button = action_button("Download", "primary", "download")
        self.download_button.clicked.connect(self.start)
        row.addWidget(self.download_button)
        layout.addLayout(row)
        self.setMinimumWidth(480)

    def start(self):
        if self._worker is not None:
            return
        self.download_button.setVisible(False)
        self.cancel_button.setText("Cancel")
        self.status.setText("Starting the download...")
        self.bar.setRange(0, 0)
        self.bar.setVisible(True)
        self._worker = _InstallWorker(self._proxy_url)
        self._worker.progress.connect(self._on_progress)
        workers.run_worker(self._worker, on_finished=self._on_finished, owner=self)

    def _on_progress(self, done, total):
        if self._worker is None:
            return
        self._unpacking = total == 0
        self.cancel_button.setEnabled(not self._unpacking)
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        self.status.setText("Installing. This takes a moment..." if self._unpacking
                            else f"Downloading: {done} of {total} MB")

    def _on_finished(self, error):
        self._worker = None
        self._unpacking = False
        if not error:
            self.accept()
            return
        self.bar.setVisible(False)
        self.status.setText(error)
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText("Close")
        self.download_button.setText("Try again")
        self.download_button.setVisible(True)

    def reject(self):
        """Also for Esc and the X. Unpacking takes seconds and is not interrupted."""
        if self._unpacking:
            return
        if self._worker is not None:
            self._worker.abort()
            self._worker = None
        super().reject()


def offer(req_session, parent=None) -> str:
    """"" when the browser is there now, otherwise a sentence that says why not."""
    if not browser_part.can_install():
        return "The in-app browser is not available here."
    proxies = getattr(req_session, "proxies", None) or {}
    dialog = BrowserSetupDialog(proxies.get("https") or proxies.get("http"), parent)
    if dialog.exec() != QDialog.Accepted:
        return "The sign-in browser is not installed."
    return ""
