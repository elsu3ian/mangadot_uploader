"""Persisted user config: remembered library folder, cached user-agents, and upload history.

All persistent state uses SQLite (``upload_history.db`` for history/uploaded
buckets shared read-only with Universal Scraper, and ``uploader_state.db`` for
app settings, paused uploads, tokens, and image cache manifest), with automatic
one-time migration from legacy ``*.json`` files on first access.
"""
import os
import sys
import json
import sqlite3
import time
import shutil
import logging
import threading
import uuid
from pathlib import Path

from . import update_helper


def _default_cache_dir():
    """Per-user application-data location for all runtime state (config,
    upload history, paused-upload state, image cache, crash/fault logs) -
    deliberately NOT inside the app's own install/source directory."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "MangaDotUploader" / "cache"


_LEGACY_CACHE_DIR = Path(__file__).resolve().parent / "cache"

CACHE_DIR = _default_cache_dir()
CONFIG_PATH = CACHE_DIR / ".mangadot_uploader.json"
DB_PATH = CACHE_DIR / "upload_history.db"
PAUSED_UPLOAD_PATH = CACHE_DIR / "paused_upload.json"
STATE_DB_PATH = CACHE_DIR / "uploader_state.db"

_DEFAULT_CACHE_DIR_REF = CACHE_DIR
_DEFAULT_CONFIG_PATH_REF = CONFIG_PATH
_DEFAULT_DB_PATH_REF = DB_PATH
_DEFAULT_PAUSED_PATH_REF = PAUSED_UPLOAD_PATH
_DEFAULT_STATE_DB_PATH_REF = STATE_DB_PATH

_SQLITE_MAGIC = b"SQLite format 3\x00"


def _migrate_legacy_cache_files():
    """One-time carry-over of a pre-relocation cache into the new per-user location."""
    target_cache = Path(CACHE_DIR)
    if not _LEGACY_CACHE_DIR.is_dir():
        return
    if Path(CONFIG_PATH).exists() or (target_cache / "uploader_state.db").exists():
        return
    try:
        target_cache.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            _LEGACY_CACHE_DIR, target_cache, dirs_exist_ok=True, ignore_dangling_symlinks=True
        )
        logging.debug("config: migrated legacy cache %s -> %s", _LEGACY_CACHE_DIR, target_cache)
    except OSError as e:
        logging.debug("config: legacy cache migration from %s failed: %s", _LEGACY_CACHE_DIR, e)


_migrate_legacy_cache_files()

_paused_upload_lock = threading.Lock()
_config_lock = threading.RLock()
_db_lock = threading.RLock()
_state_lock = threading.RLock()


def _is_sqlite_file(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == _SQLITE_MAGIC
    except OSError:
        return False


def open_sqlite(db_path: Path) -> sqlite3.Connection:
    """Open an isolated SQLite connection with WAL mode and generous busy timeout."""
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=10.0, check_same_thread=False)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
    except sqlite3.DatabaseError:
        conn.close()
        raise
    return conn


def _effective_state_db_path(kind: str = "config") -> Path:
    if Path(STATE_DB_PATH) != _DEFAULT_STATE_DB_PATH_REF:
        return Path(STATE_DB_PATH)
    if kind == "config" and Path(CONFIG_PATH) != _DEFAULT_CONFIG_PATH_REF:
        return Path(CONFIG_PATH).with_name("uploader_state.db")
    if kind == "paused" and Path(PAUSED_UPLOAD_PATH) != _DEFAULT_PAUSED_PATH_REF:
        return Path(PAUSED_UPLOAD_PATH).with_name("uploader_state.db")
    if Path(CACHE_DIR) != _DEFAULT_CACHE_DIR_REF:
        return Path(CACHE_DIR) / "uploader_state.db"
    return Path(STATE_DB_PATH)


def _ensure_state_schema(conn: sqlite3.Connection):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS kv_store ("
        "namespace TEXT NOT NULL, "
        "key TEXT NOT NULL, "
        "value_json TEXT NOT NULL, "
        "PRIMARY KEY (namespace, key))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS paused_upload ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), "
        "schema_version INTEGER NOT NULL, "
        "paused_at REAL NOT NULL, "
        "batch_config_json TEXT NOT NULL, "
        "files_json TEXT NOT NULL, "
        "completed_files_json TEXT NOT NULL)"
    )
    # One row for each upload. The table above held a single one, for every window together.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS paused_uploads ("
        "run TEXT PRIMARY KEY, "
        "schema_version INTEGER NOT NULL, "
        "paused_at REAL NOT NULL, "
        "batch_config_json TEXT NOT NULL, "
        "files_json TEXT NOT NULL, "
        "completed_files_json TEXT NOT NULL)"
    )
    if conn.execute("SELECT 1 FROM paused_upload").fetchone():
        conn.execute(
            "INSERT OR IGNORE INTO paused_uploads "
            "SELECT 'first', schema_version, paused_at, batch_config_json, files_json, completed_files_json FROM paused_upload"
        )
        conn.execute("DELETE FROM paused_upload")


def _state_flag(conn: sqlite3.Connection, flag_name: str) -> bool:
    row = conn.execute(
        "SELECT value_json FROM kv_store WHERE namespace = '__meta__' AND key = ?",
        (flag_name,),
    ).fetchone()
    return row is not None


def _set_state_flag(conn: sqlite3.Connection, flag_name: str):
    conn.execute(
        "INSERT OR REPLACE INTO kv_store (namespace, key, value_json) VALUES ('__meta__', ?, '1')",
        (flag_name,),
    )


def _state_db_path_for(custom_path: Path | None, db_filename: str = "uploader_state.db") -> Path:
    if custom_path is None:
        return _effective_state_db_path("config")
    p = Path(custom_path)
    if p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
        return p
    return p.with_name(db_filename)


class Unread(dict):
    """What a failed read gives: empty, but known not to be the saved data, so that
    nothing writes it back over what is there."""


def read_state_dict(namespace: str, legacy_json_path: Path | None = None, db_path: Path | None = None) -> dict:
    """Thread-safe SQLite dict store keyed by `namespace`, auto-migrating `legacy_json_path` once.
    Gives an `Unread` when the database can't be read right now."""
    target_db = Path(db_path) if db_path is not None else _effective_state_db_path("config")
    for wait in (0.1, 0.3, 0):
        try:
            return _read_state_dict_once(namespace, legacy_json_path, target_db)
        except (OSError, sqlite3.DatabaseError) as e:
            logging.debug("read_state_dict: failed reading %s (%s)", target_db, e)
        time.sleep(wait)
    return Unread()


def _read_state_dict_once(namespace, legacy_json_path, target_db) -> dict:
    with _state_lock:
        conn = open_sqlite(target_db)
        try:
            with conn:
                _ensure_state_schema(conn)
                flag = f"migrated:{namespace}"
                row = conn.execute(
                    "SELECT value_json FROM kv_store WHERE namespace = ? AND key = '__doc__'",
                    (namespace,),
                ).fetchone()
                if row is not None:
                    try:
                        parsed = json.loads(row[0])
                        return parsed if isinstance(parsed, dict) else {}
                    except ValueError:
                        return {}

                if legacy_json_path is not None and not _state_flag(conn, flag):
                    lp = Path(legacy_json_path)
                    if lp.is_file():
                        try:
                            raw = json.loads(lp.read_text(encoding="utf-8"))
                            if isinstance(raw, dict):
                                conn.execute(
                                    "INSERT OR REPLACE INTO kv_store (namespace, key, value_json) VALUES (?, '__doc__', ?)",
                                    (namespace, json.dumps(raw, ensure_ascii=False)),
                                )
                                _set_state_flag(conn, flag)
                                return raw
                        except (OSError, ValueError) as e:
                            logging.debug("read_state_dict: ignoring unreadable legacy %s (%s)", lp, e)
                        _set_state_flag(conn, flag)
                return {}
        finally:
            conn.close()


def write_state_dict(namespace: str, data: dict, db_path: Path | None = None) -> Path:
    """Atomically stores a dict in SQLite `kv_store` under `namespace`."""
    target_db = Path(db_path) if db_path is not None else _effective_state_db_path("config")
    payload = json.dumps(data if isinstance(data, dict) else {}, ensure_ascii=False)
    with _state_lock:
        conn = open_sqlite(target_db)
        try:
            with conn:
                _ensure_state_schema(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO kv_store (namespace, key, value_json) VALUES (?, '__doc__', ?)",
                    (namespace, payload),
                )
                _set_state_flag(conn, f"migrated:{namespace}")
        finally:
            conn.close()
    return target_db


# ==============================================================================
# CONFIG (.mangadot_uploader.json -> uploader_state.db)
# ==============================================================================

def _legacy_config_path() -> Path:
    if Path(CONFIG_PATH) != _DEFAULT_CONFIG_PATH_REF:
        return Path(CONFIG_PATH)
    return Path(CACHE_DIR) / ".mangadot_uploader.json"


def _read_config():
    return read_state_dict("config", legacy_json_path=_legacy_config_path(), db_path=_effective_state_db_path("config"))


def load_config():
    with _config_lock:
        data = _read_config()
        return data if isinstance(data, Unread) else dict(data)


def save_config(cfg):
    """Thread-safe SQLite persistence for uploader config."""
    with _config_lock:
        if isinstance(cfg, Unread):         # the settings could not be read: only add what changed
            saved = _read_config()
            if isinstance(saved, Unread):
                logging.warning("save_config: the settings can't be read right now, so nothing was saved")
                return
            cfg = {**saved, **cfg}
        try:
            write_state_dict(
                "config",
                cfg if isinstance(cfg, dict) else {},
                db_path=_effective_state_db_path("config"),
            )
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError) as e:
            logging.debug("save_config: failed to write config: %s", e)


def remember_setting_force(key, value):
    """Save one setting, also when it is False, 0 or empty."""
    with _config_lock:
        cfg = load_config()
        if key not in cfg or cfg[key] != value:
            cfg[key] = value
            save_config(cfg)


def remember_library(lib):
    if not lib:
        return
    lib = os.path.normpath(lib)
    with _config_lock:
        cfg = load_config()
        if cfg.get("library") != lib:
            cfg["library"] = lib
            save_config(cfg)


def get_skip_profile_screen() -> bool:
    return bool(load_config().get("skip_profile_screen", False))


def set_skip_profile_screen(enabled: bool):
    with _config_lock:
        cfg = load_config()
        cfg["skip_profile_screen"] = bool(enabled)
        save_config(cfg)


def get_mangadot_compression() -> bool:
    """MangaDot's own page compression, applied to every upload. On by default."""
    return bool(load_config().get("mangadot_compression", True))


def set_mangadot_compression(enabled: bool):
    remember_setting_force("mangadot_compression", bool(enabled))


def upload_copies_dir() -> Path:
    """Compressed copies of the archives being uploaded (see compressor.py)."""
    return Path(CACHE_DIR) / "upload_copies"


def web_profile_dir() -> Path:
    return Path(CACHE_DIR).parent / "web_profile"


def get_auto_refresh_web_session() -> bool:
    return bool(load_config().get("auto_refresh_web_session", False))


def set_auto_refresh_web_session(enabled: bool):
    with _config_lock:
        cfg = load_config()
        cfg["auto_refresh_web_session"] = bool(enabled)
        save_config(cfg)


def get_auto_refresh_web_prompted() -> bool:
    return bool(load_config().get("auto_refresh_web_prompted", False))


def set_auto_refresh_web_prompted(prompted: bool):
    with _config_lock:
        cfg = load_config()
        cfg["auto_refresh_web_prompted"] = bool(prompted)
        save_config(cfg)


def get_theme() -> str:
    val = str(load_config().get("theme") or "abyss").strip()
    return val or "abyss"


def set_theme(theme_id: str) -> str:
    clean = str(theme_id or "abyss").strip() or "abyss"
    with _config_lock:
        cfg = load_config()
        cfg["theme"] = clean
        save_config(cfg)
    return clean


def get_window_glass() -> str:
    """"" for the glass that belongs to the color theme, "off", or a kind from gui/glass.py."""
    return str(load_config().get("window_glass") or "")


def set_window_glass(kind: str):
    with _config_lock:
        cfg = load_config()
        cfg["window_glass"] = str(kind or "")
        save_config(cfg)


def get_window_geometry():
    cfg = load_config()
    w = cfg.get("window_width")
    h = cfg.get("window_height")
    maximized = bool(cfg.get("window_maximized", False))
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
        return {"width": w, "height": h, "maximized": maximized}
    if maximized:
        return {"width": None, "height": None, "maximized": True}
    return None


def save_window_geometry(width, height, maximized=False):
    with _config_lock:
        cfg = load_config()
        if width is not None and height is not None:
            cfg["window_width"] = int(width)
            cfg["window_height"] = int(height)
        cfg["window_maximized"] = bool(maximized)
        save_config(cfg)


def clear_window_geometry():
    with _config_lock:
        cfg = load_config()
        changed = False
        for key in ("window_width", "window_height", "window_maximized"):
            if key in cfg:
                cfg.pop(key, None)
                changed = True
        if changed:
            save_config(cfg)


# ==============================================================================
# UPLOAD HISTORY DATABASE (upload_history.db)
# ==============================================================================

def _effective_history_db_path() -> tuple[Path, list[Path]]:
    """Return (sqlite_db_path, candidate_legacy_json_paths)."""
    dbp = Path(DB_PATH)
    if dbp != _DEFAULT_DB_PATH_REF:
        if dbp.suffix.lower() == ".json":
            return dbp.with_name("upload_history.db"), [dbp]
        return dbp, [dbp.with_name("upload_history_db.json")]
    cdir = Path(CACHE_DIR)
    return cdir / "upload_history.db", [cdir / "upload_history_db.json"]


def _ensure_history_schema(conn: sqlite3.Connection):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta ("
        "key TEXT PRIMARY KEY, "
        "value_json TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS uploaded_targets ("
        "target_key TEXT NOT NULL, "
        "chapter_key TEXT NOT NULL, "
        "chapter_val_json TEXT NOT NULL, "
        "PRIMARY KEY (target_key, chapter_key))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_uploaded_target ON uploaded_targets (target_key)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS series ("
        "manga_id TEXT PRIMARY KEY, "
        "data_json TEXT NOT NULL, "
        "last_uploaded_at TEXT)"
    )


def _import_history_dict_tx(conn: sqlite3.Connection, data: dict):
    uploaded = data.get("uploaded")
    if isinstance(uploaded, dict):
        rows = []
        for target_key, bucket in uploaded.items():
            for item in _normalize_uploaded_bucket(bucket):
                ckey = _chapter_number_key(item)
                if ckey:
                    rows.append((str(target_key), ckey, json.dumps(item)))
        if rows:
            conn.executemany(
                "INSERT OR IGNORE INTO uploaded_targets (target_key, chapter_key, chapter_val_json) "
                "VALUES (?, ?, ?)",
                rows,
            )

    series = data.get("series")
    if isinstance(series, dict):
        s_rows = []
        for mid, rec in series.items():
            if not isinstance(rec, dict):
                continue
            m_str = str(mid).strip()
            s_rows.append((m_str, json.dumps(rec, ensure_ascii=False), str(rec.get("last_uploaded_at") or "")))
        if s_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO series (manga_id, data_json, last_uploaded_at) VALUES (?, ?, ?)",
                s_rows,
            )

    if isinstance(data.get("site_stats"), dict):
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value_json) VALUES ('site_stats', ?)",
            (json.dumps(data["site_stats"], ensure_ascii=False),),
        )


def _open_history_db() -> sqlite3.Connection:
    db_path, legacy_candidates = _effective_history_db_path()
    # If DB_PATH itself holds legacy JSON text (from an external tool/test), migrate it cleanly first.
    inline_legacy = None
    if db_path.is_file() and not _is_sqlite_file(db_path):
        try:
            parsed = json.loads(db_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                inline_legacy = parsed
        except (OSError, ValueError):
            pass
        db_path.unlink(missing_ok=True)

    conn = open_sqlite(db_path)
    try:
        with conn:
            _ensure_history_schema(conn)
            ver_row = conn.execute(
                "SELECT value_json FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            if ver_row is None:
                if inline_legacy is not None:
                    _import_history_dict_tx(conn, inline_legacy)
                else:
                    migrated_row = conn.execute(
                        "SELECT value_json FROM meta WHERE key = 'migrated_json'"
                    ).fetchone()
                    if migrated_row is None:
                        for lp in legacy_candidates:
                            if lp.is_file():
                                try:
                                    raw = json.loads(lp.read_text(encoding="utf-8"))
                                    if isinstance(raw, dict):
                                        _import_history_dict_tx(conn, raw)
                                        break
                                except (OSError, ValueError) as e:
                                    logging.debug("history: ignoring unreadable legacy JSON %s (%s)", lp, e)
                conn.execute("INSERT OR REPLACE INTO meta (key, value_json) VALUES ('schema_version', '2')")
                conn.execute("INSERT OR REPLACE INTO meta (key, value_json) VALUES ('migrated_json', '1')")
        return conn
    except Exception:
        conn.close()
        raise


def load_db():
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("load_db: failed opening SQLite DB (%s)", e)
            return {"version": 2, "uploaded": {}, "series": {}}
        try:
            uploaded = {}
            for tkey, _ckey, cval_json in conn.execute(
                "SELECT target_key, chapter_key, chapter_val_json FROM uploaded_targets"
            ):
                try:
                    val = json.loads(cval_json)
                except ValueError:
                    val = _ckey
                uploaded.setdefault(tkey, []).append(val)
            for k in list(uploaded.keys()):
                uploaded[k] = _normalize_uploaded_bucket(uploaded[k])

            series = {}
            for mid, djson in conn.execute("SELECT manga_id, data_json FROM series"):
                try:
                    rec = json.loads(djson)
                    if isinstance(rec, dict):
                        series[mid] = rec
                except ValueError:
                    continue

            out = {"version": 2, "uploaded": uploaded, "series": series}
            srow = conn.execute("SELECT value_json FROM meta WHERE key = 'site_stats'").fetchone()
            if srow is not None:
                try:
                    st = json.loads(srow[0])
                    if isinstance(st, dict):
                        out["site_stats"] = st
                except ValueError:
                    pass
            return out
        except sqlite3.DatabaseError as e:
            logging.warning("load_db: query failed (%s)", e)
            return {"version": 2, "uploaded": {}, "series": {}}
        finally:
            conn.close()


def save_db(db):
    if not isinstance(db, dict):
        return
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("save_db: failed opening SQLite DB: %s", e)
            return
        try:
            with conn:
                conn.execute("DELETE FROM uploaded_targets")
                conn.execute("DELETE FROM series")
                conn.execute("DELETE FROM meta WHERE key = 'site_stats'")
                _import_history_dict_tx(conn, db)
                conn.execute("INSERT OR REPLACE INTO meta (key, value_json) VALUES ('schema_version', '2')")
                conn.execute("INSERT OR REPLACE INTO meta (key, value_json) VALUES ('migrated_json', '1')")
        except sqlite3.DatabaseError as e:
            logging.warning("save_db: write failed: %s", e)
        finally:
            conn.close()


def get_site_stats():
    """Returns persisted MangaDot site-wide stats dict."""
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError):
            return {}
        try:
            row = conn.execute("SELECT value_json FROM meta WHERE key = 'site_stats'").fetchone()
            if row is not None:
                stats = json.loads(row[0])
                return dict(stats) if isinstance(stats, dict) else {}
        except (sqlite3.DatabaseError, ValueError):
            pass
        finally:
            conn.close()
    return {}


def save_site_stats(stats, username=None):
    """Persists authoritative site-wide upload stats returned by MangaDot."""
    if not isinstance(stats, dict):
        return
    clean = {
        "uploads": int(stats.get("uploads") or 0),
        "series": int(stats.get("series") or 0),
        "chapters": int(stats.get("chapters") or 0),
        "volumes": int(stats.get("volumes") or 0),
        "approved": int(stats.get("approved") or 0),
        "pending": int(stats.get("pending") or 0),
        "rejected": int(stats.get("rejected") or 0),
        "synced_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "username": str(username or "").strip(),
    }
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("save_site_stats: failed opening DB: %s", e)
            return
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value_json) VALUES ('site_stats', ?)",
                    (json.dumps(clean, ensure_ascii=False),),
                )
        finally:
            conn.close()


def _chapter_number_key(number):
    try:
        f = float(number)
    except (TypeError, ValueError):
        return str(number).strip()
    if f.is_integer():
        return str(int(f))
    return format(f, "g")


def _chapter_number_value(number):
    try:
        f = float(number)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else f


def _uploaded_sort_key(v):
    try:
        return (0, float(v))
    except (TypeError, ValueError):
        return (1, 0.0)


def _normalize_uploaded_bucket(bucket):
    if isinstance(bucket, dict):
        raw = list(bucket.keys())
    elif isinstance(bucket, list):
        raw = bucket
    else:
        return []
    seen, out = set(), []
    for x in raw:
        key = _chapter_number_key(x)
        if not key or key in seen:
            continue
        seen.add(key)
        val = _chapter_number_value(x)
        out.append(val if val is not None else key)
    out.sort(key=_uploaded_sort_key)
    return out


def make_target_key(manga_id, upload_type, language, group_ids, scanlator_name):
    if group_ids:
        group_key = ",".join(str(g) for g in sorted(group_ids))
    elif scanlator_name:
        group_key = f"s:{scanlator_name.strip().lower()}"
    else:
        group_key = "none"
    return f"{manga_id}|{upload_type}|{language}|{group_key}"


def file_target_key(manga_id, upload_type, language, group_config, f, group_map=None, scanlator_map=None, language_map=None):
    """make_target_key with what this one file is credited to. Files of several groups must
    not share a key, or another group's chapter 5 looks like one that is already uploaded."""
    path = f.get("norm_filepath") or os.path.normcase(os.path.normpath(f.get("filepath") or ""))
    config = group_config or {}
    groups, scanlator = config.get("group_ids") or [], config.get("scanlator_name")
    if (scanlator_map or {}).get(path):
        groups, scanlator = [], scanlator_map[path]
    elif (group_map or {}).get(path):
        groups = group_map[path]
    language = (language_map or {}).get(path) or f.get("language") or language
    return make_target_key(manga_id, upload_type, language, groups, scanlator)


def db_uploaded_numbers(target_key):
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError):
            return set()
        try:
            rows = conn.execute(
                "SELECT chapter_key FROM uploaded_targets WHERE target_key = ?",
                (str(target_key),),
            ).fetchall()
            return {r[0] for r in rows if r and r[0]}
        except sqlite3.DatabaseError:
            return set()
        finally:
            conn.close()


def _upsert_uploaded_tx(conn: sqlite3.Connection, target_key: str, files):
    rows = []
    for f in files:
        key = _chapter_number_key(f.get("number"))
        if not key:
            continue
        val = _chapter_number_value(f.get("number"))
        rows.append((str(target_key), key, json.dumps(val if val is not None else key)))
    if rows:
        conn.executemany(
            "INSERT OR IGNORE INTO uploaded_targets (target_key, chapter_key, chapter_val_json) "
            "VALUES (?, ?, ?)",
            rows,
        )


def db_record_uploaded(target_key, files):
    if not files:
        return
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("db_record_uploaded: failed opening DB: %s", e)
            return
        try:
            with conn:
                _upsert_uploaded_tx(conn, target_key, files)
        finally:
            conn.close()


def load_series_history():
    """Returns the {manga_id_str: series_info_dict} registry."""
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError):
            return {}
        try:
            out = {}
            for mid, djson in conn.execute("SELECT manga_id, data_json FROM series"):
                try:
                    rec = json.loads(djson)
                    if isinstance(rec, dict):
                        out[mid] = rec
                except ValueError:
                    continue
            return out
        except sqlite3.DatabaseError:
            return {}
        finally:
            conn.close()


def _upsert_series_tx(conn: sqlite3.Connection, manga_id, title, alt_titles=None, origin=None,
                      groups=None, chapters_pushed=None, username=None,
                      cover_url=None, mangadot_url=None, user_uploads_url=None):
    if not manga_id:
        return None
    m_str = str(manga_id).strip()
    clean_alts = []
    if isinstance(alt_titles, list):
        clean_alts = [str(a).strip() for a in alt_titles if a and str(a).strip()]
    elif alt_titles:
        clean_alts = [str(alt_titles).strip()]

    row = conn.execute("SELECT data_json FROM series WHERE manga_id = ?", (m_str,)).fetchone()
    entry = None
    if row is not None:
        try:
            parsed = json.loads(row[0])
            if isinstance(parsed, dict):
                entry = parsed
        except ValueError:
            entry = None

    if entry is None:
        entry = {
            "manga_id": int(m_str) if m_str.isdigit() else m_str,
            "title": title or f"Manga #{m_str}",
            "alt_titles": clean_alts,
            "origin": origin or "N/A",
            "mangadot_url": mangadot_url or f"https://mangadot.net/manga/{m_str}",
            "user_uploads_url": user_uploads_url or (f"https://mangadot.net/user/{username}/uploads?series={m_str}" if username else f"https://mangadot.net/manga/{m_str}"),
            "groups": groups or [],
            "total_chapters": 0,
            "uploaded_chapters": [],
            "cover_url": cover_url or "",
            "username": username or "",
            "last_uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    if title and title != f"Manga #{m_str}":
        entry["title"] = title
    if clean_alts:
        existing_alts = list(entry.get("alt_titles") or [])
        for a in clean_alts:
            if a not in existing_alts:
                existing_alts.append(a)
        entry["alt_titles"] = existing_alts
    if origin and origin != "N/A":
        entry["origin"] = origin
    if cover_url:
        entry["cover_url"] = cover_url
    if username:
        entry["username"] = username
        entry["user_uploads_url"] = f"https://mangadot.net/user/{username}/uploads?series={m_str}"
    if mangadot_url:
        entry["mangadot_url"] = mangadot_url

    existing_groups = list(entry.get("groups") or [])
    for g in (groups or []):
        g_clean = str(g).strip()
        if g_clean and g_clean not in existing_groups:
            existing_groups.append(g_clean)
    entry["groups"] = existing_groups

    existing_chs = set(str(x) for x in entry.get("uploaded_chapters", []))
    for c in (chapters_pushed or []):
        c_str = _chapter_number_key(c)
        if c_str and c_str not in existing_chs:
            entry.setdefault("uploaded_chapters", []).append(c_str)
            existing_chs.add(c_str)

    try:
        entry["uploaded_chapters"] = sorted(entry["uploaded_chapters"], key=lambda x: float(x))
    except (ValueError, TypeError):
        entry["uploaded_chapters"] = sorted(entry["uploaded_chapters"])

    entry["total_chapters"] = len(entry["uploaded_chapters"])
    entry["last_uploaded_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT OR REPLACE INTO series (manga_id, data_json, last_uploaded_at) VALUES (?, ?, ?)",
        (m_str, json.dumps(entry, ensure_ascii=False), entry["last_uploaded_at"]),
    )
    return entry


def db_record_series(manga_id, title, alt_titles=None, origin=None,
                     groups=None, chapters_pushed=None, username=None,
                     cover_url=None, mangadot_url=None, user_uploads_url=None):
    """Upserts rich series metadata and chapter records into upload_history.db."""
    if not manga_id:
        return None
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("db_record_series: failed opening DB: %s", e)
            return None
        try:
            with conn:
                return _upsert_series_tx(
                    conn, manga_id, title, alt_titles=alt_titles, origin=origin,
                    groups=groups, chapters_pushed=chapters_pushed, username=username,
                    cover_url=cover_url, mangadot_url=mangadot_url,
                    user_uploads_url=user_uploads_url,
                )
        finally:
            conn.close()


def db_record_batch_completion(target_buckets: dict, series_record_kwargs: dict):
    """Atomic single-transaction write of per-target uploaded numbers + series metadata."""
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("db_record_batch_completion: failed opening DB: %s", e)
            return None
        try:
            with conn:
                for tkey, group_files in (target_buckets or {}).items():
                    _upsert_uploaded_tx(conn, tkey, group_files)
                return _upsert_series_tx(conn, **(series_record_kwargs or {}))
        finally:
            conn.close()


def db_update_series_metadata(manga_id, metadata):
    if not manga_id or not metadata:
        return
    m_str = str(manga_id).strip()
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError):
            return
        try:
            with conn:
                row = conn.execute("SELECT data_json FROM series WHERE manga_id = ?", (m_str,)).fetchone()
                entry = None
                if row is not None:
                    try:
                        entry = json.loads(row[0])
                    except ValueError:
                        entry = None
                if not isinstance(entry, dict):
                    groups = []
                    uploaded_chapters = []
                    seen_chs = set()
                    for tkey, ckey in conn.execute(
                        "SELECT target_key, chapter_key FROM uploaded_targets WHERE target_key LIKE ?",
                        (f"{m_str}|%",),
                    ):
                        parts = tkey.split("|")
                        if len(parts) > 3 and parts[3] and parts[3] != "none" and parts[3] not in groups:
                            groups.append(parts[3])
                        if ckey and ckey not in seen_chs:
                            seen_chs.add(ckey)
                            uploaded_chapters.append(ckey)
                    try:
                        uploaded_chapters = sorted(uploaded_chapters, key=lambda x: float(x))
                    except (ValueError, TypeError):
                        uploaded_chapters = sorted(uploaded_chapters)
                    entry = {
                        "manga_id": int(m_str) if m_str.isdigit() else m_str,
                        "title": f"Manga #{m_str}",
                        "alt_titles": [],
                        "origin": "N/A",
                        "mangadot_url": f"https://mangadot.net/manga/{m_str}",
                        "user_uploads_url": f"https://mangadot.net/manga/{m_str}",
                        "groups": groups,
                        "total_chapters": len(uploaded_chapters),
                        "uploaded_chapters": uploaded_chapters,
                        "cover_url": "",
                        "username": "",
                        "last_uploaded_at": "Historical" if uploaded_chapters else time.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                for k in ("title", "alt_titles", "origin", "cover_url", "mangadot_url", "user_uploads_url"):
                    val = metadata.get(k)
                    if not val:
                        continue
                    if k == "title" and val == "Unknown Title" and entry.get("title") and not str(entry["title"]).startswith("Manga #"):
                        continue
                    entry[k] = val
                conn.execute(
                    "INSERT OR REPLACE INTO series (manga_id, data_json, last_uploaded_at) VALUES (?, ?, ?)",
                    (m_str, json.dumps(entry, ensure_ascii=False), str(entry.get("last_uploaded_at") or "")),
                )
        finally:
            conn.close()


def db_sync_series_batch(series_records, site_stats=None, username=None):
    """Atomically merges a full batch of synced MangaDot series records + site_stats into upload_history.db."""
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("db_sync_series_batch: failed opening DB: %s", e)
            return
        try:
            with conn:
                existing_rows = {
                    mid: json.loads(djson)
                    for mid, djson in conn.execute("SELECT manga_id, data_json FROM series")
                }
                for rec in series_records or []:
                    mid = rec.get("manga_id")
                    if not mid:
                        continue
                    m_str = str(mid).strip()
                    title = rec.get("title") or f"Manga #{m_str}"
                    cover_url = rec.get("cover_url") or ""
                    origin = rec.get("origin")
                    groups = rec.get("groups") or []
                    chapters_pushed = rec.get("chapters_pushed") or []
                    last_uploaded_at = rec.get("last_uploaded_at") or ""
                    site_counts = rec.get("site_counts") or {}

                    entry = existing_rows.setdefault(m_str, {
                        "manga_id": int(m_str) if m_str.isdigit() else m_str,
                        "title": title,
                        "alt_titles": [],
                        "origin": origin or "N/A",
                        "mangadot_url": f"https://mangadot.net/manga/{m_str}",
                        "user_uploads_url": f"https://mangadot.net/user/{username}/uploads?series={m_str}" if username else f"https://mangadot.net/manga/{m_str}",
                        "groups": [],
                        "total_chapters": 0,
                        "uploaded_chapters": [],
                        "cover_url": cover_url,
                        "username": username or "",
                        "last_uploaded_at": last_uploaded_at or time.strftime("%Y-%m-%d %H:%M:%S"),
                    })
                    if title and title != f"Manga #{m_str}":
                        entry["title"] = title
                    if origin and origin != "N/A":
                        entry["origin"] = origin
                    if cover_url:
                        entry["cover_url"] = cover_url
                    if username:
                        entry["username"] = username
                        entry["user_uploads_url"] = f"https://mangadot.net/user/{username}/uploads?series={m_str}"
                    if last_uploaded_at:
                        entry["last_uploaded_at"] = last_uploaded_at

                    existing_groups = list(entry.get("groups") or [])
                    for g in groups:
                        g_clean = str(g).strip()
                        if g_clean and g_clean not in existing_groups:
                            existing_groups.append(g_clean)
                    entry["groups"] = existing_groups

                    existing_chs = set(str(x) for x in entry.get("uploaded_chapters", []))
                    for c in chapters_pushed:
                        c_str = _chapter_number_key(c)
                        if c_str and c_str not in existing_chs:
                            entry.setdefault("uploaded_chapters", []).append(c_str)
                            existing_chs.add(c_str)
                    try:
                        entry["uploaded_chapters"] = sorted(entry["uploaded_chapters"], key=lambda x: float(x))
                    except (ValueError, TypeError):
                        entry["uploaded_chapters"] = sorted(entry["uploaded_chapters"])
                    entry["total_chapters"] = len(entry["uploaded_chapters"])

                    if isinstance(site_counts, dict) and site_counts:
                        entry["site_uploads"] = int(site_counts.get("uploads") or 0)
                        entry["site_chapters"] = int(site_counts.get("chapters") or 0)
                        entry["site_volumes"] = int(site_counts.get("volumes") or 0)
                        entry["site_pending"] = int(site_counts.get("pending") or 0)
                        entry["site_rejected"] = int(site_counts.get("rejected") or 0)
                        if site_counts.get("ch_min") is not None:
                            entry["ch_min"] = site_counts.get("ch_min")
                        if site_counts.get("ch_max") is not None:
                            entry["ch_max"] = site_counts.get("ch_max")
                        if site_counts.get("languages"):
                            entry["languages"] = list(site_counts["languages"])

                    conn.execute(
                        "INSERT OR REPLACE INTO series (manga_id, data_json, last_uploaded_at) VALUES (?, ?, ?)",
                        (m_str, json.dumps(entry, ensure_ascii=False), str(entry.get("last_uploaded_at") or "")),
                    )

                if isinstance(site_stats, dict) and site_stats:
                    stats_clean = {
                        "uploads": int(site_stats.get("uploads") or 0),
                        "series": int(site_stats.get("series") or 0),
                        "chapters": int(site_stats.get("chapters") or 0),
                        "volumes": int(site_stats.get("volumes") or 0),
                        "approved": int(site_stats.get("approved") or 0),
                        "pending": int(site_stats.get("pending") or 0),
                        "rejected": int(site_stats.get("rejected") or 0),
                        "synced_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "username": str(username or "").strip(),
                    }
                    conn.execute(
                        "INSERT OR REPLACE INTO meta (key, value_json) VALUES ('site_stats', ?)",
                        (json.dumps(stats_clean, ensure_ascii=False),),
                    )
        finally:
            conn.close()


def db_update_series_metadata_bulk(updates_by_id):
    if not updates_by_id:
        return
    with _db_lock:
        try:
            conn = _open_history_db()
        except (OSError, sqlite3.DatabaseError):
            return
        try:
            with conn:
                for manga_id, metadata in updates_by_id.items():
                    if not manga_id or not metadata:
                        continue
                    m_str = str(manga_id).strip()
                    row = conn.execute("SELECT data_json FROM series WHERE manga_id = ?", (m_str,)).fetchone()
                    entry = None
                    if row is not None:
                        try:
                            entry = json.loads(row[0])
                        except ValueError:
                            entry = None
                    if not isinstance(entry, dict):
                        entry = {
                            "manga_id": int(m_str) if m_str.isdigit() else m_str,
                            "title": f"Manga #{m_str}",
                            "alt_titles": [],
                            "origin": "N/A",
                            "mangadot_url": f"https://mangadot.net/manga/{m_str}",
                            "user_uploads_url": f"https://mangadot.net/manga/{m_str}",
                            "groups": [],
                            "total_chapters": 0,
                            "uploaded_chapters": [],
                            "cover_url": "",
                            "username": "",
                            "last_uploaded_at": "Historical",
                        }
                    for k in ("title", "alt_titles", "origin", "cover_url", "mangadot_url", "user_uploads_url"):
                        val = metadata.get(k)
                        if not val:
                            continue
                        if k == "title" and val == "Unknown Title" and entry.get("title") and not str(entry["title"]).startswith("Manga #"):
                            continue
                        entry[k] = val
                    conn.execute(
                        "INSERT OR REPLACE INTO series (manga_id, data_json, last_uploaded_at) VALUES (?, ?, ?)",
                        (m_str, json.dumps(entry, ensure_ascii=False), str(entry.get("last_uploaded_at") or "")),
                    )
        finally:
            conn.close()


def get_all_tracked_series():
    db = load_db()
    series_map = dict(db.get("series", {}))
    uploaded = db.get("uploaded", {})

    for target_key, ch_list in uploaded.items():
        parts = target_key.split("|")
        if not parts:
            continue
        mid = parts[0].strip()
        if not mid:
            continue
        if mid not in series_map:
            series_map[mid] = {
                "manga_id": int(mid) if mid.isdigit() else mid,
                "title": f"Manga #{mid}",
                "alt_titles": [],
                "origin": "N/A",
                "mangadot_url": f"https://mangadot.net/manga/{mid}",
                "user_uploads_url": f"https://mangadot.net/manga/{mid}",
                "groups": [parts[3]] if len(parts) > 3 and parts[3] != "none" else [],
                "total_chapters": len(ch_list),
                "uploaded_chapters": [str(x) for x in ch_list],
                "cover_url": "",
                "username": "",
                "last_uploaded_at": "Historical",
            }
        else:
            ent = series_map[mid]
            existing_chs = set(str(x) for x in ent.get("uploaded_chapters", []))
            for c in ch_list:
                c_str = _chapter_number_key(c)
                if c_str and c_str not in existing_chs:
                    ent.setdefault("uploaded_chapters", []).append(c_str)
                    existing_chs.add(c_str)
            try:
                ent["uploaded_chapters"] = sorted(ent["uploaded_chapters"], key=lambda x: float(x))
            except (ValueError, TypeError):
                ent["uploaded_chapters"] = sorted(ent["uploaded_chapters"])
            ent["total_chapters"] = len(ent["uploaded_chapters"])

    return list(series_map.values())


# ==============================================================================
# PAUSED UPLOAD STATE (uploader_state.db)
# ==============================================================================

PAUSED_UPLOAD_SCHEMA_VERSION = 2


def _legacy_paused_path() -> Path:
    if Path(PAUSED_UPLOAD_PATH) != _DEFAULT_PAUSED_PATH_REF:
        return Path(PAUSED_UPLOAD_PATH)
    return Path(CACHE_DIR) / "paused_upload.json"


def _validate_paused_payload(data):
    if not isinstance(data, dict):
        return None
    if data.get("schema_version") != PAUSED_UPLOAD_SCHEMA_VERSION:
        logging.debug(
            "load_paused_upload: schema_version mismatch (found %r, expected %r); discarding.",
            data.get("schema_version"), PAUSED_UPLOAD_SCHEMA_VERSION,
        )
        return None
    if not isinstance(data.get("files"), list):
        return None
    if not isinstance(data.get("completed_files"), list):
        data["completed_files"] = []
    return data


# Each upload has a run id and saves its progress under it, so two windows (or two copies of
# the program) never touch each other's. While an upload is on a screen its run is claimed
# with a lock file, which Windows lets go of however the program ends.
FIRST_RUN = "first"
_claims = {}


def new_run() -> str:
    return uuid.uuid4().hex


def _claim_path(run) -> Path:
    return _effective_state_db_path("paused").parent / "running" / f"{run}.lock"


def claim_run(run):
    with _paused_upload_lock:
        if run in _claims:
            return
        try:
            handle = update_helper._try_lock(_claim_path(run))
        except OSError as e:
            logging.debug("claim_run: %s", e)
            return
        if handle is not None:
            _claims[run] = handle


def release_run(run):
    with _paused_upload_lock:
        handle = _claims.pop(run, None)
        if handle is not None:
            handle.close()
            try:
                _claim_path(run).unlink(missing_ok=True)
            except OSError:
                pass


def load_paused_upload(run=None, mine=()):
    """The saved upload of `run`. Without it the newest one that isn't on a screen
    somewhere; the runs in `mine` count as free. Its id is under "run"."""
    with _paused_upload_lock:
        try:
            found = _read_paused_uploads(run)
        except (OSError, sqlite3.DatabaseError) as e:
            logging.debug("load_paused_upload: %s", e)
            return None
        for data in found:
            if run is not None or data["run"] in mine or not update_helper._is_locked(_claim_path(data["run"])):
                return data
        return None


def _insert_paused(conn, run, paused_at, batch_config, files, completed_files):
    conn.execute(
        "INSERT OR REPLACE INTO paused_uploads "
        "(run, schema_version, paused_at, batch_config_json, files_json, completed_files_json) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            run, PAUSED_UPLOAD_SCHEMA_VERSION, paused_at,
            json.dumps(batch_config, default=str),
            json.dumps(files, default=str),
            json.dumps(_dedupe_by_filename(completed_files or []), default=str),
        ),
    )


def _read_paused_uploads(run=None) -> list[dict]:
    """The saved uploads, newest first. Raises when they can't be read."""
    with _state_lock:
        conn = open_sqlite(_effective_state_db_path("paused"))
        try:
            with conn:
                _ensure_state_schema(conn)
                lp = _legacy_paused_path()
                if not _state_flag(conn, "migrated:paused") and lp.is_file():
                    try:
                        raw = json.loads(lp.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        raw = None
                    _set_state_flag(conn, "migrated:paused")
                    valid = _validate_paused_payload(raw)
                    if valid is not None:
                        _insert_paused(conn, FIRST_RUN, float(valid.get("paused_at") or time.time()),
                                       valid.get("batch_config") or {}, valid.get("files") or [],
                                       valid.get("completed_files"))
                found = []
                for row in conn.execute(
                    "SELECT run, schema_version, paused_at, batch_config_json, files_json, completed_files_json "
                    "FROM paused_uploads WHERE ? IS NULL OR run = ? ORDER BY paused_at DESC", (run, run)
                ).fetchall():
                    try:
                        data = _validate_paused_payload({
                            "run": row[0],
                            "schema_version": row[1],
                            "paused_at": row[2],
                            "batch_config": json.loads(row[3]),
                            "files": json.loads(row[4]),
                            "completed_files": json.loads(row[5]),
                        })
                    except ValueError:
                        continue
                    if data is not None:
                        found.append(data)
                return found
        finally:
            conn.close()


def save_paused_upload(batch_config, files, completed_files=None, run=FIRST_RUN):
    with _paused_upload_lock:
        _save_paused_upload_unlocked(run, batch_config, files, completed_files)


def _dedupe_by_filename(file_dicts):
    seen = {}
    for f in file_dicts:
        seen[f["filename"]] = f
    return list(seen.values())


def _save_paused_upload_unlocked(run, batch_config, files, completed_files=None):
    state_db = _effective_state_db_path("paused")
    with _state_lock:
        try:
            conn = open_sqlite(state_db)
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("save_paused_upload: failed opening SQLite DB: %s", e)
            return
        try:
            with conn:
                _ensure_state_schema(conn)
                _insert_paused(conn, run, time.time(), batch_config, files, completed_files)
                _set_state_flag(conn, "migrated:paused")
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError) as e:
            logging.warning("save_paused_upload: failed to write %s: %s", state_db, e)
        finally:
            conn.close()


def update_paused_upload(mutate_files_fn, batch_config=None, mutate_completed_fn=None, run=FIRST_RUN):
    """Changes the saved upload of `run` in one step. A given `batch_config` replaces the saved one."""
    with _paused_upload_lock:
        try:
            existing = next(iter(_read_paused_uploads(run)), None)
        except (OSError, sqlite3.DatabaseError) as e:
            logging.warning("update_paused_upload: can't read the saved upload, so it was left alone: %s", e)
            return None
        current_files = existing["files"] if existing else []
        current_completed = existing["completed_files"] if existing else []
        if batch_config is None and existing:
            batch_config = existing["batch_config"]

        new_files = mutate_files_fn(current_files)
        new_completed = mutate_completed_fn(current_completed) if mutate_completed_fn else current_completed

        if not new_files and not new_completed:
            _clear_paused_upload_unlocked(run)
            return None
        if batch_config is None:
            logging.debug("update_paused_upload: no batch_config available; not saving.")
            return None

        _save_paused_upload_unlocked(run, batch_config, new_files, new_completed)
        return new_files


def clear_paused_upload(run=None):
    """Forgets the saved upload of `run`, or every one that isn't on a screen."""
    with _paused_upload_lock:
        _clear_paused_upload_unlocked(run)


def _clear_paused_upload_unlocked(run=None):
    state_db = _effective_state_db_path("paused")
    with _state_lock:
        try:
            conn = open_sqlite(state_db)
        except (OSError, sqlite3.DatabaseError):
            return
        try:
            with conn:
                _ensure_state_schema(conn)
                runs = [run] if run is not None else [
                    r for (r,) in conn.execute("SELECT run FROM paused_uploads").fetchall()
                    if not update_helper._is_locked(_claim_path(r))]
                conn.executemany("DELETE FROM paused_uploads WHERE run = ?", [(r,) for r in runs])
                _set_state_flag(conn, "migrated:paused")
        except sqlite3.DatabaseError as e:
            logging.debug("clear_paused_upload: failed to clear DB: %s", e)
        finally:
            conn.close()
