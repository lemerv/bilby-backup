"""The single pass, with stub exports and temporary homes."""
import shlex

import pytest

from test_backup_script import (DEST, REQUEST_NOW, REQUEST_SECONDS, SUMMARY, request_text,
                                STOP_HOOK, assert_stub_children_gone, run_script)


def extra(root, identifier='b2', *, enabled=True, removed=False, marker=None, request=None,
          destination=None, other=''):
    home = root / 'home'
    state = home / 'Library/Application Support/Bilby Backup/backups' / identifier
    state.mkdir(parents=True, exist_ok=True)
    folder = destination or root / f'export-{identifier}'
    if destination is None:
        folder.mkdir(exist_ok=True)
    (state / 'backup-settings').write_text(
        f'name=Backup {identifier}\nenabled={"yes" if enabled else "no"}\n'
        f'removed={"yes" if removed else "no"}\ndestination={folder}\n{other}')
    if marker:
        (state / 'last-successful-backup').write_text(marker)
    if request:
        (state / 'run-now').write_text(request + f'backup={identifier}\n')
    return state, folder


def called(root, n):
    return (root / 'stub' / f'args.{n}').read_text().splitlines()


def test_main_migration_uses_identical_command_and_paths(tmp_path):
    _, _, args, state = run_script(tmp_path)
    logs = tmp_path / 'home/Library/Logs/Bilby Backup'
    report = str(next(logs.glob('backup-*.log')).with_suffix('.csv'))
    # Phase 9: the same options as before (the sidecar ones now from settings,
    # in a new order), plus the report beside the log.
    assert args == ['export', str(tmp_path / 'home' / DEST), '--exportdb',
                    str(state / 'export.db'), '--filename',
                    '{created.strftime,%Y-%m-%d_%H-%M-%S}_{original_name}', '--update',
                    '--ignore-signature', '--download-missing', '--use-photokit', '--not-hidden',
                    '--sidecar', 'xmp', '--album-keyword', '--person-keyword',
                    '--keyword-template', '{favorite?Favourite,}', '--not-shared', '--report',
                    report,
                    '--export-by-date', '--touch-file', '--verbose']
    assert not (state / 'backups/main').exists()
    assert not (state / 'active').exists()
    header = next(logs.glob('backup-*.log')).read_text().splitlines()
    assert header[1] == 'Backup: main iCloud Drive'


def test_one_failure_does_not_stop_another_and_results_stay_separate(tmp_path):
    b, folder = extra(tmp_path, marker='2026-11-13 00:00')
    result, _, _, main = run_script(tmp_path, now=REQUEST_NOW,
                                    passes=[('Processed: 3 photos, missing: 0, error: 1', 0),
                                            (SUMMARY, 0)])
    assert result.returncode == 1
    # b2 has a previous success, so goes before main's first export.
    assert called(tmp_path, 1)[1] == str(folder)
    assert b.joinpath('last-successful-backup').read_text() == '2026-11-13 00:00'
    assert main.joinpath('last-successful-backup').read_text() == REQUEST_NOW + '\n'
    logs = tmp_path / 'home/Library/Logs/Bilby Backup/b2'
    assert 'exit code: 1' in next(logs.glob('*')).read_text()


def test_unplugged_backup_does_not_stop_another_and_absence_is_per_backup(tmp_path):
    b, _ = extra(tmp_path, destination=tmp_path / 'unplugged')
    result, _, _, main = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0
    assert main.joinpath('last-successful-backup').exists()
    assert b.joinpath('destination-unavailable').read_text() == '2026-11-14\n'
    assert not b.joinpath('last-successful-backup').exists()
    assert not main.joinpath('destination-unavailable').exists()


def test_order_requested_then_success_then_first_export_by_id(tmp_path):
    _, folder2 = extra(tmp_path, 'b2', marker='2026-11-13')
    _, folder3 = extra(tmp_path, 'b3', request=request_text())
    _, folder4 = extra(tmp_path, 'b4')
    result, _, _, _ = run_script(tmp_path, now=REQUEST_NOW, passes=[(SUMMARY, 0)] * 4)
    assert result.returncode == 0
    assert [called(tmp_path, n)[1] for n in range(1, 5)] == [
        str(folder3), str(folder2), str(folder4), str(tmp_path / 'home' / DEST)]


def test_queued_request_survives_long_export_and_runs_once(tmp_path):
    b, folder = extra(tmp_path, marker='2026-11-14 08:00')
    # b2 checks and skips first. Main writes b2's request during its export.
    target = shlex.quote(str(b / 'run-now'))
    hook = (f'if [ "$1" = 1 ]; then\n'
            f"printf 'kind=run-again\\nrequested={REQUEST_SECONDS}\\nbackup=b2\\n' > {target}\nfi")
    result, _, _, _ = run_script(tmp_path, now=REQUEST_NOW, hook=hook,
                                 passes=[(SUMMARY, 0)] * 2)
    assert result.returncode == 0
    assert called(tmp_path, 2)[1] == str(folder)
    assert not (tmp_path / 'stub/args.3').exists()
    assert not b.joinpath('run-now').exists()


def test_repeated_requests_are_bounded_and_consumed(tmp_path):
    b, _ = extra(tmp_path, marker='2026-11-14 08:00')
    target = shlex.quote(str(b / "run-now"))
    hook = f"printf 'kind=run-again\\nrequested={REQUEST_SECONDS}\\nbackup=b2\\n' > {target}"
    run_script(tmp_path, now=REQUEST_NOW, hook=hook, passes=[(SUMMARY, 0)] * 4)
    assert (tmp_path / 'stub/calls').read_text().strip() == '2'
    assert not b.joinpath('run-now').exists()


def test_old_request_does_not_run_again_and_midpass_settings_apply(tmp_path):
    b, folder = extra(tmp_path, marker='2026-11-14 08:00',
                       request=request_text(REQUEST_SECONDS - 901))
    run_script(tmp_path, now=REQUEST_NOW)
    assert not (tmp_path / 'stub/args.2').exists()
    assert not b.joinpath('run-now').exists()
    # main has a marker now. On a later pass it runs before new b3, and edits
    # b3's options while it exports. The turn must read those new settings.
    c, _ = extra(tmp_path, 'b3')
    target = shlex.quote(str(c / 'backup-settings'))
    hook = f'if [ "$1" = 1 ]; then echo skip_shared_albums=no >> {target}; fi'
    run_script(tmp_path, now='2026-11-15 10:00', hook=hook, passes=[(SUMMARY, 0)] * 3)
    assert '--not-shared' not in called(tmp_path, 3)
    assert called(tmp_path, 1)[1] == str(folder)


def test_off_removed_bad_ids_and_nonregular_settings_are_skipped(tmp_path):
    off, _ = extra(tmp_path, 'b2', enabled=False)
    removed, _ = extra(tmp_path, 'b3', removed=True, request=request_text())
    extra(tmp_path, 'BAD')
    b, _ = extra(tmp_path, 'b4')
    b.joinpath('backup-settings').unlink()
    b.joinpath('backup-settings').mkdir()
    result, _, _, _ = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0
    assert 'WARNING: Skipping invalid backup id: BAD' in result.stderr
    assert 'WARNING: Skipping backup b4' in result.stderr
    assert not (tmp_path / 'stub/args.2').exists()
    # A removed backup never runs, even for a request, which is left alone.
    assert removed.joinpath('run-now').exists()
    assert not off.joinpath('last-successful-backup').exists()
    assert not (tmp_path / 'home/Library/Logs/Bilby Backup/b2').exists()


def test_a_deleted_backups_record_is_skipped_without_a_warning(tmp_path):
    from pbm import settings
    state, _ = extra(tmp_path, 'b3', request=request_text())
    (state / 'backup-settings').write_bytes(settings.DELETED_RECORD)
    (state / 'run-now').unlink()
    result, _, _, _ = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0 and result.stderr == ''
    assert not (tmp_path / 'stub/args.2').exists()
    assert not (tmp_path / 'home/Library/Logs/Bilby Backup/b3').exists()


def test_main_as_a_removed_record_is_skipped_quietly_and_others_run(tmp_path):
    # First launch since 2026-12-22: main holds only the removed record, and
    # the first backup is an added one. Main leaves nothing at all: no log,
    # no warning, no marker, no destination-unavailable, no failed attempts.
    from pbm import settings
    extra(tmp_path, 'b2')
    result, _, _, _ = run_script(tmp_path, raw=settings.DELETED_RECORD, dest=False)
    main = tmp_path / 'home/Library/Application Support/Bilby Backup'
    logs = tmp_path / 'home/Library/Logs/Bilby Backup'
    assert result.returncode == 0 and result.stderr == ''
    assert called(tmp_path, 1)[:1] == ['export'] and not (tmp_path / 'stub/args.2').exists()
    assert (main / 'backup-settings').read_bytes() == settings.DELETED_RECORD
    for name in ('last-successful-backup', 'destination-unavailable', 'failed-attempts'):
        assert not (main / name).exists()
    assert not list(logs.glob('backup-*.log')) and list((logs / 'b2').glob('backup-*.log'))
    assert (main / 'backups/b2/last-successful-backup').exists()


# Phase 9c: an off backup runs once for a Run Backup Now request, never on schedule.

def test_off_backup_with_a_request_runs_once_first_as_an_ordinary_requested_run(tmp_path):
    b, folder = extra(tmp_path, 'b2', enabled=False, request=request_text())
    result, _, _, main = run_script(tmp_path, now=REQUEST_NOW, passes=[(SUMMARY, 0)] * 3)
    assert result.returncode == 0
    assert called(tmp_path, 1)[1] == str(folder)
    assert called(tmp_path, 2)[1] == str(tmp_path / 'home' / DEST)
    assert not (tmp_path / 'stub/args.3').exists()
    assert not b.joinpath('run-now').exists()
    assert b.joinpath('last-successful-backup').read_text() == REQUEST_NOW + '\n'
    log = next((tmp_path / 'home/Library/Logs/Bilby Backup/b2').glob('backup-*.log'))
    text = log.read_text()
    assert 'Backup: b2 Backup b2\n' in text
    assert 'Requested: Run Backup Now at 2026-11-14 10:00:00\n' in text
    assert 'exit code: 0' in text
    assert log.with_suffix('.csv').name in ' '.join(called(tmp_path, 1))
    assert main.joinpath('last-successful-backup').exists()


def test_off_backup_without_a_valid_request_never_runs(tmp_path):
    b, _ = extra(tmp_path, 'b2', enabled=False,
                 request=request_text(REQUEST_SECONDS - 901))
    c, _ = extra(tmp_path, 'b3', enabled=False)
    run_script(tmp_path, now=REQUEST_NOW, passes=[(SUMMARY, 0)] * 3)
    assert (tmp_path / 'stub/calls').read_text().strip() == '1'
    assert called(tmp_path, 1)[1] == str(tmp_path / 'home' / DEST)
    # Not a member, so not handled: the expired request isn't touched.
    assert b.joinpath('run-now').exists()
    assert not (tmp_path / 'home/Library/Logs/Bilby Backup/b2').exists()
    assert not (tmp_path / 'home/Library/Logs/Bilby Backup/b3').exists()


def test_off_backup_runs_even_with_this_periods_success(tmp_path):
    b, folder = extra(tmp_path, 'b2', enabled=False, marker='2026-11-14 08:00',
                      request=request_text())
    run_script(tmp_path, now=REQUEST_NOW, marker='2026-11-14 08:00', passes=[(SUMMARY, 0)] * 2)
    assert (tmp_path / 'stub/calls').read_text().strip() == '1'
    assert called(tmp_path, 1)[1] == str(folder)


def test_off_backup_request_made_during_the_pass_runs_in_it(tmp_path):
    b, folder = extra(tmp_path, 'b2', enabled=False)
    target = shlex.quote(str(b / 'run-now'))
    hook = (f'if [ "$1" = 1 ]; then\n'
            f"printf 'kind=run-again\\nrequested={REQUEST_SECONDS}\\nbackup=b2\\n' > {target}\nfi")
    result, _, _, _ = run_script(tmp_path, now=REQUEST_NOW, hook=hook,
                                 passes=[(SUMMARY, 0)] * 3)
    assert result.returncode == 0
    assert called(tmp_path, 2)[1] == str(folder)
    assert not (tmp_path / 'stub/args.3').exists()
    assert not b.joinpath('run-now').exists()


def test_off_backup_requests_during_the_pass_are_bounded(tmp_path):
    b, _ = extra(tmp_path, 'b2', enabled=False)
    target = shlex.quote(str(b / 'run-now'))
    hook = f"printf 'kind=run-again\\nrequested={REQUEST_SECONDS}\\nbackup=b2\\n' > {target}"
    run_script(tmp_path, now=REQUEST_NOW, hook=hook, passes=[(SUMMARY, 0)] * 5)
    # main, b2's requested turn, b2's one extra turn; the next request is consumed.
    assert (tmp_path / 'stub/calls').read_text().strip() == '3'
    assert not b.joinpath('run-now').exists()


def test_off_backup_unavailable_logs_on_every_request_and_writes_no_marker(tmp_path):
    b, _ = extra(tmp_path, 'b2', enabled=False, destination=tmp_path / 'unplugged',
                 request=request_text())
    run_script(tmp_path, now=REQUEST_NOW)
    logs = tmp_path / 'home/Library/Logs/Bilby Backup/b2'
    assert len(list(logs.glob('*.log'))) == 1
    extra(tmp_path, 'b2', enabled=False, destination=tmp_path / 'unplugged',
          request=request_text())
    run_script(tmp_path, now='2026-11-14 10:05')
    assert len(list(logs.glob('*.log'))) == 2
    text = sorted(logs.glob('*.log'))[-1].read_text()
    assert 'Requested: Run Backup Now' in text and 'Destination not available: ' in text
    assert not b.joinpath('last-successful-backup').exists()
    # A scheduled check of the off backup still writes nothing.
    run_script(tmp_path, now='2026-11-15 10:05')
    assert len(list(logs.glob('*.log'))) == 2


def test_off_backup_removed_before_its_requested_turn_does_not_run(tmp_path):
    # b1 and b2 both have requests; b2 is removed while b1 exports. Its turn rereads.
    _, folder1 = extra(tmp_path, 'b1', request=request_text())
    b, _ = extra(tmp_path, 'b2', enabled=False, request=request_text())
    target = shlex.quote(str(b / 'backup-settings'))
    hook = f'if [ "$1" = 1 ]; then echo removed=yes >> {target}; fi'
    run_script(tmp_path, now=REQUEST_NOW, hook=hook, passes=[(SUMMARY, 0)] * 3)
    assert called(tmp_path, 1)[1] == str(folder1)
    assert called(tmp_path, 2)[1] == str(tmp_path / 'home' / DEST)
    assert not (tmp_path / 'stub/args.3').exists()
    assert not b.joinpath('last-successful-backup').exists()


def test_main_off_runs_for_its_request_only(tmp_path):
    raw = b'enabled=no\n'
    run_script(tmp_path, raw, now=REQUEST_NOW)
    assert not (tmp_path / 'stub/calls').exists()
    _, text, args, state = run_script(tmp_path, raw, now=REQUEST_NOW, request=request_text())
    assert args and 'Requested: Run Backup Now' in text
    assert state.joinpath('last-successful-backup').read_text() == REQUEST_NOW + '\n'
    assert not state.joinpath('run-now').exists()
    run_script(tmp_path, raw, now='2026-11-15 10:00')
    assert not (tmp_path / 'stub/calls').exists()


def test_wrong_drive_uuid_never_exports_and_logs_once_a_day(tmp_path):
    b, _ = extra(tmp_path, other='volume_uuid=RIGHT-UUID\n')
    run_script(tmp_path, now=REQUEST_NOW, disk_uuid='WRONG-UUID')
    assert not b.joinpath('last-successful-backup').exists()
    logs = tmp_path / 'home/Library/Logs/Bilby Backup/b2'
    text = next(logs.glob('*')).read_text()
    assert 'Destination not available: a different drive is mounted at ' in text
    run_script(tmp_path, now='2026-11-14 10:15', disk_uuid='WRONG-UUID')
    assert len(list(logs.glob('*'))) == 1
    run_script(tmp_path, now='2026-11-14 10:30', disk_uuid='RIGHT-UUID')
    assert b.joinpath('last-successful-backup').exists()


def test_active_record_exists_only_during_export_and_stale_record_is_removed(tmp_path):
    state = tmp_path / 'home/Library/Application Support/Bilby Backup'
    state.mkdir(parents=True)
    (state / 'active').write_text('stale')
    hook = '/bin/cat "$HOME/Library/Application Support/Bilby Backup/active" > "$STUB/seen-active"'
    run_script(tmp_path, now=REQUEST_NOW, hook=hook)
    seen = (tmp_path / 'stub/seen-active').read_text()
    assert 'backup=main\npid=' in seen
    assert '\nlog=' in seen and '\nstarted=' in seen
    assert not (state / 'active').exists()


def test_request_queued_for_31_hours_still_runs_in_this_pass(tmp_path):
    b, folder = extra(tmp_path, marker='2026-11-14 08:00')
    target = shlex.quote(str(b / 'run-now'))
    hook = (f'if [ "$1" = 1 ]; then\n'
            f"printf 'kind=run-again\\nrequested={REQUEST_SECONDS}\\nbackup=b2\\n' > {target}\n"
            'echo "2026-11-15 17:00:00" > "$STUB/clock"\nfi')
    result, _, _, _ = run_script(tmp_path, now=REQUEST_NOW, hook=hook,
                                 passes=[(SUMMARY, 0)] * 2)
    assert result.returncode == 0
    assert called(tmp_path, 2)[1] == str(folder)
    assert not b.joinpath('run-now').exists()
    assert b.joinpath('last-successful-backup').read_text() == '2026-11-15 17:00\n'


def test_initial_requests_keep_id_order_with_different_ages(tmp_path):
    _, folder2 = extra(tmp_path, 'b2', request=request_text(REQUEST_SECONDS - 20))
    _, folder3 = extra(tmp_path, 'b3', request=request_text())
    run_script(tmp_path, now=REQUEST_NOW, passes=[(SUMMARY, 0)] * 3)
    assert called(tmp_path, 1)[1] == str(folder2)
    assert called(tmp_path, 2)[1] == str(folder3)


def test_unicode_names_count_characters_and_are_logged_as_data(tmp_path):
    raw = ('name=' + 'é' * 60 + '\n').encode()
    _, text, args, _ = run_script(tmp_path, raw)
    assert args and '\nBackup: main ' + 'é' * 60 + '\n' in text
    assert 'WARNING' not in text


def test_retry_and_unavailable_files_are_isolated(tmp_path):
    from test_backup_script import CLEAN, FAILED, deadlock, sidecars
    a, = sidecars(tmp_path, 'a.xmp')
    b, _ = extra(tmp_path, marker='2026-11-13')
    result, text, _, main = run_script(tmp_path, now=REQUEST_NOW,
                                       passes=[(SUMMARY, 0), (deadlock(a) + '\n' + FAILED, 0),
                                               (CLEAN, 0)])
    assert result.returncode == 0
    assert 'Retrying after downloading 1 evicted sidecars' in text
    logs = tmp_path / 'home/Library/Logs/Bilby Backup/b2'
    assert 'Retrying' not in next(logs.glob('*')).read_text()
    assert b.joinpath('last-successful-backup').exists()
    assert main.joinpath('last-successful-backup').exists()


@pytest.mark.parametrize('control', ['\x85', '\x9f'])
def test_control_characters_in_names_are_ignored(control, tmp_path):
    raw = f'name=USB{control}Drive\n'.encode()
    _, text, _, _ = run_script(tmp_path, raw)
    assert 'Backup: main iCloud Drive\n' in text
    assert 'WARNING: Ignoring backup setting on line 1' in text



def test_stop_ends_pass_preserves_waiting_requests_and_next_check_runs_them(tmp_path):
    state2, folder2 = extra(tmp_path, 'b2', request=request_text())
    state3, folder3 = extra(tmp_path, 'b3', request=request_text())
    result, _, _, main = run_script(tmp_path, now=REQUEST_NOW, hook=STOP_HOOK,
                                    stop_when='ready')
    assert result.returncode == 143
    assert called(tmp_path, 1)[1] == str(folder2)
    assert not (state2 / 'run-now').exists()
    assert (state3 / 'run-now').exists()
    assert not (tmp_path / 'stub/args.2').exists()
    assert not (state2 / 'last-successful-backup').exists()
    assert not (main / 'last-successful-backup').exists()
    assert not (state2 / 'failed-attempts').exists()   # a stop is not a failed attempt
    assert_stub_children_gone(tmp_path)
    (tmp_path / 'stub/hook').unlink()
    result, _, _, _ = run_script(tmp_path, now='2026-11-14 10:10', passes=[(SUMMARY, 0)] * 3)
    assert result.returncode == 0 and called(tmp_path, 1)[1] == str(folder3)
    assert not (state3 / 'run-now').exists()


def test_paused_backup_does_not_hold_up_other_backups(tmp_path):
    b, _ = extra(tmp_path, other='paused_until=resume\n')
    result, _, args, main = run_script(tmp_path)
    assert result.returncode == 0 and args
    assert not (b / 'last-successful-backup').exists()
    assert (main / 'last-successful-backup').exists()
