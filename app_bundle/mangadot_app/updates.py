"""Finds, downloads and prepares updates. No Qt in here; see gui/update_ui.py.

Trust works like this: `latest.json` is fetched from the newest GitHub release,
and is only believed when it carries an Ed25519 signature made with the key
whose public half is in version.py. It names the zip, its size and its SHA-256,
so a zip that matches it is the one the project owner signed, however it got
here. Nothing is unpacked before that check.

latest.json: {"signed": "<JSON text>", "signature": "<base64>"}, where the
JSON text holds schema, version, date, notes, file {name, size, sha256} and
requirements_changed. tools/release.py writes it.
"""
import base64
import binascii
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import requests
from requests.utils import get_environ_proxies

from . import config as config_mod
from . import ed25519, update_helper, version
from .update_helper import WORK_DIR, UpdateFailed, safe_relative

logger = logging.getLogger(__name__)

MANIFEST_NAME = "latest.json"
SCHEMA = 1
PROGRAM_FILES_LIST = "app_bundle/program_files.json"

CHECK_INTERVAL = 24 * 3600
SNOOZE = 24 * 3600
MAX_MANIFEST_BYTES = 512 * 1024
MAX_ZIP_BYTES = 200 * 1024 * 1024
MAX_UNPACKED_BYTES = 500 * 1024 * 1024
MAX_FILES = 5000
TIMEOUT = (6, 20)

_VERSION_RE = re.compile(r"(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})")
_FILE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.zip")


class UpdateError(UpdateFailed):
    """A check, download or installation problem, worded for the user."""


class UpdateCancelled(UpdateError):
    pass


# ----------------------------------------------------------------------------
# Versions
# ----------------------------------------------------------------------------
def parse_version(text) -> tuple[int, int, int]:
    match = _VERSION_RE.fullmatch(str(text))
    if not match:
        raise ValueError(f"not a version number: {str(text)[:40]!r}")
    return tuple(int(n) for n in match.groups())


def is_newer(candidate, current) -> bool:
    return parse_version(candidate) > parse_version(current)


# ----------------------------------------------------------------------------
# The signed manifest
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class UpdateInfo:
    version: str
    date: str = ""
    notes: str = ""
    file_name: str = ""
    size: int = 0
    sha256: str = ""
    requirements_changed: bool = False
    verified: bool = False          # False: no key is set up, so only a link may be offered
    raw: str = field(default="", repr=False)

    @property
    def page_url(self):
        return f"{version.RELEASES_URL}/tag/v{self.version}"

    @property
    def download_url(self):
        return f"{version.RELEASES_URL}/download/v{self.version}/{self.file_name}"


def _signature_ok(signed: str, signature_text, public_keys) -> bool:
    try:
        signature = base64.b64decode(str(signature_text), validate=True)
        keys = [base64.b64decode(k, validate=True) for k in public_keys]
    except (ValueError, binascii.Error):
        return False
    return any(ed25519.verify(key, signed.encode("utf-8"), signature) for key in keys)


def parse_manifest(raw, public_keys=None) -> UpdateInfo:
    """Checks the signature first and only then reads what was signed."""
    public_keys = version.UPDATE_PUBLIC_KEYS if public_keys is None else public_keys
    damaged = UpdateError("The update information on GitHub is damaged.")
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        envelope = json.loads(text)
        signed = envelope["signed"]
        if not isinstance(signed, str):
            raise TypeError
        if public_keys and not _signature_ok(signed, envelope.get("signature", ""), public_keys):
            raise UpdateError("The update information is not signed by the MangaDot Uploader project, so it was ignored.")
        data = json.loads(signed)
        if data["schema"] != SCHEMA:
            raise UpdateError("This update needs a manual download from the release page.")
        new_version = str(data["version"])
        parse_version(new_version)
        if not public_keys:
            return UpdateInfo(version=new_version, raw=text)
        file = data["file"]
        info = UpdateInfo(
            version=new_version, date=str(data.get("date") or ""), notes=str(data.get("notes") or ""),
            file_name=str(file["name"]), size=file["size"], sha256=str(file["sha256"]).lower(),
            requirements_changed=bool(data.get("requirements_changed")), verified=True, raw=text,
        )
    except UpdateError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise damaged from None
    if (not _FILE_NAME_RE.fullmatch(info.file_name) or type(info.size) is not int
            or not 0 < info.size <= MAX_ZIP_BYTES or not re.fullmatch(r"[0-9a-f]{64}", info.sha256)):
        raise damaged
    return info


# ----------------------------------------------------------------------------
# Network
# ----------------------------------------------------------------------------
def _get(url, proxy_url=None, proxy_no_verify=False):
    """A streamed GET that carries no cookie, token or saved login.

    This never uses the app's MangaDot session. `trust_env` is off because
    requests would otherwise add a github.com login from a .netrc file; the
    system proxy settings it also covers are applied by hand instead."""
    session = requests.Session()
    session.trust_env = False
    session.headers["User-Agent"] = "MangaDot-Uploader"
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else get_environ_proxies(url)
    verify = False if (proxy_url and proxy_no_verify) else (os.environ.get("REQUESTS_CA_BUNDLE") or True)
    response = session.get(url, proxies=proxies, verify=verify, timeout=TIMEOUT, stream=True)
    if url.startswith("https:") and not response.url.startswith("https:"):
        response.close()
        raise UpdateError("The download was redirected to an unprotected address.")
    return response


def fetch_manifest(proxy_url=None, proxy_no_verify=False) -> UpdateInfo:
    url = f"{version.RELEASES_URL}/latest/download/{MANIFEST_NAME}"
    try:
        with _get(url, proxy_url, proxy_no_verify) as response:
            if response.status_code == 404:
                raise UpdateError("The newest release has no update information.")
            if response.status_code != 200:
                raise UpdateError(f"GitHub answered with HTTP {response.status_code}.")
            raw = b""
            for chunk in response.iter_content(16 * 1024):
                raw += chunk
                if len(raw) > MAX_MANIFEST_BYTES:
                    raise UpdateError("The update information on GitHub is damaged.")
    except (requests.exceptions.RequestException, OSError) as e:
        logger.debug("updates: check failed: %s", type(e).__name__)
        raise UpdateError("Could not reach GitHub. Check your internet connection.") from None
    return parse_manifest(raw)


def check(proxy_url=None, proxy_no_verify=False, current=None):
    """The newest version when it is newer than this one, else None. Raises UpdateError."""
    now = time.time()
    _update_prefs(update_last_check=now)        # also after a failure: offline must not mean "retry every start"
    info = fetch_manifest(proxy_url, proxy_no_verify)
    if not is_newer(info.version, current or version.__version__):
        _update_prefs(update_cached_manifest=None)
        return None
    _update_prefs(update_cached_manifest=info.raw)
    return info


def download(info, folder, proxy_url=None, proxy_no_verify=False, progress=None, cancelled=None) -> Path:
    """Saves the zip in `folder`, refusing anything that is not exactly the signed file."""
    if not info.verified:
        raise UpdateError("This update cannot be verified, so it was not downloaded.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / info.file_name
    digest = hashlib.sha256()
    done = 0
    try:
        with _get(info.download_url, proxy_url, proxy_no_verify) as response:
            if response.status_code != 200:
                raise UpdateError(f"The download failed: GitHub answered with HTTP {response.status_code}.")
            with open(target, "wb") as f:
                for chunk in response.iter_content(128 * 1024):
                    if cancelled is not None and cancelled():
                        raise UpdateCancelled("The download was cancelled.")
                    done += len(chunk)
                    if done > info.size:
                        break
                    digest.update(chunk)
                    f.write(chunk)
                    if progress is not None:
                        progress(done, info.size)
        if done != info.size or digest.hexdigest() != info.sha256:
            raise UpdateError("The downloaded file does not match the signed release, so it was deleted.")
    except requests.exceptions.RequestException as e:
        target.unlink(missing_ok=True)
        logger.debug("updates: download failed: %s", type(e).__name__)
        raise UpdateError("The download stopped. Check your internet connection and try again.") from None
    except OSError as e:
        target.unlink(missing_ok=True)
        raise UpdateError(f"The update could not be saved: {e.strerror or e}") from None
    except UpdateError:
        target.unlink(missing_ok=True)
        raise
    return target


# ----------------------------------------------------------------------------
# Installing
# ----------------------------------------------------------------------------
def install_root() -> Path:
    return Path(version.__file__).resolve().parents[2]


def install_kind(root=None) -> str:
    """'folder' can update itself. 'frozen' (the .exe), 'git' (a checkout; .git
    is a file in a worktree) and 'other' (an unknown layout) only get a link."""
    if getattr(sys, "frozen", False):
        return "frozen"
    root = Path(root) if root else install_root()
    if (root / ".git").exists():
        return "git"
    if not all((root / name).is_file() for name in ("app_bundle/main.py", "mangadot.py", "requirements.txt")):
        return "other"
    return "folder"


def unpack(zip_path, staging) -> list[str]:
    """Unpacks into an empty `staging` folder. Every name is checked before
    the first file is written."""
    staging = Path(staging)
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_path) as archive:
            members = [m for m in archive.infolist() if not m.is_dir()]
            names = [safe_relative(m.filename) for m in members]
            if len(names) > MAX_FILES or len({n.lower() for n in names}) != len(names):
                raise ValueError("unexpected file list")
            if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
                raise ValueError("too large")
            if any(stat.S_ISLNK(m.external_attr >> 16) for m in members):
                raise ValueError("contains a link")
            for member, name in zip(members, names):
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                # Written as new files, not with the zip's timestamps: Python reuses a cached
                # .pyc when the source's time and size match, and zip times are all the same.
                with archive.open(member) as source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out)
    except (ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as e:
        shutil.rmtree(staging, ignore_errors=True)
        raise UpdateError(f"The update file is not valid, so it was not installed ({e}).") from None
    missing = [n for n in ("app_bundle/main.py", "app_bundle/mangadot_app/version.py", "mangadot.py",
                           "requirements.txt", "app_bundle/requirements.txt") if n not in names]
    if missing:
        shutil.rmtree(staging, ignore_errors=True)
        raise UpdateError("The update file is incomplete, so it was not installed.")
    return names


def prepare(info, root=None, proxy_url=None, proxy_no_verify=False, progress=None, cancelled=None) -> Path:
    """Downloads, verifies and unpacks `info`; returns the plan file for the helper.
    Changes nothing outside `<root>/.update`."""
    root = Path(root) if root else install_root()
    if install_kind(root) != "folder":
        raise UpdateError("This copy cannot update itself. Use the release page instead.")
    if not is_newer(info.version, version.__version__):
        raise UpdateError("This version is already installed.")
    if update_helper.helper_running(root):
        raise UpdateError("Another update is already being installed.")
    work = root / WORK_DIR
    try:
        work.mkdir(exist_ok=True)
        for leftover in ("download", "staging"):
            shutil.rmtree(work / leftover, ignore_errors=True)
        zip_path = download(info, work / "download", proxy_url, proxy_no_verify, progress, cancelled)
        names = unpack(zip_path, work / "staging")
        shutil.rmtree(work / "download", ignore_errors=True)
        installed = update_helper.read_json(root / PROGRAM_FILES_LIST) or {}
        old_files = installed.get("files")
        plan = {
            "root": str(root),
            "from_version": version.__version__,
            "to_version": info.version,
            "files": names,
            # Files the old version installed and the new one no longer has.
            "obsolete": [str(n) for n in old_files] if isinstance(old_files, list) else [],
            "python": sys.executable,
            "argv": sys.argv[1:],
            "cwd": os.getcwd(),
            "show_progress": update_helper.requirements_differ(root, work / "staging"),
        }
        shutil.copyfile(update_helper.__file__, work / "helper.py")
        update_helper.write_json(work / "plan.json", plan)
    except PermissionError:
        raise UpdateError("This folder cannot be changed without administrator rights. "
                          "Move the uploader to another folder, or use the release page.") from None
    except OSError as e:
        raise UpdateError(f"The update could not be prepared: {e.strerror or e}") from None
    return work / "plan.json"


def start_helper(plan_path, proxy_url=None):
    """Starts the helper, which waits for this process to exit. Raises UpdateError
    unless it is really running; only then may the app close itself."""
    plan_path = Path(plan_path)
    plan = update_helper.read_json(plan_path)
    if not plan:
        raise UpdateError("The update could not be prepared.")
    root = Path(plan["root"])
    if update_helper.other_instances(root):
        raise UpdateError("Another copy of MangaDot Uploader (or the CLI) is running from this folder. "
                          "Close it, then try again.")
    plan["app_pid"] = os.getpid()
    plan["launcher_pids"] = update_helper.launcher_pids()
    update_helper.write_json(plan_path, plan)
    env = dict(os.environ)
    env.pop(update_helper.MARKER_ENV, None)
    if proxy_url:                               # for pip; not in the plan file, it can hold a password
        env[update_helper.PROXY_ENV] = proxy_url
    command = [plan["python"], "-I", str(plan_path.with_name("helper.py")), str(plan_path)]
    kwargs = {"cwd": str(plan_path.parent), "env": env, "close_fds": True}
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
        if plan["show_progress"]:
            flags |= subprocess.CREATE_NEW_CONSOLE
        else:
            flags |= subprocess.CREATE_NO_WINDOW
            kwargs.update(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        attempts = [flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, flags]
    else:
        kwargs.update(stdin=subprocess.DEVNULL, start_new_session=True)
        attempts = [0]
    process = None
    for flags in attempts:
        try:
            process = subprocess.Popen(command, creationflags=flags, **kwargs)
            break
        except OSError as e:
            logger.debug("updates: helper start with flags %#x failed: %s", flags, e)
    deadline = time.monotonic() + 20
    while process is not None and process.poll() is None and time.monotonic() < deadline:
        if update_helper.helper_running(root):
            return process
        time.sleep(0.05)
    raise UpdateError("The update helper could not be started.")


def take_result(root=None):
    """What the helper reported about the last update ({status, message, from, to}), once."""
    path = (Path(root) if root else install_root()) / WORK_DIR / "result.json"
    result = update_helper.read_json(path)
    if result is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return result


# ----------------------------------------------------------------------------
# Preferences (kept with the app's other settings, outside the program folder)
# ----------------------------------------------------------------------------
def _update_prefs(**changes):
    with config_mod._config_lock:
        cfg = config_mod.load_config()
        for key, value in changes.items():
            if value is None:
                cfg.pop(key, None)
            else:
                cfg[key] = value
        config_mod.save_config(cfg)


def checks_enabled() -> bool:
    return bool(config_mod.load_config().get("update_check_enabled", True))


def set_checks_enabled(enabled):
    _update_prefs(update_check_enabled=bool(enabled))


def check_is_due(now=None) -> bool:
    if not checks_enabled():
        return False
    last = config_mod.load_config().get("update_last_check")
    now = time.time() if now is None else now
    return not isinstance(last, (int, float)) or not 0 <= now - last < CHECK_INTERVAL


def skip(new_version):
    _update_prefs(update_skipped_version=new_version)


def snooze(now=None):
    _update_prefs(update_snoozed_until=(time.time() if now is None else now) + SNOOZE)


def wants_notice(info, now=None) -> bool:
    """False while the user has postponed or skipped this version."""
    cfg = config_mod.load_config()
    if cfg.get("update_skipped_version") == info.version:
        return False
    until = cfg.get("update_snoozed_until")
    now = time.time() if now is None else now
    return not (isinstance(until, (int, float)) and now < until <= now + SNOOZE)


def cached_update():
    """The update found by an earlier check, checked again, or None."""
    raw = config_mod.load_config().get("update_cached_manifest")
    if not raw or not checks_enabled():
        return None
    try:
        info = parse_manifest(raw)
    except UpdateError:
        info = None
    if info is None or not is_newer(info.version, version.__version__):
        _update_prefs(update_cached_manifest=None)
        return None
    return info


def remember_proxy_use(used):
    """The proxy address itself is not saved by the GUI. Knowing that one was
    used is enough to hold the next startup check until it is entered again."""
    _update_prefs(update_proxy_in_use=bool(used))


def proxy_was_used() -> bool:
    return config_mod.load_config().get("update_proxy_in_use") is True


def may_check_before_settings() -> bool:
    return config_mod.load_config().get("update_proxy_in_use") is False


# ----------------------------------------------------------------------------
# What's new
# ----------------------------------------------------------------------------
_SECTION_RE = re.compile(r"^## \[?v?(\d+\.\d+\.\d+)\]?[^\n]*$", re.MULTILINE)
_ANY_SECTION_RE = re.compile(r"^## ", re.MULTILINE)


def changelog_sections(text) -> list[tuple[str, str]]:
    """[(version, markdown including its heading)], newest first, without 'Unreleased'."""
    sections = []
    for match in _SECTION_RE.finditer(text):
        following = _ANY_SECTION_RE.search(text, match.end())
        sections.append((match.group(1), text[match.start():following.start() if following else len(text)].strip()))
    return sections


def changelog_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "CHANGELOG.md"
    return install_root() / "CHANGELOG.md"


def release_notes(since=None) -> str:
    """The changelog of this version, plus the versions after `since` that were skipped over."""
    try:
        sections = changelog_sections(changelog_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return ""
    current = parse_version(version.__version__)
    try:
        oldest = min(parse_version(since), current) if since else None
    except ValueError:
        oldest = None
    wanted = []
    for number, body in sections:
        parsed = parse_version(number)
        if parsed == current or (oldest is not None and oldest < parsed < current):
            wanted.append(body)
    return "\n\n".join(wanted)


def full_changelog() -> str:
    """Every released version, newest first."""
    try:
        text = changelog_path().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    return "\n\n".join(body for _number, body in changelog_sections(text))


def claim_whats_new():
    """The previous version ('' when unknown) once after an update, else None.

    An install that has settings but no recorded version is one that was updated
    by hand from a version without this feature; a brand new one has neither."""
    cfg = config_mod.load_config()
    seen = cfg.get("whats_new_version")
    if seen == version.__version__:
        return None
    is_new_install = seen is None and not cfg
    _update_prefs(whats_new_version=version.__version__)
    if is_new_install:
        return None
    try:
        if seen and not is_newer(version.__version__, seen):
            return None                         # went back to an older version
    except ValueError:
        pass
    return seen or ""
