import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication

from mangadot_app.gui.folder_language_dialog import FolderLanguageDialog


class FolderLanguageDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_respects_compact_width_even_with_long_folder_names(self):
        folders = [
            ("Very Long Scanlation Group Folder Without Language Tag In Its Name", 12),
            ("Another Long Subfolder Name For Multi-Language Uploads", 4),
        ]
        dlg = FolderLanguageDialog(folders, "en")
        try:
            dlg.show()
            self.app.processEvents()
            self.assertLessEqual(dlg.minimumSizeHint().width(), 600)
            self.assertLessEqual(dlg.size().width(), 600)
        finally:
            dlg.close()


if __name__ == "__main__":
    unittest.main()
