# The main window: a toolbar, the tabs (Dashboard, Logs, History, Settings)
# chosen from a pane bar as in a Mac app's settings, and a status bar. It
# keeps the chrome and the refresh timer; each tab is its own module
# (docs/architecture.md, Rules for new code: MainWindow doesn't grow).
#
# Every second, on Refresh and on coming back to the app, one refresh
# runs in the background (gui/refresh.Refresher.take) and the tabs draw what
# it read. Nothing here reads a file or runs a command on the UI thread.

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QMainWindow, QStackedWidget,
                               QVBoxLayout, QWidget)

from pbm import config, controls
from pbm.core import APP_NAME
from pbm.gui import theme
from pbm.gui.backup_list import BackupList
from pbm.gui.chrome import TABS, build_toolbar, pane_bar, pane_icon, update_toolbar
from pbm.gui.settings_window import SettingsWindow
from pbm.gui.setup_banner import SetupBanner
from pbm.gui.dashboard import Dashboard
from pbm.gui.history_view import HistoryTab
from pbm.gui.logs_view import LogsTab
from pbm.gui.refresh import Refresher, Snapshot
from pbm.gui.run_action import RunAction, enabled
from pbm.gui.settings_view import SettingsTab
from pbm.gui.setup_action import SetupAction
from pbm.gui.tasks import QUIT_WAIT, Background, Task
from pbm.gui.widgets import message, named, tabular_digits
from pbm.status import Monitor

REFRESH_SECONDS = 1

class MainWindow(QMainWindow):
    toolbar_actions: dict[str, QAction]
    panes: QButtonGroup
    def __init__(self, monitor: Optional[Monitor] = None, refresh_seconds: float = REFRESH_SECONDS,
                 runner: Optional[Callable] = None):
        # `runner`: for tests, a stand-in for core.run in the actions.
        super().__init__()
        self.refresher = Refresher(monitor)
        self.checks = Background(self)
        self.doing = Background(self)   # actions: Run Backup Now, Show in Finder, open a folder
        self.run_action = RunAction(self, self.doing, self.refresh, runner)
        self.snapshot: Optional[Snapshot] = None
        self.setup = SetupAction(self, self.doing, lambda: self.refresh(recheck_setup=True),
                                 runner, lambda: (self.snapshot.backups[0].cfg
                                                  if self.snapshot.backups
                                                  else self.snapshot.cfg)
                                 if self.snapshot else None)
        self.setWindowTitle(APP_NAME)
        self.resize(1120, 780)
        theme.apply()
        self.setUnifiedTitleAndToolBarOnMac(True)
        build_toolbar(self)
        self.app_settings = SettingsWindow(self, self.setup.offer, self.setup.uninstall)
        preferences = QAction('Settings…', self)
        preferences.setMenuRole(QAction.MenuRole.PreferencesRole)
        preferences.setShortcut(QKeySequence("Ctrl+,"))
        preferences.triggered.connect(self.app_settings.present)
        self.menuBar().addMenu(APP_NAME).addAction(preferences)

        self.dashboard = Dashboard(self.setup.offer, show_callout=False,
                                   refresh=self.refresh, runner=runner)
        self.logs = LogsTab(self.reveal)
        self.history = HistoryTab(self.open_log)
        self.settings = SettingsTab(self.setup.offer, self.setup.uninstall, self.refresh)
        self.tab_widgets: list[QWidget] = [self.dashboard, self.logs, self.history, self.settings]
        central = named(QWidget(), "windowBody")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.backup_list = BackupList(self.refresh, runner)
        self.backup_list.selected.connect(self.select_backup)
        content = QWidget()
        self.callout = SetupBanner(self.setup)   # with the first-launch screen
        self.callout.welcome.add_backup = self.backup_list.create
        row.addWidget(self.callout.welcome.around(self.backup_list.beside(content)))
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.callout)
        column.addWidget(pane_bar(self))
        self.tabs = QStackedWidget()
        for widget in self.tab_widgets:
            self.tabs.addWidget(widget)
        column.addWidget(self.tabs)
        self.setCentralWidget(central)
        self.tabs.currentChanged.connect(self.tab_changed)
        tabular_digits(self.statusBar()).showMessage("Reading the backup's status…")

        QGuiApplication.styleHints().colorSchemeChanged.connect(self.restyle)
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            app.applicationStateChanged.connect(self.app_state_changed)
        self.timer = QTimer(self, interval=int(refresh_seconds * 1000))
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def tab_changed(self, index: int) -> None:
        self.panes.button(index).setChecked(True)
        self.refresh()

    def show_tab(self, widget: QWidget) -> None:
        self.tabs.setCurrentWidget(widget)

    def restyle(self) -> None:
        # Light or dark mode changed.
        theme.apply()
        for key, action in self.toolbar_actions.items():
            action.setIcon(theme.icon(key, 20))
        for index, (_, icon) in enumerate(TABS):
            self.panes.button(index).setIcon(pane_icon(icon))
        self.app_settings.view.restyle()
        self.callout.restyle()
        for restyle in filter(None, (getattr(w, "restyle", None) for w in self.tab_widgets)):
            restyle()

    def app_state_changed(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive:
            self.refresh(recheck_setup=True)   # back from Login Items, perhaps

    def refresh(self, recheck_setup: bool = False) -> None:
        self.refresher.recheck_setup |= recheck_setup   # read and cleared by take()
        self.checks.start(self.refresher.take, self.refreshed)

    def select_backup(self, identifier: str) -> None:
        self.refresher.selected = identifier
        if self.snapshot is not None:
            from dataclasses import replace
            item = next((s for s in self.snapshot.backups if s.backup.id == identifier), None)
            if item is not None:
                self.snapshot = replace(self.snapshot, cfg=item.cfg, status=item.status,
                                        history=item.history)
                self.dashboard.show_status(item.status, self.snapshot.taken, self.snapshot.setup)
                self.show_snapshot(self.snapshot)
        self.refresh()

    def refreshed(self, task: Task) -> None:
        if task.error is not None:
            self.statusBar().showMessage(f"Couldn't read the backup's status: "
                                         f"{task.error.strip().splitlines()[-1]}")
            return
        snapshot: Snapshot = task.result
        if snapshot.cfg.backup_id != self.refresher.selected and any(
                item.backup.id == self.refresher.selected for item in snapshot.backups):
            self.refresh()
            return
        self.refresher.selected = snapshot.cfg.backup_id
        self.snapshot = snapshot
        self.dashboard.show_status(snapshot.status, snapshot.taken, snapshot.setup)
        self.show_snapshot(snapshot)
        bytes_read = snapshot.status.bytes_read
        read = f"read {bytes_read:,} new log bytes" if bytes_read else "no new log lines"
        last = f"last check {snapshot.last_check:%H:%M}" if snapshot.last_check else "no check yet"
        self.statusBar().showMessage(f"Updated {snapshot.taken:%H:%M:%S} · {read} · {last}, "
                                     f"every {config.INTERVAL_MINUTES} minutes")

    def show_snapshot(self, snapshot: Snapshot) -> None:
        self.dashboard.show_actions(snapshot.cfg, snapshot.status)
        can_run, why = enabled(snapshot.status, snapshot.cfg)
        self.toolbar_actions["run"].setEnabled(can_run)
        self.toolbar_actions["run"].setToolTip(f"Run Backup Now: {why}")
        update_toolbar(self, snapshot)
        self.backup_list.show_snapshot(snapshot)
        self.callout.update_setup(snapshot.setup, snapshot.script, bool(snapshot.backups))
        primary = snapshot.backups[0] if snapshot.backups else None
        self.app_settings.view.show_config(primary.cfg if primary else snapshot.cfg,
                                           primary.status if primary else snapshot.status,
                                           snapshot.setup)
        self.settings.show_config(snapshot.cfg, snapshot.status, snapshot.setup)
        self.history.set_rows(snapshot.history, snapshot.status)
        self.logs.set_rows(snapshot.history, snapshot.status.schedule.kind)
        if self.tabs.currentWidget() is self.logs:
            self.logs.tick()

    def open_log(self, path: Path) -> None:
        self.show_tab(self.logs)
        self.logs.show_run(path)

    def wait(self) -> None:
        while True:
            for busy in (self.checks, self.settings, self.logs, self.doing, self.setup.finisher,
                         *self.backup_list.workers, *self.dashboard.workers,
                         *self.app_settings.workers):
                busy.wait()
            if not self.checks.busy and not self.doing.busy:
                break

    def act(self, title: str, work: Callable[[], object]) -> None:
        # A command (open, launchctl) in the background; a problem in a dialog.
        def done(task: Task) -> None:
            if task.error is not None:
                message(self, title, task.error).exec()
        self.doing.start(work, done)

    def reveal(self, path: Path) -> None:
        self.act("Can't show it in Finder", lambda: controls.reveal(path, self.run_action.runner))

    def open_folder(self, key: str) -> None:
        if self.snapshot is not None:
            folder = (Path(self.snapshot.status.destination) if key == "destination"
                      else getattr(self.snapshot.cfg, key))
            self.act("Can't open the folder",
                     lambda: controls.open_folder(folder, self.run_action.runner))

    def run_backup(self) -> None:
        if self.snapshot is not None:
            self.run_action.start(self.snapshot.cfg)

    def closeEvent(self, event) -> None:
        self.timer.stop()
        for background in (self.checks, self.doing, self.logs.reader):
            background.stop(QUIT_WAIT)
        for part in (self.settings, self.backup_list, self.app_settings, self.dashboard):
            part.stop()
        super().closeEvent(event)
