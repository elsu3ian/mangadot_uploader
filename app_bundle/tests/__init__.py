"""Test package.

The app runs Python's garbage collector only on the GUI thread (see
mangadot_app.gui.install_gui_thread_gc): a collection that starts on a worker
thread can free Qt widgets there, which crashes. These tests build screens
without an event loop, so the same rule is applied here: automatic collection
is off, and a full collection runs on the main thread after every test.

It also points the app-data folder at a temporary one before mangadot_app is
imported. Some tests save settings or a paused upload, and without this they
would overwrite those of the person running them.

Windows a test leaves behind are deleted after it. close() is not enough: Qt
holds a lambda connected to a signal where the collector cannot see it, so a
window with connect(lambda: self...) keeps itself alive. Those used to pile up
(3600 widgets), and as a theme change restyles every widget, two theme tests
took most of the run and could look like a hang on a busy machine.
"""
import atexit
import gc
import os
import shutil
import sys
import tempfile
import unittest

_app_data = tempfile.mkdtemp(prefix="mangadot-tests-")
for _name in ("LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME"):
    os.environ[_name] = _app_data
atexit.register(shutil.rmtree, _app_data, ignore_errors=True)

gc.disable()

_original_run = unittest.TestCase.run


def _windows():
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets is None or not isinstance(widgets.QApplication.instance(), widgets.QApplication):
        return []  # most tests never open a window
    return [w for w in widgets.QApplication.topLevelWidgets() if w.parent() is None]


def _delete_windows(keep):
    new = [w for w in _windows() if w not in keep]
    for window in new:
        window.deleteLater()
    if new:
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _run_then_collect(self, result=None):
    before = _windows()
    try:
        return _original_run(self, result)
    finally:
        _delete_windows(before)
        del before
        gc.collect()


unittest.TestCase.run = _run_then_collect
