"""Sidebar selection and explicit backup management; IO stays on Background."""
from __future__ import annotations

from datetime import datetime
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QListWidget, QListWidgetItem,
                               QMenu, QPushButton, QSplitter, QVBoxLayout,
                               QWidget)

from pbm import place_icons, service
from pbm.gui.backup_dialog import BackupDialog
from pbm.gui.backup_row import DESTINATION_ICON, ROW, SOURCE_ICON, Row, RowDelegate
from pbm.gui.refresh import BackupSnapshot
from pbm.gui.removed_backups import confirm_delete
from pbm.gui.tasks import Background
from pbm.gui.widgets import message
from pbm.status import success_text


WIDTH = 300                   # the sidebar's width when the window opens
MIN_WIDTH, MAX_WIDTH = 220, 480   # dragging its edge stays within these


class BackupList(QWidget):
    selected = Signal(str)

    def __init__(self, refresh: Callable, runner=None):
        super().__init__()
        self.setObjectName("backupSidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.refresh = refresh
        self.runner = runner
        self.items: dict[str, BackupSnapshot] = {}
        self.worker = Background(self)
        self.icon_worker = Background(self)   # Finder icons, each place read once
        self.icons: dict[place_icons.Place, QIcon] = {}
        self.places: dict[str, tuple[place_icons.Place, place_icons.Place]] = {}
        self.cfg = None
        self.selected_id = 'main'
        self.asked = None
        self.dialog = None
        self.setMinimumWidth(MIN_WIDTH)
        self.setMaximumWidth(MAX_WIDTH)
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        self.list = QListWidget()
        self.list.setObjectName("backupList")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setItemDelegate(RowDelegate(self.list))
        self.list.currentItemChanged.connect(self.changed)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.menu)
        column.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.add = QPushButton('+')
        self.add.setAccessibleName('Add Backup')
        self.add.clicked.connect(lambda: self.create())
        self.add.setEnabled(False)
        self.more = QPushButton('…')
        self.more.setAccessibleName('Backup actions')
        self.more.clicked.connect(lambda: self.menu())
        row.addWidget(self.add)
        row.addStretch()
        row.addWidget(self.more)
        column.addLayout(row)

    def beside(self, content: QWidget) -> QSplitter:
        # The sidebar and the window's content, with a draggable edge between.
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setObjectName('sidebarSplit')
        split.addWidget(self)
        split.addWidget(content)
        split.setCollapsible(0, False)
        split.setCollapsible(1, False)
        split.setStretchFactor(1, 1)   # a wider window widens the content
        split.setSizes([WIDTH, 10_000])
        return split

    def show_snapshot(self, snapshot):
        self.cfg = snapshot.backups[0].cfg if snapshot.backups else snapshot.cfg
        self.items = {item.backup.id: item for item in snapshot.backups}
        self.add.setEnabled(not self.worker.busy)
        self.add.setToolTip('Add Backup…')
        self.more.setEnabled(not self.worker.busy)
        identifiers = list(self.items)
        shown = [self.list.item(i).data(Qt.ItemDataRole.UserRole)
                 for i in range(self.list.count())]
        self.list.blockSignals(True)
        if identifiers != shown:
            self.list.clear()
            for identifier in identifiers:
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, identifier)
                self.list.addItem(item)
        self.places = {}
        for i, item in enumerate(self.items.values()):
            self.show_row(self.list.item(i), item, snapshot.taken)
        self.fetch_icons()
        self.selected_id = snapshot.cfg.backup_id
        if self.selected_id in identifiers:
            self.list.setCurrentRow(identifiers.index(self.selected_id))
        self.list.blockSignals(False)

    def show_row(self, widget: QListWidgetItem, item: BackupSnapshot, now: datetime) -> None:
        status = item.status
        success = success_text(status, now)
        source = place_icons.source(status.schedule)
        destination = place_icons.destination(status.destination)
        self.places[item.backup.id] = (source, destination)
        row = Row(status.backup_name, status.kind.value.title, status.indicator,
                  source.text, destination.text,
                  f'Last success: {success_text(status, now, compact=True)}',
                  status.schedule.frequency.capitalize())
        if widget.data(ROW) != row:
            widget.setData(ROW, row)
            # The text isn't drawn (RowDelegate is); it's what VoiceOver reads.
            widget.setText('\n'.join((row.name, row.status, row.schedule,
                                      f'Source: {row.source}', f'Destination: {row.destination}',
                                      row.last)))
        widget.setToolTip(f'{row.name}\n{row.status}\n{row.schedule}\n{status.detail}\n'
                          f'Source: {source.full}\nDestination: {destination.full}\n'
                          f'Last successful backup: {success}')
        for place, role in ((source, SOURCE_ICON), (destination, DESTINATION_ICON)):
            icon = self.icons.get(place)
            shown = widget.data(role)
            if icon is not None and (shown is None or shown.cacheKey() != icon.cacheKey()):
                widget.setData(role, icon)

    def fetch_icons(self) -> None:
        wanted = {place for pair in self.places.values() for place in pair}
        missing = [place for place in wanted if place not in self.icons]
        if missing and not self.icon_worker.busy:
            self.icon_worker.start(
                lambda: {place: place_icons.icon_png(place) for place in missing},
                self.icons_read)

    def icons_read(self, task) -> None:
        for place, data in (task.result or {}).items():
            pixmap = QPixmap()
            if data:
                pixmap.loadFromData(data, 'PNG')
            self.icons[place] = QIcon(pixmap)   # an empty icon is kept: not asked again
        for i in range(self.list.count()):
            widget = self.list.item(i)
            pair = self.places.get(widget.data(Qt.ItemDataRole.UserRole))
            for place, role in zip(pair or (), (SOURCE_ICON, DESTINATION_ICON)):
                if place in self.icons:
                    widget.setData(role, self.icons[place])

    def changed(self, item, previous):
        if item is not None:
            self.selected_id = item.data(Qt.ItemDataRole.UserRole)
            self.selected.emit(self.selected_id)

    def menu(self, point=None):
        if point is not None:
            clicked = self.list.itemAt(point)
            if clicked is not None:
                self.list.setCurrentItem(clicked)
        current = self.items.get(self.selected_id)
        if current is None or self.cfg is None:
            return
        menu = QMenu(self)
        menu.addAction('Add Backup…', lambda: self.create())
        menu.addAction('Duplicate…', lambda: self.create(current))
        menu.addAction('Rename…', self.rename)
        remove = menu.addAction('Remove…', self.remove)
        remove.setEnabled(current.backup.id != 'main')
        menu.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def create(self, source=None, first=False):
        # The New Backup screen; `first`: the first backup, made switched on.
        # Returns the new backup's options, or None when cancelled.
        if self.cfg is None or self.worker.busy:
            return None
        options = source.status.schedule if source else None
        self.dialog = BackupDialog(self, self.cfg, options, self.runner, first=first)
        self.dialog.exec()
        created, chosen = self.dialog.created, self.dialog.created_options
        self.dialog.deleteLater()
        self.dialog = None
        if created is not None:
            self.selected.emit(created.id)
            self.refresh()
        return chosen

    def rename(self):
        current = self.items.get(self.selected_id)
        if current is None:
            return
        name, ok = QInputDialog.getText(self, 'Rename Backup', 'Name',
                                       text=current.status.backup_name)
        if ok:
            self.edit(name=name)

    def remove(self):
        current = self.items.get(self.selected_id)
        if current is None or current.backup.id == 'main':
            return
        status = current.status
        if not confirm_delete(self, status.backup_name, status.schedule.kind,
                              status.destination, self.remember) or self.worker.busy:
            return
        cfg, backup = current.cfg, current.backup
        self.worker.start(lambda: service.delete_backup(cfg, backup, self.runner or service.run),
                          self.edited)

    def remember(self, box):
        self.asked = box

    def edit(self, **changes):
        current = self.items.get(self.selected_id)
        if current is None or self.worker.busy:
            return
        self.worker.start(lambda: service.update_backup(current.cfg, **changes), self.edited)

    def edited(self, task):
        if task.error:
            message(self, 'Couldn’t change the backup', task.error).exec()
        self.refresh()

    @property
    def workers(self) -> tuple[Background, Background]:
        return self.worker, self.icon_worker

    def stop(self):
        self.worker.wait()  # explicit settings writes finish before quit
        self.icon_worker.wait()
