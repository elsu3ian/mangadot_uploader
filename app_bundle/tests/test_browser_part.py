"""The sign-in browser is only downloaded when someone needs it. Nothing here uses the internet."""
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests
from PySide6.QtWidgets import QApplication, QDialog

from mangadot_app import browser_part
from mangadot_app.gui import browser_setup, web_login_dialog

APP = Path(__file__).resolve().parents[1]


def package(version, record="files"):
    found = MagicMock(version=version)
    found.read_text.return_value = record
    found.locate_file.return_value = APP
    return found


class PartTest(unittest.TestCase):
    def packages(self, **found):
        """What is installed: base (Qt itself), part (the browser) and pip."""
        names = {browser_part.BASE_PACKAGE: "base", browser_part.PACKAGE: "part", "pip": "pip"}
        patcher = patch.object(browser_part, "_installed", lambda name: found.get(names[name]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_a_whole_part_of_the_same_version_is_used(self):
        for base, part, expected in (("6.1", package("6.1"), True), ("6.1", None, False), ("6.2", package("6.1"), False),
                                     ("6.1", package("6.1", record=None), False)):
            with self.subTest(base=base, part=part), \
                    patch.object(browser_part, "_installed", {browser_part.BASE_PACKAGE: package(base),
                                                              browser_part.PACKAGE: part}.get):
                self.assertEqual(browser_part.is_complete(), expected)
        self.packages()
        self.assertTrue(browser_part.is_complete(), "Qt from somewhere else: the import decides")

    def test_an_incomplete_part_is_never_loaded(self):
        with patch.object(browser_part, "is_complete", return_value=False), \
                patch.dict(sys.modules):
            for name in [n for n in sys.modules if "WebEngine" in n]:
                del sys.modules[name]
            self.assertFalse(web_login_dialog.is_webengine_available())
            self.assertFalse([n for n in sys.modules if "WebEngine" in n])

    def run_install(self, output, code=0, **options):
        process = MagicMock(stdout=io.StringIO(output), returncode=code)
        process.__enter__.return_value = process
        process.poll.return_value = code
        seen = []
        with patch.object(browser_part.subprocess, "Popen", return_value=process) as popen, \
                patch.object(browser_part.shutil, "disk_usage", return_value=MagicMock(free=options.pop("free", 10 ** 12))):
            error = browser_part.install(lambda *numbers: seen.append(numbers), **options)
        return error, seen, popen

    def test_installs_the_version_of_the_qt_that_runs(self):
        self.packages(base=package("6.7.8"), pip=package("26.1"))
        error, seen, popen = self.run_install(
            "Collecting PySide6-Addons\nProgress 0 of 200\nProgress 200 of 200\nInstalling collected packages: x\n",
            proxy_url="http://me:secret@proxy:1")
        self.assertEqual((error, seen), ("", [(0, 200), (200, 200), (0, 0)]))
        command = popen.call_args.args[0]
        self.assertEqual(command[-1], "PySide6-Addons==6.7.8")
        for option in ("--no-deps", "--no-cache-dir", "raw"):
            self.assertIn(option, command)
        self.assertNotIn("secret", " ".join(command))
        self.assertEqual(popen.call_args.kwargs["env"]["PIP_PROXY"], "http://me:secret@proxy:1")
        self.packages(base=package("6.7.8"), pip=package("23.0.1"))
        self.assertNotIn("raw", self.run_install("")[2].call_args.args[0], "older pip doesn't know it")

    def test_an_unusable_part_is_written_over_and_never_uninstalled(self):
        for version, record, forgotten in (("6.1", "files", True), ("6.7.8", None, True), ("6.7.8", "files", False)):
            with self.subTest(version=version, record=record), tempfile.TemporaryDirectory() as folder:
                info = Path(folder) / "pyside6_addons.dist-info"
                info.mkdir()
                part = package(version, record)
                part._path = info
                self.packages(base=package("6.7.8"), part=part, pip=package("26.1"))
                command = self.run_install("")[2].call_args.args[0]
                self.assertEqual(info.exists(), not forgotten)
                self.assertFalse({"--upgrade", "-U", "--force-reinstall", "uninstall"} & set(command))

    def test_problems_are_explained(self):
        self.packages(base=package("6.7.8"), pip=package("26.1"))
        for output, words in (("ERROR: No matching distribution found for x", "internet connection"),
                              ("ERROR: [WinError 5] Access is denied: 'x'", "can't be changed"),
                              ("ERROR: strange", "could not be installed")):
            self.assertIn(words, self.run_install(output, code=1)[0])
        error, _seen, popen = self.run_install("", free=10)
        self.assertIn("free space", error)
        popen.assert_not_called()

    def test_cancelling_stops_pip(self):
        self.packages(base=package("6.7.8"), pip=package("26.1"))
        stop, started = threading.Event(), time.monotonic()
        with patch.object(browser_part, "_command", lambda _version: [
                sys.executable, "-c", "import time; print('Progress 1 of 9', flush=True); time.sleep(60)"]):
            error = browser_part.install(lambda *_numbers: stop.set(), stop)
        self.assertIn("cancelled", error)
        self.assertLess(time.monotonic() - started, 20)


class DialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, until, seconds=15):
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(until())

    def test_download_then_ready(self):
        go = threading.Event()

        def install(progress, _abort, proxy):
            progress(5_000_000, 169_000_000)
            go.wait(10)
            progress(0, 0)
            return "" if proxy == "http://p:1" else "wrong proxy"
        dialog = browser_setup.BrowserSetupDialog("http://p:1")
        self.assertIn("169 MB", dialog.status.text())
        with patch.object(browser_part, "install", install):
            dialog.show()
            dialog.download_button.click()
            self.wait(lambda: "5 of 169 MB" in dialog.status.text())
            self.assertTrue(dialog.cancel_button.isEnabled())
            go.set()
            self.wait(lambda: dialog.result() == QDialog.Accepted)

    def test_failure_can_be_tried_again(self):
        dialog = browser_setup.BrowserSetupDialog()
        dialog.show()
        with patch.object(browser_part, "install", return_value="No internet."):
            dialog.start()
            self.wait(lambda: dialog.status.text() == "No internet.")
        self.assertTrue(dialog.isVisible())
        with patch.object(browser_part, "install", return_value=""):
            dialog.download_button.click()
            self.wait(lambda: dialog.result() == QDialog.Accepted)

    def test_cancel_while_downloading_but_not_while_unpacking(self):
        go, aborted = threading.Event(), []

        def install(progress, abort, _proxy):
            progress(0, 0)
            go.wait(10)
            progress(1_000_000, 2_000_000)
            aborted.append(abort.wait(10))
            return "cancelled"
        dialog = browser_setup.BrowserSetupDialog()
        dialog.show()
        with patch.object(browser_part, "install", install):
            dialog.start()
            self.wait(lambda: "Installing" in dialog.status.text())
            dialog.reject()
            self.assertTrue(dialog.isVisible())
            go.set()
            self.wait(lambda: "1 of 2 MB" in dialog.status.text())
            dialog.reject()
            self.assertFalse(dialog.isVisible())
            self.wait(lambda: aborted == [True])

    def sign_in(self, available, offered=""):
        session = requests.Session()
        with patch.object(web_login_dialog, "is_webengine_available", side_effect=available), \
                patch.object(browser_setup, "offer", return_value=offered) as offer, \
                patch.object(web_login_dialog, "has_saved_web_session", return_value=False), \
                patch.object(web_login_dialog, "WebLoginDialog") as window:
            window.return_value.exec.return_value = QDialog.Rejected
            _winner, reason = web_login_dialog.authenticate_with_webengine(session)
        return offer.called, window.called, reason

    def test_sign_in_offers_the_download_only_when_needed(self):
        self.assertEqual(self.sign_in([True])[:2], (False, True))
        self.assertEqual(self.sign_in([False, True])[:2], (True, True))
        self.assertEqual(self.sign_in([False], "not now"), (True, False, "not now"))
        self.assertIn("open it again", self.sign_in([False, False])[2])

    def test_not_offered_where_it_cannot_work(self):
        with patch.object(browser_part, "can_install", return_value=False), \
                patch.object(browser_setup, "BrowserSetupDialog") as dialog:
            self.assertTrue(browser_setup.offer(requests.Session()))
        dialog.assert_not_called()


class SmallInstallTest(unittest.TestCase):
    def test_the_big_part_is_not_required(self):
        lines = (APP / "requirements.txt").read_text().splitlines()
        self.assertTrue([line for line in lines if line.startswith("PySide6-Essentials==")])
        self.assertFalse([line for line in lines if line.lower().startswith(("pyside6=", "pyside6-addons"))])
        self.assertNotIn("WebEngine", (APP / "find_python.bat").read_text())

    def test_the_app_starts_without_it(self):
        code = ("import sys\n"
                "class No:\n"
                "    def find_spec(self, name, path=None, target=None):\n"
                "        if name.startswith('PySide6.QtWebEngine'): raise ModuleNotFoundError(name)\n"
                "sys.meta_path.insert(0, No())\n"
                "from PySide6.QtWidgets import QApplication; app = QApplication([])\n"
                "import main\n"
                "from mangadot_app.gui import login_screen, web_login_dialog\n"
                "assert not web_login_dialog.is_webengine_available()\n"
                "assert web_login_dialog.try_silent_web_refresh(None)[0] is None\n")
        done = subprocess.run([sys.executable, "-c", code], cwd=APP, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
