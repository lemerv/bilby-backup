import os

import pytest

from pbm import config, log_files, logs, proposals, service
from pbm.status import Monitor

FIRST = 'backup-2026-11-29_09-30-00.log'
LATER = 'backup-2026-11-30_09-30-00.log'
FINISHED = 'Backup finished: Sun Nov 29 09:31:00 AEDT 2026, exit code: 0\n'
STARTED = 'Backup started: Sun Nov 29 09:30:00 AEDT 2026\n'


def make_log(backup, *, name=FIRST, processed=200, end=FINISHED):
    log = backup.logs / name
    log.parent.mkdir(parents=True, exist_ok=True)
    summary = f'Processed: {processed} photos, missing: 0, error: 0\n'
    # As the script writes it: osxphotos's summary, then the script's copy.
    log.write_text(STARTED + summary + 'Final summary: ' + summary + end)
    return log


def write_list(log, *paths):
    target = log.with_suffix('.cleanup')
    target.write_bytes(b''.join(os.fsencode(path) + b'\0' for path in paths))
    return target


def make_file(export, name, data=b'photo'):
    path = export / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def photos(backup):
    cfg = config.load()
    return cfg, config.main_backup(cfg), make_log(backup)


def test_reader_validates_paths_and_counts_kinds(photos, tmp_path):
    cfg, backup, log = photos
    root = cfg.destination
    valid = [make_file(root, name) for name in ('a/Photo.HEIC', 'a/video.MOV', 'a/notes.xmp',
                                                'sub/other.txt')]
    outside = make_file(tmp_path, 'outside.JPG')
    symlink = root / 'link.jpg'
    symlink.symlink_to(valid[0])
    outside_parent = root / 'alias'
    outside_parent.symlink_to(tmp_path, target_is_directory=True)
    invalid = [outside, str(root / 'a/../a/Photo.HEIC'), symlink, make_file(root, '.hidden'),
               root / 'missing.jpg', root, valid[0].parent, 'relative.jpg',
               outside_parent / outside.name, f'{root}/a//Photo.HEIC']
    side = write_list(log, *valid, *invalid)
    found = proposals.read(cfg, backup)
    assert found is not None
    assert found.paths == tuple(p.resolve() for p in valid)
    assert (found.photos, found.videos, found.sidecars, found.other) == (1, 1, 1, 1)
    assert found.total_bytes == 20 and found.skipped == len(invalid)
    assert found.source.log == log and found.source.started.isoformat() == '2026-11-29T09:30:00'
    assert found.source.export_folder == root.resolve()
    assert found.source.identity.path == side
    assert found.source.identity.st_size == side.stat().st_size
    assert found.source.identity.st_mtime_ns == side.stat().st_mtime_ns
    assert found.source.processed == 200 and not found.over_threshold


def test_reader_uses_only_complete_entries_and_deduplicates(photos):
    cfg, backup, log = photos
    awkward = make_file(cfg.destination, 'new\nquote \' double " {foo} %.jpg')
    last = make_file(cfg.destination, 'could exist.jpg')
    side = write_list(log, awkward, b'\xff\xfe', awkward, b'')
    with side.open('ab') as file:
        file.write(os.fsencode(last))  # existing path, but missing its terminating NUL
    found = proposals.read(cfg, backup)
    assert found is not None
    assert found.paths == (awkward.resolve(),) and found.skipped == 4
    awkward.unlink()
    assert proposals.read(cfg, backup) is None


@pytest.mark.parametrize('end', [
    FINISHED,
    FINISHED.replace('code: 0', 'code: 1'),
    'Backup stopped: Sun Nov 29 09:31:00 AEDT 2026\n',
])
def test_newest_ended_log_blocks_older_list(photos, end):
    cfg, backup, log = photos
    candidate = make_file(cfg.destination, 'first.jpg')
    write_list(log, candidate)
    later = make_log(backup, name=LATER, end='')
    write_list(later, candidate)
    assert proposals.read(cfg, backup).source.log == log
    later.with_suffix('.cleanup').unlink()
    with later.open('a') as file:
        file.write(end)
    assert proposals.read(cfg, backup) is None
    assert Monitor(cfg=cfg).refresh().proposal is None


@pytest.mark.parametrize('folder_support', [True, False])
def test_reader_requires_current_export_and_a_photos_backup(photos, tmp_path, folder_support):
    from dataclasses import replace

    cfg, backup, log = photos
    cfg = replace(cfg, reads_schedule=True, folder_backups=folder_support)
    path = make_file(cfg.destination, 'photo.jpg')
    write_list(log, path)
    another = tmp_path / 'new export'
    another.mkdir()
    backup.settings.write_text(f'destination={another}\n')
    assert proposals.read(cfg, backup) is None
    added = config.backup_paths(cfg, 'b2')
    added.settings.parent.mkdir(parents=True)
    added.settings.write_text(f'kind=folder\nsource={another}\n')
    write_list(make_log(added), path)
    assert proposals.read(cfg, added) is None
    assert Monitor(cfg=cfg.for_backup(added)).refresh().proposal is None


def test_reader_rejects_a_symlink_or_nonregular_list(photos):
    cfg, backup, log = photos
    side = write_list(log, make_file(cfg.destination, 'first.jpg'))
    linked = side.with_suffix('.data')
    side.rename(linked)
    side.symlink_to(linked)
    assert proposals.read(cfg, backup) is None
    side.unlink()
    os.mkfifo(side)
    assert proposals.read(cfg, backup) is None


def test_monitor_caches_list_identity_and_drops_moved_files(photos):
    cfg, backup, log = photos
    log = make_log(backup, processed=99)
    path = make_file(cfg.destination, 'first.jpg')
    side = write_list(log, path)
    monitor = Monitor(cfg=cfg)
    first = monitor.refresh().proposal
    assert first is not None and first.over_threshold
    assert monitor.refresh().proposal is first
    path.unlink()
    assert monitor.refresh().proposal is None
    next_path = make_file(cfg.destination, 'other.jpg')
    side = write_list(log, next_path)
    os.utime(side, ns=(side.stat().st_atime_ns, side.stat().st_mtime_ns + 1_000_000))
    assert monitor.refresh().proposal.paths == (next_path.resolve(),)


# osxphotos prints its summary, then the clean-up line, then (with --verbose)
# one "Running command:" line per listed file: with a long list the summary
# lies beyond the readers' 256 KB tail (osxphotos 0.78 cli/export.py). The
# script copies the summaries just before its finished line.
SUMMARY = ('Processed: {} photos, exported: {}, updated: 0, skipped: 0, '
           'updated EXIF data: 0, missing: 33, error: {}, touched date: 0\n')
RETRY_LINE = 'Retrying after downloading 2 evicted sidecars\n'


def padding(size, text='Skipping up to date file /export/2024/{:06}.jpg\n'):
    # Whole lines of exactly `size` bytes (any size from 40 up), independent of
    # the temporary path.
    lines, used = [], 0
    while size - used >= 2 * 50:
        lines.append(text.format(len(lines)))
        used += len(lines[-1])
    rest = size - used
    lines.append('#' * (rest - 1) + '\n')
    return ''.join(lines)


def cleanup_output(size):
    command = ('Running command: "printf \'%s\\0\' \'/export/2024/{:06}.jpg\' '
               '>> "$PBM_CLEANUP_LIST""\n')
    return 'Running cleanup command on /export\n' + padding(size, command)


BIG = 600 * 1024   # longer than the head and tail together


def finished_log(backup, body, *, first=None, final=None):
    log = backup.logs / LATER
    log.parent.mkdir(parents=True, exist_ok=True)
    copies = (f'First pass summary: {first}' if first else '') + (
        f'Final summary: {final}' if final else '')
    log.write_text(body + copies + FINISHED + 'Clean-up list: 1 files\n')
    return log


def test_final_summary_after_a_long_cleanup_list_is_found(photos):
    cfg, backup, _ = photos
    path = make_file(cfg.destination, 'gone.jpg')
    summary = SUMMARY.format(2700, 5, 0)
    head = STARTED + padding(BIG)
    log = finished_log(backup, head + summary + cleanup_output(BIG), final=summary)
    size = log.stat().st_size
    assert logs.HEAD_BYTES < len(head) and len(head) + len(summary) < size - log_files.TAIL_BYTES
    write_list(log, path)
    assert log_files.newest_finished(backup.logs) == (log_files.find_runs(backup.logs)[-1], 2700)
    scanned = logs.scan(log).state
    assert scanned.summary == logs.read_all(log).summary
    assert scanned.summary['processed'] == 2700 and scanned.summary['error'] == 0
    found = proposals.read(cfg, backup)
    assert found is not None and found.source.processed == 2700
    shown = Monitor(cfg=cfg).refresh().proposal
    assert shown == found
    cfg.lock.touch()
    result = service.move_removed_photos(cfg, backup, shown)
    assert result.moved == 1 and result.error is None and not path.exists()


def test_two_long_passes_add_their_work_and_take_the_last_count(photos):
    cfg, backup, _ = photos
    first, final = SUMMARY.format(2700, 10, 0), SUMMARY.format(2701, 2, 0)
    body = (STARTED + padding(BIG) + first + cleanup_output(BIG) + RETRY_LINE
            + padding(BIG) + final + cleanup_output(BIG))
    log = finished_log(backup, body, first=first, final=final)
    write_list(log, make_file(cfg.destination, 'gone.jpg'))
    assert log_files.newest_finished(backup.logs)[1] == 2701
    scanned, full = logs.scan(log).state, logs.read_all(log)
    assert scanned.summary == full.summary
    assert scanned.summary['processed'] == 2701 and scanned.summary['exported'] == 12
    assert scanned.retry == full.retry == 2
    assert scanned.first_summary == full.first_summary
    assert proposals.read(cfg, backup).source.processed == 2701
    assert Monitor(cfg=cfg).refresh().proposal.source.processed == 2701


def test_a_log_without_the_scripts_final_summary_has_no_eligible_count(photos):
    cfg, backup, _ = photos
    summary = SUMMARY.format(2700, 0, 0)
    log = finished_log(backup, STARTED + summary)
    write_list(log, make_file(cfg.destination, 'gone.jpg'))
    assert log_files.newest_finished(backup.logs)[1] == 0
    assert proposals.read(cfg, backup) is None


def test_a_failed_final_pass_is_ineligible(photos):
    cfg, backup, _ = photos
    first, final = SUMMARY.format(2700, 1, 0), SUMMARY.format(2701, 0, 3)
    log = finished_log(backup, STARTED + first + RETRY_LINE + final, first=first, final=final)
    write_list(log, make_file(cfg.destination, 'gone.jpg'))
    assert log_files.newest_finished(backup.logs)[1] == 0


def test_an_impossibly_long_count_is_left_out(photos):
    cfg, backup, _ = photos
    summary = f'Processed: {"9" * 5000} photos, missing: 0, error: 0\n'
    log = finished_log(backup, STARTED + summary, final=summary)
    write_list(log, make_file(cfg.destination, 'gone.jpg'))
    assert log_files.newest_finished(backup.logs)[1] == 0
    assert 'processed' not in logs.scan(log).state.summary
    assert log_files.summary_counts('Processed: 123456789012345678 photos') == {
        'processed': 123456789012345678}


@pytest.mark.parametrize('at', [-60, -48, -47, -46, -1, 0, 1, 2, 47, 48, 60])
def test_a_retry_at_the_head_boundary_is_found(tmp_path, at):
    first, final = SUMMARY.format(2700, 10, 1), SUMMARY.format(2701, 2, 0)
    before = STARTED + padding(40 * 1024) + first
    before += padding(logs.HEAD_BYTES + at - len(before))
    log = tmp_path / LATER
    end = 'Backup finished: x, exit code: 0\n'
    log.write_text(before + RETRY_LINE + padding(BIG) + final + end)
    assert log.read_bytes().index(RETRY_LINE.encode()) == logs.HEAD_BYTES + at
    scanned, full = logs.scan(log).state, logs.read_all(log)
    assert scanned.retry == full.retry == 2
    assert scanned.first_summary == full.first_summary
    assert scanned.summary == full.summary and scanned.summary['exported'] == 12


@pytest.mark.parametrize('at', [-60, -48, -47, -46, -1, 0, 1, 2, 60])
def test_a_retry_at_the_tail_boundary_is_found(tmp_path, at):
    first, final = SUMMARY.format(2700, 10, 1), SUMMARY.format(2701, 2, 0)
    end = padding(4096) + final + 'Backup finished: x, exit code: 0\n'
    after = RETRY_LINE + padding(log_files.TAIL_BYTES - at - len(RETRY_LINE) - len(end)) + end
    body = STARTED + padding(BIG) + first
    log = tmp_path / LATER
    log.write_text(body + after)
    size = log.stat().st_size
    assert log.read_bytes().index(RETRY_LINE.encode()) == size - log_files.TAIL_BYTES + at
    scanned, full = logs.scan(log).state, logs.read_all(log)
    assert scanned.retry == full.retry == 2
    assert scanned.first_summary == full.first_summary
    assert scanned.summary == full.summary and scanned.summary['exported'] == 12


@pytest.mark.parametrize('shift', [-1, 0, 1])
def test_the_retry_window_keeps_a_summary_on_its_first_byte(tmp_path, shift):
    # The first summary starts exactly RETRY_WINDOW bytes before the retry line
    # (shift 0), or one byte either side of it.
    first = SUMMARY.format(2700, 10, 1)
    gap = padding(logs.RETRY_WINDOW - len(first) + shift)
    body = STARTED + padding(BIG) + first + gap + RETRY_LINE + padding(BIG)
    log = tmp_path / LATER
    log.write_text(body)
    data = log.read_bytes()
    assert data.index(RETRY_LINE.encode()) - data.index(first.encode()) == (
        logs.RETRY_WINDOW + shift)
    scanned = logs.scan(log).state
    assert scanned.retry == 2
    assert (scanned.first_summary is not None) == (shift <= 0)
