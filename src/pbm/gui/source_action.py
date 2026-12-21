"""Choose/read a folder source on Background, inside the existing app process."""
from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from pbm import service, settings
from pbm.core import run
from pbm.gui.tasks import Background
from pbm.gui.widgets import message
from pbm.text import folder_retention_text, size_text


def choose_source(parent: QWidget, current: str) -> str | None:
    return QFileDialog.getExistingDirectory(parent, 'Choose the source folder', current) or None


class SourceAction:
    def __init__(self, parent, background: Background, chosen: Callable,
                 choose: Callable = choose_source, runner: Callable = run):
        self.parent, self.background, self.chosen = parent, background, chosen
        self.choose, self.runner = choose, runner
        self.asked: QMessageBox | None = None

    def start(self, cfg, current='', destination=None, keep_removed=True):
        path = self.choose(self.parent, current)
        # The macOS panel can return a folder with a trailing /, which settings
        # refuse (the destination chooser has done the same since Phase 7).
        path = path.rstrip('/') or '/' if path else path
        if not path or path == current:
            return
        self.background.start(lambda: service.source_check(cfg, path, destination, self.runner),
                              lambda task: self.checked(task, bool(current), keep_removed))

    def checked(self, task, changing=False, keep_removed=True):
        found = task.result
        if task.error or found.problem:
            self.asked = message(self.parent, 'Cannot use this source', task.error or found.problem)
            self.asked.exec()
            self.asked = None
            return
        detail = (f'{settings.folder_text(found.path)}\n{found.volume.title()} · '
                  f'{size_text(found.bytes)} · {found.files:,} files\n'
                  'Includes hidden files. The source is read only by the backup.')
        if found.warning:
            detail += '\n\n' + found.warning
        retention = folder_retention_text(keep_removed) + (
            ' The removal stop still applies.' if keep_removed else
            ' The removal stop still pauses large deletions, but not overwrites.')
        if changing:
            detail += ('\n\nIf you moved the source, the next run compares it with the existing '
                       'copy. For a different source, use a new destination for a fresh copy. '
                       + retention)
        box = QMessageBox(QMessageBox.Icon.Question, 'Choose source folder', detail,
                          QMessageBox.StandardButton.Cancel, self.parent)
        go = box.addButton('Use This Source', QMessageBox.ButtonRole.AcceptRole)
        different = None
        if changing:
            go.setText("I've Moved the Source Here")
            different = box.addButton('Use a Different Source', QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        self.asked = box
        box.exec()
        self.asked = None
        clicked = box.clickedButton()
        if different is not None and clicked is different:
            box = QMessageBox(QMessageBox.Icon.Warning, 'Use a different source?',
                              'The next run compares the new source with its named mirror. '
                              f'{retention} '
                              'Choose a new destination in Settings if you want a fresh copy.',
                              QMessageBox.StandardButton.Cancel, self.parent)
            confirm = box.addButton('Use This Source', QMessageBox.ButtonRole.AcceptRole)
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            self.asked = box
            box.exec()
            self.asked = None
            if box.clickedButton() is confirm:
                self.chosen(found)
        elif clicked is go:
            self.chosen(found)
