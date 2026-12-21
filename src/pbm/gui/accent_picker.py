"""App Settings' accent swatches. Saving is on Background."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QApplication, QButtonGroup, QHBoxLayout, QToolButton, QWidget

from pbm import preferences
from pbm.accent import ACCENTS
from pbm.gui import theme
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import message


class AccentPicker(QWidget):
    picked = Signal(str)

    def __init__(self, path, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.path = path
        self.worker = Background(self)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)   # a save in progress finishes first
        self.previous = theme.accent().id
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QToolButton] = {}
        for accent in ACCENTS.values():
            button = QToolButton()
            button.setObjectName("accentSwatch")
            button.setFixedSize(32, 32)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setToolTip(accent.name)
            button.setAccessibleName(accent.name)
            button.clicked.connect(lambda _=False, a=accent.id: self.choose(a))
            theme.bind(button, swatch_style(button, accent.light_fill))
            self.group.addButton(button)
            self.buttons[accent.id] = button
            row.addWidget(button)
        row.addStretch()
        self.buttons[self.previous].setChecked(True)

    def choose(self, choice: str) -> None:
        # Shown at once; saved on Background, and put back if the save fails.
        if choice == theme.accent().id or self.worker.busy:
            self.buttons[theme.accent().id].setChecked(True)
            return
        self.previous = theme.accent().id
        theme.set_accent(choice)
        self.picked.emit(choice)
        path = self.path
        self.worker.start(lambda: preferences.save_accent(path, choice), self.saved)

    def saved(self, task: Task) -> None:
        if task.error:
            theme.set_accent(self.previous)
            self.buttons[self.previous].setChecked(True)
            message(self, "Couldn’t save the accent colour", task.error).exec()

    def stop(self) -> None:
        self.worker.wait()   # an explicit save finishes before quit


def swatch_style(button: QToolButton, fill: str) -> Callable[[theme.Colours], None]:
    # The swatch in its own colour; the ring (chosen or focused) in the theme's focus colour.
    def render(c: theme.Colours) -> None:
        button.setStyleSheet(f"""
            QToolButton#accentSwatch {{ background: {fill}; padding: 0;
                border: 3px solid transparent; border-radius: 16px; }}
            QToolButton#accentSwatch:checked {{ border-color: {c.focus}; }}
            QToolButton#accentSwatch[keyboardFocus="true"]:focus {{ border-color: {c.focus}; }}
        """)
    return render
