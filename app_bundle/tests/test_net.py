"""Unit tests for mangadot_app.net HTML scraping and profile parsing helpers.

Run from the app_bundle directory:
    python -m unittest discover -s tests -t .
"""
import sys
import unittest
from unittest.mock import MagicMock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mangadot_app import net


def _load_cli_mod():
    repo_root = Path(__file__).resolve().parents[2]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    try:
        import mangadot as cli_mod
        return cli_mod
    except ImportError:
        return None


class ProfileStatsScrapeTest(unittest.TestCase):
    def test_scrape_profile_stats_html_tagged(self):
        html = """
        <div class="user-header">
            <span class="pf-num font-bold">1,319</span> series
            <span class="pf-num font-bold">60,348</span> tracked
            <span class="pf-num font-bold">41,799</span> read here
            Lv <span class="pf-num">29</span> <!-- -->Sage
            <span class="pf-num font-bold">25</span> <!-- -->followers
            <span class="pf-num font-bold">13</span> following
        </div>
        """
        mock_session = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = html
        mock_session.get.return_value = mock_response

        stats = net._scrape_profile_stats_html(mock_session, "Anti-BDT")
        self.assertEqual(stats.get("series"), 1319)
        self.assertEqual(stats.get("tracked"), 60348)
        self.assertEqual(stats.get("read_here"), 41799)
        self.assertEqual(stats.get("level"), 29)
        self.assertEqual(stats.get("rank"), "Sage")
        self.assertEqual(stats.get("followers"), 25)
        self.assertEqual(stats.get("following"), 13)

    def test_scrape_profile_stats_html_bare_markup(self):
        html = """
        <div>
            <b>1,319</b> series
            <b>60,348</b> tracked
            <b>41,799</b> read here
            Lv 29 Sage
            <b>25</b> followers
            <b>13</b> following
        </div>
        """
        mock_session = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = html
        mock_session.get.return_value = mock_response

        stats = net._scrape_profile_stats_html(mock_session, "Anti-BDT")
        self.assertEqual(stats.get("series"), 1319)
        self.assertEqual(stats.get("tracked"), 60348)
        self.assertEqual(stats.get("read_here"), 41799)
        self.assertEqual(stats.get("level"), 29)
        self.assertEqual(stats.get("rank"), "Sage")
        self.assertEqual(stats.get("followers"), 25)
        self.assertEqual(stats.get("following"), 13)


class UploadHistoryApiTest(unittest.TestCase):
    def test_fetch_uploads_page_and_my_uploads(self):
        mock_session = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "uploads": [
                {"id": 101, "chapter_number": "1.0", "manga_id": 123},
                {"id": 102, "chapter_number": "2.0", "manga_id": 123},
            ],
            "pagination": {"total_pages": 1}
        }
        mock_session.get.return_value = mock_response

        items = net.fetch_my_uploads(mock_session, manga_id=123, upload_type="chapter")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["id"], 101)
        self.assertEqual(items[1]["chapter_number"], "2.0")


class SearchMangaFiltersOffTest(unittest.TestCase):
    def test_gui_search_manga_prefers_api_search_with_filters_off(self):
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "manga_list": [
                {"id": 42, "title": "<b>Solo &amp; Leveling</b>", "photo": "/p.jpg", "year": 2020, "status": "Ongoing"},
                {"id": 42, "title": "Duplicate", "photo": ""},
            ]
        }
        mock_session.get.return_value = mock_resp

        results = net.search_manga("Solo", mock_session)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], 42)
        self.assertEqual(results[0]["title"], "Solo & Leveling")
        call_args = mock_session.get.call_args
        self.assertIn("/api/search", call_args.args[0])
        self.assertEqual(call_args.kwargs["params"]["filters"], "off")
        self.assertEqual(call_args.kwargs["params"]["search"], "Solo")

    def test_gui_search_manga_fallback_to_search_data_with_filters_off(self):
        mock_session = MagicMock()
        api_resp = MagicMock()
        api_resp.status_code = 404
        legacy_resp = MagicMock()
        legacy_resp.status_code = 200
        legacy_resp.json.return_value = ["id", "title", {"_0": 3, "_1": 4}, 101, "Nano Machine"]
        mock_session.get.side_effect = [api_resp, legacy_resp]

        results = net.search_manga("Nano", mock_session)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], 101)
        self.assertEqual(results[0]["title"], "Nano Machine")
        fallback_call = mock_session.get.call_args_list[1]
        self.assertIn("/search.data", fallback_call.args[0])
        self.assertEqual(fallback_call.kwargs["params"], {"search": "Nano", "filters": "off"})

    def test_cli_search_manga_uses_filters_off(self):
        cli_mod = _load_cli_mod()
        if cli_mod is None:
            self.skipTest("standalone CLI mangadot.py not present")

        mock_session = MagicMock()
        api_resp = MagicMock()
        api_resp.status_code = 200
        api_resp.json.return_value = {"manga_list": [{"id": 7, "title": "Test &amp; Manga", "status": "Ongoing"}]}
        mock_session.get.return_value = api_resp

        results = cli_mod.search_manga("Test", mock_session)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Test & Manga")
        self.assertEqual(mock_session.get.call_args.kwargs["params"]["filters"], "off")


class WriteRateLimiterTest(unittest.TestCase):
    def test_burst_refill_and_abort(self):
        import threading
        cli_mod = _load_cli_mod()
        classes = (net.WriteRateLimiter,) + ((cli_mod.WriteRateLimiter,) if cli_mod is not None else ())
        for cls in classes:
            limiter = cls(capacity=3, refill_per_sec=20.0)
            self.assertTrue(limiter.acquire())
            self.assertTrue(limiter.acquire())
            self.assertTrue(limiter.acquire())

            abort = threading.Event()
            abort.set()
            self.assertFalse(limiter.acquire(abort_event=abort))
            # After brief refill at 20 tokens/sec, one more token becomes available
            import time
            time.sleep(0.08)
            self.assertTrue(limiter.acquire())


class ReadRateLimiterAndSeriesSyncTest(unittest.TestCase):
    def test_read_rate_limiter_enforces_max_rps_and_abort(self):
        import threading
        import time
        cli_mod = _load_cli_mod()
        classes = (net.ReadRateLimiter,) + ((cli_mod.ReadRateLimiter,) if cli_mod is not None else ())
        for cls in classes:
            limiter = cls(max_rps=5, window_seconds=0.15)
            t0 = time.monotonic()
            for _ in range(5):
                self.assertTrue(limiter.acquire())
            # 6th call must wait for sliding window expiry
            self.assertTrue(limiter.acquire())
            elapsed = time.monotonic() - t0
            self.assertGreaterEqual(elapsed, 0.12)

            abort = threading.Event()
            for _ in range(4):
                limiter.acquire()
            abort.set()
            self.assertFalse(limiter.acquire(abort_event=abort))

    def test_fetch_my_series_cursor_pagination_and_404_fallback(self):
        mock_sess = MagicMock()
        p1 = MagicMock()
        p1.status_code = 200
        p1.json.return_value = {
            "totals": {"uploads": 120, "series": 2, "chapters": 115, "volumes": 5, "approved": 110, "pending": 8, "rejected": 2},
            "series": [{"manga_id": 10, "title": "Series A", "last_upload": "2026-12-01T10:00:00Z"}],
            "has_more": True,
        }
        p2 = MagicMock()
        p2.status_code = 200
        p2.json.return_value = {
            "series": [{"manga_id": 20, "title": "Series B", "last_upload": "2026-11-30T10:00:00Z"}],
            "has_more": False,
        }
        mock_sess.get.side_effect = [p1, p2]
        out = net.fetch_my_series(mock_sess)
        self.assertTrue(out["supported"])
        self.assertEqual([s["manga_id"] for s in out["series"]], [10, 20])
        self.assertEqual(out["totals"]["approved"], 110)
        second_params = mock_sess.get.call_args_list[1].kwargs["params"]
        self.assertEqual(second_params["after_id"], "10")
        self.assertEqual(second_params["after_upload"], "2026-12-01T10:00:00Z")

        r404 = MagicMock()
        r404.status_code = 404
        mock_sess.get.side_effect = [r404]
        out404 = net.fetch_my_series(mock_sess)
        self.assertFalse(out404["supported"])

    def test_fetch_my_uploads_handles_has_more_without_total_pages(self):
        mock_sess = MagicMock()
        r1 = MagicMock(status_code=200)
        r1.json.return_value = {"uploads": [{"id": 1}, {"id": 2}], "pagination": {"has_more": True}}
        r2 = MagicMock(status_code=200)
        r2.json.return_value = {"uploads": [{"id": 3}], "pagination": {"has_more": False}}
        mock_sess.get.side_effect = [r1, r2]
        items = net.fetch_my_uploads(mock_sess, limit=2, max_pages=None)
        self.assertEqual([i["id"] for i in items], [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
