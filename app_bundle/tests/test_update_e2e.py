"""A real update from start to finish, on Windows.

A copy of this program, marked as version 0.9.0, is started through its own
"Start MangaDot GUI.bat". It finds 9.9.9 on a local web server, its "Update and
restart" button is clicked, and the rest is the real thing: download, signature,
helper process, swap and restart. Only three things are changed in the copies:
the version, the address with the test key, and a few lines that click and
report.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from mangadot_app import update_helper
from tests.update_fixtures import ReleaseServer, Signer

ROOT = Path(__file__).resolve().parents[2]
HOOK = "    QTimer.singleShot(0, _once_running)\n"

# Runs inside the old app: check, click, and after a rollback report and quit.
OLD_DRIVER = '''
    def _drive():
        from PySide6.QtWidgets import QMessageBox
        report = Path(__file__).resolve().parents[1] / "report-old.txt"
        box = app.activeModalWidget()
        if isinstance(box, QMessageBox):
            report.write_text(box.text(), encoding="utf-8")
            app.quit()
        elif updater.state == "available" and not updater.message:
            settings.update_banner.update_button.click()
        elif updater.message:
            report.write_text("PROBLEM " + updater.message, encoding="utf-8")
            app.quit()
        elif updater.state == "idle" and not updater.checking and not getattr(app, "_asked", False):
            app._asked = True
            settings.check_updates_button.click()
    driver = QTimer(app)
    driver.timeout.connect(_drive)
    driver.start(150)
'''
NEW_DRIVER = '''
    def _drive():
        from mangadot_app.gui.update_ui import WhatsNewDialog
        dialog = app.activeModalWidget()
        if isinstance(dialog, WhatsNewDialog):
            (Path(__file__).resolve().parents[1] / "report-new.txt").write_text(
                dialog.view.toPlainText() + "|" + repr(sys.argv[1:]), encoding="utf-8")
            app.quit()
    driver = QTimer(app)
    driver.timeout.connect(_drive)
    driver.start(150)
'''


def _release_tool():
    spec = importlib.util.spec_from_file_location("mangadot_release_tool_e2e", ROOT / "tools" / "release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(sys.platform == "win32" and (ROOT / ".git").exists(), "needs Windows and the git checkout")
class EndToEndUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.signer = Signer()
        self.server = ReleaseServer()
        self.addCleanup(self.server.close)
        self.release = _release_tool()
        self.names = self.release.program_files()
        self.root = self.tmp / "Mangadot (old) & co"
        self.data = self.tmp / "appdata"

    def make_tree(self, root, number, driver):
        for name in self.names:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / name).read_bytes())
        path = root / "app_bundle/mangadot_app/version.py"
        text = re.sub(r'__version__ = ".*"', f'__version__ = "{number}"', path.read_text(encoding="utf-8"))
        text = text.replace('REPO_URL + "/releases"', repr(self.server.url))
        text = re.sub(r"(?m)^UPDATE_PUBLIC_KEYS = .*$", f"UPDATE_PUBLIC_KEYS = ({self.signer.public!r},)", text)
        path.write_text(text, encoding="utf-8")
        path = root / "app_bundle/main.py"
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count(HOOK), 1)
        path.write_text(text.replace(HOOK, HOOK + driver), encoding="utf-8")
        path = root / "CHANGELOG.md"
        path.write_text(f"# Changelog\n\n## [{number}] - 2030-01-01\n\n- Notes of {number}\n", encoding="utf-8")

    def publish(self, edit=lambda tree: None):
        tree = self.tmp / "new"
        self.make_tree(tree, "9.9.9", NEW_DRIVER)
        (tree / "app_bundle/mangadot_app/added.py").write_text("ADDED = 1\n")
        (tree / "Start MangaDot GUI.bat").write_text("rem new launcher\n" * 500)
        edit(tree)
        names = [p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file()]
        zip_path = self.tmp / "update.zip"
        self.release.write_zip(zip_path, "9.9.9", names, tree)
        self.server.publish(self.signer, "9.9.9", zip_path.read_bytes())

    def run_old_app(self):
        self.make_tree(self.root, "0.9.0", OLD_DRIVER)
        gone = "app_bundle/mangadot_app/gone.py"
        (self.root / gone).write_text("OLD = 1\n")
        (self.root / "app_bundle/program_files.json").write_text(json.dumps({"files": [*self.names, gone]}))
        self.user_files = {"chapters/ch1.cbz": b"chapter", ".venv/mine.txt": b"venv", "runtime/mine.txt": b"runtime",
                           "app_bundle/my_script.py": b"# mine", "cookies.txt": b"cookies"}
        for name, content in self.user_files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "LOCALAPPDATA": str(self.data),
               "APPDATA": str(self.data), "PYTHONDONTWRITEBYTECODE": ""}
        self.before = self.program_snapshot()
        # The same command line Explorer uses for a double-clicked .bat.
        done = subprocess.run(f'cmd.exe /d /s /c ""{self.root / "Start MangaDot GUI.bat"}" --from-launcher"',
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def program_snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and not {".update", "__pycache__"} & set(p.parts) and not p.name.startswith("report-")}

    def wait_for(self, name):
        path = self.root / name
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            if path.exists() and path.read_text(encoding="utf-8"):
                break
            time.sleep(0.2)
        else:
            log = self.root / ".update/helper.log"
            start = self.root / ".update/start.log"
            self.fail("\n".join(p.read_text("utf-8", "replace") for p in (log, start, *self.root.glob("report-*"))
                                if p.exists()) or f"no {name}")
        # Wait until the app and the helper are gone, so the folder can be deleted.
        while time.monotonic() < deadline and (update_helper.helper_running(self.root)
                                               or update_helper.other_instances(self.root)):
            time.sleep(0.2)
        return path.read_text(encoding="utf-8")

    def assert_user_files_kept(self):
        for name, content in self.user_files.items():
            self.assertEqual((self.root / name).read_bytes(), content, name)

    def test_update(self):
        self.publish()
        self.run_old_app()
        report = self.wait_for("report-new.txt")
        self.assertIn("Notes of 9.9.9", report)
        self.assertIn("--from-launcher", report)
        now = self.program_snapshot()
        self.assertIn(b'"9.9.9"', now["app_bundle/mangadot_app/version.py"])
        self.assertIn(b"new launcher", now["Start MangaDot GUI.bat"])
        self.assertIn("app_bundle/mangadot_app/added.py", now)
        self.assertNotIn("app_bundle/mangadot_app/gone.py", now)
        self.assert_user_files_kept()
        self.assertFalse((self.root / ".update/journal.json").exists())
        self.assertTrue((self.data / "MangaDotUploader/cache/uploader_state.db").exists())

    def test_new_version_that_does_not_start_is_undone(self):
        self.publish(lambda tree: (tree / "app_bundle/mangadot_app/config.py").write_text("raise RuntimeError('broken')\n"))
        self.run_old_app()
        report = self.wait_for("report-old.txt")
        self.assertIn("9.9.9 did not start", report)
        self.assertIn("still have version 0.9.0", report)
        self.assertEqual(self.program_snapshot(), self.before)


if __name__ == "__main__":
    unittest.main()
