# Set Up Backup… and Stop Scheduled Backups… (pbm.service: uninstall), and opening Login Items
# when macOS waits for approval. Each check and change runs on the window's
# actions Background; the questions are asked here.
#
# Set Up: check (service.setup_check) → refused with the reason, or asked: a
# destination problem is a warning whose default is Cancel, and only "Start
# Anyway" goes on → service.set_up, which checks again first.
# Uninstall: asked (default Cancel), saying what stays → service.uninstall,
# which refuses while a run is going and holds the lock.
#
# Fix Backup Job (ready after two consecutive refusals, as after a rebuild):
# asked (default Fix) → service.fix_job, which refuses while a run is going,
# holds the lock, registers again and says whether launchd took a new record.
#
# setup_callout: the box offering Set Up, Fix or Login Items, the same on the
# Dashboard and in Settings › Backup job.

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget

from pbm import controls, service
from pbm.config import Config
from pbm.core import APP_NAME, run
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import Callout, message

SET_UP = "Set Up Backup"
STOP = "Stop Scheduled Backups"   # unregisters the job (renamed from Uninstall Backup, 2026-12-15)
LOGIN_ITEMS_URL = "x-apple.systempreferences:com.apple.LoginItems-Settings.extension"
# The setup states the window offers to act on: (callout kind, button).
SETUP_OFFERS = {"not set up": ("warning", f"{SET_UP}…"),
                "needs approval": ("warning", "Open Login Items…"),
                "needs fix": ("warning", f"{service.FIX}…"),
                "refused": ("warning", None),
                "script problem": ("warning", None),
                "no app": ("warning", None), "unknown": ("warning", None),
                "old agent": ("info", None)}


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

    def offer(self, kind: str) -> None:
        # The callout's button, for the setup state it shows.
        if kind == "needs approval":
            self.open_login_items()
        elif kind == "not set up":
            self.set_up()
        elif kind == "needs fix":
            self.fix()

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
        if verdict.confirm:
            go = self.ask(QMessageBox.Icon.Warning, "The export folder doesn't look ready",
                          f"{verdict.confirm}\n\nStart the schedule anyway only if you're sure.",
                          "Start Anyway", default_go=False)
        else:
            go = self.ask(QMessageBox.Icon.Question, "Set up the backup?", verdict.message,
                          "Set Up", default_go=True)
        if go:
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

    # ------------------------------------------------------------ fix

    def fix(self) -> None:
        cfg = self.config()
        if cfg is not None and self.ask(QMessageBox.Icon.Question, "Fix the backup job?",
                    "This registers the backup's job again, so launchd uses macOS's record "
                    f"for the rebuilt {APP_NAME}. macOS now shows that it is ready. "
                    "The schedule, settings, logs and export database stay as they are, "
                    "and nothing is exported now.",
                    "Fix", default_go=True):
            self.background.start(lambda: service.fix_job(cfg, self.runner),
                                  lambda done: self.finished(done, "The backup job wasn't fixed"))

    # ------------------------------------------------------------ approval

    def open_login_items(self) -> None:
        def done(task: Task) -> None:
            if task.error is not None:
                self.tell(QMessageBox.Icon.Warning, "Can't open Login Items", task.error)
        self.background.start(
            lambda: controls.open_in_finder([LOGIN_ITEMS_URL], self.runner), done)

    # ------------------------------------------------------------ dialogs

    def finished(self, task: Task, failed: str) -> None:
        if task.error is not None:
            self.tell(QMessageBox.Icon.Warning, failed, task.error)
        else:
            self.tell(QMessageBox.Icon.Information, "Done", task.result)
        self.refresh()

    def ask(self, icon: QMessageBox.Icon, title: str, text: str, action: str,
            default_go: bool) -> bool:
        box = QMessageBox(icon, title, title, QMessageBox.StandardButton.Cancel, self.parent)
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
