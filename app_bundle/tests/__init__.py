"""Test package.

The app runs Python's garbage collector only on the GUI thread (see
mangadot_app.gui.install_gui_thread_gc): a collection that starts on a worker
thread can free Qt widgets there, which crashes. These tests build screens
without an event loop, so the same rule is applied here: automatic collection
is off, and a full collection runs on the main thread after every test.
"""
import gc
import unittest

gc.disable()

_original_run = unittest.TestCase.run


def _run_then_collect(self, result=None):
    try:
        return _original_run(self, result)
    finally:
        gc.collect()


unittest.TestCase.run = _run_then_collect
