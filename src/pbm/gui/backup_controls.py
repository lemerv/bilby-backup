"""Dashboard Stop, Pause and Resume; all evidence and writes run on Background."""
from __future__ import annotations

from functools import partial
from typing import Callable

from PySide6.QtWidgets import (QHBoxLayout, QMenu, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from pbm import active, controls, launchd, settings
from pbm.config import Config
from pbm.core import PbmError, run
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import message, muted
from pbm.status import BackupStatus, Kind


def prepare(cfg: Config, stopping: bool, runner: Callable) -> controls.StopCheck | None:
    if stopping:
        return controls.stop_preflight(cfg, runner)
    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    if agent.running is None:
        raise PbmError("Couldn't confirm whether this backup is running. Refresh and try again.")
    record = active.read(cfg, agent.running)
    if agent.running and record is None:
        raise PbmError("The job is checking backups. Wait a moment, then try Pause again.")
    if record is not None and record.backup == cfg.backup_id:
        return controls.stop_preflight(cfg, runner)
    return None


def apply(cfg: Config, choice: str | None, checked: controls.StopCheck | None,
          runner: Callable) -> None:
    if checked is not None:
        controls.stop(cfg, checked.record, runner)
    elif choice is not None and prepare(cfg, False, runner) is not None:
        raise PbmError("This backup started while Pause was being checked. Choose Pause again "
                       "to confirm stopping it.")
    if choice is not None:
        try:
            settings.update_pause(cfg, choice)
        except PbmError as exc:
            if checked is not None:
                raise PbmError(f"Stop was requested, but the pause could not be saved: {exc}") \
                    from exc
            raise


class BackupControls(QWidget):
    def __init__(self, refresh: Callable = lambda: None, runner: Callable | None = None):
        super().__init__()
        self.refresh, self.runner = refresh, runner or run
        self.worker = Background(self)
        self.cfg: Config | None = None
        self.status: BackupStatus | None = None
        self.acting = False
        self.asked: QMessageBox | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.stop_button = QPushButton('Stop…')
        self.stop_button.clicked.connect(lambda: self.start())
        row.addWidget(self.stop_button)
        self.pause_button = QPushButton('Pause')
        self.pause_menu = QMenu(self.pause_button)
        for choice in settings.PAUSE_CHOICES:
            self.pause_menu.addAction(choice, partial(self.start, choice))
        self.pause_button.setMenu(self.pause_menu)
        row.addWidget(self.pause_button)
        self.resume_button = QPushButton('Resume')
        self.resume_button.clicked.connect(self.resume)
        row.addWidget(self.resume_button)
        self.note = muted('')
        row.addWidget(self.note, 1)
        column.addLayout(row)
        self.stop_button.hide()
        self.resume_button.hide()
        self.pause_button.setEnabled(False)

    def show_status(self, cfg: Config, status: BackupStatus) -> None:
        self.cfg, self.status = cfg, status
        running = status.kind.value in (Kind.RUNNING, Kind.STALLED) and status.queue_supported
        paused = settings.paused(status.schedule, status.read_at)
        self.stop_button.setVisible(running)
        self.stop_button.setEnabled(cfg.stop_and_pause and not self.acting)
        self.pause_button.setVisible(not paused)
        self.pause_button.setEnabled(cfg.stop_and_pause and not self.acting)
        self.resume_button.setVisible(paused)
        self.resume_button.setEnabled(cfg.stop_and_pause and not self.acting)
        if not self.acting:
            self.note.setText('Off' if not status.schedule.enabled else
                              settings.pause_description(status.schedule) if paused else '')
        if not cfg.stop_and_pause:
            self.note.setText('Install the update first to use Stop and Pause.')

    def busy(self, text: str) -> None:
        self.acting = True
        for button in (self.stop_button, self.pause_button, self.resume_button):
            button.setEnabled(False)
        self.note.setText(text)

    def start(self, choice: str | None = None) -> None:
        cfg = self.cfg
        if cfg is None or self.acting:
            return
        self.busy('Checking…')
        self.worker.start(lambda: prepare(cfg, choice is None, self.runner),
                          lambda task: self.checked(task, cfg, choice))

    def checked(self, task: Task, cfg: Config, choice: str | None) -> None:
        if task.error:
            self.done(task)
            return
        checked: controls.StopCheck | None = task.result
        if checked is not None:
            if not self.confirm(cfg, choice, checked):
                self.reset()
                return
        self.busy('Stopping…' if checked else 'Pausing…')
        self.worker.start(lambda: apply(cfg, choice, checked, self.runner), self.done)

    def confirm(self, cfg: Config, choice: str | None, checked: controls.StopCheck) -> bool:
        name = checked.name or f"backup {cfg.backup_id}"
        title = 'Pause backup' if choice is not None else 'Stop backup'
        detail = (checked.continuation if choice is None else
                  f'Pause: {choice}. Run Backup Now can run once and keeps the pause.')
        detail += ('\n\nStopping ends the whole pass. Other backups can run at the next '
                   '15-minute check, or with Run Backup Now. Pending requests stay queued '
                   'until they expire.')
        if checked.waiting:
            detail += '\n\nOther backups that may be waiting: ' + ', '.join(checked.waiting) + '.'
        box = QMessageBox(QMessageBox.Icon.Question, title, f'{title}: {name}?',
                          QMessageBox.StandardButton.Cancel, self)
        box.setInformativeText(detail)
        go = box.addButton('Stop and Pause' if choice is not None else 'Stop Backup',
                           QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        self.asked = box
        box.exec()
        self.asked = None
        return box.clickedButton() is go

    def resume(self) -> None:
        cfg = self.cfg
        if cfg is None or self.acting:
            return
        self.busy('Resuming…')
        self.worker.start(lambda: settings.update_pause(cfg, None), self.done)

    def reset(self) -> None:
        self.acting = False
        if self.cfg is not None and self.status is not None:
            self.show_status(self.cfg, self.status)

    def done(self, task: Task) -> None:
        self.reset()
        if task.error:
            box = message(self, "Couldn't change the backup", task.error)
            self.asked = box
            box.exec()
            self.asked = None
        self.refresh()

    def stop(self) -> None:
        self.worker.stop()  # finish an explicit settings write before quitting
