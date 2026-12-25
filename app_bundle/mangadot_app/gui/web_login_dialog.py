"""In-app QtWebEngine login dialog and silent session auto-refresh.

Keeps browser-based authentication self-contained inside PySide6 without
scanning external browsers via rookiepy or spawning CDP/Gecko debug processes.
QtWebEngine modules are imported lazily so headless tests and token-only
sessions never initialize Chromium unless explicitly invoked.
"""
import logging
import sys
from urllib.parse import urlparse

import requests
from PySide6.QtCore import QEventLoop, Qt, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
)

from .. import auth
from .. import browser_part
from .. import config as config_mod
from .. import tokens
from .. import util
from . import browser_setup, theme, workers
from .theme import Color
from .widgets import action_button, glyph_label

try:
    import shiboken6
except ImportError:
    shiboken6 = None


LOGIN_URL = f"{auth.BASE_URL}/login"
HOME_URL = f"{auth.BASE_URL}/"

_SHARED_PROFILE = None
_SIGNED_OUT = False         # the saved cookies were cleared, but their (empty) file is still there
_SHARED_PROFILE_DIR = None
_COOKIE_MAP = {}
_COOKIE_SIGNALS_WIRED = False


def _is_valid(obj) -> bool:
    if obj is None:
        return False
    if shiboken6 is not None:
        return shiboken6.isValid(obj)
    return True


def _import_webengine():
    """Lazy-import QtWebEngine classes; returns (View, Page, Profile) or Nones."""
    if "PySide6.QtWebEngineWidgets" not in sys.modules and not browser_part.is_complete():
        return None, None, None
    try:
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        return QWebEngineView, QWebEnginePage, QWebEngineProfile
    except Exception as exc:
        logging.debug("QtWebEngine unavailable: %s: %s", type(exc).__name__, exc)
        return None, None, None


def is_webengine_available() -> bool:
    """Return True if PySide6.QtWebEngineWidgets can be imported."""
    view_cls, _, _ = _import_webengine()
    return view_cls is not None


def _is_mangadot_domain(domain: str) -> bool:
    dom = (domain or "").lstrip(".").lower()
    return dom == "mangadot.net" or dom.endswith(".mangadot.net")


def _on_cookie_added(cookie) -> None:
    global _SIGNED_OUT
    dom = cookie.domain()
    if not _is_mangadot_domain(dom):
        return
    name = bytes(cookie.name()).decode("utf-8", errors="replace")
    val = bytes(cookie.value()).decode("utf-8", errors="replace")
    if name == "__Secure-mangadot_session":
        _SIGNED_OUT = False
    _COOKIE_MAP[(dom, name)] = {
        "name": name,
        "value": val,
        "domain": dom,
        "path": cookie.path() or "/",
    }


def _on_cookie_removed(cookie) -> None:
    dom = cookie.domain()
    name = bytes(cookie.name()).decode("utf-8", errors="replace")
    _COOKIE_MAP.pop((dom, name), None)


def get_shared_web_profile():
    """Return the persistent QWebEngineProfile for MangaDot login."""
    global _SHARED_PROFILE, _SHARED_PROFILE_DIR, _COOKIE_SIGNALS_WIRED
    _, _, profile_cls = _import_webengine()
    if profile_cls is None:
        return None

    target_dir = str(config_mod.web_profile_dir())
    if _SHARED_PROFILE is not None and _is_valid(_SHARED_PROFILE):
        if _SHARED_PROFILE_DIR == target_dir:
            return _SHARED_PROFILE
        shutdown_shared_web_profile()

    app = QApplication.instance()
    prof = profile_cls("mangadot_web_auth", app)
    prof.setPersistentStoragePath(target_dir)
    prof.setCachePath(target_dir)
    prof.setPersistentCookiesPolicy(profile_cls.ForcePersistentCookies)

    _COOKIE_MAP.clear()
    store = prof.cookieStore()
    store.cookieAdded.connect(_on_cookie_added)
    store.cookieRemoved.connect(_on_cookie_removed)
    store.loadAllCookies()
    _COOKIE_SIGNALS_WIRED = True

    _SHARED_PROFILE = prof
    _SHARED_PROFILE_DIR = target_dir
    return prof


def shutdown_shared_web_profile() -> None:
    """Release the shared QWebEngineProfile cleanly before app exit."""
    global _SHARED_PROFILE, _SHARED_PROFILE_DIR, _COOKIE_SIGNALS_WIRED
    prof = _SHARED_PROFILE
    _SHARED_PROFILE = None
    _SHARED_PROFILE_DIR = None
    _COOKIE_MAP.clear()
    _COOKIE_SIGNALS_WIRED = False
    if prof is not None and _is_valid(prof):
        try:
            prof.deleteLater()
        except RuntimeError:
            pass


def clear_loaded_profile(sign_out=False) -> bool:
    """Empties the browser cache, and with `sign_out` the cookies, of the profile
    this app has open. False when none is open: its files can then be deleted."""
    global _SIGNED_OUT
    prof = _SHARED_PROFILE
    if prof is None or not _is_valid(prof):
        return False
    prof.clearHttpCache()
    if sign_out:
        prof.cookieStore().deleteAllCookies()
        _COOKIE_MAP.clear()
        _SIGNED_OUT = True
    return True


def has_saved_web_session() -> bool:
    """True when the persistent WebEngine profile appears to hold cookies."""
    if any(name == "__Secure-mangadot_session" for _, name in _COOKIE_MAP):
        return True
    if _SIGNED_OUT:
        return False
    pdir = config_mod.web_profile_dir()
    return any((pdir / rel).is_file() for rel in ("Cookies", "Default/Cookies"))


def snapshot_cookies() -> list[dict]:
    """Return a thread-safe copy of tracked mangadot.net cookies."""
    return [dict(item) for item in _COOKIE_MAP.values()]


def apply_cookies_to_session(req_session, cookie_list=None, user_agent=None) -> None:
    """Replace auth on `req_session` with captured WebEngine cookies + UA."""
    tokens.clear_bearer_from_session(req_session)
    req_session.cookies.clear()
    for c in (cookie_list if cookie_list is not None else snapshot_cookies()):
        req_session.cookies.set(
            c["name"],
            c["value"],
            domain=c.get("domain") or "mangadot.net",
            path=c.get("path") or "/",
        )
    if user_agent:
        req_session.headers["User-Agent"] = user_agent


def _build_probe_session(base_session, cookie_list, user_agent):
    """Create an isolated requests.Session copying proxy/TLS settings."""
    probe = requests.Session()
    if getattr(base_session, "proxies", None):
        probe.proxies.update(base_session.proxies)
    probe.verify = getattr(base_session, "verify", True)
    apply_cookies_to_session(probe, cookie_list=cookie_list, user_agent=user_agent)
    return probe


class _ScopedProxy:
    """Temporarily configures QNetworkProxy if base_session uses an HTTP proxy."""

    def __init__(self, base_session):
        self._prev = None
        self._active = False
        proxies = getattr(base_session, "proxies", None) or {}
        proxy_url = proxies.get("https") or proxies.get("http")
        if not proxy_url:
            return
        parsed = urlparse(proxy_url)
        if not parsed.hostname or not parsed.port:
            return
        self._prev = QNetworkProxy.applicationProxy()
        qp = QNetworkProxy(
            QNetworkProxy.HttpProxy,
            parsed.hostname,
            int(parsed.port),
            parsed.username or "",
            parsed.password or "",
        )
        QNetworkProxy.setApplicationProxy(qp)
        self._active = True

    def restore(self):
        if self._active and self._prev is not None:
            QNetworkProxy.setApplicationProxy(self._prev)
            self._active = False


def _make_page_class(page_base_cls):
    class _MangaDotWebPage(page_base_cls):
        def __init__(self, profile, parent=None, on_popup=None):
            super().__init__(profile, parent)
            self._on_popup = on_popup

        def createWindow(self, _win_type):
            if self._on_popup:
                return self._on_popup()
            return None

        def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
            # Silence noisy third-party console messages from MangaDot's bundles.
            return

    return _MangaDotWebPage


def try_silent_web_refresh(req_session, timeout_ms: int = 5000, parent=None):
    """Attempt a silent off-screen reload in the persistent WebEngine profile.

    Returns (winner_dict, reason). Never shows a window on screen.
    """
    view_cls, page_cls, _ = _import_webengine()
    if view_cls is None or QApplication.instance() is None:
        return None, "QtWebEngine is not available in this environment."

    prof = get_shared_web_profile()
    if prof is None:
        return None, "Could not initialize WebEngine profile."

    scoped_proxy = _ScopedProxy(req_session)
    page_klass = _make_page_class(page_cls)
    view = view_cls(parent)
    view.setAttribute(Qt.WA_DontShowOnScreen, True)
    view.resize(1024, 720)
    page = page_klass(prof, view)
    view.setPage(page)

    loop = QEventLoop()
    result_holder = {"winner": None, "reason": "Timed out refreshing browser session."}
    state = {"done": False, "checking": False, "threads": [], "workers": []}

    def _finish(winner, reason):
        if state["done"]:
            return
        state["done"] = True
        result_holder["winner"] = winner
        result_holder["reason"] = reason
        if loop.isRunning():
            loop.quit()

    def _run_probe():
        if state["done"] or state["checking"]:
            return
        cookies_snap = snapshot_cookies()
        if not any(c["name"] == "__Secure-mangadot_session" for c in cookies_snap):
            return
        state["checking"] = True
        ua = prof.httpUserAgent()
        probe = _build_probe_session(req_session, cookies_snap, ua)

        def _do():
            try:
                name, uid, reason = auth.validate_session(probe)
                return name, uid, reason, cookies_snap, ua
            finally:
                probe.close()

        def _on_done(res):
            state["checking"] = False
            if state["done"]:
                return
            name, uid, reason, snap, used_ua = res
            if name and uid is not None:
                apply_cookies_to_session(req_session, cookie_list=snap, user_agent=used_ua)
                _finish({
                    "username": name,
                    "user_id": uid,
                    "browser": "In-App Browser",
                    "auth_mode": "browser",
                }, "ok")
            else:
                result_holder["reason"] = reason or "Session not active"

        t, w = workers.run_callable(_do, on_finished=_on_done)
        state["threads"].append(t)
        state["workers"].append(w)

    def _on_load_finished(ok):
        if state["done"]:
            return
        QTimer.singleShot(250, _run_probe)

    def _on_cookie_signal(_c):
        if not state["done"]:
            QTimer.singleShot(300, _run_probe)

    store = prof.cookieStore()
    store.cookieAdded.connect(_on_cookie_signal)
    view.loadFinished.connect(_on_load_finished)

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: _finish(None, result_holder["reason"]))
    timer.start(max(1000, int(timeout_ms)))

    app = QApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(lambda: _finish(None, "Application closing"))

    try:
        view.show()
        view.load(QUrl(HOME_URL))
        loop.exec()
    finally:
        timer.stop()
        try:
            store.cookieAdded.disconnect(_on_cookie_signal)
        except (RuntimeError, TypeError):
            pass
        if _is_valid(view):
            try:
                view.stop()
                view.setPage(None)
                view.close()
                view.deleteLater()
            except RuntimeError:
                pass
        if _is_valid(page):
            try:
                page.deleteLater()
            except RuntimeError:
                pass
        scoped_proxy.restore()

    return result_holder["winner"], result_holder["reason"]


class WebLoginDialog(QDialog):
    """Interactive QtWebEngine dialog for signing into MangaDot in-app."""

    def __init__(self, session, start_url=LOGIN_URL, initial_message=None, parent=None):
        super().__init__(parent)
        self.session = session
        self.start_url = start_url or LOGIN_URL
        self.winner = None
        self._stopped = False
        self._check_in_flight = False
        self._popup_windows = []
        self._threads = []
        self._workers = []
        self._scoped_proxy = _ScopedProxy(session)

        self.setWindowTitle("Sign in to MangaDot \u2014 In-App Browser")
        self.setModal(True)

        app = QApplication.instance()
        screen = app.primaryScreen() if app is not None else None
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(min(980, int(avail.width() * 0.92)), min(760, int(avail.height() * 0.90)))
        else:
            self.resize(960, 720)

        self._profile = get_shared_web_profile()
        self._page = None
        self._view = None
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(450)
        self._debounce.timeout.connect(self._check_session_now)

        self._build_ui(initial_message)
        self._wire_webengine()

    def _build_ui(self, initial_message):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        bar = QFrame()
        bar.setProperty("glass", "info")
        bar_row = QHBoxLayout(bar)
        bar_row.setContentsMargins(12, 8, 12, 8)
        bar_row.setSpacing(8)
        bar_row.addWidget(glyph_label("globe", Color.ACCENT, 16))

        self.status_label = QLabel(
            initial_message or "Sign in below (or pass Cloudflare). Login completes automatically."
        )
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; background: transparent;")
        bar_row.addWidget(self.status_label, 1)

        self.reload_button = action_button("Reload", "secondary", "refresh")
        self.reload_button.clicked.connect(self._on_reload)
        bar_row.addWidget(self.reload_button)

        self.clear_button = action_button("Clear Cookies", "secondary", "close")
        self.clear_button.setToolTip("Clear saved In-App Browser cookies to switch accounts")
        self.clear_button.clicked.connect(self._on_clear_cookies)
        bar_row.addWidget(self.clear_button)

        self.check_button = action_button("Check && Continue", "primary", "forward")
        self.check_button.clicked.connect(self._check_session_now)
        bar_row.addWidget(self.check_button)

        self.cancel_button = action_button("Cancel", "flat")
        self.cancel_button.clicked.connect(self.reject)
        bar_row.addWidget(self.cancel_button)

        outer.addWidget(bar)
        self._web_container = QVBoxLayout()
        self._web_container.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(self._web_container, 1)

    def _wire_webengine(self):
        view_cls, page_cls, _ = _import_webengine()
        if view_cls is None or self._profile is None:
            err_lbl = QLabel(
                "QtWebEngine is not available in this Python environment. "
                "Please sign in using an Upload Token instead."
            )
            err_lbl.setWordWrap(True)
            self._web_container.addWidget(err_lbl)
            self.check_button.setEnabled(False)
            self.reload_button.setEnabled(False)
            return

        page_klass = _make_page_class(page_cls)
        self._view = view_cls(self)

        def _spawn_popup():
            popup = QDialog(self)
            popup.setWindowTitle("MangaDot Sign-in Popup")
            popup.resize(540, 680)
            pv_lay = QVBoxLayout(popup)
            pv_lay.setContentsMargins(0, 0, 0, 0)
            pview = view_cls(popup)
            ppage = page_klass(self._profile, pview, on_popup=_spawn_popup)
            pview.setPage(ppage)
            pv_lay.addWidget(pview)
            popup.finished.connect(lambda _r, pv=pview, pp=ppage: self._cleanup_popup_view(pv, pp))
            self._popup_windows.append((popup, pview, ppage))
            popup.show()
            return ppage

        self._page = page_klass(self._profile, self._view, on_popup=_spawn_popup)
        self._view.setPage(self._page)
        self._web_container.addWidget(self._view, 1)

        self._profile.cookieStore().cookieAdded.connect(self._on_cookie_event)
        self._view.loadFinished.connect(self._on_load_finished)
        self._view.load(QUrl(self.start_url))

    def _cleanup_popup_view(self, pview, ppage):
        if _is_valid(pview):
            try:
                pview.stop()
                pview.setPage(None)
            except RuntimeError:
                pass
        if _is_valid(ppage):
            try:
                ppage.deleteLater()
            except RuntimeError:
                pass

    def _on_cookie_event(self, cookie):
        if self._stopped or not _is_valid(self):
            return
        if _is_mangadot_domain(cookie.domain()):
            name = bytes(cookie.name()).decode("utf-8", errors="replace")
            if name in ("__Secure-mangadot_session", "cf_clearance"):
                self._debounce.start()

    def _on_load_finished(self, ok: bool):
        if self._stopped or not _is_valid(self):
            return
        if ok:
            self._debounce.start()

    def _on_reload(self):
        if self._view is not None and _is_valid(self._view):
            self.status_label.setText("Reloading page\u2026")
            self._view.reload()

    def _on_clear_cookies(self):
        if self._profile is not None and _is_valid(self._profile):
            self._profile.cookieStore().deleteAllCookies()
        _COOKIE_MAP.clear()
        self.status_label.setText("Cleared saved browser cookies. Sign in below.")
        if self._view is not None and _is_valid(self._view):
            self._view.load(QUrl(LOGIN_URL))

    def _check_session_now(self):
        if self._stopped or self._check_in_flight or not _is_valid(self):
            return
        if self._profile is None:
            return
        snap = snapshot_cookies()
        if not any(c["name"] == "__Secure-mangadot_session" for c in snap):
            self.status_label.setText("Waiting for MangaDot login session cookie\u2026")
            return

        self._check_in_flight = True
        self.check_button.setEnabled(False)
        self.status_label.setText("Session cookie detected \u2014 verifying with MangaDot\u2026")

        ua = self._profile.httpUserAgent()
        probe = _build_probe_session(self.session, snap, ua)

        def _do():
            try:
                name, uid, reason = auth.validate_session(probe)
                return name, uid, reason, snap, ua
            finally:
                probe.close()

        workers.prune_finished(self._threads, self._workers)
        t, w = workers.run_callable(_do, on_finished=self._on_probe_finished, owner=self)
        self._threads.append(t)
        self._workers.append(w)

    def _on_probe_finished(self, res):
        self._check_in_flight = False
        if self._stopped or not _is_valid(self):
            return
        self.check_button.setEnabled(True)
        name, uid, reason, snap, ua = res
        if name and uid is not None:
            apply_cookies_to_session(self.session, cookie_list=snap, user_agent=ua)
            self.winner = {
                "username": name,
                "user_id": uid,
                "browser": "In-App Browser",
                "auth_mode": "browser",
            }
            self.status_label.setText(f"\u2705 Signed in as {name} via In-App Browser")
            self.accept()
            return
        self.status_label.setText(
            f"Waiting for sign-in confirmation ({util.redact_tokens(reason or 'not signed in yet')})."
        )

    def apply_theme_colors(self):
        if _is_valid(self.status_label):
            self.status_label.setStyleSheet(f"color: {Color.TEXT_PRIMARY}; background: transparent;")

    def _teardown(self):
        self._stopped = True
        self._debounce.stop()
        if self._profile is not None and _is_valid(self._profile):
            try:
                self._profile.cookieStore().cookieAdded.disconnect(self._on_cookie_event)
            except (RuntimeError, TypeError):
                pass
        for popup, pview, ppage in self._popup_windows:
            self._cleanup_popup_view(pview, ppage)
            if _is_valid(popup):
                try:
                    popup.close()
                except RuntimeError:
                    pass
        self._popup_windows.clear()
        if self._view is not None and _is_valid(self._view):
            try:
                self._view.stop()
                self._view.setPage(None)
            except RuntimeError:
                pass
        if self._page is not None and _is_valid(self._page):
            try:
                self._page.deleteLater()
            except RuntimeError:
                pass
        self._scoped_proxy.restore()

    def done(self, r):
        self._teardown()
        super().done(r)

    def closeEvent(self, event):
        self._teardown()
        super().closeEvent(event)


def authenticate_with_webengine(req_session, parent=None, status_callback=None, allow_silent=True):
    """Run silent WebEngine refresh (if cookies exist) then interactive login dialog.

    Returns (winner_dict, status_reason). Shared by LoginScreen and mid-upload recovery.
    """
    if not is_webengine_available():
        reason = browser_setup.offer(req_session, parent)
        if reason:
            return None, reason
        if not is_webengine_available():
            return None, "The sign-in browser is installed. Close the uploader and open it again to use it."

    tokens.clear_bearer_from_session(req_session)
    app = QApplication.instance()

    if allow_silent and has_saved_web_session():
        if status_callback:
            status_callback("Refreshing saved In-App Browser session\u2026")
        if app is not None:
            app.processEvents()
        winner, _reason = try_silent_web_refresh(req_session, timeout_ms=5000, parent=parent)
        if winner:
            return winner, "ok"

    if status_callback:
        status_callback("Sign in inside the In-App Browser window\u2026")
    dlg = WebLoginDialog(req_session, parent=parent)
    if dlg.exec() == QDialog.Accepted and dlg.winner:
        return dict(dlg.winner), "ok"
    return None, "In-App Browser sign-in cancelled or incomplete."
