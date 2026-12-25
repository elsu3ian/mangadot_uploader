"""Login screen — Upload Token primary auth with explicit In-App Browser fallback."""
from PySide6.QtCore import Qt, QThread, Signal, QObject, QTimer
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QComboBox, QFrame
)

from .. import net
from .. import tokens
from .. import util
from . import glass, thread_is_running
from . import web_login_dialog
from .widgets import BrandLogo, heading, action_button, continue_button, glyph_label, section_label, hint_label
from .theme import Color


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
    input_needed = Signal()             # the saved token is missing or didn't work

    def __init__(self, parent=None, proxy_url=None, proxy_no_verify=False, debug_enabled=False):
        super().__init__(parent)
        self.setWindowTitle("Sign in")
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        glass.attach(self)
        self.setModal(False)
        self.setFixedWidth(560)

        self._proxy_url = proxy_url
        self._proxy_no_verify = proxy_no_verify
        self._debug_enabled = debug_enabled
        self._proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

        self.session = net.create_base_session(proxy_url, proxy_no_verify, debug_enabled)

        self._token_thread = None
        self._token_worker = None
        self._stopped = False
        self.needs_input = False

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
        brand_row.addWidget(BrandLogo(28))
        brand_row.addStretch(1)
        outer.addLayout(brand_row)

        outer.addWidget(heading(
            "Sign in",
            "Paste an upload token from mangadot.net, or sign in with the in-app browser."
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


        # Saved Upload Tokens row (switch + re-verify)
        self.token_row = QFrame()
        self.token_row.setProperty("section", "true")
        tr_outer = QVBoxLayout(self.token_row)
        tr_outer.setContentsMargins(0, 12, 0, 4)
        tr_outer.setSpacing(8)
        tr_outer.addWidget(section_label("Saved upload tokens"))

        tr_controls = QHBoxLayout()
        tr_controls.setSpacing(8)
        self.token_combo = QComboBox()
        self.token_combo.setMinimumHeight(34)
        self.verify_token_button = action_button("Verify && Sign in", "primary", "refresh")
        self.verify_token_button.clicked.connect(self._on_verify_selected_token)
        tr_controls.addWidget(self.token_combo, 1)
        tr_controls.addWidget(self.verify_token_button)
        tr_outer.addLayout(tr_controls)
        self.token_row.setVisible(False)
        outer.addWidget(self.token_row)

        # Add Upload Token card
        self.add_token_box = QFrame()
        self.add_token_box.setProperty("section", "true")
        add_outer = QVBoxLayout(self.add_token_box)
        add_outer.setContentsMargins(0, 12, 0, 4)
        add_outer.setSpacing(8)
        add_outer.addWidget(section_label("Add an upload token"))

        inputs_row = QHBoxLayout()
        inputs_row.setSpacing(8)
        self.token_name_input = QLineEdit()
        self.token_name_input.setPlaceholderText("Name, e.g. Main")
        self.token_name_input.setMinimumHeight(34)

        self.token_secret_input = QLineEdit()
        self.token_secret_input.setPlaceholderText("Paste mdot_... token")
        self.token_secret_input.setEchoMode(QLineEdit.Password)
        self.token_secret_input.setMinimumHeight(34)

        self.add_token_button = action_button("Add && Verify", "secondary", "forward")
        self.add_token_button.clicked.connect(self._on_add_token_clicked)

        inputs_row.addWidget(self.token_name_input, 2)
        inputs_row.addWidget(self.token_secret_input, 3)
        inputs_row.addWidget(self.add_token_button)
        add_outer.addLayout(inputs_row)
        self.add_token_box.setVisible(False)
        outer.addWidget(self.add_token_box)

        # Explicit In-App Browser fallback controls
        self.fallback_box = QFrame()
        self.fallback_box.setProperty("section", "true")
        fb_outer = QVBoxLayout(self.fallback_box)
        fb_outer.setContentsMargins(0, 12, 0, 4)
        fb_outer.setSpacing(8)
        fb_outer.addWidget(section_label("Sign in with the in-app browser"))

        fb_row = QHBoxLayout()
        fb_row.setSpacing(10)
        self.browser_login_button = action_button(
            "Sign in with In-App Browser", "secondary", "globe",
            "Open MangaDot in an in-app browser window (auto-saves cookies & Cloudflare clearance)"
        )
        self.browser_login_button.clicked.connect(self._on_in_app_browser_login)
        fb_row.addWidget(self.browser_login_button)
        fb_row.addWidget(
            hint_label("No Chrome/Firefox cookie scanning."),
            1,
        )
        fb_outer.addLayout(fb_row)

        self.fallback_box.setVisible(False)
        outer.addWidget(self.fallback_box)

        # Continue button (shown only if needed)
        self.continue_box = QWidget()
        bottom_row = QHBoxLayout(self.continue_box)
        bottom_row.setContentsMargins(0, 4, 0, 0)
        bottom_row.addStretch(1)
        self.continue_button = continue_button()
        self.continue_button.setMinimumWidth(140)
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self._on_continue)
        bottom_row.addWidget(self.continue_button)
        self.continue_box.setVisible(False)
        outer.addWidget(self.continue_box)

    def showEvent(self, event):
        super().showEvent(event)
        self._resize_to_content()           # only now do the controls have their real height
        self.content_resized.emit()

    def _resize_to_content(self):
        """As high as the content needs. adjustSize() measures the wrapped texts for
        another width, which cut off the buttons."""
        self.layout().activate()
        self.resize(self.width(), self.layout().totalHeightForWidth(self.width()))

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
        self._resize_to_content()
        self.content_resized.emit()
        self.needs_input = True
        self.input_needed.emit()

    def _set_inputs_enabled(self, enabled):
        for w in (
            self.token_combo, self.verify_token_button,
            self.token_name_input, self.token_secret_input, self.add_token_button,
            self.browser_login_button,
        ):
            w.setEnabled(enabled)

    def _start_initial_auth(self):
        """Primary auth: verify active Upload Token only. Never silently open browser auth."""
        active = tokens.get_active_token()
        if not active:
            self.status_label.setText(
                "No Upload Token configured. Add a MangaDot Upload Token below, "
                "or use In-App Browser Sign-In."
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

    def _on_in_app_browser_login(self):
        if self._token_thread is not None and thread_is_running(self._token_thread):
            return
        self._stopped = False
        self._set_inputs_enabled(False)
        self.continue_box.setVisible(False)
        self.continue_button.setEnabled(False)

        winner, reason = web_login_dialog.authenticate_with_webengine(
            self.session,
            parent=self,
            status_callback=self.status_label.setText,
            allow_silent=True,
        )
        if self._stopped:
            return
        self._set_inputs_enabled(True)
        if winner:
            self._complete_browser_login(winner)
            return

        self.status_label.setText(
            f"{reason} Add/select an Upload Token above or try In-App Browser again."
        )
        self._show_auth_options()

    def _complete_browser_login(self, winner):
        self._auth_mode = "browser"
        self._auth_label = winner.get("browser") or "In-App Browser"
        self._winner = dict(winner)
        self._winner["auth_mode"] = "browser"
        self.status_label.setText(
            f"\u2705 Logged in as {winner['username']} via {self._auth_label}"
        )
        self.continue_button.setEnabled(True)
        QTimer.singleShot(0, self._on_continue)

    def _on_continue(self):
        if self._stopped:
            return
        if self._winner:
            self.login_succeeded.emit(
                self._winner["username"], self._winner["user_id"], self.session
            )

    def stop_background_work(self):
        self._stopped = True
        t = self._token_thread
        if t is not None and thread_is_running(t):
            t.quit()
            t.wait(3000)
