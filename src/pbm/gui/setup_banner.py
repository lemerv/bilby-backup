"""What the window shows about setting up: the callouts above every selected
backup's tabs (the job's setup state, and Update Backup Script after an
update), and the first-launch screen or "No backups yet" in place of the window's content."""
from typing import Optional

from PySide6.QtWidgets import QVBoxLayout, QWidget

from pbm import service, setup
from pbm.gui.first_launch import FirstLaunch
from pbm.gui.setup_action import SetupAction, setup_callout, update_callout
from pbm.gui.widgets import Callout


class SetupBanner(QWidget):
    def __init__(self, action: SetupAction):
        super().__init__()
        self.offer = action.offer
        self.finish = action.auto_finish
        self.welcome = FirstLaunch(action)
        self.setup: Optional[service.Setup] = None
        self.script: Optional[setup.ScriptState] = None
        self.has_backups = True
        self.note: Optional[Callout] = None          # the job's setup state
        self.update_note: Optional[Callout] = None   # Update Backup Script
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(16, 8, 16, 0)
        self.hide()

    def update_setup(self, state: service.Setup, script: Optional[setup.ScriptState] = None,
                     has_backups: bool = True) -> None:
        self.has_backups = has_backups
        self.welcome.show_script(script, state.kind != "not set up", has_backups)
        self.finish(state)
        if (self.setup, self.script) == (state, script):
            return
        self.setup, self.script = state, script
        for old in (self.note, self.update_note):
            if old is not None:
                old.setParent(None)
                old.deleteLater()
        self.note = setup_callout(state, self.offer)
        self.update_note = update_callout(script, self.offer)
        notes = [n for n in (self.update_note, self.note) if n is not None]
        for note in notes:
            self.column.addWidget(note)
        self.setVisible(bool(notes))

    def restyle(self) -> None:
        state, script = self.setup, self.script
        self.setup = self.script = None
        if state is not None:
            self.update_setup(state, script, self.has_backups)
