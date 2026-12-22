# Set Up Backup… and Stop Scheduled Backups… (pbm.service: uninstall), and opening Login Items
# when macOS waits for approval. Each check and change runs on the window's
# actions Background; the questions are asked here.
#
# Set Up: check (service.setup_check) → refused with the reason; a destination
# problem is a warning whose default is Cancel, and only "Start Anyway" goes
# on; otherwise no question → service.set_up, which checks again first.
# Uninstall: asked (default Cancel), saying what stays → service.uninstall,
# which refuses while a run is going and holds the lock.
#
# Finishing an update, without a click (user, 2026-12-22): auto_finish runs
# setup.finish_update when this version first opens and while launchd shows a
# refused start; it starts the job as its schedule would, lets macOS refuse it
# twice, then service.fix_job registers again under the lock.
#
# setup_callout: the box offering Set Up, Fix or Login Items, the same on the
# Dashboard and in Settings › Backup job.

from __future__ import annotations

import time
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget

from pbm import controls, service, setup
from pbm.config import Config
from pbm.core import APP_NAME, run
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import Callout, message, Popup

SET_UP = "Set Up Backup"
STOP = "Stop Scheduled Backups"   # unregisters the job (renamed from Uninstall Backup, 2026-12-15)
FINISH_RETRY = 60.0   # seconds between tries to finish an update
LOGIN_ITEMS_URL = "x-apple.systempreferences:com.apple.LoginItems-Settings.extension"
# The setup states the window offers to act on: (callout kind, button).
SETUP_OFFERS = {"not set up": ("warning", f"{SET_UP}…"),
                "needs approval": ("warning", "Open Login Items…"),
                "needs fix": ("info", None),   # finishing an update: no click needed
                "refused": ("info", None),
                "script problem": ("warning", None),
                "no app": ("warning", None), "unknown": ("warning", None)}


def setup_callout(setup: service.Setup, offer: Callable[[str], None]) -> Optional[Callout]:
    # None when the backup runs from the app's job; else the state in words
    # and, where there's something to do, a button that calls offer(kind).
    if setup.kind not in SETUP_OFFERS:
        return None
    kind, action = SETUP_OFFERS[setup.kind]
    note = Callout(setup.text, kind)
    if action:
        button = QPushButton(action)
        button.clicked.connect(lambda: offer(setup.kind))
        note.row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        note.button = button
    return note


def update_callout(script: Optional[setup.ScriptState],
                   offer: Callable[[str], None]) -> Optional[Callout]:
    # After an update: the box offering Update Backup Script (Phase 14).
    if script is None or script.kind != "changed":
        return None
    note = Callout(script.text, "info")
    button = QPushButton(f"{setup.UPDATE}…")
    button.clicked.connect(lambda: offer("script changed"))
    note.row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
    note.button = button
    return note


class SetupAction:
    def __init__(self, parent: QWidget, background: Background, refresh: Callable[[], None],
                 runner: Optional[Callable], config: Callable[[], Optional[Config]]):
        # `config`: the configuration of the last refresh (None before the first).
        self.parent = parent
        self.background = background
        self.refresh = refresh
        self.runner: Callable = runner or run
        self.config = config
        self.asked: Optional[QMessageBox] = None   # the open question (tests answer it)
        self.finisher = Background(parent)   # finishing an update, apart from the buttons
        self.update_done = False   # this version's update is finished, or needed nothing
        self.tried = -FINISH_RETRY
        self.clock: Callable[[], float] = time.monotonic

    def offer(self, kind: str) -> None:
        # The callout's button, for the setup state it shows.
        if kind == "needs approval":
            self.open_login_items()
        elif kind == "not set up":
            self.set_up()
        elif kind == "script changed":
            self.update_script()

    # ------------------------------------------------------------ set up

    def set_up(self) -> None:
        cfg = self.config()
        if cfg is not None:
            self.background.start(lambda: service.setup_check(cfg, self.runner),
                                  lambda task: self.checked(task, cfg))

    def checked(self, task: Task, cfg: Config) -> None:
        if task.error is not None:
            self.tell(QMessageBox.Icon.Warning, "Can't set up the backup", task.error)
            return
        verdict: service.SetupCheck = task.result
        if not verdict.allowed:
            self.tell(QMessageBox.Icon.Information, "Can't set up the backup", verdict.message)
            return
        # The click on Set Up Backup… is the go (user, 2026-12-22); only an
        # export folder that doesn't look ready is asked about.
        if not verdict.confirm or self.ask(
                QMessageBox.Icon.Warning, "The export folder doesn't look ready",
                f"{verdict.confirm}\n\nStart the schedule anyway only if you're sure.",
                "Start Anyway", default_go=False):
            anyway = verdict.confirm is not None
            self.background.start(lambda: service.set_up(cfg, anyway, self.runner),
                                  lambda done: self.finished(done, "The backup isn't set up"))

    # ------------------------------------------------------------ uninstall

    def uninstall(self) -> None:
        cfg = self.config()
        if cfg is not None and self.ask(QMessageBox.Icon.Question, "Stop scheduled backups?",
                    "No backup runs on a schedule until you set it up again from the Dashboard. "
                    "The exported photos, export databases, logs and settings all stay. "
                    f"{APP_NAME} itself stays too.", STOP, default_go=False):
            self.background.start(lambda: service.uninstall(cfg, self.runner),
                                  lambda done: self.finished(
                                      done, "Scheduled backups weren't stopped"))

    # ------------------------------------------------------------ finishing an update

    def auto_finish(self, state: service.Setup) -> None:
        # After an update, without a click (user, 2026-12-22): once when this
        # version first opens, then at most once a minute while launchd shows a
        # refused start. setup.finish_update does what's still missing.
        waiting = state.kind in ("refused", "needs fix")
        if self.finisher.busy or not (waiting or (state.kind == "set up" and not self.update_done)):
            return
        if waiting and self.clock() - self.tried < FINISH_RETRY:
            return
        cfg = self.config()
        if cfg is None:
            return
        self.tried = self.clock()
        self.finisher.start(lambda: setup.finish_update(cfg, self.runner), self.auto_finished)

    def auto_finished(self, task: Task) -> None:
        if task.error is None:
            self.update_done = True
            if task.result:
                self.refresh()

    # ------------------------------------------------------------ update the script

    def update_script(self) -> None:
        # The user's click is the approval for their own Mac (Phase 14), with
        # no question after it (user, 2026-12-22).
        cfg = self.config()
        if cfg is not None:
            self.background.start(lambda: setup.update_script(cfg, self.runner),
                                  lambda done: self.finished(
                                      done, "The backup script wasn't updated"))

    # ------------------------------------------------------------ approval

    def open_login_items(self) -> None:
        def done(task: Task) -> None:
            if task.error is not None:
                self.tell(QMessageBox.Icon.Warning, "Can't open Login Items", task.error)
        self.background.start(
            lambda: controls.open_in_finder([LOGIN_ITEMS_URL], self.runner), done)

    # ------------------------------------------------------------ dialogs

    def finished(self, task: Task, failed: str) -> None:
        # Only a problem is a pop-up; success shows in the window as it
        # refreshes (user, 2026-12-22).
        if task.error is not None:
            self.tell(QMessageBox.Icon.Warning, failed, task.error)
        self.refresh()

    def ask(self, icon: QMessageBox.Icon, title: str, text: str, action: str,
            default_go: bool) -> bool:
        box = Popup(icon, title, title, QMessageBox.StandardButton.Cancel, self.parent)
        box.setInformativeText(text)
        go = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        if action == STOP:
            go.setObjectName("dangerButton")
        box.setDefaultButton(go if default_go else QMessageBox.StandardButton.Cancel)
        self.asked = box
        box.exec()
        self.asked = None
        return box.clickedButton() is go

    def tell(self, icon: QMessageBox.Icon, title: str, text: str) -> None:
        box = message(self.parent, title, text, icon)
        self.asked = box
        box.exec()
        self.asked = None
