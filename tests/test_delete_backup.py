"""Deleting a removed backup's own records (approved 2026-12-15), in temporary folders."""
import os
import time
from dataclasses import replace

import pytest

from pbm import config, service, settings
from pbm.core import PbmError


def supported():
    return replace(config.load(), reads_backups=True, reads_schedule=True, reads_settings=True,
                   folder_backups=True)


@pytest.fixture
def made(isolated):
    cfg = supported()
    cfg.lock.touch()
    dest = isolated / 'usb'
    dest.mkdir()
    (dest / 'photo.jpg').write_bytes(b'photo')
    (dest / 'Removed').mkdir()
    b = settings.create_backup(cfg, settings.Options(name='USB', destination=str(dest)))
    state = b.settings.parent
    for name in ('last-successful-backup', 'destination-unavailable', 'failed-attempts',
                 'run-now', '.osxphotos_export.db', '.osxphotos_export.db-wal',
                 '.osxphotos_export.db-shm'):
        (state / name).write_bytes(b'x')
    b.logs.mkdir(parents=True)
    (b.logs / 'backup-2026-12-01_02-00-00.log').write_text('log')
    (b.logs / 'backup-2026-12-01_02-00-00.csv.gz').write_bytes(b'gz')
    main_log = cfg.logs / 'backup-2026-12-01_03-00-00.log'
    main_log.write_text('main')
    return cfg, b, dest, main_log


def test_deletes_only_its_own_records_and_keeps_the_id(made):
    cfg, b, dest, main_log = made
    result = service.delete_backup(cfg, b)
    assert result == service.DeleteResult(7, True, ())
    assert [p.name for p in b.settings.parent.iterdir()] == ['backup-settings']
    assert b.settings.read_bytes() == settings.DELETED_RECORD
    assert settings.read(b).deleted
    assert not b.logs.exists()
    assert main_log.exists() and cfg.logs.is_dir()
    assert (dest / 'photo.jpg').read_bytes() == b'photo' and (dest / 'Removed').is_dir()
    assert config.backups(cfg, include_removed=True) == [config.main_backup(cfg)]
    assert service.removed_backups(cfg) == []
    assert settings.create_backup(cfg, settings.Options(destination=str(dest))).id == 'b3'


def test_a_deleted_backup_no_longer_blocks_its_destination(made, monkeypatch):
    cfg, b, dest, _ = made
    monkeypatch.setattr(service, 'volume_info', lambda path, runner=None: ('internal', ''))
    assert service.destination_check(cfg, str(dest), adding=True).problem
    service.delete_backup(cfg, b)
    found = service.destination_check(cfg, str(dest), adding=True)
    assert found.problem is None and not found.empty


def test_a_removed_backup_is_listed_until_deleted(made):
    cfg, b, dest, _ = made
    assert service.removed_backups(cfg) == []
    settings.save(cfg.for_backup(b), replace(settings.read(b).options, removed=True))
    assert service.removed_backups(cfg) == [
        service.RemovedBackup(b, 'USB', 'photos', str(dest))]
    service.delete_backup(cfg, b)
    assert service.removed_backups(cfg) == []


def test_never_main(made):
    cfg, *_ = made
    with pytest.raises(PbmError, match='cannot be removed'):
        service.delete_backup(cfg, config.main_backup(cfg))


def test_refuses_while_the_job_runs(made, backup, monkeypatch):
    cfg, b, *_ = made
    backup.launchctl(monkeypatch, 'running.txt')
    with pytest.raises(PbmError, match='A backup is running'):
        service.delete_backup(cfg, b)
    assert b.settings.read_bytes() != settings.DELETED_RECORD and b.logs.exists()


def test_refuses_a_live_active_record(made):
    cfg, b, *_ = made
    cfg.active.write_text(f'backup={b.id}\npid={os.getpid()}\n'
                          f'log={b.logs}/backup-2026-12-01_02-00-00.log\nstarted={int(time.time())}\n')
    with pytest.raises(PbmError, match='A backup is running'):
        service.delete_backup(cfg, b)
    assert (b.settings.parent / '.osxphotos_export.db').exists()


def test_needs_the_lock(made):
    cfg, b, *_ = made
    with service.held_lock(cfg):
        with pytest.raises(PbmError, match='A backup is running'):
            service.delete_backup(cfg, b)
    cfg.lock.unlink()
    with pytest.raises(PbmError, match="Couldn't lock"):
        service.delete_backup(cfg, b)
    assert b.logs.exists()


def test_leaves_folders_and_linked_logs_alone(made, isolated):
    cfg, b, *_ = made
    (b.settings.parent / 'unexpected').mkdir()
    elsewhere = isolated / 'elsewhere'
    elsewhere.mkdir()
    (elsewhere / 'keep.log').write_text('keep')
    for path in b.logs.iterdir():
        path.unlink()
    b.logs.rmdir()
    b.logs.symlink_to(elsewhere)
    result = service.delete_backup(cfg, b)
    assert result.left == ('unexpected', str(b.logs)) and not result.logs
    assert (elsewhere / 'keep.log').exists()


def test_running_it_again_finishes_an_interrupted_delete(made):
    cfg, b, *_ = made
    b.settings.write_bytes(settings.DELETED_RECORD)
    result = service.delete_backup(cfg, b)
    assert result.files == 7 and result.logs
