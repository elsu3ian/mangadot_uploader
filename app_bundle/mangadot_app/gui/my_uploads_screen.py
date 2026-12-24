"""My uploads: upload reminders for the series you post regularly, and the
upload history (the same panel as the Upload History window).

A reminder says "upload <series> from <source link>" daily, every N days or
on chosen weekdays at a set time. While the app is open, ReminderNotifier
(reminder_notifier.py) shows a notification when one comes due; here you see
what is due, open the source link, and mark it done.
"""
from __future__ import annotations

import webbrowser
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QTime, QEvent
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QDialog, QFrame,
    QSpinBox, QCheckBox, QTimeEdit, QButtonGroup, QStackedWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox, QGridLayout,
)

from .. import reminders as R
from . import glass, theme
from .theme import Color
from .widgets import (
    heading, hint_label, section_label, action_button, back_button, choice_tile, FooterBar,
    TitledCard, EmptyState, SegmentedToggle, StatusPill, glyph_label,
)
from .upload_history_dialog import UploadHistoryPanel

COL_SERIES, COL_SCHEDULE, COL_NEXT, COL_STATUS, COL_ACTIONS = range(5)


def _fmt_when(slot: datetime | None, now: datetime) -> str:
    if slot is None:
        return "-"
    if slot.date() == now.date():
        return f"Today {slot:%H:%M}"
    if (slot.date() - now.date()).days == 1:
        return f"Tomorrow {slot:%H:%M}"
    if (now.date() - slot.date()).days == 1:
        return f"Yesterday {slot:%H:%M}"
    return f"{slot:%a %d %b %H:%M}"


class ReminderDialog(QDialog):
    """Add or edit one reminder. After exec() == Accepted, .reminder holds
    the saved dict."""

    def __init__(self, reminder: dict, parent=None, path=None, clock=datetime.now):
        super().__init__(parent)
        glass.attach(self)
        self._rem = dict(reminder)
        self._path = path
        self._clock = clock
        self.reminder = None
        is_new = not reminder.get("_existing")
        self.setWindowTitle("Upload reminder")
        self.setMinimumWidth(560)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(12)
        outer.addWidget(heading("New upload reminder" if is_new else "Edit upload reminder",
                                "Get a notification while the uploader is open, with a link to the source.",
                                glyph="bell"))

        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)

        def cap(text):
            lb = QLabel(text)
            lb.setProperty("role", "muted")
            return lb

        self.title_input = QLineEdit(self._rem.get("title") or "")
        self.title_input.setPlaceholderText("Series name")
        self.title_input.setMinimumHeight(36)
        form.addWidget(cap("Series"), 0, 0)
        form.addWidget(self.title_input, 0, 1)

        self.url_input = QLineEdit(self._rem.get("source_url") or "")
        self.url_input.setPlaceholderText("https://... (the page where new chapters appear)")
        self.url_input.setMinimumHeight(36)
        form.addWidget(cap("Source link"), 1, 0)
        form.addWidget(self.url_input, 1, 1)
        form.setColumnStretch(1, 1)
        outer.addLayout(form)

        outer.addWidget(section_label("How often"))
        tiles = QHBoxLayout()
        tiles.setSpacing(8)
        self.repeat_group = QButtonGroup(self)
        self.radio_daily = choice_tile("Daily", "calendar")
        self.radio_every = choice_tile("Every few days", "sync")
        self.radio_weekdays = choice_tile("On weekdays", "list")
        for i, rb in enumerate((self.radio_daily, self.radio_every, self.radio_weekdays)):
            self.repeat_group.addButton(rb, i)
            tiles.addWidget(rb, 1)
        outer.addLayout(tiles)

        self.every_row = QWidget()
        er = QHBoxLayout(self.every_row)
        er.setContentsMargins(0, 0, 0, 0)
        er.addWidget(cap("Every"))
        self.every_spin = QSpinBox()
        self.every_spin.setRange(1, 30)
        self.every_spin.setValue(int(self._rem.get("every_days") or 2))
        self.every_spin.setSuffix(" days")
        self.every_spin.setMinimumHeight(34)
        er.addWidget(self.every_spin)
        er.addStretch(1)
        outer.addWidget(self.every_row)

        self.weekday_row = QWidget()
        wr = QHBoxLayout(self.weekday_row)
        wr.setContentsMargins(0, 0, 0, 0)
        wr.setSpacing(10)
        self.weekday_checks = []
        chosen = set(self._rem.get("weekdays") or [])
        for i, name in enumerate(R.WEEKDAY_NAMES):
            cb = QCheckBox(name)
            cb.setChecked(i in chosen)
            self.weekday_checks.append(cb)
            wr.addWidget(cb)
        wr.addStretch(1)
        outer.addWidget(self.weekday_row)

        time_row = QHBoxLayout()
        time_row.setSpacing(10)
        time_row.addWidget(cap("At"))
        self.time_edit = QTimeEdit()
        self.time_edit.setDisplayFormat("HH:mm")
        hm = R.parse_time(self._rem.get("time")) or (18, 0)
        self.time_edit.setTime(QTime(hm[0], hm[1]))
        self.time_edit.setMinimumHeight(34)
        time_row.addWidget(self.time_edit)
        time_row.addSpacing(16)
        self.enabled_cb = QCheckBox("Reminder on")
        self.enabled_cb.setChecked(bool(self._rem.get("enabled", True)))
        time_row.addWidget(self.enabled_cb)
        time_row.addStretch(1)
        outer.addLayout(time_row)

        self.error_label = QLabel("")
        self.error_label.setProperty("role", "danger")
        self.error_label.setWordWrap(True)
        outer.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = action_button("Cancel", "flat")
        cancel.clicked.connect(self.reject)
        self.save_button = action_button("Save reminder", "primary", "check")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._on_save)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save_button)
        outer.addLayout(buttons)

        repeat = self._rem.get("repeat")
        {"every_n_days": self.radio_every, "weekdays": self.radio_weekdays}.get(repeat, self.radio_daily).setChecked(True)
        self.repeat_group.idClicked.connect(lambda _i: self._sync_rows())
        self._sync_rows()

    def _repeat(self):
        return ("daily", "every_n_days", "weekdays")[max(0, self.repeat_group.checkedId())]

    def _sync_rows(self):
        self.every_row.setVisible(self._repeat() == "every_n_days")
        self.weekday_row.setVisible(self._repeat() == "weekdays")

    def _collect(self) -> dict:
        rem = dict(self._rem)
        rem.pop("_existing", None)
        t = self.time_edit.time()
        rem.update({
            "title": self.title_input.text().strip(),
            "source_url": self.url_input.text().strip(),
            "repeat": self._repeat(),
            "every_days": self.every_spin.value(),
            "weekdays": [i for i, cb in enumerate(self.weekday_checks) if cb.isChecked()],
            "time": f"{t.hour():02d}:{t.minute():02d}",
            "enabled": self.enabled_cb.isChecked(),
        })
        if rem["repeat"] == "every_n_days" and rem.get("anchor") is None:
            rem["anchor"] = self._clock().date().isoformat()
        return rem

    def _on_save(self):
        rem = self._collect()
        err = R.validation_error(rem)
        if err:
            self.error_label.setText(err)
            return
        try:
            self.reminder = R.save_reminder(rem, self._path, now=self._clock())
        except (OSError, TimeoutError, ValueError) as e:
            self.error_label.setText(f"Could not save the reminder: {e}")
            return
        self.accept()


class MyUploadsPage(QWidget):
    """The My uploads page shown in the main window's stack."""
    back_requested = Signal()
    due_count_changed = Signal(int)

    def __init__(self, session=None, username="", parent=None, path=None, clock=datetime.now):
        super().__init__(parent)
        self._path = path
        self._clock = clock
        self._due_count = -1

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 10)
        outer.setSpacing(12)

        head_row = QHBoxLayout()
        head_row.addWidget(heading("My uploads",
                                   "Reminders for the series you upload regularly, and everything you've uploaded.",
                                   glyph="library"), 1)
        self.view_toggle = SegmentedToggle([("reminders", "Reminders"), ("series", "Uploaded series")],
                                           current="reminders")
        self.view_toggle.changed.connect(self._show_view)
        head_row.addWidget(self.view_toggle, 0, Qt.AlignVCenter)
        outer.addLayout(head_row)

        # ---- what is due now ----
        self.due_box = QFrame()
        self.due_box.setObjectName("dueBox")
        self.due_box.setStyleSheet(
            "QFrame#dueBox { background-color: rgba(251, 191, 36, 16); border: 1px solid rgba(251, 191, 36, 110);"
            f" border-radius: {theme.RADIUS_LG}px; }}")
        self.due_layout = QVBoxLayout(self.due_box)
        self.due_layout.setContentsMargins(14, 10, 10, 10)
        self.due_layout.setSpacing(6)
        outer.addWidget(self.due_box)

        self.views = QStackedWidget()
        outer.addWidget(self.views, 1)

        # ---- reminders view ----
        rem_card = TitledCard("Upload reminders", "remindersCard")
        self.rem_stack = QStackedWidget()
        empty_wrap = QWidget()
        ew = QVBoxLayout(empty_wrap)
        ew.setContentsMargins(0, 0, 0, 0)
        ew.addWidget(EmptyState("bell", "No reminders yet",
                                "Add one for a series you upload regularly - you'll get a notification "
                                "with its source link at the time you pick."), 1)
        self.rem_stack.addWidget(empty_wrap)

        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Series", "Schedule", "Next", "Status", ""])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        self.table.setShowGrid(False)
        self.table.cellDoubleClicked.connect(lambda row, _c: self._edit_row(row))
        header = self.table.horizontalHeader()
        for col in range(5):                      # widths set by _fit_columns
            header.setSectionResizeMode(col, QHeaderView.Fixed)
        self.table.viewport().installEventFilter(self)
        self.rem_stack.addWidget(self.table)
        rem_card.addWidget(self.rem_stack)
        self.views.addWidget(rem_card)

        # ---- uploaded series view (the Upload History panel) ----
        self.history = UploadHistoryPanel(
            self, session=session, username=username, show_heading=False,
            row_action=("Remind", "bell", "Set an upload reminder for this series", self._new_for_series))
        self.history.status_changed.connect(self._on_history_status_changed)
        self.views.addWidget(self.history)

        # ---- footer ----
        footer = FooterBar("Reminders show while the uploader is open.")
        self.back_button = back_button()
        self.back_button.clicked.connect(self.back_requested.emit)
        footer.add_left(self.back_button)
        self.add_button = action_button("Add reminder", "primary", "add")
        self.add_button.clicked.connect(lambda: self._edit(R.new_reminder(now=self._clock())))
        footer.addWidget(self.add_button)
        outer.addWidget(footer)
        self._footer = footer

        self.refresh()

    # ------------------------------------------------------------------ views
    def _show_view(self, key):
        self.views.setCurrentIndex(0 if key == "reminders" else 1)
        self.due_box.setVisible(key == "reminders" and self._due_count > 0)   # the series list needs the room
        self._footer.note.setText("Reminders show while the uploader is open." if key == "reminders"
                                  else self.history.status_label.text())

    def _on_history_status_changed(self, text):
        if self.views.currentIndex() == 1:
            self._footer.note.setText(text)

    def show_reminders(self):
        self.view_toggle.set_current("reminders")     # does not emit changed
        self._show_view("reminders")

    # ------------------------------------------------------------------ data
    def refresh(self, *_args):
        now = self._clock()
        rems = R.all_reminders(self._path)
        due = [r for r in rems if R.is_due(r, now)]
        self._fill_due(due, now)
        self._fill_table(rems, now)
        if len(due) != self._due_count:
            self._due_count = len(due)
            self.due_count_changed.emit(len(due))

    def _fill_due(self, due, now):
        while self.due_layout.count():
            item = self.due_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                lay = item.layout()
                while lay.count():
                    sub = lay.takeAt(0).widget()
                    if sub is not None:
                        sub.deleteLater()
        self.due_box.setVisible(bool(due) and self.views.currentIndex() == 0)
        if not due:
            return
        title = QLabel(f"{len(due)} series to upload now" if len(due) != 1 else "1 series to upload now")
        title.setStyleSheet(f"color: {Color.WARNING}; font-weight: 700; background: transparent; border: none;")
        self.due_layout.addWidget(title)
        for rem in due:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(glyph_label("bell", Color.WARNING, 15))
            slot = R.latest_slot(rem, now)
            name = QLabel(f"<b>{_html(rem.get('title'))}</b>"
                          f"  <span style='color:{Color.TEXT_MUTED};'>since {_fmt_when(slot, now)}</span>")
            name.setWordWrap(True)
            name.setStyleSheet("background: transparent; border: none;")
            row.addWidget(name, 1)
            open_btn = action_button("Open source", "secondary", "open", rem.get("source_url") or "")
            open_btn.clicked.connect(lambda _=False, u=rem.get("source_url"): _open_url(u))
            done_btn = action_button("Done", "primary", "check", "Mark this reminder done until the next time")
            done_btn.clicked.connect(lambda _=False, rid=rem["id"]: self._mark_done(rid))
            row.addWidget(open_btn)
            row.addWidget(done_btn)
            self.due_layout.addLayout(row)

    def _fit_columns(self):
        """Series gets what is left, scaling Schedule and Next down on narrow
        windows so status and action buttons stay visible without clipping."""
        vp_w = self.table.viewport().width()
        fixed_status, fixed_actions = 68, 200
        avail = vp_w - fixed_status - fixed_actions
        if avail <= 0:
            return
        if avail < 430:
            sched = max(96, int(avail * 0.28))
            nxt = max(92, int(avail * 0.25))
            series = max(110, avail - sched - nxt)
        else:
            sched = max(140, min(180, int(avail * 0.3)))
            nxt = max(132, min(160, int(avail * 0.25)))
            series = max(150, avail - sched - nxt)
        for col, w in ((COL_SERIES, series), (COL_SCHEDULE, sched), (COL_NEXT, nxt),
                       (COL_STATUS, fixed_status), (COL_ACTIONS, fixed_actions)):
            self.table.setColumnWidth(col, w)
        self._adjust_row_heights()

    def _adjust_row_heights(self):
        self.table.resizeRowsToContents()
        for row in range(self.table.rowCount()):
            if self.table.rowHeight(row) < 44:
                self.table.setRowHeight(row, 44)

    def eventFilter(self, obj, event):
        if obj is self.table.viewport() and event.type() == QEvent.Resize:
            self._fit_columns()
        return super().eventFilter(obj, event)

    def _fill_table(self, rems, now):
        self._rows = rems
        self.rem_stack.setCurrentIndex(1 if rems else 0)
        self.table.setRowCount(len(rems))
        for row, rem in enumerate(rems):
            series = QTableWidgetItem(rem.get("title") or "-")
            series.setToolTip(rem.get("source_url") or "")
            self.table.setItem(row, COL_SERIES, series)
            self.table.setItem(row, COL_SCHEDULE, QTableWidgetItem(R.describe(rem)))
            nxt = R.next_slot(rem, now) if rem.get("enabled", True) else None
            self.table.setItem(row, COL_NEXT, QTableWidgetItem(_fmt_when(nxt, now)))
            if not rem.get("enabled", True):
                pill = StatusPill("Off", "neutral")
            elif R.is_due(rem, now):
                pill = StatusPill("Due", "warning")
            else:
                pill = StatusPill("On", "success")
            self.table.setCellWidget(row, COL_STATUS, _centered(pill))

            acts = QWidget()
            al = QHBoxLayout(acts)
            al.setContentsMargins(6, 4, 6, 4)
            al.setSpacing(6)
            for label, variant, glyph, tip, fn in (
                    ("Open", "secondary", "open", "Open the source link", lambda _=False, u=rem.get("source_url"): _open_url(u)),
                    ("Edit", "secondary", "edit", "Change this reminder", lambda _=False, r=row: self._edit_row(r)),
                    ("", "danger", "delete", "Delete this reminder", lambda _=False, r=row: self._delete_row(r))):
                b = action_button(label, variant, glyph, tip)
                b.setProperty("compact", "true")
                b.setFixedHeight(28)
                al.addWidget(b)
                b.clicked.connect(fn)
            self.table.setCellWidget(row, COL_ACTIONS, acts)
        self._adjust_row_heights()

    # ------------------------------------------------------------------ actions
    def _edit(self, rem):
        dlg = ReminderDialog(rem, self, path=self._path, clock=self._clock)
        if dlg.exec() == QDialog.Accepted:
            self.refresh()

    def _edit_row(self, row):
        if 0 <= row < len(self._rows):
            rem = dict(self._rows[row])
            rem["_existing"] = True
            self._edit(rem)

    def _new_for_series(self, series):
        rem = R.new_reminder(title=series.get("title") or "", manga_id=series.get("manga_id"), now=self._clock())
        for existing in R.all_reminders(self._path):
            if series.get("manga_id") and existing.get("manga_id") == series.get("manga_id"):
                rem = dict(existing)
                rem["_existing"] = True
                break
        self._edit(rem)
        self.show_reminders()

    def _delete_row(self, row):
        if not 0 <= row < len(self._rows):
            return
        rem = self._rows[row]
        if QMessageBox.question(self, "Delete reminder",
                                f"Delete the reminder for “{rem.get('title')}”?") != QMessageBox.Yes:
            return
        try:
            R.delete_reminder(rem["id"], self._path)
        except (OSError, TimeoutError) as e:
            QMessageBox.warning(self, "Delete reminder", f"Could not delete it: {e}")
        self.refresh()

    def _mark_done(self, rem_id):
        try:
            R.mark_done(rem_id, self._clock(), self._path)
        except (OSError, TimeoutError) as e:
            QMessageBox.warning(self, "Reminder", f"Could not save: {e}")
        self.refresh()

    def stop_background_work(self):
        self.history.stop_background_work()


def _open_url(url):
    if R.is_valid_url(url):
        webbrowser.open(url)


def _html(text):
    from html import escape
    return escape(str(text or ""))


def _centered(widget):
    wrap = QWidget()
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setAlignment(Qt.AlignCenter)
    lay.addWidget(widget)
    return wrap
