# Catches the beach ball: if the UI thread stops running its event loop for
# STALL seconds while the app is active, every thread's Python stack goes to
# stderr, once a stall, and how long the stall lasted follows when it ends
# (also on quit, if closing stalled). An external
# `sample` starts too late for short freezes, and shows only C frames.
#
# Only while active: in the background App Nap delays timers, which would look
# like stalls. Created before the main window, so it hears the app become
# active before the window's own (possibly slow) handler runs.

from __future__ import annotations

import faulthandler
import sys
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication

STALL = 1.0   # seconds without the event loop running
TICK = 0.25   # seconds between the UI thread's check-ins


class Watchdog(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        app = QGuiApplication.instance()
        self.last = time.monotonic()
        self.active = app.applicationState() == Qt.ApplicationState.ApplicationActive
        self.stalled_at: float | None = None   # when a reported stall began
        self.stopping = threading.Event()
        app.applicationStateChanged.connect(self.state_changed)
        self.timer = QTimer(self)
        self.timer.setInterval(int(TICK * 1000))
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        threading.Thread(target=self.watch, name="watchdog", daemon=True).start()

    def stop(self) -> None:
        self.stopping.set()
        self.timer.stop()

    def quitting(self) -> None:
        # The event loop has ended: a stall still open (closing waited on
        # something) ends here, with no tick to report it.
        self.stop()
        if self.stalled_at is not None:
            print(f"--- {stamp()} UI thread running again after "
                  f"{time.monotonic() - self.stalled_at:.1f} s, then quit",
                  file=sys.stderr, flush=True)
            self.stalled_at = None

    def state_changed(self, state) -> None:
        self.active = state == Qt.ApplicationState.ApplicationActive
        self.last = time.monotonic()   # a stall counts from becoming active

    def tick(self) -> None:
        now = time.monotonic()
        if self.stalled_at is not None:
            print(f"--- {stamp()} UI thread running again after {now - self.stalled_at:.1f} s",
                  file=sys.stderr, flush=True)
            self.stalled_at = None
        self.last = now

    def watch(self) -> None:
        while not self.stopping.wait(TICK):
            last = self.last
            if self.stalled_at is None and self.active and time.monotonic() - last > STALL:
                self.stalled_at = last
                print(f"--- {stamp()} UI thread stalled for over {STALL:.0f} s; every thread's "
                      f"stack:", file=sys.stderr, flush=True)
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
                sys.stderr.flush()


def stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
