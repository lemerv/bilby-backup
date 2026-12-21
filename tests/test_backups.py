"""Multiple-backup paths and settings, in isolated state folders only."""
from dataclasses import replace

import pytest

from pbm import config, settings
from pbm.core import PbmError


def supported():
    return replace(config.load(), reads_backups=True, reads_schedule=True, reads_settings=True)


def test_main_preserves_every_existing_path_and_overrides():
    cfg = supported()
    main = config.main_backup(cfg)
    assert main.id == 'main'
    assert (main.settings, main.marker, main.run_now, main.export_db, main.logs) == (
        cfg.settings, cfg.marker, cfg.run_now, cfg.export_db, cfg.logs)
    assert main.unavailable == cfg.state / 'destination-unavailable'
    assert settings.read(main).options.name == 'iCloud Drive'
    assert settings.read(main).options.enabled


def test_new_backup_is_off_and_paths_are_separate():
    cfg = supported()
    options = settings.Options(name='USB Photos', destination='/Volumes/USB/Photos',
                               frequency='weekly', start_hour=2)
    b = settings.create_backup(cfg, options)
    assert b.id == 'b2'
    assert b.settings.parent == cfg.state / 'backups/b2'
    assert b.logs == cfg.logs / 'b2'
    assert settings.read(b).options == replace(options, enabled=False)
    assert b.settings.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in b.settings.parent.iterdir()] == ['backup-settings']
    assert not b.logs.exists()
    assert config.backups(cfg) == [config.main_backup(cfg), b]
    scoped = cfg.for_backup(b)
    assert config.main_backup(scoped) == config.main_backup(cfg)
    assert config.backups(scoped) == config.backups(cfg)
    assert scoped.lock == cfg.lock and scoped.state == cfg.state


def test_removed_ids_are_never_reused_and_main_cannot_be_removed():
    cfg = supported()
    b = settings.create_backup(cfg, settings.Options(destination='/A'))
    settings.save(cfg.for_backup(b), replace(settings.read(b).options, removed=True))
    assert config.backups(cfg) == [config.main_backup(cfg)]
    assert b in config.backups(cfg, include_removed=True)
    second = settings.create_backup(cfg, settings.Options(destination='/B'))
    assert second.id == 'b3' and b.settings.exists()
    with pytest.raises(PbmError, match='cannot be removed'):
        settings.save(cfg, settings.Options(removed=True))


def test_no_new_keys_or_creation_with_old_script():
    cfg = replace(supported(), reads_backups=False)
    settings.save(cfg, settings.Options(name='Renamed', enabled=False, volume_uuid='AB-CD'))
    assert all(key.encode() + b'=' not in cfg.settings.read_bytes()
               for key in settings.BACKUP_KEYS)
    with pytest.raises(PbmError, match='Install the update first'):
        settings.create_backup(cfg, settings.Options(destination='/A'))
    assert not cfg.backups_dir.exists()


@pytest.mark.parametrize('key,value', [
    ('name', ''), ('name', 'x' * 61), ('name', 'USB\nno'), ('name', 'USB\tDrive'),
    ('name', 'USB\x85Drive'), ('name', 'USB\x9fDrive'),
    ('enabled', 'YES'), ('removed', 'true'), ('volume_uuid', '$(touch PWNED)'),
])
def test_bad_metadata_is_rejected(key, value):
    assert not settings.valid(key, value)
    assert settings.parse(f'{key}={value}'.encode()).problems


def test_metadata_is_data_and_unknown_lines_survive():
    cfg = supported()
    cfg.settings.write_bytes(b'# retained\nfuture=ok\n')
    options = settings.Options(name="USB $(touch PWNED) `hi`", enabled=False)
    assert settings.save(cfg, options).options == options
    assert cfg.settings.read_bytes().startswith(b'# retained\nfuture=ok\n')


@pytest.mark.parametrize('identifier', ['', '../b2', 'B2', 'b-2', 'b2/x', 'b_2'])
def test_bad_ids_never_make_paths(identifier):
    with pytest.raises(ValueError):
        config.backup_paths(supported(), identifier)


def test_state_override_moves_export_database(tmp_path):
    cfg = config.load({'PBM_STATE': str(tmp_path / 'state')}, tmp_path)
    assert cfg.export_db == cfg.state / '.osxphotos_export.db'


def test_added_backup_cannot_unset_its_destination():
    cfg = supported()
    backup = settings.create_backup(cfg, settings.Options(destination='/A'))
    before = backup.settings.read_bytes()
    with pytest.raises(PbmError, match='explicit export folder'):
        settings.save(cfg.for_backup(backup),
                      replace(settings.read(backup).options, destination=None))
    assert backup.settings.read_bytes() == before
