"""Series reminders: "remind me daily at 18:00 to upload <series> from <link>".

Stored in the uploader's cache folder as ``series_reminders.db`` (SQLite WAL),
with automatic one-time migration from legacy ``series_reminders.json``.

The Universal Scraper reads and writes the same SQLite database (with its own
copy of this module, never importing from ``uploader/``) using ``BEGIN IMMEDIATE``
transactions so concurrent claims never double-notify.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

FILE_NAME = "series_reminders.db"
LEGACY_JSON_NAME = "series_reminders.json"
VERSION = 1
REPEATS = ("daily", "every_n_days", "weekdays")
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
SLOT_FORMAT = "%Y-%m-%dT%H:%M"
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_SQLITE_MAGIC = b"SQLite format 3\x00"


def default_path() -> Path:
    from . import config as config_mod     # resolved at call time (tests redirect LOCALAPPDATA)
    return Path(config_mod.CACHE_DIR) / FILE_NAME


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------
def parse_time(text) -> tuple[int, int] | None:
    m = _TIME_RE.match(str(text or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def is_valid_url(url) -> bool:
    from urllib.parse import urlparse
    u = str(url or "").strip()
    if not u or any(c.isspace() for c in u):
        return False
    parts = urlparse(u)
    return parts.scheme.lower() in ("http", "https") and "." in parts.netloc


def validation_error(rem: dict) -> str:
    """'' when the reminder can be saved, else a plain-language reason."""
    if not str(rem.get("title") or "").strip():
        return "Give the reminder a series name."
    if not is_valid_url(rem.get("source_url")):
        return "The source link must start with http:// or https://."
    if rem.get("repeat") not in REPEATS:
        return "Pick how often to be reminded."
    if parse_time(rem.get("time")) is None:
        return "The time must look like 18:00."
    if rem.get("repeat") == "every_n_days":
        try:
            n = int(rem.get("every_days"))
        except (TypeError, ValueError):
            n = 0
        if not 1 <= n <= 30:
            return "'Every N days' must be between 1 and 30."
    if rem.get("repeat") == "weekdays" and not _weekdays(rem):
        return "Pick at least one weekday."
    return ""


def _weekdays(rem: dict) -> list[int]:
    out = []
    for d in rem.get("weekdays") or []:
        try:
            d = int(d)
        except (TypeError, ValueError):
            continue
        if 0 <= d <= 6 and d not in out:
            out.append(d)
    return sorted(out)


def _anchor(rem: dict) -> date | None:
    try:
        return date.fromisoformat(str(rem.get("anchor") or ""))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# schedule (pure; `now` is always passed in)
# ---------------------------------------------------------------------------
def _day_matches(rem: dict, day: date) -> bool:
    repeat = rem.get("repeat")
    if repeat == "daily":
        return True
    if repeat == "weekdays":
        return day.weekday() in _weekdays(rem)
    if repeat == "every_n_days":
        anchor = _anchor(rem)
        try:
            n = max(1, int(rem.get("every_days") or 1))
        except (TypeError, ValueError):
            n = 1
        if anchor is None or day < anchor:
            return False
        return (day - anchor).days % n == 0
    return False


def latest_slot(rem: dict, now: datetime) -> datetime | None:
    """The most recent scheduled moment at or before `now`, or None."""
    hm = parse_time(rem.get("time"))
    if hm is None or rem.get("repeat") not in REPEATS:
        return None
    for back in range(0, 32):
        day = (now - timedelta(days=back)).date()
        if _day_matches(rem, day):
            slot = datetime(day.year, day.month, day.day, hm[0], hm[1])
            if slot <= now:
                return slot
    return None


def next_slot(rem: dict, now: datetime) -> datetime | None:
    """The first scheduled moment after `now`, or None."""
    hm = parse_time(rem.get("time"))
    if hm is None or rem.get("repeat") not in REPEATS:
        return None
    for ahead in range(0, 32):
        day = (now + timedelta(days=ahead)).date()
        if _day_matches(rem, day):
            slot = datetime(day.year, day.month, day.day, hm[0], hm[1])
            if slot > now:
                return slot
    return None


def _slot_text(slot: datetime | None) -> str | None:
    return slot.strftime(SLOT_FORMAT) if slot else None


def _parse_slot(text) -> datetime | None:
    try:
        return datetime.strptime(str(text or ""), SLOT_FORMAT)
    except ValueError:
        return None


def _after_creation(rem: dict, slot: datetime) -> bool:
    created = _parse_slot(rem.get("created_slot"))
    return created is None or slot > created


def is_due(rem: dict, now: datetime) -> bool:
    if not rem.get("enabled", True):
        return False
    slot = latest_slot(rem, now)
    if slot is None or not _after_creation(rem, slot):
        return False
    done = _parse_slot(rem.get("done_slot"))
    return done is None or done < slot


def needs_notification(rem: dict, now: datetime) -> bool:
    if not is_due(rem, now):
        return False
    fired = _parse_slot(rem.get("last_fired"))
    return fired is None or fired < latest_slot(rem, now)


def describe(rem: dict) -> str:
    t = str(rem.get("time") or "")
    repeat = rem.get("repeat")
    if repeat == "daily":
        return f"Daily at {t}"
    if repeat == "every_n_days":
        n = rem.get("every_days") or 1
        return f"Every {n} days at {t}" if str(n) != "1" else f"Daily at {t}"
    if repeat == "weekdays":
        days = ", ".join(WEEKDAY_NAMES[d] for d in _weekdays(rem)) or "No days"
        return f"{days} at {t}"
    return "Not scheduled"


def new_reminder(title="", source_url="", manga_id=None, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    return {
        "id": uuid.uuid4().hex[:12],
        "title": title or "",
        "manga_id": manga_id,
        "source_url": source_url or "",
        "enabled": True,
        "repeat": "daily",
        "every_days": 2,
        "weekdays": [now.weekday()],
        "time": "18:00",
        "anchor": now.date().isoformat(),
        "created_slot": _slot_text(now.replace(second=0, microsecond=0)),
        "last_fired": None,
        "done_slot": None,
    }


# ---------------------------------------------------------------------------
# storage: SQLite WAL + BEGIN IMMEDIATE transactions, plus 1-time JSON import
# ---------------------------------------------------------------------------
def _empty() -> dict:
    return {"version": VERSION, "reminders": {}}


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == _SQLITE_MAGIC
    except OSError:
        return False


def _read_legacy_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning("reminders: could not read %s (%s); treating as empty", path, e)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("reminders"), dict):
        return None
    clean = {k: v for k, v in data["reminders"].items() if isinstance(v, dict)}
    return {"version": VERSION, "reminders": clean}


def _keep_damaged_copy(path: Path) -> None:
    backup = path.with_name(f"{path.stem}.damaged-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")
    try:
        path.replace(backup)
        logger.warning("reminders: kept the unreadable file as %s", backup)
    except OSError as e:
        logger.warning("reminders: could not keep a copy of the unreadable file (%s)", e)


def _open_conn(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS reminders ("
        "id TEXT PRIMARY KEY, "
        "data_json TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta ("
        "key TEXT PRIMARY KEY, "
        "value_json TEXT NOT NULL)"
    )


def _begin_immediate(conn: sqlite3.Connection) -> None:
    deadline = time.monotonic() + 8.0
    while True:
        try:
            conn.execute("BEGIN IMMEDIATE")
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e).lower() and "busy" not in str(e).lower():
                raise
            if time.monotonic() > deadline:
                raise TimeoutError("reminders database is busy") from e
            time.sleep(0.02)


def _read_dict_from_conn(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT id, data_json FROM reminders").fetchall()
    out = {}
    for rid, rjson in rows:
        try:
            rec = json.loads(rjson)
            if isinstance(rec, dict):
                out[str(rid)] = rec
        except ValueError:
            continue
    return {"version": VERSION, "reminders": out}


def _maybe_import_legacy_tx(conn: sqlite3.Connection, path: Path) -> None:
    done = conn.execute("SELECT value_json FROM meta WHERE key = 'migrated_json'").fetchone()
    if done is not None:
        return
    legacy = path.with_name(LEGACY_JSON_NAME)
    if legacy != path and legacy.is_file():
        parsed = _read_legacy_json(legacy)
        if parsed and parsed["reminders"]:
            conn.executemany(
                "INSERT OR IGNORE INTO reminders (id, data_json) VALUES (?, ?)",
                [(rid, json.dumps(rem, ensure_ascii=False)) for rid, rem in parsed["reminders"].items()],
            )
    conn.execute("INSERT OR REPLACE INTO meta (key, value_json) VALUES ('migrated_json', '1')")


def load(path: Path | None = None) -> dict:
    """Never raises: a missing or damaged store returns an empty dict."""
    path = Path(path or default_path())
    if path.is_file() and not _is_sqlite(path):
        parsed = _read_legacy_json(path)
        return parsed if parsed is not None else _empty()
    if not path.is_file():
        legacy = path.with_name(LEGACY_JSON_NAME)
        if legacy.is_file():
            parsed = _read_legacy_json(legacy)
            return parsed if parsed is not None else _empty()
        return _empty()
    try:
        conn = _open_conn(path)
    except (OSError, sqlite3.DatabaseError) as e:
        logger.warning("reminders: could not open %s (%s); treating as empty", path, e)
        return _empty()
    try:
        _ensure_schema(conn)
        return _read_dict_from_conn(conn)
    except sqlite3.DatabaseError as e:
        logger.warning("reminders: could not read %s (%s); treating as empty", path, e)
        return _empty()
    finally:
        conn.close()


def all_reminders(path: Path | None = None) -> list[dict]:
    rems = list(load(path)["reminders"].values())
    return sorted(rems, key=lambda r: str(r.get("title") or "").lower())


def update(change, path: Path | None = None):
    """Run change(data) atomically inside a BEGIN IMMEDIATE SQLite transaction."""
    path = Path(path or default_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    seed_from_inline = None
    if path.is_file() and not _is_sqlite(path):
        seed_from_inline = _read_legacy_json(path)
        if seed_from_inline is None:
            _keep_damaged_copy(path)
        else:
            path.unlink(missing_ok=True)

    conn = _open_conn(path)
    try:
        _ensure_schema(conn)
        _begin_immediate(conn)
        try:
            if seed_from_inline is not None and seed_from_inline["reminders"]:
                conn.executemany(
                    "INSERT OR IGNORE INTO reminders (id, data_json) VALUES (?, ?)",
                    [(rid, json.dumps(rem, ensure_ascii=False)) for rid, rem in seed_from_inline["reminders"].items()],
                )
            _maybe_import_legacy_tx(conn, path)
            data = _read_dict_from_conn(conn)
            result = change(data)
            conn.execute("DELETE FROM reminders")
            rems = data.get("reminders") or {}
            if rems:
                conn.executemany(
                    "INSERT OR REPLACE INTO reminders (id, data_json) VALUES (?, ?)",
                    [(str(k), json.dumps(v, ensure_ascii=False)) for k, v in rems.items() if isinstance(v, dict)],
                )
            conn.execute("COMMIT")
            return result
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.DatabaseError:
                pass
            raise
    finally:
        conn.close()


_SCHEDULE_KEYS = ("repeat", "every_days", "weekdays", "time", "anchor", "enabled")


def save_reminder(rem: dict, path: Path | None = None, now: datetime | None = None) -> dict:
    """Add or replace one reminder. A new reminder, or a changed schedule,
    only counts slots from `now` on - it is never instantly 'due'."""
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    err = validation_error(rem)
    if err:
        raise ValueError(err)
    rem = dict(rem)
    rem["source_url"] = str(rem["source_url"]).strip()
    rem["title"] = str(rem["title"]).strip()
    rem["weekdays"] = _weekdays(rem)

    def change(data):
        old = data["reminders"].get(rem["id"])
        if old is None or any(old.get(k) != rem.get(k) for k in _SCHEDULE_KEYS):
            rem["created_slot"] = _slot_text(now)
        else:
            rem["created_slot"] = old.get("created_slot", rem.get("created_slot"))
        if old is not None:                      # keep what the other app may have written
            rem["last_fired"] = old.get("last_fired")
            rem["done_slot"] = old.get("done_slot")
        data["reminders"][rem["id"]] = rem
        return rem

    return update(change, path)


def delete_reminder(rem_id: str, path: Path | None = None) -> bool:
    return update(lambda data: data["reminders"].pop(rem_id, None) is not None, path)


def mark_done(rem_id: str, now: datetime, path: Path | None = None) -> bool:
    def change(data):
        rem = data["reminders"].get(rem_id)
        slot = latest_slot(rem, now) if rem else None
        if slot is None:
            return False
        rem["done_slot"] = _slot_text(slot)
        if not rem.get("last_fired") or _parse_slot(rem["last_fired"]) < slot:
            rem["last_fired"] = rem["done_slot"]     # nothing left to notify
        return True
    return update(change, path)


def claim_notifications(now: datetime, path: Path | None = None) -> list[dict]:
    """Mark every reminder that needs a notification as notified for its
    latest slot, and return them under an exclusive SQLite write lock."""
    def change(data):
        claimed = []
        for rem in data["reminders"].values():
            if needs_notification(rem, now):
                rem["last_fired"] = _slot_text(latest_slot(rem, now))
                claimed.append(dict(rem))
        return claimed
    path = Path(path or default_path())
    if not path.exists() and not path.with_name(LEGACY_JSON_NAME).exists():
        return []
    return update(change, path)


def due_reminders(now: datetime, path: Path | None = None) -> list[dict]:
    return [r for r in all_reminders(path) if is_due(r, now)]
