"""Test package.

The app runs Python's garbage collector only on the GUI thread (see
mangadot_app.gui.install_gui_thread_gc): a collection that starts on a worker
thread can free Qt widgets there, which crashes. These tests build screens
without an event loop, so the same rule is applied here: automatic collection
is off, and a full collection runs on the main thread after every test.

It also points the app-data folder at a temporary one before mangadot_app is
imported. Some tests save settings or a paused upload, and without this they
would overwrite those of the person running them.
"""
import atexit
import gc
import os
import shutil
import tempfile
import unittest

_app_data = tempfile.mkdtemp(prefix="mangadot-tests-")
for _name in ("LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME"):
    os.environ[_name] = _app_data
atexit.register(shutil.rmtree, _app_data, ignore_errors=True)

gc.disable()

_original_run = unittest.TestCase.run


def _run_then_collect(self, result=None):
    try:
        return _original_run(self, result)
    finally:
        gc.collect()


unittest.TestCase.run = _run_then_collect
