# Run Backup Now: asks launchd to start the backup (controls.kickstart).
#
# 1. Check, in the background, launchd and the marker as they are now
#    (controls.preflight). Refused while a run is running or launchd can't be
#    asked: say why.
# 2. Ask first. Explain a repeat backup after this period's success, the old
#    installed script's immediate stop until the update is installed, or an
#    off backup's first export (Phase 9c: an off backup runs once on request).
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
from pbm.gui.widgets import message
from pbm.status import BackupStatus, Kind

TITLE = "Run Backup Now"


def enabled(status: Optional[BackupStatus], cfg: Optional[Config] = None) -> tuple[bool, str]:
    # (enabled, tooltip) for the toolbar button. `cfg`: the selected backup's,
    # to know whether the installed script runs an off backup on request.
    if status is None:
        return False, "Reading the backup's status…"
    agent = status.agent.value
    if status.kind.value in (Kind.RUNNING, Kind.STALLED) or (
            agent.running and not status.queue_supported):
        return False, "A backup is running now"
    if status.kind.value is Kind.OFF and status.schedule.removed:
        return False, status.detail
    if status.kind.value is Kind.OFF and not (cfg is not None and cfg.runs_while_off):
        return False, ("This backup is switched off. Install the update to run it with "
                       "Run Backup Now while it's off.")
    if status.kind.value is Kind.WAITING:
        return False, status.detail
    if agent.loaded is False:
        return False, "The backup isn't set up"
    if agent.loaded is None:
        return False, "Couldn't ask launchd"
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
        skip = verdict.confirm is not None and not verdict.run_again
        box = QMessageBox(QMessageBox.Icon.Question, TITLE,
                          "Run the backup anyway?" if skip else
                          "Run this backup's first copy now?" if verdict.first_export and
                          verdict.folder else
                          "Run this backup's first export now?" if verdict.first_export else
                          "Run the backup now?",
                          QMessageBox.StandardButton.Cancel, self.parent)
        box.setInformativeText(verdict.confirm or verdict.message)
        go = box.addButton("Run Anyway" if skip else "Run Backup",
                           QMessageBox.ButtonRole.AcceptRole)
        override = None
        if verdict.removals is not None:
            override = QPushButton('Allow Removals and Run Once')
            if not verdict.keep_removed:
                override.setObjectName('dangerButton')
            box.addButton(override, QMessageBox.ButtonRole.AcceptRole)
        careful = skip or verdict.first_export   # as turning it on: Cancel first
        careful = careful or override is not None
        box.setDefaultButton(QMessageBox.StandardButton.Cancel if careful else go)
        self.asked = box
        box.exec()
        self.asked = None
        clicked = box.clickedButton()
        if clicked is not go and (override is None or clicked is not override):
            return
        confirm = verdict.confirm is not None
        self.background.start(
            lambda: controls.kickstart(cfg, confirm_skip=confirm, runner=self.runner,
                                      allow_removals=override is not None and clicked is override,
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
