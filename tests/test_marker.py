from datetime import date, datetime

import pytest

from pbm import marker


def test_missing(tmp_path):
    m = marker.read(tmp_path / "last-successful-backup")
    assert not m.exists and m.day is None and not m.covers(datetime(2026, 11, 8))


def test_old_format_counts_from_midnight(backup):
    m = marker.read(backup.marker("2026-11-08\n"))
    assert m.exists and m.day == date(2026, 11, 8) and not m.has_time
    assert m.covers(datetime(2026, 11, 8)) and not m.covers(datetime(2026, 11, 8, 2))


def test_phase_7_format(backup):
    m = marker.read(backup.marker("2026-11-08 03:16\n"))
    assert m.at == datetime(2026, 11, 8, 3, 16) and m.has_time
    assert m.covers(datetime(2026, 11, 8, 3, 16)) and not m.covers(datetime(2026, 11, 8, 3, 17))


# As the script's case patterns and `head -n 1` see them (test_backup_script).
@pytest.mark.parametrize("text", ["yesterday", "", "2026-11-08 \n", "2026-11-08\r\n",
                                  " 2026-11-08", "2026-11-08 3:16",
                                  "2026-11-08T03:16", "２０２６-11-08"])
def test_not_a_marker(backup, text):
    assert marker.read(backup.marker(text)).at is None


def test_unreadable(tmp_path):
    folder = tmp_path / "last-successful-backup"
    folder.mkdir()   # a folder where the file should be
    m = marker.read(folder)
    assert m.exists and m.error


def test_impossible_date_still_counts_as_the_script_compares_it(backup):
    m = marker.read(backup.marker("2026-13-40\n"))
    assert m.at is None and m.covers(datetime(2026, 12, 31))


# Failed attempts this period (since 2026-11-17 09:00), read the same way by
# the script (test_backup_script runs these too) and by marker.failures.
FAILURE_PERIOD = datetime(2026, 11, 17, 9)
FAILURE_CASES = [
    ("", 0),
    ("2026-11-17 09:00\n" * 3, 3),
    ("2026-11-16 09:00\n" * 9, 0),                        # all from the last period
    ("2026-11-16 23:59\n2026-11-17 09:00\n", 1),
    ("nonsense\n2026-11-17 9:00\n 2026-11-17 09:00\n2026-11-17 09:00\r\n" * 4, 0),
    ("2026-11-17 09:00\n" * 3 + "2026-11-17 09:15", 3),   # a cut-off last line isn't read
    ("2026-11-17 09:00\n" * 4, 4),
    ("x\n" * 20 + "2026-11-17 09:00\n" * 5, 0),           # only the first 20 lines
]


@pytest.mark.parametrize("content, count", FAILURE_CASES)
def test_failures_count_whole_well_formed_lines_from_this_period(tmp_path, content, count):
    path = tmp_path / "failed-attempts"
    path.write_text(content)
    assert marker.failures(path, FAILURE_PERIOD) == count


def test_failures_missing_symlink_or_folder_is_none(tmp_path):
    path = tmp_path / "failed-attempts"
    assert marker.failures(path, FAILURE_PERIOD) == 0
    target = tmp_path / "target"
    target.write_text("2026-11-17 09:00\n" * 4)
    path.symlink_to(target)
    assert marker.failures(path, FAILURE_PERIOD) == 0
    path.unlink()
    path.mkdir()
    assert marker.failures(path, FAILURE_PERIOD) == 0
