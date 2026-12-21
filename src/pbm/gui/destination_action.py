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

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from pbm import service, settings
from pbm.config import Config
from pbm.core import run
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import message
from pbm.text import folder_retention_text

TITLE = "Change Export Folder"
MOVED = "I've Moved the Export Here"
FRESH = "Start a Fresh Export Here"
USE = "Use This Folder"
HOLDS_FILES = ("{path} already holds files. The export goes in beside them: nothing in it "
               "is changed or removed, but a photo already there from an earlier export is "
               "exported again as a second copy.")


def choose_with_dialog(parent: QWidget, start: str) -> Optional[str]:
    path = QFileDialog.getExistingDirectory(parent, "Choose the export folder", start)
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
        if task.error is not None:
            self.tell("Couldn't check the folder", task.error)
            return
        found: service.DestinationCheck = task.result
        if found.problem:
            self.tell("Can't use this folder", found.problem)
            return
        if found.folder:
            note = (found.note or '') + ('\n\n' + found.warning if found.warning else '')
            text = ('The next run copies the source into its named folder here. '
                    + folder_retention_text(keep_removed))
            if found.has_export_db:
                text += ('\n\nIf you moved the existing copy here, choose its parent folder. '
                         'Otherwise this starts a fresh copy and leaves the old destination alone.')
            if found.mirror_present:
                text += '\n\nA copy with this source name already exists here and will be compared.'
            if found.has_export_db:
                box = self.question(f'Change destination to {found.path}?', text + '\n\n' + note)
                moved = box.addButton("I've Moved the Copy Here", QMessageBox.ButtonRole.AcceptRole)
                fresh = box.addButton('Start a Fresh Copy Here', QMessageBox.ButtonRole.AcceptRole)
                clicked = self.show(box)
                if clicked is moved:
                    if found.mirror_present:
                        self.chosen(found.path)
                    else:
                        self.tell('Copy not found', 'Choose the parent folder holding the copy '
                                  'named after the source. The app does not move files.')
                elif clicked is fresh:
                    if found.mirror_present:
                        self.tell('Choose a fresh destination', 'This destination already contains '
                                  'a folder named after the source. Choose another destination.')
                    elif self.ask('Start a fresh copy?', 'The whole source is copied here. '
                                  'The old destination stays.', 'Start a Fresh Copy Here', False):
                        self.chosen(found.path)
                return
            if self.ask(f'Use {found.path} as the destination?', text + '\n\n' + note,
                        USE, default_go=False):
                self.chosen(found.path)
            return
        note = f"\n\n{found.note}" if found.note else ""
        if self.adding or not found.has_export_db:
            held = "" if found.empty else "\n\n" + HOLDS_FILES.format(path=found.path)
            if self.ask(f"Export to {found.path}?",
                        "The backup hasn't exported anything yet, so it starts in this folder "
                        f"from the next run once you save.{held}{note}", USE,
                        default_go=found.empty):
                self.chosen(found.path)
            return
        box = self.question(
            f"Change the export folder to {found.path}?",
            "The backup has exported before, to " + found.current + ". Either:\n\n"
            "• You've moved that export here yourself (in Finder): the backup carries on and "
            "exports only what's new or changed. The app never moves files.\n\n"
            "• Or start a fresh export here: every photo in the library is exported again, "
            "which took over a day the first time. The old folder is left as it is." + note)
        moved = box.addButton(MOVED, QMessageBox.ButtonRole.AcceptRole)
        fresh = box.addButton(FRESH, QMessageBox.ButtonRole.AcceptRole)
        clicked = self.show(box)
        if clicked is moved:
            if not found.years:
                self.tell("This doesn't look like the export",
                          f"{found.path} has no year folders (like 2024), as the export has. "
                          "Choose the folder you moved the export into: the one holding the "
                          "year folders.")
                return
            self.chosen(found.path)
        elif clicked is fresh:
            held = "" if found.empty else "\n\n" + HOLDS_FILES.format(path=found.path)
            if self.ask("Export the whole library again?",
                        f"Every photo is exported again into {found.path}. It runs in the "
                        "background over many hours, and the folder needs as much space as "
                        "the current export. The old export stays where it is." + held,
                        FRESH, default_go=False):
                self.chosen(found.path)

    def question(self, text: str, informative: str) -> QMessageBox:
        box = QMessageBox(QMessageBox.Icon.Question, TITLE, text,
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
