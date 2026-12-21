"""Choose the albums a backup includes, from Photos' own list (read on Background)."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QLabel, QListWidget,
                               QListWidgetItem, QRadioButton, QStackedWidget, QVBoxLayout,
                               QWidget)

from pbm import albums
from pbm.config import Config
from pbm.gui.tasks import QUIT_WAIT, Background, Task
from pbm.gui.widgets import Spinner, field, muted
from pbm.settings import MAX_ALBUMS
from pbm.text import plural

READING = "Reading the albums in Photos…"
READING_DETAIL = "This can take a minute or two for a large library."
ALL_TEXT = "All photos in the library"
ONLY_TEXT = "Only photos in these albums"
EXPLAIN = ("A photo in any ticked album is included. Albums inside folders show their "
           "folder first.")


class AlbumPicker(QDialog):
    def __init__(self, parent, cfg: Config, chosen: tuple[str, ...],
                 lister: Optional[Callable[[Config], albums.AlbumList]] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Photos to Back Up")
        self.resize(480, 600)
        self.initial = chosen
        self.chosen: tuple[str, ...] = chosen   # the result, once accepted
        self.lister = lister or albums.list_albums
        self.worker = Background(self)
        column = QVBoxLayout(self)
        # The choice itself, explicit: everything (the default), or chosen albums.
        self.everything = QRadioButton(ALL_TEXT)
        self.only = QRadioButton(ONLY_TEXT)
        self.choice = QButtonGroup(self)
        for button in (self.everything, self.only):
            self.choice.addButton(button)
            column.addWidget(button)
        (self.only if chosen else self.everything).setChecked(True)
        self.everything.toggled.connect(self.counted)
        self.explain = muted(EXPLAIN)
        column.addWidget(self.explain)
        self.loaded_list = False
        self.search = field(placeholder="Search albums")
        self.search.textChanged.connect(self.filter)
        column.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemChanged.connect(self.counted)
        # While osxphotos reads the library: a spinner and what it's doing, in the
        # middle where the list will be, so the wait can't be missed.
        waiting = QWidget()
        middle = QVBoxLayout(waiting)
        middle.addStretch()
        self.spinner = Spinner(36)
        middle.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        middle.addSpacing(10)
        reading = QLabel(READING)
        reading.setObjectName("readingAlbums")
        reading.setStyleSheet("font-size: 15px; font-weight: 600;")
        middle.addWidget(reading, 0, Qt.AlignmentFlag.AlignHCenter)
        detail = muted(READING_DETAIL)
        detail.setWordWrap(False)     # one line, centred: wrapping squeezes it narrow
        middle.addWidget(detail, 0, Qt.AlignmentFlag.AlignHCenter)
        middle.addStretch()
        self.pages = QStackedWidget()
        self.pages.addWidget(waiting)
        self.pages.addWidget(self.list)
        column.addWidget(self.pages, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                        QDialogButtonBox.StandardButton.Cancel)
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("OK")
        self.buttons.accepted.connect(self.use)
        self.buttons.rejected.connect(self.reject)
        column.addWidget(self.buttons)
        self.error: Optional[str] = None
        self.counted()
        self.worker.start(lambda: self.lister(cfg), self.loaded)

    def loaded(self, task: Task) -> None:
        found: albums.AlbumList = task.result if not task.error else albums.AlbumList(
            error=task.error)
        names = {album.name for album in found.albums}
        self.list.blockSignals(True)
        # Chosen albums Photos no longer has stay listed first, ticked, so they can be unticked.
        for name in self.initial:
            if name not in names:
                self.add(name, "not found in Photos", True)
        for album in found.albums:
            self.add(album.name, plural(album.count, "item"), album.name in self.initial)
        self.list.blockSignals(False)
        self.pages.setCurrentWidget(self.list)
        self.loaded_list = True
        self.error = found.error
        self.counted()

    def add(self, name: str, detail: str, ticked: bool) -> None:
        item = QListWidgetItem(f"{name}  ·  {detail}")
        item.setData(Qt.ItemDataRole.UserRole, name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
        self.list.addItem(item)

    def ticked(self) -> tuple[str, ...]:
        return tuple(self.list.item(i).data(Qt.ItemDataRole.UserRole)
                     for i in range(self.list.count())
                     if self.list.item(i).checkState() == Qt.CheckState.Checked)

    def counted(self, *_: object) -> None:
        # What OK will save, in words; OK only when that's a valid choice.
        everything = self.everything.isChecked()
        for widget in (self.search, self.list, self.explain):
            widget.setEnabled(not everything and self.loaded_list)
        if everything:
            self.status.setText("\n".join(filter(None, [
                self.error, "Every photo in the library is backed up."])))
            self.ok.setEnabled(True)
            return
        n = len(self.ticked())
        if not self.loaded_list:
            text, ok = "Waiting for the album list…", False
        elif self.error and not self.list.count():
            text, ok = self.error, False
        elif n == 0:
            text, ok = "Tick at least one album.", False
        elif n > MAX_ALBUMS:
            text, ok = f"Choose at most {MAX_ALBUMS} albums.", False
        else:
            text, ok = f"{plural(n, 'album')} ticked", True
        if self.error and self.list.count():
            text = f"{self.error}\n{text}"
        self.status.setText(text)
        self.ok.setEnabled(ok)

    def filter(self, text: str) -> None:
        wanted = text.casefold().strip()
        for i in range(self.list.count()):
            item = self.list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            item.setHidden(bool(wanted) and wanted not in name.casefold())

    def use(self) -> None:
        self.chosen = () if self.everything.isChecked() else self.ticked()
        self.accept()

    def done(self, result: int) -> None:
        self.worker.stop(QUIT_WAIT)
        super().done(result)
