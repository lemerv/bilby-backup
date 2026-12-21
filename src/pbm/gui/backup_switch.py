"""The selected backup's on/off switch; saved at once, apart from Save. IO on Background."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import QMessageBox, QVBoxLayout, QWidget

from pbm import service
from pbm.config import Config
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import Inset, Switch, key_cell, message, muted
from pbm.status import BackupStatus
from pbm.text import FIRST_COPY, FIRST_EXPORT, folder_retention_text


def state_text(on: bool, runs_while_off: bool = False) -> str:
    # runs_while_off: the installed script runs an off backup for Run Backup Now (9c).
    if on:
        return "On: backs up on its schedule."
    return ("Off: this backup runs only when you press Run Backup Now. " if runs_while_off else
            "Off: this backup doesn't run, not even with Run Backup Now. ") + (
            "Its exports, logs and settings stay where they are.")


class BackupSwitch(QWidget):
    def __init__(self, refresh: Callable[[], None] = lambda: None,
                 ask: Optional[Callable[[QWidget], bool]] = None) -> None:
        super().__init__()
        self.refresh = refresh
        self.ask = ask or confirm_first_export
        self.worker = Background(self)
        self.cfg: Config | None = None
        self.status: BackupStatus | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        self.switch = Switch("Back up on schedule")
        self.switch.setEnabled(False)
        self.switch.clicked.connect(self.clicked)
        self.text = muted("")
        self.text.setWordWrap(True)
        row = Inset(form=True)
        row.add_row(key_cell("Back up on schedule", top=False), self.text, self.switch, stretch=1)
        column.addWidget(row)

    def show_status(self, cfg: Config, status: BackupStatus) -> None:
        self.cfg, self.status = cfg, status
        if self.worker.busy:
            return      # the saved value arrives with the next refresh
        on = status.schedule.enabled
        self.switch.setChecked(on)
        self.text.setText(state_text(on, cfg.runs_while_off) if cfg.reads_backups else
                          "Install the update first to turn backups on or off.")
        self.switch.setEnabled(cfg.reads_backups)
        self.switch.setToolTip("" if cfg.reads_backups else
                               "Install the update first to turn backups on or off")

    def clicked(self, on: bool) -> None:
        cfg, status = self.cfg, self.status
        if cfg is None or status is None or self.worker.busy:
            return
        if on and status.last_success.value is None and not self.ask(self):
            self.switch.setChecked(False)
            return
        self.switch.setEnabled(False)
        self.text.setText("Turning on…" if on else "Turning off…")
        self.worker.start(lambda: service.update_backup(cfg, enabled=on), self.saved)

    def saved(self, task: Task) -> None:
        if task.error:
            message(self, "Couldn’t change the backup", task.error).exec()
        self.switch.setEnabled(True)
        self.refresh()

    def stop(self) -> None:
        self.worker.wait()  # an explicit settings write finishes before quit


def confirm_first_export(parent: QWidget) -> bool:
    options = parent.status.schedule if isinstance(parent, BackupSwitch) and parent.status else None
    detail = (f'{FIRST_COPY} {folder_retention_text(options.keep_removed)}'
              if options is not None and options.kind == 'folder' else FIRST_EXPORT)
    box = QMessageBox(QMessageBox.Icon.Question, "Turn on this backup?",
                      detail,
                      QMessageBox.StandardButton.Cancel, parent)
    go = box.addButton("Turn On", QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(QMessageBox.StandardButton.Cancel)
    box.exec()
    return box.clickedButton() is go
