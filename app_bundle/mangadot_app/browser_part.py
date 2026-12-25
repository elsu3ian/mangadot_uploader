"""The browser behind "Sign in with In-App Browser" (Qt WebEngine). No Qt in here; see gui/browser_setup.py.

It is most of the size of PySide6, and nobody with an Upload Token needs it. So it is
not part of requirements.txt, but downloaded when someone signs in with it.
"""
import importlib
import importlib.metadata
import importlib.util
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

PACKAGE = "PySide6-Addons"          # always the same version as the rest of Qt
BASE_PACKAGE = "PySide6-Essentials"
DOWNLOAD_MB = 169
DISK_MB = 460
_SPACE_NEEDED = 700 * 1024 * 1024   # the download and the unpacked files exist at the same time for a moment

_PROGRESS_RE = re.compile(r"^Progress (\d+) of (\d+)")


def _installed(package):
    try:
        return importlib.metadata.distribution(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def is_complete() -> bool:
    """False when the browser part is missing, was only half installed, or belongs to another
    version of Qt: loading that one could crash. Other ways to install Qt, such as the
    .exe, don't list the parts and are left to the import."""
    if getattr(sys, "frozen", False):
        return True
    base = _installed(BASE_PACKAGE)
    if base is None:
        return True
    part = _installed(PACKAGE)
    return part is not None and part.version == base.version and part.read_text("RECORD") is not None


def can_install() -> bool:
    return not getattr(sys, "frozen", False) and _installed(BASE_PACKAGE) is not None \
        and importlib.util.find_spec("pip") is not None


def _forget_unusable():
    """Makes pip write over a half installed or outdated part. Left alone, pip would call the
    first one installed and do nothing. It would uninstall the second one, and with it
    PySide6/__init__.py, which belongs to both packages: without it Qt doesn't start."""
    folder = getattr(_installed(PACKAGE), "_path", None)
    if folder is not None and str(folder).endswith(".dist-info") and not is_complete():
        shutil.rmtree(folder)


def _command(version):
    command = [sys.executable, "-m", "pip", "install", "--no-input", "--no-deps", "--no-cache-dir",
               "--disable-pip-version-check", "--no-warn-script-location"]
    pip = _installed("pip")
    if pip is not None and tuple(int(n) for n in re.findall(r"\d+", pip.version)[:2]) >= (24, 1):
        command += ["--progress-bar", "raw"]
    return [*command, f"{PACKAGE}=={version}"]


def install(progress=None, abort_event=None, proxy_url=None) -> str:
    """Downloads and installs the browser part into the Python that runs the app.

    progress(done, total) counts bytes, and gets (0, 0) once the files are being unpacked.
    Returns "" when it worked, otherwise what went wrong."""
    progress = progress or (lambda _done, _total: None)
    abort_event = abort_event or threading.Event()
    base = _installed(BASE_PACKAGE)
    if base is None or not can_install():
        return "The sign-in browser can't be installed here."
    try:
        if shutil.disk_usage(Path(str(base.locate_file("")))).free < _SPACE_NEEDED:
            return f"There is not enough free space. About {_SPACE_NEEDED // 1024 // 1024} MB are needed."
        _forget_unusable()
    except OSError as e:
        return f"The old sign-in browser could not be replaced: {e.strerror or e}"
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    if proxy_url:                               # not in the command, it can hold a password
        env["PIP_PROXY"] = proxy_url
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        process = subprocess.Popen(_command(base.version), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                   creationflags=flags)
    except OSError as e:
        return f"The download could not be started: {e.strerror or e}"

    def stop_when_cancelled():
        while process.poll() is None:
            if abort_event.wait(0.2):
                process.kill()
                return

    threading.Thread(target=stop_when_cancelled, daemon=True).start()
    lines = []
    with process:
        for line in process.stdout:
            match = _PROGRESS_RE.match(line)
            if match:
                progress(int(match[1]), int(match[2]))
                continue
            if line.startswith("Installing collected packages"):
                progress(0, 0)
            lines.append(line.strip())
    importlib.invalidate_caches()
    if abort_event.is_set():
        return "The download was cancelled."
    if process.returncode == 0:
        return ""
    logger.warning("browser part: pip ended with %s: %s", process.returncode, " | ".join(lines[-6:]))
    text = " ".join(lines).lower()
    if any(word in text for word in ("connection", "timed out", "no matching distribution", "getaddrinfo", "proxy")):
        return "Could not reach the download server. Check your internet connection and try again."
    if "permission" in text or "access is denied" in text or "externally-managed" in text:
        return "The Python this app runs on can't be changed. Use an Upload Token instead."
    return "The sign-in browser could not be installed. Use an Upload Token instead."
