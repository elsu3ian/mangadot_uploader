"""mangadot_app/tokens.py — Unlimited Named Upload-Token Store for MangaDot Uploader.

Manages an unlimited list of named MangaDot upload tokens (`mdot_...`) stored
atomically in `%LOCALAPPDATA%/MangaDotUploader/cache/upload_tokens.json` (or the
platform `config.CACHE_DIR` equivalent) under a `threading.RLock`.

Guarantees:
- Raw token secrets are NEVER returned by summary/list/sanitize helpers.
- Tokens are verified via `GET https://mangadot.net/api/profile` using Firefox
  Gecko User-Agent (`auth.validate_token`).
- Mode switching isolates credentials cleanly:
  - `apply_token_to_session(session, ...)` clears browser cookies and attaches
    `Authorization: Bearer <secret>` + Firefox Gecko UA.
  - `clear_bearer_from_session(session)` removes `Authorization` before browser
    cookie authentication.
"""

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from . import auth
from . import config as config_mod
from . import net
from . import secret_store
from . import util

logger = logging.getLogger(__name__)

_TOKENS_LOCK = threading.RLock()
TOKENS_SCHEMA_VERSION = 1


class TokensUnreadable(ValueError):
    """The saved tokens can't be read right now, so saving would throw them away."""

    def __init__(self):
        super().__init__("Your saved tokens can't be read right now, so nothing was changed. Try again in a moment.")


def get_tokens_path(custom_path: Optional[str] = None) -> Path:
    """Returns path to uploader_state.db (or custom_path when provided)."""
    if custom_path:
        return Path(custom_path)
    return config_mod.CACHE_DIR / "uploader_state.db"


def _token_store_coords(path: Optional[str] = None):
    """Return (namespace, legacy_json_path, db_path) for token persistence."""
    if path:
        p = Path(path)
        if p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            return "tokens", p.with_name("upload_tokens.json"), p
        ns = "tokens" if p.name == "upload_tokens.json" else f"tokens:{p.name}"
        return ns, p, p.with_name("uploader_state.db")
    cdir = Path(config_mod.CACHE_DIR)
    return "tokens", cdir / "upload_tokens.json", config_mod._effective_state_db_path("config")


def clean_token(token: Optional[str]) -> str:
    """Sanitizes a pasted upload token (strips quotes, whitespace, and Bearer prefix)."""
    return util.clean_token(token)


def mask_token(token: Optional[str]) -> str:
    """Masks an upload token for safe UI/log/sidebar display ('mdot_xxxx...yyyy')."""
    return util.mask_token(token)


def _next_token_id(tokens: Dict[str, Any]) -> str:
    idx = 1
    while f"tok_{idx}" in tokens:
        idx += 1
    return f"tok_{idx}"


def get_token_display_name(entry: Dict[str, Any]) -> str:
    """Returns user-facing label showing site token name + verified account (never raw secret)."""
    name = str(entry.get("name") or entry.get("label") or "Token").strip()
    username = entry.get("username")
    status = entry.get("status")
    if status == "invalid":
        return f"{name} (Invalid/Revoked)"
    if status == "cf_challenge":
        return f"{name} (CF Challenge)"
    if username:
        return f"{name} (@{username})"
    if status == "no_token":
        return "No Upload Token"
    return f"{name} ({status or 'Unverified'})"


def _normalize_token_entry(tid: str, raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    secret = clean_token(secret_store.unseal(str(raw.get("token") or "")))
    if not secret:
        return None
    if secret_store.is_foreign(secret):
        raw = {**raw, "status": "invalid", "status_message": "Saved on another PC or by another Windows user. Add it again."}
    name = str(raw.get("name") or raw.get("label") or "").strip()
    if not name:
        name = str(raw.get("username") or mask_token(secret) or tid)
    return {
        "id": str(raw.get("id") or tid),
        "name": name,
        "token": secret,
        "masked": mask_token(secret),
        "username": raw.get("username"),
        "user_id": raw.get("user_id"),
        "status": raw.get("status") or "unverified",
        "status_message": raw.get("status_message"),
        "added_at": float(raw.get("added_at") or 0.0),
        "last_verified": float(raw.get("last_verified") or 0.0),
    }


def sanitize_token_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Returns a UI/log-safe view of a token entry without the raw secret."""
    tid = str(entry.get("id") or "")
    name = str(entry.get("name") or entry.get("username") or tid)
    masked = entry.get("masked") or mask_token(entry.get("token"))
    return {
        "id": tid,
        "name": name,
        "masked": masked,
        "username": entry.get("username"),
        "user_id": entry.get("user_id"),
        "status": entry.get("status", "unverified"),
        "status_message": entry.get("status_message"),
        "display_name": get_token_display_name(entry),
        "added_at": float(entry.get("added_at") or 0.0),
        "last_verified": float(entry.get("last_verified") or 0.0),
    }


def _first_preferred_token_id(tokens: Dict[str, Dict[str, Any]]) -> str:
    for tid, t in tokens.items():
        if t.get("status") == "valid":
            return tid
    for tid in tokens:
        return tid
    return ""


def load_tokens(path: Optional[str] = None) -> Dict[str, Any]:
    """Loads persisted token registry with thread safety and schema normalization."""
    ns, legacy_json, db_path = _token_store_coords(path)
    with _TOKENS_LOCK:
        default_data: Dict[str, Any] = {
            "version": TOKENS_SCHEMA_VERSION,
            "active_token_id": "",
            "tokens": {},
        }
        try:
            raw_data = config_mod.read_state_dict(ns, legacy_json_path=legacy_json, db_path=db_path)
            if isinstance(raw_data, config_mod.Unread):
                return {**default_data, "unread": True}
            if not isinstance(raw_data, dict) or not raw_data:
                return default_data

            tokens_raw = raw_data.get("tokens")
            tokens: Dict[str, Dict[str, Any]] = {}
            if isinstance(tokens_raw, dict):
                for tid, entry in tokens_raw.items():
                    norm = _normalize_token_entry(str(tid), entry)
                    if norm:
                        tokens[norm["id"]] = norm
            elif isinstance(tokens_raw, list):
                for entry in tokens_raw:
                    if isinstance(entry, dict):
                        tid = str(entry.get("id") or _next_token_id(tokens))
                        norm = _normalize_token_entry(tid, entry)
                        if norm:
                            tokens[norm["id"]] = norm

            active_id = str(raw_data.get("active_token_id") or "").strip()
            if active_id not in tokens:
                active_id = _first_preferred_token_id(tokens)

            data = {
                "version": TOKENS_SCHEMA_VERSION,
                "active_token_id": active_id,
                "tokens": tokens,
            }
            stored = tokens_raw.values() if isinstance(tokens_raw, dict) else tokens_raw or ()
            if any(isinstance(e, dict) and e.get("token") and secret_store.seal(str(e["token"])) != e["token"] for e in stored):
                _seal_old_tokens(data, path, legacy_json, db_path)
            return data
        except Exception as e:
            logger.warning("Failed to read upload tokens from %s (%s); treating as empty", db_path, e)
            return default_data


def _seal_old_tokens(data, path, legacy_json, db_path):
    """Tokens that an older version saved as plain text. What it left behind goes too."""
    try:
        save_tokens(data, path=path)
        conn = config_mod.open_sqlite(db_path)
        try:
            conn.execute("VACUUM")          # deleted text stays in the file until it is rebuilt
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        old = json.loads(legacy_json.read_text(encoding="utf-8")).get("tokens") if legacy_json.is_file() else None
        if old:
            entries = old.values() if isinstance(old, dict) else old
            known = {t["token"] for t in data["tokens"].values()}
            if all(clean_token(e.get("token")) in known for e in entries):
                legacy_json.unlink()
    except Exception as e:
        logger.info("tokens: could not seal the saved tokens: %s", e)


def save_tokens(data: Dict[str, Any], path: Optional[str] = None) -> Path:
    """Persists upload token registry atomically to SQLite with RLock thread safety."""
    ns, _legacy_json, db_path = _token_store_coords(path)
    if data.get("unread"):
        raise TokensUnreadable
    with _TOKENS_LOCK:
        tokens_out: Dict[str, Dict[str, Any]] = {}
        for tid, entry in (data.get("tokens") or {}).items():
            norm = _normalize_token_entry(str(tid), entry)
            if norm:
                tokens_out[norm["id"]] = norm

        active_id = str(data.get("active_token_id") or "").strip()
        if active_id not in tokens_out:
            active_id = _first_preferred_token_id(tokens_out)

        clean_payload = {
            "version": TOKENS_SCHEMA_VERSION,
            "active_token_id": active_id,
            "tokens": {tid: {**t, "token": secret_store.seal(t["token"])} for tid, t in tokens_out.items()},
        }
        saved = config_mod.write_state_dict(ns, clean_payload, db_path=db_path)
        secret_store.only_for_owner(db_path)
        return saved


def get_active_token_id(path: Optional[str] = None) -> str:
    data = load_tokens(path=path)
    tokens = data.get("tokens", {})
    active = str(data.get("active_token_id") or "").strip()
    if active in tokens:
        return active
    return _first_preferred_token_id(tokens)


def set_active_token_id(token_id: str, path: Optional[str] = None) -> Dict[str, Any]:
    tid = str(token_id or "").strip()
    with _TOKENS_LOCK:
        data = load_tokens(path=path)
        tokens = data.get("tokens", {})
        if tid and tid not in tokens:
            raise ValueError(f"Unknown upload token ID: {tid!r}")
        data["active_token_id"] = tid
        save_tokens(data, path=path)
        return data


def _apply_probe_result(entry: Dict[str, Any], username, user_id, reason: str, status_code: int) -> Dict[str, Any]:
    entry["last_verified"] = time.time()
    if username and user_id is not None:
        entry["username"] = username
        entry["user_id"] = user_id
        entry["status"] = "valid"
        entry["status_message"] = f"Authenticated as {username} (ID: {user_id})"
    elif (status_code == 403 and (not reason or "Cloudflare" in reason or "Cf-Mitigated" in reason)) or (reason and "Cloudflare" in reason):
        entry["status"] = "cf_challenge"
        entry["status_message"] = reason or "Cloudflare challenge (HTTP 403)"
    elif status_code in (401, 403) or (reason and "401" in reason):
        entry["status"] = "invalid"
        entry["status_message"] = reason or f"Upload token invalid or rejected (HTTP {status_code or 401})"
    else:
        entry["status"] = "error"
        entry["status_message"] = reason or "Verification failed"
    return entry


def add_token(
    name: str,
    raw_token: str,
    verify: bool = True,
    path: Optional[str] = None,
    session: Optional[requests.Session] = None,
    make_active: bool = False,
    proxies: Optional[Dict[str, str]] = None,
    proxy_verify: bool = True,
    debug_enabled: bool = False,
) -> Dict[str, Any]:
    """Adds (or updates by matching secret) a named upload token. Unlimited count."""
    secret = clean_token(raw_token)
    if not secret:
        raise ValueError("Upload token cannot be empty.")
    clean_name = str(name or "").strip()

    probe_res = None
    if verify:
        probe_res = auth.validate_token(
            secret, session=session, proxies=proxies, verify=proxy_verify, debug_enabled=debug_enabled
        )

    with _TOKENS_LOCK:
        data = load_tokens(path=path)
        tokens = data.setdefault("tokens", {})

        existing_id = None
        for tid, existing in tokens.items():
            if existing.get("token") == secret:
                existing_id = tid
                break

        tid = existing_id or _next_token_id(tokens)
        prev = tokens.get(tid, {})
        now = time.time()
        entry = {
            "id": tid,
            "name": clean_name or prev.get("name") or "",
            "token": secret,
            "masked": mask_token(secret),
            "username": prev.get("username"),
            "user_id": prev.get("user_id"),
            "status": prev.get("status", "unverified"),
            "status_message": prev.get("status_message"),
            "added_at": float(prev.get("added_at") or now),
            "last_verified": float(prev.get("last_verified") or 0.0),
        }
        if probe_res is not None:
            uname, uid, reason, code = probe_res
            _apply_probe_result(entry, uname, uid, reason, code)
        if not entry["name"]:
            entry["name"] = str(entry.get("username") or entry["masked"] or tid)

        tokens[tid] = entry
        if make_active or not data.get("active_token_id") or data["active_token_id"] not in tokens:
            data["active_token_id"] = tid
        save_tokens(data, path=path)
        return sanitize_token_entry(entry)


def rename_token(token_id: str, new_name: str, path: Optional[str] = None) -> Dict[str, Any]:
    tid = str(token_id or "").strip()
    clean_name = str(new_name or "").strip()
    if not clean_name:
        raise ValueError("Token name cannot be empty.")
    with _TOKENS_LOCK:
        data = load_tokens(path=path)
        tokens = data.get("tokens", {})
        if tid not in tokens:
            raise ValueError(f"Unknown upload token ID: {tid!r}")
        tokens[tid]["name"] = clean_name
        save_tokens(data, path=path)
        return sanitize_token_entry(tokens[tid])


def remove_token(token_id: str, path: Optional[str] = None) -> Dict[str, Any]:
    tid = str(token_id or "").strip()
    with _TOKENS_LOCK:
        data = load_tokens(path=path)
        tokens = data.get("tokens", {})
        if tid not in tokens:
            raise ValueError(f"Unknown upload token ID: {tid!r}")
        removed = tokens.pop(tid)
        if data.get("active_token_id") == tid:
            data["active_token_id"] = _first_preferred_token_id(tokens)
        save_tokens(data, path=path)
        return sanitize_token_entry(removed)


def verify_token(
    token_id: Optional[str] = None,
    path: Optional[str] = None,
    session: Optional[requests.Session] = None,
    proxies: Optional[Dict[str, str]] = None,
    verify: bool = True,
    debug_enabled: bool = False,
) -> Dict[str, Any]:
    """Re-validates a stored token (or active token) via GET /api/profile and persists status."""
    data = load_tokens(path=path)
    tokens = data.get("tokens", {})
    tid = str(token_id or "").strip() or get_active_token_id(path=path)
    entry = tokens.get(tid)
    if not entry:
        raise ValueError(f"Unknown upload token ID: {tid!r}")

    uname, uid, reason, code = auth.validate_token(
        entry["token"], session=session, proxies=proxies, verify=verify, debug_enabled=debug_enabled
    )
    with _TOKENS_LOCK:
        fresh = load_tokens(path=path)
        target = fresh.get("tokens", {}).get(tid)
        if not target:
            raise ValueError(f"Unknown upload token ID: {tid!r}")
        _apply_probe_result(target, uname, uid, reason, code)
        save_tokens(fresh, path=path)
        return sanitize_token_entry(target)


def verify_all_tokens(path: Optional[str] = None, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    data = load_tokens(path=path)
    for tid in list(data.get("tokens", {}).keys()):
        try:
            verify_token(tid, path=path, session=session)
        except Exception as e:
            logger.warning("Failed verifying token %s: %s", tid, e)
    return load_tokens(path=path)


def mark_token_status(
    token_id: str,
    status: str,
    status_message: Optional[str] = None,
    path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    tid = str(token_id or "").strip()
    if not tid:
        return None
    with _TOKENS_LOCK:
        data = load_tokens(path=path)
        entry = data.get("tokens", {}).get(tid)
        if not entry:
            return None
        entry["status"] = status
        if status_message is not None:
            entry["status_message"] = util.redact_tokens(status_message)
        entry["last_verified"] = time.time()
        save_tokens(data, path=path)
        return sanitize_token_entry(entry)


def mark_session_token_status(
    session: Optional[requests.Session],
    status: str,
    status_message: Optional[str] = None,
    path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Finds the token matching `session`'s Bearer Authorization header (falling back
    to active_token_id) and marks its persisted status."""
    if session is None:
        return None
    auth_hdr = str(session.headers.get("Authorization") or "").strip()
    if not auth_hdr.lower().startswith("bearer "):
        return None
    secret = clean_token(auth_hdr)
    if not secret:
        return None
    with _TOKENS_LOCK:
        data = load_tokens(path=path)
        for tid, entry in data.get("tokens", {}).items():
            if entry.get("token") == secret:
                return mark_token_status(tid, status, status_message, path=path)
        active_id = get_active_token_id(path=path)
        if active_id:
            return mark_token_status(active_id, status, status_message, path=path)
    return None


def get_token(token_id: Optional[str] = None, path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Returns internal token record (including 'token' secret) or None."""
    data = load_tokens(path=path)
    tokens = data.get("tokens", {})
    tid = str(token_id or "").strip() or get_active_token_id(path=path)
    entry = tokens.get(tid)
    return dict(entry) if entry else None


def get_active_token(path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    return get_token(token_id=None, path=path)


def get_token_secret(token_id: Optional[str] = None, path: Optional[str] = None) -> Optional[str]:
    entry = get_token(token_id=token_id, path=path)
    return entry.get("token") if entry else None


def list_tokens(path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Returns sanitized list of all stored upload tokens (raw secrets never exposed)."""
    data = load_tokens(path=path)
    return [sanitize_token_entry(entry) for entry in data.get("tokens", {}).values()]


def clear_bearer_from_session(session: Optional[requests.Session]) -> None:
    """Removes Bearer Authorization header when switching a session to browser cookie mode."""
    if session is None:
        return
    session.headers.pop("Authorization", None)


def apply_token_to_session(
    session: requests.Session,
    token_id: Optional[str] = None,
    path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Isolates session for Bearer Upload Token mode: clears browser cookies,
    sets Firefox Gecko UA + Accept, and attaches `Authorization: Bearer <secret>`.
    Returns sanitized token entry or None if no token is available.
    """
    entry = get_token(token_id=token_id, path=path)
    if not entry or not entry.get("token"):
        return None
    session.cookies.clear()
    ua = net.get_dynamic_user_agent("firefox") or net.DEFAULT_USER_AGENTS["firefox"]
    session.headers.update({
        "Authorization": f"Bearer {entry['token']}",
        "User-Agent": ua,
        "Accept": "application/json, text/plain, */*",
        "Origin": net.BASE_URL,
        "Referer": f"{net.BASE_URL}/",
    })
    return sanitize_token_entry(entry)


def build_active_token_session(
    proxy_url: Optional[str] = None,
    proxy_no_verify: bool = False,
    debug_enabled: bool = False,
    token_id: Optional[str] = None,
    path: Optional[str] = None,
):
    """Creates a base MangaDot Session with the active Upload Token applied.

    Returns ``(session, sanitized_token_entry)`` when a token secret exists,
    or ``(None, None)`` when no Upload Token is configured.
    """
    entry = get_token(token_id=token_id, path=path)
    if not entry or not entry.get("token"):
        return None, None
    sess = net.create_base_session(
        proxy_url=proxy_url,
        proxy_no_verify=proxy_no_verify,
        debug_enabled=debug_enabled,
    )
    info = apply_token_to_session(sess, token_id=entry["id"], path=path)
    return sess, info
