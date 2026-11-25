"""Test package.

The app runs Python's garbage collector only on the GUI thread (see
mangadot_app.gui.install_gui_thread_gc). These tests build screens without an
event loop, so that timer never runs; automatic collection is simply turned
off here too, so a collection can't start on a worker thread and free Qt
widgets from there.
"""
import gc

gc.disable()
