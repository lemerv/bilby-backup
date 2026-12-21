"""Repository runner + real GNU rsync, restricted to pytest's throwaway folders."""
from pathlib import Path

import pytest

from pbm import logs
from test_backup_script import REQUEST_SECONDS, request_text, run_script
from test_multiple_script import extra

GNU = Path('/opt/homebrew/bin/rsync')


@pytest.mark.skipif(not GNU.is_file(), reason='Homebrew rsync is not installed')
def test_real_copy_brake_override_archives_and_never_writes_source(tmp_path):
    source = tmp_path / 'Original'
    source.mkdir()
    (source / '.state.json').write_text('{"v":1}')
    (source / 'keep.txt').write_text('keep')
    (source / 'gone.txt').write_text('archive me')
    state, destination = extra(tmp_path, other=f'kind=folder\nsource={source}\n')
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    first = run_script(tmp_path, raw=b'enabled=no\n', now='2026-11-14 10:00', folder_rsync=GNU)[0]
    assert first.returncode == 0, first.stderr
    mirror = destination / 'Original'
    assert {p.name: p.read_bytes() for p in mirror.iterdir()} == before
    assert {p.name: p.read_bytes() for p in source.iterdir()} == before
    (source / '.state.json').write_text('{"version":2,"updated":true}')
    (source / 'gone.txt').unlink()
    second = run_script(tmp_path, raw=b'enabled=no\n', now='2026-11-15 10:00',
                        folder_rsync=GNU)[0]
    assert second.returncode == 0 and (mirror / 'gone.txt').exists()
    assert (state / 'last-successful-backup').read_text() == '2026-11-14 10:00\n'
    (state / 'run-now').write_text(request_text(REQUEST_SECONDS + 86400) +
                                  'backup=b2\nallow_removals=yes\nkeep_removed=yes\n')
    third = run_script(tmp_path, raw=b'enabled=no\n', now='2026-11-15 10:00',
                       folder_rsync=GNU)[0]
    assert third.returncode == 0, third.stderr
    assert not (mirror / 'gone.txt').exists()
    archive = destination / 'Removed/2026-11-15 10-00'
    assert (archive / '.state.json').read_bytes() == before['.state.json']
    assert (archive / 'gone.txt').read_bytes() == before['gone.txt']
    assert {p.name: p.read_bytes() for p in source.iterdir()} == {
        '.state.json': b'{"version":2,"updated":true}', 'keep.txt': b'keep'}
    newest = sorted((tmp_path / 'home/Library/Logs/osxphotos-backup/b2').glob('*.log'))[-1]
    result = logs.read_all(newest)
    assert result.outcome is logs.Outcome.COMPLETED
    assert result.summary['updated'] == 1 and result.summary['removed'] == 1
    assert result.summary['moved'] == 2


@pytest.mark.skipif(not GNU.is_file(), reason='Homebrew rsync is not installed')
def test_real_exact_mirror_brake_and_switching_modes(tmp_path):
    source = tmp_path / 'Original'
    source.mkdir()
    edited = source / 'edited'
    edited.write_text('first')
    (source / 'gone').write_text('delete me')
    state, destination = extra(tmp_path, other=f'kind=folder\nsource={source}\nkeep_removed=no\n')
    settings_file = state / 'backup-settings'
    original_settings = settings_file.read_text()
    mirror = destination / source.name
    removed = destination / 'Removed'

    def run_on(day):
        result = run_script(tmp_path, raw=b'enabled=no\n', now=f'2026-11-{day} 10:00',
                            folder_rsync=GNU)[0]
        assert result.returncode == 0, result.stderr
        newest = sorted((tmp_path / 'home/Library/Logs/osxphotos-backup/b2').glob('*.log'))[-1]
        return logs.read_all(newest)

    assert run_on(14).outcome is logs.Outcome.COMPLETED
    assert not removed.exists()
    edited.write_text('second version')
    (source / 'gone').unlink()
    stopped = run_on(15)
    assert stopped.brake == 1
    assert (mirror / 'gone').exists() and (mirror / edited.name).read_text() == 'first'
    assert not removed.exists()
    assert (state / 'last-successful-backup').read_text() == '2026-11-14 10:00\n'
    (state / 'run-now').write_text(request_text(REQUEST_SECONDS + 86400) +
                                  'backup=b2\nallow_removals=yes\nkeep_removed=no\n')
    exact = run_on(15)
    assert exact.outcome is logs.Outcome.COMPLETED
    assert exact.summary['removed'] == exact.summary['updated'] == 1
    assert not (mirror / 'gone').exists()
    assert (mirror / edited.name).read_text() == 'second version'
    assert not removed.exists()

    settings_file.write_text(original_settings.replace('keep_removed=no', 'keep_removed=yes'))
    edited.write_text('third version is longer')
    assert run_on(16).outcome is logs.Outcome.COMPLETED
    earlier = removed / '2026-11-16 10-00' / edited.name
    assert earlier.read_text() == 'second version'

    settings_file.write_text(original_settings)
    edited.write_text('fourth version is longer still')
    assert run_on(17).outcome is logs.Outcome.COMPLETED
    assert (mirror / edited.name).read_text() == edited.read_text()
    assert list(removed.iterdir()) == [earlier.parent]
    assert earlier.read_text() == 'second version'

    settings_file.write_text(original_settings.replace('keep_removed=no', 'keep_removed=yes'))
    edited.write_text('fifth version')
    assert run_on(18).outcome is logs.Outcome.COMPLETED
    assert (removed / '2026-11-18 10-00' / edited.name).read_text() == (
        'fourth version is longer still')
    assert earlier.read_text() == 'second version'
