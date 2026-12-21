"""Active-record trust, isolated status/history, queueing, and folder checks."""
import os
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbm import active, config, controls, service, settings, status
from pbm.core import PbmError
from pbm.gui.refresh import Refresher
from test_controls import Launchctl


def cfg():
    result = config.load()
    result.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    return config.load()


def extra(c):
    folder = c.state.parent / 'USB'
    folder.mkdir(exist_ok=True)
    b = settings.create_backup(c, settings.Options(name='USB', destination=str(folder)))
    settings.save(c.for_backup(b), replace(settings.read(b).options, enabled=True))
    return b


def record(c, identifier='main', pid=None, started=None, log=None):
    b = config.backup_paths(c, identifier)
    text = (f'backup={identifier}\npid={pid or os.getpid()}\n'
            f'log={log or b.logs / "backup-2026-11-14_10-00-00.log"}\n'
            f'started={started or int(time.time())}\n')
    c.active.write_text(text)
    return text


def test_active_missing_partial_dead_and_idle_are_ignored():
    c = cfg()
    assert active.read(c, True) is None
    raw = record(c)
    assert active.read(c, True).backup == 'main'
    assert active.read(c, False) is None
    assert active.read(c, None) is None
    c.active.write_text(raw.rstrip('\n'))
    assert active.read(c, True) is None
    record(c, pid=99999999)
    assert active.read(c, True) is None
    record(c, started=int(time.time()) + 61)
    assert active.read(c, True) is None
    # A real export can last over a day: age alone cannot make it stale.
    record(c, started=int(time.time()) - 2 * 86400)
    assert active.read(c, True) is not None


@pytest.mark.parametrize('identifier,log', [('B2', None), ('../b2', None),
                                          ('b2', Path('/wrong/backup-2026-11-14_10-00-00.log'))])
def test_active_rejects_bad_identity_or_log(identifier, log):
    c = cfg()
    c.active.write_text(f'backup={identifier}\npid={os.getpid()}\nlog={log}\nstarted=1\n')
    assert active.read(c, True) is None


def test_active_nonregular_and_symlinks_are_ignored(tmp_path):
    c = cfg()
    os.mkfifo(c.active)
    assert active.read(c, True) is None
    c.active.unlink()
    target = tmp_path / 'record'
    target.write_text('data')
    c.active.symlink_to(target)
    assert active.read(c, True) is None


def test_only_active_backup_and_exact_log_supply_current_progress(backup, monkeypatch):
    c = cfg()
    b = extra(c)
    backup.launchctl(monkeypatch, 'running.txt')
    historical = backup.log('interrupted.log')
    b.logs.mkdir(parents=True)
    current = b.logs / 'backup-2026-11-14_10-00-00.log'
    current.write_bytes(historical.read_bytes())
    record(c, 'b2', log=current)
    main = status.Monitor(c).refresh()
    usb = status.Monitor(c.for_backup(b)).refresh()
    assert main.progress is None and main.kind.value is not status.Kind.RUNNING
    assert usb.progress is not None and usb.run.value.path == current
    c.active.unlink()
    checking = status.Monitor(c).refresh()
    assert checking.kind.value is status.Kind.CHECKING and checking.progress is None


def test_status_off_waiting_up_to_date_and_due(backup, monkeypatch):
    c = cfg()
    b = extra(c)
    usb = c.for_backup(b)
    backup.launchctl(monkeypatch, 'idle.txt')
    assert status.Monitor(usb).refresh().kind.value is status.Kind.FIRST
    b.marker.write_text('2026-11-13 00:00')
    now = datetime(2026, 11, 14, 10)
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.DUE
    b.marker.write_text('2026-11-14 00:00')
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.UP_TO_DATE
    settings.save(usb, replace(settings.read(b).options, enabled=False))
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.OFF
    settings.save(usb, replace(settings.read(b).options, enabled=True))
    b.run_now.write_text(f'kind=run-again\nrequested={int(now.timestamp())}\nbackup=b2\n')
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.WAITING


def test_controls_queues_without_starting_job_and_refuses_owner():
    c = cfg()
    b = extra(c)
    runner = Launchctl('running.txt')
    record(c)
    assert controls.preflight(c, runner).allowed is False
    result = controls.kickstart(c, b, runner=runner)
    assert result.startswith('Queued.')
    assert b.run_now.read_text().endswith('backup=b2\n')
    assert all('kickstart' not in command for command in runner.commands)
    with pytest.raises(PbmError, match='already queued'):
        controls.kickstart(c, b, runner=runner)
    # Phase 9c: turned off, it still queues once; the request stays queued.
    settings.save(c.for_backup(b), replace(settings.read(b).options, enabled=False))
    with pytest.raises(PbmError, match='already queued'):
        controls.kickstart(c, b, runner=runner)
    settings.save(c.for_backup(b), replace(settings.read(b).options, removed=True))
    with pytest.raises(PbmError, match='removed'):
        controls.kickstart(c, b, runner=runner)


def test_idle_selected_request_is_written_and_launchctl_is_unchanged():
    c = cfg()
    b = extra(c)
    runner = Launchctl('idle.txt')
    controls.kickstart(c, b, runner=runner)
    assert runner.commands[-1] == [c.launchctl, 'kickstart', c.target]
    assert settings.read_request(c.for_backup(b)).backup == b.id
    assert not c.run_now.exists()


def test_shared_refresh_queries_launchd_once_and_separates_history(backup, monkeypatch):
    c = cfg()
    b = extra(c)
    backup.log('completed.log')
    b.logs.mkdir(parents=True)
    path = b.logs / 'backup-2026-11-14_10-00-00.log'
    path.write_bytes((backup.logs / 'backup-2026-11-08_03-16-02.log').read_bytes())
    runner = Launchctl('idle.txt')
    refresher = Refresher(status.Monitor(c, runner=runner))
    refresher.selected = b.id
    first = refresher.take()
    assert len(runner.commands) == 1
    assert first.cfg.backup_id == b.id and len(first.backups) == 2
    assert first.history[0].path == path
    assert first.backups[0].history[0].path.parent == backup.logs
    parsed = sum(h.parsed for h in refresher.histories.values())
    refresher.take()
    assert sum(h.parsed for h in refresher.histories.values()) == parsed


def test_destination_overlap_including_removed_and_symlink(tmp_path):
    c = cfg()
    main = c.destination
    main.mkdir(exist_ok=True)
    b = extra(c)
    usb_folder = tmp_path / 'USB'
    usb_folder.mkdir()
    settings.save(c.for_backup(b), replace(settings.read(b).options,
                                          destination=str(usb_folder), removed=True))
    def runner(*a, **k):
        return SimpleNamespace(stdout='', returncode=1)
    child = usb_folder / 'inside'
    child.mkdir()
    link = tmp_path / 'alias'
    link.symlink_to(usb_folder, target_is_directory=True)
    for folder in (usb_folder, child, tmp_path, link):
        found = service.destination_check(c, str(folder), runner)
        assert 'overlaps' in found.problem
    assert service.destination_check(c, str(main), runner).problem is None
    assert 'overlaps' in service.destination_check(c, str(main), runner, adding=True).problem


def test_folder_source_may_contain_only_a_photos_export(tmp_path, monkeypatch):
    # Agreed 2026-12-02: reading another backup's Photos export is safe; a folder
    # backup's destination never (two mirrors could copy each other).
    c = cfg()
    library = tmp_path / 'Photo Projects'
    raws = library / 'Scans'
    raws.mkdir(parents=True)
    photos = extra(c)
    settings.save(c.for_backup(photos), replace(settings.read(photos).options,
                                                destination=str(raws), removed=True))
    monkeypatch.setattr(service, 'volume_info', lambda *a: ('internal', ''))
    assert service.source_check(c, str(library)).problem is None
    for at in (raws, raws / 'inside'):
        at.mkdir(exist_ok=True)
        problem = service.source_check(c, str(at)).problem
        assert 'USB (removed, its files kept)' in problem and str(raws) in problem
    mirror = library / 'Mirror'
    mirror.mkdir()
    folder = settings.create_backup(c, settings.Options(
        name='Copy', kind='folder', source=str(tmp_path / 'Other'), destination=str(mirror)))
    assert 'Copy' in service.source_check(c, str(library)).problem

    def runner(*a, **k):
        return SimpleNamespace(stdout='', returncode=1)
    settings.save(c.for_backup(folder), replace(settings.read(folder).options,
                                                source=str(library),
                                                destination=str(tmp_path / 'Away')))
    export = library / 'Export'
    export.mkdir()
    assert service.destination_check(c, str(export), runner, adding=True).problem is None
    assert 'source of Copy' in service.destination_check(
        c, str(export), runner, adding=True, kind='folder').problem
    assert 'overlaps' in service.destination_check(c, str(library), runner,
                                                   adding=True).problem
    # A folder backup's own destination inside its own source stays refused.
    assert 'source of Copy' in service.destination_check(
        c.for_backup(folder), str(export), runner, kind='folder').problem


def test_external_identity_is_recorded_at_creation_and_destination_save(tmp_path):
    import plistlib
    from pbm.config import MOUNT
    c = cfg()
    first = tmp_path / 'external'
    second = tmp_path / 'network'
    first.mkdir()
    second.mkdir()

    def runner(command, timeout, on_timeout, **kwargs):
        assert timeout > 0
        if command[0] == MOUNT:
            return SimpleNamespace(returncode=0, stdout=(
                f'/dev/disk9s1 on {first} (apfs, local)\n'
                f'//NAS/share on {second} (smbfs, mounted by test)\n'))
        return SimpleNamespace(returncode=0,
                               stdout=plistlib.dumps({'Internal': False, 'VolumeUUID': 'AB-CD'}))
    b = service.create_backup(c, settings.Options(name='External', destination=str(first)), runner)
    assert settings.read(b).options.volume_uuid == 'AB-CD'
    service.save_backup_options(c.for_backup(b),
                                replace(settings.read(b).options, destination=str(second)), runner)
    assert settings.read(b).options.volume_uuid == ''  # shares use paths only
    assert settings.read(b).options.name == 'External'


def test_destination_overlap_is_rechecked_when_saving_or_creating(tmp_path):
    c = cfg()
    b = extra(c)
    folder = c.destination
    def runner(*args, **kwargs):
        return SimpleNamespace(returncode=1, stdout='')
    before = b.settings.read_bytes()
    with pytest.raises(PbmError, match='overlaps'):
        service.save_backup_options(c.for_backup(b),
                                    replace(settings.read(b).options, destination=str(folder)),
                                    runner)
    assert b.settings.read_bytes() == before
    with pytest.raises(PbmError, match='overlaps'):
        service.create_backup(c, settings.Options(destination=str(folder)), runner)
    assert not (c.backups_dir / 'b3').exists()


def test_cli_lists_each_visible_backup_with_its_name(backup, monkeypatch, capsys):
    from pbm.__main__ import status as cli_status
    c = cfg()
    extra(c)
    backup.launchctl(monkeypatch, 'idle.txt')
    assert cli_status() == 0
    output = capsys.readouterr().out
    assert 'Backup: main — iCloud Drive' in output
    assert 'Backup: b2 — USB' in output
    assert 'Status:        First export not done' in output


def test_missing_warning_baselines_never_cross_backups(backup, monkeypatch):
    c = cfg()
    b = extra(c)
    backup.launchctl(monkeypatch, 'idle.txt')
    main = backup.log('completed_missing.log')  # 450 missing, never USB's baseline
    b.logs.mkdir()
    newest = b.logs / 'backup-2026-11-14_10-00-00.log'
    newest.write_text(main.read_text().replace('missing: 450', 'missing: 451'))
    refresher = Refresher(status.Monitor(c))
    refresher.selected = b.id
    assert refresher.take().history[0].missing_warning is None
    older = b.logs / 'backup-2026-11-13_10-00-00.log'
    older.write_text(main.read_text().replace('missing: 450', 'missing: 400'))
    found = refresher.take()
    assert found.history[0].previous_missing == 400
    assert '400 to 451' in found.status.missing_warning


def test_unreadable_settings_fail_closed_for_overlap_checks(tmp_path, monkeypatch):
    c = cfg()
    b = extra(c)
    folder = tmp_path / 'candidate'
    folder.mkdir()
    original = settings.read

    def unreadable(target):
        if target.settings == b.settings:
            return settings.Document(error='permission denied')
        return original(target)
    monkeypatch.setattr(settings, 'read', unreadable)
    found = service.destination_check(c, str(folder))
    assert "couldn't be checked" in found.problem
    assert 'permission denied' in found.problem


def test_wrong_drive_log_is_unavailable_even_with_an_existing_folder(backup, monkeypatch):
    c = cfg()
    backup.launchctl(monkeypatch, 'idle.txt')
    path = backup.log('destination_unavailable.log')
    reason = f'a different drive is mounted at {c.destination}'
    old = 'Destination not available: /Volumes/Photo Drive/Photos Export'
    path.write_text(path.read_text().replace(old, 'Destination not available: ' + reason))
    found = status.Monitor(c).refresh()
    assert found.destination_there is True
    assert found.kind.value is status.Kind.UNAVAILABLE
    assert reason in found.detail
    assert found.last_success.value is None


def test_off_backup_preflight_and_status(backup, monkeypatch):
    # Phase 9c: an off backup runs once on request, only with a script that does.
    c = cfg()
    b = extra(c)
    usb = c.for_backup(b)
    settings.save(usb, replace(settings.read(b).options, enabled=False))
    assert config.read_run_while_off(c.script)
    verdict = controls.preflight(c, Launchctl('idle.txt'), backup=b)
    assert verdict.allowed and verdict.first_export
    assert 'first export' in verdict.confirm
    with pytest.raises(PbmError, match='first export'):
        controls.kickstart(c, b, runner=Launchctl('idle.txt'))
    b.marker.write_text('2026-11-01 00:00')
    verdict = controls.preflight(c, Launchctl('idle.txt'), backup=b)
    assert verdict.allowed and not verdict.first_export and verdict.confirm is None
    assert verdict.message.startswith('This backup is off, so it runs this once')
    backup.launchctl(monkeypatch, 'idle.txt')
    now = datetime(2026, 11, 14, 10)
    off = status.Monitor(usb).refresh(now)
    assert off.kind.value is status.Kind.OFF and 'Run Backup Now' in off.detail
    b.run_now.write_text(f'kind=run-again\nrequested={int(now.timestamp())}\nbackup=b2\n')
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.WAITING
    # An older script would drop the request: refused, and the status stays Off.
    c.script.write_text(c.script.read_text().replace('REQUESTS_RUN_WHILE_OFF=yes', ''))
    old = config.load()
    assert not old.runs_while_off and not config.read_run_while_off(old.script)
    older = status.Monitor(old.for_backup(b)).refresh(now)
    assert older.kind.value is status.Kind.OFF and older.detail == 'This backup is switched off.'
    with pytest.raises(PbmError, match='install the update'):
        controls.kickstart(old, b, runner=Launchctl('idle.txt'))
    settings.save(usb, replace(settings.read(b).options, removed=True))
    assert controls.preflight(c, Launchctl('idle.txt'), backup=b).message == (
        'This backup has been removed.')



def test_stopped_status_history_last_run_and_no_stale_progress(backup, monkeypatch):
    from pbm import history, logs
    c = cfg()
    path = backup.log('stopped.log')
    backup.launchctl(monkeypatch, 'idle.txt')
    state = status.Monitor(c).refresh()
    assert state.kind.value is status.Kind.STOPPED and state.progress is None
    assert state.last_result.value.outcome is logs.Outcome.STOPPED
    rows = history.History().rows(logs.find_runs(c.logs), budget=5)
    assert rows[0].result == history.STOPPED and rows[0].seconds == 60
    # While launchd releases its lock, the explicit line still means ended.
    record(c, log=path)
    backup.launchctl(monkeypatch, 'running.txt')
    state = status.Monitor(c).refresh()
    assert state.kind.value is status.Kind.STOPPED and state.progress is None


def test_pause_status_expiry_off_precedence_and_manual_run(backup, monkeypatch):
    c = cfg()
    b = extra(c)
    usb = c.for_backup(b)
    now = datetime(2026, 11, 15, 10)
    backup.launchctl(monkeypatch, 'idle.txt')
    settings.save(usb, replace(settings.read(b).options, paused_until='resume'))
    state = status.Monitor(usb).refresh(now)
    assert state.kind.value is status.Kind.PAUSED and 'until you resume' in state.detail
    settings.save(usb, replace(settings.read(b).options, enabled=False))
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.OFF
    settings.save(usb, replace(settings.read(b).options, enabled=True,
                              paused_until='2026-11-15 10:01'), now=now)
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.PAUSED
    assert status.Monitor(usb).refresh(now.replace(minute=1)).kind.value is status.Kind.FIRST
    verdict = controls.preflight(usb, Launchctl('idle.txt'), now)
    assert verdict.allowed and 'keeps its pause' in verdict.message
    settings.save(usb, replace(settings.read(b).options, paused_until='resume'))
    controls.kickstart(usb, runner=Launchctl('idle.txt'), now=now)
    assert status.Monitor(usb).refresh(now).kind.value is status.Kind.WAITING
    assert settings.read(b).options.paused_until == 'resume'


@pytest.mark.parametrize('attempts, says', [
    ([], 'The next check tries again.'),
    (['2026-11-14 09:00'], 'The next check tries again.'),   # last period's
    (['2026-11-14 10:00', '2026-11-14 10:15'],
     'Attempt 2 of 4 this period; the next check tries again.'),
    (['2026-11-14 10:00'] * 4,
     "It has failed 4 times this period, so it won't try again until the next period. "
     'Run Backup Now tries once more.'),
])
def test_failed_status_says_whether_the_next_check_retries(backup, monkeypatch, attempts, says):
    c = cfg()
    assert c.failed_retries == 3
    b = extra(c)
    usb = c.for_backup(b)
    settings.save(usb, replace(settings.read(b).options, start_hour=10))
    assert usb.failed_attempts == b.marker.parent / 'failed-attempts'
    if attempts:
        usb.failed_attempts.write_text(''.join(f'{a}\n' for a in attempts))
    b.logs.mkdir(parents=True, exist_ok=True)
    (b.logs / 'backup-2026-11-14_10-15-00.log').write_bytes(
        (Path(__file__).parent / 'fixtures/logs/failed_errors.log').read_bytes())
    backup.launchctl(monkeypatch, 'idle.txt')
    s = status.Monitor(usb).refresh(datetime(2026, 11, 15, 9, 30))
    assert s.kind.value is status.Kind.FAILED
    assert s.detail.endswith('Export reported missing files or errors. ' + says)


def test_older_script_without_retries_keeps_its_failed_wording(backup, monkeypatch):
    c = cfg()
    text = c.script.read_text().replace('FAILED_RETRIES=3\n', '')
    c.script.write_text(text)
    c = config.load()
    assert c.failed_retries is None
    backup.log('failed_errors.log')
    backup.launchctl(monkeypatch, 'idle.txt')
    s = status.Monitor(c).refresh()
    assert s.kind.value is status.Kind.FAILED
    assert 'next check' not in s.detail and 'this period' not in s.detail
