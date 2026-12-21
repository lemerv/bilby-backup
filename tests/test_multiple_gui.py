"""The Phase 8 UI against temporary backups, without installing or exporting."""
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from pbm import config, settings
from pbm.core import PbmError
from pbm.gui.backup_dialog import BackupDialog
from pbm.gui.main_window import MainWindow
from pbm.gui.removed_backups import DELETE, DELETE_RECORDS
from pbm.gui.tasks import Background
from test_gui import close, respond
from test_multiple_status import record
from test_service import Volumes


@pytest.fixture
def multi(qapp, backup, monkeypatch, tmp_path):
    backup.launchctl(monkeypatch, 'idle.txt')
    cfg = config.load()
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    cfg = config.load()
    folder = tmp_path / 'USB Photos'
    folder.mkdir()
    b = settings.create_backup(cfg, settings.Options(name='USB Photos', destination=str(folder),
                                                    frequency='weekly', start_hour=2))
    made = []

    def make():
        w = MainWindow(refresh_seconds=3600)
        w.wait()
        made.append(w)
        return w, cfg, b
    yield make
    close(made)


def test_sidebar_selection_tabs_and_toolbar_use_selected_backup(multi, backup, monkeypatch):
    w, cfg, b = multi()
    assert w.backup_list.list.count() == 2
    assert 'iCloud Drive' in w.backup_list.list.item(0).text()
    assert 'USB Photos' in w.backup_list.list.item(1).text()
    w.backup_list.list.setCurrentRow(1)
    w.wait()
    assert w.snapshot.cfg.backup_id == b.id
    assert w.dashboard.title.text() == 'USB Photos'
    assert w.dashboard.status.kind.value.value == 'off'
    assert w.settings.options.cfg.settings == b.settings
    assert w.toolbar_actions['run'].isEnabled()   # Phase 9c: an off backup runs on request
    opened = []
    monkeypatch.setattr('pbm.controls.open_folder', lambda path, *args: opened.append(path))
    w.open_folder('destination')
    w.wait()
    assert opened == [Path(settings.read(b).options.destination)]
    assert w.app_settings.view.cfg.backup_id == 'main'


def test_sidebar_rows_show_source_and_destination_with_finder_icons(multi):
    from pbm import place_icons
    from pbm.gui.backup_row import DESTINATION_ICON, ROW, SOURCE_ICON
    w, cfg, b = multi()
    item = w.backup_list.list.item(1)
    row = item.data(ROW)
    destination = settings.read(b).options.destination
    assert (row.name, row.source) == ('USB Photos', 'Photos library')
    assert row.destination == place_icons.destination(destination).text
    assert row.last.startswith('Last success: ')
    assert row.schedule == 'Weekly'
    assert 'Weekly' in item.text() and 'Source: Photos library' in item.text()
    assert f'Destination: {row.destination}' in item.text()
    assert w.backup_list.list.item(0).data(ROW).schedule == 'Daily'
    assert 'Photos library' in item.text() and row.destination in item.text()
    assert f'Destination: {destination}' in item.toolTip()
    assert not item.data(SOURCE_ICON).isNull()
    assert not item.data(DESTINATION_ICON).isNull()
    # Each place is read once; a refresh reuses the icons it has.
    key = item.data(SOURCE_ICON).cacheKey()
    w.refresh()
    w.wait()
    assert w.backup_list.list.item(1).data(SOURCE_ICON).cacheKey() == key
    assert w.backup_list.list.visualItemRect(item).height() >= 5 * 14


def test_sidebar_opens_wider_and_its_edge_drags_within_limits(multi):
    from PySide6.QtWidgets import QApplication
    from pbm.gui import backup_list
    w, cfg, b = multi()
    w.resize(1100, 640)
    w.show()
    QApplication.processEvents()
    split = w.backup_list.parentWidget()
    assert split.objectName() == 'sidebarSplit'
    assert split.sizes()[0] == backup_list.WIDTH
    for wanted, expected in ((400, 400), (100, backup_list.MIN_WIDTH),
                             (900, backup_list.MAX_WIDTH)):
        split.moveSplitter(wanted, 1)
        assert split.sizes()[0] == expected


@pytest.mark.parametrize('kind', ['unavailable', 'source_unavailable'])
def test_absence_colours_update_in_sidebar_and_dashboard_without_changing_title(multi, kind):
    from datetime import datetime
    from pbm.gui.backup_row import ROW
    from pbm.status import Kind, Sourced
    w, _, _ = multi()
    snapshot = w.snapshot.backups[1]
    widget = w.backup_list.list.item(1)
    now = datetime(2026, 11, 19, 12)
    s = replace(snapshot.status, kind=Sourced(Kind(kind), 'test', now),
                last_success=Sourced(datetime(2026, 10, 29, 9), 'marker', now),
                success_has_time=True)
    for missed, hue in ((2, kind), (3, 'warning'), (4, 'warning'), (5, 'failed'), (0, kind)):
        s = replace(s, missed_periods=missed)
        w.backup_list.show_row(widget, replace(snapshot, status=s), now)
        w.dashboard.show_status(s, now)
        assert widget.data(ROW).hue == hue
        assert widget.data(ROW).status == s.kind.value.title
        assert '(3 weeks ago)' in widget.data(ROW).last
        assert '(3 weeks ago)' in w.dashboard.success.text()
        assert w.dashboard.badge.property('hue') == hue
        assert w.dashboard.badge.text() == s.kind.value.title
        badge = w.dashboard.badge
        w.dashboard.show_status(s, now)
        assert w.dashboard.badge is badge


def test_changes_save_to_each_backups_own_file_across_switch_and_restyle(multi):
    w, cfg, b = multi()
    first = w.settings.options
    first.missing_failure.setChecked(False)
    w.select_backup(b.id)     # switching away mid-save still finishes it
    w.wait()
    second = w.settings.options
    assert second is not first and not second.dirty
    second.skip_shared.setChecked(False)
    w.select_backup('main')
    w.wait()
    assert w.settings.options is first and not first.missing_failure.isChecked()
    w.restyle()
    assert w.settings.options is first and not first.dirty
    w.select_backup(b.id)
    w.wait()
    assert w.settings.options is second and not second.skip_shared.isChecked()
    main, usb = settings.read(cfg).options, settings.read(b).options
    assert not main.missing_is_failure and main.skip_shared_albums
    assert usb.missing_is_failure and not usb.skip_shared_albums


def test_save_retains_name_off_state_and_only_selected_settings(multi):
    w, cfg, b = multi()
    w.select_backup(b.id)
    w.wait()
    w.settings.options.missing_failure.setChecked(False)
    w.wait()
    doc = settings.read(b)
    assert doc.options.name == 'USB Photos' and not doc.options.enabled
    assert not doc.options.missing_is_failure and not cfg.settings.exists()


def test_app_settings_shortcut_and_setup_banner_above_all_tabs(multi, backup, monkeypatch):
    w, cfg, b = multi()
    backup.launchctl(monkeypatch, None)
    w.refresh(recheck_setup=True)
    w.wait()
    assert w.callout.note is not None
    for tab in w.tab_widgets:
        w.show_tab(tab)
        w.wait()
        assert not w.callout.isHidden()
    assert w.app_settings.view.setup_note is not None
    assert not hasattr(w.settings, 'uninstall_button')
    preferences = w.menuBar().actions()[0].menu().actions()[0]
    assert preferences.shortcut().toString()
    preferences.trigger()
    assert w.app_settings.isVisible()


def test_add_disabled_until_updated_script_installed(multi):
    w, cfg, _ = multi()
    assert w.backup_list.add.isEnabled()
    cfg.script.write_text('SETTINGS_FILE="x"\nUNAVAILABLE_FILE="y"\n')
    w.refresh()
    w.wait()
    assert not w.backup_list.add.isEnabled()
    assert 'Install the update first' in w.backup_list.add.toolTip()
    assert w.backup_list.list.count() == 1


def test_turn_on_confirm_rename_turn_off_and_remove_preserve_files(multi, monkeypatch):
    w, cfg, b = multi()
    w.select_backup(b.id)
    w.wait()
    side = w.backup_list
    toggle = w.settings.switch
    asked = []

    def flip(answer=True):
        toggle.ask = lambda parent: asked.append(parent) or answer
        toggle.switch.click()
        toggle.worker.wait()
        w.wait()

    assert toggle.switch.isEnabled() and not toggle.switch.isChecked()
    flip(answer=False)    # never succeeded: asks first; Cancel leaves it off
    assert len(asked) == 1 and not toggle.switch.isChecked()
    assert not settings.read(b).options.enabled
    flip()
    assert len(asked) == 2 and toggle.switch.isChecked()
    assert settings.read(b).options.enabled
    monkeypatch.setattr('pbm.gui.backup_list.QInputDialog.getText',
                        lambda *a, **k: ('Travel drive', True))
    side.rename()
    w.wait()
    assert settings.read(b).options.name == 'Travel drive'
    flip()                # turning off never asks
    assert len(asked) == 2 and not toggle.switch.isChecked()
    assert not settings.read(b).options.enabled
    cfg.lock.touch()
    (b.settings.parent / 'last-successful-backup').write_text('2026-11-13 02:00')
    destination = Path(settings.read(b).options.destination)
    (destination / 'kept.jpg').write_bytes(b'photo')
    seen = respond(side, 'Cancel')
    side.remove()
    w.wait()
    assert 'export database' in seen[0][1] and 'full re-export' in seen[0][1]
    assert not settings.read(b).options.removed and side.list.count() == 2
    respond(side, DELETE)
    side.remove()
    w.wait()
    assert b.settings.read_bytes() == settings.DELETED_RECORD
    assert [p.name for p in b.settings.parent.iterdir()] == ['backup-settings']
    assert (destination / 'kept.jpg').exists()
    assert side.list.count() == 1 and w.snapshot.cfg.backup_id == 'main'
    side.remove()  # main cannot be removed, even through a direct method call
    assert not cfg.settings.exists()


def test_add_and_duplicate_dialog_copy_options_into_fresh_off_backup(multi, tmp_path):
    w, cfg, b = multi()
    source = settings.read(b).options
    for options, name in [(None, 'New drive'), (source, 'USB Photos copy')]:
        dialog = BackupDialog(w, cfg, options, runner=Volumes({'/': True}))
        if options is None:
            dialog.choose_kind('photos')
        dialog.name.setText(name)
        folder = tmp_path / name
        folder.mkdir()
        dialog.chosen(str(folder))
        dialog.save()
        dialog.worker.wait()
        assert dialog.created is not None
        result = settings.read(dialog.created).options
        assert result.name == name and not result.enabled
        assert result.destination == str(folder)
        if options:
            assert result.frequency == 'weekly' and result.start_hour == 2
        assert list(dialog.created.settings.parent.iterdir()) == [dialog.created.settings]
        dialog.deleteLater()


def test_queue_enabled_for_other_backup_and_disabled_for_owner(multi, backup, monkeypatch):
    w, cfg, b = multi()
    settings.save(cfg.for_backup(b), replace(settings.read(b).options, enabled=True))
    backup.launchctl(monkeypatch, 'running.txt')
    log = backup.log('interrupted.log', 'backup-2026-11-14_10-00-00.log')
    record(cfg, log=log)
    w.refresh()
    w.wait()
    assert not w.toolbar_actions['run'].isEnabled()
    w.select_backup(b.id)
    w.wait()
    assert w.toolbar_actions['run'].isEnabled()
    respond(w.run_action, 'Run Backup')
    w.run_backup()
    w.wait()
    assert b.run_now.exists()
    assert backup.calls() == []
    assert w.snapshot.status.kind.value.value == 'waiting'
    assert not w.toolbar_actions['run'].isEnabled()


def test_gui_settings_and_commands_use_background_workers(multi, monkeypatch):
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QApplication
    from pbm import service
    w, _, b = multi()
    original = service.update_backup
    called = []

    def checked(*args, **kwargs):
        assert QThread.currentThread() != QApplication.instance().thread()
        called.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(service, 'update_backup', checked)
    w.select_backup(b.id)
    w.wait()
    w.backup_list.edit(name='USB new name')
    w.wait()
    assert called
    assert isinstance(w.backup_list.worker, Background)


def test_added_backup_keeps_explicit_path_when_using_scripts_default_folder(multi, tmp_path):
    # Main has moved elsewhere. Its former built-in folder is now free for
    # another backup, whose script turn always requires an explicit folder.
    w, cfg, b = multi()
    main_folder = tmp_path / 'Main elsewhere'
    main_folder.mkdir()
    settings.save(cfg, replace(settings.read(cfg).options, destination=str(main_folder)))
    w.select_backup(b.id)
    w.wait()
    editor = w.settings.options
    editor.folder_action.runner = Volumes({"/": True})
    editor.destination_chosen(str(cfg.destination))
    assert editor.chosen().destination == str(cfg.destination)
    w.wait()
    assert settings.read(b).options.destination == str(cfg.destination)


def test_long_wrong_drive_reason_wraps_and_sidebar_never_scrolls_sideways(multi, qapp):
    from PySide6.QtCore import Qt
    w, cfg, b = multi()
    settings.save(cfg.for_backup(b), replace(settings.read(b).options, enabled=True, name='X' * 60))
    b.logs.mkdir()
    log = b.logs / 'backup-2026-11-14_17-00-00.log'
    log.write_text('Backup started: Sat Nov 14 17:00:00 AEDT 2026\n'
                   f'Destination not available: a different drive is mounted at '
                   f'{settings.read(b).options.destination}/' + 'long name ' * 30 + '\n'
                   'Backup finished: Sat Nov 14 17:00:00 AEDT 2026, exit code: 0\n')
    w.select_backup(b.id)
    w.show()
    w.wait()
    qapp.processEvents()
    assert w.dashboard.last_why.wordWrap()
    assert w.dashboard.horizontalScrollBar().maximum() == 0
    assert w.backup_list.list.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert 'X' * 60 in w.backup_list.list.item(1).toolTip()


def test_save_keeps_the_switch_and_name_set_since_the_form_loaded(multi):
    w, cfg, b = multi()
    w.select_backup(b.id)
    w.wait()
    form = w.settings.options
    form.missing_failure.setChecked(False)     # loaded while off and named USB Photos
    form.worker.wait()
    toggle = w.settings.switch
    toggle.ask = lambda parent: True
    toggle.switch.click()
    toggle.worker.wait()
    form.skip_shared.setChecked(False)         # a later change keeps the switch's state
    form.worker.wait()
    saved = settings.read(b).options
    assert saved.enabled and not saved.missing_is_failure and saved.name == 'USB Photos'
    assert not saved.skip_shared_albums


def test_menu_has_no_turn_on_or_off(multi, monkeypatch):
    w, cfg, b = multi()
    shown: list[str] = []

    class Menu:   # records the actions; never opens a real menu
        def __init__(self, parent):
            pass

        def addAction(self, text, *slot):   # noqa: N802 (Qt's name)
            shown.append(text)
            return type('Action', (), {'setEnabled': lambda self, on: None})()

        def exec(self, *where):
            pass
    monkeypatch.setattr('pbm.gui.backup_list.QMenu', Menu)
    w.backup_list.menu()
    assert shown and not any('Turn' in text for text in shown)


# --- Phase 9: what's included, metadata, albums ----------------------------------

def test_selection_and_metadata_save_to_the_selected_backups_file(multi):
    w, cfg, b = multi()
    w.select_backup(b.id)
    w.wait()
    form = w.settings.options
    pick = form.selection
    assert pick.raw_pairs.isEnabled() and pick.choose.isEnabled()
    pick.raw_pairs.setCurrentIndex(2)       # JPEG only
    pick.live.setCurrentIndex(1)            # photo only
    pick.bursts.setCurrentIndex(1)
    pick.edited_photos.setCurrentIndex(1)   # original only
    pick.album_keywords.setChecked(False)
    assert 'rewrites the sidecar' in pick.metadata_note.text()
    pick.sidecar.setChecked(False)
    assert not pick.person_keywords.isEnabled()
    form.pick_albums = lambda parent, c, chosen: ('Family', 'Trips/Japan')
    form.choose_albums()
    assert pick.photos.text() == 'Only Family, Trips/Japan'
    form.worker.wait()
    saved = settings.read(b).options
    assert (saved.raw_pairs, saved.live_videos, saved.bursts, saved.edited) == (
        'jpeg', False, 'selected', 'original')
    assert not saved.xmp_sidecar and not saved.album_keywords and saved.person_keywords
    assert saved.albums == ('Family', 'Trips/Japan') and not saved.cleanup
    main = settings.read(cfg).options      # main untouched
    assert not main.albums and main.raw_pairs == 'both' and main.xmp_sidecar


def test_cancelled_album_choice_changes_nothing(multi):
    w, cfg, b = multi()
    form = w.settings.options
    form.pick_albums = lambda parent, c, chosen: None
    form.choose_albums()
    assert not form.dirty and form.selection.photos.text() == 'All photos'


def test_an_older_script_locks_the_phase_9_controls(multi):
    w, cfg, b = multi()
    text = cfg.script.read_text().replace('REPORT_EXTENSION=csv', '')
    cfg.script.write_text(text)
    w.refresh()
    w.wait()
    pick = w.settings.options.selection
    assert pick.skip_shared.isEnabled()
    assert not pick.raw_pairs.isEnabled() and not pick.choose.isEnabled()
    assert 'Install the update first' in pick.raw_pairs.toolTip()


def test_album_picker_ticks_chosen_keeps_missing_and_filters(qapp):
    import threading

    from pbm import albums
    from pbm.gui.album_picker import AlbumPicker
    listed = albums.AlbumList((albums.Album('Family', 340), albums.Album('Trips/Japan', 12)))
    go = threading.Event()

    def slow(cfg):
        go.wait(10)
        return listed
    picker = AlbumPicker(None, config.load(), ('Gone', 'Family'), slow)
    # Reading: the spinner page; albums were chosen, so "only these" is selected.
    assert picker.pages.currentIndex() == 0 and picker.only.isChecked()
    assert not picker.ok.isEnabled() and 'Waiting' in picker.status.text()
    go.set()
    picker.worker.wait()
    qapp.processEvents()
    rows = [picker.list.item(i).text() for i in range(picker.list.count())]
    assert rows == ['Gone  ·  not found in Photos', 'Family  ·  340 items',
                    'Trips/Japan  ·  12 items']
    assert picker.ticked() == ('Gone', 'Family') and picker.ok.isEnabled()
    picker.search.setText('jap')
    assert [picker.list.item(i).isHidden() for i in range(3)] == [True, True, False]
    for i in range(2):
        picker.list.item(i).setCheckState(Qt.CheckState.Unchecked)
    assert not picker.ok.isEnabled() and picker.status.text() == 'Tick at least one album.'
    picker.list.item(2).setCheckState(Qt.CheckState.Checked)
    picker.use()
    assert picker.chosen == ('Trips/Japan',)


def test_album_picker_all_photos_is_the_default_and_saves_no_albums(qapp):
    from pbm import albums
    from pbm.gui.album_picker import AlbumPicker
    listed = albums.AlbumList((albums.Album('Family', 340),))
    picker = AlbumPicker(None, config.load(), (), lambda cfg: listed)
    assert picker.everything.isChecked() and picker.ok.isEnabled()   # no need to wait
    picker.worker.wait()
    qapp.processEvents()
    assert not picker.list.isEnabled()
    picker.only.setChecked(True)
    assert picker.list.isEnabled() and not picker.ok.isEnabled()
    picker.list.item(0).setCheckState(Qt.CheckState.Checked)
    picker.everything.setChecked(True)          # ticks kept, but not used
    assert 'Every photo' in picker.status.text()
    picker.use()
    assert picker.chosen == ()


def test_album_picker_shows_a_listing_error(qapp):
    from pbm import albums
    from pbm.gui.album_picker import AlbumPicker
    picker = AlbumPicker(None, config.load(), (), lambda cfg: albums.AlbumList(error='No access'))
    picker.worker.wait()
    qapp.processEvents()
    assert 'No access' in picker.status.text() and picker.ok.isEnabled()   # all photos
    picker.only.setChecked(True)
    assert picker.status.text() == 'No access' and not picker.ok.isEnabled()
    picker.reject()


def test_accent_picker_rethemes_saves_and_reverts_on_failure(qapp, backup, monkeypatch):
    from pbm import config, preferences
    from pbm.gui import theme
    from pbm.gui.accent_picker import AccentPicker
    path = config.preferences_path()
    assert path.name == 'preferences' and 'Application Support' not in str(path)  # a temp copy
    picker = AccentPicker(path)
    try:
        assert picker.buttons['tan'].isChecked() and len(picker.buttons) == 7
        picker.buttons['lavender'].click()
        assert theme.accent().id == 'lavender'          # at once
        picker.worker.wait()
        qapp.processEvents()
        assert preferences.read_accent(path) == 'lavender'
        shown = []
        monkeypatch.setattr('pbm.gui.accent_picker.message',
                            lambda *a: type('M', (), {'exec': lambda self: shown.append(a)})())
        monkeypatch.setattr('pbm.preferences.save_accent',
                            lambda *a: (_ for _ in ()).throw(PbmError('disk full')))
        picker.buttons['sand'].click()
        picker.worker.wait()
        qapp.processEvents()
        assert theme.accent().id == 'lavender' and picker.buttons['lavender'].isChecked()
        assert shown and 'disk full' in shown[0][2]
    finally:
        theme.set_accent('tan')


# Phase 9c: Run Backup Now for an off backup.

def test_off_backup_runs_now_after_the_first_export_question(multi, backup):
    w, cfg, b = multi()
    w.select_backup(b.id)
    w.wait()
    assert w.dashboard.status.kind.value.value == 'off'
    assert 'runs only when you press Run Backup Now' in w.dashboard.detail.text()
    assert w.dashboard.plan.text().startswith('Only with Run Backup Now while off')
    assert 'runs only when you press Run Backup Now' in w.settings.switch.text.text()
    assert w.toolbar_actions['run'].isEnabled()
    seen = respond(w.run_action, 'Cancel')
    w.run_backup()
    w.wait()
    assert seen[0][0] == "Run this backup's first export now?"
    assert 'first export can take about a day' in seen[0][1]
    box = seen[0][2]
    assert box.defaultButton() is box.button(box.StandardButton.Cancel)
    assert not b.run_now.exists() and backup.calls() == []
    respond(w.run_action, 'Run Backup')
    w.run_backup()
    w.wait()
    assert settings.read_request(cfg.for_backup(b)).backup == b.id
    assert not settings.read(b).options.enabled


def test_off_backup_with_a_success_asks_the_ordinary_question(multi):
    w, cfg, b = multi()
    b.marker.write_text('2026-11-01 00:00')
    w.select_backup(b.id)
    w.wait()
    seen = respond(w.run_action, 'Cancel')
    w.run_backup()
    w.wait()
    assert seen[0][0] == 'Run the backup now?'
    assert seen[0][1].startswith('This backup is off, so it runs this once')


def test_off_backup_waits_behind_another_run(multi, backup, monkeypatch):
    w, cfg, b = multi()
    b.marker.write_text('2026-11-01 00:00')
    backup.launchctl(monkeypatch, 'running.txt')
    record(cfg, log=backup.log('interrupted.log', 'backup-2026-11-14_10-00-00.log'))
    w.select_backup(b.id)
    w.wait()
    assert w.toolbar_actions['run'].isEnabled()
    respond(w.run_action, 'Run Backup')
    w.run_backup()
    w.wait()
    assert b.run_now.exists() and backup.calls() == []
    assert w.snapshot.status.kind.value.value == 'waiting'
    assert not w.toolbar_actions['run'].isEnabled()


def test_an_older_script_keeps_run_now_off_for_an_off_backup(multi):
    w, cfg, b = multi()
    cfg.script.write_text(cfg.script.read_text().replace('REQUESTS_RUN_WHILE_OFF=yes', ''))
    w.select_backup(b.id)
    w.refresh()
    w.wait()
    assert not w.snapshot.cfg.runs_while_off
    assert not w.toolbar_actions['run'].isEnabled()
    assert 'Install the update' in w.toolbar_actions['run'].toolTip()
    assert w.dashboard.detail.text() == 'This backup is switched off.'
    assert 'not even with Run Backup Now' in w.settings.switch.text.text()


# Phase 10: Dashboard controls never signal a real process in GUI tests.

def test_dashboard_idle_pause_resume_and_save_keep_unsaved_edits(multi):
    w, cfg, _ = multi()
    panel = w.dashboard.controls
    assert panel.stop_button.isHidden()
    assert [action.text() for action in panel.pause_menu.actions()] == list(settings.PAUSE_CHOICES)
    w.settings.options.missing_failure.setChecked(False)
    w.wait()
    panel.start('Until I resume')
    w.wait()
    assert panel.asked is None and settings.read(cfg).options.paused_until == 'resume'
    assert panel.resume_button.isVisibleTo(w.dashboard.widget())
    assert 'Paused' in w.backup_list.list.item(0).text()
    assert panel.note.text() == 'Paused until you resume'
    w.settings.options.skip_shared.setChecked(False)   # a change after the pause keeps it
    w.wait()
    assert settings.read(cfg).options.paused_until == 'resume'
    assert not settings.read(cfg).options.missing_is_failure
    assert not settings.read(cfg).options.skip_shared_albums
    # Restyling retains the controller and its worker, including its pause.
    w.restyle()
    assert w.dashboard.controls is panel
    panel.resume()
    w.wait()
    assert panel.asked is None and settings.read(cfg).options.paused_until is None
    assert not panel.pause_button.isHidden() and panel.resume_button.isHidden()


def running_controls(multi, backup, monkeypatch):
    from test_controls import StopRunner
    w, cfg, b = multi()
    path = backup.log('interrupted.log')
    record(cfg, log=path)
    backup.launchctl(monkeypatch, 'running.txt')
    w.refresh()
    w.wait()
    panel = w.dashboard.controls
    panel.runner = StopRunner(cfg)
    return w, cfg, b, panel


@pytest.mark.parametrize('choice', [None, '1 hour'])
def test_stop_and_running_pause_confirm_with_cancel_default_and_waiting_names(
        multi, backup, monkeypatch, choice):
    import time
    from PySide6.QtWidgets import QMessageBox
    w, cfg, b, panel = running_controls(multi, backup, monkeypatch)
    b.run_now.write_text(f'kind=run-again\nrequested={int(time.time())}\nbackup={b.id}\n')
    sent = []
    monkeypatch.setattr('pbm.controls.stop', lambda *args: sent.append(args))
    seen = respond(panel, 'Cancel')
    panel.start(choice)
    w.wait()
    assert len(seen) == 1
    assert seen[0][2].defaultButton() == seen[0][2].button(QMessageBox.StandardButton.Cancel)
    assert 'iCloud Drive' in seen[0][0] and 'USB Photos' in seen[0][1]
    assert not sent and settings.read(cfg).options.paused_until is None
    assert b.run_now.exists()
    seen = respond(panel, 'Stop and Pause' if choice else 'Stop Backup')
    panel.start(choice)
    w.wait()
    assert len(sent) == 1 and sent[0][0].backup_id == 'main'
    assert (settings.read(cfg).options.paused_until is not None) == (choice is not None)
    assert b.run_now.exists()


def test_stop_is_selected_backup_only_and_off_takes_precedence_over_pause(
        multi, backup, monkeypatch):
    w, cfg, b, panel = running_controls(multi, backup, monkeypatch)
    assert not panel.stop_button.isHidden()
    settings.update_pause(cfg.for_backup(b), 'Until I resume')
    w.select_backup(b.id)
    w.wait()
    assert panel.stop_button.isHidden() and panel.note.text() == 'Off'
    assert w.dashboard.badge.text() == 'Off'
    assert 'Off' in w.backup_list.list.item(1).text()
    assert 'Paused' not in w.backup_list.list.item(1).text()


def test_pause_buttons_require_installed_support(multi):
    w, cfg, _ = multi()
    cfg.script.write_text(cfg.script.read_text().replace('STOP_AND_PAUSE=yes',
                                                        'STOP_AND_PAUSE=no'))
    w.refresh()
    w.wait()
    panel = w.dashboard.controls
    assert not panel.pause_button.isEnabled()
    assert 'Install the update' in panel.note.text()


def test_stopped_dashboard_last_run_history_and_no_progress(multi, backup):
    backup.log('stopped.log')
    w, _, _ = multi()
    assert w.dashboard.badge.text() == 'Stopped'
    assert w.dashboard.result_badge.text() == 'Stopped'
    assert w.dashboard.progress_box.isHidden()
    assert 'Stopped by request' in w.dashboard.last_why.text()
    assert w.history.table.item(0, 2).text() == 'Stopped'
    assert w.dashboard.controls.stop_button.isHidden()



def test_running_pause_reports_if_stop_was_requested_but_saving_fails(multi, monkeypatch):
    from pbm import active, controls
    from pbm.gui.backup_controls import apply
    w, cfg, _ = multi()
    sent = []
    checked = controls.StopCheck(active.Record('main', 123, cfg.logs / 'unused.log', 1))
    monkeypatch.setattr('pbm.controls.stop', lambda *args: sent.append(args))

    def cannot_save(*args):
        raise PbmError('settings folder is read-only')
    monkeypatch.setattr('pbm.settings.update_pause', cannot_save)
    with pytest.raises(PbmError, match='Stop was requested, but the pause could not be saved'):
        apply(cfg, '1 hour', checked, lambda *a: None)
    assert len(sent) == 1


def test_app_settings_offers_removed_backups_until_deleted(multi):
    w, cfg, b = multi()
    removed = w.app_settings.view.removed
    assert removed.isHidden()
    settings.save(cfg.for_backup(b), replace(settings.read(b).options, removed=True))
    cfg.lock.touch()
    w.app_settings.present()
    removed.worker.wait()
    assert not removed.isHidden() and [r.name for r in removed.found] == ['USB Photos']
    respond(removed, 'Cancel')
    removed.delete(removed.found[0])
    assert not settings.read(b).deleted
    respond(removed, DELETE_RECORDS)
    removed.delete(removed.found[0])
    removed.worker.wait()
    removed.worker.wait()
    assert settings.read(b).deleted and removed.found == [] and removed.isHidden()


@pytest.mark.parametrize('appearance', ['light', 'dark'])
def test_remove_questions_and_removed_list_screenshots(multi, monkeypatch, qapp, appearance):
    # Captured only with PBM_REMOVE_SCREENSHOTS set to a folder; always checks the texts.
    import os

    from PySide6.QtCore import QTimer

    from pbm.gui import theme
    out = os.environ.get('PBM_REMOVE_SCREENSHOTS')

    def grab(widget, scene):
        if out:
            qapp.processEvents()
            assert widget.grab().save(f'{out}/{appearance}-{scene}.png')

    def answer(owner, scene, button='Cancel'):
        seen = []

        def click():
            box = owner.asked
            if box is None:
                QTimer.singleShot(10, click)
                return
            seen.append(box.informativeText())
            grab(box, scene)
            next(b for b in box.buttons() if b.text().replace('&', '') == button).click()
        QTimer.singleShot(10, click)
        return seen

    with monkeypatch.context() as colours:
        colours.setattr(theme, 'is_dark', lambda: appearance == 'dark')
        w, cfg, b = multi()
        w.show()
        w.select_backup(b.id)
        w.wait()
        seen = answer(w.backup_list, 'remove-photos')
        w.backup_list.remove()
        assert 'full re-export' in seen[0] and not settings.read(b).options.removed
        settings.save(cfg.for_backup(b), replace(settings.read(b).options, removed=True))
        w.app_settings.present()
        removed = w.app_settings.view.removed
        removed.worker.wait()
        w.app_settings.view.ensureWidgetVisible(removed)
        grab(w.app_settings, 'removed-backups')
        seen = answer(removed, 'delete-removed')
        removed.delete(removed.found[0])
        assert 'can’t be brought back' in seen[0]
        w.app_settings.close()
