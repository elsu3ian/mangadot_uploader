"""The image compressor as an app of its own: no login, no uploader window.

Started by "Image Compressor.bat" or `main.py --compressor`. Files and folders
given on the command line (or dropped on the .bat) are added to the list.
"""
import sys

if __name__ == "__main__":
    # Before PySide6 is loaded: an update may be replacing it right now.
    from mangadot_app import update_helper
    update_helper.guard_startup()

import datetime
import os
import threading
import traceback
from pathlib import Path

APP_NAME = "MangaDot Image Compressor"


def _write_crashes_to(path: Path):
    """Without this an unexpected error is lost when the console window closes."""
    def write(kind, error, trace):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{'=' * 70}\n{datetime.datetime.now().isoformat()} - image compressor\n")
                traceback.print_exception(kind, error, trace, file=f)
        except OSError:
            pass
        if sys.stderr is not None:
            traceback.print_exception(kind, error, trace)

    sys.excepthook = write
    threading.excepthook = lambda args: write(args.exc_type, args.exc_value, args.exc_traceback)


def main(argv=None) -> int:
    from PySide6.QtCore import QLoggingCategory
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from mangadot_app import config
    from mangadot_app.gui import install_gui_thread_gc, theme, workers
    from mangadot_app.gui.compressor_window import open_compressor

    _write_crashes_to(config.CACHE_DIR / "crash.log")
    QLoggingCategory.setFilterRules("qt.text.font.db=false\nqt.qpa.fonts=false")
    if os.name == "nt":         # its own taskbar button, not grouped with the uploader or Python
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MangaDot.ImageCompressor")

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    install_gui_thread_gc(app)
    icon = Path(__file__).resolve().parent / "mangadot_app" / "assets" / "favicon.ico"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    app.setStyle("Fusion")
    app.setFont(theme.base_font())
    theme.apply_theme(app)
    app.aboutToQuit.connect(lambda: workers.wait_all_active(5000))
    open_compressor([a for a in (sys.argv[1:] if argv is None else argv) if not a.startswith("--")])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
