# Run Backup Now: asks launchd to start the backup (controls.kickstart).
#
# 1. Check, in the background, launchd and the marker as they are now
#    (controls.preflight). Refused while a run is running or launchd can't be
#    asked: say why.
# 2. No question: the click is the go (user, 2026-12-22), and a run can be
#    stopped. Asks only when a folder backup's safety stop held back deletions:
#    run without deleting, or delete them too.
# 3. Kickstart in the background; kickstart checks again just before.
#
# The toolbar button is disabled while the Dashboard shows a run running; the
# check above is what actually decides.

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget

from pbm import controls
from pbm.config import Config
from pbm.core import run
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import message, Popup
from pbm.status import BackupStatus, Kind

TITLE = "Run Backup Now"


def enabled(status: Optional[BackupStatus], cfg: Optional[Config] = None) -> tuple[bool, str]:
    # (enabled, tooltip) for the toolbar button. `cfg`: the selected backup's,
    # to know whether the installed script runs an off backup on request.
    if status is None:
        return False, "Reading the backup's status…"
    agent = status.agent.value
    if status.kind.value in (Kind.RUNNING, Kind.STALLED):
        return False, "A backup is running now"
    if status.kind.value is Kind.OFF and status.schedule.removed:
        return False, status.detail
    if status.kind.value is Kind.WAITING and agent.running is not False:
        return False, status.detail
    if agent.loaded is False:
        return False, "The backup isn't set up"
    if agent.loaded is None:
        return False, "Couldn't ask launchd"
    if status.kind.value is Kind.WAITING:
        # Its request outlived the run it waited behind (a stopped run ends
        # the whole pass): nothing runs now, so Run Backup Now starts it.
        return True, "Ask launchd to start the backup now"
    if status.kind.value is Kind.OFF:
        return True, "Run this backup once now; it's off, so it doesn't run on its schedule"
    return True, "Ask launchd to start the backup now"


class RunAction:
    def __init__(self, parent: QWidget, background: Background, refresh: Callable[[], None],
                 runner: Optional[Callable] = None):
        # `runner`: for tests, a stand-in for core.run.
        self.parent = parent
        self.background = background
        self.refresh = refresh
        self.runner: Callable = runner or run
        self.asked: Optional[QMessageBox] = None   # the open question (tests answer it)

    def start(self, cfg: Config) -> None:
        self.background.start(lambda: controls.preflight(cfg, self.runner),
                              lambda task: self.checked(task, cfg))

    def checked(self, task: Task, cfg: Config) -> None:
        if task.error is not None:
            self.tell(QMessageBox.Icon.Warning, "Can't run the backup now", task.error)
            return
        verdict: controls.Check = task.result
        if not verdict.allowed:
            self.tell(QMessageBox.Icon.Information, "Can't run the backup now", verdict.message)
            return
        if verdict.removals is None:
            # The click is the go (user, 2026-12-22): no question; it can be stopped.
            self.go(cfg, verdict, allow_removals=False)
            return
        # A folder backup's removal stop: in an exact mirror, the last run found
        # more files gone than the backup's setting allows, and deleted nothing.
        # Its reason is the setting (user, 2026-12-22).
        one = verdict.removals == 1
        count = f"{verdict.removals:,} {'file is' if one else 'files are'}"
        limit = (f"the {verdict.removal_limit}%" if verdict.removal_limit is not None
                 else "the limit")
        kept = ("their old versions are kept in Removed" if verdict.keep_removed else
                "they're deleted from the backup for good, and edited files are overwritten")
        box = Popup(QMessageBox.Icon.Warning, TITLE,
                    f"{count} gone from the source", QMessageBox.StandardButton.Cancel,
                    self.parent)
        box.setInformativeText(
            f"That's more than {limit} set in this backup's settings, so Bilby stopped and "
            "deleted nothing.\n\n"
            f"If you meant to delete them, choose Delete Them Too: {kept}. If not, put them "
            "back in the source, then choose Run Without Deleting.")
        careful = box.addButton("Run Without Deleting", QMessageBox.ButtonRole.AcceptRole)
        delete = QPushButton("Delete Them Too")
        if not verdict.keep_removed:
            delete.setObjectName('dangerButton')
        box.addButton(delete, QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        self.asked = box
        box.exec()
        self.asked = None
        clicked = box.clickedButton()
        if clicked is careful or clicked is delete:
            self.go(cfg, verdict, allow_removals=clicked is delete)

    def go(self, cfg: Config, verdict: controls.Check, allow_removals: bool) -> None:
        self.background.start(
            lambda: controls.kickstart(cfg, confirm_skip=True, runner=self.runner,
                                      allow_removals=allow_removals,
                                      confirmed_keep_removed=verdict.keep_removed),
            self.started)

    def started(self, task: Task) -> None:
        if task.error is not None:
            self.tell(QMessageBox.Icon.Warning, "The backup didn't start", task.error)
        self.refresh()

    def tell(self, icon: QMessageBox.Icon, title: str, text: str) -> None:
        box = message(self.parent, title, text, icon)
        self.asked = box
        box.exec()
        self.asked = None
