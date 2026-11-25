"""Checks upload reminders while the app is open and notifies when one is due.

Runs at application level (not per screen), so it works on the settings and
sign-in screens too. Every minute it *claims* the reminders that need a
notification (reminders.claim_notifications marks the slot in the shared
file first, so the Universal Scraper and the uploader never both notify
about the same one) and hands them to `deliver`.

The default delivery is a Windows notification from a tray icon. The tray
icon only exists while the app runs; it does not keep the app alive after
the window is closed. The 'due' count (for the sidebar badge) is the
reliable signal; a notification can be hidden by Windows focus settings.
"""
from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QSystemTrayIcon

from .. import reminders as R

logger = logging.getLogger(__name__)


def notification_text(claimed: list[dict]) -> tuple[str, str]:
    """(title, message) for one notification about `claimed` reminders."""
    if len(claimed) == 1:
        rem = claimed[0]
        return (f"Time to upload {rem.get('title') or 'your series'}",
                f"{R.describe(rem)} - click to open My uploads.")
    names = ", ".join(str(r.get("title") or "?") for r in claimed[:4])
    more = f" and {len(claimed) - 4} more" if len(claimed) > 4 else ""
    return (f"{len(claimed)} series to upload", f"{names}{more} - click to open My uploads.")


class ReminderNotifier(QObject):
    due_count_changed = Signal(int)
    open_requested = Signal()          # the user clicked the notification / tray icon

    def __init__(self, app, deliver=None, clock=datetime.now, interval_ms=60_000, path=None):
        super().__init__(app)
        self._app = app
        self._clock = clock
        self._path = path
        self._deliver = deliver or self._tray_deliver
        self._tray = None
        self._due_count = -1
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.check)

    def start(self, first_check_ms=3000):
        self._timer.start()
        QTimer.singleShot(first_check_ms, self.check)

    def stop(self):
        self._timer.stop()
        if self._tray is not None:
            self._tray.hide()

    def due_count(self) -> int:
        return max(0, self._due_count)

    def check(self):
        now = self._clock()
        try:
            claimed = R.claim_notifications(now, self._path)
        except (OSError, TimeoutError) as e:
            logger.warning("reminders: check skipped (%s)", e)
            claimed = []
        if claimed:
            try:
                self._deliver(claimed)
            except Exception:                               # never let a toast break the app
                logger.exception("reminders: notification failed")
        self.refresh_count(now)

    def refresh_count(self, now=None):
        try:
            count = len(R.due_reminders(now or self._clock(), self._path))
        except (OSError, TimeoutError):
            return
        if count != self._due_count:
            self._due_count = count
            self.due_count_changed.emit(count)
        if self._tray is not None:
            self._tray.setToolTip(f"MangaDot Uploader - {count} upload reminder{'s' if count != 1 else ''} due"
                                  if count else "MangaDot Uploader")

    # ---------------------------------------------------------------- tray
    def _ensure_tray(self):
        if self._tray is None and QSystemTrayIcon.isSystemTrayAvailable():
            self._tray = QSystemTrayIcon(self._app.windowIcon(), self)
            self._tray.setToolTip("MangaDot Uploader")
            self._tray.messageClicked.connect(self.open_requested)
            self._tray.activated.connect(lambda _reason: self.open_requested.emit())
            self._tray.show()
        return self._tray

    def _tray_deliver(self, claimed):
        tray = self._ensure_tray()
        title, message = notification_text(claimed)
        if tray is None:
            logger.info("reminders: no system tray; due reminders: %s", title)
            return
        tray.showMessage(title, message, QSystemTrayIcon.Information, 15_000)
