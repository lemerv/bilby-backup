"""Editable options, schedule and export folder, saved as each change is made; all file
access is handed to Background."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from pbm import service, settings
from pbm.config import Config
from pbm.gui.album_picker import AlbumPicker
from pbm.gui.destination_action import DestinationAction, choose_with_dialog
from pbm.gui.selection_options import SelectionOptions
from pbm.gui.source_action import SourceAction
from pbm.gui.tasks import QUIT_WAIT, Background, Task
from pbm.gui.widgets import Callout, Inset, Switch, key_cell, muted, named, section
from pbm.text import folder_retention_text


class BackupOptions(QWidget):
    retention_saved = Signal()
    save_failed = Signal()

    def __init__(self, choose: Callable[[QWidget, str], Optional[str]] = choose_with_dialog,
                 runner: Optional[Callable] = None,
                 pick_albums: Optional[Callable[[QWidget, Config, tuple[str, ...]],
                                                Optional[tuple[str, ...]]]] = None) -> None:
        super().__init__()
        self.worker = Background(self)
        self.cfg: Config | None = None
        self.document: settings.Document | None = None
        self.saving = False
        self.saving_edits = 0
        self.dirty = False      # what's on screen differs from the file's last known options
        self.edits = 0          # edits so far; one made during a save is saved after it
        self.loading = False
        self.asked: QMessageBox | None = None
        self.destination: Optional[str] = None   # the chosen folder; None: the script's own
        self.source = ''
        self.source_action = SourceAction(self, self.worker, self.source_chosen,
                                          runner=runner or service.run)
        self.folder_action = DestinationAction(self, self.worker, self.destination_chosen,
                                               choose, runner)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        # A failed save, at the top where it's seen (the footer may be
        # scrolled out of view), until a save succeeds.
        self.save_error = Callout('', 'danger')
        self.retry_button = QPushButton("Try Again")
        self.retry_button.hide()
        self.retry_button.clicked.connect(self.save)
        self.save_error.row.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignTop)
        self.save_error.hide()
        layout.addWidget(self.save_error)
        # Grouped rows, as in the rest of Settings: what's included and the
        # metadata (Phase 9), the run's result, then when and where.
        self.pick_albums = pick_albums or pick_with_dialog
        self.selection = SelectionOptions(self.choose_albums)
        self.selection.edited.connect(self.edited)
        self.skip_shared = self.selection.skip_shared
        layout.addWidget(self.selection)
        self.results_title = section('Results')
        layout.addWidget(self.results_title)
        self.missing_failure = QCheckBox("Missing items count as a failure")
        self.missing_failure.setChecked(True)
        options = self.results_options = Inset(form=True)
        options.add_row(self.missing_failure, stretch=0)
        self.missing_failure.toggled.connect(self.edited)
        self.missing_failure.setEnabled(False)
        layout.addWidget(options)
        cleanup_title = 'Clean up removed photos'
        self.cleanup = Switch(cleanup_title)
        self.cleanup.setEnabled(False)
        self.cleanup.clicked.connect(self.edited)
        self.cleanup_note = muted('')
        self.cleanup_note.setTextFormat(Qt.TextFormat.PlainText)
        cleanup_text = QWidget()
        cleanup_column = QVBoxLayout(cleanup_text)
        cleanup_column.setContentsMargins(0, 0, 0, 0)
        cleanup_column.setSpacing(2)
        cleanup_column.addWidget(key_cell(cleanup_title, top=False))
        cleanup_column.addWidget(self.cleanup_note)
        self.cleanup_group = Inset(form=True)
        self.cleanup_group.add_row(cleanup_text, self.cleanup, stretch=0)
        layout.addWidget(self.cleanup_group)
        self.source_group = Inset(form=True)
        self.source_label = muted('')
        self.source_label.setWordWrap(True)
        self.change_source = QPushButton('Change…')
        self.change_source.clicked.connect(self.change_source_folder)
        self.source_group.add_row(key_cell('Source'), self.source_label,
                                  self.change_source, stretch=1)
        self.source_group.hide()
        layout.addWidget(self.source_group)
        keep_title = 'Keep deleted and replaced files'
        self.keep_removed = Switch(keep_title)
        self.keep_removed.setChecked(True)
        self.keep_removed.setEnabled(False)
        self.keep_removed.clicked.connect(self.change_keep_removed)
        self.keep_group = Inset(form=True)
        keep_label = key_cell(keep_title, top=False)
        keep_label.setWordWrap(True)
        self.keep_group.add_row(keep_label,
                                muted('Save old versions in Removed.'), self.keep_removed,
                                stretch=1)
        self.keep_group.hide()
        layout.addWidget(self.keep_group)

        # Phase 7: when, and where to.
        layout.addWidget(section("When and where"))
        self.frequency = QComboBox()
        self.frequency.addItems(["Daily", "Weekly"])
        self.weekday = QComboBox()
        self.weekday.addItems(list(settings.DAY_NAMES))
        self.start_hour = QComboBox()
        self.start_hour.addItems([f"{hour:02d}:00" for hour in range(24)])
        when = QWidget()
        row = QHBoxLayout(when)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.frequency)
        self.on_label = QLabel("on")
        row.addWidget(self.on_label)
        row.addWidget(self.weekday)
        row.addWidget(QLabel("from"))
        row.addWidget(self.start_hour)
        row.addStretch()
        # The folder by name ("iCloud Drive › …"), its full path small beneath.
        where = QWidget()
        column = QVBoxLayout(where)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        self.folder = QLabel("")
        self.folder.setWordWrap(True)
        self.folder_path = named(QLabel(""), "small")
        self.folder_path.setWordWrap(True)
        self.folder_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.folder)
        column.addWidget(self.folder_path)
        self.change_folder = QPushButton("Change…")
        self.change_folder.clicked.connect(self.change_destination)
        rows = Inset(form=True)
        rows.add_row(key_cell("Back up", top=False), when, stretch=1)
        self.destination_title = key_cell('Export folder', top=False)
        rows.add_row(self.destination_title, where, self.change_folder, stretch=1)
        layout.addWidget(rows)
        self.schedule_note = muted("")
        layout.addWidget(self.schedule_note)
        for combo in (self.frequency, self.weekday, self.start_hour):
            combo.currentIndexChanged.connect(self.edited)
            combo.setEnabled(False)
        self.change_folder.setEnabled(False)

        # Footer: what applies when, the file, the last save's outcome. Each
        # change saves at once; Try Again (in save_error) only after a save failed.
        notes = QVBoxLayout()
        notes.setSpacing(2)
        self.applicability = muted("Checking the installed script's support for backup options…")
        self.path = muted("")
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.feedback = muted("Reading backup options…")
        for label in (self.applicability, self.path, self.feedback):
            notes.addWidget(label)
        layout.addLayout(notes)
        self.show_folder()

    # --- what's on screen -----------------------------------------------------------

    def chosen(self) -> settings.Options:
        base = self.document.options if self.document is not None else settings.Options()
        if base.kind == 'folder':
            return replace(base, source=self.source, destination=self.destination,
                           keep_removed=(self.keep_removed.isChecked()
                                         if self.supports_keep_removed() else base.keep_removed),
                           frequency=settings.FREQUENCIES[self.frequency.currentIndex()],
                           weekday=settings.WEEKDAYS[self.weekday.currentIndex()],
                           start_hour=self.start_hour.currentIndex())
        return replace(self.selection.apply(base),
            cleanup=self.cleanup.isChecked() if self.supports_cleanup() else base.cleanup,
            missing_is_failure=self.missing_failure.isChecked(),
            frequency=settings.FREQUENCIES[self.frequency.currentIndex()],
            weekday=settings.WEEKDAYS[self.weekday.currentIndex()],
            start_hour=self.start_hour.currentIndex(),
            destination=self.destination)

    def show_options(self, options: settings.Options) -> None:
        self.loading = True
        self.selection.show_options(options)
        self.missing_failure.setChecked(options.missing_is_failure)
        self.cleanup.setChecked(options.cleanup)
        self.keep_removed.setChecked(options.keep_removed)
        self.frequency.setCurrentIndex(settings.FREQUENCIES.index(options.frequency))
        self.weekday.setCurrentIndex(settings.WEEKDAYS.index(options.weekday))
        self.start_hour.setCurrentIndex(options.start_hour)
        self.destination = options.destination
        self.source = options.source
        folder = options.kind == 'folder'
        self.destination_title.setText('Destination' if folder else 'Export folder')
        for widget in (self.selection, self.results_title, self.results_options):
            widget.setVisible(not folder)
        self.source_group.setVisible(folder)
        self.source_label.setText(settings.folder_text(options.source))
        self.loading = False
        self.show_folder()

    def show_folder(self) -> None:
        self.keep_group.setVisible(self.supports_keep_removed())
        self.cleanup_group.setVisible(self.supports_cleanup())
        if self.cfg is not None and self.cfg.reads_settings and self.document is not None:
            options = settings.effective(self.cfg, self.chosen())
            if options.kind == 'folder':
                self.applicability.setText('Changes apply next run. Hidden files are included. '
                                           + folder_retention_text(options.keep_removed))
        weekly = self.frequency.currentIndex() == settings.FREQUENCIES.index("weekly")
        self.on_label.setVisible(weekly)
        self.weekday.setVisible(weekly)
        path = self.destination if self.destination is not None else (
            str(self.cfg.destination) if self.cfg else "")
        name = settings.folder_text(path)
        self.cleanup_note.setText('After a clean run, review and move files no longer in this '
                                  f'backup to “{Path(path).name} Removed”.')
        self.folder.setText(name)
        # The full path only when the name shortened it; then whose folder it is.
        beneath = [path] if name != path else []
        if self.destination is None:
            beneath.append("the script's built-in folder")
        self.folder_path.setText(" · ".join(beneath))
        self.folder_path.setVisible(bool(beneath))
        retries = self.cfg.failed_retries if self.cfg is not None else None
        if retries is None:     # an older installed script retries at every check
            failed = "a failed run retries every check until it succeeds."
        else:
            failed = (f"a failed run is tried again at the next checks, up to {retries} more "
                      "times a period, then waits for the next period. Run Backup Now "
                      "always runs it.")
        self.schedule_note.setText(
            "The backup checks every 15 minutes. From the start hour it backs up once per "
            f"period; if the Mac is asleep or off then, the next check catches up, and {failed}")

    def show_config(self, cfg: Config) -> None:
        support_changed = self.cfg is not None and (
            (cfg.reads_settings, cfg.reads_schedule, cfg.folder_backups, cfg.keeps_removed_setting,
             cfg.cleanup_proposals)
            != (self.cfg.reads_settings, self.cfg.reads_schedule, self.cfg.folder_backups,
                self.cfg.keeps_removed_setting, self.cfg.cleanup_proposals))
        self.cfg = cfg
        self.path.setText(f"Saved in {cfg.settings}")
        if not cfg.reads_settings:
            text = ("The installed script doesn't use these options yet, or its support "
                    "couldn't be verified. Install the updated backup script before saving "
                    "options.")
        elif not cfg.reads_schedule:
            text = ("Changes apply from the next run. Export errors always fail a run. The "
                    "installed script doesn't read the schedule or export folder yet: install "
                    "the updated backup script (pbm install-app) to change them.")
        else:
            text = "Changes apply from the next run. Export errors always fail a run."
        self.applicability.setText(text)
        if support_changed:
            self.feedback.setText("Unsaved changes." if self.dirty else
                                  (self.document.error or "\n".join(self.document.problems)
                                   if self.document else "Reading backup options…"))
        self.show_folder()
        self.enable(self.document is not None and self.document.error is None)
        if not self.dirty and not self.worker.busy:
            self.worker.start(lambda: settings.read(cfg), self.loaded)

    def loaded(self, task: Task) -> None:
        if task.error:
            self.feedback.setText(task.error)
            return
        # Refreshes that were started before an edit must not erase it.
        if self.dirty:
            return
        previous = self.document
        self.document = task.result
        doc = self.document
        if doc is None:
            return
        self.show_options(doc.options)
        if doc != previous:
            self.feedback.setText(doc.error or "\n".join(doc.problems))
        self.enable(doc.error is None)

    def editable(self) -> bool:
        # The file was read, and the installed script reads what would be saved.
        doc = self.document
        if doc is None or doc.error is not None or self.cfg is None or not self.cfg.reads_settings:
            return False
        return doc.options.kind != 'folder' or self.cfg.folder_backups

    def supports_keep_removed(self) -> bool:
        return (self.cfg is not None and self.cfg.backup_id != 'main'
                and self.cfg.folder_backups and self.cfg.keeps_removed_setting
                and self.document is not None and self.document.options.kind == 'folder')

    def supports_cleanup(self) -> bool:
        return (self.cfg is not None and self.cfg.cleanup_proposals
                and self.document is not None and self.document.options.kind == 'photos')

    def enable(self, enabled: bool) -> None:
        # Controls stay usable while a save runs: a further edit is saved after it.
        enabled = enabled and self.editable()
        self.selection.set_enabled(enabled, self.cfg is not None and self.cfg.reads_selection)
        self.missing_failure.setEnabled(enabled)
        self.cleanup.setEnabled(enabled and self.supports_cleanup())
        later = enabled and self.cfg is not None and self.cfg.reads_schedule
        for widget in (self.frequency, self.weekday, self.start_hour, self.change_folder):
            widget.setEnabled(later)
        self.change_source.setEnabled(later)
        self.keep_removed.setEnabled(enabled and self.supports_keep_removed())

    # --- edits ----------------------------------------------------------------------

    def edited(self) -> None:
        self.show_folder()
        if self.loading:
            return
        self.edits += 1
        self.dirty = self.document is None or self.chosen() != self.document.options
        if self.dirty and self.editable():
            self.save()
            return
        self.feedback.setText("Unsaved changes." if self.dirty
                              else "\n".join(self.document.problems if self.document else ()))

    def change_destination(self) -> None:
        if self.cfg is None or not self.cfg.reads_schedule:
            return
        current = self.destination if self.destination is not None else str(self.cfg.destination)
        chosen = settings.effective(self.cfg, self.chosen())
        self.folder_action.folder_options = chosen if chosen.kind == 'folder' else None
        self.folder_action.start(self.cfg, current)

    def change_source_folder(self) -> None:
        if self.cfg is not None and self.cfg.folder_backups:
            options = settings.effective(self.cfg, self.chosen())
            self.source_action.start(self.cfg, self.source, self.destination, options.keep_removed)

    def change_keep_removed(self, keep: bool) -> None:
        if not keep:
            # The nested dialog event loop can finish a pending save or refresh.
            # Keep the confirmed value on the form until the user accepts.
            self.keep_removed.setChecked(True)
            box = QMessageBox(QMessageBox.Icon.Warning, 'Stop keeping old versions?',
                              'From the next run, deleted files are permanently deleted from '
                              'the backup and edited files are overwritten.',
                              QMessageBox.StandardButton.Cancel, self)
            box.setInformativeText(
                'A mistaken deletion or ransomware in the source would be copied into the '
                'backup with nothing to recover from that run. Existing Removed folders stay '
                'as they are. The removal stop still pauses a run that would delete more '
                'than 10% of the files, but it doesn’t catch files that are overwritten.')
            confirm = named(QPushButton('Stop Keeping Old Versions'), 'dangerButton')
            box.addButton(confirm, QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            self.asked = box
            box.exec()
            self.asked = None
            if box.clickedButton() is not confirm or not self.supports_keep_removed():
                return
            self.keep_removed.setChecked(False)
        self.edited()

    def source_chosen(self, found) -> None:
        self.source = found.path
        self.source_label.setText(settings.folder_text(found.path))
        self.edited()

    def choose_albums(self) -> None:
        if self.cfg is None or not self.cfg.reads_selection:
            return
        chosen = self.pick_albums(self, self.cfg, self.selection.albums)
        if chosen is not None:
            self.selection.set_albums(chosen)

    def destination_chosen(self, path: str) -> None:
        # The script's own folder chosen again: no setting at all.
        use_default = self.cfg is not None and self.cfg.backup_id == "main" and (
            path == str(self.cfg.destination))
        self.destination = None if use_default else path
        self.edited()

    def save(self) -> None:
        # Called for each edit and by Try Again. While a save runs, the edit
        # waits for it (saved() saves again), so saves never overlap.
        cfg = self.cfg
        if cfg is None or self.saving or not self.dirty or not self.editable():
            return
        options = self.chosen()
        self.saving = True
        self.saving_edits = self.edits
        self.retry_button.hide()
        self.feedback.setText("Saving…")
        runner = self.folder_action.runner or service.run
        self.worker.start(lambda: service.save_backup_options(cfg, options, runner), self.saved)

    def saved(self, task: Task) -> None:
        self.saving = False
        if task.error:
            # The choices stay on screen, unsaved; Try Again or another edit saves them.
            self.feedback.setText(task.error)
            self.save_error.text.setText(f"Your last change wasn't saved. {task.error}")
            self.retry_button.show()
            self.save_error.show()
            self.enable(True)
            self.save_failed.emit()
            return
        previous = self.document
        self.document = task.result
        self.feedback.setText("Saved. Changes apply from the next run.")
        self.save_error.hide()
        self.enable(True)
        if self.edits != self.saving_edits and self.document is not None:
            # Edited while saving: save what's on screen now, if it differs.
            self.dirty = self.chosen() != self.document.options
            self.save()
        else:
            self.dirty = False
        if previous is not None and self.document is not None and (
                previous.options.keep_removed != self.document.options.keep_removed):
            self.retention_saved.emit()

    def stop(self) -> None:
        # Finish a save (and one queued after it) before exit; reads can be left running.
        if self.saving:
            self.worker.wait()     # includes a save queued behind an earlier read
        else:
            self.worker.stop(QUIT_WAIT)


def pick_with_dialog(parent: QWidget, cfg: Config,
                     chosen: tuple[str, ...]) -> Optional[tuple[str, ...]]:
    # The albums ticked, or None when cancelled.
    dialog = AlbumPicker(parent, cfg, chosen)
    accepted = dialog.exec() == AlbumPicker.DialogCode.Accepted
    dialog.deleteLater()
    return dialog.chosen if accepted else None
