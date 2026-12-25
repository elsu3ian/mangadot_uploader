"""TUS resumable-upload protocol client, plus MangaDot's batch init/complete
wrapper around it and the concurrent multi-file upload orchestrator.
"""
import io
import os
import re
import json
import time
import math
import random
import datetime
import logging
import queue
import zipfile
import threading
import concurrent.futures

import requests
from requests.adapters import HTTPAdapter
from urllib.parse import urljoin

from . import parser as parser_mod
from . import compressor
from . import util
from . import config as config_mod
from . import net

BASE_URL             = "https://mangadot.net"
TUS_ENDPOINT         = f"{BASE_URL}/api/tus/"
BATCH_INIT_ENDPOINT  = f"{BASE_URL}/api/uploads/batch/init"

MAX_BATCH_SIZE       = 100
MAX_RETRIES          = 3
MAX_INIT_RETRIES     = 5
MAX_COMPLETE_AUTH_RETRIES = 2
RETRY_DELAY          = 5
VERIFY_POLL_SECONDS  = 2.0
_VERIFY_CONCURRENCY  = 5
_VERIFY_SEM_WAIT     = 1
RETRYABLE_STATUSES   = [429, 500, 502, 503, 504, 524]
FATAL_SIZE_STATUSES  = [413, 415]
MAX_VERIFY_SECONDS   = 60

# Cross-worker / cross-thread batch completion pacing to eliminate MangaDot HTTP 429 rate limits
_BATCH_COMPLETE_LOCK = threading.Lock()
_LAST_BATCH_COMPLETE_TIME = 0.0
_BATCH_COMPLETE_MIN_INTERVAL = 2.5  # Enforce minimum 2.5 seconds between completion calls


def _pace_batch_complete(abort_event=None) -> bool:
    """Paces batch completion calls across all workers/threads.
    Ensures that consecutive POST /api/uploads/batch/{id}/complete requests
    have at least _BATCH_COMPLETE_MIN_INTERVAL (2.5s) between them, preventing
    MangaDot HTTP 429 rate limits during concurrent uploads.
    Returns False if abort_event is set during pacing, True otherwise."""
    global _LAST_BATCH_COMPLETE_TIME
    with _BATCH_COMPLETE_LOCK:
        now = time.time()
        elapsed = now - _LAST_BATCH_COMPLETE_TIME
        if elapsed < _BATCH_COMPLETE_MIN_INTERVAL:
            wait_time = _BATCH_COMPLETE_MIN_INTERVAL - elapsed
            if abort_event is not None:
                if not _interruptible_sleep(wait_time, abort_event):
                    return False
            else:
                time.sleep(wait_time)
        _LAST_BATCH_COMPLETE_TIME = time.time()
        return True


class _BatchCompleteTask:
    __slots__ = (
        "batch_id", "cookies", "headers", "proxies", "verify",
        "abort_event", "on_batch_event", "completed_event",
    )

    def __init__(self, batch_id, cookies, headers, proxies, verify, abort_event, on_batch_event):
        self.batch_id = batch_id
        self.cookies = cookies
        self.headers = headers
        self.proxies = proxies
        self.verify = verify
        self.abort_event = abort_event
        self.on_batch_event = on_batch_event
        self.completed_event = threading.Event()


_BATCH_COMPLETE_QUEUE = queue.Queue()
_BATCH_COMPLETE_DAEMON_THREAD = None
_BATCH_COMPLETE_DAEMON_LOCK = threading.Lock()


def _batch_complete_daemon():
    """Single centralized background worker that drains completed upload batches.

    Serializes all POST /api/uploads/batch/{id}/complete requests so concurrent
    chunks cannot trip MangaDot's write rate limit, and sends an explicit empty
    JSON body (`json={}`) so proxies/servers never reject it with HTTP 411.
    """
    MAX_COMPLETE_RETRIES = 5
    while True:
        try:
            task = _BATCH_COMPLETE_QUEUE.get(timeout=60.0)
        except queue.Empty:
            continue

        if task is None:
            _BATCH_COMPLETE_QUEUE.task_done()
            break

        if task.abort_event is not None and task.abort_event.is_set():
            task.completed_event.set()
            _BATCH_COMPLETE_QUEUE.task_done()
            continue

        try:
            for comp_attempt in range(MAX_COMPLETE_RETRIES):
                if task.abort_event is not None and task.abort_event.is_set():
                    break
                if not _pace_batch_complete(task.abort_event):
                    break

                comp_res = None
                try:
                    if not net.WRITE_LIMITER.acquire(task.abort_event):
                        break
                    with requests.Session() as s:
                        s.cookies.update(task.cookies)
                        s.headers.update(task.headers)
                        if task.proxies:
                            s.proxies.update(task.proxies)
                        s.verify = task.verify
                        s.headers.pop("Content-Length", None)
                        comp_res = s.post(
                            f"{BASE_URL}/api/uploads/batch/{task.batch_id}/complete",
                            json={},
                            timeout=(10, 30),
                        )
                        if comp_res.status_code == 403 and csrf_origin_retry(comp_res, s):
                            if not net.WRITE_LIMITER.acquire(task.abort_event):
                                break
                            comp_res = s.post(
                                f"{BASE_URL}/api/uploads/batch/{task.batch_id}/complete",
                                json={},
                                timeout=(10, 30),
                            )

                    if comp_res.status_code in (401, 403):
                        code, detail = net.extract_problem_details(comp_res)
                        if comp_attempt < MAX_COMPLETE_AUTH_RETRIES and (comp_res.status_code == 401 or code in (None, "", "auth_required")):
                            # Often a passing edge refusal: dropping it would leave the uploaded batch unfinished.
                            if not _interruptible_sleep(_compute_retry_delay(comp_res, comp_attempt), task.abort_event):
                                break
                            continue
                        logging.warning(
                            "Batch %s complete returned HTTP %d%s — dropping.",
                            task.batch_id,
                            comp_res.status_code,
                            f" ({code}: {detail[:80]})" if code else " (session expired / forbidden)",
                        )
                        break
                    comp_res.raise_for_status()
                    logging.debug("Batch %s completion housekeeping succeeded.", task.batch_id)
                    break
                except requests.exceptions.RequestException as e:
                    resp = e.response if hasattr(e, "response") and e.response is not None else comp_res
                    retryable = (
                        resp is None
                        or resp.status_code in RETRYABLE_STATUSES
                        or resp.status_code >= 500
                    )
                    if retryable and comp_attempt < MAX_COMPLETE_RETRIES - 1:
                        delay = _compute_retry_delay(resp, comp_attempt)
                        if resp is not None and resp.status_code == 429:
                            delay = max(delay, 30.0)
                        logging.warning(
                            "Batch complete hit rate limit/error (%s). Retrying in %.1fs (Attempt %d/%d)...",
                            e, delay, comp_attempt + 1, MAX_COMPLETE_RETRIES,
                        )
                        if task.abort_event is not None:
                            if not _interruptible_sleep(delay, task.abort_event):
                                break
                        else:
                            time.sleep(delay)
                    else:
                        if task.on_batch_event:
                            try:
                                task.on_batch_event("batch_complete_failed", batch_id=task.batch_id, error=str(e))
                            except Exception:
                                pass
                        logging.warning(
                            "Batch %s complete call failed (%s): %s",
                            task.batch_id,
                            f"after {comp_attempt + 1} attempt(s)" if retryable else "non-retryable error",
                            e,
                        )
                        break
        except Exception:                       # the next batches still need this worker
            logging.exception("Batch %s complete call failed", task.batch_id)
        finally:
            task.completed_event.set()
            _BATCH_COMPLETE_QUEUE.task_done()


def _enqueue_batch_complete(batch_id, cookies_snap, headers_snap=None, proxies_snap=None,
                            verify_opt=True, abort_event=None, on_batch_event=None):
    """Enqueues a batch for serialized asynchronous completion via the daemon worker.

    Returns the task's threading.Event so callers can optionally wait for it at
    the end of a run without blocking between chunks.
    """
    global _BATCH_COMPLETE_DAEMON_THREAD
    if hasattr(cookies_snap, "cookies") and hasattr(cookies_snap, "headers"):
        session = cookies_snap
        cookies_snap = session.cookies.copy()
        headers_snap = dict(session.headers)
        proxies_snap = dict(session.proxies) if getattr(session, "proxies", None) else {}
        verify_opt = getattr(session, "verify", True)

    task = _BatchCompleteTask(
        batch_id,
        cookies_snap if cookies_snap is not None else {},
        headers_snap or {},
        proxies_snap or {},
        verify_opt,
        abort_event,
        on_batch_event,
    )
    _BATCH_COMPLETE_QUEUE.put(task)
    with _BATCH_COMPLETE_DAEMON_LOCK:
        if _BATCH_COMPLETE_DAEMON_THREAD is None or not _BATCH_COMPLETE_DAEMON_THREAD.is_alive():
            _BATCH_COMPLETE_DAEMON_THREAD = threading.Thread(
                target=_batch_complete_daemon,
                daemon=True,
                name="MangaDot-BatchCompleteDaemon",
            )
            _BATCH_COMPLETE_DAEMON_THREAD.start()
    return task.completed_event

class _ChunkStream(io.BytesIO):
    """Wraps bytes payload with length and tracks bytes read to report real-time progress."""
    def __init__(self, data: bytes, on_bytes_read=None):
        super().__init__(data)
        self._total = len(data)
        self._on_bytes = on_bytes_read
        self._read_so_far = 0

    def __len__(self):
        return self._total

    def read(self, size=-1):
        d = super().read(size)
        if d:
            self._read_so_far += len(d)
            if self._on_bytes:
                self._on_bytes(self._read_so_far)
        return d


from .net import ApiProblemError, SessionExpiredError, csrf_origin_retry, raise_for_auth_or_problem


class BatchInitError(Exception):
    pass


class FileControl:
    """Per-file pause/cancel switches, layered on top of (never
    replacing) the existing batch-wide abort_event/pause_event.

    Every existing abort_event.is_set() / pause_event.is_set() check
    site in upload_file_tus continues to work unchanged - a batch
    pause/cancel still stops everything, exactly as before. This class
    adds an *additional*, independent per-file signal that a caller
    (typically the GUI, via a right-click "Pause"/"Cancel" on one row)
    can set without touching any other file's transfer.

    is_paused() / is_cancelled() are the OR of "this file's own event"
    and "the batch-wide event" - so call sites that already check e.g.
    `abort_event.is_set()` can be upgraded to
    `file_control.is_cancelled(abort_event)` and get both behaviors for
    free, with no risk of the per-file layer accidentally overriding a
    batch-wide stop.

    One FileControl is created per file that goes into a batch (see
    process_uploads' `controls` dict) and lives for that file's full
    upload, since it wraps two plain threading.Events - it does not
    need to be re-created or reset for a resume; resumed files simply
    get fresh FileControl instances the same as a first attempt would.
    """

    def __init__(self):
        self.pause_event = threading.Event()
        self.cancel_event = threading.Event()

    def pause(self):
        """Pause just this file - safe to call from any thread. The
        in-flight chunk (if any) still finishes or fails on its own
        terms first, same guarantee as the batch-wide pause_event; see
        upload_file_tus's docstring."""
        self.pause_event.set()

    def resume(self):
        """Clear a per-file pause so a still-running worker loop (one
        that hasn't yet returned a {"paused": True} result) can
        continue past its next check. Note: once a file's worker
        thread HAS already returned paused, "resuming" it for real
        means re-submitting it as a new upload via resume_hint (see
        resume_paused_upload) - this method only helps if the pause
        hasn't taken effect yet."""
        self.pause_event.clear()

    def cancel(self):
        """Cancel just this file - not resumable, same semantics as
        the batch-wide abort_event but scoped to one file. Safe to
        call from any thread."""
        self.cancel_event.set()

    def is_paused(self, batch_pause_event=None):
        if self.pause_event.is_set():
            return True
        return batch_pause_event is not None and batch_pause_event.is_set()

    def is_cancelled(self, batch_abort_event=None):
        if self.cancel_event.is_set():
            return True
        return batch_abort_event is not None and batch_abort_event.is_set()


_VERIFY_SEM       = None
_VERIFY_SEM_SIZE  = None
_VERIFY_SEM_LOCK  = threading.Lock()


def _verify_concurrency_for(thread_count):
    """_VERIFY_CONCURRENCY (5) was sized for small/default thread
    counts. At thread_count=30, up to 30 uploads can finish and enter
    verification within moments of each other, but only 5 could ever
    get a slot at once - every file past the first 5 sits in the
    semaphore queue burning real wall-clock time against its own
    verify_timeout (elapsed_verify is deliberately real time, not
    queue-adjusted - see the comment in upload_file_tus - because
    queue-adjusting it was the ORIGINAL "Verification timeout reached"
    bug). With enough threads and a big enough batch, most files never
    get a turn before timing out - exactly the "most chapters show
    Verification timeout" symptom this fixes.
    Scale with thread_count instead of a fixed constant: about a third
    of the upload threads may realistically be verifying at once,
    floored at the original 5 (matches previous behavior for small
    thread counts) and capped at 15 (each verify poll is still a real
    server round-trip - too many concurrent ones just moves the
    bottleneck server-side instead of fixing it)."""
    return max(_VERIFY_CONCURRENCY, min(15, thread_count // 3))


def get_verify_sem(thread_count=None):
    """thread_count: the batch's actual ThreadPoolExecutor size: sizes
    the semaphore to match on first creation. None (or omission)
    keeps the original fixed _VERIFY_CONCURRENCY, for any caller that
    genuinely doesn't know its batch's thread_count.
    This semaphore is a module-level singleton (shared across whatever
    batch(es) are running), so only the FIRST call's thread_count takes
    effect - later calls with a different thread_count do not resize
    an already-created semaphore. That matches how this app actually
    runs (one upload batch at a time per process), and avoids the
    complexity of resizing a semaphore threads may already be waiting
    on."""
    global _VERIFY_SEM, _VERIFY_SEM_SIZE
    if _VERIFY_SEM is None:
        with _VERIFY_SEM_LOCK:
            if _VERIFY_SEM is None:
                _VERIFY_SEM_SIZE = (
                    _verify_concurrency_for(thread_count) if thread_count else _VERIFY_CONCURRENCY
                )
                _VERIFY_SEM = threading.Semaphore(_VERIFY_SEM_SIZE)
    return _VERIFY_SEM


def _compute_retry_delay(response, attempt):
    jitter = random.uniform(0.5, 2.5)
    if response is not None:
        ra = response.headers.get("Retry-After")
        if ra:
            try:
                return max(0.0, min(float(ra), 120.0)) + jitter
            except (TypeError, ValueError):
                pass
        try:
            body = response.json()
            if isinstance(body, dict) and "retry_after" in body:
                return max(0.0, min(float(body["retry_after"]), 120.0)) + jitter
        except Exception:
            pass
    return min(RETRY_DELAY * (2 ** attempt), 60) + jitter


def _interruptible_sleep(delay, abort_event, slice_seconds=0.1):
    if abort_event is None:
        if delay > 0:
            time.sleep(delay)
        return True
    if delay <= 0:
        return not abort_event.is_set()
    remaining = delay
    while remaining > 0:
        if abort_event.is_set():
            return False
        step = min(slice_seconds, remaining)
        time.sleep(step)
        remaining -= step
    return not abort_event.is_set()


def _raise_for_auth_response(res):
    raise_for_auth_or_problem(res)


def _tus_offset(session, location):
    try:
        r = session.head(location, headers={"Tus-Resumable": "1.0.0"}, timeout=(10, 30))
        _raise_for_auth_response(r)
        if r.status_code in (200, 204):
            off = r.headers.get("Upload-Offset")
            if off is not None:
                return int(off)
    except SessionExpiredError: raise
    except (requests.exceptions.RequestException, ValueError, ApiProblemError) as e:
        logging.debug("_tus_offset(%s): %s", location, e)
        return None
    return None


def build_shared_upload_session(session):
    """Clones the login session once into a dedicated session shared by
    every worker thread of one batch. requests.Session isn't formally
    thread-safe, but this is safe in practice under one strict invariant:
    headers/cookies/proxies/verify are snapshotted HERE, before the pool
    starts, and nothing mutates the shared session while workers are
    running (session-expiry re-auth builds a fresh session instead -
    see process_uploads' 401 path). Keep it that way.
    """
    shared_session = requests.Session()
    shared_session.headers.update(session.headers)
    shared_session.cookies.update(session.cookies)
    if session.proxies:
        shared_session.proxies.update(session.proxies)
    shared_session.verify = session.verify
    if session.hooks.get('response'):
        shared_session.hooks['response'] = list(session.hooks['response'])

    shared_adapter = HTTPAdapter(max_retries=0, pool_connections=32, pool_maxsize=32)
    shared_session.mount("https://", shared_adapter)
    shared_session.mount("http://",  shared_adapter)
    return shared_session


def extract_first_image_from_archive(archive_path):
    """Extracts the first image filename and raw bytes from a cbz/zip archive using natural sort."""
    if not os.path.isfile(archive_path) or not zipfile.is_zipfile(archive_path):
        return None, None, None
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            valid_exts = (".jpg", ".jpeg", ".png", ".webp")
            names = [
                n for n in zf.namelist()
                if not n.startswith("__MACOSX") and not os.path.basename(n).startswith(".")
                and n.lower().endswith(valid_exts)
            ]
            if not names:
                return None, None, None
            names.sort(key=parser_mod.natural_sort_key)
            first_name = names[0]
            data = zf.read(first_name)
            ext = os.path.splitext(first_name)[1].lower()
            mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/png" if ext == ".png" else "image/webp")
            return os.path.basename(first_name), data, mime
    except Exception as e:
        logging.debug("extract_first_image_from_archive failed on %s: %s", archive_path, e)
        return None, None, None


def upload_volume_cover(session, manga_id, volume_number, archive_path):
    """Extracts page 1 from the volume archive and uploads it as the volume cover."""
    fname, img_bytes, mime = extract_first_image_from_archive(archive_path)
    if not img_bytes:
        return False, "No valid image found in volume archive"

    try:
        f = float(volume_number)
        vn_key = str(int(f)) if f.is_integer() else format(f, "g")
    except Exception:
        vn_key = str(volume_number)

    url = f"{BASE_URL}/api/manga/{manga_id}/volumes/{vn_key}/cover"
    headers = {
        "Origin": BASE_URL,
        "Referer": f"{BASE_URL}/manga/{manga_id}/upload",
    }
    files = {"file": (fname, img_bytes, mime)}
    try:
        net.WRITE_LIMITER.acquire()
        res = session.post(url, files=files, headers=headers, timeout=(15, 45))
        if res.status_code == 403 and csrf_origin_retry(res, session):
            net.WRITE_LIMITER.acquire()
            headers["Origin"] = session.headers.get("Origin", BASE_URL)
            res = session.post(url, files=files, headers=headers, timeout=(15, 45))
        if res.status_code == 200:
            return True, None
        return False, f"HTTP {res.status_code}: {res.text[:120]}"
    except Exception as e:
        return False, str(e)


def _init_batch(req_session, init_payload, abort_event):
    """POST batch/init with retries on 429/5xx/network errors. It used to
    fail the whole chunk (up to 100 files) on a single rate-limit response -
    and a 429 is most likely right here, because the previous chunk's
    background /complete call fires at the same moment.
    Returns (batch_id, None) or (None, error_text); raises SessionExpiredError."""
    last_err = "unknown error"
    csrf_retried = False
    for attempt in range(MAX_INIT_RETRIES):
        if abort_event is not None and abort_event.is_set():
            return None, "Aborted"
        try:
            if not net.WRITE_LIMITER.acquire(abort_event):
                return None, "Aborted"
            res = req_session.post(BATCH_INIT_ENDPOINT, json=init_payload, timeout=(10, 30))
            if not csrf_retried and csrf_origin_retry(res, req_session):
                csrf_retried = True
                if not net.WRITE_LIMITER.acquire(abort_event):
                    return None, "Aborted"
                res = req_session.post(BATCH_INIT_ENDPOINT, json=init_payload, timeout=(10, 30))
            _raise_for_auth_response(res)
            if res.status_code in RETRYABLE_STATUSES:
                last_err = f"HTTP {res.status_code}"
                if attempt < MAX_INIT_RETRIES - 1:
                    delay = _compute_retry_delay(res, attempt)
                    if res.status_code == 429:
                        delay = max(delay, 10.0 + random.uniform(0.5, 2.0))
                    if not _interruptible_sleep(delay, abort_event):
                        return None, "Aborted"
                    continue
                break
            if 400 <= res.status_code < 500:
                body_snippet = (getattr(res, "text", "") or "")[:150]
                return None, f"HTTP {res.status_code}" + (f": {body_snippet}" if body_snippet else "")
            res.raise_for_status()
            batch_data = res.json()
            batch_id = batch_data.get("batch_id")
            if not batch_id and isinstance(batch_data.get("data"), dict):
                batch_id = batch_data["data"].get("batch_id")
            if not batch_id:
                raise BatchInitError(f"Missing batch_id in response: {str(batch_data)[:200]}")
            return batch_id, None
        except SessionExpiredError:
            raise
        except ApiProblemError as e:
            return None, str(e)
        except (requests.exceptions.RequestException, json.JSONDecodeError, BatchInitError, KeyError, AttributeError) as e:
            last_err = str(e)
            resp = getattr(e, "response", None)
            retryable = not isinstance(e, BatchInitError) and (
                resp is None
                or resp.status_code in RETRYABLE_STATUSES
                or resp.status_code >= 500
            )
            if retryable and attempt < MAX_INIT_RETRIES - 1:
                delay = _compute_retry_delay(resp, attempt)
                if resp is not None and resp.status_code == 429:
                    delay = max(delay, 10.0 + random.uniform(0.5, 2.0))
                if not _interruptible_sleep(delay, abort_event):
                    return None, "Aborted"
                continue
            break
    return None, last_err


def _upload_volume_cover_with_retry(req_session, manga_id, f_info, attempts=3, delay=5.0):
    """The volume may not exist server-side the instant its archive finishes
    uploading (processing is asynchronous), so retry a 404 a few times."""
    err = None
    for attempt in range(attempts):
        ok, err = upload_volume_cover(req_session, manga_id, f_info.get("number"), f_info["filepath"])
        if ok:
            return True, None
        if not (err and err.startswith("HTTP 404")) or attempt == attempts - 1:
            break
        time.sleep(delay)
    return False, err


def _upload_one(req_session, file_info, *args, compress, resume_hint, on_offset, abort_event,
                pause_event, file_control, progress_callback, stitch=None, **kwargs):
    """upload_file_tus, with MangaDot's compression and the picked double pages in front of it."""
    name = file_info["filename"]

    def cancelled():
        return file_control is not None and file_control.is_cancelled()

    def stop():
        return (cancelled() or abort_event.is_set() or (pause_event is not None and pause_event.is_set())
                or (file_control is not None and file_control.is_paused()))

    def compressing(done, total):
        progress_callback(name, f"{'Compressing' if compress else 'Stitching'} {done}/{total}", 0.0)

    def send(info, hint, offset_changed):
        return upload_file_tus(req_session, info, *args, resume_hint=hint, on_offset=offset_changed,
                               abort_event=abort_event, pause_event=pause_event, file_control=file_control,
                               progress_callback=progress_callback, **kwargs)

    return compressor.upload_with_copy(
        file_info, config_mod.upload_copies_dir(), send, enabled=compress, resume_hint=resume_hint,
        on_offset=on_offset, progress=compressing, stop=stop, cancelled=cancelled, stitch=stitch)


class _NoOpProgress:
    def __call__(self, filename, status, fraction, **kwargs):
        pass


def upload_file_tus(session, file_info, manga_id, group_ids,
                     upload_type, batch_id, language, scanlator_name, abort_event,
                     verify_timeout=MAX_VERIFY_SECONDS, current_user_id=None,
                     is_group_upload=False, has_file_specific_group=True,
                     upload_session=None, progress_callback=None,
                     pause_event=None, resume_hint=None, file_control=None,
                     skip_verification=True, thread_count=None,
                     stitch_spreads=False, on_offset=None,
                     defer_verification=False, auth_guard=None):
    """on_offset: optional on_offset(file_info, upload_location, offset),
    called each time the server confirms a new offset (right after the
    TUS upload is created, and after every chunk). The progress screen
    persists it so a crash or killed app can still resume byte-exact,
    not only an explicit Pause.

    pause_event: an optional threading.Event, checked at the same
    chunk-boundary points as abort_event (never mid-PATCH-request - a
    chunk that's already in flight always finishes or fails on its own
    terms before a pause takes effect, so the server never sees a
    request severed mid-transfer). When set, this returns a distinct
    {"paused": True, ...} result (not a failure) carrying the exact
    upload_location/offset the caller needs to persist and later verify
    before resuming - see config.save_paused_upload() and
    resume_paused_upload() below.

    file_control: an optional FileControl for this one file. Checked at
    every one of the same boundary points as abort_event/pause_event,
    via file_control.is_cancelled(abort_event) / .is_paused(pause_event)
    - both of which already fold in the batch-wide event, so this is a
    pure addition: a batch-wide pause/cancel still works exactly as
    before even when file_control is None or unused. A per-file cancel
    is reported the same way as a batch-wide abort (success=False,
    error="Cancelled") since it is NOT resumable - the caller is
    expected to just drop that file from any future resume, exactly
    like any other genuine failure. A per-file pause reports through
    the same {"paused": True, ...} path a batch-wide pause would.

    resume_hint: an optional {"upload_location": str, "offset": int,
    "fully_uploaded": bool} dict. When given, this SKIPS creating a new
    TUS upload session (the POST to TUS_ENDPOINT) entirely and resumes
    directly against the given upload_location/offset instead - this is
    what makes a resume actually continue the SAME server-side upload
    rather than starting a second, separate one for the same file.

    resume_hint's offset must already have been verified against the
    server (via a HEAD request - see resume_paused_upload()) by the
    caller before this is ever called; upload_file_tus itself does not
    re-verify it, since resume_paused_upload's whole job is to do that
    verification once per file up front and only pass resume_hint
    through for files that actually checked out."""
    progress_callback = progress_callback or _NoOpProgress()
    filename = file_info["filename"]
    filepath = file_info.get("send_path") or file_info["filepath"]     # see compressor.upload_with_copy
    size     = file_info["size"]

    if size > parser_mod.MAX_ARCHIVE_BYTES:
        return {"key": filename, "success": False, "error": "Archive exceeds 900 MiB limit"}

    offset = 0

    def _guarded(send):
        """Runs a request through the run's AuthGuard, so a stray 401/403 is
        retried instead of ending every upload (see AuthGuard)."""
        if auth_guard is None:
            return send()

        def _show_wait(secs):
            progress_callback(
                filename, f"Server refused, retrying in {secs:.0f}s...",
                offset / max(size, 1), current=offset, total=size,
            )

        return auth_guard.run(send, on_wait=_show_wait)

    def _server_offset():
        try:
            return _guarded(lambda: _tus_offset(worker_session, upload_location))
        except ApiProblemError as e:
            logging.debug("server offset check for %s: %s", filename, e)
            return None

    def _cancelled():
        return (abort_event.is_set() if abort_event is not None else False) or \
               (file_control.is_cancelled() if file_control is not None else False)

    def _paused():
        if pause_event is not None and pause_event.is_set():
            return True
        return file_control.is_paused() if file_control is not None else False

    owns_session = upload_session is None
    worker_session = upload_session if upload_session is not None else requests.Session()
    try:
        if owns_session:
            worker_session.headers.update(session.headers)
            worker_session.cookies.update(session.cookies)
            if session.proxies: worker_session.proxies.update(session.proxies)
            worker_session.verify = session.verify
            if session.hooks.get('response'): worker_session.hooks['response'] = list(session.hooks['response'])
            worker_adapter = HTTPAdapter(max_retries=0, pool_connections=10, pool_maxsize=25)
            worker_session.mount("https://", worker_adapter)
            worker_session.mount("http://",  worker_adapter)

        if resume_hint is not None and resume_hint.get("fully_uploaded"):
            # This file's bytes were already 100% uploaded before the
            # pause - only verification polling remained. Skip straight
            # to that; there is no TUS session or chunk loop to resume.
            already_exists = False
            upload_location = None
            offset = size
            start_time = time.time()
        elif resume_hint is not None and resume_hint.get("upload_location"):
            already_exists = False
            upload_location = resume_hint["upload_location"]
            offset = resume_hint["offset"]
            start_time = time.time()
        else:
            mime_type = parser_mod.archive_mime_type(filepath)
            tus_metadata = {
                "manga_id":       manga_id,
                "chapter_number": "0" if upload_type == "volume" else file_info["number"],
                "language":       language,
                "group_ids":      group_ids,
                "group_id":       group_ids[0] if group_ids else 0,
                "upload_type":    upload_type,
                "batch_id":       batch_id,
                "name":           os.path.basename(filepath),
                "type":           mime_type,
                "filetype":       mime_type,
                "filename":       os.path.basename(filepath),
            }
            if upload_type == "volume":
                tus_metadata["volume_number"] = file_info["number"]
                if file_info.get("title"):
                    tus_metadata["volume_title"] = file_info["title"]
            else:
                raw_title = file_info.get("title")
                if not raw_title or not str(raw_title).strip():
                    try:
                        raw_title = f"Chapter {float(file_info.get('number', 0)):g}"
                    except Exception:
                        raw_title = f"Chapter {file_info.get('number', 0)}"
                tus_metadata["chapter_title"] = str(raw_title).strip()
            if scanlator_name:
                tus_metadata["scanlator_name"] = scanlator_name
            if stitch_spreads:
                tus_metadata["stitch_spreads"] = "1"

            encoded_metadata = parser_mod.encode_tus_metadata(tus_metadata)
            headers = {
                "Tus-Resumable":   "1.0.0",
                "Upload-Length":   str(size),
                "Upload-Metadata": encoded_metadata,
            }

            already_exists = False
            upload_location = None

            def _send_create():
                r = worker_session.post(TUS_ENDPOINT, headers=headers, timeout=(10, 30))
                if csrf_origin_retry(r, worker_session):
                    r = worker_session.post(TUS_ENDPOINT, headers=headers, timeout=(10, 30))
                _raise_for_auth_response(r)
                return r

            for attempt in range(MAX_RETRIES):
                if _cancelled(): return {"key": filename, "success": False, "error": "Aborted"}
                if _paused():
                    return {"key": filename, "paused": True, "upload_location": None, "offset": 0}
                try:
                    progress_callback(filename, "Creating upload...", 0.0)
                    res = _guarded(_send_create)
                    if res.status_code == 409:
                        already_exists = True
                        break
                    res.raise_for_status()
                    upload_location = res.headers.get("Location")
                    if not upload_location: raise ValueError("No Location header in TUS response")
                    # TUS allows a relative Location; resolve it against the endpoint.
                    upload_location = urljoin(TUS_ENDPOINT, upload_location)
                    break
                except SessionExpiredError: raise
                except ApiProblemError as e:
                    return {"key": filename, "success": False, "error": str(e)[:80]}
                except (requests.exceptions.RequestException, ValueError) as e:
                    if attempt < MAX_RETRIES - 1:
                        progress_callback(filename, "Create Err... Retrying", 0.0)
                        if not _interruptible_sleep(RETRY_DELAY, abort_event):
                            return {"key": filename, "success": False, "error": "Aborted"}
                    else: return {"key": filename, "success": False, "error": f"Init failed: {str(e)[:30]}"}

            offset = size if already_exists else 0
            start_time = time.time()
            if upload_location and on_offset:
                on_offset(file_info, upload_location, 0)

        # Speed/ETA must be computed from bytes moved DURING THIS RUN,
        # not from `offset` itself - offset already includes bytes
        # uploaded in an earlier, separate session for a resumed file
        # (resume_hint["offset"] can be many MB on the very first loop
        # iteration here, while `elapsed` is still a fraction of a
        # second since start_time was just set above). Dividing the
        # full offset by that tiny elapsed time produces wildly
        # inflated speeds like "1.58 GB/s" on a resumed file that's
        # barely started this session. bytes_at_session_start pins the
        # baseline so speed reflects only what actually moved just now.
        bytes_at_session_start = offset

        chunk_size = 20 * 1024 * 1024  # 20 MB native chunks matching site uploader

        try:
            with open(filepath, 'rb') as f:
                while offset < size:
                    if _cancelled(): return {"key": filename, "success": False, "error": "Aborted"}
                    if _paused():
                        return {"key": filename, "paused": True, "upload_location": upload_location, "offset": offset}

                    if f.tell() != offset:
                        f.seek(offset)

                    if file_info.get("stamp") and compressor.source_stamp(filepath) != file_info["stamp"]:
                        return {"key": filename, "success": False, "error": "The file was changed during the upload"}
                    chunk = f.read(chunk_size)
                    if not chunk:
                        return {"key": filename, "success": False, "error": "The file is shorter than expected"}

                    chunk_done = False
                    resynced   = False
                    for patch_attempt in range(MAX_RETRIES):
                        try:
                            elapsed = time.time() - start_time
                            bytes_this_session = offset - bytes_at_session_start
                            if elapsed > 0 and bytes_this_session > 0:
                                speed_bps = bytes_this_session / elapsed
                                remaining_bytes = size - offset
                                eta_seconds = remaining_bytes / speed_bps if speed_bps > 0 else 0
                                speed_str = f"{util.fmt_size(speed_bps)}/s"
                                eta_str = util.fmt_duration(eta_seconds)
                            else:
                                speed_str = "Calculating..."
                                eta_str = "..."

                            progress_callback(
                                filename, "Uploading...", offset / size,
                                current=offset, total=size,
                                speed_str=speed_str, eta_str=eta_str
                            )
                            
                            patch_headers = {
                                "Tus-Resumable": "1.0.0",
                                "Upload-Offset": str(offset),
                                "Content-Type":  "application/offset+octet-stream",
                            }
                            def _on_chunk_bytes(n):
                                cur = offset + n
                                progress_callback(
                                    filename, "Uploading...", cur / size,
                                    current=cur, total=size,
                                    speed_str=speed_str, eta_str=eta_str
                                )

                            def _send_chunk():
                                stream = _ChunkStream(chunk, on_bytes_read=_on_chunk_bytes)
                                r = worker_session.patch(upload_location, headers=patch_headers, data=stream, timeout=60)
                                if csrf_origin_retry(r, worker_session):
                                    stream = _ChunkStream(chunk, on_bytes_read=_on_chunk_bytes)
                                    r = worker_session.patch(upload_location, headers=patch_headers, data=stream, timeout=60)
                                _raise_for_auth_response(r)
                                return r

                            patch_res = _guarded(_send_chunk)
                            if patch_res.status_code == 204:
                                if auth_guard is not None:
                                    auth_guard.chunk_accepted()
                                server_off = patch_res.headers.get("Upload-Offset")
                                if server_off is not None:
                                    offset = int(server_off)
                                else:
                                    actual_off = _server_offset()
                                    if actual_off is None:
                                        return {"key": filename, "success": False, "error": "Server dropped offset and HEAD failed"}
                                    offset = actual_off
                                if on_offset:
                                    on_offset(file_info, upload_location, offset)
                                chunk_done = True
                                break
                            elif patch_res.status_code in FATAL_SIZE_STATUSES:
                                return {"key": filename, "success": False, "error": f"HTTP {patch_res.status_code} (File Too Large/Bad Type)"}
                            elif patch_res.status_code == 409:
                                server_off = _server_offset()
                                if server_off is not None and server_off != offset:
                                    offset   = server_off
                                    resynced = True
                                    break
                                if patch_attempt < MAX_RETRIES - 1:
                                    progress_callback(filename, f"Resyncing chunk... ({patch_attempt + 1})", offset / size, current=offset, total=size)
                                    if not _interruptible_sleep(_compute_retry_delay(patch_res, patch_attempt), abort_event):
                                        return {"key": filename, "success": False, "error": "Aborted"}
                                else: return {"key": filename, "success": False, "error": "HTTP 409 (Offset Conflict)"}
                            elif patch_res.status_code in RETRYABLE_STATUSES:
                                if patch_attempt < MAX_RETRIES - 1:
                                    progress_callback(filename, f"Retrying chunk (HTTP {patch_res.status_code}, attempt {patch_attempt + 1})...", offset / size, current=offset, total=size)
                                    if not _interruptible_sleep(_compute_retry_delay(patch_res, patch_attempt), abort_event):
                                        return {"key": filename, "success": False, "error": "Aborted"}
                                    server_off = _server_offset()
                                    if server_off is not None and server_off > offset:
                                        offset   = server_off
                                        resynced = True
                                        break
                                else: return {"key": filename, "success": False, "error": f"HTTP {patch_res.status_code} (Max Retries)"}
                            else: return {"key": filename, "success": False, "error": f"HTTP {patch_res.status_code}"}
                        except SessionExpiredError: raise
                        except ApiProblemError as e:
                            return {"key": filename, "success": False, "error": str(e)[:80]}
                        except requests.exceptions.RequestException as e:
                            if patch_attempt < MAX_RETRIES - 1:
                                progress_callback(filename, f"Net Err, Retrying... (attempt {patch_attempt + 1})", offset / size, current=offset, total=size)
                                if not _interruptible_sleep(_compute_retry_delay(None, patch_attempt), abort_event):
                                    return {"key": filename, "success": False, "error": "Aborted"}
                                server_off = _server_offset()
                                if server_off is not None and server_off > offset:
                                    offset   = server_off
                                    resynced = True
                                    break
                            else: return {"key": filename, "success": False, "error": f"Network Err: {str(e)[:30]}"}
                    if resynced:
                        if on_offset:
                            on_offset(file_info, upload_location, offset)
                        continue
                    if not chunk_done: return {"key": filename, "success": False, "error": "Chunk upload failed"}
        except SessionExpiredError: raise
        except OSError as e: return {"key": filename, "success": False, "error": str(e)[:30]}

        found        = False
        found_item   = None
        verify_start = time.time()

        if defer_verification:
            progress_callback(filename, "Verifying... (0s)", 1.0, current=size, total=size, speed=0.0, eta=0.0)
            return {
                "key": filename,
                "success": True,
                "already_exists": already_exists,
            }

        if skip_verification:
            # User opted out of the post-upload verification poll entirely
            # (see MAX_VERIFY_SECONDS / verify_timeout above) - the file
            # already finished its TUS upload successfully at this point,
            # we just never confirm it landed with the right chapter
            # number/group/scanlator server-side. Distinct from the
            # no-group case below: that one still tries to verify when it
            # can and only skips when there's nothing to match against;
            # this is an explicit, unconditional user choice.
            label = "✅ Already Exists" if already_exists else "✅ Uploaded (Unverified — skipped)"
            progress_callback(filename, label, 1.0, current=size, total=size, speed=0.0, eta=0.0)
            return {
                "key": filename,
                "success": True,
                "already_exists": already_exists,
                "warning": None if already_exists else "Uploaded without verification: verification was skipped by user setting.",
            }

        if not group_ids and not scanlator_name:
            if is_group_upload and not has_file_specific_group:
                label = "⚠️ Uploaded (Unverified — no group)"
                progress_callback(filename, label, 1.0, current=size, total=size, speed=0.0, eta=0.0)
                return {
                    "key": filename,
                    "success": True,
                    "already_exists": already_exists,
                    "warning": "Uploaded without attribution verification: no resolved group/scanlator for this file."
                }
            label = "✅ Already Exists" if already_exists else "✅ Uploaded"
            progress_callback(filename, label, 1.0, current=size, total=size, speed=0.0, eta=0.0)
            return {"key": filename, "success": True, "already_exists": already_exists}

        last_reported_elapsed = -RETRY_DELAY  # force an immediate first report
        while not found:
            if _cancelled(): return {"key": filename, "success": False, "error": "Aborted"}
            if _paused():
                return {"key": filename, "paused": True, "upload_location": None, "offset": size,
                        "fully_uploaded": True}

            # elapsed_verify is real wall-clock time since this file
            # entered verification - full stop. An earlier version tried
            # to subtract out time spent waiting for a free verify slot
            # (only _VERIFY_CONCURRENCY=3 at once) on the theory that
            # queued time "isn't the file's fault". In practice that
            # made the configured verify_timeout meaningless: every
            # failed semaphore acquire below also cost a full
            # RETRY_DELAY sleep just above, and only the acquire portion
            # was ever subtracted back out, so elapsed_verify drifted
            # further and further behind real time the longer a big
            # batch congested the 3 verify slots. Symptom: setting the
            # timeout to 10/30/60s had little effect - the real timeout
            # kept firing much later than the configured value, if it
            # ever caught up at all. Wall-clock time is what the user
            # actually set and actually sees ticking in the "Verifying...
            # (Ns)" label, so the check and the label now agree exactly.
            elapsed_verify = int(time.time() - verify_start)
            if elapsed_verify >= verify_timeout:
                if already_exists:
                    label = "✅ Already Exists"
                else:
                    label = "✅ Uploaded (Pending Index)"
                progress_callback(filename, label, 1.0, current=size, total=size, speed=0.0, eta=0.0)
                return {
                    "key": filename,
                    "success": True,
                    "already_exists": already_exists,
                    "warning": None if already_exists else "Upload completed via TUS; awaiting server indexing in /api/uploads/mine."
                }

            # Report to the GUI at most once per RETRY_DELAY (5s), NOT
            # once per semaphore-retry iteration. upload_progress_screen
            # (_UploadWorker.progress_cb) forwards every call here
            # straight to a Qt Signal delivered on the main thread, and
            # the GUI's own _tick_verifying_timers already runs a local
            # 1s QTimer per verifying row that advances the "Verifying...
            # (Ns)" label between backend updates on its own (see that
            # method's docstring) - it was built expecting this callback
            # only every ~5s. A first attempt at this fix made the
            # semaphore wait short (~1s) for responsive timeout-checking
            # but called progress_callback on every one of those fast
            # iterations too; with _VERIFY_CONCURRENCY=8 and a large
            # batch, dozens of files could be queued on the semaphore at
            # once, each emitting a signal roughly once a second - a
            # sustained flood of cross-thread queued Qt calls big enough
            # to saturate the event loop and freeze the window ("Not
            # Responding"), even though no single call blocked. The
            # semaphore retry loop below still spins fast (bounded by
            # _VERIFY_SEM_WAIT) so elapsed_verify/verify_timeout keep
            # getting rechecked promptly - only the GUI-facing report
            # rate changed, back to what the GUI already expects.
            if elapsed_verify - last_reported_elapsed >= RETRY_DELAY:
                progress_callback(filename, f"Verifying... ({elapsed_verify}s)", 1.0, current=size, total=size, speed=0.0, eta=0.0)
                last_reported_elapsed = elapsed_verify

            sem = get_verify_sem(thread_count)
            # Bounded acquire instead of a blocking `with sem:` - lets
            # this loop iteration give up on waiting for a slot and go
            # back around to re-check elapsed_verify/verify_timeout
            # (and refresh the displayed label) rather than blocking
            # indefinitely on a busy semaphore for however long it takes.
            #
            # This wait is intentionally short (_VERIFY_SEM_WAIT, ~1s) and
            # is the ONLY wait in this loop iteration when a slot isn't
            # free - there is no separate RETRY_DELAY sleep stacked in
            # front of it. An earlier version slept the full RETRY_DELAY
            # (5s) *and then* did a RETRY_DELAY-bounded acquire, so every
            # failed acquire cost ~10s of real wall-clock time, and with
            # only _VERIFY_CONCURRENCY slots available that time all
            # counted against verify_timeout - a file queued behind a
            # busy semaphore on a large batch could burn its entire
            # timeout budget without ever reaching the server check.
            # Retrying quickly here (and only sleeping the full
            # RETRY_DELAY after an actual completed check finds no match,
            # further down) keeps queued files responsive without
            # falsely eating into their timeout.
            acquired = sem.acquire(timeout=_VERIFY_SEM_WAIT)
            if not acquired:
                continue
            try:
                # Primary check: /api/uploads/mine (reliable even while awaiting moderation)
                try:
                    mine_items = net.fetch_my_uploads(
                        worker_session, manga_id=manga_id, upload_type=upload_type, language=language, limit=50, max_pages=2
                    )
                except SessionExpiredError:
                    raise
                except Exception as e:
                    logging.debug("verify: error checking /api/uploads/mine: %s", e)
                    mine_items = None

                if isinstance(mine_items, list) and mine_items:
                    for item in mine_items:
                        try:
                            if upload_type == "volume":
                                match = math.isclose(float(item.get("volume_number", -1)), float(file_info["number"]), abs_tol=0.001)
                            else:
                                match = math.isclose(float(item.get("chapter_number", -1)), float(file_info["number"]), abs_tol=0.001)
                        except (ValueError, TypeError):
                            match = False

                        if not match:
                            continue
                        if item.get("language") and language and str(item["language"]).lower() != str(language).lower():
                            continue

                        item_group_ids = []
                        if item.get("group_id"):
                            item_group_ids.append(item["group_id"])
                        for g in item.get("groups") or []:
                            if isinstance(g, dict) and g.get("id"):
                                item_group_ids.append(g["id"])
                            elif isinstance(g, int):
                                item_group_ids.append(g)

                        item_scanlator = (item.get("scanlator_name") or item.get("scanlator") or "").strip().lower()

                        if group_ids and any(gid in item_group_ids for gid in group_ids):
                            found_item = item
                            found = True
                            break

                        if not group_ids and scanlator_name:
                            if isinstance(item_scanlator, str) and item_scanlator == scanlator_name.strip().lower():
                                found_item = item
                                found = True
                                break

                        if not group_ids and not scanlator_name:
                            found_item = item
                            found = True
                            break

                if found:
                    break

                if not _interruptible_sleep(min(2.0, RETRY_DELAY), abort_event):
                    return {"key": filename, "success": False, "error": "Aborted"}
            except SessionExpiredError:
                raise
            except (requests.exceptions.RequestException, json.JSONDecodeError):
                continue
            finally:
                # Manual acquire() above (replacing the previous `with
                # get_verify_sem():`) needs an explicit matching release,
                # in a finally so it still runs on every exit path from
                # this try block (normal completion, SessionExpiredError
                # re-raised, or the request-exception `continue`) -
                # without this the permit would leak on any of those
                # paths and the verify slots (_VERIFY_CONCURRENCY) would
                # eventually starve entirely as more files upload over a
                # long session.
                sem.release()

        if already_exists:
            uploader_obj = found_item.get("uploader") if found_item else {}
            uploader_id  = (found_item.get("uploaded_by") or found_item.get("uploader_id") or found_item.get("user_id")
                            or (uploader_obj.get("id") if isinstance(uploader_obj, dict) else None)) if found_item else None
            if current_user_id is not None and uploader_id is not None and str(uploader_id) == str(current_user_id):
                label = "✅ Already Uploaded"
            else:
                label = "✅ Already Exists"
        else:
            label = "✅ Uploaded"
        progress_callback(filename, label, 1.0, current=size, total=size, speed=0.0, eta=0.0)
        return {"key": filename, "success": True, "already_exists": already_exists}
    finally:
        if owns_session:
            worker_session.close()


def _parse_server_date(val):
    if not val:
        return None
    s = str(val).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except ValueError:
        return None


def _match_uploaded_item(item, upload_type, num, language, group_ids, scanlator_name):
    """True when an item from /api/uploads/mine or public list matches file attribution & number."""
    try:
        raw_num = item.get("volume_number" if upload_type == "volume" else "chapter_number", -1)
        if not math.isclose(float(raw_num), float(num), abs_tol=0.001):
            return False, False
    except (ValueError, TypeError):
        return False, False

    if language and item.get("language") and str(item["language"]).lower() != str(language).lower():
        return True, False

    item_group_ids = []
    if item.get("group_id"):
        item_group_ids.append(item["group_id"])
    for g in item.get("groups") or []:
        if isinstance(g, dict) and g.get("id"):
            item_group_ids.append(g["id"])
        elif isinstance(g, int):
            item_group_ids.append(g)

    if group_ids and any(gid in item_group_ids for gid in group_ids):
        return True, True
    if not group_ids and scanlator_name:
        item_scan = (item.get("scanlator_name") or item.get("scanlator") or "").strip().lower()
        if item_scan == str(scanlator_name).strip().lower():
            return True, True
    if not group_ids and not scanlator_name:
        return True, True
    return True, False


def _check_public_duplicate(verify_session, base_check_url, upload_type, rec, current_user_id, guarded=None):
    """Checks paginated public chapters/volumes once for an HTTP 409 duplicate."""
    number_seen = False
    guarded = guarded or (lambda send: send())
    try:
        for page in range(1, 51):
            def _send_page(page=page):
                r = verify_session.get(
                    f"{base_check_url}?page={page}&limit=100&_t={int(time.time())}",
                    timeout=10,
                )
                _raise_for_auth_response(r)
                return r

            fc = guarded(_send_page)
            if fc.status_code != 200:
                break
            raw_pub = fc.json()
            if isinstance(raw_pub, dict):
                items = raw_pub.get("volumes", raw_pub.get("chapters", []))
            elif isinstance(raw_pub, list):
                items = raw_pub
            else:
                items = []
            if not isinstance(items, list) or not items:
                break
            for item in items:
                if not isinstance(item, dict):
                    continue
                m_num, m_attr = _match_uploaded_item(
                    item, upload_type, rec["number"], None,
                    rec.get("group_ids") or [], rec.get("scanlator_name"),
                )
                number_seen = number_seen or m_num
                if m_attr:
                    uploader_obj = item.get("uploader") if isinstance(item.get("uploader"), dict) else {}
                    uid = (
                        item.get("uploaded_by")
                        or item.get("uploader_id")
                        or item.get("user_id")
                        or uploader_obj.get("id")
                    )
                    mine_too = (
                        current_user_id is not None
                        and uid is not None
                        and str(uid) == str(current_user_id)
                    )
                    return "ok", ("✅ Already Uploaded" if mine_too else "✅ Already Exists")
            if len(items) < 100:
                break
    except SessionExpiredError:
        raise
    except Exception as e:
        logging.debug("batch verification public duplicate check error: %s", e)
    if number_seen:
        return "fail", "Already exists (different group/scanlator)"
    return None


def _run_batch_verification(
    req_session, pending_records, manga_id, upload_type, verify_timeout,
    current_user_id, is_group_upload, abort_event, progress_callback,
    on_batch_event, mark_failed, since=None, auth_guard=None,
):
    """Batched post-/complete verification pass: shares ONE /api/uploads/mine
    request per polling round across all pending files, plus full-history and
    paginated public duplicate checks once for HTTP 409 items."""
    pending = {}
    for rec in pending_records:
        key = rec["key"]
        size = rec.get("size", 1)
        already_exists = bool(rec.get("already_exists"))
        if not rec.get("group_ids") and not rec.get("scanlator_name"):
            if is_group_upload and not rec.get("has_file_specific_group"):
                progress_callback(key, "⚠️ Uploaded (Unverified — no group)", 1.0, current=size, total=size, speed=0.0, eta=0.0)
                on_batch_event(
                    "file_warning",
                    filename=key,
                    warning="Uploaded without attribution verification: no resolved group/scanlator for this file.",
                )
            else:
                progress_callback(key, "✅ Already Exists" if already_exists else "✅ Uploaded", 1.0, current=size, total=size, speed=0.0, eta=0.0)
            continue
        pending[key] = rec

    if not pending:
        return

    guarded = auth_guard.run if auth_guard is not None else (lambda send: send())
    verify_session = build_shared_upload_session(req_session)
    base_check_url = (
        f"{BASE_URL}/api/manga/{manga_id}/volumes"
        if upload_type == "volume"
        else f"{BASE_URL}/api/manga/{manga_id}/chapters/list"
    )
    batch_start = time.time()
    since_ts = float(since) if since is not None else batch_start
    pages = len(pending_records) // 100 + 1         # newest first, so this run's files are in these
    listed = False              # the site has answered at least once

    def newest_uploads():
        """This run's uploads as the site lists them, or None when it doesn't answer."""
        found = []
        for page in range(1, pages + 1):
            if abort_event is not None and abort_event.is_set():
                return None
            data = net.fetch_uploads_page(verify_session, page=page, limit=100, manga_id=manga_id,
                                          upload_type=upload_type, sort="date_desc")
            if not isinstance(data, dict) or not data:
                return None
            rows = data.get("uploads") or []
            found += rows
            if len(rows) < 100:
                break
        return found

    history_items = None
    public_checked = set()
    try:
        while pending:
            if abort_event is not None and abort_event.is_set():
                return
            elapsed = int(time.time() - batch_start)
            if elapsed >= verify_timeout:
                for key, rec in list(pending.items()):
                    size = rec.get("size", 1)
                    already_exists = bool(rec.get("already_exists"))
                    if listed and not already_exists:
                        # Broken chapters never show up. One that is only late is found as "Already Exists" by a retry.
                        mark_failed(key, f"Sent, but MangaDot didn't show it within {verify_timeout} seconds",
                                    "❌ Not on MangaDot")
                        del pending[key]
                        continue
                    label = "✅ Already Exists" if already_exists else "✅ Uploaded (Pending Index)"
                    progress_callback(key, label, 1.0, current=size, total=size, speed=0.0, eta=0.0)
                    if not already_exists:
                        on_batch_event(
                            "file_warning",
                            filename=key,
                            warning="Upload completed via TUS; awaiting server indexing in /api/uploads/mine.",
                        )
                    del pending[key]
                return

            mine_items = None
            try:
                mine_items = guarded(newest_uploads)
                listed = listed or mine_items is not None
            except SessionExpiredError:
                raise
            except (requests.exceptions.RequestException, ValueError, TypeError, ApiProblemError) as e:
                logging.debug("batch verification /mine error: %s", e)

            has_dups = any(r.get("already_exists") for r in pending.values())
            if has_dups and history_items is None:
                try:
                    history_items = guarded(lambda: net.fetch_my_uploads(
                        verify_session,
                        manga_id=manga_id,
                        upload_type=upload_type,
                        limit=100,
                        max_pages=None,
                        sort="date_desc",
                    ))
                except SessionExpiredError:
                    raise
                except Exception as e:
                    logging.debug("batch verification full history error: %s", e)
                    history_items = []

            if isinstance(mine_items, list):
                for key, rec in list(pending.items()):
                    size = rec.get("size", 1)
                    rows = list(mine_items)
                    if rec.get("already_exists") and history_items:
                        rows.extend(history_items)
                    found_ok = None
                    bad_item = None
                    for item in rows:
                        if not isinstance(item, dict):
                            continue
                        _, matched_attr = _match_uploaded_item(
                            item, upload_type, rec["number"], rec.get("language"),
                            rec.get("group_ids") or [], rec.get("scanlator_name"),
                        )
                        if not matched_attr:
                            continue
                        status = str(item.get("status") or "").lower()
                        if status in ("rejected", "failed"):
                            et = _parse_server_date(item.get("date_added"))
                            if et is not None and et.timestamp() >= since_ts - 60:
                                bad_item = item
                            continue
                        found_ok = item
                        break
                    if bad_item is not None:
                        bstatus = str(bad_item.get("status") or "").lower()
                        if bstatus == "failed":
                            reason = str(bad_item.get("rejection_reason") or "the archive could not be processed")[:60]
                            mark_failed(key, f"Server processing failed: {reason}", "❌ Failed")
                        else:
                            reason = str(bad_item.get("rejection_reason") or "rejected server-side")[:60]
                            mark_failed(key, f"Rejected: {reason}", "❌ Rejected")
                        del pending[key]
                    elif found_ok is not None:
                        status = str(found_ok.get("status") or "").lower()
                        if rec.get("already_exists"):
                            uploader_obj = found_ok.get("uploader") or {}
                            uid = (
                                found_ok.get("uploaded_by")
                                or found_ok.get("uploader_id")
                                or found_ok.get("user_id")
                                or (uploader_obj.get("id") if isinstance(uploader_obj, dict) else None)
                            )
                            if current_user_id is not None and uid is not None and str(uid) == str(current_user_id):
                                label = "✅ Already Uploaded"
                            else:
                                label = "✅ Already Exists"
                        elif status in ("pending", "processing"):
                            label = "✅ Uploaded (Pending Review)"
                        else:
                            label = "✅ Uploaded"
                        progress_callback(key, label, 1.0, current=size, total=size, speed=0.0, eta=0.0)
                        del pending[key]

            for key, rec in list(pending.items()):
                if not rec.get("already_exists") or key in public_checked:
                    continue
                public_checked.add(key)
                outcome = _check_public_duplicate(
                    verify_session, base_check_url, upload_type, rec, current_user_id,
                    guarded=guarded,
                )
                if outcome is not None:
                    kind, text = outcome
                    size = rec.get("size", 1)
                    if kind == "ok":
                        progress_callback(key, text, 1.0, current=size, total=size, speed=0.0, eta=0.0)
                    else:
                        mark_failed(key, text, "❌ Already exists")
                    del pending[key]

            if not pending:
                return
            for key, rec in pending.items():
                size = rec.get("size", 1)
                progress_callback(key, f"Verifying... ({elapsed}s)", 1.0, current=size, total=size, speed=0.0, eta=0.0)
            if not _interruptible_sleep(VERIFY_POLL_SECONDS, abort_event):
                return
    finally:
        for key, rec in pending.items():        # stopped before it was found, but it was sent
            size = rec.get("size", 1)
            progress_callback(key, "✅ Uploaded", 1.0, current=size, total=size, speed=0.0, eta=0.0)
        verify_session.close()


def process_uploads(files_to_upload, req_session, manga_id, group_ids,
                     upload_type, language, scanlator_name, thread_count,
                     per_file_group_map=None, verify_timeout=MAX_VERIFY_SECONDS,
                     current_user_id=None, is_group_upload=None,
                     progress_callback=None, on_batch_event=None,
                     per_file_scanlator_map=None, abort_event=None,
                     pause_event=None, on_file_paused=None, resume_hints=None,
                     file_controls=None, on_file_cancelled=None,
                     per_file_language_map=None, skip_verification=False,
                     stitch_spreads=False, auto_volume_cover=False,
                     on_file_offset=None, open_batches=()):
    """on_file_offset: optional on_file_offset(file_info, upload_location,
    offset), passed to upload_file_tus as on_offset - see there.

    open_batches: ids of earlier batches with uploaded files that could not be
    finished on MangaDot because the login had expired. They are finished now.
    When it happens again, on_batch_event("batch_left_open") names the batch.

    abort_event: an optional threading.Event the caller keeps a
    reference to. If provided, setting it from another thread (e.g. a
    GUI's "cancel"/"stop background work" handler) will interrupt this
    batch at the next retry/chunk/verify-poll boundary - the same
    mechanism already used internally for session-expiry pauses. If not
    provided, a fresh event is created and used only internally, exactly
    as before (this batch simply can't be cancelled from outside).

    pause_event: like abort_event, but for a resumable pause rather than
    a cancellation. Files that were mid-transfer when paused report
    their exact upload_location/offset via on_file_paused(file_info,
    upload_location, offset, fully_uploaded) instead of being counted as
    failed - the caller is responsible for persisting that (see
    config.save_paused_upload()) and later resuming via
    resume_paused_upload(). Deliberately NOT threaded through the return
    tuple: the only real caller does a strict 3-value unpack of this
    function's return, so changing that shape would break it. A
    callback matches the existing on_batch_event pattern instead.

    Files not yet started when the pause takes effect (still queued,
    never got as far as executor.submit) are reported via
    on_file_paused too, with upload_location=None and offset=0 - on
    resume they're simply re-queued from scratch, since there's nothing
    server-side to verify for a file that was never sent.

    resume_hints: an optional dict, keyed the same way as
    per_file_group_map/per_file_scanlator_map (norm_filepath ->
    {"upload_location": str, "offset": int, "fully_uploaded": bool}).
    Threaded through to upload_file_tus's resume_hint parameter for any
    file that has an entry - see resume_paused_upload(), which is
    responsible for populating this only with entries it has already
    verified against the server.

    file_controls: an optional dict the CALLER creates and keeps a
    reference to, mapping norm_filepath -> uploader.FileControl(). If a
    file's norm_filepath has an entry, that FileControl is passed
    through to upload_file_tus for that file, letting the caller
    pause/resume/cancel that single file independently of the rest of
    the batch (e.g. a GUI's per-row right-click menu) without affecting
    any other file's transfer or the batch-wide abort_event/pause_event.
    Files with no entry behave exactly as before (batch-wide control
    only) - this parameter is purely additive. The caller is
    responsible for creating one FileControl per file up front (before
    calling process_uploads) if it wants this; process_uploads never
    creates or removes entries from this dict itself.

    on_file_cancelled: like on_file_paused, but for a per-file cancel
    (file_control.cancel()) specifically - called as
    on_file_cancelled(file_info) once that file's worker actually stops
    and returns "Aborted"/"Cancelled" for reasons attributable to its
    OWN FileControl rather than the batch. This is a courtesy signal
    only (mark_failed already handles putting the file in the normal
    failed/reasons return either way) - it exists so a GUI can, for
    example, distinguish "I cancelled this one file on purpose" from "it
    failed for a real network/server reason" without inspecting the
    error string.

    per_file_language_map: an optional dict, keyed the same way as
    per_file_group_map/per_file_scanlator_map (norm_filepath -> language
    code). A file with an entry here uploads under THAT language instead
    of the batch-wide `language` argument - resolved per-file at the
    same point group/scanlator overrides already are, then passed
    through to upload_file_tus's own `language` parameter (which was
    already a plain per-call argument even before this - only the batch
    layer above it ever assumed one language for the whole run). Files
    with no entry use `language` unchanged, exactly like the other two
    per-file maps. NOTE: does NOT split BATCH_INIT_ENDPOINT chunks by
    language - confirmed via live test that the server assigns each
    chapter's language from its own TUS upload metadata, not from
    batch-init's `language` field, so mixed-language files safely share
    one chunk/batch_id."""
    progress_callback = progress_callback or _NoOpProgress()
    on_batch_event = on_batch_event or (lambda event, **kwargs: None)
    on_file_paused = on_file_paused or (lambda *a, **kw: None)
    on_file_cancelled = on_file_cancelled or (lambda *a, **kw: None)
    resume_hints = resume_hints or {}
    file_controls = file_controls or {}

    per_file_group_map = per_file_group_map or {}
    per_file_scanlator_map = per_file_scanlator_map or {}
    per_file_language_map = per_file_language_map or {}

    if is_group_upload is None:
        is_group_upload = bool(group_ids) or any(per_file_group_map.values())

    chunks = [files_to_upload[i:i + MAX_BATCH_SIZE] for i in range(0, len(files_to_upload), MAX_BATCH_SIZE)]

    failed_chapters = []
    failure_reasons = {}
    session_expired = False
    abort_event      = abort_event if abort_event is not None else threading.Event()

    shared_upload_session = build_shared_upload_session(req_session)
    auth_guard = net.AuthGuard(req_session, abort_event)
    pending_complete_events = []
    verified_candidates = []
    upload_start_ts = time.time()

    def mark_failed(name, reason, status):
        progress_callback(name, status, 1.0)
        if name not in failed_chapters:
            failed_chapters.append(name)
        failure_reasons[name] = reason

    compress = config_mod.get_mangadot_compression()
    compressor.remove_old_copies(config_mod.upload_copies_dir())

    def control_for(f):
        norm_path = f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"])
        return file_controls.get(norm_path)

    def finish_batch(batch_id, abort):
        evt = _enqueue_batch_complete(
            batch_id,
            req_session.cookies.copy(),  # dict() raises CookieConflictError on duplicate names
            dict(req_session.headers),
            dict(req_session.proxies) if req_session.proxies else {},
            req_session.verify,
            abort,
            on_batch_event,
        )
        if evt is not None:
            pending_complete_events.append(evt)

    try:
        for batch_id in open_batches or ():
            finish_batch(batch_id, abort_event)
        if open_batches:
            on_batch_event("open_batches_sent", batch_ids=list(open_batches))
        with concurrent.futures.ThreadPoolExecutor(max_workers=thread_count) as executor:
            for chunk in chunks:
                # A file individually paused/cancelled before its chunk
                # ever started (still queued, never reached
                # executor.submit) needs to be pulled out of this chunk
                # here - upload_file_tus can only honor a per-file
                # FileControl once it's actually running, so a file
                # that's paused/cancelled while still waiting in the
                # queue would otherwise upload anyway.
                still_queued = []
                for f in chunk:
                    fc = control_for(f)
                    if fc is not None and fc.is_cancelled():
                        mark_failed(f["filename"], "Cancelled", "❌ Cancelled")
                        on_file_cancelled(f)
                    elif (pause_event is not None and pause_event.is_set()) or (fc is not None and fc.is_paused()):
                        on_file_paused(f, None, 0, False)
                    else:
                        still_queued.append(f)
                chunk = still_queued
                if not chunk:
                    continue

                if session_expired:
                    for f in chunk:
                        mark_failed(f["filename"], "Paused — session expired before upload", "⏸️ Paused (Session)")
                    continue

                chapters_payload = []
                for f in chunk:
                    raw_title = f.get("title")
                    if not raw_title or not str(raw_title).strip():
                        try:
                            raw_title = f"Chapter {float(f.get('number', 0)):g}"
                        except Exception:
                            raw_title = f"Chapter {f.get('number', 0)}"
                    chapters_payload.append({
                        "chapter_number": f["number"] if upload_type == "chapter" else 0,
                        "volume_number": f["number"] if upload_type == "volume" else None,
                        "chapter_title": str(raw_title).strip()
                    })

                chunk_group_ids = set(group_ids) if group_ids else set()
                for f in chunk:
                    f_groups = per_file_group_map.get(f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"]))
                    if f_groups:
                        chunk_group_ids.update(f_groups)
                init_payload = {
                    "manga_id": manga_id,
                    "language": language,
                    "group_ids": list(chunk_group_ids),
                    "type": upload_type,
                    "chapters": chapters_payload,
                }
                if not chunk_group_ids and scanlator_name:
                    init_payload["scanlator_name"] = scanlator_name
                try:
                    batch_id, init_err = auth_guard.run(
                        lambda: _init_batch(req_session, init_payload, abort_event)
                    )
                except ApiProblemError as e:
                    batch_id, init_err = None, str(e)
                except SessionExpiredError as e:
                    session_expired = True
                    abort_event.set()
                    on_batch_event(
                        "session_expired",
                        status_code=getattr(e, "status_code", None),
                        is_cf_challenge=bool(getattr(e, "is_cf_challenge", False)),
                        login_ok=bool(getattr(e, "login_ok", False)),
                        reason=str(e),
                    )
                    for f in chunk:
                        mark_failed(f["filename"], "Paused — authentication expired", "⏸️ Paused (Auth)")
                    continue
                if not batch_id:
                    on_batch_event("batch_init_failed", error=str(init_err)[:80])
                    for f in chunk:
                        mark_failed(f["filename"], f"Batch init failed: {str(init_err)[:80]}", "❌ Batch Init Failed")
                    continue

                # Sliding-window submission instead of "submit the whole
                # chunk, let the executor's internal queue throttle it":
                # with 41 files and thread_count=4, submitting all 41 up
                # front means 37 futures sit unscheduled inside the
                # executor with nothing checking their FileControl until
                # the executor happens to reach them - a right-click
                # Pause/Cancel on one of those rows would silently do
                # nothing until its turn came up, sometimes much later,
                # sometimes never in practice. Instead: submit only as
                # many as thread_count, and submit each NEXT file only
                # once a slot frees up - re-checking that next file's
                # FileControl/pause_event/abort_event right before that
                # submission, so a pause/cancel clicked while a file is
                # still waiting for a slot is honored immediately rather
                # than only once it's already running.
                pending = list(chunk)
                futures = {}
                file_meta = {}
                chunk_had_success = False
                covers_to_set = []

                def _submit_next():
                    """Pops and submits files from `pending` until either
                    the window is full (len(futures) == thread_count) or
                    `pending` is empty. Files that are paused/cancelled
                    via their FileControl right at this moment are
                    reported and skipped instead of submitted - this is
                    the check that a batch-submit-everything approach
                    was missing for anything past the first thread_count
                    files."""
                    while pending and len(futures) < auth_guard.thread_limit(thread_count):
                        f = pending.pop(0)
                        fc = control_for(f)
                        if fc is not None and fc.is_cancelled():        # only this file, by the user
                            mark_failed(f["filename"], "Cancelled", "❌ Cancelled")
                            on_file_cancelled(f)
                            continue
                        if (pause_event is not None and pause_event.is_set()) or (fc is not None and fc.is_paused()):
                            on_file_paused(f, None, 0, False)
                            continue
                        if session_expired:                 # still to be sent, once signed in again
                            mark_failed(f["filename"], "Paused — session expired before upload", "⏸️ Paused (Session)")
                            continue
                        if abort_event.is_set():
                            mark_failed(f["filename"], "Cancelled", "❌ Cancelled")
                            continue

                        norm_path = f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"])
                        file_specific_groups = per_file_group_map.get(norm_path)
                        file_specific_scanlator = per_file_scanlator_map.get(norm_path)
                        file_specific_language = per_file_language_map.get(norm_path)
                        resume_hint = resume_hints.get(norm_path)

                        if file_specific_scanlator:
                            resolved_group_ids = []
                            has_file_specific_group = False
                            resolved_scanlator = file_specific_scanlator
                        else:
                            has_file_specific_group = bool(file_specific_groups)
                            resolved_group_ids = file_specific_groups if file_specific_groups is not None else group_ids
                            resolved_scanlator = scanlator_name

                        resolved_language = file_specific_language if file_specific_language else language
                        file_meta[f["filename"]] = {
                            "group_ids": resolved_group_ids,
                            "has_file_specific_group": has_file_specific_group,
                            "scanlator_name": resolved_scanlator,
                            "language": resolved_language,
                        }

                        server_stitches, stitch = compressor.stitch_choice(
                            stitch_spreads, f.get("norm_filepath") or parser_mod.norm_filepath(f["filepath"]))
                        future = executor.submit(
                            _upload_one, req_session, f, manga_id,
                            resolved_group_ids,
                            upload_type, batch_id, resolved_language, resolved_scanlator,
                            abort_event=abort_event,
                            verify_timeout=verify_timeout, current_user_id=current_user_id,
                            is_group_upload=is_group_upload, has_file_specific_group=has_file_specific_group,
                            upload_session=shared_upload_session, progress_callback=progress_callback,
                            pause_event=pause_event, resume_hint=resume_hint, file_control=fc,
                            skip_verification=True, thread_count=thread_count,
                            stitch_spreads=server_stitches, stitch=stitch, on_offset=on_file_offset,
                            compress=compress,
                            defer_verification=(not skip_verification and verify_timeout > 0),
                            auth_guard=auth_guard,
                        )
                        futures[future] = f

                def _handle_one_result(future):
                    nonlocal chunk_had_success, session_expired
                    f_info = futures.pop(future)
                    fc = control_for(f_info)
                    try:
                        result = future.result()
                        if result.get('paused') and fc is not None and fc.is_cancelled():
                            mark_failed(f_info["filename"], "Cancelled", "❌ Cancelled")
                            on_file_cancelled(f_info)
                        elif result.get('paused'):
                            on_file_paused(
                                f_info, result.get('upload_location'), result.get('offset', 0),
                                result.get('fully_uploaded', False),
                            )
                            progress_callback(result['key'], "⏸️ Paused", result.get('offset', 0) / max(result.get('sent_size') or f_info.get('size', 1), 1))
                        elif result['success']:
                            chunk_had_success = True
                            if result.get('warning'):
                                on_batch_event("file_warning", filename=f_info['filename'], warning=result['warning'])
                            if not skip_verification and verify_timeout > 0:
                                meta = file_meta.get(f_info["filename"], {})
                                verified_candidates.append({
                                    "key": f_info["filename"],
                                    "number": f_info.get("number"),
                                    "group_ids": meta.get("group_ids") or [],
                                    "has_file_specific_group": bool(meta.get("has_file_specific_group")),
                                    "scanlator_name": meta.get("scanlator_name"),
                                    "language": meta.get("language") or language,
                                    "size": result.get("sent_size") or f_info.get("size", 1),
                                    "already_exists": bool(result.get("already_exists")),
                                })
                            elif not result.get('warning') and not result.get("already_exists"):
                                size_val = result.get("sent_size") or f_info.get("size", 1)
                                progress_callback(f_info["filename"], "✅ Uploaded", 1.0, current=size_val, total=size_val, speed=0.0, eta=0.0)
                            if upload_type == "volume" and auto_volume_cover and not result.get("already_exists"):
                                # Done after the chunk's uploads finish (not here, which
                                # would stall result handling for up to ~45s per cover).
                                covers_to_set.append(f_info)
                        else:
                            # A per-file cancel (as opposed to a genuine
                            # upload failure) surfaces here as an
                            # ordinary "Aborted" result, same as a
                            # batch-wide abort would - the
                            # is_cancelled() check tells us which one
                            # actually caused it, purely so
                            # on_file_cancelled can fire for the GUI.
                            if fc is not None and fc.cancel_event.is_set():
                                on_file_cancelled(f_info)
                                mark_failed(result['key'], "Cancelled", "❌ Cancelled")
                            else:
                                mark_failed(result['key'], result.get('error', 'Unknown error'), f"❌ {result['error']}")
                    except SessionExpiredError as e:
                        session_expired = True
                        abort_event.set()
                        on_batch_event(
                            "session_expired",
                            status_code=getattr(e, "status_code", None),
                            is_cf_challenge=bool(getattr(e, "is_cf_challenge", False)),
                            login_ok=bool(getattr(e, "login_ok", False)),
                            reason=str(e),
                        )
                        mark_failed(f_info["filename"], "Paused — authentication expired", "⏸️ Paused (Auth)")

                try:
                    _submit_next()
                    while futures:
                        done, _ = concurrent.futures.wait(
                            list(futures.keys()), return_when=concurrent.futures.FIRST_COMPLETED
                        )
                        for done_future in done:
                            _handle_one_result(done_future)
                        # A slot just freed up - if the batch/this file's
                        # pause/cancel wasn't set, pull the next waiting
                        # file in immediately, checking IT fresh too.
                        _submit_next()
                    # Anything left in `pending` here means pause/cancel
                    # emptied the window before every file got a turn -
                    # already reported via on_file_paused/on_file_cancelled
                    # inside _submit_next(), nothing further to do.
                except KeyboardInterrupt:
                    abort_event.set()
                    for f in futures:
                        f.cancel()
                    raise

                for f_info in covers_to_set:
                    cover_ok, cover_err = _upload_volume_cover_with_retry(req_session, manga_id, f_info)
                    if cover_ok:
                        on_batch_event("volume_cover_set", filename=f_info['filename'], volume=f_info.get('number'))
                    else:
                        logging.warning("Auto volume cover failed for Vol. %s: %s", f_info.get("number"), cover_err)
                        on_batch_event("volume_cover_failed", filename=f_info['filename'],
                                       volume=f_info.get('number'), error=cover_err)

                if chunk_had_success and session_expired:
                    on_batch_event("batch_left_open", batch_id=batch_id)
                elif chunk_had_success:
                    # Enqueue for serialized, rate-limit-protected completion via the centralized daemon worker.
                    # Also after a cancel: what was sent before it stays on MangaDot.
                    finish_batch(batch_id, None if abort_event.is_set() else abort_event)

        cancelled_until = None
        for evt in pending_complete_events:
            while not evt.is_set():
                if abort_event.is_set():
                    cancelled_until = cancelled_until or time.monotonic() + 5
                    if session_expired or time.monotonic() > cancelled_until:
                        break
                evt.wait(timeout=0.2)

        if session_expired or abort_event.is_set():     # sent, but nobody can look any more
            for rec in verified_candidates:
                progress_callback(rec["key"], "✅ Uploaded", 1.0, current=rec["size"], total=rec["size"], speed=0.0, eta=0.0)

        if not skip_verification and verify_timeout > 0 and verified_candidates and not session_expired and not abort_event.is_set():
            try:
                _run_batch_verification(
                    req_session, verified_candidates, manga_id, upload_type,
                    verify_timeout, current_user_id, is_group_upload,
                    abort_event, progress_callback, on_batch_event, mark_failed,
                    since=upload_start_ts, auth_guard=auth_guard,
                )
            except SessionExpiredError as e:
                session_expired = True
                abort_event.set()
                on_batch_event(
                    "session_expired",
                    status_code=getattr(e, "status_code", None),
                    is_cf_challenge=bool(getattr(e, "is_cf_challenge", False)),
                    login_ok=bool(getattr(e, "login_ok", False)),
                    reason=str(e),
                )
    except KeyboardInterrupt:
        abort_event.set()
        raise
    finally:
        shared_upload_session.close()

    return failed_chapters, session_expired, failure_reasons


def resume_paused_upload(paused_state, req_session, progress_callback=None,
                          on_batch_event=None, abort_event=None,
                          pause_event=None, on_file_paused=None,
                          file_controls=None, on_file_cancelled=None,
                          only_filenames=None, on_file_offset=None):
    """Resumes a previously-paused upload batch from persisted state
    (see config.load_paused_upload()/save_paused_upload()).

    only_filenames: an optional set/list of filenames. If given, ONLY
    those files from paused_state["files"] are resumed - everything
    else in the paused state is left untouched (i.e. NOT touched,
    re-queued, or removed from disk here). This is what a GUI's
    per-file "Resume" (as opposed to "Resume all") should pass: resume
    exactly the one file the user right-clicked, without pulling every
    other still-paused file back into this run too. The caller remains
    responsible for updating/re-persisting config's paused-upload state
    afterwards to reflect which files are no longer paused (see
    upload_progress_screen._persist_paused_state - the same
    incremental-save pattern applies to a partial resume).

    file_controls / on_file_cancelled: threaded straight through to
    process_uploads() - see its docstring. Lets per-file pause/cancel
    keep working across a resume the same as it does on a fresh upload.

    Nothing in paused_state is trusted blindly. For every file that had
    an upload_location recorded (i.e. was actually mid-transfer when
    paused), this sends a real HEAD request to that URL first and asks
    the server what offset it actually has right now - a TUS upload
    session can expire server-side, especially across a pause spanning
    an app restart, and the only way to know is to ask. Three outcomes
    per file:

    - Server confirms the same offset (or a higher one, e.g. if a
      resync happened before the pause was noticed) -> resume from
      the server-confirmed offset via upload_file_tus's resume_hint.
    - Server responds but with a LOWER offset than we saved (unusual,
      but possible if the server-side record was somehow rolled back) ->
      trust the server's lower number, not our stale local one.
    - HEAD fails entirely (404/410/timeout/anything) -> this upload
      session is gone. Fall back to a completely fresh upload for that
      one file, starting a new TUS session from byte 0. This is safe -
      it just means that file re-uploads instead of resuming - but
      silently treating a dead session as resumable would either fail
      outright or, worse, upload corrupted/misaligned data.

    Files with fully_uploaded=True (paused during verification polling,
    after their bytes were already 100% sent) skip the HEAD check
    entirely - there's no TUS session to verify, they just need
    verification polling picked back up.

    Files with no upload_location at all (paused before they'd even
    started) are simply re-queued from scratch, same as any normal
    upload of that file.

    Returns the same (failed_chapters, session_expired, failure_reasons)
    tuple as process_uploads(), plus a dict of per-file resume outcomes
    ({"resumed": [...], "restarted": [...], "not_started": [...]}) via
    on_batch_event("resume_summary", ...) so the caller can tell the
    user what actually happened (e.g. "2 files resumed, 1 had to
    restart because its upload session expired").
    """
    on_batch_event = on_batch_event or (lambda event, **kwargs: None)

    batch_config = paused_state["batch_config"]
    saved_files = paused_state["files"]
    if only_filenames is not None:
        only_filenames = set(only_filenames)
        saved_files = [f for f in saved_files if f["filename"] in only_filenames]

    shared_session = build_shared_upload_session(req_session)
    auth_guard = net.AuthGuard(req_session, abort_event)
    resume_hints = {}
    files_to_upload = []
    resumed, restarted, not_started = [], [], []

    try:
        for f in saved_files:
            norm_path = parser_mod.norm_filepath(f["filepath"])
            files_to_upload.append(f)

            upload_location = f.get("upload_location")
            if not upload_location:
                logging.debug("resume_paused_upload: %r has no upload_location, will restart from scratch", f["filename"])
                not_started.append(f["filename"])
                continue

            if f.get("fully_uploaded"):
                logging.debug("resume_paused_upload: %r already fully_uploaded, skipping HEAD check", f["filename"])
                resume_hints[norm_path] = {
                    "upload_location": None, "offset": f["size"], "fully_uploaded": True,
                }
                resumed.append(f["filename"])
                continue

            logging.debug("resume_paused_upload: %r sending HEAD to %s to verify offset (timeout up to 40s)...",
                          f["filename"], upload_location)
            try:
                server_offset = auth_guard.run(lambda: _tus_offset(shared_session, upload_location))
            except ApiProblemError as e:
                logging.debug("resume_paused_upload: offset check for %r refused: %s", f["filename"], e)
                server_offset = None
            logging.debug("resume_paused_upload: %r HEAD returned server_offset=%s", f["filename"], server_offset)
            if server_offset is None:
                # Dead/expired session - this file starts over completely.
                restarted.append(f["filename"])
                continue

            resume_hints[norm_path] = {
                "upload_location": upload_location,
                "offset": min(server_offset, f["size"]),
                "fully_uploaded": False,
            }
            resumed.append(f["filename"])
    finally:
        shared_session.close()

    logging.debug("resume_paused_upload: HEAD-verification pass done - resumed=%s restarted=%s not_started=%s",
                  resumed, restarted, not_started)
    on_batch_event("resume_summary", resumed=resumed, restarted=restarted, not_started=not_started)

    logging.debug("resume_paused_upload: handing off %d file(s) to process_uploads()", len(files_to_upload))
    return process_uploads(
        files_to_upload, req_session,
        batch_config["manga_id"], batch_config["group_ids"],
        batch_config["upload_type"], batch_config["language"],
        batch_config["scanlator_name"], batch_config["thread_count"],
        per_file_group_map=batch_config.get("per_file_group_map"),
        verify_timeout=batch_config.get("verify_timeout", MAX_VERIFY_SECONDS),
        current_user_id=batch_config.get("current_user_id"),
        is_group_upload=batch_config.get("is_group_upload"),
        progress_callback=progress_callback,
        on_batch_event=on_batch_event,
        per_file_scanlator_map=batch_config.get("per_file_scanlator_map"),
        # Was missing: a resumed batch silently uploaded every file in the
        # batch-wide language, dropping per-file language choices.
        per_file_language_map=batch_config.get("per_file_language_map"),
        open_batches=batch_config.get("open_batches"),
        on_file_offset=on_file_offset,
        abort_event=abort_event,
        pause_event=pause_event,
        on_file_paused=on_file_paused,
        resume_hints=resume_hints,
        file_controls=file_controls,
        on_file_cancelled=on_file_cancelled,
        skip_verification=batch_config.get("skip_verification", False),
        stitch_spreads=batch_config.get("stitch_spreads", False),
        auto_volume_cover=batch_config.get("auto_volume_cover", False),
    )


def write_failed_log(manga_id, failed_chapters, failure_reasons, log_dir=None):
    import datetime
    if log_dir is None:
        # The old default was a CWD-relative "logs/", which silently landed
        # somewhere else whenever the app wasn't launched from its own folder
        # (and sat in a read-only install directory under Program Files).
        # The per-user cache dir is where the rest of the app's durable
        # state lives, so failed-upload reports go there too.
        log_dir = str(config_mod.CACHE_DIR / "logs")
    safe_id = str(manga_id) if manga_id else "unknown"
    timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    failed_log_name = os.path.join(log_dir, f"failed_manga_{safe_id}_{timestamp}.txt")
    try:
        os.makedirs(log_dir, exist_ok=True)
        with open(failed_log_name, "w", encoding="utf-8") as f:
            f.write(f"# Failed uploads for manga {safe_id} — {timestamp}\n")
            f.write(f"# {BASE_URL}/manga/{safe_id}\n")
            f.write("# <filename>\t<reason>\n\n")
            for chap in sorted(failed_chapters, key=parser_mod.natural_sort_key):
                reason = failure_reasons.get(chap, "Unknown error")
                f.write(f"{chap}\t{reason}\n")
        return failed_log_name
    except OSError as e:
        logging.warning(f"Could not write failed-uploads log to {failed_log_name}: {e}")
        return None