"""The folder reader against captured GNU output and incomplete real-log shapes."""
import json
from pathlib import Path

import pytest

from pbm import folder_log, history, logs, status

FIXTURES = Path(__file__).parent / 'fixtures/rsync'
SETTINGS = ('Settings: kind=folder, source=/Original/.hidden, source_uuid=, frequency=daily, '
            'weekday=sun, start_hour=2, destination=/Copies')


def state(text):
    found = logs.RunState()
    found.feed_lines(logs.decode((text + '\n').encode()))
    return found


def test_raw_first_copy_and_update_stats_from_captured_runs():
    captured = json.loads((FIXTURES / 'gnu-archive-runs.json').read_text())
    first = state(captured[0]['stdout'])
    assert first.folder_mode and first.summary['copied'] == 10
    update = state(captured[2]['stdout'])
    assert update.summary == dict(copied=0, updated=3, removed=6, moved=9, skipped=1, error=0)


def test_preview_is_not_completed_work_and_brake_is_warning():
    captured = json.loads((FIXTURES / 'gnu-archive-runs.json').read_text())
    found = state(SETTINGS + '\n' + captured[1]['stdout'] +
                  'Folder brake: removals=6 mirror=10\n'
                  'Backup finished: Sun Nov 15 20:00:00 AEDT 2026, exit code: 0')
    assert found.summary is None and found.brake == 6
    assert found.outcome is logs.Outcome.WARNING


def test_progress_carriage_returns_and_completed_counts(tmp_path):
    captured = json.loads((FIXTURES / 'gnu-progress-run.json').read_text())
    path = tmp_path / 'progress.log'
    path.write_text(SETTINGS + '\nFolder preview: transfers=1\nFolder copy started\n')
    follower = logs.Follower(path)
    found = logs.RunState()
    for chunk in follower.chunks():
        found.feed_lines(chunk)
    with path.open('ab') as stream:
        stream.write(b'PBM_FILE|>f+++++++++|3145728|.state.json\n\r 32,768B 1% 0B/s\r')
    for chunk in follower.chunks():
        found.feed_lines(chunk)
    assert found.current == '.state.json' and found.current_bytes == 32768
    assert found.n == 0 and found.total == 1
    parsed = state(SETTINGS + '\nFolder copy started\n' + captured['stdout'])
    assert parsed.current_bytes == 3145728 and parsed.n == 1


def test_stopped_missing_source_and_incomplete_runs():
    found = state(SETTINGS + '\nSource not available: /Original\n'
                  'Backup finished: Sun Nov 15 20:00:00 AEDT 2026, exit code: 0')
    assert found.source_unavailable and found.outcome is logs.Outcome.UNAVAILABLE
    stopped = state(SETTINGS + '\nBackup stopped: Sun Nov 15 20:00:00 AEDT 2026')
    assert stopped.outcome is logs.Outcome.STOPPED
    assert state(SETTINGS).outcome is logs.Outcome.UNFINISHED


def test_failed_raw_capture_and_optional_finder_tag_warning():
    record = json.loads((FIXTURES / 'gnu-usb-runs.json').read_text())[0]
    found = state(record['stdout'] + record['stderr'])
    assert found.errors >= 1 and found.summary['error'] >= 1
    warning = state('Missing abbreviated xattr value, com.apple.metadata:_kMDItemUserTags, '
                    'for "test"')
    assert warning.errors == 0 and warning.warnings == 1


def test_summary_wrapper_and_delimiters_in_names():
    found = state(SETTINGS.replace('/Original/.hidden', '/Original/a, b') +
                  '\nFolder copy started\nPBM_FILE|>f+++++++++|3|a|b.txt\n'
                  'Folder summary: copied=1 updated=2 removed=3 skipped=4 error=0\n')
    assert found.options.source == '/Original/a, b'
    assert found.current == 'a|b.txt'
    assert found.summary['moved'] == 5


@pytest.mark.parametrize(('setting', 'keeps', 'evidence'), [
    ('', True, 'updated 2, moved to Removed 5'),
    (', keep_removed=yes', True, 'updated 2, moved to Removed 5'),
    (', keep_removed=no', False, 'overwritten 2, deleted 3'),
    (', keep_removed=no, removal_stop=25', False, 'overwritten 2, deleted 3'),
    (', keep_removed=no, removal_stop=never', False, 'overwritten 2, deleted 3'),
])
def test_folder_retention_is_from_the_logs_settings_line(tmp_path, setting, keeps, evidence):
    header = SETTINGS.replace(', destination=', setting + ', paused_until=resume, destination=')
    mode = 'Folder mode: exact mirror (deleted and replaced files are not kept)'
    assert logs.parse_line(mode) == logs.Event(logs.Kind.NOTE, mode)
    path = tmp_path / 'backup-2026-11-15_20-00-00.log'
    path.write_text(header + ('\n' + mode if not keeps else '') +
                    '\nFolder summary: copied=1 updated=2 removed=3 skipped=4 error=0\n'
                    'Backup finished: Sun Nov 15 20:00:04 AEDT 2026, exit code: 0\n')
    run, = logs.find_runs(tmp_path)
    found = logs.read_all(path)
    assert found.outcome is logs.Outcome.COMPLETED and found.errors == 0
    assert found.options.keep_removed is keeps
    assert ('keep_removed' in found.options.recorded) is bool(setting)
    assert found.options.paused_until == 'resume'
    assert 'Settings: ' + found.options.describe() == header
    assert evidence in status.counts_text(status.run_info(run, found))
    row, = history.History().rows([run])
    key = status.old_files_key(row.options)
    assert row.options.keep_removed is keeps
    assert row.count(key) == (5 if keeps else 3)


@pytest.mark.parametrize('line', ['', '\x00', 'PBM_FILE|', 'Folder summary: copied=no',
                                  'Number of files: ' + '9' * 5000, '32B 1% bad',
                                  'Settings: kind=folder, broken'])
def test_malformed_input_never_raises(line):
    folder_log.parse(line)
    logs.parse_line(line)


def test_only_labelled_rsync_lines_are_file_lines():
    assert folder_log.parse('>f+++++++++|6|photo.jpg') is None
    assert folder_log.parse('*deleting  |0|gone.txt') is None
    labelled = folder_log.parse('PBM_FILE|>f+++++++++|6|photo.jpg')
    assert labelled is not None and labelled.kind == 'FOLDER_FILE'


def test_an_ignored_override_is_a_note():
    line = ('Allowed removals ignored: confirmed with keep_removed=yes, '
            'now keep_removed=no')
    record = folder_log.parse(line)
    assert record is not None and record.kind == 'NOTE' and record.text == line
