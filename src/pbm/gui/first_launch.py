# First launch and "No backups yet" (Phase 14), in place of the window's
# content. As the user chose (2026-12-22):
#
# 1. First launch (the backup script isn't installed): setup.first_launch
#    installs the script and, for a main backup never set up, writes its
#    removed record. Then the New Backup screen opens by itself, the same one
#    as the + button, with what to expect from macOS. The user picks Photos or
#    a folder; that first backup starts switched on.
# 2. Set Up Scheduled Backups (SetupAction's usual Set Up, which asks first and
#    may send the user to Login Items) or Not Now. Shown only when the job
#    isn't registered; the window's content comes back either way.
#
# With no backups listed (that screen cancelled, or every backup deleted), the
# window shows "No backups yet" and Add Backup, which opens the same screen.
# A main backup set up before keeps the window as it was.

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QPushButton, QStackedWidget, QVBoxLayout, QWidget

from pbm import config, settings, setup
from pbm.core import APP_NAME
from pbm.gui.setup_action import SetupAction
from pbm.gui.tasks import Task
from pbm.gui.widgets import button_row, heading, message, muted, page_layout, primary

WIDTH = 620
NO_BACKUPS = "No backups yet"
ADD = "Add Backup…"
ADD_TEXT = "Add one to back up your Photos library or a folder."
WELCOME = f"Welcome to {APP_NAME}"   # the script is missing: Continue installs it


class FirstLaunch(QStackedWidget):
    def __init__(self, action: SetupAction):
        super().__init__()
        self.action = action
        # The New Backup screen (BackupList.create, set by the window): the
        # new backup's options, or None when cancelled.
        self.add_backup: Callable[..., Optional[settings.Options]] = lambda **_: None
        self.missing = False       # the script isn't installed: first launch
        self.started = False       # first launch has begun by itself once
        self.installing = False
        self.finishing = False     # part 2 is showing
        self.job_set_up = False
        self.content = QWidget()   # the window's content, from around()
        self.empty = self.build_empty()
        self.ready = self.build_ready()
        self.welcome = QStackedWidget()
        self.welcome.addWidget(self.empty)
        self.welcome.addWidget(self.ready)

    def around(self, content: QWidget) -> QWidget:
        # The window's content, swapped for these pages while they're needed.
        self.content = content
        self.addWidget(content)
        self.addWidget(self.welcome)
        return self

    # ------------------------------------------------------------ the pages

    def page(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        self.title = heading(title)
        page = QWidget()
        outer = page_layout(page)
        outer.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column = QWidget()
        column.setMaximumWidth(WIDTH)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 24, 0, 0)
        layout.setSpacing(outer.spacing())
        layout.addWidget(self.title)
        outer.addWidget(column)
        outer.addStretch()
        return page, layout

    def build_empty(self) -> QWidget:
        page, layout = self.page(NO_BACKUPS)
        self.empty_title = self.title
        self.empty_text = muted(ADD_TEXT)
        layout.addWidget(self.empty_text)
        self.add_button = primary(ADD)
        self.add_button.clicked.connect(self.add)
        layout.addLayout(button_row(self.add_button))
        return page

    def build_ready(self) -> QWidget:
        page, layout = self.page(f"{APP_NAME} is ready")
        self.done_text = muted("")
        layout.addWidget(self.done_text)
        layout.addWidget(muted(f"Backups start once scheduled backups are set up. {APP_NAME} "
                               f"then checks every {config.INTERVAL_MINUTES} minutes and backs up "
                               "once a day. You can change when in Settings."))
        later = QPushButton("Not Now")
        later.clicked.connect(lambda: self.finish(False))
        self.set_up = primary("Set Up Scheduled Backups…")
        self.set_up.clicked.connect(lambda: self.finish(True))
        layout.addLayout(button_row(self.set_up, left=(later,)))
        return page

    # ------------------------------------------------------------ what's shown

    def show_script(self, script: Optional[setup.ScriptState], job_set_up: bool,
                    has_backups: bool = True) -> None:
        # From each refresh: while the script is missing, the welcome, begun
        # by itself once on a first launch (the job not set up: with a
        # registered job the user clicks Continue); "No backups yet" while
        # none is listed; part 2 until it's answered; else the content.
        self.job_set_up = job_set_up
        self.missing = script is not None and script.kind == "missing"
        self.empty_title.setText(WELCOME if self.missing else NO_BACKUPS)
        self.add_button.setText("Continue" if self.missing else ADD)
        self.empty_text.setVisible(not self.missing)
        if self.finishing:
            self.welcome.setCurrentWidget(self.ready)
        elif self.missing or not has_backups:
            self.welcome.setCurrentWidget(self.empty)
        shown = self.finishing or self.missing or not has_backups
        self.setCurrentWidget(self.welcome if shown else self.content)
        if self.missing and not job_set_up and not self.started:
            self.started = True
            QTimer.singleShot(0, self.add)   # after this refresh is drawn

    # ------------------------------------------------------------ actions

    def add(self) -> None:
        # First launch's setup, then the New Backup screen; only the screen
        # once the script is installed.
        if self.installing:
            return
        if not self.missing:
            self.new_backup()
            return
        cfg = self.action.config()
        if cfg is None:
            return
        self.installing = True
        self.add_button.setEnabled(False)
        self.action.background.start(
            lambda: setup.first_launch(cfg, self.action.runner), self.installed)

    def installed(self, task: Task) -> None:
        self.installing = False
        self.add_button.setEnabled(True)
        if task.error is not None:
            message(self, "Couldn't set up " + APP_NAME, task.error).exec()
            return
        self.missing = False
        if task.result:   # a backup set up before: nothing to create
            self.done_text.setText(f"{APP_NAME} is ready.")
            self.offer_schedule()
        else:
            self.new_backup()

    def new_backup(self) -> None:
        created = self.add_backup(first=True)
        if created is None:
            self.action.refresh()
            return
        self.done_text.setText(f"{APP_NAME} is ready to back up to "
                               f"{settings.folder_text(created.destination or '')}.")
        self.offer_schedule()

    def offer_schedule(self) -> None:
        if not self.job_set_up:   # scheduled backups already registered: nothing to ask
            self.finishing = True
            self.welcome.setCurrentWidget(self.ready)
            self.setCurrentWidget(self.welcome)
        self.action.refresh()

    def finish(self, set_up: bool) -> None:
        self.finishing = False
        self.setCurrentWidget(self.content)
        if set_up:
            self.action.offer("not set up")
