# Python's cyclic garbage collector runs on whichever thread passes its
# thresholds: often a background check. A Qt object in a reference cycle (a
# window whose lambdas refer to it, …) is then destroyed on that thread,
# which Qt doesn't allow: memory is corrupted, and the app crashes later
# somewhere unrelated (seen as an occasional segfault in a test suite).
#
# So while the app runs, Python doesn't collect by itself; a timer collects on
# the UI thread instead, the same generations Python would have.

from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer

INTERVAL = 0.5   # seconds between checks


def collect_due() -> None:
    # Generation n once its count is past its threshold, as Python does.
    counts, thresholds = gc.get_count(), gc.get_threshold()
    if counts[0] <= thresholds[0]:
        return
    generation = 0
    while generation < 2 and counts[generation + 1] > thresholds[generation + 1]:
        generation += 1
    gc.collect(generation)


def collect_on_ui_thread(parent: QObject) -> QTimer:
    # Call on the UI thread, before any other thread starts.
    gc.disable()
    timer = QTimer(parent, interval=int(INTERVAL * 1000))
    timer.timeout.connect(collect_due)
    timer.start()
    return timer
