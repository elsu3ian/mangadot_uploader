"""tools/release.py, the shared version number, and the CLI's update notice."""
import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import mangadot as cli
from mangadot_app import updates, version
from tests.update_fixtures import ReleaseServer, Signer, make_manifest

_spec = importlib.util.spec_from_file_location("mangadot_release_tool", ROOT / "tools" / "release.py")
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)


class SharedVersionTest(unittest.TestCase):
    def test_cli_and_gui_have_the_same_version(self):
        self.assertEqual(cli.__version__, version.__version__)
        self.assertEqual(release.cli_version(), version.__version__)
        self.assertIn(f"MANGADOT UPLOADER v{version.__version__}:", cli.__doc__)
        self.assertEqual(cli.APP_RELEASES_URL, version.RELEASES_URL)

    def test_changelog_has_this_version(self):
        self.assertIn(version.__version__, dict(updates.changelog_sections(
            (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))))


class ReleaseToolTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.signer = Signer()
        for name, value in (("__version__", "3.1.0"), ("UPDATE_PUBLIC_KEYS", (self.signer.public,))):
            p = patch.object(version, name, value)
            p.start()
            self.addCleanup(p.stop)

    def make_repo(self):
        files = {
            "mangadot.py": '"""\nMANGADOT UPLOADER v3.1.0: X\n"""\n__version__ = "3.1.0"\n',
            "CHANGELOG.md": "# Changelog\n\n## [Unreleased]\n\n- Later\n\n## [3.1.0] - 2030-01-02\n\n- New thing\n",
            "requirements.txt": "requests\n", "app_bundle/requirements.txt": "requests\n",
            "app_bundle/main.py": "pass\n", "app_bundle/mangadot_app/version.py": "x = 1\n",
            "Start MangaDot GUI.bat": "@echo off\n", "app_bundle/tests/test_x.py": "", "docs/a.md": "",
            "tools/t.py": "", "chapters/.gitkeep": "", ".gitignore": "junk.txt\n", "junk.txt": "ignored",
        }
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.commit("first")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=self.repo, check=True, capture_output=True)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def test_check(self):
        self.make_repo()
        number, notes = release.check("v3.1.0", self.repo)
        self.assertEqual((number, "New thing" in notes, "Later" in notes), ("3.1.0", True, False))
        with self.assertRaisesRegex(release.ReleaseError, "the tag is v3.2.0"):
            release.check("v3.2.0", self.repo)
        (self.repo / "mangadot.py").write_text('"""MANGADOT UPLOADER v3.0.0: X"""\n__version__ = "3.0.0"\n')
        (self.repo / "CHANGELOG.md").write_text("# Changelog\n")
        with patch.object(version, "UPDATE_PUBLIC_KEYS", ()), self.assertRaises(release.ReleaseError) as caught:
            release.check("v3.1.0", self.repo)
        for problem in ("mangadot.py says 3.0.0", "banner", "CHANGELOG.md has no notes", "no public key"):
            self.assertIn(problem, str(caught.exception))

    def test_build_sign_and_unpack(self):
        self.make_repo()
        self.git("tag", "v3.0.0")
        self.git("tag", "v.1.2.0")
        out = self.tmp / "dist"
        zip_path = release.build("v3.1.0", out, root=self.repo)
        first = zip_path.read_bytes()
        release.build("v3.1.0", out, root=self.repo)
        self.assertEqual(zip_path.read_bytes(), first, "the same commit must give the same zip")
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
        self.assertEqual(names, {
            "mangadot.py", "CHANGELOG.md", "requirements.txt", "app_bundle/requirements.txt", "app_bundle/main.py",
            "app_bundle/mangadot_app/version.py", "Start MangaDot GUI.bat", updates.PROGRAM_FILES_LIST})
        self.assertEqual(set(updates.unpack(zip_path, self.tmp / "staging")), names)
        self.assertEqual((out / "notes.md").read_text(encoding="utf-8"), "- New thing\n")

        key_file = self.tmp / "key.pem"
        public = release.keygen(key_file)
        info = updates.parse_manifest(release.sign(out, key_file, (public,)).read_bytes(), (public,))
        self.assertEqual((info.version, info.date, info.file_name, info.requirements_changed),
                         ("3.1.0", "2030-01-02", "MangaDot-Uploader-3.1.0.zip", False))
        with self.assertRaisesRegex(release.ReleaseError, "would refuse"):
            release.sign(out, key_file)                         # not the key in version.py
        with patch.dict(release.os.environ, {release.KEY_ENV: key_file.read_text()}):
            release.sign(out, None, (public,))
        zip_path.write_bytes(first + b"x")
        with self.assertRaisesRegex(release.ReleaseError, "not the file that was signed"):
            release.verify(out, (public,))

    def test_requirements_changed(self):
        self.make_repo()
        self.git("tag", "v3.0.0")
        self.assertFalse(release.requirements_changed("v3.0.0", self.repo))
        (self.repo / "requirements.txt").write_text("requests\nrich\n")
        with self.assertRaisesRegex(release.ReleaseError, "uncommitted"):
            release.build("v3.1.0", self.tmp / "dist", root=self.repo)
        self.commit("second")
        self.assertTrue(release.requirements_changed(release.previous_tag(self.repo), self.repo))

    def test_keygen_never_prints_overwrites_or_saves_inside_the_project(self):
        with self.assertRaisesRegex(release.ReleaseError, "outside this folder"):
            release.keygen(ROOT / "key.pem")
        self.assertFalse((ROOT / "key.pem").exists())
        out = io.StringIO()
        target = self.tmp / "key.pem"
        with contextlib.redirect_stdout(out):
            self.assertEqual(release.main(["keygen", "--out", str(target)]), 0)
        secret = target.read_text().splitlines()[1]
        self.assertNotIn(secret, out.getvalue())
        self.assertRegex(out.getvalue(), r'UPDATE_PUBLIC_KEYS = \("[A-Za-z0-9+/]{43}=",\)')
        with self.assertRaisesRegex(release.ReleaseError, "never overwritten"):
            release.keygen(target)

    def test_a_bad_key_is_not_echoed(self):
        (self.tmp / "latest.unsigned.json").write_text("{}")
        with patch.dict(release.os.environ, {release.KEY_ENV: "hunter2"}), \
                self.assertRaises(release.ReleaseError) as caught:
            release.sign(self.tmp)
        self.assertNotIn("hunter2", str(caught.exception))


@unittest.skipUnless((ROOT / ".git").exists(), "needs the git checkout")
class ThisRepositoryTest(unittest.TestCase):
    def test_every_program_file_passes_the_updaters_rules(self):
        names = release.program_files()
        for needed in ("app_bundle/main.py", "app_bundle/mangadot_app/update_helper.py",
                       "Start MangaDot GUI.bat", "Run MangaDot Uploader.bat", "Setup_Runtime.bat", "CHANGELOG.md"):
            self.assertIn(needed, names)
        self.assertFalse([n for n in names if "tests/" in n or n.startswith(("tools/", "docs/", "chapters/"))])

    def test_no_private_key_is_tracked(self):
        done = subprocess.run(["git", "grep", "-lE", "BEGIN ([A-Z]+ )?PRIVATE KEY"], cwd=ROOT, capture_output=True)
        self.assertEqual(done.stdout, b"")


class CliNoticeTest(unittest.TestCase):
    def setUp(self):
        self.config = {}
        self.server = ReleaseServer()
        self.addCleanup(self.server.close)
        for name, value in (("APP_RELEASES_URL", self.server.url), ("load_config", lambda: dict(self.config)),
                            ("save_config", self.config.update), ("_app_update_checks_enabled", lambda: True)):
            p = patch.object(cli, name, value)
            p.start()
            self.addCleanup(p.stop)

    def notice(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli._notify_new_version(*args)
        return out.getvalue()

    def test_one_line_and_a_check_at_every_start(self):
        self.server.publish(Signer(), "99.1.0", b"zip")
        text = self.notice()
        self.assertEqual(text.count("\n"), 1)
        self.assertIn("MangaDot Uploader 99.1.0 is available", text)
        self.assertEqual(self.notice(), text)
        self.assertEqual(len(self.server.requests), 2)
        self.server.publish(Signer(), "99.2.0", b"zip")
        self.assertIn("99.2.0", self.notice())                          # the next start already sees it
        self.server.files.clear()
        self.assertIn("99.2.0", self.notice())
        self.assertNotIn("Authorization", self.server.requests[0][1])

    def test_silent_when_current_offline_damaged_or_switched_off(self):
        self.assertEqual(self.notice(), "")                             # 404
        for manifest in (make_manifest(version.__version__), make_manifest("1.0.0"),
                         make_manifest("99.0.0\x1b[31m"), {"x": 1}):
            self.config.clear()
            self.server.files["/releases/latest/download/latest.json"] = Signer().envelope(manifest).encode()
            self.assertEqual(self.notice(), "")
        self.server.publish(Signer(), "99.1.0", b"zip")
        self.config.clear()
        with patch.object(cli, "_app_update_checks_enabled", lambda: False):
            self.assertEqual(self.notice(), "")
        self.server.close()
        self.assertEqual(self.notice(), "")

    def test_uses_the_proxy(self):
        proxy = ReleaseServer()
        self.addCleanup(proxy.close)
        proxy.files[f"{self.server.url}/latest/download/latest.json"] = \
            Signer().envelope(make_manifest("99.1.0")).encode()
        self.assertIn("99.1.0", self.notice(proxy.url.removesuffix("/releases")))
        self.assertEqual(self.server.requests, [])


class CliSwitchTest(unittest.TestCase):
    def test_follows_the_gui_setting(self):
        from mangadot_app import config as config_mod
        with tempfile.TemporaryDirectory() as tmp, patch.object(config_mod, "CACHE_DIR", Path(tmp)), \
                patch.object(cli, "TOKENS_PATH", Path(tmp) / "uploader_state.db"):
            self.assertTrue(cli._app_update_checks_enabled())
            updates.set_checks_enabled(False)
            self.assertFalse(cli._app_update_checks_enabled())
            updates.set_checks_enabled(True)
            self.assertTrue(cli._app_update_checks_enabled())


if __name__ == "__main__":
    unittest.main()
