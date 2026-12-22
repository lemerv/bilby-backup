"""Toolbar and tab bar, kept apart from window coordination."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QSizePolicy, QToolBar,
                           QToolButton, QWidget)
from pbm.gui import theme
from pbm.gui.first_launch import NO_BACKUPS

TABS = [("Dashboard", "dashboard"), ("Logs", "log"), ("History", "history"),
    ("Settings", "gear")]

def pane_icon(name: str) -> QIcon:
    # Checked tabs use the accent's ink, as their label does.
    c = theme.colours()
    return theme.icon(name, 22, c.secondary, checked=c.accent_text)


def build_toolbar(self) -> None:
    self.toolbar_actions = {}
    toolbar = QToolBar()
    toolbar.setMovable(False)
    toolbar.setFloatable(False)
    toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    toolbar.setIconSize(QSize(20, 20))
    toolbar.toggleViewAction().setVisible(False)
    for key, text, slot in [
        ("run", "Run Backup Now", self.run_backup),
        (None, None, None),
        ("refresh", "Refresh", lambda: self.refresh(recheck_setup=True)),
        ("photos", "Open Export Folder", lambda: self.open_folder("destination")),
        ("folder", "Open Logs Folder", lambda: self.open_folder("logs")),
    ]:
        if key is None or text is None or slot is None:
            toolbar.addSeparator()
            continue
        action = QAction(theme.icon(key, 20), text, self)
        action.setToolTip(text)
        action.triggered.connect(slot)
        toolbar.addAction(action)
        self.toolbar_actions[key] = action
    self.toolbar_actions["refresh"].setShortcut("Ctrl+R")
    for key in ("run", "photos", "folder"):
        self.toolbar_actions[key].setEnabled(False)   # until the first refresh
    spacer = QWidget()
    spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    toolbar.addWidget(spacer)
    self.toolbar = toolbar
    self.addToolBar(toolbar)

def pane_bar(self) -> QWidget:
    bar = QFrame()
    bar.setObjectName("paneBar")
    row = QHBoxLayout(bar)
    row.setContentsMargins(12, 6, 12, 6)
    row.setSpacing(4)
    row.addStretch()
    self.panes = QButtonGroup(self)
    self.panes.setExclusive(True)
    for index, (title, icon) in enumerate(TABS):
        button = QToolButton()
        button.setObjectName("pane")
        button.setText(title)
        button.setIcon(pane_icon(icon))
        button.setIconSize(QSize(22, 22))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setCheckable(True)
        button.setMinimumWidth(80)
        button.setShortcut(f"Ctrl+{index + 1}")
        button.clicked.connect(lambda _=False, i=index: self.tabs.setCurrentIndex(i))
        self.panes.addButton(button, index)
        row.addWidget(button)
    row.addStretch()
    self.panes.button(0).setChecked(True)
    return bar


def update_toolbar(self, snapshot) -> None:
    # With no backups yet there's nothing to run or open.
    for key in ('photos', 'folder'):
        self.toolbar_actions[key].setEnabled(bool(snapshot.backups))
    if not snapshot.backups:
        self.toolbar_actions['run'].setEnabled(False)
        self.toolbar_actions['run'].setToolTip(f"Run Backup Now: {NO_BACKUPS}")
    self.toolbar_actions['photos'].setText('Open Backup Folder' if
        snapshot.status.schedule.kind == 'folder' else 'Open Export Folder')

