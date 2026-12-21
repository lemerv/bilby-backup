import errno
import json
import os
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbm import config, proposals, service
from pbm.core import PbmError
from test_proposals import LATER, make_file, make_log, write_list

NOW = datetime(2026, 11, 30, 12, 34, 56)
STAMP = '2026-11-30 12-34'


@pytest.fixture
def ready(backup):
    cfg = config.load()
    log = make_log(backup)
    cfg.lock.touch()
    paths = [make_file(cfg.destination, name) for name in (
        '2026/11/01/a.jpg', '2026/11/02/b\n.mov', 'kept/c.xmp')]
    write_list(log, *paths)
    selected = config.main_backup(cfg)
    found = proposals.read(cfg, selected)
    return cfg, selected, found, paths


def entries(target):
    return [json.loads(line) for line in (target / 'moved.txt').read_text().split('\n')[2:-1]]


def test_move_keeps_relative_paths_and_prunes_only_empty_ancestors(ready):
    cfg, backup, proposal, paths = ready
    keeper = make_file(cfg.destination, 'kept/keep.jpg')
    result = service.move_removed_photos(cfg, backup, proposal, now=NOW)
    target = proposal.source.removed_folder / STAMP
    assert result == service.MoveResult(3, 0, None, target, 4)
    relatives = [str(path.relative_to(cfg.destination)) for path in paths]
    assert entries(target) == relatives
    assert all((target / relative).read_bytes() == b'photo' for relative in relatives)
    assert all(not path.exists() for path in paths)
    assert not (cfg.destination / '2026').exists() and keeper.exists()
    assert proposal.source.identity.path.exists()
    assert str(proposal.source.log) in (target / 'moved.txt').read_text()
    assert proposals.read(cfg, backup) is None


def test_move_refuses_when_the_job_runs(ready, backup, monkeypatch):
    cfg, selected, proposal, paths = ready
    backup.launchctl(monkeypatch, 'running.txt')
    with pytest.raises(PbmError, match='A backup is running'):
        service.move_removed_photos(cfg, selected, proposal, now=NOW)
    assert all(path.exists() for path in paths)


def test_move_refuses_a_live_active_record_even_when_launchd_is_idle(ready):
    cfg, backup, proposal, paths = ready
    cfg.active.write_text(f'backup={backup.id}\npid={os.getpid()}\n'
                          f'log={proposal.source.log}\nstarted={int(time.time())}\n')
    with pytest.raises(PbmError, match='A backup is running'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert all(path.exists() for path in paths)


def test_move_requires_the_lock(ready):
    cfg, backup, proposal, paths = ready
    with service.held_lock(cfg):
        with pytest.raises(PbmError, match='A backup is running'):
            service.move_removed_photos(cfg, backup, proposal, now=NOW)
    cfg.lock.unlink()
    with pytest.raises(PbmError, match="Couldn't lock"):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert all(path.exists() for path in paths)


@pytest.mark.parametrize('change', ['list', 'run', 'file'])
def test_move_rechecks_the_review_under_lock(ready, change):
    cfg, backup, proposal, paths = ready
    if change == 'list':
        write_list(proposal.source.log, *paths, 'invalid')
    elif change == 'run':
        write_list(make_log(backup, name=LATER), *paths)
    else:
        paths[-1].unlink()
    with pytest.raises(PbmError, match='clean-up list changed'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert all(path.exists() for path in paths[:2])
    assert not proposal.source.removed_folder.exists()


def test_move_refuses_different_volumes(ready, monkeypatch):
    cfg, backup, proposal, paths = ready
    archive = proposal.source.removed_folder
    archive.mkdir()
    real_stat = Path.stat

    def stat_path(path, *, follow_symlinks=True):
        info = real_stat(path, follow_symlinks=follow_symlinks)
        if path == archive and not follow_symlinks:
            return SimpleNamespace(st_mode=info.st_mode, st_dev=info.st_dev + 1)
        return info

    monkeypatch.setattr(Path, 'stat', stat_path)
    with pytest.raises(PbmError, match='different volume'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert not list(archive.iterdir()) and all(path.exists() for path in paths)


def test_move_leaves_existing_dated_folders_and_falls_back_to_seconds(ready):
    cfg, backup, proposal, _ = ready
    archive = proposal.source.removed_folder
    keeper = make_file(archive / STAMP, 'earlier.jpg')
    seconds = archive / (STAMP + '-56')
    seconds.mkdir()
    with pytest.raises(PbmError, match='Both dated Removed folders'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    seconds.rmdir()
    assert service.move_removed_photos(cfg, backup, proposal, now=NOW).target == seconds
    assert keeper.read_bytes() == b'photo'


def test_move_refuses_a_symlink_or_another_backups_destination(ready, tmp_path):
    cfg, backup, proposal, paths = ready
    archive = proposal.source.removed_folder
    elsewhere = tmp_path / 'outside'
    elsewhere.mkdir()
    archive.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(PbmError, match='must be a real folder'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    archive.unlink()
    cfg = replace(cfg, reads_backups=True, reads_schedule=True)
    other = config.backup_paths(cfg, 'b2')
    other.settings.parent.mkdir(parents=True)
    other.settings.write_text(f'name=Other\ndestination={archive}\n')
    with pytest.raises(PbmError, match='overlaps Other'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert all(path.exists() for path in paths) and not list(elsewhere.iterdir())


def test_move_may_archive_inside_a_folder_backups_source(ready, tmp_path):
    # The archive sits beside the export, which a folder source may contain (2026-12-02).
    cfg, backup, proposal, paths = ready
    archive = proposal.source.removed_folder
    cfg = replace(cfg, reads_backups=True, reads_schedule=True, folder_backups=True)
    other = config.backup_paths(cfg, 'b2')
    other.settings.parent.mkdir(parents=True)
    other.settings.write_text(f'name=Library\nkind=folder\nsource={archive}\n'
                              f'destination={tmp_path / "away"}\n')
    with pytest.raises(PbmError, match='overlaps Library'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    other.settings.write_text(f'name=Library\nkind=folder\nsource={archive.parent}\n'
                              f'destination={tmp_path / "away"}\n')
    assert service.move_removed_photos(cfg, backup, proposal, now=NOW).target == archive / STAMP


@pytest.mark.parametrize('fail', ['rename', 'existing target', 'symlink parent', 'changed source'])
def test_partial_move_records_only_moved_paths_and_stops(ready, monkeypatch, fail, tmp_path):
    cfg, backup, proposal, paths = ready
    first, second, last = proposal.paths
    target = proposal.source.removed_folder / STAMP
    relative = second.relative_to(proposal.source.export_folder)
    real_rename = service._rename_new

    def rename(path, destination):
        if path == second:
            raise OSError('fixture rename failed')
        real_rename(path, destination)
        if fail == 'existing target':
            make_file(target, relative, b'keep')
        if fail == 'symlink parent':
            (target / relative.parent).symlink_to(tmp_path, target_is_directory=True)
        if fail == 'changed source':
            second.unlink()
            second.symlink_to(last)

    monkeypatch.setattr(service, '_rename_new', rename)
    result = service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert (result.moved, result.failed, result.folders_removed) == (1, 1, 1)
    assert result.error.startswith(f'{relative}:')
    assert last.exists() and second.exists() and not first.exists()
    assert entries(target) == [str(first.relative_to(proposal.source.export_folder))]
    if fail == 'existing target':
        assert (target / relative).read_bytes() == b'keep'
    if fail == 'symlink parent':
        assert not (tmp_path / relative.name).exists()


def test_move_refuses_an_export_at_the_top_of_its_volume_before_creating_anything(
        ready, monkeypatch):
    cfg, backup, proposal, paths = ready
    archive = proposal.source.removed_folder
    real_stat = Path.stat

    def stat_path(path, *, follow_symlinks=True):
        info = real_stat(path, follow_symlinks=follow_symlinks)
        if path == archive.parent:
            return SimpleNamespace(st_mode=info.st_mode, st_dev=info.st_dev + 1)
        return info

    monkeypatch.setattr(Path, 'stat', stat_path)
    with pytest.raises(PbmError, match='different volume'):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert not os.path.lexists(archive) and all(path.exists() for path in paths)


def test_a_failed_record_after_a_move_counts_the_file_as_moved(ready, monkeypatch):
    cfg, backup, proposal, paths = ready
    first, second, last = proposal.paths
    target = proposal.source.removed_folder / STAMP
    real_open = Path.open

    class FullDisk:
        def __init__(self, stream):
            self.stream, self.writes = stream, 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()

        def write(self, text):
            self.writes += 1
            if self.writes == 3:   # the header, the first file, then the second file
                raise OSError(28, 'No space left on device')
            return self.stream.write(text)

        def flush(self):
            self.stream.flush()

    def open_path(path, *args, **kwargs):
        stream = real_open(path, *args, **kwargs)
        return FullDisk(stream) if path.name == 'moved.txt' else stream

    monkeypatch.setattr(Path, 'open', open_path)
    result = service.move_removed_photos(cfg, backup, proposal, now=NOW)
    monkeypatch.undo()
    relative = second.relative_to(proposal.source.export_folder)
    assert (result.moved, result.failed) == (2, 0)
    assert result.error.startswith(f'{relative} was moved, but its line in moved.txt could not '
                                   'be confirmed.')
    assert not first.exists() and not second.exists() and last.exists()
    assert (target / relative).exists()
    assert entries(target) == [str(first.relative_to(proposal.source.export_folder))]


def test_an_uncreatable_record_moves_nothing_and_removes_the_empty_dated_folder(
        ready, monkeypatch):
    cfg, backup, proposal, paths = ready
    target = proposal.source.removed_folder / STAMP
    real_open = Path.open

    def open_path(path, *args, **kwargs):
        if path.name == 'moved.txt':
            raise OSError(28, 'No space left on device')
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', open_path)
    with pytest.raises(PbmError, match="Couldn't write moved.txt"):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert not os.path.lexists(target) and proposal.source.removed_folder.is_dir()
    assert all(path.exists() for path in paths)


def test_a_file_appearing_at_the_destination_is_never_replaced(ready, monkeypatch):
    # A file arriving at the destination during the move stops it. The rename
    # itself is exclusive: test_the_exclusive_rename_refuses_an_existing_file.
    cfg, backup, proposal, paths = ready
    first = proposal.paths[0]
    relative = first.relative_to(proposal.source.export_folder)
    target = proposal.source.removed_folder / STAMP
    real_check = proposals.checked_file

    def checked_file(path, export, *rest):
        found = real_check(path, export, *rest)
        if path == str(first) and not rest:   # the move's own check, not the review's
            make_file(target, relative, b'arrived')
        return found

    monkeypatch.setattr(proposals, 'checked_file', checked_file)
    result = service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert (result.moved, result.failed) == (0, 1)
    assert 'already exists' in result.error
    assert (target / relative).read_bytes() == b'arrived' and first.exists()


def test_exfat_falls_back_to_check_then_rename(tmp_path):
    source, destination = make_file(tmp_path, 'a.jpg', b'a'), tmp_path / 'b.jpg'

    def unsupported(source, destination):
        return errno.ENOTSUP

    service._rename_new(source, destination, unsupported)
    assert destination.read_bytes() == b'a' and not source.exists()
    other = make_file(tmp_path, 'c.jpg', b'c')
    with pytest.raises(FileExistsError):
        service._rename_new(other, destination, unsupported)
    assert destination.read_bytes() == b'a' and other.exists()
    with pytest.raises(OSError, match='Permission denied'):
        service._rename_new(other, tmp_path / 'd.jpg', lambda *_: errno.EACCES)


def test_the_exclusive_rename_refuses_an_existing_file(tmp_path):
    source, destination = make_file(tmp_path, 'a.jpg', b'a'), make_file(tmp_path, 'b.jpg', b'b')
    with pytest.raises(FileExistsError):
        service._rename_new(source, destination)
    assert destination.read_bytes() == b'b' and source.exists()
    service._rename_new(source, tmp_path / 'new.jpg')
    assert (tmp_path / 'new.jpg').read_bytes() == b'a' and not source.exists()


def test_the_rollback_leaves_a_replaced_dated_folder(ready, monkeypatch):
    cfg, backup, proposal, paths = ready
    target = proposal.source.removed_folder / STAMP
    real_open = Path.open

    def open_path(path, *args, **kwargs):
        if path.name == 'moved.txt':
            target.rmdir()
            target.mkdir()   # someone else's folder, at the same name
            raise OSError(28, 'No space left on device')
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', open_path)
    with pytest.raises(PbmError, match="Couldn't write moved.txt"):
        service.move_removed_photos(cfg, backup, proposal, now=NOW)
    assert target.is_dir() and all(path.exists() for path in paths)


def test_a_failed_flush_reports_the_record_as_unconfirmed(ready, monkeypatch):
    cfg, backup, proposal, paths = ready
    first = proposal.paths[0]
    target = proposal.source.removed_folder / STAMP
    real_open = Path.open

    class FailingFlush:
        def __init__(self, stream):
            self.stream, self.flushes = stream, 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()   # writes the buffered line after all

        def write(self, text):
            return self.stream.write(text)

        def flush(self):
            self.flushes += 1
            if self.flushes == 2:   # the header, then the first file
                raise OSError(5, 'Input/output error')
            self.stream.flush()

    def open_path(path, *args, **kwargs):
        stream = real_open(path, *args, **kwargs)
        return FailingFlush(stream) if path.name == 'moved.txt' else stream

    monkeypatch.setattr(Path, 'open', open_path)
    result = service.move_removed_photos(cfg, backup, proposal, now=NOW)
    monkeypatch.undo()
    relative = first.relative_to(proposal.source.export_folder)
    assert (result.moved, result.failed) == (1, 0)
    assert result.error.startswith(f'{relative} was moved, but its line in moved.txt could not '
                                   'be confirmed.')
    assert entries(target) == [str(relative)]
