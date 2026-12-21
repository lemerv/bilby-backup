# The Logs tab: one run's log, followed as it grows.
#
# Long logs stay responsive: the view holds at most MAX_LINES lines (older
# ones drop off the top), a log opens at its last TAIL_BYTES, and every read
# happens on this tab's own tasks.Background. After that only new bytes are
# read (logs.Follower), on each refresh while the tab is showing.
#
# Search and Show filters look through the whole log, in the
# background (logs.matching), then follow new lines that match. The "export
# database … different directory" line, in every run, is a warning, not an
# error (logs.level).
#
# Lines show as written; colours come from a highlighter (errors red,
# warnings orange, search hits marked).

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QTimer
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QSyntaxHighlighter, QTextCharFormat,
                           QTextCursor)
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QWidget)

from pbm import logs
from pbm.gui import theme
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import field, named, page_layout
from pbm.history import Row
from pbm.status import clock
from pbm.text import plural, result_title, size_text

MAX_LINES = 10_000         # lines the view holds
TAIL_BYTES = 1024 * 1024   # where a log opens: its last MiB
MAX_MATCHES = 5_000        # lines a search shows (the last ones)
FOLLOW_BYTES = 4 * 1024 * 1024   # new bytes read per refresh at most (the rest next time)
SEARCH_DELAY = 300         # ms after typing stops


@dataclass(frozen=True)
class Filter:
    text: str = ""
    show: logs.Show = logs.Show.EVERYTHING

    @property
    def active(self) -> bool:
        return bool(self.text) or self.show is not logs.Show.EVERYTHING

    def keep(self, line: str) -> bool:
        return not self.text or self.text.lower() in line.lower()

    def note(self, count: int, total: int) -> str:
        what = {logs.Show.EVERYTHING: 'matching lines', logs.Show.CHANGES: 'changes'}.get(
            self.show, self.show.value.lower())
        if count == 1:
            what = {logs.Show.CHANGES: 'change', logs.Show.NEW: 'new photo',
                    logs.Show.UPDATED: 'updated photo', logs.Show.METADATA: 'metadata update',
                    logs.Show.MISSING: 'missing item',
                    logs.Show.EVERYTHING: 'matching line'}.get(self.show, what)
        if self.text and self.show is not logs.Show.EVERYTHING:
            what += ' matching search'
        if not count:
            return f"No {what} in {plural(total, 'line')}."
        shown = f'; showing the last {MAX_MATCHES:,}' if count > MAX_MATCHES else ''
        return f'{count:,} {what} of {plural(total, "line")}{shown}.'


@dataclass
class Loaded:
    # What a background read returns to the view.
    lines: list[str]
    follower: logs.Follower
    note: str
    replace: bool       # True: the view starts again with these lines


def load(path: Path, chosen: Filter) -> Loaded:
    # Off the UI thread: a log's end, or every line the filter keeps.
    if chosen.active:
        found, count, total, follower = logs.matching(path, chosen.keep, MAX_MATCHES, chosen.show)
        note = chosen.note(count, total)
        return Loaded([line for _, line in found], follower, note, True)
    lines, offset, inode = logs.tail_lines(path, TAIL_BYTES)
    size = offset
    note = (f"The last {size_text(TAIL_BYTES)} of {size_text(size)}; Show in Finder opens "
            "the whole log." if size > TAIL_BYTES else "The whole log.")
    return Loaded(lines, logs.Follower(path, inode or None, offset), note, True)


def follow(follower: logs.Follower, chosen: Filter) -> Loaded:
    # Off the UI thread: lines added since the last read.
    read = follower.read(FOLLOW_BYTES)
    if read.reset:
        # Shrunk or replaced: load it again from the start.
        return load(follower.path, chosen)
    lines = [line for _, line in follower.select(read.lines, chosen.keep, chosen.show)]
    note = chosen.note(follower.matches, follower.classifier.number) if chosen.active else ''
    return Loaded(lines, follower, note, False)


class Highlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self.search = ""
        self.restyle()

    def restyle(self) -> None:
        c = theme.colours()
        self.error, self.warning, self.hit = QTextCharFormat(), QTextCharFormat(), QTextCharFormat()
        self.error.setForeground(QColor(c.red))
        self.warning.setForeground(QColor(c.orange))
        hit = QColor(theme.STATUS_HUES["stalled"])
        hit.setAlphaF(0.45)
        self.hit.setBackground(hit)
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        kind = logs.level(text)
        if kind is logs.Level.ERROR:
            self.setFormat(0, len(text), self.error)
        elif kind is logs.Level.WARNING:
            self.setFormat(0, len(text), self.warning)
        if self.search:
            lower, start = text.lower(), 0
            while (at := lower.find(self.search, start)) >= 0:
                self.setFormat(at, len(self.search), self.hit)
                start = at + len(self.search)


class LogsTab(QWidget):
    def __init__(self, reveal: Callable[[Path], None]):
        super().__init__()
        self.reveal_path = reveal
        self.reader = Background(self)
        self.rows: tuple[Row, ...] = ()
        self.path: Optional[Path] = None
        self.follower: Optional[logs.Follower] = None
        self.filter = Filter()
        self.generation = 0   # one more at each new load: an older read's result is dropped

        layout = page_layout(self)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.runs = QComboBox()
        self.runs.setMinimumWidth(260)
        self.runs.currentIndexChanged.connect(self.run_chosen)
        top.addWidget(self.runs)
        self.search = field(placeholder="Search the log")
        self.search.setClearButtonEnabled(True)
        top.addWidget(self.search, 1)
        top.addWidget(QLabel("Show"))
        self.show_filter = QComboBox()
        for show in logs.Show:
            self.show_filter.addItem(show.value, show)
        top.addWidget(self.show_filter)
        layout.addLayout(top)

        self.view = named(QPlainTextEdit(), "log")
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setMaximumBlockCount(MAX_LINES)
        self.view.setUndoRedoEnabled(False)
        self.view.setFont(QFont("Menlo", 12))
        self.highlighter = Highlighter(self.view.document())
        layout.addWidget(self.view, 1)

        bottom = QHBoxLayout()
        self.note = named(QLabel(""), "small")
        bottom.addWidget(self.note, 1)
        self.auto_scroll = QCheckBox("Auto-scroll")
        self.auto_scroll.setChecked(True)
        bottom.addWidget(self.auto_scroll)
        self.copy_button = QPushButton("Copy")
        self.copy_button.setToolTip("Copy the selected lines, or every line shown")
        self.copy_button.clicked.connect(self.copy)
        bottom.addWidget(self.copy_button)
        self.finder = QPushButton("Show in Finder")
        self.finder.clicked.connect(lambda: self.path and self.reveal_path(self.path))
        bottom.addWidget(self.finder)
        layout.addLayout(bottom)

        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(SEARCH_DELAY)
        self.delay.timeout.connect(self.filter_changed)
        self.search.textChanged.connect(lambda _: self.delay.start())
        self.show_filter.currentIndexChanged.connect(lambda _: self.filter_changed())

    # ------------------------------------------------------------ choosing a run

    def set_rows(self, rows: tuple[Row, ...], kind: str = 'photos') -> None:
        # From each refresh: the runs to choose from, newest first. Keeps the
        # chosen run; the newest if none was chosen.
        self.rows = rows
        choices = ((logs.Show.EVERYTHING, logs.Show.ERRORS) if kind == 'folder'
                   else tuple(logs.Show))
        if self.show_filter.count() != len(choices):
            previous = self.filter.show
            self.show_filter.blockSignals(True)
            self.show_filter.clear()
            for show in choices:
                self.show_filter.addItem(show.value, show)
            self.show_filter.setCurrentIndex(choices.index(previous) if previous in choices else 0)
            self.show_filter.blockSignals(False)
            self.filter_changed()
        chosen = self.path
        self.runs.blockSignals(True)
        self.runs.clear()
        for row in rows:
            title = result_title(row.result, row.count("missing"))
            self.runs.addItem(f"{clock(row.started)} · {title}", str(row.path))
        index = self.runs.findData(str(chosen)) if chosen else -1
        self.runs.setCurrentIndex(index if index >= 0 else 0)
        self.runs.blockSignals(False)
        if self.runs.currentData() != (str(chosen) if chosen else None):
            self.run_chosen()
        self.finder.setEnabled(bool(rows))
        if not rows:
            self.note.setText("No backup has written a log yet.")

    def show_run(self, path: Path) -> None:
        index = self.runs.findData(str(path))
        if index >= 0:
            self.runs.setCurrentIndex(index)

    def run_chosen(self) -> None:
        data = self.runs.currentData()
        self.path = Path(data) if data else None
        self.reload()

    def filter_changed(self) -> None:
        self.filter = Filter(self.search.text().strip(), self.show_filter.currentData())
        self.highlighter.search = self.filter.text.lower()
        self.reload()

    # ------------------------------------------------------------ reading

    def reload(self) -> None:
        self.generation += 1
        self.follower = None
        if self.path is None:
            self.view.clear()
            return
        path, chosen, generation = self.path, self.filter, self.generation
        self.note.setText("Searching the whole log…" if chosen.active else "Reading…")
        self.reader.start(lambda: load(path, chosen), lambda task: self.loaded(task, generation))

    def tick(self) -> None:
        # On each refresh while the tab shows: new lines, if any.
        follower, chosen, generation = self.follower, self.filter, self.generation
        if follower is None or self.reader.busy:
            return
        self.reader.start(lambda: follow(follower, chosen),
                          lambda task: self.loaded(task, generation))

    def loaded(self, task: Task, generation: int) -> None:
        if generation != self.generation:
            return   # another run or filter was chosen meanwhile
        if task.error is not None:
            self.note.setText(f"Couldn't read the log: {task.error.strip().splitlines()[-1]}")
            return
        result: Loaded = task.result
        self.follower = result.follower
        if result.replace:
            self.view.setPlainText("\n".join(result.lines))
            self.note.setText(result.note)
        elif result.lines:
            self.view.appendPlainText("\n".join(result.lines))
        if result.note:
            self.note.setText(result.note)
        if self.auto_scroll.isChecked() and (result.replace or result.lines):
            self.view.moveCursor(QTextCursor.MoveOperation.End)
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum())

    def copy(self) -> None:
        cursor = self.view.textCursor()
        text = cursor.selectedText().replace(" ", "\n") if cursor.hasSelection() \
            else self.view.toPlainText()
        QGuiApplication.clipboard().setText(text)

    def restyle(self) -> None:
        self.highlighter.restyle()

    def wait(self) -> None:
        # For tests and screenshots.
        self.reader.wait()

