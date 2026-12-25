"""The helper that swaps the program files: swap, rollback, interruption, locks, launchers."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mangadot_app import update_helper as uh
from tests.update_fixtures import program, write_tree

STARTS = """import os, sys
open(os.environ["MANGADOT_UPDATE_MARKER"], "w").write("{version}")
open("ran.txt", "a").write("{version} " + " ".join(sys.argv[1:]) + "\\n")
"""
CRASHES = "raise SystemExit(7)\n"
HANGS = "import time\ntime.sleep(60)\n"


class HelperTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "My Uploader (1)"
        self.work = self.root / uh.WORK_DIR
        self.user_files = {
            "runtime/python.txt": "user runtime", ".venv/pyvenv.cfg": "user venv", "chapters/ch1.cbz": "chapter",
            "cookies.txt": "mine", "app_bundle/.venv/x.txt": "mine too", "app_bundle/my_notes.txt": "keep",
        }
        write_tree(self.root, self.user_files)
        write_tree(self.root, program("3.0.0", {"app_bundle/mangadot_app/gone.py": "old module"},
                                      main=STARTS.format(version="3.0.0")))
        self.old = self.snapshot()

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_text(encoding="utf-8")
                for p in self.root.rglob("*") if p.is_file() and uh.WORK_DIR not in p.parts and p.name != "ran.txt"}

    def helper(self, files=None, **plan):
        files = files or program("3.1.0", {"app_bundle/mangadot_app/new/mod.py": "new module"},
                                 main=STARTS.format(version="3.1.0"))
        write_tree(self.work / "staging", files)
        finished = subprocess.Popen([sys.executable, "-c", ""])
        finished.wait()
        return uh.Helper({
            "root": str(self.root), "from_version": "3.0.0", "to_version": "3.1.0", "files": list(files),
            "obsolete": ["app_bundle/mangadot_app/gone.py", "app_bundle/main.py", "../outside.txt", "chapters/ch1.cbz"],
            "python": sys.executable, "argv": ["--flag", "a b"], "cwd": str(self.root),
            "app_pid": finished.pid, "start_timeout": 20, "exit_timeout": 1, **plan,
        })

    def run_helper(self, helper):
        with contextlib.redirect_stdout(io.StringIO()):
            return helper.run()

    def result(self):
        return json.loads((self.work / "result.json").read_text(encoding="utf-8"))

    def assert_old_version(self):
        self.assertEqual(self.snapshot(), self.old)
        self.assertFalse((self.work / "journal.json").exists())
        self.assertEqual(self.result()["status"], "failed")

    def wait_for_restart(self, version):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if (self.root / "ran.txt").exists() and version in (self.root / "ran.txt").read_text():
                time.sleep(0.3)         # let it exit, so the folder can be deleted
                return
            time.sleep(0.1)
        self.fail(f"{version} was not started again")

    def test_swap(self):
        self.assertEqual(self.run_helper(self.helper()), 0)
        now = self.snapshot()
        self.assertIn("3.1.0", now["app_bundle/mangadot_app/version.py"])
        self.assertEqual(now["Start MangaDot GUI.bat"], "rem 3.1.0\n")
        self.assertEqual(now["app_bundle/mangadot_app/new/mod.py"], "new module")
        self.assertNotIn("app_bundle/mangadot_app/gone.py", now)
        for name, text in self.user_files.items():
            self.assertEqual(now[name], text)
        self.assertEqual(self.result()["status"], "updated")
        self.assertFalse((self.work / "journal.json").exists())
        self.assertEqual((self.work / "backup/mangadot.py").read_text(), "# cli 3.0.0\n")
        self.assertEqual((self.root / "ran.txt").read_text(), "3.1.0 --flag a b\n")

    def test_read_only_files_are_replaced(self):
        os.chmod(self.root / "mangadot.py", 0o444)
        self.assertEqual(self.run_helper(self.helper()), 0)
        self.assertEqual((self.root / "mangadot.py").read_text(), "# cli 3.1.0\n")

    def test_rollback_when_the_new_version_crashes(self):
        self.assertEqual(self.run_helper(self.helper(program("3.1.0", {"app_bundle/new/a.py": "x"}, main=CRASHES))), 1)
        self.assert_old_version()
        self.assertFalse((self.root / "app_bundle/new").exists())
        self.assertIn("exit code 7", self.result()["message"])
        self.wait_for_restart("3.0.0")

    def test_rollback_when_the_new_version_hangs(self):
        started = []
        real_launch = uh.Helper.launch
        with patch.object(uh.Helper, "launch", lambda s, m: started.append(real_launch(s, m)) or started[-1]):
            self.run_helper(self.helper(program("3.1.0", main=HANGS), start_timeout=2))
        self.assertIsNotNone(started[0].poll(), "the hanging version must be stopped")
        self.assert_old_version()
        self.wait_for_restart("3.0.0")

    def test_rollback_when_a_file_cannot_be_replaced(self):
        helper = self.helper()
        real_move = uh._move_over

        def fails_on_the_cli(source, target):
            if source == helper.staging / "mangadot.py":
                raise PermissionError("in use")
            real_move(source, target)
        with patch.object(uh, "_move_over", fails_on_the_cli):
            self.assertEqual(self.run_helper(helper), 1)
        self.assert_old_version()
        self.wait_for_restart("3.0.0")

    def test_packages_are_only_installed_when_the_files_differ(self):
        calls = []
        with patch.object(uh.Helper, "_pip", lambda _s, folder, names: calls.append((Path(folder).name, names)) or True):
            self.run_helper(self.helper())
            self.assertEqual(calls, [])
            files = program("3.1.0", main=STARTS.format(version="3.1.0"), requirements="requests==9\n")
            self.assertEqual(self.run_helper(self.helper(files)), 0)
        self.assertEqual(calls, [("staging", list(uh.REQUIREMENT_FILES))])

    def test_failed_package_install_changes_no_program_file(self):
        calls = []
        with patch.object(uh.Helper, "_pip", lambda _s, folder, names: calls.append(Path(folder).name) or False):
            self.run_helper(self.helper(program("3.1.0", requirements="nonsense==1\n")))
        self.assert_old_version()
        self.assertEqual(calls, ["staging", "staging", self.root.name, self.root.name])
        self.wait_for_restart("3.0.0")

    def test_proxy_reaches_pip_but_not_the_app(self):
        with patch.dict(os.environ, {uh.PROXY_ENV: "http://user:pw@proxy"}):
            helper = self.helper()
            self.assertNotIn(uh.PROXY_ENV, os.environ)
        with patch.object(uh.subprocess, "run") as run:
            helper._pip(self.root, ["requirements.txt"])
        self.assertEqual(run.call_args.kwargs["env"]["PIP_PROXY"], "http://user:pw@proxy")
        self.assertNotIn("user:pw", " ".join(run.call_args.args[0]))

    def test_nothing_happens_while_the_app_is_still_open(self):
        app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self.assertEqual(self.run_helper(self.helper(app_pid=app.pid)), 1)
        finally:
            app.kill()
            app.wait()
        self.assert_old_version()
        self.assertFalse((self.root / "ran.txt").exists())

    def test_nothing_happens_while_another_copy_is_running(self):
        code = (f"import sys, time; sys.path.insert(0, {str(Path(uh.__file__).parent)!r}); import update_helper as u; "
                f"print(u.register_instance({str(self.root)!r}), flush=True); time.sleep(30)")
        other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(other.stdout.readline().strip(), "True")
            self.assertEqual(uh.other_instances(self.root), [other.pid])
            self.assertEqual(self.run_helper(self.helper()), 1)
            self.assert_old_version()
        finally:
            other.kill()
            other.communicate()
        self.assertEqual(uh.other_instances(self.root), [])

    def test_refuses_a_plan_with_a_path_outside_the_program(self):
        for name in ("../x.py", "chapters/x.cbz", "C:/x.py"):
            with self.assertRaises(ValueError):
                uh.Helper({"root": str(self.root), "files": [name]})

    def test_startup_undoes_a_swap_that_was_cut_off(self):
        helper = self.helper()
        moved = []

        def power_cut(source, target, _real=uh._move_over):
            if len(moved) == 3:
                raise KeyboardInterrupt
            moved.append(target)
            _real(source, target)
        with contextlib.redirect_stdout(io.StringIO()):
            helper.make_backup()
            with patch.object(uh, "_move_over", power_cut), self.assertRaises(KeyboardInterrupt):
                helper.swap()
        self.assertNotEqual(self.snapshot(), self.old)
        with patch.object(uh.subprocess, "call", return_value=0) as restart, self.assertRaises(SystemExit):
            uh.guard_startup(self.root)
        restart.assert_called_once()
        self.assert_old_version()
        self.assertIn("interrupted", self.result()["message"])

    def test_startup_stays_out_of_a_running_update(self):
        lock = uh._try_lock(self.work / "helper.lock")
        try:
            with patch.object(uh, "_tell_user") as tell, self.assertRaises(SystemExit):
                uh.guard_startup(self.root)
            tell.assert_called_once()
        finally:
            lock.close()

    def test_startup_leaves_git_checkouts_alone(self):
        (self.root / ".git").write_text("gitdir: x")
        uh.guard_startup(self.root)
        self.assertFalse(self.work.exists())


@unittest.skipUnless(sys.platform == "win32", "batch files")
class LauncherTest(unittest.TestCase):
    """cmd.exe goes on reading a .bat from disk after the app has closed. Here the
    app replaces its own launcher while it runs; none of the new text may run."""

    def check(self, bat, app):
        source = Path(__file__).resolve().parents[2] / bat
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "My Uploader"
            launcher = root / bat
            launcher.parent.mkdir(parents=True)
            launcher.write_bytes(source.read_bytes())
            finder = root / "app_bundle" / "find_python.bat"        # finds this Python, without looking for packages
            finder.parent.mkdir(exist_ok=True)
            finder.write_text(f'@set PY="{sys.executable}"\n@exit /b 0\n')
            stub = root / app
            stub.parent.mkdir(exist_ok=True)
            stub.write_text(
                "from pathlib import Path\n"
                f"root = Path({str(root)!r})\n"
                f"(root / {bat!r}).write_text('echo x>>\"%~dp0stray.txt\"\\n' * 2000)\n"
                "(root / 'ran.txt').write_text('x')\n", encoding="utf-8")
            done = subprocess.run(["cmd.exe", "/c", str(launcher)], stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertTrue((root / "ran.txt").exists(), done.stdout + done.stderr)
            self.assertEqual(list(root.rglob("stray.txt")), [])
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_gui(self):
        self.check("Start MangaDot GUI.bat", "app_bundle/main.py")

    def test_gui_inside_app_bundle(self):
        self.check("app_bundle/Mangadot Uploader.bat", "app_bundle/main.py")

    def test_cli(self):
        self.check("Run MangaDot Uploader.bat", "mangadot.py")

    def test_compressor(self):
        self.check("Image Compressor.bat", "app_bundle/compressor_app.py")


@unittest.skipUnless(sys.platform == "win32", "batch files")
class FindPythonTest(unittest.TestCase):
    """Which Python the launchers use, and when they install one. The fake Pythons
    are .bat files that have all packages or don't; nothing is downloaded."""

    def run_finder(self, app="gui", pc=None, runtime=None, venv=None, setup_works=True):
        """Each Python is None (not there) or the packages it lacks. Returns (PY, was anything installed)."""
        source = Path(__file__).resolve().parents[1] / "find_python.bat"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "My (Uploader)"
            (root / "app_bundle").mkdir(parents=True)
            text = source.read_bytes().decode()
            # A .bat can't be called python.exe, so the copy under test looks for python.bat.
            text = text.replace("python.exe", "python.bat").replace("exist %%P %%P", "exist %%P call %%P")
            text = text.replace("py -3.12 -c", "call py -3.12 -c").replace("PY python -c", "PY call python -c")
            (root / "app_bundle" / "find_python.bat").write_bytes(text.encode())

            def fake(path, lacks):
                path.parent.mkdir(parents=True, exist_ok=True)
                tests = "".join(f'@echo %* | findstr /c:" {name}" >nul && exit /b 1\n' for name in lacks)
                path.write_text(tests + "@exit /b 0\n")

            for path, lacks in ((root / "pc" / "py.bat", pc), (root / "runtime" / "python.bat", runtime),
                                (root / ".venv" / "Scripts" / "python.bat", venv)):
                if lacks is not None:
                    fake(path, lacks)
            fake(root / "new" / "python.bat", ())
            copy = 'if not exist "%~dp0runtime" mkdir "%~dp0runtime"\ncopy /y "%~dp0new\\python.bat" "%~dp0runtime" >nul\n'
            (root / "Setup_Runtime.bat").write_text(
                '@echo off\necho %1>"%~dp0installed.txt"\n' + (copy if setup_works else "") + "exit /b\n")
            (root / "go.bat").write_text(
                f'@call "%~dp0app_bundle\\find_python.bat" {app} || exit /b 1\n@echo PY=%PY%\n')
            env = {**os.environ, "PATH": f"{root / 'pc'};{os.environ['SystemRoot']}\\System32"}
            done = subprocess.run(["cmd.exe", "/c", str(root / "go.bat")], stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=60, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            found = [line[3:] for line in done.stdout.splitlines() if line.startswith("PY=")]
            self.assertEqual(bool(found), done.returncode == 0, done.stdout + done.stderr)
            name = found[0].replace('"', "") if found else None
            if name and ".bat" in name:
                name = str(Path(os.path.realpath(name)).relative_to(os.path.realpath(root)).parts[0])
            setup = root / "installed.txt"
            return name, setup.read_text().strip() if setup.exists() else ""

    def test_a_complete_pc_installs_nothing(self):
        for app in ("gui", "compressor", "cli"):
            self.assertEqual(self.run_finder(app, pc=()), ("py -3.12", ""))
        self.assertEqual(self.run_finder(pc=(), runtime=()), ("runtime", ""))
        self.assertEqual(self.run_finder(pc=(), runtime=("PIL",)), ("py -3.12", ""))
        self.assertEqual(self.run_finder(pc=("PIL",), venv=()), (".venv", ""))

    def test_anything_missing_goes_into_runtime(self):
        self.assertEqual(self.run_finder(), ("runtime", "--runtime"))               # no Python at all
        for package in ("PySide6", "requests", "PIL", "oxipng"):
            self.assertEqual(self.run_finder(pc=(package,)), ("runtime", "--runtime"), package)
        self.assertEqual(self.run_finder("cli", pc=("rookiepy",)), ("runtime", "--runtime"))
        self.assertEqual(self.run_finder("cli", pc=("PySide6", "oxipng")), ("py -3.12", ""))
        self.assertEqual(self.run_finder(pc=("PySide6.QtWebEngineWidgets",)), ("py -3.12", ""))
        self.assertEqual(self.run_finder("compressor", pc=("PySide6.QtWebEngineWidgets", "websocket")), ("py -3.12", ""))

    def test_no_internet(self):
        self.assertEqual(self.run_finder(pc=("oxipng",), setup_works=False), ("py -3.12", "--runtime"))
        self.assertEqual(self.run_finder(pc=("PIL",), setup_works=False), (None, "--runtime"))


if __name__ == "__main__":
    unittest.main()
