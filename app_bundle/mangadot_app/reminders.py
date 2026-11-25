"""Series reminders: "remind me daily at 18:00 to upload <series> from <link>".

Stored in the uploader's cache folder as ``series_reminders.json``:

    {"version": 1,
     "reminders": {
        "<id>": {
            "id": "<id>",                  # random hex, never reused
            "title": "Nano Machine",
            "manga_id": 123 | null,        # MangaDot series, when known
            "source_url": "https://...",   # where new chapters appear
            "enabled": true,
            "repeat": "daily" | "every_n_days" | "weekdays",
            "every_days": 2,               # used by every_n_days (1-30)
            "weekdays": [0, 3],            # used by weekdays (0 = Monday)
            "time": "18:00",               # local time, 24h
            "anchor": "2026-11-26",        # first day of an every_n_days cycle
            "created_slot": "2026-11-26T17:05",       # schedule set/changed; older slots never count
            "last_fired": "2026-11-26T18:00" | null,  # slot already notified
            "done_slot":  "2026-11-26T18:00" | null   # slot the user marked done
        }}}

The Universal Scraper reads and writes the same file (with its own code, it
never imports this module), so every write re-reads the file under a lock
file and changes only the reminders it means to change.

Times are local and naive (no time zone); a "slot" is one scheduled moment.
A reminder is *due* when its latest slot has passed and the user has not
marked that slot done. Slots missed while the app was closed collapse into
that one latest slot, so there is never a burst of old reminders.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

FILE_NAME = "series_reminders.json"
VERSION = 1
REPEATS = ("daily", "every_n_days", "weekdays")
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
SLOT_FORMAT = "%Y-%m-%dT%H:%M"
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_LOCK_STALE_S = 10.0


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
    for back in range(0, 32):                  # 31 days covers every repeat kind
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
    """A reminder created at 19:00 is not due for today's 18:00 slot."""
    created = _parse_slot(rem.get("created_slot"))
    return created is None or slot > created


def is_due(rem: dict, now: datetime) -> bool:
    """Its latest slot has passed and the user has not marked it done."""
    if not rem.get("enabled", True):
        return False
    slot = latest_slot(rem, now)
    if slot is None or not _after_creation(rem, slot):
        return False
    done = _parse_slot(rem.get("done_slot"))
    return done is None or done < slot


def needs_notification(rem: dict, now: datetime) -> bool:
    """Due, and nobody has notified about this slot yet."""
    if not is_due(rem, now):
        return False
    fired = _parse_slot(rem.get("last_fired"))
    return fired is None or fired < latest_slot(rem, now)


def describe(rem: dict) -> str:
    """'Daily at 18:00', 'Every 3 days at 09:30', 'Mon, Thu at 20:00'."""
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
# storage: re-read + change + atomic replace, under a lock file
# ---------------------------------------------------------------------------
def _empty() -> dict:
    return {"version": VERSION, "reminders": {}}


def load(path: Path | None = None) -> dict:
    """Never raises: a missing or damaged file is an empty store."""
    path = Path(path or default_path())
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty()
    except (OSError, ValueError) as e:
        logger.warning("reminders: could not read %s (%s); treating as empty", path, e)
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("reminders"), dict):
        return _empty()
    data["reminders"] = {k: v for k, v in data["reminders"].items() if isinstance(v, dict)}
    return data


def all_reminders(path: Path | None = None) -> list[dict]:
    rems = list(load(path)["reminders"].values())
    return sorted(rems, key=lambda r: str(r.get("title") or "").lower())


class _Lock:
    def __init__(self, path: Path):
        self.lock = path.with_name(path.name + ".lock")

    def __enter__(self):
        deadline = time.monotonic() + 5.0
        while True:
            try:
                fd = os.open(str(self.lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.lock.stat().st_mtime > _LOCK_STALE_S:
                        self.lock.unlink()          # left behind by a crash
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise TimeoutError("reminders file is busy")
                time.sleep(0.05)

    def __exit__(self, *exc):
        try:
            self.lock.unlink()
        except OSError:
            pass


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:                     # Windows: reader has it open
            time.sleep(0.05 * (attempt + 1))
    os.replace(tmp, path)


def _keep_damaged_copy(path: Path) -> None:
    """Before an unreadable file is overwritten, keep it next to the new one."""
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("reminders"), dict):
            return                                   # readable, just empty
    except FileNotFoundError:
        return
    except (OSError, ValueError):
        pass
    backup = path.with_name(f"{path.stem}.damaged-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")
    try:
        path.replace(backup)
        logger.warning("reminders: kept the unreadable file as %s", backup)
    except OSError as e:
        logger.warning("reminders: could not keep a copy of the unreadable file (%s)", e)


def update(change, path: Path | None = None):
    """Run change(data) on a fresh copy of the file and save it; returns
    whatever change returns."""
    path = Path(path or default_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    with _Lock(path):
        data = load(path)
        if path.exists() and not data["reminders"]:
            _keep_damaged_copy(path)
        result = change(data)
        data["version"] = VERSION
        _write(path, data)
        return result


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
    latest slot, and return them. Done under the lock, so when two apps
    check at the same moment only one of them gets each reminder."""
    def change(data):
        claimed = []
        for rem in data["reminders"].values():
            if needs_notification(rem, now):
                rem["last_fired"] = _slot_text(latest_slot(rem, now))
                claimed.append(dict(rem))
        return claimed
    path = Path(path or default_path())
    if not path.exists():
        return []
    return update(change, path)


def due_reminders(now: datetime, path: Path | None = None) -> list[dict]:
    return [r for r in all_reminders(path) if is_due(r, now)]
