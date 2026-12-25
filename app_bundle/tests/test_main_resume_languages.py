import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication

import main
from mangadot_app import config as config_mod
from mangadot_app import parser as parser_mod


def _mock_settings():
    return type(
        "S",
        (),
        {
            "opt_mode": "disabled",
            "proxy_url": None,
            "proxy_no_verify": False,
            "debug_enabled": False,
        },
    )()


class MainResumeLanguagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_resumed_mixed_language_upload_records_each_language_bucket(self):
        f_en = r"C:\comics\en\ch01.cbz"
        f_es = r"C:\comics\es\ch02.cbz"
        paused_state = {
            "paused_at": time.time() - 30,
            "files": [
                {"filepath": f_en, "filename": "ch01.cbz", "number": 1, "title": "Ch 1", "size": 100},
                {"filepath": f_es, "filename": "ch02.cbz", "number": 2, "title": "Ch 2", "size": 100},
            ],
            "batch_config": {
                "manga_id": 777,
                "upload_type": "chapter",
                "language": "en",
                "is_group_upload": True,
                "group_ids": [10],
                "scanlator_name": None,
                "per_file_group_map": {},
                "per_file_scanlator_map": {},
                "per_file_language_map": {parser_mod.norm_filepath(f_es): "es"},
            },
            "file_states": {},
        }

        mw = main.MainWindow(_mock_settings())
        mw._account = SimpleNamespace(username="alice", user_id=1, session=MagicMock(), label="", detail="")
        try:
            class _FakeMsgBox:
                YesRole = 0
                NoRole = 1
                RejectRole = 2
                Question = 0

                def __init__(self, *a, **kw):
                    self._btns = []

                def setIcon(self, *a): pass
                def setWindowTitle(self, *a): pass
                def setText(self, *a): pass
                def setDefaultButton(self, *a): pass
                def exec(self): pass

                def addButton(self, text, role=None):
                    btn = object()
                    self._btns.append((text, btn))
                    return btn

                def clickedButton(self):
                    return self._btns[0][1]

            class _FakeProgressScreen:
                def __init__(self):
                    self.upload_finished = MagicMock()
                def deleteLater(self): pass
                def stop_background_work(self): pass

            from PySide6.QtWidgets import QWidget
            fake_screen = QWidget()
            fake_screen.upload_finished = MagicMock()
            fake_screen.back_requested = MagicMock()
            fake_screen.stop_background_work = lambda: None

            with patch("main.config_mod.load_paused_upload", return_value=paused_state), \
                 patch("main.QMessageBox", _FakeMsgBox), \
                 patch("main.UploadProgressScreen.for_resume", return_value=fake_screen):
                resumed = mw._offer_resume_if_paused()

            self.assertTrue(resumed)
            self.assertEqual(mw._last_per_file_language_map, {parser_mod.norm_filepath(f_es): "es"})
            self.assertEqual(mw.title_review_screen.files[0]["language"], "en")
            self.assertEqual(mw.title_review_screen.files[1]["language"], "es")

            recorded = {}
            def _fake_batch_record(buckets, series_kwargs):
                for k, files in (buckets or {}).items():
                    recorded[k] = [f["filename"] for f in files]
            with patch("main.config_mod.db_record_batch_completion", side_effect=_fake_batch_record), \
                 patch("main._SummaryDetailsWorker.run", lambda self: None):
                mw._on_upload_finished(set(), 2.5)

            key_en = config_mod.make_target_key(777, "chapter", "en", [10], None)
            key_es = config_mod.make_target_key(777, "chapter", "es", [10], None)
            self.assertEqual(recorded, {key_en: ["ch01.cbz"], key_es: ["ch02.cbz"]})
        finally:
            mw.close()


if __name__ == "__main__":
    unittest.main()
