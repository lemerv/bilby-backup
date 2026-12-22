"""Folder UI and request choices against isolated state and fake launchd only."""
from dataclasses import replace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel

from pbm import config, service, settings
from pbm.gui.backup_dialog import BackupDialog
from pbm.gui.main_window import MainWindow
from pbm.gui.widgets import Switch
from pbm.status import Kind
from pbm.text import size_text
from test_gui import close, respond
from test_multiple_status import record
from test_service import Volumes

FINISH = 'Backup finished: Sun Nov 15 20:00:04 AEDT 2026, exit code: 0\n'
COPY = ('Folder copy started\nFolder summary: copied=1 updated=2 removed=3 skipped=0 error=0\n'
        + FINISH)


@pytest.fixture
def folder_window(qapp, backup, monkeypatch, tmp_path):
    backup.launchctl(monkeypatch, 'idle.txt')
    cfg = config.load()
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    cfg = config.load()
    source = tmp_path / 'Project'
    source.mkdir()
    (source / '.state.json').write_text('{}')
    destination = tmp_path / 'Copies'
    destination.mkdir()
    item = settings.create_backup(cfg, settings.Options(kind='folder', name='Project',
                                  source=str(source), destination=str(destination)))
    scoped = cfg.for_backup(item)
    settings.save(scoped, replace(settings.read(item).options, enabled=True))
    item.logs.mkdir(parents=True)
    log = item.logs / 'backup-2026-11-15_20-00-00.log'
    header = (f'Backup started: Sun Nov 15 20:00:00 AEDT 2026\nBackup: {item.id} Project\n'
              f'Settings: {settings.read(item).options.describe()}\n'
              'Folder inventory: source=3 mirror=10 bytes=100\n')
    made = []

    def make(body, running=False):
        log.write_text(header + body)
        if running:
            backup.launchctl(monkeypatch, 'running.txt')
            record(cfg, item.id, log=log)
        window = MainWindow(refresh_seconds=3600)
        window.wait()
        window.select_backup(item.id)
        window.wait()
        made.append(window)
        return window, scoped, source, destination
    yield make
    close(made)


def test_folder_settings_hide_photo_options_and_history_uses_copy_counts(folder_window):
    window, _, source, _ = folder_window(COPY)
    editor = window.settings.options
    assert editor.selection.isHidden() and editor.results_options.isHidden()
    assert not editor.source_group.isHidden() and str(source) in editor.source_label.text()
    assert window.dashboard.tiles['exported'].label.text() == 'Copied'
    assert window.dashboard.tiles['missing'].label.text() == 'Moved to Removed'
    assert window.dashboard.tiles['missing'].number.text() == '5'
    assert window.dashboard.tiles['missing'].number.property('tone') == 'normal'
    assert window.history.table.horizontalHeaderItem(4).text() == 'Copied'
    assert window.history.table.horizontalHeaderItem(7).text() == 'Old files'
    assert window.history.table.item(0, 7).text() == '5 moved to Removed'
    assert window.history.table.columnCount() == 9
    assert window.dashboard.last_metadata.isHidden()
    choices = window.logs.show_filter
    assert [choices.itemText(i) for i in range(choices.count())] == [
        'Everything', 'Errors and warnings']
    assert window.dashboard.progress_box.isHidden()


def test_keep_removed_switch_is_only_in_folder_settings(folder_window):
    window, cfg, _, _ = folder_window(COPY)
    editor = window.settings.options
    assert not editor.keep_group.isHidden() and editor.keep_removed.isChecked()
    dialog = BackupDialog(None, cfg)
    dialog.choose_kind('folder')
    assert dialog.findChildren(Switch) == []
    dialog.deleteLater()
    window.select_backup('main')
    window.wait()
    assert window.settings.options.keep_group.isHidden()


def test_disabling_retention_confirms_and_enabling_saves_immediately(folder_window, monkeypatch):
    window, cfg, _, _ = folder_window(COPY)
    editor = window.settings.options
    save = service.save_backup_options
    writes = []

    def record_save(cfg, options, runner):
        writes.append(options.keep_removed)
        return save(cfg, options, runner)

    def layout_labels():
        return [label.text() for label in window.settings.widget().findChildren(QLabel)]

    monkeypatch.setattr(service, 'save_backup_options', record_save)
    assert 'Archive folders' in layout_labels()
    cancelled = respond(editor, 'Cancel')
    editor.keep_removed.click()
    window.wait()
    assert cancelled and cancelled[0][2].defaultButton().text().replace('&', '') == 'Cancel'
    assert editor.keep_removed.isChecked() and writes == []
    assert settings.read(cfg).options.keep_removed
    text = ' '.join(cancelled[0][:2])
    for phrase in ('permanently deleted', 'overwritten', 'ransomware', 'Existing Removed',
                   'when Bilby stops and asks', 'doesn’t catch files that are overwritten'):
        assert phrase in text

    accepted = respond(editor, 'Stop Keeping Old Versions')
    editor.keep_removed.click()
    window.wait()
    assert accepted and not editor.keep_removed.isChecked()
    assert writes == [False] and not settings.read(cfg).options.keep_removed
    assert 'permanently deletes' in editor.applicability.text()
    assert any('permanently removed' in label for label in layout_labels())
    assert 'Archive folders' not in layout_labels()
    assert window.dashboard.removed_note.isHidden() and window.history.removed_note.isHidden()
    assert window.dashboard.tiles['missing'].label.text() == 'Moved to Removed'

    editor.keep_removed.click()
    window.wait()
    assert editor.asked is None and editor.keep_removed.isChecked()
    assert writes == [False, True] and settings.read(cfg).options.keep_removed
    assert 'Archive folders' in layout_labels()
    assert 'move into Removed' in editor.applicability.text()


@pytest.mark.parametrize('archived', [None, b'', b'x' * 3000], ids=['absent', 'empty', 'present'])
def test_history_and_last_run_use_each_logs_mode(folder_window, archived):
    window, cfg, _, destination = folder_window(COPY)
    old, = cfg.logs.glob('backup-*.log')
    text = old.read_text()
    old.write_text(text.replace(', keep_removed=yes', ''))
    newer = cfg.logs / 'backup-2026-11-16_20-00-00.log'
    newer.write_text(text.replace('Sun Nov 15', 'Mon Nov 16').replace(
        ', keep_removed=yes', ', keep_removed=no'))
    # Discover a new last run to refresh the cached archive measurement.
    if archived is not None:
        (destination / 'Removed').mkdir()
        (destination / 'Removed' / 'old').write_bytes(archived)
    settings.save(cfg, replace(settings.read(cfg).options, keep_removed=False))
    window.refresh()
    window.wait()
    table = window.history.table
    deleted, moved = table.item(0, 7), table.item(1, 7)
    assert deleted.text() == '3 deleted' and 'overwritten' in deleted.toolTip()
    assert moved.text() == '5 moved to Removed' and 'Moved to Removed' in moved.toolTip()
    assert window.dashboard.tiles['missing'].label.text() == 'Deleted'
    assert window.dashboard.tiles['missing'].number.text() == '3'
    assert window.dashboard.tiles['updated'].label.text() == 'Overwritten'
    for note in (window.dashboard.removed_note, window.history.removed_note):
        assert note.isHidden() is (archived is None)
        if archived is not None:
            assert f'Removed: {size_text(len(archived))}.' in note.text()


@pytest.mark.parametrize('keep', [True, False])
def test_source_and_destination_choices_describe_the_mode(folder_window, tmp_path, keep):
    window, cfg, _, destination = folder_window(COPY)
    settings.save(cfg, replace(settings.read(cfg).options, keep_removed=keep))
    window.refresh()
    window.wait()
    editor = window.settings.options
    editor.source_action.runner = editor.folder_action.runner = Volumes({'/': True})
    new_source, new_dest = tmp_path / 'New Source', tmp_path / 'New Destination'
    new_source.mkdir()
    new_dest.mkdir()
    editor.source_action.choose = lambda *_: str(new_source)
    editor.folder_action.choose = lambda *_: str(new_dest)
    source = respond(editor.source_action, 'Cancel')
    editor.change_source_folder()
    window.wait()
    dest = respond(editor.folder_action, 'Cancel')
    editor.change_destination()
    window.wait()
    phrase = 'move into Removed' if keep else 'permanently deletes removed files'
    assert len(source) == 1 and phrase in source[0][1]   # one question (user, 2026-12-22)
    assert len(dest) == 1 and 'same place' in dest[0][1]   # asked only for its warning
    assert settings.read(cfg).options.destination == str(destination)


@pytest.mark.parametrize('limit', [' limit=10', ''])
def test_brake_warning_and_explicit_one_run_override(folder_window, limit):
    window, cfg, _, _ = folder_window(f'Folder brake: removals=3 mirror=10{limit}\n'
        'Backup finished: Sun Nov 15 20:00:04 AEDT 2026, exit code: 0\n')
    assert window.snapshot.status.kind.value is Kind.WARNING
    assert not window.dashboard.folder_warning.isHidden()
    assert '3 files' in window.dashboard.folder_warning.text.text()
    settings.save(cfg, replace(settings.read(cfg).options, keep_removed=False))
    seen = respond(window.run_action, 'Delete Them Too')
    window.run_backup()
    window.wait()
    assert seen and seen[0][2].defaultButton().text().replace('&', '') == 'Cancel'
    assert seen[0][0] == '3 files are gone from the source'
    shown = 'the 10%' if limit else 'the limit'
    assert seen[0][1].startswith(f"That's more than {shown} set in this backup's settings")
    assert 'deleted from the backup for good' in seen[0][1]
    assert 'allow_removals=yes' in cfg.run_now.read_text()


@pytest.mark.parametrize('keep,stop', [(True, 10), (False, None)])
def test_no_question_when_the_settings_no_longer_stop(folder_window, keep, stop):
    # Keeping removed files, or Never: the next run just copies (user, 2026-12-22).
    window, cfg, _, _ = folder_window('Folder brake: removals=3 mirror=10 limit=10\n'
        'Backup finished: Sun Nov 15 20:00:04 AEDT 2026, exit code: 0\n')
    settings.save(cfg, replace(settings.read(cfg).options, keep_removed=keep, removal_stop=stop))
    window.run_backup()
    window.wait()
    assert window.run_action.asked is None
    assert 'allow_removals' not in cfg.run_now.read_text()


def test_brake_question_says_one_file(folder_window):
    window, cfg, _, _ = folder_window('Folder brake: removals=1 mirror=6 limit=10\n'
        'Backup finished: Sun Nov 15 20:00:04 AEDT 2026, exit code: 0\n')
    settings.save(cfg, replace(settings.read(cfg).options, keep_removed=False))
    seen = respond(window.run_action, 'Cancel')
    window.run_backup()
    window.wait()
    assert seen[0][0] == '1 file is gone from the source'


def test_removal_stop_menu_shows_only_for_an_exact_mirror_and_saves(folder_window):
    window, cfg, _, _ = folder_window(COPY)
    editor = window.settings.options
    assert editor.stop_row.isHidden()
    settings.save(cfg, replace(settings.read(cfg).options, keep_removed=False))
    window.refresh()
    window.wait()
    assert not editor.stop_row.isHidden()
    assert editor.stop_label.text() == ("When more than this share of the backup's files are "
                                        "gone from the source")
    assert editor.removal_stop.currentText() == '10%'
    steps = settings.REMOVAL_STOPS
    assert steps[0] == 5 and steps[-2] == 95 and steps[-1] is None and len(steps) == 20
    assert editor.removal_stop.itemText(0) == '5%' and editor.removal_stop.itemText(19) == 'Never'
    editor.removal_stop.setCurrentIndex(steps.index(25))
    window.wait()
    assert settings.read(cfg).options.removal_stop == 25
    assert b'removal_stop=25\n' in cfg.settings.read_bytes()
    editor.removal_stop.setCurrentIndex(len(steps) - 1)
    window.wait()
    assert editor.removal_stop.currentText() == 'Never'
    assert b'removal_stop=never\n' in cfg.settings.read_bytes()


def test_folder_progress_bytes(folder_window):
    window, _, _, _ = folder_window('Folder preview: transfers=2\nFolder copy started\n'
        'PBM_FILE|>f+++++++++|100000|.state.json\n\r 32,768B 32% 1MB/s\r', running=True)
    assert not window.dashboard.progress_box.isHidden()
    assert '.state.json' == window.dashboard.current.full
    assert window.dashboard.count.text() == '0 of 2 files copied'
    assert 'Current file:' in window.dashboard.progress_note.text()


def test_missing_source_is_a_distinct_availability_result(folder_window):
    window, _, _, _ = folder_window('Source not available: /Original\n'
        'Backup finished: Sun Nov 15 20:00:04 AEDT 2026, exit code: 0\n')
    assert window.snapshot.status.kind.value is Kind.SOURCE_UNAVAILABLE
    assert window.dashboard.badge.text() == 'Source not available'
    assert window.history.table.item(0, 2).text() == 'Source not available'


def test_add_folder_capability_source_and_schedule(qapp, backup, tmp_path):
    cfg = config.load()
    source = tmp_path / 'New Project'
    destination = tmp_path / 'New Copies'
    source.mkdir()
    destination.mkdir()
    dialog = BackupDialog(None, cfg, runner=Volumes({'/': True}))
    assert dialog.kind() is None and not dialog.form.isEnabled()
    dialog.choose_kind('folder')
    assert not dialog.source_button.isHidden() and not dialog.choose_destination.isEnabled()
    assert dialog.folder_label.text() == 'Choose the folder to back up first'
    dialog.source_chosen(service.SourceCheck(str(source), volume='internal', bytes=123))
    dialog.chosen(str(destination))
    dialog.frequency.setCurrentIndex(1)
    dialog.weekday.setCurrentIndex(2)
    dialog.hour.setCurrentIndex(4)
    dialog.save()
    dialog.worker.wait()
    assert dialog.created is not None, dialog.feedback.text()
    options = settings.read(dialog.created).options
    assert options.kind == 'folder' and options.source == str(source) and not options.enabled
    assert (options.frequency, options.weekday, options.start_hour) == ('weekly', 'wed', 4)
    dialog.deleteLater()


def test_new_folder_backup_picks_its_destination_without_asking(qapp, backup, tmp_path):
    # The selected backup's success marker isn't the new backup's history (user, 2026-12-22).
    cfg = config.load()
    cfg.marker.parent.mkdir(parents=True, exist_ok=True)
    cfg.marker.write_text('2026-12-21 20:00:00\n')
    source = tmp_path / 'New Project'
    destination = tmp_path / 'New Copies'
    source.mkdir()
    destination.mkdir()
    dialog = BackupDialog(None, cfg, runner=Volumes({'/': True}))
    dialog.choose_kind('folder')
    dialog.source_chosen(service.SourceCheck(str(source), volume='internal', bytes=123))
    dialog.destination.choose = lambda *_: str(destination)
    seen = []

    def answer():
        # Use This Folder on the warning; Cancel on anything else, so a wrong question fails.
        box = dialog.destination.asked
        if box is None:
            QTimer.singleShot(10, answer)
            return
        seen.append((box.text(), box.informativeText()))
        names = {b.text().replace('&', ''): b for b in box.buttons()}
        names.get('Use This Folder', names['Cancel']).click()
    QTimer.singleShot(10, answer)
    dialog.choose_destination.click()
    dialog.worker.wait()
    qapp.processEvents()
    # Only the same-drive warning: no moved-or-fresh question for a backup that never ran.
    assert len(seen) == 1 and 'copied before' not in seen[0][1]
    assert dialog.folder == str(destination)
    dialog.deleteLater()


def test_chosen_source_saves_at_once_and_survives_switch_and_restyle(folder_window, tmp_path):
    window, cfg, source, _ = folder_window('Backup stopped: Sun Nov 15 20:00:04 AEDT 2026\n')
    editor = window.settings.options
    new_source = tmp_path / 'Moved Project'
    new_source.mkdir()
    editor.folder_action.runner = Volumes({'/': True})
    editor.source_chosen(service.SourceCheck(str(new_source), volume='internal'))
    window.wait()
    assert settings.read(cfg).options.source == str(new_source) and not editor.dirty
    window.select_backup('main')
    window.wait()
    window.restyle()
    window.select_backup(cfg.backup_id)
    window.wait()
    assert window.settings.options is editor and editor.source == str(new_source)


def test_source_chooser_drops_the_panel_trailing_slash(qapp, backup, tmp_path, monkeypatch):
    from pbm.gui.source_action import SourceAction
    from pbm.gui.tasks import Background
    source = tmp_path / 'FBM Test Library 3'
    source.mkdir()
    checked = []

    def check(cfg, path, destination=None, runner=None):
        checked.append(path)
        return service.SourceCheck(path, 'stop here')

    monkeypatch.setattr(service, 'source_check', check)
    worker = Background(None)
    action = SourceAction(None, worker, lambda found: None,
                          choose=lambda parent, current: str(source) + '/')
    action.checked = lambda task, changing=False, keep_removed=True: None
    action.start(config.load())
    worker.wait()
    assert checked == [str(source)]
    assert settings.destination_problem(checked[0]) is None


def test_add_backup_needs_an_explicit_kind(qapp, backup, tmp_path):
    cfg = config.load()
    dialog = BackupDialog(None, cfg, runner=Volumes({'/': True}))
    assert dialog.kind() is None
    assert not dialog.form.isEnabled() and not dialog.create_button.isEnabled()
    dialog.name.setText('Unpicked')
    dialog.chosen(str(tmp_path))
    dialog.save()
    assert dialog.created is None and dialog.feedback.text() == 'Choose what to back up.'
    dialog.choose_kind('photos')
    assert dialog.form.isEnabled() and dialog.source_button.isHidden()
    assert dialog.source_label.text() == 'Apple Photos library on this Mac'
    assert dialog.choose_destination.isEnabled()
    dialog.deleteLater()


def test_kind_tiles_are_one_choice_picked_by_a_click(qapp, backup):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    cfg = config.load()
    dialog = BackupDialog(None, cfg, runner=Volumes({'/': True}))
    photos, folder = dialog.kind_buttons['photos'], dialog.kind_buttons['folder']
    assert photos.mark.text() == folder.mark.text() == '○'
    QTest.mouseClick(folder, Qt.MouseButton.LeftButton)
    assert dialog.kind() == 'folder' and folder.mark.text() == '●'
    assert not dialog.source_button.isHidden()
    QTest.mouseClick(photos, Qt.MouseButton.LeftButton)
    assert dialog.kind() == 'photos' and not folder.isChecked() and folder.mark.text() == '○'
    assert dialog.source_button.isHidden()
    dialog.deleteLater()


def test_duplicate_keeps_its_kind_without_asking(qapp, backup, tmp_path):
    cfg = config.load()
    original = settings.Options(name='Project', kind='folder', source=str(tmp_path),
                                keep_removed=False)
    dialog = BackupDialog(None, cfg, original, runner=Volumes({'/': True}))
    assert dialog.kind() == 'folder'
    assert not any(button.isEnabled() for button in dialog.kind_buttons.values())
    assert dialog.form.isEnabled() and dialog.choose_destination.isEnabled()
    assert dialog.options.keep_removed
    dialog.deleteLater()
