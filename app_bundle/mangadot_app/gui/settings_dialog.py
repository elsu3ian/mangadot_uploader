"""The Settings window: a list of pages on the left, the chosen page on the right.

There is one for the whole app. What you change is used and saved at once, except the
proxy: that one is checked first, when you click Done.
"""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget
)

from .. import compressor
from .. import config as config_mod
from .. import debugging
from .. import storage
from .. import tokens
from .. import updates
from .. import util
from .. import version
from .widgets import (
    StatusPill, action_button, glyph_icon, heading, hint_label, open_centered, section_label
)
from . import glass, theme, thread_is_running, workers
from .compressor_window import open_compressor
from .theme import Color
from .update_ui import UpdateBanner, controller, show_whats_new


_TOKEN_STATUS_KIND = {
    "valid": "success",
    "invalid": "danger",
    "cf_challenge": "warning",
    "error": "danger",
    "unverified": "neutral",
}


PAGES = (("account", "Account", "person"), ("appearance", "Appearance", "image"), ("compression", "Compression", "speed"),
         ("network", "Network", "globe"), ("updates", "Updates and data", "refresh"))


class _Picture(QPushButton):
    """A choice drawn as a small window, in the colors or with the glass it stands for."""

    def __init__(self, value, label, theme_id=None):
        super().__init__()
        self.value, self.label, self._theme_id = value, label, theme_id
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(label)
        self.setToolTip(label)
        # the app's style sheet has a height for buttons, which wins over setFixedHeight()
        height = 86 if theme_id else 80
        self.setStyleSheet(f"min-width: 60px; min-height: {height}px; max-height: {height}px; padding: 0; border: 0;")

    def sizeHint(self):
        return QSize(90, super().sizeHint().height())

    def paintEvent(self, _event):
        spec = theme.THEMES[self._theme_id or theme.get_theme_id()]
        colors = spec["colors"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.45)
        box = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -24)
        shape = QPainterPath()
        shape.addRoundedRect(box, 9, 9)
        fill = QLinearGradient(box.topLeft(), box.bottomRight())
        if self._theme_id or self.value in ("", "off"):
            fill.setColorAt(0, QColor(spec["backdrop_top"]))
            fill.setColorAt(1, QColor(spec["backdrop_bottom"]))
        else:                                       # something colorful to look through
            for spot, color in ((0, "#2f6bff"), (0.45, "#8b5cf6"), (0.75, "#f97316"), (1, "#10b981")):
                fill.setColorAt(spot, QColor(color))
        painter.fillPath(shape, fill)
        if not self._theme_id and self.value not in ("", "off"):
            tint = QColor(spec["backdrop_top"])
            tint.setAlpha({"blur": 95, "acrylic": 130, "mica": 205, "mica_alt": 230}[self.value])
            painter.fillPath(shape, tint)
        painter.setPen(Qt.NoPen)
        left, top, width = box.left() + 10, box.top() + 11, box.width() - 20
        for color, x, y, w, h in ((colors["ACCENT"], 0, 0, 0.32, 7), (colors["TEXT_PRIMARY"], 0, 15, 0.8, 4),
                                  (colors["TEXT_MUTED"], 0, 24, 0.55, 4)):
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(left + x, top + y, width * w, h), 2, 2)
        chosen = self.isChecked()
        edge = QColor(Color.ACCENT) if chosen or self.underMouse() or self.hasFocus() else QColor(Color.BORDER)
        painter.setPen(QPen(edge, 2.4 if chosen else 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(shape)
        painter.setPen(QColor(Color.TEXT_PRIMARY if chosen else Color.TEXT_SECONDARY))
        text = painter.fontMetrics().elidedText(self.label, Qt.ElideRight, self.width())
        painter.drawText(QRectF(0, box.bottom() + 3, self.width(), 21), Qt.AlignCenter, text)
        painter.end()


class PictureChoice(QWidget):
    """A grid of pictures of which one is chosen."""

    changed = Signal(str)

    def __init__(self, choices, columns, themes=False):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        self._group = QButtonGroup(self)
        self._buttons = {}
        for i, (value, label) in enumerate(choices):
            button = self._buttons[value] = _Picture(value, label, value if themes else None)
            self._group.addButton(button)
            grid.addWidget(button, i // columns, i % columns)
            button.clicked.connect(lambda _=False, value=value: self.changed.emit(value))
        for column in range(columns):
            grid.setColumnStretch(column, 1)

    def values(self):
        return list(self._buttons)

    def current(self):
        button = self._group.checkedButton()
        return button.value if button is not None else None

    def show_value(self, value):
        """Marks `value` without telling anyone."""
        if value in self._buttons:
            self._buttons[value].setChecked(True)

    def choose(self, value):
        self._buttons[value].click()


class SettingsDialog(QDialog):
    settings_confirmed = Signal()               # Done was clicked, and the proxy works or was accepted
    window_size_reset_requested = Signal()
    theme_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        glass.attach(self)
        self.setWindowTitle("MangaDot Uploader - Settings")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        # The connection in use. The fields can differ from it until Done is clicked.
        self.proxy_url = None
        self.proxy_no_verify = False
        self.debug_enabled = False
        saved_theme = config_mod.get_theme()
        self.theme_id = saved_theme if saved_theme in theme.THEMES else theme.get_theme_id()
        if self.theme_id != theme.get_theme_id():
            theme.apply_theme(QApplication.instance(), self.theme_id)


        self._proxy_test_thread = None
        self._proxy_test_worker = None
        self._accept_check_thread = None
        self._accept_check_worker = None
        self._token_op_thread = None
        self._token_op_worker = None
        self._token_op_in_flight = False
        self._threads = []
        self._workers = []
        self._updates = None
        self.update_banner = None

        self._build_ui()
        self._reload_tokens_ui()
        if controller() is not None:
            self.attach_updates(controller())
        open_centered(self, 900, 640)

    def _build_ui(self):
        body = QHBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer = self._outer_layout = QVBoxLayout()
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)
        side = QVBoxLayout()
        side.setSpacing(4)
        side.addWidget(heading("Settings", glyph="settings"))
        side.addSpacing(8)
        self._page_buttons = QButtonGroup(self)
        self.pages = QStackedWidget()
        builders = (self._build_account_page, self._build_appearance_page, self._build_compression_page,
                    self._build_network_page, self._build_updates_page)
        for i, ((name, label, _glyph), build) in enumerate(zip(PAGES, builders)):
            button = QPushButton("  " + label)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            self._page_buttons.addButton(button, i)
            side.addWidget(button)
            content = QWidget()
            layout = QVBoxLayout(content)
            layout.setContentsMargins(4, 4, 8, 4)
            layout.setSpacing(12)
            build(layout)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setWidget(content)
            self.pages.addWidget(scroll)
        side.addStretch(1)
        side_box = QFrame()
        side_box.setObjectName("sidebar")
        side.setContentsMargins(14, 16, 14, 14)
        side_box.setLayout(side)
        side_box.setFixedWidth(224)
        self._page_buttons.idClicked.connect(self.pages.setCurrentIndex)
        body.addWidget(side_box)
        body.addLayout(outer, 1)
        outer.addWidget(self.pages, 1)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        self.done_button = action_button("Done", "primary", "check")
        self.done_button.setMinimumWidth(130)
        self.done_button.setDefault(True)
        self.done_button.clicked.connect(self._on_accept)
        bottom_row.addWidget(self.done_button)
        outer.addLayout(bottom_row)
        self._style_page_buttons()
        self.show_page("account")

    def show_page(self, name):
        i = [page[0] for page in PAGES].index(name)
        self._page_buttons.button(i).setChecked(True)
        self.pages.setCurrentIndex(i)

    def _style_page_buttons(self):
        for button, (_name, _label, glyph) in zip(self._page_buttons.buttons(), PAGES):
            button.setIcon(glyph_icon(glyph, Color.ACCENT, 16))
            button.setStyleSheet(
                f"QPushButton {{ text-align: left; border: 1px solid transparent; border-radius: 9px; background: transparent; "
                f"color: {Color.TEXT_SECONDARY}; font-weight: 600; padding: 9px 10px; }}"
                f"QPushButton:hover {{ background-color: {theme.GLASS_BG_HOVER}; color: {Color.TEXT_PRIMARY}; }}"
                f"QPushButton:focus {{ border-color: {theme.accent_rgba(110)}; }}"
                f"QPushButton:checked {{ background-color: {theme.accent_rgba(42)}; color: {Color.TEXT_PRIMARY}; }}")

    @staticmethod
    def _group(layout, title):
        box = QGroupBox(title)
        box.setProperty("first", not layout.count())
        inner = QVBoxLayout(box)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        layout.addWidget(box)
        return inner

    def _checkbox(self, text, checked, slot=None, tip=""):
        box = QCheckBox(text)
        box.setToolTip(tip)
        box.setChecked(checked)
        if slot is not None:
            box.toggled.connect(slot)
        return box

    def _build_account_page(self, layout):
        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        self.active_token_summary = QLabel("No Upload Token configured.")
        self.active_token_summary.setWordWrap(True)
        self.active_token_summary.setProperty("role", "name")
        header_row.addWidget(self.active_token_summary, 1)

        self.verify_all_tokens_button = action_button("Verify all", "secondary", "refresh")
        self.verify_all_tokens_button.clicked.connect(self._on_verify_all_tokens)
        header_row.addWidget(self.verify_all_tokens_button)
        layout.addLayout(header_row)

        # Add token bar
        add_card = QFrame()
        add_card.setProperty("section", "true")
        add_layout = QVBoxLayout(add_card)
        add_layout.setContentsMargins(0, 12, 0, 4)
        add_layout.setSpacing(6)
        add_layout.addWidget(section_label("Add an upload token"))

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.token_name_input = QLineEdit()
        self.token_name_input.setPlaceholderText("Name, e.g. Main")
        self.token_name_input.setMinimumHeight(34)

        self.token_secret_input = QLineEdit()
        self.token_secret_input.setPlaceholderText("Paste mdot_... upload token")
        self.token_secret_input.setEchoMode(QLineEdit.Password)
        self.token_secret_input.setMinimumHeight(34)

        self.add_token_button = action_button("Add && Verify", "primary", "forward")
        self.add_token_button.clicked.connect(self._on_add_token)

        add_row.addWidget(self.token_name_input, 2)
        add_row.addWidget(self.token_secret_input, 3)
        add_row.addWidget(self.add_token_button)
        add_layout.addLayout(add_row)
        layout.addWidget(add_card)

        self.token_status_label = hint_label(
            "Get a token on mangadot.net and paste it here. It stays on this PC."
        )
        layout.addWidget(self.token_status_label)

        self.token_list = QListWidget()
        self.token_list.setObjectName("TransparentList")
        self.token_list.setFrameShape(QFrame.NoFrame)
        self.token_list.setFocusPolicy(Qt.NoFocus)
        self.token_list.setSelectionMode(QListWidget.NoSelection)
        self.token_list.setMinimumHeight(150)
        self.token_list.setSpacing(6)
        layout.addWidget(self.token_list, 1)

        self.profile_checkbox = self._checkbox(
            "Show my profile after signing in", not config_mod.get_skip_profile_screen(),
            lambda on: config_mod.set_skip_profile_screen(not on),
            "Your MangaDot profile, before you choose what to upload. Your name on the start page always opens it.")
        layout.addWidget(self.profile_checkbox)
        self.auto_refresh_web_checkbox = self._checkbox(
            "Renew the in-app browser sign-in when it runs out", config_mod.get_auto_refresh_web_session(),
            config_mod.set_auto_refresh_web_session,
            "If you sign in with the in-app browser, its session is renewed in the background with your saved cookies.")
        layout.addWidget(self.auto_refresh_web_checkbox)

    def _build_appearance_page(self, layout):
        box = self._group(layout, "Window glass")
        self.glass_choice = PictureChoice([(kind, "Theme default" if not kind else label) for kind, label in glass.CHOICES], 6)
        self.glass_choice.show_value(config_mod.get_window_glass())
        self.glass_choice.setEnabled(glass.supported())
        self.glass_choice.changed.connect(self._on_glass_changed)
        box.addWidget(self.glass_choice)
        box.addWidget(hint_label("Blur and Acrylic show what is behind the window. Mica takes the colors of your desktop picture."
                                 if glass.supported() else "Needs Windows 11."))
        box = self._group(layout, "Color theme")
        self.theme_choice = PictureChoice(theme.available_themes(), 4, themes=True)
        self.theme_choice.show_value(self.theme_id)
        self.theme_choice.changed.connect(self._on_theme_changed)
        box.addWidget(self.theme_choice)
        box = self._group(layout, "Window")
        row = QHBoxLayout()
        row.setSpacing(10)
        self.reset_window_button = action_button("Reset window size", "secondary", "refresh",
                                                 "Forget the size of the main window and use the default one")
        self.reset_window_button.clicked.connect(self._on_reset_window_size)
        row.addWidget(self.reset_window_button)
        self.reset_window_status = hint_label("")
        row.addWidget(self.reset_window_status, 1)
        box.addLayout(row)
        layout.addStretch(1)

    def _build_network_page(self, layout):
        box = self._group(layout, "Proxy")
        self.proxy_input = QLineEdit()
        self.proxy_input.setPlaceholderText("http://user:pass@host:port (blank = no proxy)")
        self.proxy_input.setMinimumHeight(34)
        box.addWidget(self.proxy_input)
        self.no_verify_checkbox = self._checkbox("Disable SSL verification", False,
                                                 tip="Only needed when the proxy does TLS interception.")
        box.addWidget(self.no_verify_checkbox)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.test_button = action_button("Test proxy", "secondary", "globe", "Check that the proxy above can reach MangaDot")
        self.test_button.clicked.connect(self._on_test_proxy)
        row.addWidget(self.test_button)
        self.test_result_label = QLabel("")
        self.test_result_label.setWordWrap(True)
        row.addWidget(self.test_result_label, 1)
        box.addLayout(row)
        box.addWidget(hint_label("The proxy is used once you click Done. It can hold a password, so it is not saved: "
                                 "after a restart the app waits for you to enter it before it signs in."))
        box = self._group(layout, "Troubleshooting")
        self.debug_checkbox = self._checkbox("Log all HTTP traffic to api_requests.log", False)
        box.addWidget(self.debug_checkbox)
        layout.addStretch(1)

    def _build_updates_page(self, layout):
        box = self._group(layout, "Updates")
        self.update_check_checkbox = self._checkbox(
            "Check for new versions when the uploader opens", updates.checks_enabled(), updates.set_checks_enabled,
            "Asks GitHub for the newest version. No account or upload data is sent.")
        box.addWidget(self.update_check_checkbox)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.check_updates_button = action_button("Check for updates", "secondary", "sync")
        self.check_updates_button.clicked.connect(self._on_check_updates)
        self.check_updates_button.setEnabled(False)         # until attach_updates()
        row.addWidget(self.check_updates_button)
        self.whats_new_button = action_button("What's new", "secondary", "info")
        self.whats_new_button.clicked.connect(lambda: show_whats_new(self))
        row.addWidget(self.whats_new_button)
        self.update_status_label = hint_label(f"You have version {version.__version__}.")
        row.addWidget(self.update_status_label, 1)
        box.addLayout(row)
        box = self._group(layout, "Data on this PC")
        row = QHBoxLayout()
        row.setSpacing(10)
        self.clear_cache_button = action_button("Clear cache", "secondary", "delete",
                                                "Remove temporary files, and if you want also your history, settings or logins")
        self.clear_cache_button.clicked.connect(self._on_clear_cache)
        row.addWidget(self.clear_cache_button)
        self.clear_cache_status = hint_label("Choose what to remove: pictures, logs, history, logins and more.")
        row.addWidget(self.clear_cache_status, 1)
        box.addLayout(row)
        layout.addStretch(1)

    def _build_compression_page(self, layout):
        uploads = self._group(layout, "Uploads")
        self.mangadot_compression_cb = self._checkbox(
            "Compress chapters the way MangaDot does before uploading", config_mod.get_mangadot_compression(),
            config_mod.set_mangadot_compression)
        uploads.addWidget(self.mangadot_compression_cb)
        formats = ("Works with cbz, zip, cbr, rar, cb7 and 7z. The last four are sent as cbz."
                   if compressor.has_7zip() else
                   "Works with cbz and zip. Install 7-Zip (7-zip.org) to include cbr, rar, cb7 and 7z.")
        for text in ("Pages become WebP at quality 82, and lossless WebP if they are black and white. MangaDot skips "
                     "WebP pages, so the chapter is ready sooner.",
                     "A page that wouldn't get smaller is uploaded as it is. Your files are never changed.", formats):
            hint = hint_label(text)
            hint.setContentsMargins(26, 0, 0, 0)
            uploads.addWidget(hint)
        files = self._group(layout, "Compress or convert files")
        files.addWidget(hint_label("Shrink or convert images, comics, videos and whole folders without uploading."))
        row = QHBoxLayout()
        self.compressor_button = action_button("Open compressor", "secondary", "image")
        self.compressor_button.clicked.connect(lambda: open_compressor())
        row.addWidget(self.compressor_button)
        row.addStretch(1)
        files.addLayout(row)
        layout.addStretch(1)

    # ---- Token CRUD helpers ----
    def _dialog_proxies(self):
        p = self.proxy_input.text().strip()
        return {"http": p, "https": p} if p else None

    def _reload_tokens_ui(self):
        self.token_list.clear()
        toks = tokens.list_tokens()
        active_id = tokens.get_active_token_id()
        active_entry = next((t for t in toks if t["id"] == active_id), None)
        if active_entry:
            uname = f"@{active_entry['username']}" if active_entry.get("username") else active_entry.get("status", "unverified")
            self.active_token_summary.setText(
                f"Active token: {active_entry['name']} ({uname}) \u2014 {active_entry['masked']}"
            )
        else:
            self.active_token_summary.setText("No Upload Token configured.")

        for t in toks:
            is_active = t["id"] == active_id
            item = QListWidgetItem()
            if hasattr(item, "setSizeHint"):
                item.setSizeHint(QSize(0, 62))

            row_frame = QFrame()
            row_frame.setObjectName("tokenRow")
            row_frame.setProperty("active", "true" if is_active else "false")
            row_frame.setStyleSheet("QFrame#tokenRow { background: transparent; border: none; }")
            row = QHBoxLayout(row_frame)
            row.setContentsMargins(12, 8, 12, 8)
            row.setSpacing(8)

            info_col = QVBoxLayout()
            info_col.setSpacing(2)
            title_lbl = QLabel(str(t["name"]))
            title_lbl.setProperty("role", "name")
            sub_parts = [t["masked"]]
            if t.get("username"):
                sub_parts.append(f"@{t['username']}")
            sub_lbl = hint_label(" \u00b7 ".join(sub_parts))
            info_col.addWidget(title_lbl)
            info_col.addWidget(sub_lbl)
            row.addLayout(info_col, 1)

            if is_active:
                active_pill = StatusPill("Active", "info")
                row.addWidget(active_pill)

            status = t.get("status", "unverified")
            pill = StatusPill(status, _TOKEN_STATUS_KIND.get(status, "neutral"))
            row.addWidget(pill)

            if not is_active:
                use_btn = action_button("Use", "primary")
                use_btn.setProperty("compact", "true")
                use_btn.setFixedHeight(28)
                use_btn.clicked.connect(lambda _=False, tid=t["id"]: self._on_activate_token(tid))
                row.addWidget(use_btn)

            ver_btn = action_button("Verify", "secondary")
            ver_btn.setProperty("compact", "true")
            ver_btn.setFixedHeight(28)
            ver_btn.clicked.connect(lambda _=False, tid=t["id"]: self._on_verify_token(tid))
            row.addWidget(ver_btn)

            ren_btn = action_button("Rename", "secondary")
            ren_btn.setProperty("compact", "true")
            ren_btn.setFixedHeight(28)
            ren_btn.clicked.connect(lambda _=False, tid=t["id"], cur=t["name"]: self._on_rename_token(tid, cur))
            row.addWidget(ren_btn)

            del_btn = action_button("Delete", "danger")
            del_btn.setProperty("compact", "true")
            del_btn.setFixedHeight(28)
            del_btn.clicked.connect(lambda _=False, tid=t["id"], cur=t["name"]: self._on_delete_token(tid, cur))
            row.addWidget(del_btn)

            self.token_list.addItem(item)
            self.token_list.setItemWidget(item, row_frame)

    def _set_token_ops_enabled(self, enabled):
        self._token_op_in_flight = not enabled
        for w in (self.add_token_button, self.verify_all_tokens_button, self.token_list):
            w.setEnabled(enabled)

    def _on_add_token(self):
        if self._token_op_in_flight or (
            self._token_op_thread is not None and thread_is_running(self._token_op_thread)
        ):
            return
        name = self.token_name_input.text().strip()
        secret = self.token_secret_input.text().strip()
        if not secret:
            self.token_status_label.setText("Enter an mdot_... Upload Token secret first.")
            return
        self.token_secret_input.clear()
        self._set_token_ops_enabled(False)
        self.token_status_label.setText(f"Verifying token ({tokens.mask_token(secret)})\u2026")
        proxies = self._dialog_proxies()
        verify = not self.no_verify_checkbox.isChecked()
        dbg = self.debug_checkbox.isChecked()

        def _do():
            try:
                return tokens.add_token(
                    name, secret, verify=True, proxies=proxies, proxy_verify=verify, debug_enabled=dbg
                ), ""
            except Exception as e:
                return None, util.redact_tokens(str(e))

        workers.prune_finished(self._threads, self._workers)
        self._token_op_thread, self._token_op_worker = workers.run_callable(
            _do, on_finished=self._on_token_op_done, owner=self
        )
        self._threads.append(self._token_op_thread)
        self._workers.append(self._token_op_worker)

    def _on_verify_token(self, token_id):
        if self._token_op_in_flight or (
            self._token_op_thread is not None and thread_is_running(self._token_op_thread)
        ):
            return
        self._set_token_ops_enabled(False)
        self.token_status_label.setText("Verifying token against MangaDot /api/profile\u2026")
        proxies = self._dialog_proxies()
        verify = not self.no_verify_checkbox.isChecked()
        dbg = self.debug_checkbox.isChecked()

        def _do():
            try:
                return tokens.verify_token(
                    token_id, proxies=proxies, verify=verify, debug_enabled=dbg
                ), ""
            except Exception as e:
                return None, util.redact_tokens(str(e))

        workers.prune_finished(self._threads, self._workers)
        self._token_op_thread, self._token_op_worker = workers.run_callable(
            _do, on_finished=self._on_token_op_done, owner=self
        )
        self._threads.append(self._token_op_thread)
        self._workers.append(self._token_op_worker)

    def _on_verify_all_tokens(self):
        if self._token_op_in_flight or (
            self._token_op_thread is not None and thread_is_running(self._token_op_thread)
        ):
            return
        self._set_token_ops_enabled(False)
        self.token_status_label.setText("Verifying all saved tokens\u2026")

        def _do():
            try:
                tokens.verify_all_tokens()
                return {"status": "ok", "status_message": "All tokens checked."}, ""
            except Exception as e:
                return None, util.redact_tokens(str(e))

        workers.prune_finished(self._threads, self._workers)
        self._token_op_thread, self._token_op_worker = workers.run_callable(
            _do, on_finished=self._on_token_op_done, owner=self
        )
        self._threads.append(self._token_op_thread)
        self._workers.append(self._token_op_worker)

    def _on_token_op_done(self, res):
        entry, err = res
        self._set_token_ops_enabled(True)
        self._reload_tokens_ui()
        if err:
            self.token_status_label.setText(f"\u274c {err}")
        elif entry:
            msg = util.redact_tokens(entry.get("status_message") or entry.get("status") or "Updated.")
            prefix = "\u2705 " if entry.get("status") in ("valid", "ok") else "\u26a0\ufe0f "
            self.token_status_label.setText(f"{prefix}{msg}")

    def _on_activate_token(self, token_id):
        tokens.set_active_token_id(token_id)
        self._reload_tokens_ui()
        self.token_status_label.setText("Active Upload Token updated.")

    def _on_rename_token(self, token_id, current_name):
        new_name, ok = QInputDialog.getText(self, "Rename Upload Token", "Site token name:", text=current_name)
        if ok and new_name.strip():
            tokens.rename_token(token_id, new_name.strip())
            self._reload_tokens_ui()

    def _on_delete_token(self, token_id, current_name):
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Question)
        msg.setWindowTitle("Delete Upload Token")
        msg.setText(f"Remove saved token '{current_name}' from MangaDot Uploader?")
        yes_btn = msg.addButton(QMessageBox.Yes)
        msg.addButton(QMessageBox.No)
        msg.setDefaultButton(QMessageBox.No)
        msg.exec()
        if msg.clickedButton() == yes_btn:
            tokens.remove_token(token_id)
            self._reload_tokens_ui()

    # ---- Updates ----
    def attach_updates(self, updater):
        """Shows `updater`'s banner on top and turns on the check button."""
        self._updates = updater
        self.update_banner = UpdateBanner(source=updater)
        self._outer_layout.insertWidget(0, self.update_banner)
        self.check_updates_button.setEnabled(True)
        updater.check_finished.connect(self._on_update_check_finished)

    def current_proxy(self):
        """(proxy address or None, skip certificate checks), as typed right now."""
        return self.proxy_input.text().strip() or None, self.no_verify_checkbox.isChecked()

    def _on_check_updates(self):
        self.check_updates_button.setEnabled(False)
        self.update_status_label.setText("Checking\u2026")
        self._updates.check_now(*self.current_proxy())
        if not self._updates.checking:              # an update is already being downloaded
            self._on_update_check_finished(self._updates.info, "")

    def _on_update_check_finished(self, info, error):
        self.check_updates_button.setEnabled(True)
        if error:
            self.update_status_label.setText(error)
        elif info is not None:
            self.update_status_label.setText(f"Version {info.version} is available, see the top of this window.")
        else:
            self.update_status_label.setText(f"You have the newest version ({version.__version__}).")

    # ---- Network / App helpers ----
    def _on_reset_window_size(self):
        config_mod.clear_window_geometry()
        self.window_size_reset_requested.emit()
        self.reset_window_status.setText("Window size reset to screen default.")

    def _on_clear_cache(self):
        from .clear_cache_dialog import ClearCacheDialog
        source = self._updates
        dialog = ClearCacheDialog(self, busy=source.busy if source is not None else None)
        dialog.exec()
        if dialog.cleared:
            self._after_clearing(dialog.cleared)

    def _after_clearing(self, cleared):
        """This window still shows what was just removed."""
        if storage.SETTINGS in cleared:
            self.profile_checkbox.setChecked(not config_mod.get_skip_profile_screen())
            self.auto_refresh_web_checkbox.setChecked(config_mod.get_auto_refresh_web_session())
            self.update_check_checkbox.setChecked(updates.checks_enabled())
            self.glass_choice.show_value(config_mod.get_window_glass())
            self.theme_choice.show_value(config_mod.get_theme())
            self.theme_id = theme.apply_theme(QApplication.instance())
            self.theme_changed.emit(self.theme_id)
        if storage.LOGINS in cleared:
            self._reload_tokens_ui()
        if storage.REMINDERS in cleared:
            notifier = getattr(QApplication.instance(), "_reminder_notifier", None)
            if notifier is not None:
                notifier.refresh_count()
        self.clear_cache_status.setText("Cleared.")

    def _on_test_proxy(self):
        if self._proxy_test_thread is not None and thread_is_running(self._proxy_test_thread):
            return
        proxy_url = self.proxy_input.text().strip()
        if not proxy_url:
            self.test_result_label.setText("Enter a proxy URL first.")
            return

        self.test_result_label.setText("Testing\u2026")
        self.test_button.setEnabled(False)
        verify = not self.no_verify_checkbox.isChecked()
        workers.prune_finished(self._threads, self._workers)
        self._proxy_test_thread, self._proxy_test_worker = workers.run_callable(
            debugging.check_proxy, proxy_url, verify=verify,
            on_finished=self._on_proxy_test_result, owner=self,
        )
        self._threads.append(self._proxy_test_thread)
        self._workers.append(self._proxy_test_worker)

    def _on_proxy_test_result(self, result):
        ok, err = result
        self.test_button.setEnabled(True)
        if ok:
            self.test_result_label.setText("\u2705 Proxy is reachable.")
            self.test_result_label.setStyleSheet(f"color: {Color.SUCCESS};")
        else:
            self.test_result_label.setText(f"\u274c {err}")
            self.test_result_label.setStyleSheet(f"color: {Color.DANGER};")

    def _on_theme_changed(self, theme_id):
        self.theme_id = theme.apply_theme(QApplication.instance(), theme_id, persist=True)
        self.theme_changed.emit(self.theme_id)

    def _on_glass_changed(self, kind):
        config_mod.set_window_glass(kind)
        glass.refresh()

    def apply_theme_colors(self):
        self._style_page_buttons()

    def _on_accept(self):
        if self._accept_check_thread is not None and thread_is_running(self._accept_check_thread):
            return
        proxy_url = self.proxy_input.text().strip()
        if proxy_url:
            self.done_button.setEnabled(False)
            self.done_button.setText("Checking\u2026")
            verify = not self.no_verify_checkbox.isChecked()
            workers.prune_finished(self._threads, self._workers)
            self._accept_check_thread, self._accept_check_worker = workers.run_callable(
                debugging.check_proxy, proxy_url, verify=verify,
                on_finished=lambda result: self._finish_accept(proxy_url, result),
                owner=self,
            )
            self._threads.append(self._accept_check_thread)
            self._workers.append(self._accept_check_worker)
            return

        self._finish_accept(proxy_url, (True, None))

    def _finish_accept(self, proxy_url, proxy_check_result):
        self.done_button.setEnabled(True)
        self.done_button.setText("Done")

        ok, err = proxy_check_result
        if proxy_url and not ok:
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Question)
            msg.setWindowTitle("Proxy check failed")
            msg.setText(f"Proxy health check failed: {err}\n\nContinue anyway?")
            yes_btn = msg.addButton(QMessageBox.Yes)
            msg.addButton(QMessageBox.No)
            msg.setDefaultButton(QMessageBox.No)
            msg.exec()
            if msg.clickedButton() != yes_btn:
                return

        self.proxy_url = proxy_url or None
        self.proxy_no_verify = self.no_verify_checkbox.isChecked()
        self.debug_enabled = self.debug_checkbox.isChecked()
        if self._updates is not None:
            self._updates.settings_confirmed(self.proxy_url, self.proxy_no_verify)
        self.accept()
        self.settings_confirmed.emit()

    def reject(self):
        """Closed without Done: the connection stays as it was."""
        self.proxy_input.setText(self.proxy_url or "")
        self.no_verify_checkbox.setChecked(self.proxy_no_verify)
        self.debug_checkbox.setChecked(self.debug_enabled)
        super().reject()

    def closeEvent(self, event):
        seen = set()
        for thread in (*self._threads, self._proxy_test_thread, self._accept_check_thread, self._token_op_thread):
            if thread is not None and id(thread) not in seen and thread_is_running(thread):
                seen.add(id(thread))
                thread.quit()
                thread.wait(2000)
        super().closeEvent(event)
