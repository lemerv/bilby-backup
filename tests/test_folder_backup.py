"""Folder safety through the repository script, isolated homes and a copier stand-in."""
from dataclasses import replace
import time
from datetime import datetime
from pathlib import Path

import pytest

from pbm import config, controls, folders, service, settings
from pbm.core import PbmError
from test_backup_script import REQUEST_NOW, request_text, run_script
from test_multiple_script import extra

FAKE_RSYNC = Path(__file__).parent / 'fixtures/fake-rsync'


def prepare(tmp_path, source_files=8, mirror_files=10, removals=2, keep='yes', stop=None):
    # The removal stop applies only with keep='no' (user, 2026-12-22).
    source = tmp_path / 'Source'
    source.mkdir()
    for n in range(source_files):
        (source / ('.state.json' if n == 0 else f'f{n}.txt')).write_text('source')
    other = f'kind=folder\nsource={source}\nkeep_removed={keep}\n'
    if stop is not None:
        other += f'removal_stop={stop}\n'
    state, destination = extra(tmp_path, other=other)
    mirror = destination / source.name
    mirror.mkdir()
    for n in range(mirror_files):
        (mirror / ('.state.json' if n == 0 else f'f{n}.txt')).write_text('old copy')
    stub = tmp_path / 'stub'
    stub.mkdir()
    lines = ''.join(f'PBM_FILE|*deleting  |0|gone{n}.txt\n' for n in range(removals))
    lines += 'PBM_FILE|>f.st......|6|.state.json\nNumber of regular files transferred: 1\n'
    (stub / 'folder-dry.stdout').write_text(lines)
    (stub / 'folder-copy.stdout').write_text('PBM_FILE|>f.st......|6|.state.json\n'
                                            'Number of regular files transferred: 1\n')
    return state, source, destination, mirror, stub


def execute(tmp_path, **kwargs):
    result, _, _, _ = run_script(tmp_path, raw=b'enabled=no\n', now=REQUEST_NOW,
                                  folder_rsync=FAKE_RSYNC, **kwargs)
    logs = sorted((tmp_path / 'home/Library/Logs/Bilby Backup/b2').glob('*.log'))
    return result, logs[-1].read_text() if logs else ''


def test_cleanup_setting_has_no_effect_on_folder_backups(tmp_path):
    state, _, _, _, stub = prepare(tmp_path, removals=0)
    options = state / 'backup-settings'
    with options.open('a') as stream:
        stream.write('cleanup=yes\n')
    result, text = execute(tmp_path)
    assert result.returncode == 0 and 'Folder summary:' in text
    assert 'Clean-up list' not in text and not (stub / 'args.1').exists()
    assert not list((tmp_path / 'home/Library/Logs/Bilby Backup').rglob('*.cleanup*'))


def test_removal_brake_writes_no_copy_and_no_marker(tmp_path):
    state, source, _, mirror, stub = prepare(tmp_path, keep='no')
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    result, log = execute(tmp_path)
    assert result.returncode == 0
    assert 'Folder brake: removals=2 mirror=10 limit=10' in log
    assert not (state / 'last-successful-backup').exists()
    assert (stub / 'rsync-calls').read_text().strip() == '1'
    assert {p.name: p.read_bytes() for p in source.iterdir()} == before
    assert (mirror / '.state.json').read_text() == 'old copy'


@pytest.mark.parametrize('source_files,mirror_files,removals,brake', [
    (9, 10, 1, False), (0, 10, 0, True), (8, 0, 0, False), (10, 10, 0, False),
])
def test_threshold_empty_source_first_copy_and_edits(tmp_path, source_files,
                                                   mirror_files, removals, brake):
    state, source, destination, _, stub = prepare(tmp_path, source_files, mirror_files, removals,
                                                  keep='no')
    result, log = execute(tmp_path)
    assert result.returncode == 0
    assert ('Folder brake:' in log) == brake
    assert (state / 'last-successful-backup').exists() is not brake
    if not brake:
        args = (stub / 'rsync-args.2').read_text().splitlines()
        assert args[-2:] == [str(source) + '/', str(destination / source.name) + '/']
        assert '--whole-file' in args and '--progress' in args
        assert '--delete' in args and not any(arg.startswith('--backup') for arg in args)
        assert not any(arg in args for arg in ('--inplace', '--remove-source-files'))


@pytest.mark.parametrize('deleted', [0, 2])
def test_summary_counts_the_copys_deletions_not_the_preview(tmp_path, deleted):
    # The source can change between preview and copy; History shows what was done.
    _, _, _, _, stub = prepare(tmp_path, 9, 10, 1)
    (stub / 'folder-copy.stdout').write_text(
        ''.join(f'PBM_FILE|*deleting  |0|gone{n}.txt\n' for n in range(deleted))
        + 'PBM_FILE|*deleting  |0|folder/\n'
        'PBM_FILE|>f.st......|6|.state.json\nNumber of regular files transferred: 1\n')
    result, log = execute(tmp_path)
    assert result.returncode == 0
    assert 'Folder preview: removals=1 ' in log
    assert f'Folder summary: copied=0 updated=1 removed={deleted} ' in log


def test_removal_brake_logs_once_a_day_unless_requested(tmp_path):
    state, _, _, _, stub = prepare(tmp_path, keep='no')
    logs = tmp_path / 'home/Library/Logs/Bilby Backup/b2'
    _, log = execute(tmp_path)
    assert 'Folder brake:' in log
    assert (state / 'destination-unavailable').read_text() == '2026-11-14 brake\n'
    # A later scheduled check the same day: no new log, no preview.
    result, _ = execute(tmp_path)
    assert result.returncode == 0
    assert len(list(logs.glob('*.log'))) == 1
    assert (stub / 'rsync-calls').read_text().strip() == '1'
    # Run Backup Now always previews again and logs the stop.
    (state / 'run-now').write_text(request_text() + 'backup=b2\n')
    _, log = execute(tmp_path)
    assert 'Folder brake:' in log and 'Requested: Run Backup Now' in log
    assert (stub / 'rsync-calls').read_text().strip() == '2'
    assert not (state / 'last-successful-backup').exists()


def test_brake_day_record_does_not_silence_a_missing_destination(tmp_path):
    state, _, destination, _, _ = prepare(tmp_path)
    (state / 'destination-unavailable').write_text('2026-11-14 brake\n')
    for path in sorted(destination.rglob('*'), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    destination.rmdir()
    _, log = execute(tmp_path)
    assert 'Destination not available:' in log


def test_source_and_destination_drive_checks_leave_no_temporary_files(tmp_path):
    state, _, _, _, _ = prepare(tmp_path)
    with (state / 'backup-settings').open('a') as stream:
        stream.write('volume_uuid=SAME-UUID\nsource_uuid=SAME-UUID\n')
    made = tmp_path / 'temporaries'
    _, log = execute(tmp_path, disk_uuid='SAME-UUID', temporaries=made)
    assert 'not available' not in log and 'Folder preview:' in log
    paths = made.read_text().split()
    assert sum('bilby-backup-uuid' in path for path in paths) >= 2
    assert [path for path in paths if Path(path).exists()] == []


def test_override_is_one_requested_run_and_then_expires(tmp_path):
    state, _, _, _, stub = prepare(tmp_path, keep='no')
    (state / 'run-now').write_text(request_text() + 'backup=b2\nallow_removals=yes\n'
                                   'keep_removed=no\n')
    result, log = execute(tmp_path)
    assert result.returncode == 0
    assert 'Allowed removals: this requested run only' in log
    assert 'Folder copy started' in log
    assert not (state / 'run-now').exists()
    (state / 'last-successful-backup').unlink()
    (stub / 'rsync-calls').unlink()
    result, log = execute(tmp_path)
    assert 'Folder brake:' in log and not (state / 'last-successful-backup').exists()


@pytest.mark.parametrize('confirmed', ['', 'keep_removed=yes\n', 'keep_removed=maybe\n'])
def test_override_only_applies_in_the_confirmed_retention_mode(tmp_path, confirmed):
    # Settings are read when the run starts; a queued override confirmed for
    # another mode, or one that names none, must not bypass the removal stop.
    state, source, _, mirror, stub = prepare(tmp_path, keep='no')
    (state / 'run-now').write_text(request_text() + 'backup=b2\nallow_removals=yes\n' + confirmed)
    result, log = execute(tmp_path)
    assert result.returncode == 0
    mode = confirmed.removeprefix('keep_removed=').strip()
    mode = mode if mode in ('yes', 'no') else 'unknown'
    assert (f'Allowed removals ignored: confirmed with keep_removed={mode}, '
            'now keep_removed=no') in log
    assert 'Folder brake: removals=2 mirror=10 limit=10' in log
    assert 'Allowed removals:' not in log.replace('Allowed removals ignored:', '')
    assert 'Folder copy started' not in log
    assert (stub / 'rsync-calls').read_text().strip() == '1'
    assert (mirror / '.state.json').read_text() == 'old copy'
    assert not (state / 'last-successful-backup').exists()


def test_override_in_exact_mirror_mode_needs_that_mode_confirmed(tmp_path):
    state, _, _, _, stub = prepare(tmp_path, keep='no')
    (state / 'run-now').write_text(request_text() + 'backup=b2\nallow_removals=yes\n'
                                   'keep_removed=no\n')
    _, log = execute(tmp_path)
    assert 'Allowed removals: this requested run only' in log and 'ignored' not in log
    assert 'Folder copy started' in log
    copy = (stub / 'rsync-args.2').read_text().splitlines()
    assert '--delete' in copy and not any(arg.startswith('--backup') for arg in copy)


def test_expired_override_does_not_allow_removals(tmp_path):
    state, _, _, _, _ = prepare(tmp_path, keep='no')
    (state / 'run-now').write_text('kind=run-again\nrequested=1\nbackup=b2\nallow_removals=yes\n')
    _, log = execute(tmp_path)
    assert 'Folder brake:' in log and 'Allowed removals:' not in log


@pytest.mark.parametrize('source_files,removals', [(8, 2), (0, 0)])
def test_keeping_removed_files_never_stops(tmp_path, source_files, removals):
    # Removed keeps whatever goes, so there's nothing to ask (user, 2026-12-22).
    state, source, destination, _, stub = prepare(tmp_path, source_files, 10, removals)
    _, log = execute(tmp_path)
    assert 'Folder brake:' not in log and 'Folder copy started' in log
    args = (stub / 'rsync-args.2').read_text().splitlines()
    assert f'--backup-dir={destination}/Removed/2026-11-14 10-00' in args
    assert (state / 'last-successful-backup').exists()


@pytest.mark.parametrize('stop,source_files,removals,brake', [
    ('5', 9, 1, True), ('15', 9, 1, False), ('20', 8, 2, False), ('15', 8, 2, True),
    ('never', 8, 2, False), ('never', 0, 0, False), ('95', 0, 0, True), ('bad', 8, 2, True),
])
def test_removal_stop_uses_the_chosen_share(tmp_path, stop, source_files, removals, brake):
    # More than the chosen share of the mirror's 10 files; never, not even when the
    # source is empty. A bad value keeps the default 10%.
    state, _, _, _, _ = prepare(tmp_path, source_files, 10, removals, keep='no', stop=stop)
    _, log = execute(tmp_path)
    assert ('Folder brake:' in log) is brake
    limit = '10' if stop == 'bad' else stop
    assert f', removal_stop={limit}, ' in log
    if brake:
        assert f'Folder brake: removals={removals} mirror=10 limit={limit}' in log
    assert (state / 'last-successful-backup').exists() is not brake


def test_missing_source_logs_once_without_marker(tmp_path):
    state, source, _, _, stub = prepare(tmp_path)
    for p in source.iterdir():
        p.unlink()
    source.rmdir()
    _, first = execute(tmp_path)
    assert 'Source not available:' in first
    execute(tmp_path)
    assert len(list((tmp_path / 'home/Library/Logs/Bilby Backup/b2').glob('*.log'))) == 1
    assert not (state / 'last-successful-backup').exists()
    assert not (stub / 'rsync-calls').exists()


def test_wrong_source_drive_uses_device_and_skips_copy(tmp_path):
    state, _, _, _, stub = prepare(tmp_path)
    with (state / 'backup-settings').open('a') as stream:
        stream.write('source_uuid=EXPECTED-UUID\n')
    _, log = execute(tmp_path, disk_uuid='DIFFERENT-UUID')
    assert 'Source not available:' in log
    assert not (stub / 'rsync-calls').exists()
    assert not (state / 'last-successful-backup').exists()


def test_removed_destination_overlap_is_checked_in_script(tmp_path):
    _, source, _, _, stub = prepare(tmp_path)
    extra(tmp_path, 'b3', removed=True, destination=source / 'retained',
          other=f'kind=folder\nsource={tmp_path}/elsewhere\n')
    result, log = execute(tmp_path)
    assert result.returncode == 1 and 'must not overlap' in log
    assert not (stub / 'rsync-calls').exists()


def test_a_deleted_backups_record_no_longer_overlaps_in_script(tmp_path):
    # 2026-12-15: a deleted backup keeps only its id record, with no destination.
    _, source, _, _, stub = prepare(tmp_path, removals=0)
    state, _ = extra(tmp_path, 'b3', removed=True, destination=source / 'retained',
                     other=f'kind=folder\nsource={tmp_path}/elsewhere\n')
    (state / 'backup-settings').write_bytes(settings.DELETED_RECORD)
    result, log = execute(tmp_path)
    assert result.returncode == 0 and 'Folder summary:' in log
    assert (stub / 'rsync-calls').exists()
    assert 'b3' not in result.stderr


@pytest.mark.parametrize('removed', [False, True])
def test_source_may_contain_a_photos_export_in_script(tmp_path, removed):
    # Agreed 2026-12-02: e.g. a projects folder holding a Photos export.
    _, source, _, _, stub = prepare(tmp_path, removals=0)
    export = source / 'Scans'
    export.mkdir()
    extra(tmp_path, 'b3', removed=removed, destination=export)
    result, log = execute(tmp_path)
    assert result.returncode == 0 and 'Folder summary:' in log
    assert (stub / 'rsync-calls').exists()


@pytest.mark.parametrize('where', ['same', 'source inside'])
def test_source_at_or_inside_a_photos_export_is_refused_in_script(tmp_path, where):
    _, source, _, _, stub = prepare(tmp_path)
    extra(tmp_path, 'b3', destination=source if where == 'same' else tmp_path)
    result, log = execute(tmp_path)
    assert result.returncode == 1 and 'must not overlap' in log
    assert not (stub / 'rsync-calls').exists()


def test_free_space_before_first_icloud_copy(tmp_path):
    state, source, _, mirror, stub = prepare(tmp_path, mirror_files=0, removals=0)
    # A sparse 1 TiB file proves the size check without consuming that space.
    with (source / 'large-sparse').open('wb') as stream:
        stream.truncate(1024 ** 4)
    destination = tmp_path / 'Library/Mobile Documents/com~apple~CloudDocs/pbm-test'
    destination.mkdir(parents=True)
    with (state / 'backup-settings').open('a') as stream:
        stream.write(f'destination={destination}\n')
    result, log = execute(tmp_path)
    assert result.returncode == 1 and 'Not enough free space' in log
    assert not (stub / 'rsync-calls').exists()
    assert not (state / 'last-successful-backup').exists()
    assert mirror.is_dir()


def test_preview_failure_never_runs_real_copy(tmp_path):
    state, _, _, _, stub = prepare(tmp_path)
    (stub / 'folder-dry.code').write_text('23')
    result, log = execute(tmp_path)
    assert result.returncode == 1 and 'exit code: 23' in log
    assert not (state / 'last-successful-backup').exists()
    # A finished folder failure counts towards this period's retries too.
    assert (state / 'failed-attempts').read_text() == f'{REQUEST_NOW}\n'
    assert (stub / 'rsync-calls').read_text().strip() == '1'


@pytest.mark.parametrize('mode', ['dry', 'copy'])
def test_missing_rsync_summary_never_writes_success(tmp_path, mode):
    state, _, _, _, stub = prepare(tmp_path, removals=0)
    (stub / f'folder-{mode}.stdout').write_text('')
    result, log = execute(tmp_path)
    assert result.returncode == 1 and 'summary not found' in log
    assert not (state / 'last-successful-backup').exists()


def test_overlap_is_rechecked_before_any_copy(tmp_path):
    state, source, _, _, stub = prepare(tmp_path)
    destination = source / 'backup'
    destination.mkdir()
    with (state / 'backup-settings').open('a') as stream:
        stream.write(f'destination={destination}\n')
    result, log = execute(tmp_path)
    assert result.returncode == 1 and 'must not overlap' in log
    assert not (stub / 'rsync-calls').exists()


def test_no_overwrite_of_existing_removed_run(tmp_path):
    state, _, destination, _, stub = prepare(tmp_path)
    archive = destination / 'Removed/2026-11-14 10-00'
    archive.mkdir(parents=True)
    saved = archive / '.state.json'
    saved.write_text('kept forever')
    _, log = execute(tmp_path)
    assert 'Folder warning:' in log and saved.read_text() == 'kept forever'
    assert not (stub / 'rsync-calls').exists()
    assert not (state / 'last-successful-backup').exists()


@pytest.mark.parametrize('keep_removed', ['yes', 'no'])
def test_preview_and_copy_share_flags_for_the_selected_mode(tmp_path, keep_removed):
    state, _, destination, _, stub = prepare(tmp_path, removals=0, keep=keep_removed)
    result, log = execute(tmp_path)
    assert result.returncode == 0
    assert f'start_hour=0, keep_removed={keep_removed}, removal_stop=10, destination=' in log
    assert ('Folder mode: exact mirror' in log) is (keep_removed == 'no')
    dry = (stub / 'rsync-args.1').read_text().splitlines()
    copy = (stub / 'rsync-args.2').read_text().splitlines()
    assert '--dry-run' in dry and '--progress' in copy
    assert [arg for arg in dry if arg != '--dry-run'] == [
        arg for arg in copy if arg != '--progress']
    expected = ['-a', '--acls', '--xattrs', '--whole-file', '--delete']
    if keep_removed == 'yes':
        expected[4:4] = ['--backup']
        expected.append(f'--backup-dir={destination}/Removed/2026-11-14 10-00')
    expected += ['--itemize-changes', '--stats']
    assert copy[:len(expected)] == expected


def test_exact_mirror_ignores_archive_collision_but_checks_removed_symlink(tmp_path):
    state, _, destination, _, stub = prepare(tmp_path, removals=0)
    archive = destination / 'Removed/2026-11-14 10-00'
    archive.mkdir(parents=True)
    saved = archive / 'kept'
    saved.write_text('old archive')
    with (state / 'backup-settings').open('a') as stream:
        stream.write('keep_removed=no\n')
    _, log = execute(tmp_path)
    assert 'Folder copy started' in log and 'An archive already exists' not in log
    assert saved.read_text() == 'old archive'
    moved = destination / 'Old archive'
    archive.parent.rename(moved)
    archive.parent.symlink_to(moved, target_is_directory=True)
    (state / 'run-now').write_text(request_text() + 'backup=b2\n')
    result, log = execute(tmp_path)
    assert result.returncode == 1
    assert 'The mirror and Removed folder must not be symbolic links' in log
    assert (stub / 'rsync-calls').read_text().strip() == '2'


def test_keep_removed_resets_between_folder_backups_in_one_pass(tmp_path):
    state, _, _, _, stub = prepare(tmp_path, removals=0)
    with (state / 'backup-settings').open('a') as stream:
        stream.write('keep_removed=no\n')
    for identifier, setting in [('b3', ''), ('b4', 'keep_removed=invalid\n')]:
        source = tmp_path / f'Source-{identifier}'
        source.mkdir()
        extra(tmp_path, identifier, other=f'kind=folder\nsource={source}\n{setting}')
    result, _ = execute(tmp_path)
    assert result.returncode == 0
    log_root = tmp_path / 'home/Library/Logs/Bilby Backup'
    for index, identifier, mode in [(1, 'b2', 'no'), (3, 'b3', 'yes'), (5, 'b4', 'yes')]:
        log = next((log_root / identifier).glob('*.log')).read_text()
        assert f'keep_removed={mode}' in log
        for call in (index, index + 1):
            args = (stub / f'rsync-args.{call}').read_text().splitlines()
            assert ('--backup' in args) is (mode == 'yes')


def test_stop_ends_folder_child_without_success(tmp_path):
    state, _, _, _, stub = prepare(tmp_path, removals=0)
    (stub / 'folder-sleep').touch()
    _, log = execute(tmp_path, stop_when='folder-ready')
    assert 'Backup stopped:' in log and 'Backup finished:' not in log
    assert not (state / 'last-successful-backup').exists()
    assert not (state / 'failed-attempts').exists()   # a stop is not a failed attempt
    assert not (state.parent.parent / 'active').exists()


def test_folder_settings_round_trip_capability_and_main_protection(tmp_path):
    cfg = config.load()
    options = settings.Options(kind='folder', source=str(tmp_path / '.hidden'),
                               source_uuid='AB-CD', destination=str(tmp_path / 'destination'))
    with pytest.raises(PbmError, match='added backup'):
        settings.save(cfg, options)
    backup = settings.create_backup(cfg, options)
    assert settings.read(backup).options == replace(options, enabled=False)
    assert settings.parse(b'').options.kind == 'photos'
    assert settings.effective(cfg, options).kind == 'photos'   # main is always Photos
    assert settings.read(backup).options.source == str(tmp_path / '.hidden')


def test_inventory_includes_hidden_files_without_following_symlinks(tmp_path):
    source = tmp_path / 'Source'
    source.mkdir()
    (source / '.state.json').write_text('{}')
    (source / '.hidden').mkdir()
    (source / '.hidden/data').write_text('abc')
    (source / '.DS_Store').write_text('excluded')
    (source / 'loop').symlink_to(source, target_is_directory=True)
    assert folders.inventory(source).files == 3
    assert folders.overlaps(source / 'loop', source)


def test_same_place_rule_distinguishes_local_and_icloud():
    assert folders.same_place(('internal', ''), ('internal', ''))
    assert folders.same_place(('external', 'A'), ('external', 'A'))
    assert not folders.same_place(('external', 'A'), ('external', 'B'))
    assert not folders.same_place(('internal', ''), ('icloud', ''))


def test_control_override_is_an_explicit_atomic_one_run_field(backup, monkeypatch, tmp_path):
    backup.launchctl(monkeypatch, 'idle.txt')
    cfg = config.load()
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    cfg = config.load()
    options = settings.Options(kind='folder', source=str(tmp_path / 'Source'),
                               destination=str(tmp_path / 'Copies'))
    item = settings.create_backup(cfg, options)
    cfg = cfg.for_backup(item)
    settings.save(cfg, replace(settings.read(item).options, enabled=True, keep_removed=False))
    cfg.logs.mkdir(parents=True)
    log = cfg.logs / 'backup-2026-11-15_20-00-00.log'
    log.write_text('Folder brake: removals=3 mirror=10 limit=10\n'
                   'Backup finished: Sun Nov 15 20:00:00 AEDT 2026, exit code: 0\n')
    now = datetime(2026, 11, 15, 20)
    assert 'permanently delete' in controls.preflight(cfg, now=now).confirm
    assert controls.preflight(cfg, now=now).removal_limit == 10
    controls.kickstart(cfg, confirm_skip=True, allow_removals=True, now=now)
    request = settings.read_request(cfg, now.timestamp())
    assert request is not None and request.allow_removals
    assert cfg.run_now.read_text().endswith('allow_removals=yes\nkeep_removed=no\n')
    controls.kickstart(cfg, confirm_skip=True, now=now)
    assert 'allow_removals' not in cfg.run_now.read_text()
    with pytest.raises(PbmError, match='removal setting changed'):
        controls.kickstart(cfg, confirm_skip=True, allow_removals=True,
                           confirmed_keep_removed=True, now=now)
    assert 'allow_removals' not in cfg.run_now.read_text()
    # Settings that wouldn't stop now (keeping removed files, or never) ask nothing.
    for keep, stop in ((True, 10), (False, None)):
        settings.save(cfg, replace(settings.read(cfg).options, keep_removed=keep,
                                   removal_stop=stop))
        assert controls.preflight(cfg, now=now).removals is None
        with pytest.raises(PbmError, match='warning changed'):
            controls.kickstart(cfg, confirm_skip=True, allow_removals=True, now=now)
    settings.save(cfg, replace(settings.read(cfg).options, removal_stop=10))
    log.write_text('Backup finished: Sun Nov 15 20:00:00 AEDT 2026, exit code: 0\n')
    with pytest.raises(PbmError, match='warning changed'):
        controls.kickstart(cfg, confirm_skip=True, allow_removals=True, now=now)


def test_retention_stays_on_while_a_confirmed_override_waits(backup, tmp_path):
    cfg = config.load()
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    cfg = config.load()
    item = settings.create_backup(cfg, settings.Options(
        kind='folder', source=str(tmp_path / 'Source'), destination=str(tmp_path / 'Copies')))
    cfg = cfg.for_backup(item)
    kept = settings.read(cfg)
    assert kept.options.keep_removed
    # Queued two hours ago behind a long export: the script still honours it.
    queued = int(time.time()) - 7200
    cfg.run_now.write_text(f'kind=run-again\nrequested={queued}\nbackup={item.id}\n'
                           'allow_removals=yes\n')
    with pytest.raises(PbmError, match='allows removals once is waiting'):
        service.save_backup_options(cfg, replace(kept.options, keep_removed=False))
    assert settings.read(cfg).raw == kept.raw
    other = replace(kept.options, frequency='weekly')
    assert service.save_backup_options(cfg, other).options.frequency == 'weekly'
    cfg.run_now.write_text(f'kind=run-again\nrequested={queued}\nbackup={item.id}\n')
    saved = service.save_backup_options(cfg, replace(other, keep_removed=False))
    assert not saved.options.keep_removed
    cfg.run_now.write_text(f'kind=run-again\nrequested={queued}\nbackup={item.id}\n'
                           'allow_removals=yes\n')
    assert service.save_backup_options(cfg, replace(other, keep_removed=True)).options.keep_removed


def test_source_chooser_rejects_network_and_resolved_overlap(tmp_path, monkeypatch):
    cfg = config.load()
    source = tmp_path / 'Source'
    source.mkdir()
    monkeypatch.setattr(service, 'volume_info', lambda *a: ('network', ''))
    assert 'Network shares' in service.source_check(cfg, str(source)).problem
    monkeypatch.setattr(service, 'volume_info', lambda *a: ('internal', ''))
    alias = tmp_path / 'alias'
    alias.symlink_to(source, target_is_directory=True)
    result = service.source_check(cfg, str(source), str(alias / 'backup'))
    assert result.problem and 'must not contain' in result.problem


def test_folder_backup_tidies_its_own_old_logs(tmp_path):
    from test_backup_script import days, make_logs
    prepare(tmp_path)
    logs = tmp_path / 'home/Library/Logs/Bilby Backup'
    mains = make_logs(logs, days('2026-01-01', 40))
    old = make_logs(logs / 'b2', days('2026-01-01', 40))
    result, log = execute(tmp_path)
    assert result.returncode == 0
    remaining = sorted((logs / 'b2').glob('backup-*.log'))
    assert len(remaining) == 30 and remaining[0] == old[11]
    assert all(path.exists() for path in mains)   # main's own run never ran here
    assert 'Tidied: 0 leftover reports compressed, 11 logs from before 2026-08-16 removed' in log
