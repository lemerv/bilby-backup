"""Add or duplicate a backup: what it backs up, its folders and schedule; created off.

The first backup (first launch, or when there are none) is made here too, switched on
(user, 2026-12-22), with what to expect from macOS."""
from dataclasses import replace

from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QPushButton, QWidget)

from pbm import service, settings
from pbm.gui.destination_action import DestinationAction
from pbm.gui.source_action import SourceAction
from pbm.gui.tasks import QUIT_WAIT, Background
from pbm.core import APP_NAME
from pbm.gui.widgets import ChoiceTile, Inset, dialog_layout, field, key_cell, muted, section
from pbm.text import size_text

# What each kind backs up, in words. A new backup has no kind until one is
# picked, so a Photos backup is never made by leaving a default alone.
KINDS = (('photos', 'Photos library',
          'Your Apple Photos library, exported as photo files'),
         ('folder', 'A folder',
          'A folder and everything in it: on this Mac, a USB drive or iCloud Drive'))
PHOTOS_SOURCE = 'Apple Photos library on this Mac'
PICK_KIND = 'Choose what to back up.'
# The first backup only: it starts on, and macOS asks for access.
FIRST_PHOTOS = ('This backup starts switched on. Its first export copies the whole Photos '
                'library.')
FIRST_FOLDER = ('This backup starts switched on. Its first run copies the folder and everything '
                'in it, including hidden files.')
EXPECT = ("• After this, you set up scheduled backups: macOS may ask you to allow "
          f"{APP_NAME} in System Settings › General › Login Items.\n"
          "• The first backup asks for access to your Photos library or the folder you back "
          "up, and to iCloud Drive or the drive you back up to. Click Allow.\n"
          "• Files backed up to iCloud Drive are saved on this Mac first; macOS uploads them "
          f"in its own time, and {APP_NAME} can't tell when that's done.")


class BackupDialog(QDialog):
    def __init__(self, parent, cfg, options=None, runner=None, first=False):
        super().__init__(parent)
        self.cfg = cfg
        self.first = first   # the first backup: made switched on
        self.runner = runner or service.run
        self.options = replace(options, keep_removed=True) if options else settings.Options()
        self.created = None
        self.created_options = None
        self.pending = None
        self.saving = False
        self.worker = Background(self)
        self.folder = None
        self.source = self.options.source
        self.setWindowTitle('Duplicate Backup' if options else 'Add Backup')
        column = dialog_layout(self)

        # The kind: a plain either/or, nothing picked for a new backup. A
        # duplicate keeps its original's kind.
        column.addWidget(section('What do you want to back up?'))
        self.kinds = QButtonGroup(self)
        self.kind_buttons: dict[str, ChoiceTile] = {}
        offered = KINDS
        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        for value, title, detail in offered:
            tile = ChoiceTile(value, title, detail)   # the kinds are also icon names
            self.kinds.addButton(tile)
            self.kind_buttons[value] = tile
            tiles.addWidget(tile, 1)
        column.addLayout(tiles)
        if options is not None or len(offered) == 1:
            self.kind_buttons.get(self.options.kind, self.kind_buttons['photos']).setChecked(True)
        if options is not None:
            for button in self.kind_buttons.values():
                button.setEnabled(False)

        # Grouped rows, as in Settings: the name, the two folders, the schedule.
        column.addSpacing(4)
        column.addWidget(section('Details'))
        self.form = Inset(form=True)
        self.name = field(self.options.name + ' copy' if options else '', 'Backup name')
        self.name.setMaxLength(60)
        self.form.add_row(key_cell('Name', top=False), self.name, stretch=1)
        self.source_label = QLabel()
        self.source_label.setWordWrap(True)
        self.source_button = QPushButton('Choose…')
        self.form.add_row(key_cell('Back up from', top=False), self.source_label,
                          self.source_button, stretch=1)
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        choose = self.choose_destination = QPushButton('Choose…')
        self.form.add_row(key_cell('Back up to', top=False), self.folder_label, choose, stretch=1)
        self.frequency = QComboBox()
        self.frequency.addItems(['Daily', 'Weekly'])
        self.frequency.setCurrentIndex(settings.FREQUENCIES.index(self.options.frequency))
        self.weekday = QComboBox()
        self.weekday.addItems(list(settings.DAY_NAMES))
        self.weekday.setCurrentIndex(settings.WEEKDAYS.index(self.options.weekday))
        self.hour = QComboBox()
        self.hour.addItems([f'{hour:02d}:00' for hour in range(24)])
        self.hour.setCurrentIndex(self.options.start_hour)
        when = QWidget()
        row = QHBoxLayout(when)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.frequency)
        self.weekday_title = QLabel('on')
        row.addWidget(self.weekday_title)
        row.addWidget(self.weekday)
        row.addWidget(QLabel('from'))
        row.addWidget(self.hour)
        row.addStretch()
        self.form.add_row(key_cell('Schedule', top=False), when, stretch=1)
        column.addWidget(self.form)
        if first:
            column.addSpacing(4)
            column.addWidget(section('What to expect'))
            expect = QLabel(EXPECT)
            expect.setWordWrap(True)
            column.addWidget(expect)
        self.feedback = muted('')
        column.addWidget(self.feedback)
        column.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                        QDialogButtonBox.StandardButton.Cancel)
        self.create_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.create_button.setText('Create Backup')
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        column.addWidget(self.buttons)
        self.destination = DestinationAction(self, self.worker, self.chosen, runner=self.runner)
        self.destination.adding = True
        self.source_action = SourceAction(self, self.worker, self.source_chosen, runner=self.runner)
        self.source_button.clicked.connect(lambda: self.source_action.start(cfg, self.source))
        choose.clicked.connect(lambda: self.destination.start(cfg, ''))
        self.kinds.buttonClicked.connect(lambda _button: self.kind_changed())
        self.frequency.currentIndexChanged.connect(self.schedule_changed)
        self.schedule_changed()
        self.kind_changed()
        self.resize(620, self.sizeHint().height())

    def kind(self):
        # 'photos', 'folder', or None while nothing is picked.
        return next((value for value, button in self.kind_buttons.items()
                     if button.isChecked()), None)

    def choose_kind(self, value):
        self.kind_buttons[value].setChecked(True)
        self.kind_changed()

    def schedule_changed(self):
        weekly = self.frequency.currentIndex() == 1
        self.weekday.setVisible(weekly)
        self.weekday_title.setVisible(weekly)

    def kind_changed(self):
        kind = self.kind()
        folder = kind == 'folder'
        self.form.setEnabled(kind is not None)
        self.create_button.setEnabled(kind is not None)
        # Folder rules differ from export-folder rules: a new kind needs a new choice.
        self.folder = None
        self.source_button.setVisible(folder)
        if folder:
            self.source_label.setText(self.source_text() if self.source else
                                      'Choose the folder to back up')
        else:
            self.source_label.setText(PHOTOS_SOURCE if kind == 'photos' else '')
        waiting = folder and not self.source
        self.choose_destination.setEnabled(kind is not None and not waiting)
        self.folder_label.setText('' if kind is None else
                                  'Choose the folder to back up first' if waiting else
                                  'Choose where the copy goes')
        self.destination.folder_options = replace(self.options, kind='folder', source=self.source) \
            if folder else None
        self.feedback.setText(PICK_KIND if kind is None else
                              (FIRST_FOLDER if folder else FIRST_PHOTOS) if self.first else
                              'The new backup starts switched off. Its first run copies the '
                              'folder and everything in it, including hidden files.' if folder else
                              'The new backup starts switched off. Its first export copies '
                              'the whole Photos library.')

    def source_text(self):
        return settings.folder_text(self.source)

    def source_chosen(self, found):
        self.source = found.path
        if not self.name.text():
            self.name.setText(found.path.rsplit('/', 1)[-1])
        self.kind_changed()
        self.source_label.setText(f'{self.source_text()}\n'
                                  f'{found.volume.title()} · {size_text(found.bytes)}')

    def chosen(self, path):
        self.folder = path
        self.folder_label.setText(settings.folder_text(path))

    def save(self):
        if self.saving:
            return
        kind = self.kind()
        if kind is None:
            self.feedback.setText(PICK_KIND)
            return
        options = replace(self.options, name=self.name.text(), destination=self.folder,
                          kind=kind, source=self.source if kind == 'folder' else '',
                          frequency=settings.FREQUENCIES[self.frequency.currentIndex()],
                          weekday=settings.WEEKDAYS[self.weekday.currentIndex()],
                          start_hour=self.hour.currentIndex())
        if options.problem() or not self.folder:
            self.feedback.setText(options.problem() or 'Choose where the copy goes first.')
            return
        self.saving = True
        self.buttons.setEnabled(False)
        self.pending = options
        self.worker.start(lambda: service.create_backup(self.cfg, options, self.runner,
                                                        enabled=self.first), self.saved)

    def saved(self, task):
        self.saving = False
        self.buttons.setEnabled(True)
        if task.error:
            self.feedback.setText(task.error)
        else:
            self.created = task.result
            self.created_options = self.pending
            self.accept()

    def done(self, result):
        if self.saving:
            return
        self.worker.stop(QUIT_WAIT)
        super().done(result)
