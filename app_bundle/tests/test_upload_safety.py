"""Nothing may get lost, end up at the wrong manga, or be called uploaded when it isn't.

The real upload code, with its screens, against a small MangaDot on this computer."""
import base64
import importlib.util
import io
import json
import os
import random
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import main
from mangadot_app import auth, compressor, config, net, parser, tokens, uploader, util
from mangadot_app.batch_job import SeriesJob
from mangadot_app.gui import picker_screen, title_review_screen
from mangadot_app.gui import upload_progress_screen as screen_mod
from mangadot_app.gui.multi_step_hosts import MultiSummaryScreen, MultiUploadHostScreen
from mangadot_app.gui.title_review_screen import TitleReviewScreen
from mangadot_app.gui.widgets import StatCard

ROOT = Path(__file__).resolve().parents[2]


def load_cli():
    if "mangadot_cli_safety" not in sys.modules:
        spec = importlib.util.spec_from_file_location("mangadot_cli_safety", ROOT / "mangadot.py")
        module = sys.modules["mangadot_cli_safety"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return sys.modules["mangadot_cli_safety"]


class _Site(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def answer(self, code=200, headers=(), body=b"{}"):
        self.send_response(code)
        for header in headers:
            self.send_header(*header)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def handle_any(self):
        site = self.server
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if site.login_dead:
            return self.answer(401, body=b'{"code":"auth_required"}')
        if self.path.endswith("/batch/init"):
            site.batches += 1
            return self.answer(body=b'{"batch_id":"b%d"}' % site.batches)
        if self.path == "/api/tus/":
            pairs = (p.strip().split(" ") for p in self.headers["Upload-Metadata"].split(",") if " " in p.strip())
            time.sleep(site.delay)
            site.uploads.append(SimpleNamespace(
                meta={k: base64.b64decode(v).decode() for k, v in pairs}, data=bytearray(),
                size=int(self.headers["Upload-Length"])))
            if site.dies_after and len(site.uploads) >= site.dies_after:
                site.login_dead = True
            return self.answer(201, [("Location", f"/api/tus/{len(site.uploads) - 1}")])
        if self.path.startswith("/api/tus/"):
            upload = site.uploads[int(self.path.rsplit("/", 1)[1])]
            if self.command == "PATCH":
                if int(self.headers["Upload-Offset"]) != len(upload.data):
                    return self.answer(409)
                time.sleep(site.delay)
                upload.data += body
            return self.answer(204 if self.command == "PATCH" else 200, [("Upload-Offset", str(len(upload.data)))])
        if self.path.startswith("/api/uploads/mine"):
            return self.answer(body=json.dumps(site.mine(parse_qs(urlparse(self.path).query))).encode())
        if self.path.endswith("/complete"):
            site.completed.append(self.path.split("/")[-2])
        return self.answer()

    do_GET = do_POST = do_PATCH = do_HEAD = handle_any


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *_args):
        pass

    def sent(self):
        """(manga, chapter) of everything that arrived completely."""
        return [(u.meta["manga_id"], u.meta["chapter_number"]) for u in self.uploads if len(u.data) == u.size]

    hidden = ()         # chapters that arrived, but that the site never lists

    def mine(self, query):
        """Every upload, newest first. The site could not read chapters 1 and 2."""
        page, limit = int(query["page"][0]), int(query["limit"][0])
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        rows = [{"chapter_number": float(number), "language": "en", "group_id": 9, "date_added": now,
                 "status": "failed" if float(number) <= 2 else "approved"} for _manga, number in self.sent()
                if number not in self.hidden]
        rows.sort(key=lambda row: -row["chapter_number"])
        return {"uploads": rows[(page - 1) * limit:page * limit], "pagination": {"total": len(rows)}}


class SafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.site = _Server(("127.0.0.1", 0), _Site)
        self.site.uploads, self.site.completed, self.site.batches = [], [], 0
        self.site.login_dead, self.site.dies_after, self.site.delay = False, 0, 0.02
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        self.url = f"http://127.0.0.1:{self.site.server_port}"
        self.boxes, self.screens = [], []
        cache = self.dir / "cache"
        for target, name, value in (
            (config, "CACHE_DIR", cache), (config, "DB_PATH", cache / "history.db"),
            (config, "STATE_DB_PATH", cache / "state.db"), (config, "CONFIG_PATH", cache / "config.json"),
            (config, "PAUSED_UPLOAD_PATH", cache / "paused.json"),
            (net, "BASE_URL", self.url), (uploader, "BASE_URL", self.url),
            (uploader, "TUS_ENDPOINT", f"{self.url}/api/tus/"),
            (uploader, "BATCH_INIT_ENDPOINT", f"{self.url}/api/uploads/batch/init"),
            (uploader, "RETRY_DELAY", 0.1), (uploader, "_BATCH_COMPLETE_MIN_INTERVAL", 0.01),
            (net, "AUTH_RECHECK_DELAY", 0.05), (net, "WRITE_LIMITER", net.WriteRateLimiter(1000, 1000)),
            (QMessageBox, "exec", lambda box: self.answer_box(box)), (QMessageBox, "clickedButton", lambda box: box.clicked_one),
            (QMessageBox, "information", lambda *a: self.boxes.append(a[2])),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        config.set_mangadot_compression(False)
        self.addCleanup(self.close_screens)

    def answer_box(self, box):
        """Every question is answered with its first button, or the one named in self.press."""
        self.boxes.append(box.text())
        wanted = getattr(self, "press", "")
        box.clicked_one = next((b for b in box.buttons() if wanted and wanted in b.text()), None) or box.buttons()[0]
        return 0

    def close_screens(self):
        for screen in self.screens:
            screen.stop_background_work()
        self.wait(lambda: False, 0.05)

    def wait(self, until, seconds=30):
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.003)
        return until()

    def files(self, numbers, folder="A", size=3000):
        made = []
        (self.dir / folder).mkdir(exist_ok=True)
        for number in numbers:
            path = self.dir / folder / f"Chapter {number}.cbz"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("1.jpg", b"\xff\xd8" + os.urandom(size))
            made.append({"filepath": str(path), "filename": path.name, "number": float(number),
                         "title": f"Chapter {number}", "size": path.stat().st_size, "groups": [], "group_ids": [],
                         "language": "en", "norm_filepath": parser.norm_filepath(str(path))})
        return made

    def session(self):
        session = requests.Session()
        session.headers["Authorization"] = "Bearer mdot_test_token"
        return session

    def upload(self, files, manga=1, threads=1, groups=(), **options):
        options.setdefault("skip_verification", True)
        options.setdefault("verify_timeout", 0)
        screen = screen_mod.UploadProgressScreen(
            files, self.session(), manga, list(groups), "chapter", "en", None, threads, **options)
        self.screens.append(screen)
        return screen

    def finish(self, screen):
        self.assertTrue(self.wait(screen.done_button.isEnabled), screen.status_label.text())
        got = []
        screen.upload_finished.connect(lambda failed, _elapsed: got.append(failed))
        screen._on_done_clicked()
        return got[0]

    def pause(self, screen, after=1):
        self.assertTrue(self.wait(lambda: len(self.site.sent()) >= after))
        screen._on_pause_clicked()
        self.assertTrue(self.wait(lambda: screen._is_paused_state))

    def not_sent(self, files, manga="1"):
        there = {number for m, number in self.site.sent() if m == manga}
        return {f["filename"] for f in files if f"{f['number']:g}" not in there}

    # ------------------------------------------------------------ one upload
    def test_paused_chapters_are_not_uploaded_ones(self):
        self.site.delay = 0.08
        files = self.files(range(1, 7))
        screen = self.upload(files)
        self.pause(screen)
        missing = self.not_sent(files)
        self.assertTrue(missing)
        self.assertEqual(self.finish(screen), missing)
        self.assertEqual(screen.saved_filenames, missing)
        self.assertEqual({f["filename"] for f in config.load_paused_upload()["files"]}, missing)

    def test_an_expired_login_keeps_every_chapter(self):
        class Dialog:
            def __init__(dialog, *_args, **_kwargs):
                dialog.recovered_auth = {"username": "x", "user_id": 1, "auth_label": ""}

            def exec(dialog):
                self.site.login_dead, self.site.dies_after = False, 0
                return QDialog.Accepted
        self.site.dies_after = 3
        files = self.files(range(1, 9))
        with patch.object(screen_mod, "_MidUploadAuthRecoveryDialog", Dialog):
            screen = self.upload(files)
            self.assertEqual(self.finish(screen), set())
        self.assertEqual(self.not_sent(files), set())
        self.assertIn("b1", self.site.completed)        # the batch that was cut off is finished too

    def test_an_expired_login_and_no_new_one(self):
        self.site.dies_after = 3
        files = self.files(range(1, 9))
        with patch.object(screen_mod, "_MidUploadAuthRecoveryDialog") as dialog:
            dialog.return_value.exec.return_value = QDialog.Rejected
            screen = self.upload(files)
            missing = self.finish(screen)
        self.assertEqual(missing, self.not_sent(files))
        self.assertEqual({f["filename"] for f in config.load_paused_upload()["files"]}, missing)

    def test_a_cancelled_chapter_stays_cancelled(self):
        self.site.delay = 0.08
        files = self.files(range(1, 6))
        screen = self.upload(files)
        screen._cancel_single_file("Chapter 4.cbz")
        self.pause(screen)
        screen._on_resume_all_clicked()
        self.assertEqual(self.finish(screen), {"Chapter 4.cbz"})
        self.assertEqual(self.not_sent(files), {"Chapter 4.cbz"})
        self.assertIsNone(config.load_paused_upload())

    def test_one_chapter_resumed_after_a_pause_is_uploaded(self):
        self.site.delay = 0.08
        files = self.files(range(1, 6))
        screen = self.upload(files)
        self.pause(screen)
        screen._on_resume_one_clicked("Chapter 5.cbz")
        self.assertTrue(self.wait(lambda: not screen._inline_resume_threads))
        missing = self.not_sent(files)
        self.assertNotIn("Chapter 5.cbz", missing)
        self.assertEqual(self.finish(screen), missing)
        self.assertEqual({f["filename"] for f in config.load_paused_upload()["files"]}, missing)

    def test_a_single_paused_chapter_is_kept(self):
        self.site.delay = 0.05
        files = self.files(range(1, 5))
        screen = self.upload(files)
        screen._pause_single_file("Chapter 3.cbz")
        self.assertEqual(self.finish(screen), {"Chapter 3.cbz"})
        self.assertEqual([f["filename"] for f in config.load_paused_upload()["files"]], ["Chapter 3.cbz"])

    def test_cancelling_finishes_the_batch_on_the_site(self):
        self.site.delay = 0.08
        files = self.files(range(1, 6))
        screen = self.upload(files)
        self.wait(self.site.sent)
        screen._on_cancel_clicked()
        self.assertEqual(self.finish(screen), self.not_sent(files))
        self.assertEqual(self.site.completed, ["b1"])

    def test_a_file_changed_during_a_pause_starts_over(self):
        self.site.delay = 0.3
        file = self.files([1], size=45 * 1024 * 1024)[0]
        screen = self.upload([file])
        self.assertTrue(self.wait(lambda: self.site.uploads and self.site.uploads[0].data))
        screen._on_pause_clicked()
        self.assertTrue(self.wait(lambda: screen._is_paused_state))
        self.files([1], size=44 * 1024 * 1024)
        self.site.delay = 0.01
        screen._on_resume_all_clicked()
        self.assertEqual(self.finish(screen), set())
        self.assertEqual(bytes(self.site.uploads[-1].data), Path(file["filepath"]).read_bytes())
        self.assertEqual(len(self.site.uploads), 2)

    def test_a_file_changed_since_the_scan_is_sent_as_it_is(self):
        file = self.files([1])[0]
        with open(file["filepath"], "r+b") as f:
            f.truncate(1000)
        self.assertEqual(self.finish(self.upload([file])), set())
        self.assertEqual((self.site.uploads[0].size, len(self.site.uploads[0].data)), (1000, 1000))

    def test_a_file_that_changes_while_it_is_sent_fails(self):
        path = Path(self.files([1])[0]["filepath"])

        def send(info, _hint, _changed):
            path.write_bytes(b"other content")
            return uploader.upload_file_tus(
                self.session(), info, 1, [], "chapter", "b1", "en", None, threading.Event())
        info = {"filepath": str(path), "filename": path.name, "number": 1.0, "size": path.stat().st_size}
        result = compressor.upload_with_copy(info, self.dir / "copies", send, enabled=False)
        self.assertFalse(result["success"])
        self.assertIn("changed", result["error"])

    def test_rejected_chapters_are_found_in_a_big_batch(self):
        self.site.delay = 0
        files = self.files(range(1, 106), size=100)
        screen = self.upload(files, threads=8, groups=[9], skip_verification=False, verify_timeout=20)
        self.press = "No"
        self.assertEqual(self.finish(screen), {"Chapter 1.cbz", "Chapter 2.cbz"})

    def test_a_chapter_the_site_never_shows_is_not_uploaded(self):
        self.site.hidden, self.press = ("7",), "No"
        screen = self.upload(self.files([6, 7]), groups=[9], skip_verification=False, verify_timeout=2)
        self.assertEqual(self.finish(screen), {"Chapter 7.cbz"})
        self.assertIn("Not on MangaDot", screen._live_state_by_filename["Chapter 7.cbz"]["status"])

    def test_no_answer_from_the_site_is_no_failure(self):
        with patch.object(net, "fetch_uploads_page", return_value={}):
            screen = self.upload(self.files([6]), groups=[9], skip_verification=False, verify_timeout=1)
            self.assertEqual(self.finish(screen), set())

    def test_broken_pages_are_found_before_the_upload(self):
        files, self.press = self.files([1, 2, 3]), "No"
        for file, broken in zip(files, (("2.jpg",), ("1.jpg", "2.jpg"), ())):
            with zipfile.ZipFile(file["filepath"], "w") as archive:
                for name in ("1.jpg", "2.jpg"):
                    archive.writestr(name, b"<html>not found" if name in broken else b"\xff\xd8" + os.urandom(500))
                archive.writestr("info.txt", "no page")
        screen = self.upload(files)
        self.assertEqual(self.finish(screen), {"Chapter 1.cbz", "Chapter 2.cbz"})
        self.assertEqual(screen._last_reasons, {"Chapter 1.cbz": "1 of 2 pages can't be read: 2.jpg",
                                                "Chapter 2.cbz": "None of its pages is a picture"})
        self.assertEqual([number for _manga, number in self.site.sent()], ["3"])

    def test_rows_that_are_used_again_belong_to_the_right_file(self):
        self.site.delay = 0.2
        screen = self.upload(self.files(range(1, 9)))
        rows = [screen.table.cellWidget(row, screen_mod.COL_STATUS) for row in range(8)]
        self.wait(lambda: len(self.site.sent()) >= 2)
        screen._set_sort_mode("chapter")
        screen._do_relayout_table()
        self.assertEqual([screen.table.cellWidget(row, screen_mod.COL_STATUS) for row in range(8)], rows)
        screen._set_status_filter("queued")
        screen._do_relayout_table()
        last = screen.table.rowCount() - 1
        self.assertEqual(screen.table.item(last, screen_mod.COL_FILENAME).text(), "Chapter 8.cbz")
        with patch.object(screen, "_pause_single_file") as pause:
            screen.table.cellWidget(last, screen_mod.COL_ACTIONS)._action_button.click()
        pause.assert_called_once_with("Chapter 8.cbz")
        screen._set_status_filter(None)
        screen._do_relayout_table()
        for row in range(8):
            name = screen.table.item(row, screen_mod.COL_FILENAME).text()
            self.assertEqual(name, f"Chapter {row + 1}.cbz")
            self.assertEqual(screen._pill_in_row(row).text(), screen._live_state_by_filename[name]["status"])

    def test_an_error_in_one_batch_does_not_hold_up_the_next(self):
        real, calls = requests.Session.post, []

        def post(session, *args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                time.sleep(0.2)
                raise ValueError("a surprise")
            return real(session, *args, **kwargs)
        with patch.object(requests.Session, "post", post), self.assertLogs(level="ERROR"):
            first, second = (uploader._enqueue_batch_complete(name, self.session()) for name in ("x1", "x2"))
            self.assertTrue(first.wait(5) and second.wait(5))
        self.assertEqual(self.site.completed, ["x2"])

    # ------------------------------------------------------------ two windows
    def test_two_windows_keep_their_uploads_apart(self):
        self.site.delay = 0.04
        one, two = self.files(range(1, 9), "A"), self.files(range(20, 26), "B")
        first, second = self.upload(one, 111), self.upload(two, 222)
        self.pause(second, 3)
        second._on_resume_all_clicked()
        self.assertEqual((self.finish(first), self.finish(second)), (set(), set()))
        self.assertEqual(sorted(self.site.sent()), sorted(
            [("111", f"{f['number']:g}") for f in one] + [("222", f"{f['number']:g}") for f in two]))

    def test_a_finished_window_leaves_the_saved_upload_of_another(self):
        self.site.delay = 0.05
        first = self.upload(self.files(range(1, 6), "A"), 111)
        self.pause(first)
        self.finish(self.upload(self.files([20], "B"), 222))
        self.assertIsNone(config.load_paused_upload())          # still on a screen, so not offered elsewhere
        first.stop_background_work()
        self.assertEqual(config.load_paused_upload()["batch_config"]["manga_id"], 111)

    # ------------------------------------------------------------ a queue
    def queue(self, names, count=4):
        jobs = []
        for i, name in enumerate(names):
            job = SeriesJob(folder=str(self.dir / name), display_name=name, manga_id=i + 1, group_config={},
                            review_files=self.files(range(1, count + 1), name))
            jobs.append(job)
        host = MultiUploadHostScreen(jobs, self.session(), 1, 0, True)
        self.screens.append(host)
        self.ended = []
        host.queue_finished.connect(self.ended.append)
        self.assertTrue(self.wait(lambda: isinstance(host._screens[0], screen_mod.UploadProgressScreen)))
        return host, jobs

    def cards(self, jobs):
        summary = MultiSummaryScreen(jobs, "x")
        self.screens.append(summary)
        return {c.caption_label.text(): c.value_label.text() for c in summary.findChildren(StatCard)[:4]}

    def test_a_running_queue_belongs_to_its_window(self):
        host, jobs = self.queue("AB")
        self.site.delay = 0.1
        self.assertTrue(self.wait(lambda: jobs[0].status == "done" and len(self.site.sent()) > 4))
        self.assertIsNone(config.load_paused_upload())          # not offered to another one
        self.assertEqual(config.load_paused_upload(host.run_id)["batch_config"]["manga_id"], 2)
        self.assertTrue(self.wait(lambda: self.ended))
        self.assertIsNone(config.load_paused_upload(host.run_id))

    def test_an_expired_login_stops_the_queue(self):
        self.site.dies_after = 2
        with patch.object(screen_mod, "_MidUploadAuthRecoveryDialog") as dialog:
            dialog.return_value.exec.return_value = QDialog.Rejected
            host, jobs = self.queue("AB")
            self.assertTrue(self.wait(host._screens[0].done_button.isEnabled))
            host._screens[0]._on_done_clicked()
            self.assertTrue(self.wait(lambda: self.ended))
        saved = config.load_paused_upload()
        self.assertEqual(saved["batch_config"]["manga_id"], 1)
        self.assertEqual({f["filename"] for f in saved["files"]}, self.not_sent(jobs[0].review_files))
        self.assertEqual(self.cards(jobs)["Saved for later"], str(8 - len(self.site.sent())))

    def test_the_summary_of_a_cancelled_queue(self):
        self.site.delay = 0.05
        host, jobs = self.queue("ABC")
        self.wait(self.site.sent)
        host._screens[0]._on_cancel_clicked()
        self.assertTrue(self.wait(host._screens[0].done_button.isEnabled))
        host._screens[0]._on_done_clicked()
        sent = len(self.site.sent())
        cards = self.cards(jobs)
        self.assertEqual((cards["Uploaded"], cards["Not uploaded"]), (str(sent), str(12 - sent)))

    def test_back_in_a_queue_leads_to_its_summary(self):
        self.site.delay = 0.05
        host, _jobs = self.queue("AB")
        self.wait(self.site.sent)
        host._screens[0]._on_back_clicked()
        self.assertTrue(self.wait(lambda: self.ended))

    # ------------------------------------------------------------ the main window
    def window(self):
        settings = SimpleNamespace(proxy_url=None, proxy_no_verify=False, debug_enabled=False)
        window = main.MainWindow(settings)
        window._account = SimpleNamespace(session=self.session(), username="x", user_id=1, label="", detail="")
        window._use_account()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        return window

    def test_back_on_a_resumed_upload_leads_to_the_start_page(self):
        self.site.delay = 0.05
        first = self.upload(self.files(range(1, 9)), 55)
        self.pause(first)
        self.finish(first)
        window, self.press = self.window(), "Resume"
        self.assertTrue(window._offer_resume_if_paused())
        sent = len(self.site.sent())
        self.wait(lambda: len(self.site.sent()) > sent)
        self.press = "Yes"
        window.upload_progress_screen._on_back_clicked()
        self.assertTrue(self.wait(lambda: window.stack.currentWidget() is window.home_page, 10))
        self.assertEqual(config.db_uploaded_numbers(config.make_target_key(55, "chapter", "en", [], None)),
                         {str(int(float(n))) for _m, n in self.site.sent()})

    def test_history_after_a_pause_and_going_back(self):
        self.site.delay = 0.05
        files = self.files(range(1, 7))
        window = self.window()
        window._manga_id, window._manga_title, window._threads = 55, "T", 1
        window._verify_timeout, window._skip_verification = 0, True
        window._group_config = {"group_ids": [], "is_group_upload": False}
        review = window.title_review_screen = TitleReviewScreen(files)
        review.review_finished.connect(window._on_review_finished)
        window._show(review)
        window._on_review_finished(files)
        screen = window.upload_progress_screen
        self.pause(screen)
        missing = self.not_sent(files, "55")
        screen._on_back_clicked()
        self.assertIs(window.stack.currentWidget(), review)
        self.assertEqual({f["filename"] for f in review.files}, missing)        # no second upload of the others
        key = config.make_target_key(55, "chapter", "en", [], None)
        self.assertEqual(len(config.db_uploaded_numbers(key)), len(files) - len(missing))
        window._on_review_finished(review.files)
        again = window.upload_progress_screen
        self.assertEqual(again.run_id, screen.run_id)
        self.assertTrue(self.wait(again.done_button.isEnabled))
        self.assertIsNone(config.load_paused_upload(again.run_id))
        self.assertEqual(len(self.site.sent()), 6)

    def test_groups_have_a_history_of_their_own(self):
        files = self.files([5, 6])
        groups = {files[0]["norm_filepath"]: [7], files[1]["norm_filepath"]: [8]}
        keys = [config.file_target_key(1, "chapter", "en", {"group_ids": []}, f, groups) for f in files]
        self.assertEqual(keys, ["1|chapter|en|7", "1|chapter|en|8"])
        self.assertEqual(config.file_target_key(1, "chapter", "en", {"group_ids": [3]}, files[0]), "1|chapter|en|3")
        scanlator = {files[0]["norm_filepath"]: "Me"}
        self.assertEqual(config.file_target_key(1, "chapter", "en", {}, files[0], groups, scanlator), "1|chapter|en|s:me")

    # ------------------------------------------------------------ the command line
    def test_command_line_retry_does_not_upload_a_cancelled_file(self):
        cli = load_cli()
        files, passes = self.files([1, 2, 3]), []

        def process(batch, *_args, tracker=None, **_kwargs):
            passes.append([f["filename"] for f in batch])
            if len(passes) > 1:
                return [], False, {}, {}
            return (["Chapter 1.cbz", "Chapter 2.cbz"], False,
                    {"Chapter 1.cbz": "HTTP 500", "Chapter 2.cbz": "Cancelled"}, {})
        with patch.object(cli, "process_uploads", process), patch.object(cli, "ask_confirm", return_value=True), \
             patch.object(cli, "PAUSED_UPLOAD_PATH", self.dir / "cli_paused.json"), patch.object(cli, "_write_failed_log"):
            failed, *_rest = cli._run_upload_loop(files, self.session(), 1, [], "chapter", "en", None, 1, {}, "x")
        self.assertEqual((passes[1], failed), (["Chapter 1.cbz"], {"Chapter 2.cbz"}))

    def test_command_line_sends_a_shortened_file_as_it_is(self):
        cli = load_cli()
        file = self.files([1])[0]
        with open(file["filepath"], "r+b") as f:
            f.truncate(1000)
        with patch.object(cli, "BASE_URL", self.url), patch.object(cli, "TUS_ENDPOINT", f"{self.url}/api/tus/"), \
             patch.object(cli, "BATCH_INIT_ENDPOINT", f"{self.url}/api/uploads/batch/init"), \
             patch.object(cli, "_mangadot_compression_on", return_value=False), \
             patch.object(cli, "_upload_copies_dir", return_value=self.dir / "copies"), \
             patch.object(cli, "_BATCH_COMPLETE_MIN_INTERVAL", 0):
            failed, *_rest = cli.process_uploads([file], self.session(), 1, [], "chapter", "en", None, 1,
                                                 skip_verification=True)
        self.assertEqual((failed, self.site.uploads[0].size, len(self.site.uploads[0].data)), ([], 1000, 1000))


class SavedDataTest(unittest.TestCase):
    """Settings and tokens that can't be read for a moment, and who can read them."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        for name, file in (("CACHE_DIR", ""), ("STATE_DB_PATH", "uploader_state.db"), ("CONFIG_PATH", "config.json")):
            patcher = patch.object(config, name, self.cache / file)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cli = load_cli()

    def broken(self, times):
        """open_sqlite, that fails `times` times first."""
        real, left = config.open_sqlite, [times]

        def open_sqlite(path):
            left[0] -= 1
            if left[0] >= 0:
                raise sqlite3.OperationalError("database is locked")
            return real(path)
        return patch.object(config, "open_sqlite", open_sqlite)

    def names(self):
        return [t["name"] for t in tokens.list_tokens()]

    def test_a_short_lock_changes_nothing(self):
        tokens.add_token("one", "mdot_aaaaaaaaaa", verify=False)
        config.remember_setting_force("theme", "x")
        with self.broken(1):
            tokens.add_token("two", "mdot_bbbbbbbbbb", verify=False)
        with self.broken(1):
            config.remember_setting_force("threads", 3)
        self.assertEqual(self.names(), ["one", "two"])
        self.assertEqual(config.load_config(), {"theme": "x", "threads": 3})

    def test_a_longer_lock_is_not_an_empty_file(self):
        tokens.add_token("one", "mdot_aaaaaaaaaa", verify=False)
        config.remember_setting_force("theme", "x")
        with self.broken(3), self.assertRaises(tokens.TokensUnreadable):
            tokens.add_token("two", "mdot_bbbbbbbbbb", verify=False)
        with self.broken(3):                    # the read fails, the save works again
            config.remember_setting_force("threads", 3)
        self.assertEqual(self.names(), ["one"])
        self.assertEqual(config.load_config(), {"theme": "x", "threads": 3})
        with self.broken(3):
            self.assertIsNone(config.update_paused_upload(lambda files: [{"filename": "a"}], {}))

    def test_the_command_line_does_not_overwrite_what_it_cannot_read(self):
        path = str(self.cache / "upload_tokens.json")
        self.cli.add_token("one", "mdot_aaaaaaaaaa", verify=False, path=path)
        with patch.object(self.cli, "_normalize_token_entry", side_effect=OSError), self.assertRaises(ValueError):
            self.cli.add_token("two", "mdot_bbbbbbbbbb", verify=False, path=path)
        self.assertEqual([t["name"] for t in self.cli.list_tokens(path=path)], ["one"])
        settings = self.cache / "cli.json"
        with patch.object(self.cli, "CONFIG_PATH", settings):
            self.cli.save_config({"theme": "x"})
            with patch("builtins.open", side_effect=PermissionError):
                unread = self.cli.load_config()
            unread["threads"] = 3
            self.cli.save_config(unread)
            self.assertEqual(self.cli.load_config(), {"theme": "x", "threads": 3})

    def test_an_upload_that_an_older_version_paused(self):
        with patch.object(config, "PAUSED_UPLOAD_PATH", self.cache / "paused_upload.json"):
            self.assertIsNone(config.load_paused_upload())
            conn = config.open_sqlite(config.STATE_DB_PATH)
            with conn:
                conn.execute("INSERT INTO paused_upload VALUES (1, 2, 5.0, ?, ?, '[]')",
                             (json.dumps({"manga_id": 7}), json.dumps([{"filename": "a"}])))
            conn.close()
            found = config.load_paused_upload()
            self.assertEqual((found["batch_config"], found["files"]), ({"manga_id": 7}, [{"filename": "a"}]))
            config.save_paused_upload({"manga_id": 8}, [{"filename": "b"}], run="other")
            config.clear_paused_upload("other")
            self.assertEqual(config.load_paused_upload()["batch_config"], {"manga_id": 7})

    @unittest.skipUnless(sys.platform == "win32", "sealing needs Windows")
    def test_tokens_are_sealed_on_disk(self):
        secret = "mdot_secret_abcdef123"
        old = self.cache / "upload_tokens.json"
        old.write_text(json.dumps({"active_token_id": "t", "tokens": {"t": {"id": "t", "name": "old", "token": secret}}}))
        self.assertEqual(tokens.get_active_token()["token"], secret)        # saved by an older version
        self.assertEqual(tokens.get_active_token()["token"], secret)
        self.assertFalse(old.exists())
        for file in self.cache.glob("uploader_state.db*"):
            self.assertNotIn(secret.encode(), file.read_bytes())
        self.assertEqual(self.cli.get_token(path=str(self.cache / "uploader_state.db"))["token"], secret)

    @unittest.skipUnless(sys.platform == "win32", "sealing needs Windows")
    def test_a_token_of_another_windows_user(self):
        config.write_state_dict("tokens", {"tokens": {"t": {"id": "t", "name": "other", "token": "dpapi:AAAA"}}})
        self.assertEqual(tokens.list_tokens()[0]["status"], "invalid")
        tokens.add_token("mine", "mdot_aaaaaaaaaa", verify=False)
        self.assertEqual(self.names(), ["other", "mine"])


class SmallChecksTest(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()

    def test_only_mangadot_gets_the_login(self):
        for url, ours in (("https://mangadot.net/a.jpg", True), ("https://cdn.mangadot.net/a.jpg", True),
                          ("http://mangadot.net/a.jpg", False), ("https://mangadot.net.example.com/a.jpg", False),
                          ("https://notmangadot.net/a.jpg", False), ("https://mangadot.net@example.com/a.jpg", False)):
            self.assertEqual(net.may_carry_login(url), ours, url)
            session = MagicMock(proxies={}, headers={})
            with patch.object(net.requests, "get") as plain, patch.object(self.cli.requests, "get", plain), \
                 patch.object(self.cli.shutil, "which", return_value="chafa"), patch.object(self.cli.subprocess, "run"):
                plain.return_value.content = session.get.return_value.content = b""
                net.fetch_image_bytes(session, url)
                self.cli._render_cover(url, session, silent=True)
                self.assertEqual((session.get.call_count, plain.call_count), (2, 0) if ours else (0, 2), url)
                self.assertNotIn("Authorization", str(plain.call_args_list))

    def test_proxy_passwords_are_hidden(self):
        for hide in (util.redact_proxy_url, self.cli._redact_proxy_url):
            self.assertEqual(hide("http://bob:p@ss@proxy.example:8080"), "http://[REDACTED]@proxy.example:8080")
            self.assertNotIn("hunter2", hide("Cannot connect to proxy http://bob:hunter2@proxy:80 (refused)"))
            self.assertEqual(hide("http://proxy.example:8080"), "http://proxy.example:8080")
            self.assertIsNone(hide(None))

    def test_numbers_in_file_names(self):
        for read in (parser.parse_filename_details, self.cli.parse_filename_details):
            for name, number in (
                ("12 - Step 3.cbz", 12), ("12 - Sleep 2.cbz", 12), ("Chapter 12 - Step 3.cbz", 12), ("Ch. 12 Sleep 2.cbz", 12),
                ("Naruto Ch12.cbz", 12), ("Naruto_ch12.cbz", 12), ("MangaCh12.cbz", 12), ("NarutoChapter 12.cbz", 12),
                ("Vol.2Ch.12.cbz", 12), ("S2 Ep 5.cbz", 5), ("Kapitel 7.cbz", 7), ("Capítulo 7.cbz", 7), ("cap 7.cbz", 7),
            ):
                self.assertEqual(read(name, "chapter")[0], number, name)
            for name, number in (("Vol 3.cbz", 3), ("NarutoVol3.cbz", 3), ("Volume 3.cbz", 3), ("v03.cbz", 3)):
                self.assertEqual(read(name, "volume")[0], number, name)

    def test_languages_in_folder_names(self):
        for guess in (parser.guess_language_from_path, self.cli._guess_language_from_path):
            for path, language in (
                ("C:/m/It", None), ("C:/m/No", None), ("C:/Users/la/manga/Naruto", None), ("C:/m/my/Naruto", None),
                ("C:/m/Naruto/it", "it"), ("C:/m/IT/Naruto", "it"), ("C:/m/no/Naruto", "no"), ("C:/m/EN/Naruto", "en"),
                ("C:/m/Naruto/my", "my"), ("C:/m/French/Naruto", "fr"), ("C:/m/Naruto", None),
            ):
                self.assertEqual(guess(path), language, path)

    def test_damaged_packed_comics(self):
        def rar5(body):
            return b"Rar!\x1a\x07\x01\x00" + struct.pack("<I", zlib.crc32(body)) + body
        main4 = b"\x73\x00\x00\x0d\x00" + bytes(6)
        rar4 = b"Rar!\x1a\x07\x00" + struct.pack("<H", zlib.crc32(main4) & 0xFFFF) + main4
        names = b"what is inside"
        start = struct.pack("<QQI", 5, len(names), zlib.crc32(names))
        seven = b"7z\xbc\xaf\x27\x1c\x00\x04" + struct.pack("<I", zlib.crc32(start)) + start + b"12345" + names
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "Chapter 1.cb7")
            for module in (parser, self.cli):
                for kind, data, damaged in (
                    ("7z", seven, False), ("7z", seven[:-1], True), ("7z", seven[:-3] + b"xyz", True), ("7z", seven[:20], True),
                    ("rar", rar5(b"\x04\x01\x05\x06\x00"), False), ("rar", rar5(b"\x04\x01\x05\x06\x00")[:-1] + b"x", True),
                    ("rar", rar4 + b"more", False), ("rar", rar4[:-1] + b"x", True),
                ):
                    Path(path).write_bytes(data)
                    self.assertEqual(module._packed_is_damaged(path, kind), damaged, (kind, data))
                    with patch.object(module, "_find_7z_binary", return_value=None):
                        self.assertEqual(module.validate_archive(path), "damaged archive" if damaged else None)

    def test_a_damaged_jpeg_does_not_end_the_program(self):
        if compressor._mozjpeg() is None:
            self.skipTest("mozjpeg is not installed")
        from PIL import Image
        picture = io.BytesIO()
        Image.effect_noise((160, 220), 30).convert("RGB").save(picture, "JPEG")
        good, chance = picture.getvalue(), random.Random(1)
        self.assertLess(len(compressor._repack_jpeg(good, False, False)), len(good))
        refused = 0
        for _ in range(60):
            damaged = bytearray(good)
            for _change in range(30):
                damaged[chance.randrange(700, len(damaged))] = chance.randrange(256)
            refused += compressor._repack_jpeg(bytes(damaged), False, False) is None
        self.assertGreater(refused, 0)          # in this process, any of them would have ended the tests
        self.assertIsNotNone(compressor._repack_jpeg(good, False, False))

    def test_browsers_are_closed_without_wmic(self):
        ran = []

        def run(command, **_kwargs):
            ran.append(command[0])
            if command[0] == "wmic":
                raise FileNotFoundError
            return SimpleNamespace(returncode=0, stdout="")
        for module in (auth, self.cli):
            with patch.object(module.sys, "platform", "win32"), patch.object(module.subprocess, "run", run):
                module._kill_processes_by_profile_dir("C:\\x")
        self.assertEqual(ran, ["wmic", "powershell"] * 2)


class ReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def review(self, found=()):
        files = [{"filepath": f"C:/m/{n}.cbz", "filename": f"{n}.cbz", "number": float(n), "title": f"Chapter {n}",
                  "size": 10, "groups": [], "group_ids": [], "language": "en"} for n in (1, 2, 3)]
        with patch.object(net, "fetch_remote_existing_numbers", return_value=set(found)):
            screen = TitleReviewScreen(files, session=MagicMock(), manga_id=1, language="en")
            self.addCleanup(screen.deleteLater)
            end = time.monotonic() + 5
            while found and screen.skip_existing_button.isHidden() and time.monotonic() < end:
                self.app.processEvents()
        return screen

    def test_the_button_to_skip_what_mangadot_has(self):
        screen = self.review({"1", "2"})
        self.assertFalse(screen.skip_existing_button.isHidden())
        screen.skip_existing_button.click()
        self.assertEqual([f["number"] for f in screen.files], [3.0])

    def test_the_title_follows_the_number(self):
        screen = self.review()
        with patch.object(QMessageBox, "warning") as warning:
            for text in ("nan", "inf", "-5", "x"):
                screen.table.item(0, title_review_screen.COL_NUMBER).setText(text)
            self.assertEqual(warning.call_count, 4)
        self.assertEqual(screen.files[0]["number"], 1.0)
        screen.table.item(0, title_review_screen.COL_NUMBER).setText("13")
        self.app.processEvents()
        self.assertEqual([(f["number"], f["title"]) for f in screen.files][-1], (13.0, "Chapter 13"))
        for old, new in (("Chapter 1 - Dawn", "Chapter 13 - Dawn"), ("Ch.1", "Ch.13"), ("Dawn", "Dawn"),
                         ("Chapter 10", "Chapter 10"), ("Chapter 1.5", "Chapter 1.5"), (None, None)):
            self.assertEqual(title_review_screen._title_with_number(old, 1.0, 13.0), new)

    def test_a_folder_language_does_not_stick(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(picker_screen.config_mod, "remember_library"):
            for name in ("Naruto/ru", "Horimiya"):
                Path(folder, name).mkdir(parents=True)
            screen = picker_screen.PickerScreen()
            self.addCleanup(screen.deleteLater)
            own = screen._current_lang_code()
            screen._enter_single_series_mode(str(Path(folder, "Naruto", "ru")))
            self.assertEqual(screen._current_lang_code(), "ru")
            screen._enter_single_series_mode(str(Path(folder, "Horimiya")))
            self.assertEqual(screen._current_lang_code(), own)


if __name__ == "__main__":
    unittest.main()
