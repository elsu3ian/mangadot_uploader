"""Unit tests for mangadot_app.reminders (schedule maths and the shared file)."""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mangadot_app import reminders as R


def rem(**kw):
    base = R.new_reminder("Nano Machine", "https://example.org/series/nano", 123,
                          now=datetime(2026, 11, 1, 8, 0))
    base.update(kw)
    return base


class ScheduleTest(unittest.TestCase):
    def test_daily_latest_and_next(self):
        r = rem(repeat="daily", time="18:00")
        self.assertEqual(R.latest_slot(r, datetime(2026, 11, 26, 17, 59)), datetime(2026, 11, 25, 18, 0))
        self.assertEqual(R.latest_slot(r, datetime(2026, 11, 26, 18, 0)), datetime(2026, 11, 26, 18, 0))
        self.assertEqual(R.next_slot(r, datetime(2026, 11, 26, 18, 0)), datetime(2026, 11, 27, 18, 0))

    def test_midnight(self):
        r = rem(repeat="daily", time="00:00")
        self.assertEqual(R.latest_slot(r, datetime(2026, 11, 26, 0, 0)), datetime(2026, 11, 26, 0, 0))
        self.assertEqual(R.next_slot(r, datetime(2026, 11, 25, 23, 59)), datetime(2026, 11, 26, 0, 0))

    def test_every_n_days_follows_anchor(self):
        r = rem(repeat="every_n_days", every_days=3, anchor="2026-11-20", time="09:30")
        self.assertEqual(R.latest_slot(r, datetime(2026, 11, 25, 12, 0)), datetime(2026, 11, 23, 9, 30))
        self.assertEqual(R.next_slot(r, datetime(2026, 11, 25, 12, 0)), datetime(2026, 11, 26, 9, 30))
        # nothing before the anchor day
        self.assertIsNone(R.latest_slot(r, datetime(2026, 11, 19, 23, 0)))

    def test_weekdays(self):
        r = rem(repeat="weekdays", weekdays=[0, 3], time="20:00")      # Mon, Thu
        # 2026-11-26 is a Thursday
        self.assertEqual(R.latest_slot(r, datetime(2026, 11, 26, 19, 0)), datetime(2026, 11, 23, 20, 0))
        self.assertEqual(R.next_slot(r, datetime(2026, 11, 26, 19, 0)), datetime(2026, 11, 26, 20, 0))
        self.assertEqual(R.describe(r), "Mon, Thu at 20:00")

    def test_describe(self):
        self.assertEqual(R.describe(rem(repeat="daily", time="18:00")), "Daily at 18:00")
        self.assertEqual(R.describe(rem(repeat="every_n_days", every_days=3, time="09:30")), "Every 3 days at 09:30")

    def test_not_due_for_slot_before_creation(self):
        r = rem(repeat="daily", time="18:00", created_slot="2026-11-26T19:00")
        self.assertFalse(R.is_due(r, datetime(2026, 11, 26, 20, 0)))
        self.assertTrue(R.is_due(r, datetime(2026, 11, 27, 18, 0)))

    def test_missed_slots_collapse_into_one(self):
        r = rem(repeat="daily", time="18:00", created_slot="2026-11-01T08:00")
        now = datetime(2026, 11, 26, 9, 0)                  # app closed for weeks
        self.assertTrue(R.needs_notification(r, now))
        r["last_fired"] = R.latest_slot(r, now).strftime(R.SLOT_FORMAT)
        self.assertFalse(R.needs_notification(r, now))      # one notice, not 25
        self.assertTrue(R.is_due(r, now))                   # still due until marked done

    def test_disabled_is_never_due(self):
        self.assertFalse(R.is_due(rem(enabled=False), datetime(2026, 11, 26, 20, 0)))

    def test_validation(self):
        self.assertEqual(R.validation_error(rem()), "")
        self.assertIn("http", R.validation_error(rem(source_url="example.org/x")))
        self.assertIn("http", R.validation_error(rem(source_url="https://exa mple.org")))
        self.assertIn("18:00", R.validation_error(rem(time="25:00")))
        self.assertIn("weekday", R.validation_error(rem(repeat="weekdays", weekdays=[])))
        self.assertIn("30", R.validation_error(rem(repeat="every_n_days", every_days=0)))
        self.assertIn("name", R.validation_error(rem(title="  ")))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = Path(self.dir) / R.FILE_NAME

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_missing_or_damaged_file_is_empty(self):
        self.assertEqual(R.all_reminders(self.path), [])
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(R.all_reminders(self.path), [])

    def test_damaged_file_is_kept_before_overwrite(self):
        self.path.write_text("{not json", encoding="utf-8")
        R.save_reminder(rem(), self.path)
        kept = list(Path(self.dir).glob("series_reminders.damaged-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(encoding="utf-8"), "{not json")
        self.assertEqual(len(R.all_reminders(self.path)), 1)

    def test_save_mark_done_delete(self):
        created = datetime(2026, 11, 25, 10, 0)
        r = R.save_reminder(rem(repeat="daily", time="18:00"), self.path, now=created)
        self.assertEqual(len(R.all_reminders(self.path)), 1)
        now = datetime(2026, 11, 26, 19, 0)
        self.assertEqual([x["id"] for x in R.due_reminders(now, self.path)], [r["id"]])
        self.assertTrue(R.mark_done(r["id"], now, self.path))
        self.assertEqual(R.due_reminders(now, self.path), [])
        self.assertTrue(R.delete_reminder(r["id"], self.path))
        self.assertEqual(R.all_reminders(self.path), [])

    def test_schedule_edit_is_not_instantly_due(self):
        r = R.save_reminder(rem(repeat="daily", time="20:00"), self.path, now=datetime(2026, 11, 20, 8, 0))
        r["time"] = "17:00"                                    # edited at 18:00, after 17:00 passed
        R.save_reminder(r, self.path, now=datetime(2026, 11, 26, 18, 0))
        self.assertEqual(R.due_reminders(datetime(2026, 11, 26, 18, 30), self.path), [])
        self.assertEqual(len(R.due_reminders(datetime(2026, 11, 27, 17, 0), self.path)), 1)

    def test_claim_only_once(self):
        r = R.save_reminder(rem(repeat="daily", time="18:00"), self.path, now=datetime(2026, 11, 25, 10, 0))
        now = datetime(2026, 11, 26, 18, 5)
        self.assertEqual([x["id"] for x in R.claim_notifications(now, self.path)], [r["id"]])
        self.assertEqual(R.claim_notifications(now, self.path), [])

    def test_two_apps_claiming_at_once_get_each_reminder_once(self):
        for i in range(5):
            R.save_reminder(rem(title=f"S{i}", repeat="daily", time="18:00"), self.path,
                            now=datetime(2026, 11, 25, 10, 0))
        now = datetime(2026, 11, 26, 18, 5)
        got = []
        def claim():
            got.extend(x["id"] for x in R.claim_notifications(now, self.path))
        threads = [threading.Thread(target=claim) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(got), 5)
        self.assertEqual(len(set(got)), 5)

    def test_save_keeps_other_apps_reminders(self):
        a = R.save_reminder(rem(title="A"), self.path)
        # another app inserts B directly into the shared SQLite store
        b = rem(title="B")
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "INSERT INTO reminders (id, data_json) VALUES (?, ?)",
                (b["id"], json.dumps(b)),
            )
            conn.commit()
        a["time"] = "07:00"
        R.save_reminder(a, self.path)
        self.assertEqual(sorted(x["title"] for x in R.all_reminders(self.path)), ["A", "B"])

    def test_legacy_json_migrated_once(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        legacy = self.path.with_name(R.LEGACY_JSON_NAME)
        b = rem(title="FromLegacyJson")
        legacy.write_text(json.dumps({"version": 1, "reminders": {b["id"]: b}}), encoding="utf-8")
        got = R.all_reminders(self.path)
        self.assertEqual([x["title"] for x in got], ["FromLegacyJson"])
        R.save_reminder(rem(title="Second"), self.path)
        self.assertEqual(sorted(x["title"] for x in R.all_reminders(self.path)), ["FromLegacyJson", "Second"])
        self.assertTrue(self.path.exists())


if __name__ == "__main__":
    unittest.main()
