# The Dashboard tab: the status as pbm.status decided it, with where it came
# from. It only draws a BackupStatus it's given; the reads happen in the
# background (main_window.refresh).
#
# - A progress bar only while a run is running (Running or Stalled): an
#   ended run's progress is history and never shown as current.
# - The last run's result and its counts from the Processed: summary.
# - The job's state and interval, never a next-run time (launchd doesn't
#   expose one).
# - When the backup isn't set up, or macOS waits for approval, an offer to set
#   it up or to open Login Items (gui/setup_action does the work).
# - A note that exported isn't the same as uploaded to iCloud.

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar,
                               QScrollArea, QVBoxLayout, QWidget)

from pbm.service import Setup
from pbm.gui import theme
from pbm.gui.backup_controls import BackupControls
from pbm.gui.cleanup_review import CleanupAction
from pbm.gui.setup_action import setup_callout
from pbm.gui.tasks import Background
from pbm.gui.widgets import (Callout, ElidedLabel, Inset,  muted, named, page_layout,
                             section, status_badge)
from pbm.config import ICLOUD_DRIVE, Config
from pbm.status import (COUNT_TITLES, BackupStatus, Kind, RunInfo, ago, agent_text, backup_age,
                        clock, count_title, interval_text, minutes, old_files_key, outcome_kind,
                        retrying_text, skipped_text, success_text)
from pbm.text import duration, result_title, size_text

TILES = ("exported", "updated", "skipped", "missing", "error")
UPLOAD_NOTE = ("Exported means written to the iCloud Drive folder on this Mac. iCloud uploads "
               "the files on its own, and this app can't see whether it has.")


def selectable(label: QLabel) -> QLabel:
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class Tile(QFrame):
    # A number over its name ("1,204 / Exported").
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("tile")
        column = QVBoxLayout(self)
        column.setContentsMargins(14, 10, 14, 10)
        column.setSpacing(2)
        self.number = selectable(named(QLabel("–"), "tileNumber"))
        column.addWidget(self.number)
        self.label = named(QLabel(title), 'tileLabel')
        column.addWidget(self.label)

    def set(self, value: Optional[int], danger: bool = False) -> None:
        self.number.setText("–" if value is None else f"{value:,}")
        theme.property_changed(self.number, "tone", "danger" if danger else "normal")


class Dashboard(QScrollArea):
    def __init__(self, offer: Callable[[str], None] = lambda kind: None,
                 show_callout: bool = True, refresh: Callable = lambda: None,
                 runner: Callable | None = None):
        # `offer`: called with the setup state's kind when its button is clicked.
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.status: Optional[BackupStatus] = None
        self.setup: Optional[Setup] = None
        self.offer = offer
        self.show_callout = show_callout
        self.controls = BackupControls(refresh, runner)
        self.cleanup = CleanupAction(refresh, runner)
        self.build()

    def build(self) -> None:
        page = QWidget()
        layout = page_layout(page)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.title = named(ElidedLabel("Photos Backup"), "pageTitle")
        top.addWidget(self.title)
        self.badge_holder = QHBoxLayout()
        top.addLayout(self.badge_holder)
        top.addStretch()
        layout.addLayout(top)
        self.badge: Optional[QLabel] = None          # rebuilt with the page
        self.result_badge: Optional[QLabel] = None
        self.detail = selectable(muted("Reading the backup's status…"))
        layout.addWidget(self.detail)
        self.evidence = named(QLabel(""), "small")
        self.evidence.setWordWrap(True)
        layout.addWidget(self.evidence)
        layout.addWidget(self.controls)
        self.run_settings = selectable(muted(""))
        layout.addWidget(self.run_settings)
        self.setup_note: Optional[Callout] = None    # made for the setup state shown
        self.setup_holder = QVBoxLayout()
        self.setup_holder.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.setup_holder)
        self.stalled = Callout("", "warning")
        layout.addWidget(self.stalled)
        self.notes = Callout("", "warning")
        layout.addWidget(self.notes)
        self.missing_rise = Callout("", "warning")
        layout.addWidget(self.missing_rise)
        self.folder_warning = Callout('', 'warning')
        self.folder_warning.hide()
        layout.addWidget(self.folder_warning)
        layout.addWidget(self.cleanup)

        # Progress: only for the run that's running.
        self.progress_box = named(QFrame(), "inset")
        box = QVBoxLayout(self.progress_box)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        box.addWidget(self.bar)
        line = QHBoxLayout()
        self.count = selectable(named(QLabel(""), "sectionTitle"))
        self.timing = selectable(named(QLabel(""), "secondary"))
        line.addWidget(self.count)
        line.addStretch()
        line.addWidget(self.timing)
        box.addLayout(line)
        current = QHBoxLayout()
        current.addWidget(named(QLabel("Current file"), "factKey"))
        self.current = ElidedLabel("")
        current.addWidget(self.current, 1)
        box.addLayout(current)
        self.progress_note = named(QLabel(""), "small")
        self.progress_note.setWordWrap(True)
        box.addWidget(self.progress_note)
        layout.addWidget(self.progress_box)

        layout.addSpacing(6)
        layout.addWidget(section("Last run"))
        self.last_empty = muted("No run has ended yet.")
        layout.addWidget(self.last_empty)
        self.last_facts = Inset()
        self.last_result = QWidget()
        holder = QHBoxLayout(self.last_result)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addStretch()
        self.result_badge_holder = holder
        self.last_facts.add_fact("Result", self.last_result)
        self.last_when = self.last_facts.fact("Finished")
        self.last_length = self.last_facts.fact("Duration")
        self.last_processed = self.last_facts.fact("Processed")
        self.last_why = self.last_facts.fact("Why")
        self.last_why.setWordWrap(True)
        self.last_settings = self.last_facts.fact("Settings")
        self.last_settings.setWordWrap(True)
        self.last_schedule = self.last_facts.fact("Schedule")
        self.last_schedule.setWordWrap(True)
        self.last_destination = self.last_facts.fact("Destination")
        self.last_destination.setWordWrap(True)
        self.last_retry = self.last_facts.fact("Retried")
        layout.addWidget(self.last_facts)
        self.last_requested = muted("")
        layout.addWidget(self.last_requested)
        tiles = QGridLayout()
        tiles.setSpacing(10)
        self.tiles = {key: Tile(COUNT_TITLES[key]) for key in TILES}
        for i, tile in enumerate(self.tiles.values()):
            tiles.addWidget(tile, 0, i)
        self.tiles_box = QWidget()
        self.tiles_box.setLayout(tiles)
        tiles.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tiles_box)
        self.last_metadata = muted("")
        self.last_metadata.hide()
        layout.addWidget(self.last_metadata)
        self.last_source = named(QLabel(""), "small")
        layout.addWidget(self.last_source)
        self.removed_note = muted('')
        self.removed_note.hide()
        layout.addWidget(self.removed_note)

        layout.addSpacing(6)
        layout.addWidget(section("Schedule"))
        facts = Inset()
        self.plan = facts.fact("Backs up")
        self.period = facts.fact("This period began")
        self.success = facts.fact("Last successful backup")
        self.folder = facts.fact("Export folder")
        self.folder.setWordWrap(True)
        self.agent = facts.fact("Job")
        self.interval = facts.fact("Checks")
        self.last_exit = facts.fact("Last exit code")
        layout.addWidget(facts)
        self.skipped = Callout("", "info")
        layout.addWidget(self.skipped)
        self.waiting = Callout("", "warning")
        layout.addWidget(self.waiting)
        self.schedule_source = named(QLabel(""), "small")
        self.schedule_source.setWordWrap(True)
        layout.addWidget(self.schedule_source)

        layout.addSpacing(6)
        self.upload_note = Callout(UPLOAD_NOTE, "info")
        layout.addWidget(self.upload_note)
        layout.addStretch()
        self.setWidget(page)
        for widget in (self.stalled, self.notes, self.progress_box, self.skipped, self.waiting,
                       self.last_facts,
                       self.tiles_box):
            widget.hide()

    def restyle(self) -> None:
        # Light or dark changed: callouts and badges carry colours of their own.
        self.controls.setParent(None)
        self.cleanup.setParent(None)
        setup, self.setup = self.setup, None
        self.build()
        if self.status is not None:
            self.show_status(self.status, setup=setup)
            if self.cleanup.cfg is not None:
                self.cleanup.show_status(self.cleanup.cfg, self.status)
        elif setup is not None:
            self.show_setup(setup)

    def show_actions(self, cfg: Config, status: BackupStatus) -> None:
        self.controls.show_status(cfg, status)
        self.cleanup.show_status(cfg, status)

    @property
    def workers(self) -> tuple[Background, Background]:
        return self.controls.worker, self.cleanup.worker

    def stop(self) -> None:
        self.controls.stop()
        self.cleanup.worker.stop()

    def show_setup(self, setup: Setup) -> None:
        # A callout only when the backup isn't running from the app's job.
        # Replaced only when the state changes, so it never flashes.
        if setup == self.setup:
            return
        self.setup = setup
        if self.setup_note is not None:
            self.setup_note.setParent(None)
            self.setup_note.deleteLater()
            self.setup_note = None
        self.setup_note = setup_callout(setup, self.offer) if self.show_callout else None
        if self.setup_note is not None:
            self.setup_holder.addWidget(self.setup_note)

    def set_badge(self, holder: QHBoxLayout, current: Optional[QLabel], kind: Kind,
                  at: int = 0, hue: str | None = None) -> QLabel:
        # Keep a badge of the same kind and hue: replacing it every refresh made it flash.
        # restyle() rebuilds the page, so a new appearance still gets new colours.
        hue = hue or kind.value
        if current is not None and current.property("kind") == kind.value and \
                current.property('hue') == hue:
            current.setText(kind.title)
            return current
        if current is not None:
            current.setParent(None)
            current.deleteLater()
        badge = status_badge(hue, kind.title)
        badge.setProperty("kind", kind.value)
        badge.setProperty('hue', hue)
        holder.insertWidget(at, badge)
        return badge

    def show_status(self, status: BackupStatus, now: Optional[datetime] = None,
                    setup: Optional[Setup] = None) -> None:
        if setup is not None:
            self.show_setup(setup)
        self.status = status
        now = now or datetime.now()
        s = status
        kind = s.kind.value
        self.title.set_full(s.backup_name if s.queue_supported else "Photos Backup")
        self.badge = self.set_badge(self.badge_holder, self.badge, kind, hue=s.indicator)
        if kind is Kind.COMPLETED and s.run:
            self.badge.setText(result_title(kind.value, s.run.value.count("missing")))
        self.detail.setText(s.detail or kind.title)
        self.evidence.setText(f"From {s.kind.source} · read {ago(s.read_at, now)}")
        options = s.run.value.options if s.run else None
        self.run_settings.setVisible(s.progress is not None and options is not None)
        self.run_settings.setText("Settings:\n" + "\n".join(options.summary()) if options else "")

        self.stalled.setVisible(kind is Kind.STALLED)
        self.stalled.text.setText(f"The log hasn't grown for {minutes(s.log_age or 0)}. That's "
                                  "expected while the Mac sleeps, while osxphotos waits for "
                                  "iCloud downloads or Photos, or while it checks files that "
                                  "haven't changed. It isn't stopped.")
        if s.schedule.kind == 'folder':
            self.stalled.text.setText(f'The log has not grown for {minutes(s.log_age or 0)}. '
                                      'It may be waiting for a drive or an iCloud download.')
        notes = [note for note in s.notes if self.setup is None or note != self.setup.text]
        self.notes.setVisible(bool(notes))
        self.notes.text.setText("\n".join(notes))
        self.missing_rise.setVisible(s.missing_warning is not None)
        self.missing_rise.text.setText(s.missing_warning or "")
        self.show_progress(s, now)
        self.show_last(s, now)
        self.show_schedule(s, now)
        self.folder_warning.setVisible(s.kind.value is Kind.WARNING)
        self.folder_warning.text.setText(s.detail)
        folder = s.schedule.kind == 'folder'
        note = s.removed_note()
        self.removed_note.setVisible(bool(note))
        self.removed_note.setText(note)
        if folder:
            self.upload_note.text.setText('Copied means written on this Mac. iCloud uploads '
                                          'files separately; the app cannot see upload completion.')
        else:
            self.upload_note.text.setText(UPLOAD_NOTE)

    def show_progress(self, s: BackupStatus, now: datetime) -> None:
        self.progress_box.setVisible(s.progress is not None)
        if s.progress is None:
            return
        p = s.progress.value
        if p.retry is not None:
            # A second pass after downloading evicted sidecars: busy, so the
            # bar never goes back to the start.
            self.bar.setRange(0, 0)
            self.count.setText(retrying_text(p.retry))
        elif p.n is not None and p.total:
            self.bar.setRange(0, p.total)
            self.bar.setValue(p.n)
            self.count.setText(f"{p.n:,} of {p.total:,} · {p.fraction:.1%}")
        else:
            self.bar.setRange(0, 0)   # busy: no counter yet (osxphotos loading the library)
            self.count.setText('Counting and previewing folder changes' if p.folder else
                               "Loading the Photos library" if s.run else "Starting")
        if p.folder and p.total:
            self.count.setText(f'{p.n or 0:,} of {p.total:,} files copied')
        self.current.set_full(p.current or "–")
        if s.run is not None:
            run = s.run.value
            self.timing.setText(f"Started {clock(run.started, now)} · "
                                f"{duration((now - run.started).total_seconds())} elapsed")
        else:
            self.timing.setText("")
        self.progress_note.setText(
            f"From {s.progress.source}, read {ago(s.progress.read_at, now)}. " + (
                f"{p.n or 0:,} is the asset being exported, not the count finished."
                if p.retry is None else
                "The export runs once more to write the downloaded sidecars."))
        if p.folder:
            amount = size_text(p.bytes or 0)
            total = ' of ' + size_text(p.size) if p.size is not None else ''
            self.progress_note.setText(f'Current file: {amount}{total}. Hidden files are included.')

    def show_last(self, s: BackupStatus, now: datetime) -> None:
        last = s.last_result
        self.last_empty.setVisible(last is None)
        self.last_requested.setVisible(last is not None and last.value.requested_text is not None)
        self.last_facts.setVisible(last is not None)
        self.tiles_box.setVisible(last is not None)
        self.last_source.setVisible(last is not None)
        metadata = last.value.metadata if last is not None and not last.value.folder else None
        self.last_metadata.setVisible(bool(metadata))
        self.last_metadata.setText(f"Metadata updated: {metadata:,}" if metadata else "")
        if last is None:
            return
        run: RunInfo = last.value
        self.last_requested.setText("Started by Run Backup Now" if run.requested_text else "")
        kind = outcome_kind(run, None)
        self.result_badge = self.set_badge(self.result_badge_holder, self.result_badge, kind, at=1)
        self.result_badge.setText(result_title(kind.value, run.count("missing")))
        options, schedule, destination = (run.options.summary_parts() if run.options else
                                          (["not recorded in this log"], None, None))
        for label, text in ((self.last_settings, "\n".join(options)),
                            (self.last_schedule, schedule), (self.last_destination, destination)):
            label.setText(text or "")
            row = label.parentWidget()
            if row is not None:
                row.setVisible(bool(text))
        self.last_retry.setText(run.retry_text or "")
        row = self.last_retry.parentWidget()
        if row is not None:   # the fact's row: only for a retried run
            row.setVisible(run.retry_text is not None)
        end = run.finished or run.mtime
        self.last_when.setText(f"{clock(end, now)} ({backup_age(end, now, s.schedule.frequency)})"
                               if run.finished
                               else f"no finish line; the log last grew {clock(end, now)}")
        self.last_length.setText(duration((end - run.began).total_seconds()))
        processed = run.count("processed")
        self.last_processed.setText(f"{processed:,} {'files' if run.folder else 'photos'}"
                                    if processed is not None
                                    else ("no summary in the log" if run.n is None
                                          else f"reached {run.n:,} of {run.total or 0:,}"))
        why = run.error_lines[-1] if run.error_lines else ""
        if run.unavailable is not None:
            why = (run.unavailable if run.unavailable.startswith("a different drive is mounted")
                   else f"the export folder wasn't there: {run.unavailable}")
        if kind is Kind.STOPPED:
            why = "Stopped by request; a later run can carry on where it left off."
        if run.source_unavailable:
            why = 'Source not available: ' + (run.unavailable or '')
        if run.brake is not None:
            why = f'{run.brake:,} files would be removed; no copy ran.'
        elif run.folder_warning:
            why = run.folder_warning
        self.last_why.setText(why or ("–" if kind is Kind.COMPLETED else
                                      f"exit code {run.exit_code}" if run.exit_code is not None
                                      else "stopped without finishing"))
        for key, tile in self.tiles.items():
            actual = {'exported': 'copied', 'missing': old_files_key(run.options)}.get(key, key) \
                if run.folder else key
            tile.label.setText(count_title(actual, run.options))
            value = run.count(actual)
            failure = key == "error" or (not run.folder and key == "missing" and (
                run.options is None or run.options.missing_is_failure))
            tile.set(value, bool(failure and value))
        self.last_source.setText(f"From {last.source}" + (
            "" if run.summary is not None else ' · no copy summary' if run.folder
            else " · no Processed: summary"))

    def show_schedule(self, s: BackupStatus, now: datetime) -> None:
        agent = s.agent.value
        self.agent.setText(agent_text(agent))
        self.interval.setText(f"{interval_text(s.interval.value)} (launchd doesn't say when the "
                              "next check is)")
        self.last_exit.setText(agent.last_exit_text or "unknown")
        off = s.queue_supported and not s.schedule.enabled
        self.plan.setText(s.schedule.schedule() if not off else
                          f"Only with Run Backup Now while off (when on: {s.schedule.schedule()})"
                          if s.runs_while_off else
                          f"Not while off (when on: {s.schedule.schedule()})")
        self.period.setText(clock(s.period_start, now) if s.period_start else "unknown")
        self.success.setText(success_text(s, now))
        self.folder.setText(s.destination + ("" if s.destination_there is not False
                                             else "  (not there now)"))
        row = self.folder.parentWidget()
        label = row.findChild(QLabel, 'factKey') if row is not None else None
        if label is not None:
            label.setText('Destination' if s.schedule.kind == 'folder' else 'Export folder')
        paused = s.kind.value is Kind.PAUSED
        if paused:
            self.plan.setText(s.detail)
        self.skipped.setVisible(s.skipped_period and not off and not paused)
        self.skipped.text.setText(skipped_text(s))
        waiting = s.destination_there is False and s.progress is None and not off
        self.waiting.setVisible(waiting)
        self.waiting.text.setText(
            f"Waiting for the export folder: {s.destination} isn't there now (a drive not "
            "connected, a share not mounted?). Each check skips without exporting, and logs "
            "it once a day; the backup carries on once the folder is back.")
        if s.schedule.kind == 'folder':
            self.waiting.text.setText(f'Destination not available: {s.destination}. '
                                      'Connect or unlock its drive; the next check tries again.')
        self.upload_note.setVisible(ICLOUD_DRIVE in s.destination)
        self.schedule_source.setText(
            f"Job from {s.agent.source}, read {ago(s.agent.read_at, now)}; interval from "
            f"{s.interval.source}; last success from {s.last_success.source}.")
