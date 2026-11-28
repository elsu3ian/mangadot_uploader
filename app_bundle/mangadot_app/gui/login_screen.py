"""Login screen — Upload Token primary auth with explicit browser cookie fallback."""
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QObject, QTimer, QSize
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QComboBox, QFrame
)
from PySide6.QtSvgWidgets import QSvgWidget

from .. import auth
from .. import net
from .. import tokens
from .. import util
from . import thread_is_running
from .widgets import heading, StatusPill, action_button, glyph_label, section_label
from . import theme
from .theme import Color

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_LOGO_PATH = _ASSETS_DIR / "mangadotnet-purple.svg"

STATUS_KIND = {
    "success": "success",
    "no_cookies": "neutral",
    "not_recognized": "warning",
    "error": "danger",
}

STATUS_LABELS = {
    "success": "Logged in",
    "no_cookies": "No saved login found",
    "not_recognized": "Cookies found, but not recognized",
    "error": "Failed",
}


class _AuthWorker(QObject):
    browser_attempted = Signal(dict)
    cdp_launch_message = Signal(str)
    finished = Signal(object, list)

    def __init__(self, session, browsers=None):
        super().__init__()
        self.session = session
        self.browsers = browsers

    def run(self):
        winner, results = auth.try_all_browsers(
            self.session,
            browsers=self.browsers,
            on_cdp_launch=self.cdp_launch_message.emit,
            progress_callback=self.browser_attempted.emit
        )
        self.finished.emit(winner, results)


class _TokenVerifyWorker(QObject):
    finished = Signal(object, str)

    def __init__(self, token_id, proxies=None, verify=True, debug_enabled=False):
        super().__init__()
        self.token_id = token_id
        self.proxies = proxies
        self.verify = verify
        self.debug_enabled = debug_enabled

    def run(self):
        try:
            entry = tokens.verify_token(
                self.token_id,
                proxies=self.proxies,
                verify=self.verify,
                debug_enabled=self.debug_enabled,
            )
            self.finished.emit(entry, "")
        except Exception as e:
            self.finished.emit(None, util.redact_tokens(str(e)))


class _TokenAddWorker(QObject):
    finished = Signal(object, str)

    def __init__(self, name, secret, proxies=None, verify=True, debug_enabled=False):
        super().__init__()
        self.name = name
        self.secret = secret
        self.proxies = proxies
        self.verify = verify
        self.debug_enabled = debug_enabled

    def run(self):
        try:
            entry = tokens.add_token(
                self.name,
                self.secret,
                verify=True,
                make_active=True,
                proxies=self.proxies,
                proxy_verify=self.verify,
                debug_enabled=self.debug_enabled,
            )
            self.finished.emit(entry, "")
        except Exception as e:
            self.finished.emit(None, util.redact_tokens(str(e)))


class LoginScreen(QDialog):
    login_succeeded = Signal(str, object, object)
    content_resized = Signal()

    def __init__(self, parent=None, proxy_url=None, proxy_no_verify=False, debug_enabled=False):
        super().__init__(parent)
        self.setWindowTitle("Signing in\u2026")
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.CustomizeWindowHint)
        self.setModal(False)
        self.setFixedWidth(560)

        self._proxy_url = proxy_url
        self._proxy_no_verify = proxy_no_verify
        self._debug_enabled = debug_enabled
        self._proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

        self.session = net.create_base_session(proxy_url, proxy_no_verify, debug_enabled)

        self._thread = None
        self._worker = None
        self._token_thread = None
        self._token_worker = None
        self._stopped = False

        self._auth_mode = "token"
        self._auth_label = ""
        self._active_token_info = None
        self._winner = None

        self._build_ui()
        self._start_initial_auth()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 18)
        outer.setSpacing(12)

        brand_row = QHBoxLayout()
        brand = QSvgWidget(str(_LOGO_PATH))
        brand.setFixedSize(140, 28)
        brand_row.addWidget(brand)
        brand_row.addStretch(1)
        outer.addLayout(brand_row)

        outer.addWidget(heading(
            "Sign in",
            "Upload Token auth is primary. Browser cookie scanning only runs if you explicitly choose fallback."
        ))

        # Live status strip
        status_box = QFrame()
        status_box.setProperty("glass", "info")
        status_row = QHBoxLayout(status_box)
        status_row.setContentsMargins(12, 10, 12, 10)
        status_row.setSpacing(10)
        status_row.addWidget(glyph_label("sync", Color.ACCENT, 16), 0, Qt.AlignTop)
        self.status_label = QLabel("Checking saved Upload Token\u2026")
        self.status_label.setWordWrap(True)
        status_row.addWidget(self.status_label, 1)
        outer.addWidget(status_box)

        dark_style = theme.dark_input_style()

        # Saved Upload Tokens row (switch + re-verify)
        self.token_row = QFrame()
        self.token_row.setProperty("glass", "true")
        tr_outer = QVBoxLayout(self.token_row)
        tr_outer.setContentsMargins(12, 10, 12, 10)
        tr_outer.setSpacing(8)
        tr_outer.addWidget(section_label("Saved Upload Tokens"))

        tr_controls = QHBoxLayout()
        tr_controls.setSpacing(8)
        self.token_combo = QComboBox()
        self.token_combo.setMinimumHeight(34)
        self.verify_token_button = action_button("Verify & Sign in", "primary", "refresh")
        self.verify_token_button.clicked.connect(self._on_verify_selected_token)
        tr_controls.addWidget(self.token_combo, 1)
        tr_controls.addWidget(self.verify_token_button)
        tr_outer.addLayout(tr_controls)
        self.token_row.setVisible(False)
        outer.addWidget(self.token_row)

        # Add Upload Token card
        self.add_token_box = QFrame()
        self.add_token_box.setProperty("glass", "true")
        add_outer = QVBoxLayout(self.add_token_box)
        add_outer.setContentsMargins(12, 10, 12, 10)
        add_outer.setSpacing(8)
        add_outer.addWidget(section_label("Add Upload Token"))

        inputs_row = QHBoxLayout()
        inputs_row.setSpacing(8)
        self.token_name_input = QLineEdit()
        self.token_name_input.setPlaceholderText("Site token name (e.g. Main)")
        self.token_name_input.setStyleSheet(dark_style)
        self.token_name_input.setMinimumHeight(34)

        self.token_secret_input = QLineEdit()
        self.token_secret_input.setPlaceholderText("Paste mdot_... token")
        self.token_secret_input.setEchoMode(QLineEdit.Password)
        self.token_secret_input.setStyleSheet(dark_style)
        self.token_secret_input.setMinimumHeight(34)

        self.add_token_button = action_button("Add & Verify", "secondary", "forward")
        self.add_token_button.clicked.connect(self._on_add_token_clicked)

        inputs_row.addWidget(self.token_name_input, 2)
        inputs_row.addWidget(self.token_secret_input, 3)
        inputs_row.addWidget(self.add_token_button)
        add_outer.addLayout(inputs_row)
        self.add_token_box.setVisible(False)
        outer.addWidget(self.add_token_box)

        # Explicit browser cookie fallback controls
        self.fallback_box = QFrame()
        self.fallback_box.setProperty("glass", "true")
        fb_outer = QVBoxLayout(self.fallback_box)
        fb_outer.setContentsMargins(12, 10, 12, 10)
        fb_outer.setSpacing(8)
        fb_outer.addWidget(section_label("Browser Cookie Fallback (Manual)"))

        fb_row = QHBoxLayout()
        fb_row.setSpacing(8)
        self.scan_browsers_button = action_button(
            "Scan Browsers (Cookie Fallback)", "secondary", "globe",
            "Explicitly scan installed browsers for MangaDot cookies"
        )
        self.scan_browsers_button.clicked.connect(self._on_explicit_browser_scan)
        fb_row.addWidget(self.scan_browsers_button)
        fb_row.addStretch(1)
        fb_outer.addLayout(fb_row)

        self.retry_row = QWidget()
        retry_layout = QHBoxLayout(self.retry_row)
        retry_layout.setContentsMargins(0, 2, 0, 0)
        retry_layout.setSpacing(8)
        retry_label = QLabel("Or pick a browser:")
        retry_label.setProperty("role", "muted")
        self.browser_combo = QComboBox()
        self.browser_combo.addItems([b.title() for b in auth.ALL_BROWSER_CHOICES])
        self.browser_combo.setMinimumHeight(34)
        self.retry_button = action_button("Try Browser", "secondary", "refresh")
        self.retry_button.clicked.connect(self._on_manual_retry)
        retry_layout.addWidget(retry_label)
        retry_layout.addWidget(self.browser_combo, 1)
        retry_layout.addWidget(self.retry_button)
        fb_outer.addWidget(self.retry_row)

        self.fallback_box.setVisible(False)
        outer.addWidget(self.fallback_box)

        self.attempt_list = QListWidget()
        self.attempt_list.setObjectName("TransparentList")
        self.attempt_list.setFrameShape(QFrame.NoFrame)
        self.attempt_list.setFocusPolicy(Qt.NoFocus)
        self.attempt_list.setSelectionMode(QListWidget.NoSelection)
        self.attempt_list.setMaximumHeight(200)
        self.attempt_list.setSpacing(4)
        self.attempt_list.setVisible(False)
        outer.addWidget(self.attempt_list)

        # Continue button (shown only if needed)
        self.continue_box = QWidget()
        bottom_row = QHBoxLayout(self.continue_box)
        bottom_row.setContentsMargins(0, 4, 0, 0)
        bottom_row.addStretch(1)
        self.continue_button = action_button("  Continue", "primary", "forward")
        self.continue_button.setLayoutDirection(Qt.RightToLeft)
        self.continue_button.setMinimumWidth(140)
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self._on_continue)
        bottom_row.addWidget(self.continue_button)
        self.continue_box.setVisible(False)
        outer.addWidget(self.continue_box)

    def _refresh_token_combo(self, select_id=None):
        self.token_combo.clear()
        toks = tokens.list_tokens()
        active_id = select_id or tokens.get_active_token_id()
        sel_idx = 0
        for idx, t in enumerate(toks):
            uname = f"@{t['username']}" if t.get("username") else t.get("status", "unverified")
            label = f"{t['name']} ({uname}) \u2014 {t['masked']} [{t.get('status', 'unverified')}]"
            self.token_combo.addItem(label, t["id"])
            if t["id"] == active_id:
                sel_idx = idx
        if toks:
            self.token_combo.setCurrentIndex(sel_idx)
        self.token_row.setVisible(bool(toks))

    def _show_auth_options(self):
        self._refresh_token_combo()
        self.add_token_box.setVisible(True)
        self.fallback_box.setVisible(True)
        self._set_inputs_enabled(True)
        self.adjustSize()
        self.content_resized.emit()

    def _set_inputs_enabled(self, enabled):
        for w in (
            self.token_combo, self.verify_token_button,
            self.token_name_input, self.token_secret_input, self.add_token_button,
            self.scan_browsers_button, self.browser_combo, self.retry_button,
        ):
            w.setEnabled(enabled)

    def _start_initial_auth(self):
        """Primary auth: verify active Upload Token only. Never silently scan browsers."""
        active = tokens.get_active_token()
        if not active:
            self.status_label.setText(
                "No Upload Token configured. Add a MangaDot Upload Token below, "
                "or explicitly use Browser Cookie Fallback."
            )
            self._show_auth_options()
            return

        self.status_label.setText(
            f"Verifying Upload Token '{active['name']}' ({tokens.mask_token(active.get('token'))})\u2026"
        )
        self._verify_token_id(active["id"])

    def _verify_token_id(self, token_id):
        if self._token_thread is not None and thread_is_running(self._token_thread):
            return
        self._stopped = False
        self._set_inputs_enabled(False)

        self._token_thread = QThread()
        self._token_worker = _TokenVerifyWorker(
            token_id,
            proxies=self._proxies,
            verify=not self._proxy_no_verify,
            debug_enabled=self._debug_enabled,
        )
        self._token_worker.moveToThread(self._token_thread)
        self._token_thread.started.connect(self._token_worker.run)
        self._token_worker.finished.connect(self._on_token_auth_finished)
        self._token_worker.finished.connect(self._token_thread.quit)
        self._token_worker.finished.connect(self._token_worker.deleteLater)
        self._token_thread.finished.connect(self._token_thread.deleteLater)
        self._token_thread.start()

    def _on_verify_selected_token(self):
        tid = self.token_combo.currentData()
        if not tid:
            return
        tokens.set_active_token_id(tid)
        entry = tokens.get_token(tid)
        label = entry["name"] if entry else tid
        masked = tokens.mask_token(entry.get("token")) if entry else ""
        self.status_label.setText(f"Verifying Upload Token '{label}' ({masked})\u2026")
        self._verify_token_id(tid)

    def _on_add_token_clicked(self):
        if self._token_thread is not None and thread_is_running(self._token_thread):
            return
        name = self.token_name_input.text().strip()
        secret = self.token_secret_input.text().strip()
        if not secret:
            self.status_label.setText("Please paste an mdot_... Upload Token before verifying.")
            return

        self.token_secret_input.clear()
        self._stopped = False
        self._set_inputs_enabled(False)
        masked = tokens.mask_token(secret)
        self.status_label.setText(f"Verifying new Upload Token ({masked})\u2026")

        self._token_thread = QThread()
        self._token_worker = _TokenAddWorker(
            name,
            secret,
            proxies=self._proxies,
            verify=not self._proxy_no_verify,
            debug_enabled=self._debug_enabled,
        )
        self._token_worker.moveToThread(self._token_thread)
        self._token_thread.started.connect(self._token_worker.run)
        self._token_worker.finished.connect(self._on_token_auth_finished)
        self._token_worker.finished.connect(self._token_thread.quit)
        self._token_worker.finished.connect(self._token_worker.deleteLater)
        self._token_thread.finished.connect(self._token_thread.deleteLater)
        self._token_thread.start()

    def _on_token_auth_finished(self, entry, error_text):
        if self._stopped:
            return
        self._set_inputs_enabled(True)

        if error_text or not entry:
            self.status_label.setText(
                f"Upload Token verification error: {error_text or 'Unknown error'}. "
                "Try another token or use Browser Cookie Fallback."
            )
            self._show_auth_options()
            return

        if entry.get("status") == "valid" and entry.get("user_id") is not None:
            applied = tokens.apply_token_to_session(self.session, token_id=entry["id"])
            info = applied or entry
            self._auth_mode = "token"
            self._active_token_info = info
            self._auth_label = f"Token: {info['name']} ({info['masked']})"
            self._winner = {
                "username": info["username"],
                "user_id": info["user_id"],
                "browser": f"Token: {info['name']}",
                "auth_mode": "token",
                "token_id": info["id"],
                "token_name": info["name"],
                "token_masked": info["masked"],
            }
            self.status_label.setText(
                f"\u2705 Signed in as {info['username']} via Upload Token '{info['name']}' ({info['masked']})"
            )
            self.continue_button.setEnabled(True)
            QTimer.singleShot(0, self._on_continue)
            return

        status = entry.get("status")
        msg = util.redact_tokens(entry.get("status_message") or status or "Verification failed")
        if status == "cf_challenge":
            self.status_label.setText(
                f"Cloudflare challenged token '{entry['name']}' ({entry['masked']}): {msg}. "
                "Refresh/retry, switch token, or fall back to browser cookies."
            )
        elif status == "invalid":
            self.status_label.setText(
                f"Upload Token '{entry['name']}' ({entry['masked']}) was rejected (HTTP 401): {msg}. "
                "Switch/add a valid token or fall back to browser cookies."
            )
        else:
            self.status_label.setText(
                f"Could not verify token '{entry['name']}' ({entry['masked']}): {msg}."
            )
        self._show_auth_options()

    def _on_explicit_browser_scan(self):
        tokens.clear_bearer_from_session(self.session)
        self._auth_mode = "browser"
        self._start_scan()

    def _add_attempt_row(self, result):
        kind = STATUS_KIND.get(result["status"], "neutral")
        label = STATUS_LABELS.get(result["status"], result["status"])
        browser_name = result["browser"].title()

        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 46))

        row_widget = QFrame()
        row_widget.setProperty("glass", "true")

        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(12, 0, 12, 0)
        row_layout.setSpacing(12)

        row_layout.addWidget(glyph_label("globe", Color.TEXT_MUTED, 15))
        name_label = QLabel(browser_name)
        name_label.setFixedWidth(78)
        name_label.setStyleSheet("font-weight: 600; background: transparent;")
        row_layout.addWidget(name_label)

        pill = StatusPill(label, kind)
        row_layout.addWidget(pill)

        full_detail = ""
        if result["status"] in ("error", "not_recognized") and result.get("error_message"):
            full_detail = util.redact_tokens(result["error_message"])
        if result.get("chromium_hint"):
            full_detail = (full_detail + "  \u2014  " if full_detail else "") + "try the (cdp) version of this browser"

        if full_detail:
            display_detail = full_detail
            if len(display_detail) > 120:
                display_detail = display_detail[:119].rstrip() + "\u2026"

            detail_label = QLabel(display_detail)
            detail_label.setProperty("role", "hint")
            detail_label.setStyleSheet("background: transparent;")
            detail_label.setToolTip(full_detail)
            row_layout.addWidget(detail_label, stretch=1)
        else:
            row_layout.addStretch(1)

        if not self.attempt_list.isVisible():
            self.attempt_list.setVisible(True)

        self.attempt_list.addItem(item)
        self.attempt_list.setItemWidget(item, row_widget)
        self.attempt_list.setFixedHeight(min(4, self.attempt_list.count()) * 54 + 6)
        self.attempt_list.scheduleDelayedItemsLayout()
        self.adjustSize()
        self.content_resized.emit()

    def _start_scan(self, browsers=None):
        if self._thread is not None and thread_is_running(self._thread):
            return
        self._stopped = False
        tokens.clear_bearer_from_session(self.session)
        self._auth_mode = "browser"

        self.attempt_list.clear()
        self.attempt_list.setVisible(False)
        self.continue_box.setVisible(False)
        self.continue_button.setEnabled(False)
        self._set_inputs_enabled(False)
        self.status_label.setText("Scanning browsers for a saved MangaDot login\u2026")

        self._thread = QThread()
        self._worker = _AuthWorker(self.session, browsers=browsers)
        self._worker.moveToThread(self._thread)

        self._thread.started.connect(self._worker.run)
        self._worker.browser_attempted.connect(self._add_attempt_row)
        self._worker.cdp_launch_message.connect(self._on_cdp_launch_message)
        self._worker.finished.connect(self._on_scan_finished)
        self._worker.finished.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._thread.deleteLater)

        self._thread.start()

    def _on_cdp_launch_message(self, message):
        if self._stopped:
            return
        self.status_label.setText(message)

    def _on_scan_finished(self, winner, results):
        if self._stopped:
            return
        self._set_inputs_enabled(True)
        if winner:
            self._auth_mode = "browser"
            self._auth_label = winner["browser"].title()
            self._winner = dict(winner)
            self._winner["auth_mode"] = "browser"
            self.status_label.setText(f"\u2705 Logged in as {winner['username']} via {winner['browser'].title()}")
            self.continue_button.setEnabled(True)
            QTimer.singleShot(0, self._on_continue)
        else:
            self.status_label.setText(
                "Couldn't find a saved browser login. Add/select an Upload Token above, "
                "or pick a specific browser below."
            )
            self._show_auth_options()
            self.continue_box.setVisible(True)
        self.adjustSize()
        self.content_resized.emit()

    def _on_manual_retry(self):
        chosen_display = self.browser_combo.currentText()
        chosen = next(
            (b for b in auth.ALL_BROWSER_CHOICES if b.title() == chosen_display),
            chosen_display.lower()
        )
        self.status_label.setText(f"Trying {chosen_display}\u2026")
        self._start_scan(browsers=[chosen])

    def _on_continue(self):
        if self._stopped:
            return
        if self._winner:
            self.login_succeeded.emit(
                self._winner["username"], self._winner["user_id"], self.session
            )

    def stop_background_work(self):
        self._stopped = True
        for t in (self._thread, self._token_thread):
            if t is not None and thread_is_running(t):
                t.quit()
                t.wait(3000)
