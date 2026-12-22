"""Review a Photos clean-up proposal and move the reviewed files on Background."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QListView, QMessageBox,
                               QPushButton, QWidget)

from pbm import config, controls, service
from pbm.config import Config
from pbm.core import run
from pbm.gui.tasks import Background, Task
from pbm.gui.widgets import Callout, Inset, dialog_layout, heading, message, muted, section, Popup
from pbm.proposals import Proposal
from pbm.status import BackupStatus
from pbm.text import plural, size_text


class ProposalPaths(QAbstractListModel):
    def __init__(self, proposal: Proposal, parent: QWidget):
        super().__init__(parent)
        self.proposal = proposal

    def rowCount(self, parent=QModelIndex()) -> int:   # noqa: N802 (Qt's name)
        return 0 if parent.isValid() else len(self.proposal.paths)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole) -> str | None:
        if (index.isValid() and 0 <= index.row() < len(self.proposal.paths)
                and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole)):
            path = self.proposal.paths[index.row()].relative_to(self.proposal.source.export_folder)
            return str(path).replace('\\', '\\\\').replace('\n', '\\n').replace('\r', '\\r')
        return None


class CleanupReview(QDialog):
    def __init__(self, parent: QWidget, proposal: Proposal, now: datetime | None = None):
        super().__init__(parent)
        self.proposal = proposal
        self.setWindowTitle('Review removed files')
        self.resize(680, 500)
        layout = dialog_layout(self)
        amount = f'{plural(len(proposal.paths), "file")} · {size_text(proposal.total_bytes)}'
        layout.addWidget(heading(amount, 18))
        counts = ((proposal.photos, 'photo'), (proposal.videos, 'video'),
                  (proposal.sidecars, 'sidecar'), (proposal.other, 'other file'))
        layout.addWidget(muted(' · '.join(plural(count, kind) for count, kind in counts)))
        facts = Inset()
        facts.fact('Backup run').setText(f'{proposal.source.started:%-d %b %Y at %H:%M}')
        archive = proposal.source.removed_folder
        dated = archive / (now or datetime.now()).strftime('%Y-%m-%d %H-%M')
        location = facts.fact('Move to')
        location.setTextFormat(Qt.TextFormat.PlainText)
        location.setWordWrap(True)
        location.setText(f'{archive.name} / {dated.name}')
        location.setToolTip(str(archive))
        layout.addWidget(facts)
        layout.addWidget(muted('The dated folder uses the time of the move.'))
        if proposal.over_threshold:
            layout.addWidget(Callout(
                'These photos and videos are more than 1% of this backup. Check that Photos '
                'and this backup’s settings are as expected before moving the files.', 'warning'))
        title = section('Files to move')
        layout.addWidget(title)
        self.files = QListView()
        self.files.setAccessibleName(title.text())
        self.files.setSpacing(3)
        self.files.setLayoutMode(QListView.LayoutMode.Batched)
        self.files.setUniformItemSizes(True)
        self.files.setAlternatingRowColors(True)
        self.files.setModel(ProposalPaths(proposal, self.files))
        layout.addWidget(self.files, 1)
        if proposal.skipped:
            layout.addWidget(muted(f'{plural(proposal.skipped, "path")} could not be reviewed.'))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, parent=self)
        self.move_button = buttons.addButton('Move to Removed',
                                             QDialogButtonBox.ButtonRole.AcceptRole)
        self.move_button.setAutoDefault(False)
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        cancel.setFocus()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def availability(self, reason: str) -> None:
        self.move_button.setEnabled(not reason)
        self.move_button.setToolTip(reason)


class CleanupAction(Callout):
    def __init__(self, refresh: Callable[[], None], runner: Callable | None = None):
        super().__init__('')
        self.refresh, self.runner = refresh, runner or run
        self.worker = Background(self)
        self.cfg: Config | None = None
        self.status: BackupStatus | None = None
        self.review: CleanupReview | None = None
        self.result: QMessageBox | None = None
        self.review_button = QPushButton('Review…')
        self.review_button.clicked.connect(self.start_review)
        self.row.addWidget(self.review_button)
        self.hide()

    def show_status(self, cfg: Config, status: BackupStatus) -> None:
        self.cfg, self.status = cfg, status
        proposal = status.proposal if status.schedule.kind == 'photos' else None
        self.setVisible(proposal is not None)
        if proposal is not None:
            count = len(proposal.paths)
            self.text.setText(f'{plural(count, "file")} {"is" if count == 1 else "are"} no longer '
                              f'in this backup ({size_text(proposal.total_bytes)}).')
        reason = self.unavailable()
        self.review_button.setEnabled(not reason)
        self.review_button.setToolTip(reason)
        self.setToolTip(reason)
        if self.review is not None:
            changed = proposal != self.review.proposal
            self.review.availability(reason or (
                'The list changed. Close this review and open it again.' if changed else ''))

    def unavailable(self) -> str:
        if self.worker.busy:
            return 'Moving files to Removed…'
        status = self.status
        if status is None or status.agent.value.running is None:
            return 'Wait until the backup’s status is available.'
        if status.agent.value.running:
            return 'A backup is running. Wait for it to finish.'
        return ''

    def start_review(self) -> None:
        cfg, status = self.cfg, self.status
        if (cfg is None or status is None or status.proposal is None
                or self.review is not None or self.unavailable()):
            return
        proposal = status.proposal
        review = CleanupReview(self.window(), proposal)
        self.review = review
        review.finished.connect(lambda code: self.review_finished(cfg, proposal, code))
        review.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        review.setWindowModality(Qt.WindowModality.WindowModal)
        review.show()

    def review_finished(self, cfg: Config, proposal: Proposal, code: int) -> None:
        self.review = None
        if code != QDialog.DialogCode.Accepted or self.unavailable():
            return
        backup = config.backup_paths(cfg, cfg.backup_id)
        self.worker.start(lambda: service.move_removed_photos(cfg, backup, proposal, self.runner),
                          self.moved)
        self.review_button.setEnabled(False)
        self.review_button.setToolTip(self.unavailable())

    def moved(self, task: Task) -> None:
        self.refresh()
        if task.error:
            self.show_result(message(self.window(), 'Clean-up could not start', task.error))
            return
        result: service.MoveResult = task.result
        target = result.target
        folder = f'{target.parent.name}/{target.name}'
        title = 'Clean-up stopped' if result.error else 'Clean-up finished'
        icon = QMessageBox.Icon.Warning if result.error else QMessageBox.Icon.Information
        box = Popup(icon, title, f'{plural(result.moved, "file")} moved to {folder}.',
                          QMessageBox.StandardButton.Close, self.window())
        if result.error:
            box.setInformativeText(f'{result.error}\n'
                                   'Review the remaining files before trying again.')
        if result.moved:
            finder = box.addButton('Show in Finder', QMessageBox.ButtonRole.ActionRole)
            finder.clicked.connect(lambda: self.reveal(target))
        self.show_result(box)

    def show_result(self, box: QMessageBox) -> None:
        self.result = box
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.finished.connect(self.result_closed)
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.show()

    def result_closed(self) -> None:
        self.result = None
        if self.cfg is not None and self.status is not None:
            self.show_status(self.cfg, self.status)

    def reveal(self, folder: Path) -> None:
        def opened(task: Task) -> None:
            if task.error:
                self.show_result(message(self.window(), 'Could not show Removed', task.error))
        self.worker.start(lambda: controls.open_folder(folder, self.runner), opened)
