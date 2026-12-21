# Running reads and commands off the UI thread: Task, Background, finish.
#
# Background runs checks that start often (the refresh timer, Refresh, coming
# back to the app) without a dialog, so a slow read never freezes the window.
#
# On quit, threads that only read are given QUIT_WAIT to end (finish). One still
# stuck on a slow read is left running, and the app exits without destroying it:
# Qt aborts on destroying a running QThread.

from __future__ import annotations

import traceback
from typing import Any, Callable, Optional

from PySide6.QtCore import QCoreApplication, QObject, QThread

from pbm.core import PbmError
from pbm.text import error_text

QUIT_WAIT = 0.5   # seconds a thread that only reads gets to end on quit
left_running: list[QThread] = []


def finish(thread: QThread, seconds: Optional[float] = None) -> None:
    # Waits for `thread` to end; with `seconds`, for at most that long, then
    # leaves it running (see above). Only for threads whose work can stop
    # anywhere. An explicit settings save uses no timeout so its atomic write
    # finishes before the app exits.
    if seconds is None:
        thread.wait()
    elif not thread.wait(int(seconds * 1000)):
        thread.setParent(None)   # not destroyed with its window
        left_running.append(thread)


class Task(QThread):
    def __init__(self, work: Callable[[], Any], parent=None):
        super().__init__(parent)
        self.work = work
        self.result: Any = None
        self.error: Optional[str] = None

    def run(self) -> None:
        try:
            self.result = self.work()
        except PbmError as exc:
            self.error = error_text(exc)
        except Exception:
            self.error = traceback.format_exc()


class Background:
    # One check at a time: asking while one runs runs the latest request once
    # more afterwards. `done` gets each finished Task on the UI thread. Tasks
    # belong to `parent`, which must outlive them.
    def __init__(self, parent: QObject):
        self.parent = parent
        self.task: Optional[Task] = None
        self.pending: Optional[tuple[Callable[[], Any], Callable[[Task], None]]] = None
        self.stopped = False

    @property
    def busy(self) -> bool:
        return self.task is not None

    def start(self, work: Callable[[], Any], done: Callable[[Task], None]) -> None:
        if self.stopped:
            return
        if self.task is not None:
            self.pending = (work, done)
            return
        task = Task(work, self.parent)
        self.task = task

        def finished() -> None:
            self.task = None
            if self.stopped:
                # Quitting: a result delivered while another worker waits
                # must not start new work or open a dialog.
                task.deleteLater()
                return
            try:
                done(task)
            finally:
                task.deleteLater()
                if self.pending is not None:
                    again, self.pending = self.pending, None
                    self.start(*again)
        task.finished.connect(finished)
        task.start()

    def wait(self) -> None:
        # For tests: until nothing runs or is waiting to.
        while (task := self.task) is not None:
            task.wait(20)
            QCoreApplication.processEvents()  # delivers finished, which clears task
        QCoreApplication.processEvents()

    def stop(self, seconds: Optional[float] = None) -> None:
        # For closing: drop what's waiting, refuse new work, ignore late results
        # and let the running check end (see finish).
        self.stopped = True
        self.pending = None
        if self.task is not None:
            finish(self.task, seconds)
