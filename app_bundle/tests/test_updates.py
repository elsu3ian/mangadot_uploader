"""Finding, verifying, downloading and unpacking updates."""
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from mangadot_app import config as config_mod
from mangadot_app import ed25519, updates, version
from tests.update_fixtures import ReleaseServer, Signer, make_manifest, make_zip, program, write_tree


class TempConfigTest(unittest.TestCase):
    """Gives each test its own empty settings and install folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.patch(config_mod, "CACHE_DIR", self.tmp / "settings")
        self.signer = Signer()
        self.patch(version, "UPDATE_PUBLIC_KEYS", (self.signer.public,))
        self.patch(version, "__version__", "3.0.0")

    def patch(self, target, name, value):
        p = patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)


class VersionTest(unittest.TestCase):
    def test_compares_numbers_not_text(self):
        self.assertTrue(updates.is_newer("3.0.10", "3.0.9"))
        self.assertTrue(updates.is_newer("10.0.0", "9.9.9"))
        self.assertFalse(updates.is_newer("3.0.0", "3.0.0"))
        self.assertFalse(updates.is_newer("2.9.9", "3.0.0"))

    def test_rejects_anything_else(self):
        for bad in ("", "3", "3.0", "v3.0.0", "3.0.0-beta", "3.0.0.1", "03.0.0", "3.0.0\n", "٣.0.0", None,
                    "3.0.999999"):
            with self.subTest(bad), self.assertRaises(ValueError):
                updates.parse_version(bad)


class Ed25519Test(unittest.TestCase):
    # RFC 8032, section 7.1, tests 1 to 3
    VECTORS = (
        ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
         "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
         "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
        ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
         "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
         "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
    )

    def test_rfc_vectors(self):
        for key, message, signature in self.VECTORS:
            key, message, signature = map(bytes.fromhex, (key, message, signature))
            self.assertTrue(ed25519.verify(key, message, signature))
            self.assertFalse(ed25519.verify(key, message + b"x", signature))
            for position in (0, 31, 32, 63):
                broken = bytearray(signature)
                broken[position] ^= 1
                self.assertFalse(ed25519.verify(key, message, bytes(broken)))

    def test_agrees_with_the_cryptography_package(self):
        for size in (0, 1, 100, 5000):
            key = Ed25519PrivateKey.generate()
            message = os.urandom(size)
            public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            self.assertTrue(ed25519.verify(public, message, key.sign(message)))
            other = Ed25519PrivateKey.generate()
            self.assertFalse(ed25519.verify(public, message, other.sign(message)))

    def test_rejects_malformed_input(self):
        key, _message, signature = (bytes.fromhex(v) for v in self.VECTORS[0])
        self.assertFalse(ed25519.verify(key[:31], b"", signature))
        self.assertFalse(ed25519.verify(key, b"", signature[:63]))
        self.assertFalse(ed25519.verify(b"\xff" * 32, b"", signature))
        # s + L is the same signature in another spelling; RFC 8032 requires refusing it
        s = int.from_bytes(signature[32:], "little") + ed25519._L
        self.assertFalse(ed25519.verify(key, b"", signature[:32] + s.to_bytes(32, "little")))
        # the neutral element as key and R with s = 0 would "verify" any message
        neutral = b"\x01" + bytes(31)
        self.assertFalse(ed25519.verify(neutral, b"anything", neutral + bytes(32)))


class ManifestTest(TempConfigTest):
    def test_good_signature(self):
        info = updates.parse_manifest(self.signer.envelope(make_manifest("3.1.0")))
        self.assertEqual((info.version, info.verified), ("3.1.0", True))
        self.assertEqual(
            info.download_url,
            "https://github.com/elsu3ian/mangadot_uploader/releases/download/v3.1.0/MangaDot-Uploader-3.1.0.zip")

    def test_bad_signature(self):
        stranger = Signer().envelope(make_manifest("9.9.9"))
        edited = json.loads(self.signer.envelope(make_manifest("3.1.0")))
        edited["signed"] = edited["signed"].replace("3.1.0", "9.9.9")
        missing = json.dumps({"signed": json.dumps(make_manifest("9.9.9"))})
        for raw in (stranger, json.dumps(edited), missing):
            with self.assertRaisesRegex(updates.UpdateError, "not signed"):
                updates.parse_manifest(raw)

    def test_second_key_is_accepted_during_a_key_change(self):
        new = Signer()
        raw = new.envelope(make_manifest("3.1.0"))
        self.assertTrue(updates.parse_manifest(raw, (self.signer.public, new.public)).verified)

    def test_without_a_key_only_the_version_is_used(self):
        info = updates.parse_manifest(Signer().envelope(make_manifest("3.1.0")), ())
        self.assertEqual((info.version, info.verified, info.notes, info.file_name), ("3.1.0", False, "", ""))
        with self.assertRaisesRegex(updates.UpdateError, "cannot be verified"):
            updates.download(info, self.tmp)

    def test_damaged_content(self):
        file = make_manifest("3.1.0")["file"]
        for raw in (b"", b"\xff\xfe", "[]", "{}", '{"signed": 5}', "[" * 100000,
                    self.signer.envelope("not json"),
                    self.signer.envelope(make_manifest("3.1")),
                    self.signer.envelope(make_manifest("3.1.0", file={**file, "name": "../x.zip"})),
                    self.signer.envelope(make_manifest("3.1.0", file={**file, "name": "x.exe"})),
                    self.signer.envelope(make_manifest("3.1.0", file={**file, "size": 10 ** 12})),
                    self.signer.envelope(make_manifest("3.1.0", file={**file, "size": True})),
                    self.signer.envelope(make_manifest("3.1.0", file={**file, "sha256": "abc"}))):
            with self.subTest(str(raw)[:60]), self.assertRaises(updates.UpdateError):
                updates.parse_manifest(raw)

    def test_future_format_asks_for_a_manual_download(self):
        with self.assertRaisesRegex(updates.UpdateError, "manual download"):
            updates.parse_manifest(self.signer.envelope(make_manifest("4.0.0", schema=2)))


class NetworkTest(TempConfigTest):
    def setUp(self):
        super().setUp()
        self.server = ReleaseServer()
        self.addCleanup(self.server.close)
        self.patch(version, "RELEASES_URL", self.server.url)

    def test_finds_a_newer_version(self):
        self.server.publish(self.signer, "3.1.0", b"zip")
        self.assertEqual(updates.check().version, "3.1.0")
        self.assertEqual(updates.cached_update().version, "3.1.0")

    def test_same_or_older_version_is_not_an_update(self):
        for number in ("3.0.0", "2.9.0"):
            self.server.publish(self.signer, number, b"zip")
            self.assertIsNone(updates.check())
            self.assertIsNone(updates.cached_update())

    def test_offline(self):
        self.server.close()
        with self.assertRaisesRegex(updates.UpdateError, "Could not reach GitHub"):
            updates.check()
        self.assertFalse(updates.check_is_due())

    def test_release_without_update_information(self):
        with self.assertRaisesRegex(updates.UpdateError, "no update information"):
            updates.check()

    def test_sends_no_login_and_keeps_no_cookie(self):
        netrc = self.tmp / "netrc"
        netrc.write_text("machine 127.0.0.1 login me password secret\n")
        self.server.files["/releases/latest/download/latest.json"] = f"{self.server.url}/moved"
        self.server.files["/releases/moved"] = self.signer.envelope(make_manifest("3.1.0")).encode()
        with patch.dict(os.environ, {"NETRC": str(netrc)}):
            updates.check()
            updates.check()
        self.assertEqual(len(self.server.requests), 4)
        for _path, headers in self.server.requests:
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("Cookie", headers)
            self.assertNotIn("mangadot.net", str(headers).lower())

    def test_app_proxy_wins_over_the_system_proxy(self):
        proxy = ReleaseServer()
        self.addCleanup(proxy.close)
        url = f"{self.server.url}/latest/download/latest.json"
        proxy.files[url] = self.signer.envelope(make_manifest("3.1.0")).encode()
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""}):
            info = updates.check(proxy_url=proxy.url.removesuffix("/releases"))
        self.assertEqual(info.version, "3.1.0")
        self.assertEqual(self.server.requests, [])

    def test_download(self):
        data = os.urandom(300_000)
        self.server.publish(self.signer, "3.1.0", data)
        seen = []
        path = updates.download(updates.check(), self.tmp / "dl", progress=lambda done, total: seen.append(done))
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(seen[-1], len(data))

    def test_download_with_wrong_content_is_deleted(self):
        data = b"a" * 1000
        for served in (b"b" * 1000, data[:-1], data + b"x"):
            manifest = self.server.publish(self.signer, "3.1.0", data)
            self.server.files[f"/releases/download/v3.1.0/{manifest['file']['name']}"] = served
            with self.subTest(len(served)), self.assertRaises(updates.UpdateError):
                updates.download(updates.check(), self.tmp / "dl")
            self.assertEqual(list((self.tmp / "dl").iterdir()), [])

    def test_cancelled_download(self):
        self.server.publish(self.signer, "3.1.0", b"a" * 1000)
        with self.assertRaises(updates.UpdateCancelled):
            updates.download(updates.check(), self.tmp / "dl", cancelled=lambda: True)
        self.assertEqual(list((self.tmp / "dl").iterdir()), [])


class InstallKindTest(TempConfigTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "install"
        write_tree(self.root, program("3.0.0"))

    def refuses_to_prepare(self):
        info = updates.parse_manifest(self.signer.envelope(make_manifest("3.1.0")))
        with self.assertRaisesRegex(updates.UpdateError, "cannot update itself"):
            updates.prepare(info, self.root)
        self.assertFalse((self.root / ".update").exists())

    def test_folder(self):
        self.assertEqual(updates.install_kind(self.root), "folder")

    def test_git_checkout(self):
        (self.root / ".git").mkdir()
        self.assertEqual(updates.install_kind(self.root), "git")
        self.refuses_to_prepare()

    def test_git_worktree(self):
        (self.root / ".git").write_text("gitdir: elsewhere")
        self.assertEqual(updates.install_kind(self.root), "git")
        self.refuses_to_prepare()

    def test_exe(self):
        with patch.object(sys, "frozen", True, create=True):
            self.assertEqual(updates.install_kind(self.root), "frozen")
            self.refuses_to_prepare()

    def test_unknown_layout(self):
        (self.root / "mangadot.py").unlink()
        self.assertEqual(updates.install_kind(self.root), "other")
        self.refuses_to_prepare()


class UnpackTest(TempConfigTest):
    def unpack(self, files):
        path = self.tmp / "update.zip"
        path.write_bytes(make_zip(files))
        return updates.unpack(path, self.tmp / "staging")

    def test_good_zip_gets_new_timestamps(self):
        before = time.time() - 5
        names = self.unpack(program("3.1.0"))
        self.assertIn("app_bundle/main.py", names)
        # zip timestamps are all equal, and Python would then reuse an old .pyc of the same size
        self.assertGreater((self.tmp / "staging/app_bundle/main.py").stat().st_mtime, before)

    def test_refuses_dangerous_names_before_writing_anything(self):
        for name in ("../evil.py", "app_bundle/../../evil.py", "/evil.py", "C:/evil.py", "C:evil.py",
                     "app_bundle\\..\\..\\evil.py", "//server/share/evil.py", "app_bundle/x.py:stream",
                     "app_bundle/nul.py", "app_bundle/x.py.", "app_bundle//x.py", "app_bundle/./x.py",
                     "runtime/python.exe", ".venv/Scripts/python.exe", "Chapters/x.cbz", "app_bundle/.venv/x.py",
                     "app_bundle/runtime/python.exe", "app_bundle/mangadot_app/cache/x.json", ".git/config",
                     ".update/helper.py", "setup.exe", "other/x.py"):
            with self.subTest(name), self.assertRaisesRegex(updates.UpdateError, "not valid"):
                self.unpack(program("3.1.0", {name: "evil"}))
            self.assertFalse((self.tmp / "staging").exists())
            self.assertFalse((self.tmp / "evil.py").exists())

    def test_refuses_links(self):
        link = zipfile.ZipInfo("app_bundle/link.py")
        link.external_attr = 0o120777 << 16
        with self.assertRaisesRegex(updates.UpdateError, "link"):
            self.unpack({**program("3.1.0"), link: "/etc/passwd"})

    def test_refuses_names_that_differ_only_in_case(self):
        with self.assertRaises(updates.UpdateError):
            self.unpack(program("3.1.0", {"app_bundle/MAIN.py": "x"}))

    def test_refuses_an_incomplete_program(self):
        files = program("3.1.0")
        del files["app_bundle/main.py"]
        with self.assertRaisesRegex(updates.UpdateError, "incomplete"):
            self.unpack(files)

    def test_refuses_something_that_is_not_a_zip(self):
        path = self.tmp / "update.zip"
        path.write_bytes(b"hello")
        with self.assertRaises(updates.UpdateError):
            updates.unpack(path, self.tmp / "staging")


class PreferencesTest(TempConfigTest):
    def test_at_most_one_check_a_day(self):
        now = time.time()
        self.assertTrue(updates.check_is_due())
        updates._update_prefs(update_last_check=now)
        self.assertFalse(updates.check_is_due(now + 23 * 3600))
        self.assertTrue(updates.check_is_due(now + 25 * 3600))
        self.assertTrue(updates.check_is_due(now - 60), "a clock that was set back must not block checks")

    def test_switched_off(self):
        updates.set_checks_enabled(False)
        self.assertFalse(updates.check_is_due())
        updates.set_checks_enabled(True)
        self.assertTrue(updates.check_is_due())

    def test_skip_and_later(self):
        info = updates.UpdateInfo("3.1.0")
        self.assertTrue(updates.wants_notice(info))
        updates.snooze()
        self.assertFalse(updates.wants_notice(info))
        self.assertTrue(updates.wants_notice(info, time.time() + 25 * 3600))
        updates._update_prefs(update_snoozed_until=None)
        updates.skip("3.1.0")
        self.assertFalse(updates.wants_notice(info))
        self.assertTrue(updates.wants_notice(updates.UpdateInfo("3.2.0")))

    def test_stored_update_is_verified_again(self):
        updates._update_prefs(update_cached_manifest=Signer().envelope(make_manifest("3.1.0")))
        self.assertIsNone(updates.cached_update())

    def test_startup_check_waits_until_it_is_known_that_no_proxy_is_used(self):
        self.assertFalse(updates.may_check_before_settings())
        updates.remember_proxy_use("http://proxy")
        self.assertFalse(updates.may_check_before_settings())
        updates.remember_proxy_use(None)
        self.assertTrue(updates.may_check_before_settings())
        self.assertNotIn("http://proxy", json.dumps(config_mod.load_config()))


class WhatsNewTest(TempConfigTest):
    CHANGELOG = ("# Changelog\n\n## [Unreleased]\n\n- Not yet\n\n## [3.2.0] - 2030-02-01\n\n- Two\n\n"
                 "## [3.1.0] - 2030-01-01\n\n- One\n\n## [3.0.0] - 2029-01-01\n\n- Zero\n")

    def setUp(self):
        super().setUp()
        path = self.tmp / "CHANGELOG.md"
        path.write_text(self.CHANGELOG, encoding="utf-8")
        self.patch(updates, "changelog_path", lambda: path)
        self.patch(version, "__version__", "3.2.0")

    def test_notes(self):
        self.assertEqual(updates.release_notes(), "## [3.2.0] - 2030-02-01\n\n- Two")
        since = updates.release_notes("3.0.0")
        self.assertIn("- Two", since)
        self.assertIn("- One", since)
        self.assertNotIn("- Zero", since)
        self.assertNotIn("Not yet", since)

    def test_shown_once_after_an_update(self):
        updates._update_prefs(whats_new_version="3.0.0")
        self.assertEqual(updates.claim_whats_new(), "3.0.0")
        self.assertIsNone(updates.claim_whats_new())

    def test_not_shown_on_a_new_install_or_after_going_back(self):
        self.assertIsNone(updates.claim_whats_new())
        updates._update_prefs(whats_new_version="9.0.0")
        self.assertIsNone(updates.claim_whats_new())

    def test_shown_after_a_manual_update_from_3_0_0(self):
        config_mod.set_theme("nord")
        self.assertEqual(updates.claim_whats_new(), "")


if __name__ == "__main__":
    unittest.main()
