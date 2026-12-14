"""A refused request must not end an upload run while the login still works,
and the optimizer must always hand control back.

Uploads run through the real engines against a local HTTP server; nothing
reaches mangadot.net.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests

APP_BUNDLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_BUNDLE))
sys.path.insert(1, str(APP_BUNDLE.parent))

# "discover -s tests" skips the package's __init__, which keeps garbage collection
# off worker threads (it can free Qt widgets there and crash). Load it explicitly.
import tests  # noqa: F401
from mangadot_app import net, optimizer, uploader
try:
    import mangadot as cli_mod
except ImportError:
    cli_mod = None

BLOCK_PAGE = (403, "text/html", b"<!DOCTYPE html><title>Attention Required! | Cloudflare</title>")
NO_CODE_403 = (403, "application/json", b'{"detail":"try later"}')
PLAIN_401 = (401, "application/json", b'{"error":"Authentication required"}')


class _Site:
    """refuse(patch_number, upload_id) -> a response tuple to send instead of accepting the chunk."""

    def __init__(self, refuse=lambda n, uid: None, profile=None, refuse_post=None):
        """refuse_post: path prefix whose first POST is refused once, before any file data."""
        site = self
        self.refuse_post = refuse_post
        self.refuse, self.profile = refuse, profile
        self.lock = threading.Lock()
        self.uploads = self.patches = self.accepted = 0

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, code, ctype="application/json", body=b"{}", headers=()):
                self.send_response(code)
                for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), *headers):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _read(self):
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def do_POST(self):
                self._read()
                with site.lock:
                    refused = site.refuse_post and self.path.startswith(site.refuse_post)
                    if refused:
                        site.refuse_post = None
                if refused:
                    return self._send(*BLOCK_PAGE)
                if self.path.startswith("/api/tus"):
                    with site.lock:
                        site.uploads += 1
                        uid = site.uploads
                    return self._send(201, headers=[("Location", f"/api/tus/{uid}")])
                self._send(200, body=b'{"batch_id": "b1"}')

            def do_PATCH(self):
                size = len(self._read())
                with site.lock:
                    site.patches += 1
                    refused = site.refuse(site.patches, int(self.path.rsplit("/", 1)[1]))
                    site.accepted += not refused
                if refused:
                    return self._send(*refused)
                self._send(204, body=b"", headers=[("Upload-Offset", str(int(self.headers["Upload-Offset"]) + size))])

            def do_GET(self):
                self._send(*(site.profile or (200, "application/json", json.dumps({"profile": {"username": "u", "id": 1}}).encode())))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class TestRefusedRequestsDuringUpload(unittest.TestCase):
    FILES = 20

    def _upload(self, mod, site, threads=6):
        self.expiry = {}
        self.addCleanup(site.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        files = []
        for i in range(1, self.FILES + 1):
            path = os.path.join(tmp.name, f"ch_{i:03d}.cbz")
            Path(path).write_bytes(b"x" * 500)
            files.append({"filename": os.path.basename(path), "filepath": path, "size": 500, "number": i, "title": f"Ch {i}"})
        sess = requests.Session()
        sess.headers["Authorization"] = "Bearer still-good"
        guard_mod = net if mod is uploader else mod
        patches = [
            patch.object(mod, "BASE_URL", site.url), patch.object(guard_mod, "BASE_URL", site.url),
            patch.object(mod, "TUS_ENDPOINT", site.url + "/api/tus/"),
            patch.object(mod, "BATCH_INIT_ENDPOINT", site.url + "/api/uploads/batch/init"),
            patch.object(mod, "_BATCH_COMPLETE_MIN_INTERVAL", 0.0),
            patch.object(guard_mod, "AUTH_RETRY_DELAYS", (0.05, 0.05, 0.05)),
            patch.object(guard_mod, "AUTH_RECHECK_DELAY", 0.0),
        ]
        if mod is not uploader:
            patches.append(patch.object(mod, "UIRenderer", return_value=MagicMock()))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        if mod is uploader:
            report = {"on_batch_event": lambda ev, **kw: self.expiry.update(kw) if ev == "session_expired" else None}
        else:
            report = {"on_session_expired": lambda **kw: self.expiry.update(kw)}
        return mod.process_uploads(files, sess, 1, [1], "chapter", "en", None, threads, skip_verification=True, **report)[:3]

    def _each_engine(self):
        for name, mod in (("gui", uploader), ("cli", cli_mod)):
            if mod is not None:
                with self.subTest(engine=name):
                    yield mod

    def test_one_refusal_with_a_working_login_uploads_everything(self):
        for mod in self._each_engine():
            for refusal in (BLOCK_PAGE, NO_CODE_403, PLAIN_401):
                site = _Site(refuse=lambda n, uid: refusal if n == 5 else None)
                failed, expired, reasons = self._upload(mod, site)
                self.assertEqual((failed, expired), ([], False), reasons)
                self.assertEqual(site.accepted, self.FILES)

    def test_one_refusal_before_any_data_is_sent(self):
        for mod in self._each_engine():
            for path in ("/api/uploads/batch/init", "/api/tus"):
                site = _Site(refuse_post=path)
                failed, expired, reasons = self._upload(mod, site)
                self.assertIsNone(site.refuse_post)  # the refusal really happened
                self.assertEqual((failed, expired), ([], False), reasons)

    def test_burst_of_refusals_recovers(self):
        for mod in self._each_engine():
            tries = {}

            def refuse(n, uid):
                tries[uid] = tries.get(uid, 0) + 1
                return BLOCK_PAGE if 4 <= uid <= 12 and tries[uid] <= 2 else None

            site = _Site(refuse=refuse)
            failed, expired, reasons = self._upload(mod, site)
            self.assertEqual((failed, expired), ([], False), reasons)

    def test_dead_login_still_asks_for_a_token(self):
        for mod in self._each_engine():
            site = _Site(refuse=lambda n, uid: PLAIN_401 if n >= 5 else None, profile=PLAIN_401)
            failed, expired, _ = self._upload(mod, site)
            self.assertTrue(expired)
            self.assertTrue(failed)
            self.assertFalse(self.expiry["login_ok"])

    def test_lasting_challenge_asks_for_recovery(self):
        for mod in self._each_engine():
            site = _Site(refuse=lambda n, uid: BLOCK_PAGE, profile=BLOCK_PAGE)
            self.assertTrue(self._upload(mod, site)[1])

    def test_one_file_always_refused_fails_alone(self):
        for mod in self._each_engine():
            site = _Site(refuse=lambda n, uid: NO_CODE_403 if uid == 3 else None)
            failed, expired, reasons = self._upload(mod, site, threads=2)
            self.assertFalse(expired)
            self.assertEqual(len(failed), 1)
            self.assertIn("login is still valid", reasons[failed[0]])

    def test_working_login_with_every_upload_refused_stops_early(self):
        for mod in self._each_engine():
            site = _Site(refuse=lambda n, uid: NO_CODE_403)
            self.assertTrue(self._upload(mod, site, threads=2)[1])
            self.assertLess(site.uploads, self.FILES)
            self.assertTrue(self.expiry["login_ok"])

    def test_refusals_lower_parallel_uploads(self):
        guard = net.AuthGuard(MagicMock())
        self.assertEqual(guard.thread_limit(39), 39)
        guard._strikes = 1
        self.assertEqual(guard.thread_limit(39), 19)
        guard._strikes = 9
        self.assertEqual((guard.thread_limit(39), guard.thread_limit(2)), (4, 2))


class TestOptimizer(unittest.TestCase):
    def _optimizers(self):
        for mod in (optimizer, cli_mod):
            if mod is not None:
                with self.subTest(module=mod.__name__):
                    yield mod

    def _archive(self, members):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "a.cbz")
        with zipfile.ZipFile(path, "w") as z:
            for name in members:
                z.writestr(name, b"page " * 200)
        return path

    def test_chained_copy_after_an_optimized_file(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.cbz", "b.cbz"):
                Path(d, n).write_bytes(b"x")
            out = optimizer.handle_chained_unoptimized_files(
                d, [{"filename": "a.cbz"}, {"filename": "b.cbz", "skipped": True}], False)
            self.assertEqual(os.listdir(out), ["b.cbz"])

    def test_worker_finishes_when_an_archive_raises(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from mangadot_app.gui.optimizer_progress_screen import _OptimizationWorker
        worker = _OptimizationWorker(os.path.dirname(self._archive(["1.jpg"])), "chained", False, False, True, 85, 80, 1)
        finished = []
        worker.finished.connect(lambda d, res, e: finished.append(res))
        with patch.object(optimizer, "ensure_optimizer_deps"), \
                patch.object(optimizer, "optimize_cbz", side_effect=RuntimeError("password required")):
            worker.run()
        self.assertIn("password required", finished[0][0]["error"])

    def test_pingo_short_names_in_groups_and_exit_code_1_is_success(self):
        members = ["../evil.jpg", "C:/evil.jpg", "a:b?.png", "info.xml"] + [f"{'x' * 60}/{i:04d}_{'y' * 60}.jpg" for i in range(1200)]
        for mod in self._optimizers():
            path, runs = self._archive(members), []

            def fake_run(cmd, cwd=None, **kw):
                pages = [a for a in cmd[1:] if not a.startswith("-")]
                runs.append(len(pages))
                self.assertLess(len(" ".join(cmd)), 32000)
                for page in pages:
                    self.assertEqual(os.path.basename(page), page)
                    Path(cwd, page).write_bytes(b"s")
                return SimpleNamespace(returncode=1, stdout="", stderr="")

            with patch.object(mod.subprocess, "run", side_effect=fake_run):
                res = mod.optimize_cbz_pingo(path, "pingo.exe", replace=True)
            self.assertNotIn("error", res)
            self.assertNotIn("skipped", res)
            self.assertEqual(sum(runs), 1203)
            with zipfile.ZipFile(path) as z:
                self.assertEqual(len(z.namelist()), len(members))
                self.assertEqual(z.read("info.xml"), b"page " * 200)

    def test_pingo_crash_is_an_error_not_a_skip(self):
        for mod in self._optimizers():
            path = self._archive(["1.jpg"])
            with patch.object(mod.subprocess, "run", return_value=SimpleNamespace(returncode=3221225477, stdout="", stderr="")):
                self.assertIn("crashed", mod.optimize_cbz_pingo(path, "pingo.exe").get("error", ""))


if __name__ == "__main__":
    unittest.main()
