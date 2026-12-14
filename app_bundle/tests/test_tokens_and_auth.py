"""Offline unit tests for mangadot_app.tokens, net, auth, config, and uploader 401/403."""
import concurrent.futures
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

APP_BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_BUNDLE))

from mangadot_app import auth
from mangadot_app import config as config_mod
from mangadot_app import net
from mangadot_app import tokens
from mangadot_app import uploader
from mangadot_app import util


def _load_cli_mod():
    repo_root = Path(__file__).resolve().parents[2]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    try:
        import mangadot as cli_mod
        return cli_mod
    except ImportError:
        return None


class _FakeResp:
    def __init__(self, status_code=200, body=None, headers=None, text=""):
        self.status_code = status_code
        self._body = body
        self.headers = dict(headers or {})
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}", response=self)


class TokensAndAuthTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tokens_path = str(Path(self._tmp.name) / "upload_tokens.json")

        for attr, val in {
            "CACHE_DIR": Path(self._tmp.name),
            "CONFIG_PATH": Path(self._tmp.name) / ".mangadot_uploader.json",
            "DB_PATH": Path(self._tmp.name) / "upload_history_db.json",
            "PAUSED_UPLOAD_PATH": Path(self._tmp.name) / "paused_upload.json",
        }.items():
            p = patch.object(config_mod, attr, val)
            p.start()
            self.addCleanup(p.stop)

    def test_mask_and_redact_tokens(self):
        secret = "mdot_abcd1234567890wxyz"
        self.assertEqual(tokens.mask_token(secret), "mdot_abcd...wxyz")
        self.assertNotIn(secret, util.redact_tokens(f"bad token {secret} here"))
        self.assertIn("mdot_abcd...wxyz", util.redact_tokens(f"bad token {secret} here"))

    def test_unlimited_named_tokens_crud_and_thread_safety(self):
        for i in range(12):
            entry = tokens.add_token(
                f"Acc_{i}",
                f"mdot_secret_{i:02d}_abcdef",
                verify=False,
                path=self.tokens_path,
            )
            self.assertNotIn("token", entry)
            self.assertEqual(entry["name"], f"Acc_{i}")
            self.assertNotEqual(entry["masked"], f"mdot_secret_{i:02d}_abcdef")

        listed = tokens.list_tokens(path=self.tokens_path)
        self.assertEqual(len(listed), 12)
        for item in listed:
            self.assertNotIn("token", item)

        tokens.rename_token(listed[0]["id"], "RenamedMain", path=self.tokens_path)
        tokens.set_active_token_id(listed[5]["id"], path=self.tokens_path)
        self.assertEqual(tokens.get_active_token_id(path=self.tokens_path), listed[5]["id"])

        tokens.remove_token(listed[5]["id"], path=self.tokens_path)
        self.assertEqual(len(tokens.list_tokens(path=self.tokens_path)), 11)

        # Concurrent writes must not corrupt JSON
        def _worker(idx):
            tokens.add_token(f"Conc_{idx}", f"mdot_conc_{idx:03d}_xyz123", verify=False, path=self.tokens_path)

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_worker, range(10)))
        self.assertEqual(len(tokens.list_tokens(path=self.tokens_path)), 21)

    def test_verify_token_distinguishes_200_401_and_403_cf(self):
        secret = "mdot_verify_test_123456"
        t = tokens.add_token("Main", secret, verify=False, path=self.tokens_path)

        # 200 OK
        with patch("mangadot_app.auth.validate_token", return_value=("alice", 77, "ok", 200)):
            res = tokens.verify_token(t["id"], path=self.tokens_path)
        self.assertEqual(res["status"], "valid")
        self.assertEqual(res["username"], "alice")
        self.assertEqual(res["user_id"], 77)

        # 401 revoked
        with patch("mangadot_app.auth.validate_token", return_value=(None, None, "HTTP 401 (token invalid or revoked)", 401)):
            res = tokens.verify_token(t["id"], path=self.tokens_path)
        self.assertEqual(res["status"], "invalid")

        # 403 CF challenge
        with patch("mangadot_app.auth.validate_token", return_value=(None, None, "Cloudflare served a managed/JS challenge", 403)):
            res = tokens.verify_token(t["id"], path=self.tokens_path)
        self.assertEqual(res["status"], "cf_challenge")

    def test_validate_token_uses_gecko_ua_and_no_cookies(self):
        captured = {}

        class _FakeSession:
            def __init__(self):
                self.proxies = {}
                self.verify = True
                self.headers = {}

            def get(self, url, headers=None, cookies=None, timeout=None):
                captured["url"] = url
                captured["headers"] = dict(headers or {})
                captured["cookies"] = cookies
                return _FakeResp(200, {"profile": {"username": "zenuser", "id": 99}})

            def close(self):
                pass

        with patch("mangadot_app.net.create_base_session", return_value=_FakeSession()), \
             patch("mangadot_app.net.get_dynamic_user_agent", return_value="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) Gecko/20100101 Firefox/152.0"):
            uname, uid, reason, code = auth.validate_token("mdot_token_abc_9999")

        self.assertEqual((uname, uid, reason, code), ("zenuser", 99, "ok", 200))
        self.assertEqual(captured["url"], "https://mangadot.net/api/profile")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer mdot_token_abc_9999")
        self.assertIn("Gecko/", captured["headers"]["User-Agent"])
        self.assertEqual(captured["cookies"], {})

    def test_credential_isolation_between_bearer_and_cookie_modes(self):
        t = tokens.add_token("Iso", "mdot_isolation_secret_9876", verify=False, path=self.tokens_path)
        sess = net.create_base_session()
        sess.cookies.set("__Secure-mangadot_session", "old_cookie", domain=".mangadot.net")

        # Switching to Bearer clears cookies and sets Authorization + Gecko UA
        tokens.apply_token_to_session(sess, token_id=t["id"], path=self.tokens_path)
        self.assertEqual(len(sess.cookies), 0)
        self.assertEqual(sess.headers.get("Authorization"), "Bearer mdot_isolation_secret_9876")
        self.assertIn("Gecko/", sess.headers.get("User-Agent", ""))

        # Switching to cookie mode clears Authorization
        with patch.dict(auth._COOKIE_GETTERS, {"firefox": lambda domains=None: [{"name": "s", "value": "v", "domain": ".mangadot.net"}]}), \
             patch("mangadot_app.auth.validate_session", return_value=("cookie_user", 5, "ok")):
            res = auth.try_browser(sess, "firefox")
        self.assertEqual(res["status"], "success")
        self.assertNotIn("Authorization", sess.headers)

    def test_net_create_base_session_and_fetch_uploads_page_errors(self):
        with patch("mangadot_app.net.get_dynamic_user_agent", return_value="Mozilla/5.0 Gecko/20100101 Firefox/152.0"):
            sess = net.create_base_session()
        self.assertIn("Gecko/", sess.headers.get("User-Agent", ""))
        self.assertIn("application/json", sess.headers.get("Accept", ""))

        mock_sess = MagicMock()
        mock_sess.get.return_value = _FakeResp(401, {"detail": "bad token"})
        with self.assertRaises(uploader.SessionExpiredError) as ctx401:
            net.fetch_uploads_page(mock_sess)
        self.assertEqual(ctx401.exception.status_code, 401)
        self.assertFalse(ctx401.exception.is_cf_challenge)

        mock_sess.get.return_value = _FakeResp(403, headers={"Cf-Mitigated": "challenge"}, text="<html>Just a moment</html>")
        with self.assertRaises(uploader.SessionExpiredError) as ctx403:
            net.fetch_uploads_page(mock_sess)
        self.assertEqual(ctx403.exception.status_code, 403)
        self.assertTrue(ctx403.exception.is_cf_challenge)

    def test_clean_token_strips_quotes_whitespace_and_bearer(self):
        cli_mod = _load_cli_mod()
        fns = (util.clean_token, tokens.clean_token) + ((cli_mod.clean_token,) if cli_mod is not None else ())
        for fn in fns:
            self.assertEqual(fn("  mdot_abc123  "), "mdot_abc123")
            self.assertEqual(fn('"Bearer mdot_abc123"'), "mdot_abc123")
            self.assertEqual(fn("bearer 'mdot_abc123'\n"), "mdot_abc123")
            self.assertEqual(fn(""), "")

        entry = tokens.add_token("Quoted", '  "Bearer mdot_cleaned_999"  ', verify=False, path=self.tokens_path)
        stored = tokens.get_token(entry["id"], path=self.tokens_path)
        self.assertEqual(stored["token"], "mdot_cleaned_999")

    def test_uploader_distinguishes_401_vs_403_cf_on_session_expired(self):
        sess = requests.Session()
        events = []

        def fake_post(*args, **kwargs):
            return _FakeResp(403, headers={"Cf-Mitigated": "challenge"}, text="<html>Cloudflare</html>")

        sess.post = fake_post
        sess.get = fake_post  # the login check is challenged too, so this is not a passing refusal
        with patch.object(net, "AUTH_RETRY_DELAYS", (0.0, 0.0)):
            failed, expired, _ = uploader.process_uploads(
                [{"filename": "ch1.cbz", "filepath": "/tmp/ch1.cbz", "norm_filepath": "/tmp/ch1.cbz", "number": 1, "title": "Ch 1", "size": 100}],
                sess, 1, [], "chapter", "en", None, 1,
                on_batch_event=lambda ev, **kw: events.append((ev, kw)),
            )
        self.assertTrue(expired)
        self.assertEqual(events[0][0], "session_expired")
        self.assertEqual(events[0][1]["status_code"], 403)
        self.assertTrue(events[0][1]["is_cf_challenge"])

    def test_403_problem_json_does_not_mark_session_expired_and_csrf_retries_origin(self):
        cli_mod = _load_cli_mod()

        # Non-auth 403 application/problem+json raises ApiProblemError, NOT SessionExpiredError
        prob_resp = _FakeResp(
            403,
            body={"code": "group_forbidden", "detail": "Not a group member"},
            headers={"Content-Type": "application/problem+json"},
            text='{"code": "group_forbidden"}',
        )
        with self.assertRaises(net.ApiProblemError) as ctx_gui:
            net.raise_for_auth_or_problem(prob_resp)
        self.assertEqual(ctx_gui.exception.code, "group_forbidden")

        if cli_mod is not None:
            with self.assertRaises(cli_mod.ApiProblemError) as ctx_cli:
                cli_mod._raise_for_auth_response(prob_resp)
            self.assertEqual(ctx_cli.exception.code, "group_forbidden")

        # auth_required on 403 still raises non-CF SessionExpiredError
        auth_req_resp = _FakeResp(
            403,
            body={"code": "auth_required", "detail": "Missing token"},
            headers={"Content-Type": "application/problem+json"},
        )
        with self.assertRaises(net.SessionExpiredError) as ctx_auth:
            net.raise_for_auth_or_problem(auth_req_resp)
        self.assertFalse(ctx_auth.exception.is_cf_challenge)

        # csrf_origin_missing flips Origin (mangadot.net -> localhost) and retries _init_batch once
        sess = requests.Session()
        sess.headers["Origin"] = net.BASE_URL
        calls = []

        def fake_init_post(url, json=None, timeout=None):
            calls.append(sess.headers.get("Origin"))
            if len(calls) == 1:
                return _FakeResp(403, body={"code": "csrf_origin_missing", "detail": "Bad origin"})
            return _FakeResp(200, body={"batch_id": "batch_99"})

        sess.post = fake_init_post
        batch_id, err = uploader._init_batch(sess, {"type": "chapter"}, None)
        self.assertEqual(batch_id, "batch_99")
        self.assertIsNone(err)
        self.assertEqual(calls, ["https://mangadot.net", "https://localhost"])

    def test_settings_token_rows_ui_consistency(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QPushButton
        from mangadot_app.gui import theme
        from mangadot_app.gui.settings_dialog import StartupSettingsDialog
        from mangadot_app.gui.widgets import StatusPill

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        app.setStyleSheet(theme.stylesheet())

        t1 = tokens.add_token(
            "Primary", "mdot_active_1234567890",
            verify=False, make_active=True, path=self.tokens_path,
        )
        t2 = tokens.add_token(
            "Backup", "mdot_backup_0987654321",
            verify=False, path=self.tokens_path,
        )
        store = tokens.load_tokens(path=self.tokens_path)
        store["tokens"][t1["id"]].update({"status": "valid", "username": "elsu"})
        tokens.save_tokens(store, path=self.tokens_path)

        real_list = tokens.list_tokens(path=self.tokens_path)
        active_entry = next(x for x in real_list if x["id"] == t1["id"])
        with patch("mangadot_app.tokens.list_tokens", return_value=real_list), \
             patch("mangadot_app.tokens.get_active_token", return_value=active_entry), \
             patch("mangadot_app.tokens.get_active_token_id", return_value=t1["id"]), \
             patch("mangadot_app.config.get_skip_profile_screen", return_value=False):
            dlg = StartupSettingsDialog()
            self.addCleanup(dlg.close)

            self.assertEqual(dlg.token_list.count(), 2)
            # Row 0 (active): no "[Active]" suffix clutter, no disabled "Active" button,
            # has StatusPill("Active"), Verify(default/secondary), Rename(default/secondary), Delete(danger)
            item0 = dlg.token_list.item(0)
            self.assertGreaterEqual(item0.sizeHint().height(), 60)
            row0 = dlg.token_list.itemWidget(item0)
            self.assertEqual(row0.objectName(), "tokenRow")
            self.assertNotEqual(row0.property("glass"), "true")

            pills0 = [p.text() for p in row0.findChildren(StatusPill)]
            self.assertEqual(pills0, ["Active", "valid"])

            btns0 = [(b.text(), b.property("variant"), b.isEnabled()) for b in row0.findChildren(QPushButton)]
            self.assertEqual(
                btns0,
                [("Verify", None, True), ("Rename", None, True), ("Delete", "danger", True)],
            )

            # Row 1 (inactive): shows "Use" primary button cleanly
            item1 = dlg.token_list.item(1)
            row1 = dlg.token_list.itemWidget(item1)
            pills1 = [p.text() for p in row1.findChildren(StatusPill)]
            self.assertEqual(pills1, ["unverified"])

            btns1 = [(b.text(), b.property("variant"), b.isEnabled()) for b in row1.findChildren(QPushButton)]
            self.assertEqual(
                btns1,
                [
                    ("Use", "primary", True),
                    ("Verify", None, True),
                    ("Rename", None, True),
                    ("Delete", "danger", True),
                ],
            )
            # Every token row button must share the compact uniform 28px height
            for btn in row0.findChildren(QPushButton) + row1.findChildren(QPushButton):
                self.assertEqual(btn.minimumHeight(), 28)
                self.assertEqual(btn.maximumHeight(), 28)


if __name__ == "__main__":
    unittest.main()
