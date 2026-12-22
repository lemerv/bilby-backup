"""Choose/read a folder source on Background, inside the existing app process."""
from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from pbm import service, settings
from pbm.core import run
from pbm.gui.tasks import Background
from pbm.gui.widgets import message, Popup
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
        # Picking the folder is the choice (user, 2026-12-22): a first source
        # is asked about only with a warning; a changed one asks once whether
        # it was moved or is a different folder.
        found = task.result
        if task.error or found.problem:
            self.asked = message(self.parent, 'Cannot use this source', task.error or found.problem)
            self.asked.exec()
            self.asked = None
            return
        if not changing and not found.warning:
            self.chosen(found)
            return
        detail = (f'{settings.folder_text(found.path)}\n{found.volume.title()} · '
                  f'{size_text(found.bytes)} · {found.files:,} files')
        if found.warning:
            detail += '\n\n' + found.warning
        if changing:
            detail += ('\n\nIf you moved the source folder here, the next run compares it with '
                       'the existing copy. If it is a different folder, the next run makes the '
                       'copy match it. ' + folder_retention_text(keep_removed)
                       + ' For a separate copy, choose a new destination instead.')
        box = Popup(QMessageBox.Icon.Question, 'Choose source folder',
                    'Use this source folder?', QMessageBox.StandardButton.Cancel, self.parent)
        box.setInformativeText(detail)
        go = box.addButton("I've Moved the Source Here" if changing else 'Use This Source',
                           QMessageBox.ButtonRole.AcceptRole)
        different = (box.addButton('Use a Different Source', QMessageBox.ButtonRole.AcceptRole)
                     if changing else None)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        self.asked = box
        box.exec()
        self.asked = None
        if box.clickedButton() in (go, different):
            self.chosen(found)
