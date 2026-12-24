"""What the uploader keeps on this computer, and how to clear each part of it.

The cache folder also holds settings, logins and the upload history, so it is
never deleted as a whole: every part is named here and cleared on its own.
Anything not named here is left alone.
"""
import logging
import shutil
import sqlite3
from pathlib import Path

from . import config as config_mod
from . import image_cache, reminders, tokens, version

logger = logging.getLogger(__name__)

TEMPORARY, PAUSED, HISTORY, REMINDERS, SETTINGS, LOGINS = (
    "temporary", "paused", "history", "reminders", "settings", "logins")

PARTS = (
    (TEMPORARY, "Temporary files", "Profile pictures, logs and the in-app browser's cache. Made again when needed."),
    (PAUSED, "Paused upload", "The unfinished upload you are asked to resume, and its compressed chapters."),
    (HISTORY, "Upload history", "Your uploaded series, and which chapters are already uploaded."),
    (REMINDERS, "Upload reminders", "All reminders on My uploads. The Universal Scraper shares this list."),
    (SETTINGS, "Settings", "Theme, upload choices, window size and remembered folders."),
    (LOGINS, "Saved logins", "Upload tokens (the command line uses them too) and the in-app browser sign-in."),
)

_LOG_PATTERNS = ("crash.log", "fault.log", "api_requests.log*", "logs/failed_manga_*.txt")
_IMAGE_PATTERNS = ("profile_images/*.img", "profile_images/.img_*.tmp",
                   "profile_images/manifest.json", "profile_images/image_manifest.db*")
_BROWSER_CACHES = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache", "GrShaderCache",
                   "ShaderCache", "Service Worker/CacheStorage", "Service Worker/ScriptCache")


def _cache_dir() -> Path:
    return Path(config_mod.CACHE_DIR)


def _files(*patterns) -> list[Path]:
    return [p for pattern in patterns for p in _cache_dir().glob(pattern) if p.is_file() or p.is_symlink()]


def _browser_cache_folders() -> list[Path]:
    profile = Path(config_mod.web_profile_dir())
    return [f for root in (profile, profile / "Default") for name in _BROWSER_CACHES if (f := root / name).is_dir()]


def _login_folders() -> list[Path]:
    root = _cache_dir().parent
    folders = (Path(config_mod.web_profile_dir()), root / "cdp_profile", root / "gecko_debug_profile")
    return [f for f in folders if f.is_dir()]


def _size_of(path) -> int:
    try:
        if path.is_dir() and not path.is_symlink():
            return sum(_size_of(p) for p in path.iterdir())
        return path.lstat().st_size
    except OSError:
        return 0


def size(part):
    """Bytes on disk, or None for the parts that are too small to matter."""
    if part == TEMPORARY:
        paths = _files(*_LOG_PATTERNS, *_IMAGE_PATTERNS) + _browser_cache_folders()
    elif part == HISTORY:
        paths = _files("upload_history.db*", "upload_history_db.json")
    elif part == PAUSED:
        copies = Path(config_mod.upload_copies_dir())
        return (_size_of(copies) or None) if copies.is_dir() else None
    else:
        return None
    return sum(_size_of(p) for p in paths)


def _remove_file(path) -> bool:
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError as e:
        logger.info("storage: could not remove %s: %s", path, e)
        return False


def _remove_log(path) -> bool:
    if _remove_file(path):
        return True
    try:                                    # this app has it open: empty it instead
        with open(path, "w", encoding="utf-8"):
            return True
    except OSError:
        return False


def _remove_folder(path) -> bool:
    shutil.rmtree(path, ignore_errors=True)
    return not path.exists()


def _remove_files(*patterns) -> bool:
    return all([_remove_file(p) for p in _files(*patterns)])


def _vacuum(conn):
    """Deleted rows stay readable in the file until it is rebuilt."""
    try:
        conn.execute("VACUUM")
    except sqlite3.DatabaseError as e:
        logger.info("storage: vacuum skipped: %s", e)


def _vacuum_state_db():
    conn = config_mod.open_sqlite(config_mod._effective_state_db_path("config"))
    try:
        _vacuum(conn)
    finally:
        conn.close()


def _clear_temporary(browser_in_use) -> bool:
    done = [_remove_log(p) for p in _files(*_LOG_PATTERNS)]
    with image_cache._manifest_lock:
        done.append(_remove_files(*_IMAGE_PATTERNS))
    if not browser_in_use:
        done += [_remove_folder(f) for f in _browser_cache_folders()]
    return all(done)


def _clear_paused(_browser_in_use) -> bool:
    config_mod.clear_paused_upload()
    return all([_remove_files("paused_upload.json"), _remove_folder(Path(config_mod.upload_copies_dir()))])


def _clear_history(_browser_in_use) -> bool:
    with config_mod._db_lock:
        conn = config_mod._open_history_db()
        try:
            with conn:
                conn.execute("DELETE FROM uploaded_targets")
                conn.execute("DELETE FROM series")
                conn.execute("DELETE FROM meta WHERE key = 'site_stats'")
            _vacuum(conn)
        finally:
            conn.close()
    return _remove_files("upload_history_db.json")


def _clear_reminders(_browser_in_use) -> bool:
    reminders.update(lambda data: data["reminders"].clear())
    return _remove_files(reminders.LEGACY_JSON_NAME, "series_reminders.damaged-*")


def _clear_settings(_browser_in_use) -> bool:
    # The version stays, or the next start would look like one after an update.
    config_mod.save_config({"whats_new_version": version.__version__})
    _vacuum_state_db()
    return _remove_files(".mangadot_uploader.json")


def _clear_logins(browser_in_use) -> bool:
    namespace, _legacy, db_path = tokens._token_store_coords()
    with tokens._TOKENS_LOCK:
        config_mod.write_state_dict(namespace, {}, db_path=db_path)
    _vacuum_state_db()
    done = [_remove_files("upload_tokens.json")]
    if not browser_in_use:
        done += [_remove_folder(f) for f in _login_folders()]
    return all(done)


_CLEAR = {TEMPORARY: _clear_temporary, PAUSED: _clear_paused, HISTORY: _clear_history,
          REMINDERS: _clear_reminders, SETTINGS: _clear_settings, LOGINS: _clear_logins}


def clear(part, browser_in_use=False) -> bool:
    """False when something could not be removed. `browser_in_use`: the in-app
    browser is loaded and has its folder open, so the caller clears it through Qt."""
    try:
        return _CLEAR[part](browser_in_use)
    except (OSError, sqlite3.DatabaseError) as e:
        logger.warning("storage: clearing %s failed: %s", part, e)
        return False
