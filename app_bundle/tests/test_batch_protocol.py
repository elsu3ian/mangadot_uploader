"""Offline protocol tests for batch/init and /complete in mangadot-cli-public.

Covers both app_bundle/mangadot_app/uploader.py and the root CLI mangadot.py.
Every HTTP request is mocked; nothing reaches mangadot.net.
"""
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

APP_BUNDLE = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_BUNDLE.parent
sys.path.insert(0, str(APP_BUNDLE))
sys.path.insert(1, str(REPO_ROOT))

from mangadot_app import uploader
try:
    import mangadot as cli_mod
except ImportError:
    cli_mod = None


class _FakeResponse:
    def __init__(self, status_code=200, body=None, headers=None, text=""):
        self.status_code = status_code
        self._body = body
        self.headers = dict(headers or {})
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("no JSON body")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}", response=self)


def _duplicate_cookie_session():
    sess = requests.Session()
    sess.cookies.set("ory_kratos_session", "tok1", domain="mangadot.net")
    sess.cookies.set("ory_kratos_session", "tok2", domain=".mangadot.net")
    sess.headers.update({"Origin": "https://mangadot.net", "Content-Length": "999"})
    return sess


def _make_files(count):
    return [
        {
            "filename": f"ch_{i:03d}.cbz",
            "filepath": f"/tmp/ch_{i:03d}.cbz",
            "norm_filepath": f"/tmp/ch_{i:03d}.cbz",
            "number": i,
            "title": f"Chapter {i}",
            "size": 1024,
        }
        for i in range(1, count + 1)
    ]


class TestBatchSizeAndAttribution(unittest.TestCase):
    def test_max_batch_size_is_100_in_both_engines(self):
        self.assertEqual(uploader.MAX_BATCH_SIZE, 100)
        if cli_mod is not None:
            self.assertEqual(cli_mod.MAX_BATCH_SIZE, 100)

    def test_100_files_single_batch_101_files_two_batches_uploader(self):
        init_calls = []
        complete_calls = []

        def fake_init(req_session, payload, abort_event):
            init_calls.append(payload)
            return f"b_{len(init_calls)}", None

        def fake_enqueue(batch_id, *args, **kwargs):
            complete_calls.append(batch_id)
            ev = threading.Event()
            ev.set()
            return ev

        sess = _duplicate_cookie_session()
        with patch.object(uploader, "_init_batch", side_effect=fake_init), \
                patch.object(uploader, "_enqueue_batch_complete", side_effect=fake_enqueue), \
                patch.object(uploader, "upload_file_tus", return_value={"key": "x", "success": True}), \
                patch.object(uploader, "build_shared_upload_session", return_value=MagicMock()):
            failed, expired, reasons = uploader.process_uploads(
                _make_files(100), sess, 42, [10], "chapter", "en", "ShouldOmit", 2,
                skip_verification=True,
            )
            self.assertEqual(failed, [], reasons)
            self.assertFalse(expired)
            self.assertEqual(len(init_calls), 1)
            self.assertEqual(len(complete_calls), 1)
            self.assertEqual(len(init_calls[0]["chapters"]), 100)
            self.assertNotIn("scanlator_name", init_calls[0])

            init_calls.clear()
            complete_calls.clear()
            failed, expired, reasons = uploader.process_uploads(
                _make_files(101), sess, 42, [], "chapter", "en", "SoloScan", 2,
                skip_verification=True,
            )
            self.assertEqual(failed, [], reasons)
            self.assertEqual([len(p["chapters"]) for p in init_calls], [100, 1])
            self.assertEqual(complete_calls, ["b_1", "b_2"])
            self.assertEqual(init_calls[0]["scanlator_name"], "SoloScan")

    @unittest.skipIf(cli_mod is None, "standalone CLI mangadot.py not present")
    def test_101_files_two_batches_and_attribution_cli(self):
        init_calls = []
        complete_calls = []

        def fake_init(req_session, payload, abort_event):
            init_calls.append(payload)
            return f"cb_{len(init_calls)}", None

        def fake_complete(batch_id, req_session, abort_event):
            complete_calls.append(batch_id)
            ev = threading.Event()
            ev.set()
            return ev

        sess = _duplicate_cookie_session()
        dummy_renderer = MagicMock()
        with patch.object(cli_mod, "UIRenderer", return_value=dummy_renderer), \
                patch.object(cli_mod, "_init_batch", side_effect=fake_init), \
                patch.object(cli_mod, "_send_batch_complete", side_effect=fake_complete), \
                patch.object(cli_mod, "upload_file_tus_worker", return_value={"key": "x", "success": True}), \
                patch.object(cli_mod, "_build_shared_upload_session", return_value=MagicMock()):
            failed, expired, reasons, paused = cli_mod.process_uploads(
                _make_files(101), sess, 42, [10], "chapter", "en", "ShouldOmit", 2,
                skip_verification=True,
            )
            self.assertEqual(failed, [], reasons)
            self.assertFalse(expired)
            self.assertEqual(paused, {})
            self.assertEqual([len(p["chapters"]) for p in init_calls], [100, 1])
            self.assertEqual(complete_calls, ["cb_1", "cb_2"])
            self.assertNotIn("scanlator_name", init_calls[0])


class TestBatchCompleteProtocol(unittest.TestCase):
    def setUp(self):
        self._orig_u_interval = uploader._BATCH_COMPLETE_MIN_INTERVAL
        self._orig_u_last = uploader._LAST_BATCH_COMPLETE_TIME
        uploader._BATCH_COMPLETE_MIN_INTERVAL = 0.0
        uploader._LAST_BATCH_COMPLETE_TIME = 0.0
        if cli_mod is not None:
            self._orig_c_interval = cli_mod._BATCH_COMPLETE_MIN_INTERVAL
            self._orig_c_last = cli_mod._LAST_BATCH_COMPLETE_TIME
            cli_mod._BATCH_COMPLETE_MIN_INTERVAL = 0.0
            cli_mod._LAST_BATCH_COMPLETE_TIME = 0.0

    def tearDown(self):
        uploader._BATCH_COMPLETE_MIN_INTERVAL = self._orig_u_interval
        uploader._LAST_BATCH_COMPLETE_TIME = self._orig_u_last
        if cli_mod is not None:
            cli_mod._BATCH_COMPLETE_MIN_INTERVAL = self._orig_c_interval
            cli_mod._LAST_BATCH_COMPLETE_TIME = self._orig_c_last

    def test_uploader_complete_sends_json_pops_content_length_and_handles_dup_cookies(self):
        sent = []
        sess = _duplicate_cookie_session()

        def fake_post(url, **kwargs):
            sent.append((url, dict(fake_session.headers), kwargs))
            return _FakeResponse(204)

        fake_session = MagicMock()
        fake_session.headers = {}
        fake_session.cookies = requests.cookies.RequestsCookieJar()
        fake_session.proxies = {}
        fake_session.post.side_effect = fake_post

        with patch.object(uploader.requests, "Session", return_value=MagicMock(__enter__=lambda s: fake_session, __exit__=lambda s, *a: False)):
            evt = uploader._enqueue_batch_complete(
                "batch_411",
                sess.cookies.copy(),
                dict(sess.headers),
                {},
                True,
                threading.Event(),
                None,
            )
            self.assertTrue(evt.wait(timeout=3.0))

        self.assertEqual(len(sent), 1)
        url, hdrs, kwargs = sent[0]
        self.assertTrue(url.endswith("/api/uploads/batch/batch_411/complete"))
        self.assertEqual(kwargs.get("json"), {})
        self.assertNotIn("Content-Length", hdrs)

    def test_uploader_complete_fails_fast_on_404_and_emits_event(self):
        events = []
        fake_session = MagicMock()
        fake_session.headers = {}
        fake_session.cookies = requests.cookies.RequestsCookieJar()
        fake_session.proxies = {}
        fake_session.post.return_value = _FakeResponse(404, {"detail": "not found"})

        with patch.object(uploader.requests, "Session", return_value=MagicMock(__enter__=lambda s: fake_session, __exit__=lambda s, *a: False)):
            evt = uploader._enqueue_batch_complete(
                "missing_b",
                {},
                {},
                {},
                True,
                threading.Event(),
                lambda ev, **kw: events.append((ev, kw)),
            )
            self.assertTrue(evt.wait(timeout=3.0))

        self.assertEqual(fake_session.post.call_count, 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "batch_complete_failed")
        self.assertEqual(events[0][1]["batch_id"], "missing_b")

    @unittest.skipIf(cli_mod is None, "standalone CLI mangadot.py not present")
    def test_cli_complete_sends_json_pops_content_length_and_drains_in_process_uploads(self):
        sess = _duplicate_cookie_session()
        sent = []
        fake_session = MagicMock()
        fake_session.headers = {}
        fake_session.cookies = requests.cookies.RequestsCookieJar()
        fake_session.proxies = {}

        def fake_post(url, **kwargs):
            sent.append((url, dict(fake_session.headers), kwargs))
            return _FakeResponse(204)

        fake_session.post.side_effect = fake_post

        with patch.object(cli_mod, "UIRenderer", return_value=MagicMock()), \
                patch.object(cli_mod, "_init_batch", return_value=("cli_b1", None)), \
                patch.object(cli_mod, "upload_file_tus_worker", return_value={"key": "ch_001.cbz", "success": True}), \
                patch.object(cli_mod, "_build_shared_upload_session", return_value=MagicMock()), \
                patch.object(cli_mod.requests, "Session", return_value=MagicMock(__enter__=lambda s: fake_session, __exit__=lambda s, *a: False)):
            failed, expired, reasons, _ = cli_mod.process_uploads(
                _make_files(1), sess, 42, [], "chapter", "en", "", 1, skip_verification=True,
            )

        self.assertEqual(failed, [], reasons)
        self.assertFalse(expired)
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0][0].endswith("/api/uploads/batch/cli_b1/complete"))
        self.assertEqual(sent[0][2].get("json"), {})
        self.assertNotIn("Content-Length", sent[0][1])

    def test_gui_and_cli_batched_verification_runs_after_complete_and_flags_rejected(self):
        sess = _duplicate_cookie_session()
        call_order = []

        class _CompleteEvt:
            def is_set(self):
                return True
            def wait(self, timeout=None):
                return True

        def fake_enqueue(*args, **kwargs):
            call_order.append("complete")
            return _CompleteEvt()

        def fake_fetch_uploads(s, **kwargs):
            import datetime
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            old_iso = "2020-01-01T00:00:00+00:00"
            call_order.append("verify_mine")
            return {
                "uploads": [
                    {"chapter_number": "1", "language": "en", "group_id": 10, "status": "rejected", "rejection_reason": "Old history", "date_added": old_iso},
                    {"chapter_number": "1", "language": "en", "group_id": 10, "status": "processing"},
                    {"chapter_number": "2", "language": "en", "group_id": 10, "status": "failed", "rejection_reason": "Bad pages", "date_added": now_iso},
                ]
            }

        files = _make_files(2)
        with patch("mangadot_app.uploader._init_batch", return_value=("b_ver", None)), \
                patch("mangadot_app.uploader.upload_file_tus", side_effect=[
                    {"key": files[0]["filename"], "success": True},
                    {"key": files[1]["filename"], "success": True},
                ]) as mock_tus, \
                patch("mangadot_app.uploader._enqueue_batch_complete", side_effect=fake_enqueue), \
                patch("mangadot_app.net.fetch_uploads_page", side_effect=fake_fetch_uploads) as mock_poll:
            failed, expired, reasons = uploader.process_uploads(
                files, sess, 42, [10], "chapter", "en", "", 2,
                verify_timeout=15, skip_verification=False,
            )

        self.assertFalse(expired)
        self.assertEqual(call_order, ["complete", "verify_mine"])
        self.assertEqual(mock_poll.call_count, 1)  # Single /mine request shared for both files
        self.assertEqual(mock_poll.call_args.kwargs.get("sort"), "date_desc")
        self.assertTrue(all(call.kwargs["skip_verification"] is True for call in mock_tus.call_args_list))
        self.assertEqual(failed, [files[1]["filename"]])
        self.assertIn("Bad pages", reasons[files[1]["filename"]])

        # CLI parity check (only when root CLI mangadot.py is present)
        if cli_mod is not None:
            cli_calls = []

            def fake_cli_complete(*args, **kwargs):
                cli_calls.append("complete")
                return _CompleteEvt()

            def fake_cli_poll(*args, **kwargs):
                cli_calls.append("verify_mine")
                return {
                    "uploads": [
                        {"chapter_number": "1", "language": "en", "group_id": 10, "status": "pending"},
                    ]
                }

            with patch.object(cli_mod, "UIRenderer", return_value=MagicMock()), \
                    patch.object(cli_mod, "_init_batch", return_value=("cli_ver", None)), \
                    patch.object(cli_mod, "upload_file_tus_worker", return_value={"key": "ch_001.cbz", "success": True}), \
                    patch.object(cli_mod, "_build_shared_upload_session", return_value=MagicMock()), \
                    patch.object(cli_mod, "_send_batch_complete", side_effect=fake_cli_complete), \
                    patch.object(cli_mod, "fetch_uploads_page", side_effect=fake_cli_poll) as mock_cli_poll:
                failed_cli, expired_cli, reasons_cli, _ = cli_mod.process_uploads(
                    _make_files(1), sess, 42, [10], "chapter", "en", "", 1,
                    verify_timeout=15, skip_verification=False,
                )

            self.assertEqual(failed_cli, [], reasons_cli)
            self.assertFalse(expired_cli)
            self.assertEqual(cli_calls, ["complete", "verify_mine"])
            self.assertEqual(mock_cli_poll.call_count, 1)

    def test_defer_verification_skips_premature_warning_and_409_checks_paginated_public(self):
        sess = _duplicate_cookie_session()
        statuses = []

        # 1. defer_verification=True must NOT attach "verification was skipped" warning
        mock_worker = MagicMock()
        mock_worker.post.return_value = _FakeResponse(409, {})
        res = uploader.upload_file_tus(
            session=sess,
            file_info={"filename": "ch_001.cbz", "filepath": __file__, "size": 100, "number": 1},
            manga_id=42, group_ids=[10], upload_type="chapter", batch_id="b",
            language="en", scanlator_name=None, abort_event=threading.Event(),
            upload_session=mock_worker,
            progress_callback=lambda fn, st, fr, **kw: statuses.append(st),
            skip_verification=True, defer_verification=True,
        )
        self.assertTrue(res["success"])
        self.assertIsNone(res.get("warning"))
        self.assertIn("Verifying... (0s)", statuses)

        # 2. HTTP 409 duplicate existing under a different group on page 2 is flagged
        class _CompleteEvt:
            def is_set(self): return True
            def wait(self, timeout=None): return True

        page1 = _FakeResponse(200, {"chapters": [{"chapter_number": str(i), "group_id": 99} for i in range(100)]})
        page2 = _FakeResponse(200, {"chapters": [{"chapter_number": "1", "group_id": 999}]})
        with patch("mangadot_app.uploader._init_batch", return_value=("b_dup", None)), \
                patch("mangadot_app.uploader.upload_file_tus", return_value={"key": "ch_001.cbz", "success": True, "already_exists": True}), \
                patch("mangadot_app.uploader._enqueue_batch_complete", return_value=_CompleteEvt()), \
                patch("mangadot_app.net.fetch_uploads_page", return_value={"uploads": [], "pagination": {"total_pages": 1}}), \
                patch("mangadot_app.uploader.build_shared_upload_session") as mock_shared:
            verify_sess = MagicMock()
            verify_sess.get.side_effect = [page1, page2]
            mock_shared.return_value = verify_sess
            failed, expired, reasons = uploader.process_uploads(
                _make_files(1), sess, 42, [10], "chapter", "en", "", 1,
                verify_timeout=15, skip_verification=False,
            )
        self.assertFalse(expired)
        self.assertEqual(failed, ["ch_001.cbz"])
        self.assertIn("different group", reasons["ch_001.cbz"])


class TestBatchInitRetries(unittest.TestCase):
    def _verify_429_retries_and_floor(self, mod):
        sess = MagicMock()
        sess.post.side_effect = [
            _FakeResponse(429, {}),
            _FakeResponse(429, {}),
            _FakeResponse(429, {}),
            _FakeResponse(429, {}),
            _FakeResponse(200, {"batch_id": "ok_5"}),
        ]
        sleeps = []
        with patch.object(mod, "_interruptible_sleep", side_effect=lambda d, *a: sleeps.append(d) or True):
            batch_id, err = mod._init_batch(sess, {"manga_id": 1}, threading.Event())
        self.assertEqual(batch_id, "ok_5")
        self.assertIsNone(err)
        self.assertEqual(sess.post.call_count, 5)
        self.assertEqual(len(sleeps), 4)
        self.assertTrue(all(d >= 10.0 for d in sleeps), sleeps)

    def test_uploader_init_retries_429_five_times_with_10s_floor(self):
        self._verify_429_retries_and_floor(uploader)

    @unittest.skipIf(cli_mod is None, "standalone CLI mangadot.py not present")
    def test_cli_init_retries_429_five_times_with_10s_floor(self):
        self._verify_429_retries_and_floor(cli_mod)

    def test_init_fails_fast_on_non_retryable_4xx(self):
        mods = (uploader,) + ((cli_mod,) if cli_mod is not None else ())
        for mod in mods:
            sess = MagicMock()
            sess.post.return_value = _FakeResponse(422, {"detail": "invalid"}, text='{"detail":"invalid"}')
            with patch.object(mod, "_interruptible_sleep") as sleep_mock:
                batch_id, err = mod._init_batch(sess, {"manga_id": 1}, threading.Event())
            self.assertIsNone(batch_id)
            self.assertIn("422", err)
            self.assertEqual(sess.post.call_count, 1)
            sleep_mock.assert_not_called()

    def test_init_raises_session_expired_on_401(self):
        mods = (uploader,) + ((cli_mod,) if cli_mod is not None else ())
        for mod in mods:
            sess = MagicMock()
            sess.post.return_value = _FakeResponse(401, {"detail": "auth"})
            with self.assertRaises(mod.SessionExpiredError):
                mod._init_batch(sess, {"manga_id": 1}, threading.Event())


if __name__ == "__main__":
    unittest.main()
