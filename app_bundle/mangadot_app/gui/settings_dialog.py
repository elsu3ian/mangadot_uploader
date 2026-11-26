"""Startup settings dialog."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QLineEdit,
    QCheckBox, QPushButton, QDialogButtonBox, QMessageBox, QGroupBox,
    QRadioButton, QSpinBox, QButtonGroup, QFrame, QGridLayout
)

from .. import debugging
from .widgets import (heading, hint_label, make_flat, make_flat_link, GlassBox, section_label,
                      action_button, glyph_tile, ResponsiveRow)
from . import theme, thread_is_running, workers
from .theme import Color


class StartupSettingsDialog(QDialog):
    # Emitted once settings are confirmed and validated (proxy check passed,
    # or the user chose to continue anyway). Fires instead of closing the
    # dialog when `stay_open_on_accept` is set, so callers that want the
    # dialog to remain on screen (e.g. to reuse it for a second instance)
    # can listen for this rather than relying on exec()/accept() to return.
    settings_confirmed = Signal()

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

        self._build_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 18)
        outer.setSpacing(14)

        outer.addWidget(heading("Before we start", "Set up networking and image optimization, then continue."))

        columns = ResponsiveRow(breakpoint=700, spacing=14)

        # ---- left: network ----
        net_group = QGroupBox("NETWORK && DEBUGGING")   # "&&" shows one "&" (a single one is a shortcut marker)
        net_layout = QVBoxLayout(net_group)
        net_layout.setContentsMargins(0, 0, 0, 0)
        net_layout.setSpacing(8)

        net_layout.addWidget(section_label("Proxy URL"))
        self.proxy_input = QLineEdit()
        self.proxy_input.setPlaceholderText("http://user:pass@host:port (blank = no proxy)")
        self.proxy_input.setStyleSheet(self._dark_input_style)
        self.proxy_input.setMinimumHeight(36)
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
        self.test_button = action_button("Test proxy", "secondary", "globe",
                                         "Check that the proxy above can reach MangaDot")
        self.test_button.clicked.connect(self._on_test_proxy)
        test_row.addWidget(self.test_button)
        self.test_result_label = QLabel("")
        self.test_result_label.setWordWrap(True)
        test_row.addWidget(self.test_result_label, 1)
        net_layout.addLayout(test_row)
        net_layout.addStretch(1)
        columns.addWidget(net_group, 1)

        # ---- right: CBZ optimizer ----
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
        opt_layout.addStretch(1)
        columns.addWidget(opt_group, 1)

        outer.addWidget(columns)
        self._toggle_optimizer_options(self.radio_disabled, True)
        self._toggle_quality_spinners(False)

        # ---- shortcuts: Upload History and Dry Run as two small tiles ----
        shortcuts = ResponsiveRow(breakpoint=600, spacing=14)

        def _shortcut(glyph, title, text, button, tint):
            tile = QFrame()
            tile.setProperty("glass", "true")
            row = QHBoxLayout(tile)
            row.setContentsMargins(12, 10, 10, 10)
            row.setSpacing(12)
            row.addWidget(glyph_tile(glyph, tint, 18, 36), 0, Qt.AlignVCenter)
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
        shortcuts.addWidget(_shortcut("history", "Upload history",
                                      "Recorded series, chapter counts and release sync.",
                                      self.history_button, Color.ACCENT), 1)

        self.dry_run_button = action_button("Dry run", "danger", "flask")
        self.dry_run_button.clicked.connect(self._on_dry_run)
        shortcuts.addWidget(_shortcut("flask", "Preview only",
                                      "See how your files are parsed, without signing in or uploading.",
                                      self.dry_run_button, Color.CRIMSON), 1)
        outer.addWidget(shortcuts)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)
        bottom_row.addStretch(1)
        self.cancel_button = action_button("Cancel", "flat")
        self.cancel_button.clicked.connect(self.reject)
        bottom_row.addWidget(self.cancel_button)
        self.continue_button = action_button("  Continue", "primary", "forward")
        self.continue_button.setLayoutDirection(Qt.RightToLeft)      # arrow after the text
        self.continue_button.setMinimumWidth(140)
        self.continue_button.setDefault(True)
        self.continue_button.clicked.connect(self._on_accept)
        bottom_row.addWidget(self.continue_button)
        outer.addLayout(bottom_row)

        # fit the screen: never wider or taller than its free area
        screen_geo = QGuiApplication.primaryScreen().availableGeometry()
        self.setFixedWidth(min(860, int(screen_geo.width() * 0.95)))
        self.adjustSize()
        self.setFixedHeight(min(self.sizeHint().height(), int(screen_geo.height() * 0.95)))

        x = screen_geo.x() + (screen_geo.width() - self.width()) // 2
        y = screen_geo.y() + (screen_geo.height() - self.height()) // 2
        self.move(max(screen_geo.x(), x), max(screen_geo.y(), y))

    def _toggle_optimizer_options(self, *_args):
        enabled = not self.radio_disabled.isChecked()
        self.options_container.setEnabled(enabled)

    def _toggle_quality_spinners(self, checked):
        self.jpeg_spin.setEnabled(checked)
        self.webp_spin.setEnabled(checked)

    def _on_test_proxy(self):
        proxy_url = self.proxy_input.text().strip()
        if not proxy_url:
            self.test_result_label.setText("Enter a proxy URL first.")
            return

        self.test_result_label.setText("Testing\u2026")
        self.test_button.setEnabled(False)
        verify = not self.no_verify_checkbox.isChecked()
        # check_proxy() does a real network request with up to a 10s
        # timeout - running it directly here would freeze the whole
        # dialog (and the whole app, since this is modal) for that long.
        self._proxy_test_thread, self._proxy_test_worker = workers.run_callable(
            debugging.check_proxy, proxy_url, verify=verify,
            on_finished=self._on_proxy_test_result,
        )

    def _on_proxy_test_result(self, result):
        ok, err = result
        self.test_button.setEnabled(True)
        if ok:
            self.test_result_label.setText("\u2705 Proxy is reachable.")
            self.test_result_label.setStyleSheet(f"color: {Color.SUCCESS};")
        else:
            self.test_result_label.setText(f"\u274c {err}")
            self.test_result_label.setStyleSheet(f"color: {Color.DANGER};")

    def _collect_optimizer_settings(self):
        self.opt_pingo = self.pingo_cb.isChecked()
        self.opt_replace = self.replace_cb.isChecked()
        self.opt_lossy = self.lossy_cb.isChecked()
        self.opt_jpeg_q = self.jpeg_spin.value()
        self.opt_webp_q = self.webp_spin.value()
        self.opt_threads = self.threads_spin.value()

    def _on_open_upload_history(self):
        from .upload_history_dialog import UploadHistoryDialog
        dialog = UploadHistoryDialog(parent=self, session=self.session, username=self.username)
        dialog.exec()

    def _on_dry_run(self):
        self.launch_mode = "dry_run"
        self.opt_mode = "disabled"
        if self.stay_open_on_accept:
            self.settings_confirmed.emit()
        else:
            self.accept()

    def _on_accept(self):
        proxy_url = self.proxy_input.text().strip()
        if proxy_url:
            self.continue_button.setEnabled(False)
            self.continue_button.setText("Checking proxy\u2026")
            verify = not self.no_verify_checkbox.isChecked()
            self._accept_check_thread, self._accept_check_worker = workers.run_callable(
                debugging.check_proxy, proxy_url, verify=verify,
                on_finished=lambda result: self._finish_accept(proxy_url, result),
            )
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
        for thread in (self._proxy_test_thread, self._accept_check_thread):
            if thread is not None and thread_is_running(thread):
                thread.quit()
                thread.wait(2000)
        super().closeEvent(event)