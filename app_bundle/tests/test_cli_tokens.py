"""Offline tests for mangadot.py CLI Upload Token migration (Phase 5)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

APP_BUNDLE = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_BUNDLE.parent
sys.path.insert(0, str(APP_BUNDLE))
sys.path.insert(1, str(REPO_ROOT))

try:
    import mangadot as cli_mod
except ImportError:
    cli_mod = None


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


@unittest.skipIf(cli_mod is None, "standalone CLI mangadot.py not present")
class CliUploadTokenTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tokens_path = Path(self._tmp.name) / "upload_tokens.json"
        p = patch.object(cli_mod, "TOKENS_PATH", self.tokens_path)
        p.start()
        self.addCleanup(p.stop)

    def test_cli_mask_token_and_store_roundtrip(self):
        secret = "mdot_clitest_token_5678"
        self.assertEqual(cli_mod.mask_token(secret), "mdot_clit...5678")
        entry = cli_mod.add_token("CLI", secret, verify=False, make_active=True)
        self.assertNotIn("token", entry)
        self.assertEqual(entry["masked"], "mdot_clit...5678")

        sess = requests.Session()
        sess.cookies.set("__Secure-mangadot_session", "old", domain=".mangadot.net")
        with patch.object(cli_mod, "get_dynamic_user_agent", return_value="Mozilla/5.0 Gecko/20100101 Firefox/152.0"):
            cli_mod.apply_token_to_session(sess)
        self.assertEqual(len(sess.cookies), 0)
        self.assertEqual(sess.headers.get("Authorization"), f"Bearer {secret}")
        self.assertIn("Gecko/", sess.headers.get("User-Agent", ""))

        cli_mod.clear_bearer_from_session(sess)
        self.assertNotIn("Authorization", sess.headers)

    def test_cli_validate_token_200_401_403_cf(self):
        fake_sess = MagicMock()
        fake_sess.proxies = {}
        fake_sess.verify = True
        fake_sess.get.side_effect = [
            _FakeResp(200, {"profile": {"username": "cliuser", "id": 42}}),
            _FakeResp(401, {"detail": "invalid"}),
            _FakeResp(403, headers={"Cf-Mitigated": "challenge"}, text="<html>Cloudflare</html>"),
        ]
        with patch.object(cli_mod, "get_dynamic_user_agent", return_value="Mozilla/5.0 Gecko/20100101 Firefox/152.0"):
            self.assertEqual(cli_mod.validate_token("mdot_1", session=fake_sess)[:3], ("cliuser", 42, "ok"))
            uname, uid, reason, code = cli_mod.validate_token("mdot_2", session=fake_sess)
            self.assertIsNone(uname)
            self.assertEqual(code, 401)
            self.assertIn("401", reason)
            uname, uid, reason, code = cli_mod.validate_token("mdot_3", session=fake_sess)
            self.assertIsNone(uname)
            self.assertEqual(code, 403)
            self.assertIn("Cloudflare", reason)

    def test_cli_authenticate_session_verifies_token_first_never_auto_scans(self):
        secret = "mdot_authtest_secret_9012"
        cli_mod.add_token("MainCLI", secret, verify=False, make_active=True)
        sess = requests.Session()

        with patch.object(cli_mod, "_scan_browsers_for_cookies") as mock_scan, \
             patch.object(cli_mod, "validate_token", return_value=("alice", 10, "ok", 200)), \
             patch.object(cli_mod, "get_dynamic_user_agent", return_value="Mozilla/5.0 Gecko/20100101 Firefox/152.0"):
            label, uid = cli_mod.authenticate_session(sess)

        mock_scan.assert_not_called()
        self.assertEqual(uid, 10)
        self.assertIn("Token: MainCLI", label)
        self.assertNotIn(secret, label)
        self.assertIn("mdot_auth...9012", label)
        self.assertEqual(sess.headers.get("Authorization"), f"Bearer {secret}")

    def test_cli_authenticate_session_no_token_prompts_without_silent_browser_scan(self):
        sess = requests.Session()
        with patch.object(cli_mod, "_scan_browsers_for_cookies") as mock_scan, \
             patch.object(cli_mod, "ask_select", return_value="__quit__"), \
             self.assertRaises(SystemExit):
            cli_mod.authenticate_session(sess)
        mock_scan.assert_not_called()

    def test_cli_session_expired_distinguishes_401_and_403_cf(self):
        sess = MagicMock()
        sess.get.return_value = _FakeResp(403, headers={"Cf-Mitigated": "challenge"}, text="<html>Just a moment</html>")
        with self.assertRaises(cli_mod.SessionExpiredError) as ctx:
            cli_mod.fetch_uploads_page(sess)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertTrue(ctx.exception.is_cf_challenge)

        sess.post.return_value = _FakeResp(401, {"detail": "bad"})
        with self.assertRaises(cli_mod.SessionExpiredError) as ctx401:
            cli_mod._init_batch(sess, {"manga_id": 1}, MagicMock(is_set=lambda: False))
        self.assertEqual(ctx401.exception.status_code, 401)
        self.assertFalse(ctx401.exception.is_cf_challenge)


if __name__ == "__main__":
    unittest.main()
