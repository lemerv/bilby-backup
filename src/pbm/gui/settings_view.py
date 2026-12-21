"""The selected backup's settings, one editor per backup; each change saves at once."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

from pbm.config import Config
from pbm.gui.app_settings import value_cell
from pbm.gui.backup_options import BackupOptions
from pbm.gui.backup_switch import BackupSwitch
from pbm.gui.widgets import Inset, heading, key_cell, muted, page_layout, section
from pbm.service import Setup
from pbm.status import BackupStatus


class SettingsTab(QScrollArea):
    def __init__(self, offer: Callable = lambda kind: None,
                 uninstall: Callable = lambda: None, refresh: Callable = lambda: None):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.options = BackupOptions()
        self.options.save_failed.connect(self.show_save_error)
        self.refresh = refresh
        self.switch = BackupSwitch(refresh)
        self.editors = {'main': self.options}
        self.cfg: Config | None = None
        self.folder = False
        self.keep_removed = True
        self.build()

    def build(self) -> None:
        self.options.setParent(None)
        self.switch.setParent(None)
        page = QWidget()
        column = page_layout(page)
        column.addWidget(heading('Backup settings'))
        column.addWidget(self.switch)
        column.addWidget(self.options)
        column.addWidget(section('Copy layout' if self.folder else 'Export layout'))
        if self.folder:
            retention = ('Old versions stay in a sibling Removed folder until you delete them.'
                         if self.keep_removed else
                         'Deleted files are permanently removed from the copy. Edits overwrite it.')
            layout_text = 'The destination holds a copy named after the source. ' + retention
        else:
            layout_text = ('The filename template, date layout and export database stay '
                           'fixed so the backup can carry on with its existing export.')
        column.addWidget(muted(layout_text))
        self.paths = Inset()
        column.addWidget(self.paths)
        column.addStretch()
        self.setWidget(page)
        if self.cfg is not None:
            values = [
                ('Filename template', self.cfg.filename_template or 'unknown'),
                ('Export by date', 'Yes' if self.cfg.export_by_date else 'unknown'),
                ('Hidden photos', 'Always excluded' if self.cfg.not_hidden else 'unknown'),
                ('Export database', str(self.cfg.export_db) + '\n(named only; never opened)'),
                ('Logs folder', str(self.cfg.logs)),
                ('Success marker', str(self.cfg.marker)),
            ]
            if self.folder:
                values = [('Logs folder', str(self.cfg.logs)),
                          ('Success marker', str(self.cfg.marker))]
                if self.keep_removed:
                    values.append(('Archive folders', 'Removed/YYYY-MM-DD HH-MM'))
            for title, value in values:
                self.paths.add_row(key_cell(title), value_cell(value, self.cfg.sources.get(
                    'logs' if title == 'Logs folder' else '', 'the backup configuration')),
                                   stretch=1)

    def show_save_error(self) -> None:
        # Scrolled to once laid out, so a change made far down still shows its failure.
        QTimer.singleShot(0, self.scroll_to_save_error)

    def scroll_to_save_error(self) -> None:
        if not self.options.save_error.isHidden():
            self.ensureWidgetVisible(self.options.save_error)

    def show_config(self, cfg: Config, status: BackupStatus, setup: Setup | None = None) -> None:
        if self.cfg is None or cfg.backup_id != self.cfg.backup_id:
            self.options.setParent(None)
            if cfg.backup_id not in self.editors:
                self.editors[cfg.backup_id] = BackupOptions()
                self.editors[cfg.backup_id].retention_saved.connect(self.refresh)
                self.editors[cfg.backup_id].save_failed.connect(self.show_save_error)
            self.options = self.editors[cfg.backup_id]
        folder = status.schedule.kind == 'folder'
        keep_removed = status.schedule.keep_removed
        changed = self.cfg != cfg or folder != self.folder or keep_removed != self.keep_removed
        self.folder = folder
        self.keep_removed = keep_removed
        self.cfg = cfg
        self.options.show_config(cfg)
        self.switch.show_status(cfg, status)
        if changed:
            self.build()

    def restyle(self) -> None:
        self.build()

    def wait(self) -> None:
        self.switch.worker.wait()
        for editor in self.editors.values():
            editor.worker.wait()

    def stop(self) -> None:
        self.switch.stop()
        for editor in self.editors.values():
            editor.stop()
