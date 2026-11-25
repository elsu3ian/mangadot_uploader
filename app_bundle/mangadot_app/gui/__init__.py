"""Shared GUI-layer helpers used by more than one screen."""
import shiboken6


def thread_is_running(thread):
    """True if `thread` (a QThread) still has a live C++ object AND is
    currently running. Every screen in this app tracks its background
    QThreads in a Python list and later calls .isRunning() on them - to
    decide whether to prune a finished thread from the list, or whether
    stop_background_work() needs to wait on one before the widget holding
    it is destroyed. But each thread also has
    `thread.finished.connect(thread.deleteLater)` wired up, and Qt can
    process that deferred deletion (destroying the underlying C++ object)
    at any point the event loop runs - including between one call site
    appending a thread to a list and a later call site checking it, or
    between a screen's constructor and the main window's closeEvent.
    Once that happens, `thread.isRunning()` doesn't return False - it
    raises `RuntimeError: Internal C++ object already deleted`, since
    there's no C++ object left to ask. That exception, uncaught, aborts
    whatever call was in progress (e.g. starting a new search) partway
    through, which is why "Searching..." can get stuck forever: the
    thread that would have emitted the finishing signal never actually
    starts.
    shiboken6.isValid() checks whether the C++ object is still alive
    without raising, so this can be used everywhere `thread.isRunning()`
    would otherwise be unsafe."""
    return shiboken6.isValid(thread) and thread.isRunning()


def install_gui_thread_gc(app, interval_ms=1000):
    """Run Python's garbage collector only on the GUI thread.

    Screens hold reference cycles (signal lambdas that capture `self`), so
    old widgets are freed by the cyclic collector, not right away. That
    collector normally runs on whichever thread happens to allocate - often
    an upload or search worker - and freeing a Qt widget or a running QThread
    off the GUI thread crashes the app. So automatic collection is turned off
    and a GUI-thread timer runs the same generational collection instead."""
    import gc
    from PySide6.QtCore import QTimer

    gc.disable()
    thresholds = gc.get_threshold()

    def _collect():
        c0, c1, c2 = gc.get_count()
        if c0 > thresholds[0]:
            gc.collect(0)
            if c1 > thresholds[1]:
                gc.collect(1)
                if c2 > thresholds[2]:
                    gc.collect(2)

    timer = QTimer(app)
    timer.timeout.connect(_collect)
    timer.start(interval_ms)
    app._gui_thread_gc_timer = timer
    return timer
