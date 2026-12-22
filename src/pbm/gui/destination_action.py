# Choosing the export folder (Phase 7): a folder dialog, then a background
# service.destination_check, then the guided choice. Nothing is saved here:
# Backup options saves the choice as soon as it's made.
#
# - No export database yet: any usable folder.
# - With one: "I've Moved the Export Here" (the folder holds year folders, so
#   --update carries on: osxphotos stores paths relative to the export folder)
#   or "Start a Fresh Export Here" (every photo is exported again, and the old
#   folder is left as it is). The app never moves, copies or deletes exported
#   files.
# - A folder that already holds files warns, with Cancel the default, rather
#   than refusing (2026-12-15): e.g. a deleted backup's old export.

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QDir
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from pbm import service, settings
from pbm.config import Config
from pbm.core import run
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import message, Popup
from pbm.text import folder_retention_text

TITLE = "Change Export Folder"
MOVED = "I've Moved the Export Here"
FRESH = "Start a Fresh Export Here"
USE = "Use This Folder"
HOLDS_FILES = ("{path} already holds files. The export goes in beside them: nothing in it "
               "is changed or removed, but a photo already there from an earlier export is "
               "exported again as a second copy.")


def choose_with_dialog(parent: QWidget, start: str) -> Optional[str]:
    path = QFileDialog.getExistingDirectory(parent, "Choose the export folder",
                                            start or QDir.homePath())
    return path or None


class DestinationAction:
    def __init__(self, parent: QWidget, background: Background,
                 chosen: Callable[[str], None],
                 choose: Callable[[QWidget, str], Optional[str]] = choose_with_dialog,
                 runner: Optional[Callable] = None):
        # `choose` and `runner`: stand-ins for tests (no dialog, no mount).
        self.parent = parent
        self.background = background
        self.chosen = chosen
        self.choose = choose
        self.runner = runner
        self.adding = False
        self.folder_options: settings.Options | None = None
        self.asked: Optional[QMessageBox] = None   # the open question (tests answer it)

    def start(self, cfg: Config, current: str) -> None:
        path = self.choose(self.parent, current)
        if not path:
            return
        path = path.rstrip("/") or "/"
        if path == current:
            return
        runner = self.runner or run
        options = self.folder_options
        check = (lambda: service.folder_destination_check(cfg, path, options,
                                                         runner, self.adding)) \
            if options is not None else \
            (lambda: service.destination_check(cfg, path, runner, self.adding))
        self.background.start(check, lambda task: self.checked(
            task, options.keep_removed if options is not None else True))

    def checked(self, task: Task, keep_removed: bool = True) -> None:
        # Picking the folder is the choice (user, 2026-12-22): a question only
        # when there's a real warning, or one decision to make (moved or fresh).
        if task.error is not None:
            self.tell("Couldn't check the folder", task.error)
            return
        found: service.DestinationCheck = task.result
        if found.problem:
            self.tell("Can't use this folder", found.problem)
            return
        note = f"\n\n{found.note}" if found.note else ""
        if found.folder:
            if found.has_export_db:
                box = self.question(
                    f"Change the destination to {found.path}?",
                    "This backup has copied before, somewhere else. If you moved that copy "
                    "here yourself (in Finder), choose I've Moved the Copy Here: it carries on "
                    "from it. Otherwise choose Start a Fresh Copy Here: the whole source is "
                    "copied again, and the old destination stays as it is. "
                    + folder_retention_text(keep_removed) + note)
                moved = box.addButton("I've Moved the Copy Here", QMessageBox.ButtonRole.AcceptRole)
                fresh = box.addButton('Start a Fresh Copy Here', QMessageBox.ButtonRole.AcceptRole)
                clicked = self.show(box)
                if clicked is moved and not found.mirror_present:
                    self.tell('Copy not found', 'Choose the parent folder holding the copy '
                              'named after the source. The app does not move files.')
                elif clicked is fresh and found.mirror_present:
                    self.tell('Choose a fresh destination', 'This destination already contains '
                              'a folder named after the source. Choose another destination.')
                elif clicked in (moved, fresh):
                    self.chosen(found.path)
                return
            if found.warning and not self.ask(f'Use {found.path} as the destination?',
                                              found.warning + note, USE, default_go=False):
                return
            self.chosen(found.path)
            return
        held = "" if found.empty else HOLDS_FILES.format(path=found.path)
        if self.adding or not found.has_export_db:
            if held and not self.ask(f"Export to {found.path}?", held + note, USE,
                                     default_go=False):
                return
            self.chosen(found.path)
            return
        box = self.question(
            f"Change the export folder to {found.path}?",
            "The backup has exported before, to " + (found.current or "another folder") +
            ". If you moved that export here yourself (in Finder), choose " + MOVED + ": it "
            "carries on and exports only what's new or changed. Otherwise choose " + FRESH +
            ": every photo is exported again over many hours, the folder needs as much space "
            "as the current export, and the old folder stays as it is."
            + (f"\n\n{held}" if held else "") + note)
        moved = box.addButton(MOVED, QMessageBox.ButtonRole.AcceptRole)
        fresh = box.addButton(FRESH, QMessageBox.ButtonRole.AcceptRole)
        clicked = self.show(box)
        if clicked is moved and not found.years:
            self.tell("This doesn't look like the export",
                      f"{found.path} has no year folders (like 2024), as the export has. "
                      "Choose the folder you moved the export into: the one holding the "
                      "year folders.")
        elif clicked in (moved, fresh):
            self.chosen(found.path)

    def question(self, text: str, informative: str) -> QMessageBox:
        box = Popup(QMessageBox.Icon.Question, TITLE, text,
                          QMessageBox.StandardButton.Cancel, self.parent)
        box.setInformativeText(informative)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box

    def ask(self, text: str, informative: str, go_text: str, default_go: bool) -> bool:
        box = self.question(text, informative)
        go = box.addButton(go_text, QMessageBox.ButtonRole.AcceptRole)
        if default_go:
            box.setDefaultButton(go)
        return self.show(box) is go

    def show(self, box: QMessageBox) -> object:
        self.asked = box
        box.exec()
        self.asked = None
        return box.clickedButton()

    def tell(self, title: str, text: str) -> None:
        self.show(message(self.parent, title, text, QMessageBox.Icon.Information))
