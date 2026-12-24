"""Startup settings dialog (3-tab layout for 720p/768p compatibility)."""
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QCheckBox, QMessageBox, QGroupBox, QRadioButton, QSpinBox,
    QButtonGroup, QFrame, QGridLayout, QTabWidget, QWidget,
    QListWidget, QListWidgetItem, QInputDialog, QComboBox, QScrollArea
)

from .. import config as config_mod
from .. import debugging
from .. import storage
from .. import tokens
from .. import updates
from .. import util
from .. import version
from .widgets import (
    heading, hint_label, section_label, action_button,
    glyph_tile, ResponsiveRow, StatusPill
)
from . import theme, thread_is_running, workers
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


class _TabScrollArea(QScrollArea):
    """Asks for its content's full height, so it only scrolls on small screens."""

    def __init__(self, content):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidget(content)

    def sizeHint(self):
        return self.widget().sizeHint()


class StartupSettingsDialog(QDialog):
    settings_confirmed = Signal()
    window_size_reset_requested = Signal()
    theme_changed = Signal(str)

    def __init__(self, parent=None, stay_open_on_accept=False, session=None, username=None):
        super().__init__(parent)
        self.stay_open_on_accept = stay_open_on_accept
        self.session = session
        self.username = username or ""
        self.setWindowTitle("MangaDot Uploader \u2014 Settings")
        self.setWindowFlags(self.windowFlags() | Qt.MSWindowsFixedSizeDialogHint)

        self.proxy_url = None
        self.proxy_no_verify = False
        self.debug_enabled = False
        self.skip_profile_screen = config_mod.get_skip_profile_screen()
        self.auto_refresh_web_session = config_mod.get_auto_refresh_web_session()
        saved_theme = config_mod.get_theme()
        self.theme_id = saved_theme if saved_theme in theme.THEMES else theme.get_theme_id()
        if self.theme_id != theme.get_theme_id():
            theme.apply_theme(QApplication.instance(), self.theme_id)

        self.opt_mode = "disabled"
        self.opt_pingo = False
        self.opt_replace = False
        self.opt_lossy = False
        self.opt_jpeg_q = 85
        self.opt_webp_q = 85
        self.opt_threads = 4

        self.launch_mode = "normal"
        self._dark_input_style = theme.dark_input_style()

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

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)
        self._outer_layout = outer

        outer.addWidget(heading(
            "Before we start",
            "Manage Upload Tokens, networking & app behavior, and image optimization."
        ))

        self.tabs = QTabWidget()
        self.tokens_tab = QWidget()
        self.network_tab = QWidget()
        self.optimizer_tab = QWidget()

        self._build_tokens_tab()
        self._build_network_tab()
        self._build_optimizer_tab()

        self.tabs.addTab(self.tokens_tab, "Account && Tokens")
        self.tabs.addTab(self.network_tab, "Network && App")
        self.tabs.addTab(self.optimizer_tab, "CBZ Optimizer")
        outer.addWidget(self.tabs, 1)

        # ---- shortcuts: Upload History and Dry Run ----
        shortcuts = ResponsiveRow(breakpoint=560, spacing=12)

        def _shortcut(glyph, title, text, button, tint):
            tile = QFrame()
            tile.setProperty("glass", "true")
            row = QHBoxLayout(tile)
            row.setContentsMargins(10, 8, 10, 8)
            row.setSpacing(10)
            row.addWidget(glyph_tile(glyph, tint, 16, 32), 0, Qt.AlignVCenter)
            col = QVBoxLayout()
            col.setSpacing(1)
            t = QLabel(title)
            t.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; font-weight: 600;")
            col.addWidget(t)
            col.addWidget(hint_label(text))
            row.addLayout(col, 1)
            row.addWidget(button, 0, Qt.AlignVCenter)
            return tile

        self.history_button = action_button("Open", "secondary", "history")
        self.history_button.clicked.connect(self._on_open_upload_history)
        shortcuts.addWidget(_shortcut(
            "history", "Upload history",
            "Recorded series, chapter counts and release sync.",
            self.history_button, Color.ACCENT
        ), 1)

        self.dry_run_button = action_button("Dry run", "danger", "flask")
        self.dry_run_button.clicked.connect(self._on_dry_run)
        shortcuts.addWidget(_shortcut(
            "flask", "Preview only",
            "See how your files are parsed, without signing in or uploading.",
            self.dry_run_button, Color.CRIMSON
        ), 1)
        outer.addWidget(shortcuts)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)
        bottom_row.addStretch(1)
        self.cancel_button = action_button("Cancel", "flat")
        self.cancel_button.clicked.connect(self.reject)
        bottom_row.addWidget(self.cancel_button)
        self.continue_button = action_button("  Continue", "primary", "forward")
        self.continue_button.setLayoutDirection(Qt.RightToLeft)
        self.continue_button.setMinimumWidth(140)
        self.continue_button.setDefault(True)
        self.continue_button.clicked.connect(self._on_accept)
        bottom_row.addWidget(self.continue_button)
        outer.addLayout(bottom_row)

        screen_geo = QGuiApplication.primaryScreen().availableGeometry()
        self.setFixedWidth(min(780, int(screen_geo.width() * 0.94)))
        self.adjustSize()
        self._fit_height()

        x = screen_geo.x() + (screen_geo.width() - self.width()) // 2
        y = screen_geo.y() + (screen_geo.height() - self.height()) // 2
        self.move(max(screen_geo.x(), x), max(screen_geo.y(), y))

    def _fit_height(self):
        screen = self.screen() or QGuiApplication.primaryScreen()
        self._outer_layout.activate()
        self.setFixedHeight(min(self.sizeHint().height(), int(screen.availableGeometry().height() * 0.92)))

    def _build_tokens_tab(self):
        layout = QVBoxLayout(self.tokens_tab)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        self.active_token_summary = QLabel("No Upload Token configured.")
        self.active_token_summary.setWordWrap(True)
        self.active_token_summary.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; font-weight: 600;")
        header_row.addWidget(self.active_token_summary, 1)

        self.verify_all_tokens_button = action_button("Verify all", "secondary", "refresh")
        self.verify_all_tokens_button.clicked.connect(self._on_verify_all_tokens)
        header_row.addWidget(self.verify_all_tokens_button)
        layout.addLayout(header_row)

        # Add token bar
        add_card = QFrame()
        add_card.setProperty("glass", "true")
        add_layout = QVBoxLayout(add_card)
        add_layout.setContentsMargins(10, 8, 10, 8)
        add_layout.setSpacing(6)
        add_layout.addWidget(section_label("Add Named Upload Token"))

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.token_name_input = QLineEdit()
        self.token_name_input.setPlaceholderText("Site token name (e.g. Main)")
        self.token_name_input.setStyleSheet(self._dark_input_style)
        self.token_name_input.setMinimumHeight(34)

        self.token_secret_input = QLineEdit()
        self.token_secret_input.setPlaceholderText("Paste mdot_... upload token")
        self.token_secret_input.setEchoMode(QLineEdit.Password)
        self.token_secret_input.setStyleSheet(self._dark_input_style)
        self.token_secret_input.setMinimumHeight(34)

        self.add_token_button = action_button("Add && Verify", "primary", "forward")
        self.add_token_button.clicked.connect(self._on_add_token)

        add_row.addWidget(self.token_name_input, 2)
        add_row.addWidget(self.token_secret_input, 3)
        add_row.addWidget(self.add_token_button)
        add_layout.addLayout(add_row)
        layout.addWidget(add_card)

        self.token_status_label = hint_label(
            "Tokens are stored masked in UI and verified against MangaDot /api/profile."
        )
        layout.addWidget(self.token_status_label)

        self.token_list = QListWidget()
        self.token_list.setObjectName("TransparentList")
        self.token_list.setFrameShape(QFrame.NoFrame)
        self.token_list.setFocusPolicy(Qt.NoFocus)
        self.token_list.setSelectionMode(QListWidget.NoSelection)
        self.token_list.setMinimumHeight(150)
        self.token_list.setMaximumHeight(220)
        self.token_list.setSpacing(6)
        layout.addWidget(self.token_list, 1)

    def _build_network_tab(self):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(10)

        net_group = QGroupBox("NETWORK && DEBUGGING")
        net_layout = QVBoxLayout(net_group)
        net_layout.setContentsMargins(0, 0, 0, 0)
        net_layout.setSpacing(8)

        net_layout.addWidget(section_label("Proxy URL"))
        self.proxy_input = QLineEdit()
        self.proxy_input.setPlaceholderText("http://user:pass@host:port (blank = no proxy)")
        self.proxy_input.setStyleSheet(self._dark_input_style)
        self.proxy_input.setMinimumHeight(34)
        net_layout.addWidget(self.proxy_input)

        self.no_verify_checkbox = QCheckBox("Disable SSL verification")
        self.no_verify_checkbox.setToolTip("Only needed when the proxy does TLS interception.")
        self.no_verify_checkbox.setStyleSheet(self._dark_input_style)
        net_layout.addWidget(self.no_verify_checkbox)

        self.debug_checkbox = QCheckBox("Log all HTTP traffic to api_requests.log")
        self.debug_checkbox.setStyleSheet(self._dark_input_style)
        net_layout.addWidget(self.debug_checkbox)

        test_row = QHBoxLayout()
        test_row.setSpacing(10)
        self.test_button = action_button(
            "Test proxy", "secondary", "globe",
            "Check that the proxy above can reach MangaDot"
        )
        self.test_button.clicked.connect(self._on_test_proxy)
        test_row.addWidget(self.test_button)
        self.test_result_label = QLabel("")
        self.test_result_label.setWordWrap(True)
        test_row.addWidget(self.test_result_label, 1)
        net_layout.addLayout(test_row)
        layout.addWidget(net_group)

        app_group = QGroupBox("APP PREFERENCES")
        app_layout = QVBoxLayout(app_group)
        app_layout.setContentsMargins(0, 0, 0, 0)
        app_layout.setSpacing(8)

        self.skip_profile_checkbox = QCheckBox(
            "Skip profile screen after sign-in (go straight to Manga Picker)"
        )
        self.skip_profile_checkbox.setChecked(self.skip_profile_screen)
        self.skip_profile_checkbox.setStyleSheet(self._dark_input_style)
        app_layout.addWidget(self.skip_profile_checkbox)

        self.auto_refresh_web_checkbox = QCheckBox(
            "Auto-refresh In-App Browser session on expiry"
        )
        self.auto_refresh_web_checkbox.setToolTip(
            "When signed in via In-App Browser (not an Upload Token), silently reload MangaDot "
            "to refresh cookies and Cloudflare clearance if an upload expires."
        )
        self.auto_refresh_web_checkbox.setChecked(self.auto_refresh_web_session)
        self.auto_refresh_web_checkbox.setStyleSheet(self._dark_input_style)
        app_layout.addWidget(self.auto_refresh_web_checkbox)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(10)
        theme_lbl = QLabel("Color theme:")
        theme_lbl.setProperty("role", "muted")
        self.theme_combo = QComboBox()
        self.theme_combo.setMinimumHeight(34)
        self.theme_combo.setStyleSheet(self._dark_input_style)
        for tid, label in theme.available_themes():
            self.theme_combo.addItem(label, tid)
        cur_idx = self.theme_combo.findData(self.theme_id)
        if cur_idx >= 0:
            self.theme_combo.setCurrentIndex(cur_idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        theme_row.addWidget(theme_lbl)
        theme_row.addWidget(self.theme_combo, 1)
        app_layout.addLayout(theme_row)

        win_row = QHBoxLayout()
        win_row.setSpacing(10)
        self.reset_window_button = action_button(
            "Reset window size", "secondary", "refresh",
            "Reset remembered MainWindow size and maximized state back to default screen fit"
        )
        self.reset_window_button.clicked.connect(self._on_reset_window_size)
        win_row.addWidget(self.reset_window_button)
        self.reset_window_status = hint_label("")
        win_row.addWidget(self.reset_window_status, 1)
        app_layout.addLayout(win_row)

        cache_row = QHBoxLayout()
        cache_row.setSpacing(10)
        self.clear_cache_button = action_button(
            "Clear cache", "secondary", "delete",
            "Remove temporary files, and if you want also your history, settings or logins"
        )
        self.clear_cache_button.clicked.connect(self._on_clear_cache)
        cache_row.addWidget(self.clear_cache_button)
        self.clear_cache_status = hint_label("Choose what to remove: pictures, logs, history, logins and more.")
        cache_row.addWidget(self.clear_cache_status, 1)
        app_layout.addLayout(cache_row)

        layout.addWidget(app_group)

        update_group = QGroupBox("UPDATES")
        update_layout = QVBoxLayout(update_group)
        update_layout.setContentsMargins(0, 0, 0, 0)
        update_layout.setSpacing(8)
        self.update_check_checkbox = QCheckBox("Check for new versions once a day")
        self.update_check_checkbox.setToolTip("Asks GitHub for the newest version. No account or upload data is sent.")
        self.update_check_checkbox.setChecked(updates.checks_enabled())
        self.update_check_checkbox.setStyleSheet(self._dark_input_style)
        update_layout.addWidget(self.update_check_checkbox)
        update_row = QHBoxLayout()
        update_row.setSpacing(10)
        self.check_updates_button = action_button("Check for updates", "secondary", "sync")
        self.check_updates_button.clicked.connect(self._on_check_updates)
        self.check_updates_button.setEnabled(False)         # until attach_updates()
        update_row.addWidget(self.check_updates_button)
        self.whats_new_button = action_button("What's new", "secondary", "info")
        self.whats_new_button.clicked.connect(lambda: show_whats_new(self))
        update_row.addWidget(self.whats_new_button)
        self.update_status_label = hint_label(f"You have version {version.__version__}.")
        update_row.addWidget(self.update_status_label, 1)
        update_layout.addLayout(update_row)
        layout.addWidget(update_group)
        layout.addStretch(1)
        tab_layout = QVBoxLayout(self.network_tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        tab_layout.addWidget(_TabScrollArea(content))

    def _build_optimizer_tab(self):
        layout = QVBoxLayout(self.optimizer_tab)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(8)

        mangadot_group = QGroupBox("MANGADOT COMPRESSION")
        mangadot_layout = QVBoxLayout(mangadot_group)
        mangadot_layout.setSpacing(4)
        mangadot_layout.setContentsMargins(0, 0, 0, 0)
        self.mangadot_compression_cb = QCheckBox("Compress chapters the way MangaDot does before uploading")
        self.mangadot_compression_cb.setStyleSheet(self._dark_input_style)
        self.mangadot_compression_cb.setChecked(config_mod.get_mangadot_compression())
        self.mangadot_compression_cb.toggled.connect(config_mod.set_mangadot_compression)
        mangadot_layout.addWidget(self.mangadot_compression_cb)
        hint = hint_label("WebP at quality 82, lossless for black and white pages. A page that wouldn't get smaller "
                          "is uploaded as it is, and your files are never changed. For cbz and zip.")
        hint.setContentsMargins(26, 0, 0, 0)
        mangadot_layout.addWidget(hint)
        layout.addWidget(mangadot_group)

        opt_group = QGroupBox("CBZ OPTIMIZER")
        opt_layout = QVBoxLayout(opt_group)
        opt_layout.setSpacing(8)
        opt_layout.setContentsMargins(0, 0, 0, 0)

        mode_layout = QVBoxLayout()
        mode_layout.setSpacing(4)

        self.radio_disabled = QRadioButton("Disabled")
        self.radio_chained = QRadioButton("Optimize before uploading")
        self.radio_standalone = QRadioButton("Standalone (optimize only, no upload)")
        self.radio_disabled.setChecked(True)
        for _rb in (self.radio_disabled, self.radio_chained, self.radio_standalone):
            _rb.setStyleSheet(self._dark_input_style)

        self.mode_bg = QButtonGroup(self)
        self.mode_bg.addButton(self.radio_disabled)
        self.mode_bg.addButton(self.radio_chained)
        self.mode_bg.addButton(self.radio_standalone)
        self.mode_bg.buttonToggled.connect(self._toggle_optimizer_options)

        mode_layout.addWidget(self.radio_disabled)
        mode_layout.addWidget(self.radio_chained)
        mode_layout.addWidget(self.radio_standalone)
        opt_layout.addLayout(mode_layout)

        self.options_container = QFrame()
        self.options_container.setObjectName("optionsCard")
        self.options_container.setStyleSheet(f"""
            QFrame#optionsCard {{
                background-color: {theme.INPUT_BG};
                border: 1px solid {theme.GLASS_BORDER};
                border-radius: {theme.RADIUS_MD}px;
            }}
        """)
        options_layout = QVBoxLayout(self.options_container)
        options_layout.setContentsMargins(12, 10, 12, 10)
        options_layout.setSpacing(6)

        self.pingo_cb = QCheckBox("Use Pingo backend (if available)")
        self.replace_cb = QCheckBox("Overwrite originals (destructive)")
        self.replace_cb.setToolTip("Replaces your original files. You'll be asked to confirm first.")
        self.lossy_cb = QCheckBox("Lossy compression (alters pixel data)")
        self.lossy_cb.toggled.connect(self._toggle_quality_spinners)
        for _cb in (self.pingo_cb, self.replace_cb, self.lossy_cb):
            _cb.setStyleSheet(self._dark_input_style)

        options_layout.addWidget(self.pingo_cb)
        options_layout.addWidget(self.replace_cb)
        options_layout.addWidget(self.lossy_cb)

        spinner_grid = QGridLayout()
        spinner_grid.setHorizontalSpacing(10)
        spinner_grid.setVerticalSpacing(2)
        self.jpeg_spin = QSpinBox()
        self.jpeg_spin.setRange(1, 95)
        self.jpeg_spin.setValue(85)
        self.webp_spin = QSpinBox()
        self.webp_spin.setRange(1, 100)
        self.webp_spin.setValue(85)
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 32)
        self.threads_spin.setValue(4)
        for col, (text, spin) in enumerate((("JPEG quality", self.jpeg_spin), ("WEBP quality", self.webp_spin),
                                            ("Threads", self.threads_spin))):
            spin.setStyleSheet(self._dark_input_style)
            spin.setMinimumHeight(32)
            cap = QLabel(text)
            cap.setProperty("role", "muted")
            spinner_grid.addWidget(cap, 0, col)
            spinner_grid.addWidget(spin, 1, col)
        options_layout.addSpacing(4)
        options_layout.addLayout(spinner_grid)

        opt_layout.addWidget(self.options_container)
        layout.addWidget(opt_group)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(hint_label("Image compressor: shrink or convert any image, comic or folder, without uploading."), 1)
        self.compressor_button = action_button("Open", "secondary", "image")
        self.compressor_button.clicked.connect(lambda: open_compressor())
        row.addWidget(self.compressor_button)
        layout.addLayout(row)
        layout.addStretch(1)

        self._toggle_optimizer_options(self.radio_disabled, True)
        self._toggle_quality_spinners(False)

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
            title_lbl.setProperty("tokenRole", "title")
            title_lbl.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; font-weight: 600; background: transparent;")
            sub_parts = [t["masked"]]
            if t.get("username"):
                sub_parts.append(f"@{t['username']}")
            sub_lbl = hint_label(" \u00b7 ".join(sub_parts))
            sub_lbl.setProperty("tokenRole", "subtitle")
            sub_lbl.setStyleSheet(f"color: {Color.TEXT_SECONDARY}; background: transparent;")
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

    def _invalidate_cached_token_session(self):
        # Drop any cached Bearer session if token registry changes so Upload History rebuilds cleanly.
        if self.session is not None and str(self.session.headers.get("Authorization") or "").strip():
            self.session = None
            self.username = ""

    def _on_token_op_done(self, res):
        entry, err = res
        self._set_token_ops_enabled(True)
        self._invalidate_cached_token_session()
        self._reload_tokens_ui()
        if err:
            self.token_status_label.setText(f"\u274c {err}")
        elif entry:
            msg = util.redact_tokens(entry.get("status_message") or entry.get("status") or "Updated.")
            prefix = "\u2705 " if entry.get("status") in ("valid", "ok") else "\u26a0\ufe0f "
            self.token_status_label.setText(f"{prefix}{msg}")

    def _on_activate_token(self, token_id):
        tokens.set_active_token_id(token_id)
        self._invalidate_cached_token_session()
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
            self._invalidate_cached_token_session()
            self._reload_tokens_ui()

    # ---- Updates ----
    def attach_updates(self, updater):
        """Shows `updater`'s banner above the tabs and turns on the check button."""
        self._updates = updater
        self.update_banner = UpdateBanner(source=updater)
        self._outer_layout.insertWidget(0, self.update_banner)
        self.update_banner.height_changed.connect(self._fit_height)
        self.check_updates_button.setEnabled(True)
        updater.check_finished.connect(self._on_update_check_finished)
        if not self.update_banner.isHidden():
            self._fit_height()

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
        """This window still shows, and on Continue would save again, what was just removed."""
        if storage.SETTINGS in cleared:
            self.skip_profile_checkbox.setChecked(config_mod.get_skip_profile_screen())
            self.auto_refresh_web_checkbox.setChecked(config_mod.get_auto_refresh_web_session())
            self.update_check_checkbox.setChecked(updates.checks_enabled())
            self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(config_mod.get_theme())))
        if storage.LOGINS in cleared:
            self._invalidate_cached_token_session()
            self._reload_tokens_ui()
        if storage.REMINDERS in cleared:
            notifier = getattr(QApplication.instance(), "_reminder_notifier", None)
            if notifier is not None:
                notifier.refresh_count()
        self.clear_cache_status.setText("Cleared.")

    def _toggle_optimizer_options(self, *_args):
        enabled = not self.radio_disabled.isChecked()
        self.options_container.setEnabled(enabled)

    def _toggle_quality_spinners(self, checked):
        self.jpeg_spin.setEnabled(checked)
        self.webp_spin.setEnabled(checked)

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

    def _on_theme_combo_changed(self, _index=None):
        tid = self.theme_combo.currentData()
        if not tid:
            return
        self.theme_id = theme.apply_theme(QApplication.instance(), tid, persist=True)
        self.theme_changed.emit(self.theme_id)

    def apply_theme_colors(self):
        self._dark_input_style = theme.dark_input_style()
        for w in (
            self.token_name_input, self.token_secret_input,
            self.proxy_input, self.no_verify_checkbox, self.debug_checkbox,
            self.skip_profile_checkbox, self.auto_refresh_web_checkbox, self.theme_combo,
            self.update_check_checkbox,
            self.mangadot_compression_cb,
            self.radio_disabled, self.radio_chained, self.radio_standalone,
            self.pingo_cb, self.replace_cb, self.lossy_cb,
            self.jpeg_spin, self.webp_spin, self.threads_spin,
        ):
            if w is not None:
                w.setStyleSheet(self._dark_input_style)
        if hasattr(self, "options_container"):
            self.options_container.setStyleSheet(f"""
                QFrame#optionsCard {{
                    background-color: {theme.INPUT_BG};
                    border: 1px solid {theme.GLASS_BORDER};
                    border-radius: {theme.RADIUS_MD}px;
                }}
            """)
        if hasattr(self, "active_token_summary"):
            self.active_token_summary.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; font-weight: 600;")
        # Update existing token-list row label colors in-place instead of calling
        # _reload_tokens_ui() (which clears & deletes child QWidgets while
        # theme.apply_theme() is still iterating QApplication.allWidgets()).
        if hasattr(self, "token_list"):
            for i in range(self.token_list.count()):
                row_w = self.token_list.itemWidget(self.token_list.item(i))
                if row_w is None:
                    continue
                for lbl in row_w.findChildren(QLabel):
                    role = lbl.property("tokenRole")
                    if role == "title":
                        lbl.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; font-weight: 600; background: transparent;")
                    elif role == "subtitle":
                        lbl.setStyleSheet(f"color: {Color.TEXT_SECONDARY}; background: transparent;")

    def _collect_optimizer_settings(self):
        self.opt_pingo = self.pingo_cb.isChecked()
        self.opt_replace = self.replace_cb.isChecked()
        self.opt_lossy = self.lossy_cb.isChecked()
        self.opt_jpeg_q = self.jpeg_spin.value()
        self.opt_webp_q = self.webp_spin.value()
        self.opt_threads = self.threads_spin.value()

    def _on_open_upload_history(self):
        from .upload_history_dialog import UploadHistoryDialog
        session = self.session
        username = self.username
        if session is None:
            proxy_url = self.proxy_input.text().strip() or None
            no_verify = self.no_verify_checkbox.isChecked()
            debug_enabled = self.debug_checkbox.isChecked()
            session, token_info = tokens.build_active_token_session(
                proxy_url=proxy_url,
                proxy_no_verify=no_verify,
                debug_enabled=debug_enabled,
            )
            if token_info and not username:
                username = token_info.get("username") or ""
        dialog = UploadHistoryDialog(parent=self, session=session, username=username)
        dialog.exec()

    def _save_app_preferences(self):
        self.skip_profile_screen = self.skip_profile_checkbox.isChecked()
        config_mod.set_skip_profile_screen(self.skip_profile_screen)
        self.auto_refresh_web_session = self.auto_refresh_web_checkbox.isChecked()
        config_mod.set_auto_refresh_web_session(self.auto_refresh_web_session)
        updates.set_checks_enabled(self.update_check_checkbox.isChecked())
        if self._updates is not None:
            self._updates.settings_confirmed(*self.current_proxy())
        if hasattr(self, "theme_combo") and self.theme_combo.currentData():
            self.theme_id = str(self.theme_combo.currentData())
            config_mod.set_theme(self.theme_id)

    def _on_dry_run(self):
        self.launch_mode = "dry_run"
        self.opt_mode = "disabled"
        self._save_app_preferences()
        if self.stay_open_on_accept:
            self.settings_confirmed.emit()
        else:
            self.accept()

    def _on_accept(self):
        if self._accept_check_thread is not None and thread_is_running(self._accept_check_thread):
            return
        proxy_url = self.proxy_input.text().strip()
        if proxy_url:
            self.continue_button.setEnabled(False)
            self.continue_button.setText("Checking proxy\u2026")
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
        self.continue_button.setEnabled(True)
        self.continue_button.setText("Continue")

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
        self._save_app_preferences()
        self.launch_mode = "normal"

        if self.radio_chained.isChecked():
            self.opt_mode = "chained"
        elif self.radio_standalone.isChecked():
            self.opt_mode = "standalone"
        else:
            self.opt_mode = "disabled"

        self._collect_optimizer_settings()

        if self.stay_open_on_accept:
            self.settings_confirmed.emit()
        else:
            self.accept()

    def closeEvent(self, event):
        seen = set()
        for thread in (*self._threads, self._proxy_test_thread, self._accept_check_thread, self._token_op_thread):
            if thread is not None and id(thread) not in seen and thread_is_running(thread):
                seen.add(id(thread))
                thread.quit()
                thread.wait(2000)
        super().closeEvent(event)
