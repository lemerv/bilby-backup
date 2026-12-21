"""The app's setup callout, visible above every selected backup's tabs."""
from PySide6.QtWidgets import QVBoxLayout, QWidget

from pbm.gui.setup_action import setup_callout


class SetupBanner(QWidget):
    def __init__(self, offer):
        super().__init__()
        self.offer = offer
        self.setup = None
        self.note = None
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(16, 8, 16, 0)
        self.hide()

    def update_setup(self, setup):
        if self.setup == setup:
            return
        self.setup = setup
        if self.note is not None:
            self.note.setParent(None)
            self.note.deleteLater()
        self.note = setup_callout(setup, self.offer)
        self.setVisible(self.note is not None)
        if self.note is not None:
            self.column.addWidget(self.note)

    def restyle(self):
        setup = self.setup
        self.setup = None
        if setup is not None:
            self.update_setup(setup)
