# The History tab: one row per run, newest first, from pbm.history (each log
# parsed once and cached, the running one from the live state). A run that
# never finished and isn't running is Interrupted. Double-click a run to read
# its log.

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QWidget

from pbm.gui import theme
from pbm.gui.widgets import Callout, heading, muted, page_layout, sized_once, table
from pbm.history import PENDING, RUNNING, Row
from pbm.status import BackupStatus, clock, count_title, old_files_key
from pbm.text import duration, result_title

COLUMNS = ["Started", "Duration", "Result", "Processed", "Exported", "Updated", "Metadata",
           "Skipped", "Missing", "Errors"]
COUNTS = {"Exported": "exported", "Updated": "updated", "Skipped": "skipped", "Missing": "missing"}
PATH_ROLE = Qt.ItemDataRole.UserRole


def result_text(row: Row) -> str:
    if row.source_unavailable:
        return 'Source not available'
    return {PENDING: "Reading…"}.get(row.result, result_title(row.result, row.count("missing")))


def processed_text(row: Row) -> str:
    processed = row.count("processed")
    if processed is not None:
        return f"{processed:,}"
    if row.n is not None and row.total:
        return f"{row.n:,} of {row.total:,}" if row.result == RUNNING else \
            f"reached {row.n:,} of {row.total:,}"
    return "–"


def errors_text(row: Row) -> str:
    # The summary's error count; else the error lines seen.
    counted = row.count("error")
    if counted is not None:
        return f"{counted:,}"
    if row.result in (RUNNING, PENDING):
        return "–"
    return f"{row.error_lines:,}" if row.error_lines else "0"


class HistoryTab(QWidget):
    def __init__(self, open_log: Callable[[Path], None]):
        super().__init__()
        self.open_log = open_log
        self.rows: tuple[Row, ...] = ()
        self.folder = False
        self.columns = list(COLUMNS)
        layout = page_layout(self)
        layout.addWidget(heading("History"))
        layout.addWidget(muted("One row per backup log. A run skipped because that day's backup "
                               "had already succeeded writes no log, so it isn't listed. "
                               "Double-click a run to read its log."))
        self.table: QTableWidget = table(COLUMNS, stretch=2)
        self.table.cellDoubleClicked.connect(self.double_clicked)
        self.table.itemSelectionChanged.connect(self.show_selected)
        layout.addWidget(self.table, 1)
        self.empty = muted("No backup has written a log yet.")
        layout.addWidget(self.empty)
        self.run_settings = muted("")
        layout.addWidget(self.run_settings)
        self.removed_note = muted('')
        layout.addWidget(self.removed_note)
        self.comparison = Callout("", "warning")
        layout.addWidget(self.comparison)
        self.comparison.hide()

    def set_rows(self, rows: tuple[Row, ...], kind: str | BackupStatus = 'photos') -> None:
        removed_note = ''
        if isinstance(kind, BackupStatus):
            removed_note, kind = kind.removed_note(), kind.schedule.kind
        folder = kind == 'folder' or any(row.folder for row in rows)
        changed_kind = folder != self.folder
        self.folder = folder
        self.removed_note.setVisible(bool(removed_note))
        self.removed_note.setText(removed_note)
        columns = list(COLUMNS)
        if folder:
            columns.remove('Metadata')
            columns[3], columns[4], columns[7] = 'Files', 'Copied', 'Old files'
        if changed_kind:
            self.table.setColumnCount(len(columns))
            self.table.setHorizontalHeaderLabels(columns)
        self.columns = columns
        if rows == self.rows and not changed_kind:
            return
        item = self.table.item(self.table.currentRow(), 0)
        chosen = item.data(PATH_ROLE) if item is not None else None
        old, self.rows = self.rows, rows
        self.empty.setVisible(not rows)
        # Usually only the running row changes; refilling all 130+ rows every
        # refresh held the UI thread for seconds while a run was going.
        same_runs = not changed_kind and len(old) == len(rows) and all(
            a.path == b.path for a, b in zip(old, rows))
        changed = [i for i, (a, b) in enumerate(zip(old, rows)) if a != b] if same_runs \
            else range(len(rows))
        with QSignalBlocker(self.table), sized_once(self.table):
            self.table.setRowCount(len(rows))
            for i in changed:
                self.fill(i, rows[i])
            if rows:
                selected = next((i for i, row in enumerate(rows) if str(row.path) == chosen), 0)
                self.table.selectRow(selected)
        self.show_selected()

    def fill(self, i: int, row: Row) -> None:
        c = theme.colours()
        seconds = row.seconds
        cells = [clock(row.started), duration(seconds) if seconds is not None else
                 ("running" if row.result == RUNNING else "–"),
                 result_text(row), processed_text(row)]
        old_files = old_files_key(row.options)
        keys = ('copied', 'updated', 'skipped', old_files) if self.folder else COUNTS.values()
        cells += [f"{row.count(key):,}" if row.count(key) is not None else "–" for key in keys]
        cells.append(errors_text(row))
        if not self.folder:
            cells.insert(6, f'{row.metadata:,}' if row.metadata is not None else '–')
        missing_column = self.columns.index('Old files' if self.folder else 'Missing')
        old_files_note = ''
        if self.folder:
            if row.count(old_files) is not None:
                cells[missing_column] += f' {count_title(old_files, row.options, lowercase=True)}'
            old_files_note = (count_title(old_files, row.options) if old_files == 'moved' else
                              'Deleted. The Updated column counts overwritten files.')
        if row.previous_missing is not None:
            cells[missing_column] += f" (was {row.previous_missing:,})"
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setData(PATH_ROLE, str(row.path))
            item.setToolTip("\n".join(part for part in (
                old_files_note if column == missing_column else None,
                row.name, row.last_error, row.retry_text, row.missing_warning, row.note,
                "Started by Run Backup Now" if row.requested_text is not None else None,
                "Settings:\n" + "\n".join(row.options.summary()) if row.options else None) if part))
            if column >= 3:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if column == 2:
                text_colour, _ = theme.badge_colours(theme.status_hue(row.result))
                item.setForeground(text_colour)
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            failure = self.columns[column] == "Errors" or (not self.folder and
                self.columns[column] == "Missing" and (
                row.options is None or row.options.missing_is_failure))
            if failure and text not in ("0", "–"):
                item.setForeground(QColor(c.red))
            if row.missing_warning and (column == missing_column or (
                    column == 2 and row.result == "completed")):
                item.setForeground(QColor(c.orange))
            self.table.setItem(i, column, item)

    def show_selected(self) -> None:
        selected = self.table.currentRow()
        if not 0 <= selected < len(self.rows):
            self.run_settings.setText("")
            self.comparison.hide()
            return
        row = self.rows[selected]
        options = ("\n" + "\n".join(row.options.summary()) if row.options
                   else " not recorded in this log")
        self.run_settings.setText(f"{row.name}\nSettings:{options}"
                                  + (f'\n{row.note}' if row.note else '')
                                  + (f"\n{row.retry_text}" if row.retry_text else "")
                                  + ("\nStarted by Run Backup Now"
                                     if row.requested_text is not None else ""))
        self.comparison.text.setText(row.missing_warning or "")
        self.comparison.setVisible(row.missing_warning is not None)

    def double_clicked(self, row: int, _column: int) -> None:
        item = self.table.item(row, 0)
        if item is not None:
            self.open_log(Path(item.data(PATH_ROLE)))

    def restyle(self) -> None:
        # Callout's icon and text carry colours set when it was built.
        old = self.comparison
        self.comparison = Callout("", "warning")
        self.comparison.hide()
        layout = self.layout()
        assert layout is not None
        layout.replaceWidget(old, self.comparison)
        old.hide()
        old.deleteLater()
        rows, self.rows = self.rows, ()
        self.set_rows(rows, 'folder' if self.folder else 'photos')
