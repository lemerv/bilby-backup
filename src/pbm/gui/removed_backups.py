# Deleting a backup's own records (approved 2026-12-15): the question both the
# sidebar's Remove… and App Settings' Removed backups ask, and that list.
# service.delete_backup does the work on a Background, idle and under the lock.

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from pbm import service
from pbm.config import Backup, Config
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import ElidedLabel, Inset, message, muted, named, section, Popup

DELETE = 'Remove and Delete Records'
DELETE_RECORDS = 'Delete Records'


def delete_text(name: str, kind: str, destination: str, removed: bool = False) -> str:
    where = f' in {destination}' if destination else ''
    kept = ('The backed-up files' + where + ' stay, with any Removed folders.')
    gone = '' if removed else f'{name} is removed and never runs again. '
    text = (gone + 'Its settings, run history, logs '
            + ('and export database ' if kind == 'photos' else '')
            + f'are deleted from this Mac; they can’t be brought back. {kept}')
    if kind == 'photos':
        text += ('\n\nUsing the same folder again later means a full re-export: without the '
                 'export database the backup can’t tell what is already there.')
    return text + '\n\nIt can’t be done while a backup runs.'


def confirm_delete(parent: QWidget, name: str, kind: str, destination: str,
                   remember: Callable[[Optional[QMessageBox]], None] = lambda box: None,
                   removed: bool = False) -> bool:
    # `removed`: already removed (App Settings' list), so only its records go.
    title = f'Delete {name}’s records?' if removed else f'Remove {name} and delete its records?'
    box = Popup(QMessageBox.Icon.Warning, 'Remove this backup?', title,
                      QMessageBox.StandardButton.Cancel, parent)
    box.setInformativeText(delete_text(name, kind, destination, removed))
    go = named(box.addButton(DELETE_RECORDS if removed else DELETE,
                             QMessageBox.ButtonRole.AcceptRole), 'dangerButton')
    box.setDefaultButton(QMessageBox.StandardButton.Cancel)
    remember(box)
    box.exec()
    remember(None)
    return box.clickedButton() is go


class RemovedBackups(QWidget):
    """Backups removed before deleting existed: offered, never automatic."""

    def __init__(self, refresh: Callable[[], None] = lambda: None):
        super().__init__()
        self.refresh = refresh
        self.cfg: Optional[Config] = None
        self.found: list[service.RemovedBackup] = []
        self.asked: Optional[QMessageBox] = None
        self.worker = Background(self)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(8)
        self.hide()

    def load(self, cfg: Config) -> None:
        self.cfg = cfg
        self.worker.start(lambda: service.removed_backups(cfg), self.loaded)

    def loaded(self, task: Task) -> None:
        self.found = [] if task.error else task.result
        self.build()

    def build(self) -> None:
        while self.column.count():
            item = self.column.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self.setVisible(bool(self.found))
        if not self.found:
            return
        self.column.addWidget(section('Removed backups'))
        self.column.addWidget(muted('These backups no longer run, but their settings, history '
                                    'and logs are still on this Mac, and no other backup can '
                                    'use their folders. Delete clears those records. The '
                                    'backed-up files stay.'))
        rows = Inset()
        for removed in self.found:
            cell = QWidget()
            column = QVBoxLayout(cell)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(1)
            column.addWidget(QLabel(removed.name))
            column.addWidget(named(ElidedLabel(removed.destination), 'small'))
            button = named(QPushButton('Delete…'), 'dangerButton')
            button.setEnabled(not self.worker.busy)
            button.clicked.connect(lambda _=False, r=removed: self.delete(r))
            rows.add_row(cell, button, stretch=0)
        self.column.addWidget(rows)

    def delete(self, removed: service.RemovedBackup) -> None:
        cfg = self.cfg
        if cfg is None or self.worker.busy:
            return
        if not confirm_delete(self, removed.name, removed.kind, removed.destination,
                              self.remember, removed=True):
            return
        backup: Backup = removed.backup
        self.worker.start(lambda: service.delete_backup(cfg, backup), self.deleted)

    def remember(self, box: Optional[QMessageBox]) -> None:
        self.asked = box

    def deleted(self, task: Task) -> None:
        if task.error:
            message(self, 'Couldn’t delete the backup’s records', task.error).exec()
        if self.cfg is not None:
            self.load(self.cfg)
        self.refresh()

    def stop(self) -> None:
        self.worker.wait()   # a delete in progress finishes before quit
