# Settings/About: editable backup options; the backup's job, with the
# Dashboard's setup callout (Set Up, Login Items) and Stop Scheduled Backups (gui/setup_action
# does the work); paths and schedule with sources.

from __future__ import annotations

import platform
from typing import Callable, Optional

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from pbm.config import Config, preferences_path
from pbm.core import APP_NAME, VERSION
from pbm.gui.accent_picker import AccentPicker
from pbm.gui.removed_backups import RemovedBackups
from pbm.gui.setup_action import STOP, setup_callout
from pbm.gui.widgets import (Callout, Inset, button_row, heading, key_cell, muted, named,
                             page_layout, section)
from pbm.service import LOADED_KINDS, Setup
from pbm.status import BackupStatus, interval_text

PATHS = [("Backup script", "script"), ("Job's plist", "plist"), ("Lock file", "lock"),
         ("App", "app")]


def value_cell(text: str, source: str) -> QWidget:
    # The value, selectable and wrapping, with where it came from beneath.
    cell = QWidget()
    column = QVBoxLayout(cell)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(1)
    value = QLabel(text)
    value.setWordWrap(True)
    value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    column.addWidget(value)
    column.addWidget(named(QLabel(f"from {source}"), "small"))
    return cell


class AppSettings(QScrollArea):
    def __init__(self, offer: Callable[[str], None] = lambda kind: None,
                 uninstall: Callable[[], None] = lambda: None):
        # `offer`: the setup callout's button, called with the setup state's kind.
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.cfg: Optional[Config] = None
        self.status: Optional[BackupStatus] = None
        self.setup: Optional[Setup] = None
        self.offer, self.uninstall = offer, uninstall
        self.setup_note: Optional[Callout] = None
        # One picker, moved into each rebuilt page, so a save in progress survives.
        self.accent = AccentPicker(preferences_path())
        # Likewise the removed backups list, so a delete in progress survives.
        self.removed = RemovedBackups()
        self.build()

    def build(self) -> None:
        page = QWidget()
        self.layout_ = page_layout(page)
        self.layout_.addWidget(heading("Settings"))
        self.accent.setParent(None)
        self.layout_.addWidget(section("Appearance"))
        appearance = Inset(form=True)
        appearance.add_row(key_cell("Accent colour", top=False), self.accent, stretch=1)
        self.layout_.addWidget(appearance)
        self.layout_.addSpacing(12)
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        self.layout_.addLayout(self.body)
        self.removed.setParent(None)
        self.layout_.addStretch()
        self.setWidget(page)
        if self.cfg is None:
            self.body.addWidget(muted("Reading…"))

    def show_config(self, cfg: Config, status: BackupStatus,
                    setup: Optional[Setup] = None) -> None:
        if cfg == self.cfg and self.same_schedule(status) and setup == self.setup:
            return
        if cfg != self.cfg:
            self.removed.load(cfg)
        self.cfg, self.status, self.setup = cfg, status, setup
        self.build()
        problems = [p for p in cfg.problems if setup is None or p != setup.text]
        if problems:
            self.body.addWidget(Callout("\n".join(problems), "warning"))
        if setup is not None:
            self.show_job(setup)
        self.body.addWidget(self.removed)

        self.body.addWidget(section("App paths"))
        rows = Inset()
        for title, key in PATHS:
            text = str(getattr(cfg, key))
            if key == "export_db":
                text += "\n(named only: the app never opens it)"
            rows.add_row(key_cell(title), value_cell(text, cfg.sources.get(key, "?")), stretch=1)
        rows.add_row(key_cell("Label"), value_cell(cfg.label, cfg.sources.get("label", "?")),
                     stretch=1)
        self.body.addWidget(rows)

        self.body.addWidget(section("The job"))
        self.body.addWidget(muted("The background job checks all enabled backups "
                                 "on this interval."))
        rows = Inset()
        interval = status.interval
        rows.add_row(key_cell("Checks"), value_cell(
            f"{interval_text(interval.value)}. launchd doesn't say when the next check is; "
            "one that falls while the Mac sleeps or a run is running is missed, not "
            "queued.", interval.source), stretch=1)
        rows.add_row(key_cell("launchd service"), value_cell(cfg.target, "the label and your "
                                                                         "user id"), stretch=1)
        rows.add_row(key_cell("Asks launchd with"), value_cell(cfg.launchctl,
                                                              cfg.sources.get("launchctl", "?")),
                     stretch=1)
        rows.add_row(key_cell("Stalled after"), value_cell(
            f"{cfg.stall_minutes:g} minutes without new log lines",
            cfg.sources.get("stall_minutes", "?")), stretch=1)
        self.body.addWidget(rows)

        self.body.addWidget(section("About"))
        rows = Inset()
        run = status.run.value if status.run else None
        osxphotos = run.version if run and run.version else "unknown"
        for title, text in [
            (APP_NAME, f"version {VERSION}"),
            ("osxphotos", f"{osxphotos}" + (f" (from {run.path.name})" if run and run.version
                                            else "")),
            ("Python", platform.python_version()),
            ("PySide6", pyside_version),
        ]:
            value = QLabel(text)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rows.add_row(key_cell(title), value, stretch=1)
        self.body.addWidget(rows)
        self.body.addWidget(muted(f"{APP_NAME} manages the backup's script and job, and sets the "
                                  "job up or removes it when you ask. Otherwise it saves only "
                                  "the backup settings file, and deletes a removed backup's "
                                  "own records when you ask. It never changes the Photos "
                                  "library or the exported files. Run Backup Now asks "
                                  "launchd to start the job, as its schedule does."))

    def show_job(self, setup: Setup) -> None:
        self.body.addWidget(section("Backup job"))
        self.setup_note = setup_callout(setup, self.offer)
        if self.setup_note is not None:
            self.body.addWidget(self.setup_note)
        else:
            rows = Inset()
            rows.add_row(key_cell("State"), value_cell(setup.text, "launchd and the app"),
                         stretch=1)
            self.body.addWidget(rows)
        self.uninstall_button = named(QPushButton(f"{STOP}…"), "dangerButton")
        self.uninstall_button.setEnabled(setup.kind in LOADED_KINDS)
        self.uninstall_button.setToolTip("No backup runs on a schedule until it's set up "
                                         "again. Photos, exports, export databases, logs and "
                                         "settings stay.")
        self.uninstall_button.clicked.connect(self.uninstall)
        self.body.addLayout(button_row(left=(self.uninstall_button,)))

    def same_schedule(self, status: BackupStatus) -> bool:
        old = self.status
        return old is not None and old.interval.value == status.interval.value and \
            (old.schedule, old.destination) == (status.schedule, status.destination) and \
            (old.run.value.version if old.run else None) == \
            (status.run.value.version if status.run else None)

    def restyle(self) -> None:
        cfg, status, setup = self.cfg, self.status, self.setup
        self.cfg = None
        if cfg is not None and status is not None:
            self.show_config(cfg, status, setup)
        else:
            self.build()
