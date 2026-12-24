"""What the image compressor has saved so far, for its History window. Stays on this PC."""
import json
import logging
import threading
import time

from . import config as config_mod
from .util import atomic_write_bytes

logger = logging.getLogger(__name__)
_lock = threading.Lock()
MOST_ENTRIES = 5000


def _path():
    return config_mod.CACHE_DIR / "compressor_history.json"


def load() -> list[dict]:
    """The entries, oldest first: time, name, folder, before, after."""
    try:
        entries = json.loads(_path().read_text(encoding="utf-8"))
        return [e for e in entries if e["before"] >= e["after"] >= 0 and e["time"] and e["name"]]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError, KeyError):
        logger.info("the compressor's history can't be read", exc_info=True)
        return []


def _write(entries):
    atomic_write_bytes(_path(), json.dumps(entries[-MOST_ENTRIES:], ensure_ascii=False).encode("utf-8"))


def record(results):
    """Adds the files that got smaller. A file that was done before counts once, at the
    most it was ever saved."""
    new = {(str(r.source.parent), r.source.name, r.before): r.after
           for r in results if r.output is not None and r.after < r.before}
    if not new:
        return
    with _lock:
        entries = load()
        for entry in entries:
            after = new.pop((entry.get("folder", ""), entry["name"], entry["before"]), None)
            if after is not None:
                entry["after"] = min(entry["after"], after)
        now = int(time.time())
        entries += [{"time": now, "name": name, "folder": folder, "before": before, "after": after}
                    for (folder, name, before), after in new.items()]
        try:
            _write(entries)
        except OSError:
            logger.info("the compressor's history can't be saved", exc_info=True)


def clear():
    with _lock:
        _path().unlink(missing_ok=True)
