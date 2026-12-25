"""Swaps in a downloaded update while the app is closed, and undoes it if needed.

Standard library only, and no imports from this package: updates.py copies this
file to `.update/helper.py` and runs the copy in a separate process, so nothing
here may depend on files or packages that the update is replacing.

What the helper does (see `run_plan`):
  1. waits until the app, and the .bat that started it, are gone
  2. installs the new Python packages, only if the requirements files changed
  3. copies the old program files to `.update/backup`
  4. moves the new files into place (the .bat files last)
  5. starts the new version and waits for it to report that it is running
  6. puts everything back, and starts the old version, if any of that fails

Packages go first because that is the slow and fragile part: until it has
succeeded no program file has changed. The swap takes well under a second and
every step is written to a journal, so `guard_startup` (the first thing main.py
runs) can undo a swap that was cut off by a power cut.

Everything lives in `<install folder>/.update`. Being on the same drive as the
program files is what makes each replacement a single atomic rename.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

WORK_DIR = ".update"
MARKER_ENV = "MANGADOT_UPDATE_MARKER"
PROXY_ENV = "MANGADOT_UPDATE_PROXY"         # for pip only, never passed on to the app

APP_EXIT_TIMEOUT = 90
LAUNCHER_EXIT_TIMEOUT = 10
START_TIMEOUT = 180
PIP_TIMEOUT = 30 * 60

# Folders an update must never write to or delete from, at any depth: the user's
# Python, chapters, caches and builds, and the updater's own work folder.
PROTECTED_DIRS = frozenset({
    "runtime", ".venv", "venv", ".venv-build", "env", "chapters", "cache", ".cache", "logs",
    "build", "dist", "__pycache__", ".git", ".github", WORK_DIR,
})
_TOP_LEVEL_DIRS = frozenset({"app_bundle", "docs"})
_TOP_LEVEL_SUFFIXES = frozenset({".bat", ".py", ".md", ".txt"})
_WINDOWS_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"} | {f"{n}{i}" for n in ("com", "lpt") for i in range(1, 10)}
)


def safe_relative(name) -> str:
    """`name` unchanged when it is a program file an update may write; raises
    ValueError for anything that leaves the folder or touches the user's files."""
    text = str(name)
    bad = ValueError(f"not an allowed program file: {text[:200]!r}")
    if not text or "\\" in text or ":" in text or any(ord(c) < 32 for c in text):
        raise bad
    parts = text.split("/")
    for part in parts:
        if part in ("", ".", "..") or part != part.rstrip(" ."):
            raise bad
        if part.split(".")[0].strip().lower() in _WINDOWS_DEVICES or part.lower() in PROTECTED_DIRS:
            raise bad
    if len(parts) == 1:
        if text != "LICENSE" and Path(text).suffix.lower() not in _TOP_LEVEL_SUFFIXES:
            raise bad
    elif parts[0] not in _TOP_LEVEL_DIRS:
        raise bad
    return text


# ----------------------------------------------------------------------------
# Lock files: held for the life of a process, released by the system however
# that process ends. That makes "is another copy running?" reliable.
# ----------------------------------------------------------------------------
_held_locks = []


def _try_lock(path: Path):
    """The open, locked file, or None when another process holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def _is_locked(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        handle = _try_lock(path)
    except OSError:
        return True
    if handle is None:
        return True
    handle.close()
    return False


def helper_running(root) -> bool:
    return _is_locked(Path(root) / WORK_DIR / "helper.lock")


def register_instance(root) -> bool:
    """Marks this process as running from `root` until it exits."""
    try:
        handle = _try_lock(Path(root) / WORK_DIR / "running" / f"{os.getpid()}.lock")
    except OSError:
        return False                 # read-only folder: it cannot be updated in place either
    if handle is not None:
        _held_locks.append(handle)
    return handle is not None


def other_instances(root) -> list[int]:
    """Process ids of other running copies (GUI or CLI) that use this folder."""
    alive = []
    for path in (Path(root) / WORK_DIR / "running").glob("*.lock"):
        if not path.stem.isdigit() or int(path.stem) == os.getpid():
            continue
        if _is_locked(path):
            alive.append(int(path.stem))
        else:
            try:
                path.unlink()
            except OSError:
                pass
    return alive


# ----------------------------------------------------------------------------
# Processes
# ----------------------------------------------------------------------------
def launcher_pids() -> list[int]:
    """The processes that started this one, up to and including the cmd.exe that
    runs the .bat. cmd.exe reads a .bat from disk while it runs, so the helper
    lets it finish before replacing that file."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = k32.CreateToolhelp32Snapshot(0x2, 0)
    table = {}
    entry = Entry()
    entry.dwSize = ctypes.sizeof(Entry)
    try:
        more = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            more = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)

    found = []
    pid = table.get(os.getpid(), (0, ""))[0]
    while pid in table and pid not in found and len(found) < 6:
        parent, name = table[pid]
        if name not in ("cmd.exe", "py.exe", "python.exe", "pythonw.exe"):
            break
        found.append(pid)
        if name == "cmd.exe":
            break
        pid = parent
    return found


def wait_for_exit(pid: int, timeout: float) -> bool:
    """True once process `pid` is gone, False if it is still there after `timeout` seconds."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 5                 # 5 = still there, but not ours to open
        try:
            return k32.WaitForSingleObject(handle, int(timeout * 1000)) == 0
        finally:
            k32.CloseHandle(handle)
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def _kill_tree(process):
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    else:
        process.kill()
    try:
        process.wait(15)
    except subprocess.TimeoutExpired:
        pass


# ----------------------------------------------------------------------------
# Files
# ----------------------------------------------------------------------------
def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _retry(action, *args):
    """Windows keeps a file busy for a moment after a process ends or while a
    virus scanner reads it, so a refused file operation gets a few more tries."""
    for attempt in range(20):
        try:
            return action(*args)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.25)


def _make_writable(path: Path):
    """A read-only file cannot be replaced or deleted on Windows."""
    if path.is_file() and not os.access(path, os.W_OK):
        os.chmod(path, 0o644)


def _move_over(source: Path, target: Path):
    _make_writable(target)
    _retry(os.replace, source, target)


def _delete(path: Path):
    _make_writable(path)
    _retry(lambda: path.unlink(missing_ok=True))


def _remove_empty_parents(path: Path, root: Path):
    for folder in path.parents:
        if folder == root or root not in folder.parents:
            return
        try:
            folder.rmdir()
        except OSError:
            return


def _swap_order(names):
    return sorted(names, key=lambda n: (n.lower().endswith(".bat"), n))


def undo_swap(root, journal, log=lambda _msg: None):
    """Puts back the files listed in `journal`. Safe to run more than once."""
    root = Path(root)
    backup = root / WORK_DIR / "backup"
    for name in _swap_order(journal.get("backed_up") or []):
        saved = backup / safe_relative(name)
        target = root / name
        if not saved.is_file():
            raise FileNotFoundError(f"the backup of {name} is missing")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".restore")
        shutil.copy2(saved, tmp)
        _move_over(tmp, target)
    for name in journal.get("added") or []:
        target = root / safe_relative(name)
        _delete(target)
        _remove_empty_parents(target, root)
    log("The previous version's files are back in place.")


def _same_requirements(a: Path, b: Path) -> bool:
    def lines(path):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        return sorted(line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#"))
    return lines(a) == lines(b)


def requirements_differ(root, staging) -> bool:
    """Compares the files themselves: someone who skipped a version needs the
    packages of every version in between, whatever the newest one changed."""
    return any(
        (Path(staging) / name).is_file() and not _same_requirements(Path(root) / name, Path(staging) / name)
        for name in REQUIREMENT_FILES
    )


# The GUI's own file comes first: the app cannot run without it. The CLI checks
# its packages itself when it starts.
REQUIREMENT_FILES = ("app_bundle/requirements.txt", "requirements.txt")


# ----------------------------------------------------------------------------
# The helper process
# ----------------------------------------------------------------------------
class UpdateFailed(Exception):
    """Carries a sentence for the user."""


class Helper:
    def __init__(self, plan):
        self.plan = plan
        self.root = Path(plan["root"])
        self.work = self.root / WORK_DIR
        self.staging = self.work / "staging"
        self.backup = self.work / "backup"
        self.journal_path = self.work / "journal.json"
        self.files = [safe_relative(n) for n in plan["files"]]
        new = {n.lower() for n in self.files}
        self.obsolete = []
        for name in plan.get("obsolete") or []:
            try:
                name = safe_relative(name)
            except ValueError:
                continue
            if name.lower() not in new:
                self.obsolete.append(name)
        self.journal = {}
        self.packages_changed = False
        self._proxy = os.environ.pop(PROXY_ENV, None)
        self._log_path = self.work / "helper.log"

    def log(self, message):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {message}"
        try:
            print(message, flush=True)
        except (OSError, ValueError, AttributeError):
            pass
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def _save_journal(self, state, **extra):
        self.journal.update(state=state, **extra)
        write_json(self.journal_path, self.journal)

    def _result(self, status, message=""):
        write_json(self.work / "result.json", {
            "status": status, "message": message,
            "from": self.plan["from_version"], "to": self.plan["to_version"],
        })

    # -- steps ---------------------------------------------------------------
    def wait_for_app(self):
        self.log("Waiting for MangaDot Uploader to close...")
        deadline = time.monotonic() + self.plan.get("exit_timeout", APP_EXIT_TIMEOUT)
        if not wait_for_exit(self.plan["app_pid"], max(0, deadline - time.monotonic())):
            raise UpdateFailed("MangaDot Uploader did not close, so nothing was changed.")
        while other_instances(self.root):
            if time.monotonic() > deadline:
                raise UpdateFailed("Another copy of MangaDot Uploader is still running from this folder.")
            time.sleep(0.5)
        # A cmd.exe that belongs to an open terminal never exits; it is done with
        # the .bat by then, so this wait is limited.
        deadline = time.monotonic() + LAUNCHER_EXIT_TIMEOUT
        for pid in self.plan.get("launcher_pids") or []:
            wait_for_exit(pid, max(0, deadline - time.monotonic()))

    def _pip(self, folder, names):
        command = [self.plan["python"], "-m", "pip", "install", "--no-input", "--no-cache-dir",
                   "--disable-pip-version-check", "--no-warn-script-location"]
        for name in names:
            command += ["-r", str(Path(folder) / name)]
        env = dict(os.environ)
        if self._proxy:
            env["PIP_PROXY"] = self._proxy
        with open(self._log_path, "ab") as log_file:
            to_console = self.plan.get("show_progress")
            return subprocess.run(
                command, cwd=self.work, env=env, stdin=subprocess.DEVNULL,
                stdout=None if to_console else log_file, stderr=None if to_console else log_file,
                timeout=PIP_TIMEOUT, check=False,
            ).returncode == 0

    def install_packages(self):
        if not requirements_differ(self.root, self.staging):
            return
        self.log("Installing the Python packages this version needs. This can take a few minutes...")
        self.packages_changed = True
        present = [n for n in REQUIREMENT_FILES if (self.staging / n).is_file()]
        if self._pip(self.staging, present):
            return
        # A CLI-only package that cannot be installed here must not block the GUI.
        if len(present) > 1 and self._pip(self.staging, present[:1]):
            self.log("The CLI's packages could not be installed; the CLI will offer to do it itself.")
            return
        raise UpdateFailed("The Python packages for the new version could not be installed.")

    def restore_packages(self):
        if not self.packages_changed:
            return
        self.log("Putting the previous Python packages back...")
        try:
            present = [n for n in REQUIREMENT_FILES if (self.root / n).is_file()]
            if not self._pip(self.root, present):
                self._pip(self.root, present[:1])
        except (OSError, subprocess.SubprocessError) as e:
            self.log(f"Could not restore the packages: {e}")

    def make_backup(self):
        self.log("Backing up the current version...")
        shutil.rmtree(self.backup, ignore_errors=True)
        backed_up, added = [], []
        for name in self.files + self.obsolete:
            source = self.root / name
            if source.is_file():
                target = self.backup / name
                target.parent.mkdir(parents=True, exist_ok=True)
                _retry(shutil.copy2, source, target)
                backed_up.append(name)
            elif name in self.files:
                added.append(name)
        self._save_journal("swapping", backed_up=backed_up, added=added,
                           from_version=self.plan["from_version"], to_version=self.plan["to_version"])

    def swap(self):
        self.log("Replacing the program files...")
        for name in _swap_order(self.files):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            _move_over(self.staging / name, target)
        for name in self.obsolete:
            target = self.root / name
            _delete(target)
            _remove_empty_parents(target, self.root)
        self._save_journal("starting")

    def launch(self, marker):
        # The marker variable also tells guard_startup that this start is ours.
        env = {**os.environ, MARKER_ENV: str(marker)}
        kwargs = {}
        if sys.platform == "win32":
            # A hidden console of its own, so closing the progress window cannot take the app down.
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        with open(self.work / "start.log", "wb") as errors:
            return subprocess.Popen(
                [self.plan["python"], str(self.root / "app_bundle" / "main.py"), *self.plan.get("argv", [])],
                cwd=self.plan.get("cwd") if os.path.isdir(self.plan.get("cwd") or "") else str(self.root),
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, **kwargs,
            )

    def start_new_version(self):
        self.log(f"Starting MangaDot Uploader {self.plan['to_version']}...")
        marker = self.work / "started.txt"
        marker.unlink(missing_ok=True)
        process = self.launch(marker)
        deadline = time.monotonic() + self.plan.get("start_timeout", START_TIMEOUT)
        while time.monotonic() < deadline:
            try:
                if marker.read_text(encoding="utf-8").strip() == self.plan["to_version"]:
                    return
            except OSError:
                pass
            if process.poll() is not None:
                raise UpdateFailed(f"Version {self.plan['to_version']} did not start (exit code {process.returncode}).")
            time.sleep(0.2)
        _kill_tree(process)
        raise UpdateFailed(f"Version {self.plan['to_version']} did not start in time.")

    def run(self) -> int:
        try:
            self.wait_for_app()
        except UpdateFailed as e:
            self.log(str(e))
            self._result("failed", str(e))
            return 1                                # the app is still open, so do not start a second one
        try:
            self.install_packages()
            self.make_backup()
            self.swap()
            self.start_new_version()
        except Exception as e:                      # whatever happened, the user must get a working app back
            self.log(f"Update stopped: {type(e).__name__}: {e}")
            message = str(e) if isinstance(e, UpdateFailed) else f"The update stopped with an error: {e}"
            try:
                if self.journal.get("state") in ("swapping", "starting"):
                    undo_swap(self.root, self.journal, self.log)
                self.restore_packages()
                self.journal_path.unlink(missing_ok=True)
                self._result("failed", message)
            except Exception as undo_error:
                self.log(f"Could not put the previous version back: {undo_error}")
                self._result("broken", f"{message} Putting the previous version back also failed: {undo_error}")
            self.launch(self.work / "started-previous.txt")
            return 1
        self.journal_path.unlink(missing_ok=True)
        self._result("updated")
        shutil.rmtree(self.staging, ignore_errors=True)
        self.log("Update finished.")
        return 0


def main(argv) -> int:
    plan = read_json(argv[0]) if argv else None
    if not plan:
        print("usage: helper.py <plan.json>")
        return 2
    lock = _try_lock(Path(plan["root"]) / WORK_DIR / "helper.lock")
    if lock is None:
        return 3                                    # another update is already being installed
    try:
        return Helper(plan).run()
    finally:
        lock.close()


# ----------------------------------------------------------------------------
# Called by the app
# ----------------------------------------------------------------------------
_marker_path = None


def _tell_user(text):
    print(text)
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "MangaDot Uploader", 0x40)


def guard_startup(root=None):
    """First thing main.py does, before it loads anything an update may be
    replacing: stay out of the way of a running update, undo one that was cut
    off, and mark this copy as running."""
    global _marker_path
    _marker_path = os.environ.pop(MARKER_ENV, None)
    root = Path(root) if root else Path(__file__).resolve().parents[2]
    if getattr(sys, "frozen", False) or (root / ".git").exists():
        return
    if _marker_path is None and helper_running(root):
        _tell_user("An update is being installed. MangaDot Uploader opens by itself when it is done.")
        sys.exit(0)
    journal_path = root / WORK_DIR / "journal.json"
    journal = read_json(journal_path)
    if journal and _marker_path is None:
        if journal.get("state") == "swapping":
            undo_swap(root, journal)
            write_json(root / WORK_DIR / "result.json", {
                "status": "failed", "message": "The update was interrupted, so the previous version was put back.",
                "from": journal.get("from_version", ""), "to": journal.get("to_version", ""),
            })
            journal_path.unlink(missing_ok=True)
            sys.exit(subprocess.call([sys.executable, *sys.argv]))      # start again with the restored files
        journal_path.unlink(missing_ok=True)                            # every file was already in place
    register_instance(root)


def report_started(version):
    """Tells the waiting helper that this version is up, so it keeps it."""
    global _marker_path
    if _marker_path:
        try:
            Path(_marker_path).write_text(version, encoding="utf-8")
        except OSError:
            pass
        _marker_path = None


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
