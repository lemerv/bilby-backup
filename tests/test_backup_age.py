"""Schedule-aware absence severity, independent of retry/check frequency."""
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from pbm import config, settings, status


@pytest.mark.parametrize('frequency,period', [('daily', 1), ('weekly', 7)])
@pytest.mark.parametrize('missed,hue', [(0, 'unavailable'), (1, 'unavailable'),
                                      (2, 'unavailable'), (3, 'warning'),
                                      (4, 'warning'), (5, 'failed'), (6, 'failed')])
@pytest.mark.parametrize('missing', ['source', 'destination'])
def test_absence_escalates_by_closed_schedule_periods(
        backup, monkeypatch, tmp_path, frequency, period, missed, hue, missing):
    backup.launchctl(monkeypatch, 'idle.txt')
    c = config.load()
    c.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    c = config.load()
    source = tmp_path / 'Originals'
    destination = tmp_path / 'Copies'
    source.mkdir()
    destination.mkdir()
    b = settings.create_backup(c, settings.Options(
        name='Archive', kind='folder', source=str(source), destination=str(destination),
        frequency=frequency, weekday='sun', start_hour=9))
    scoped = c.for_backup(b)
    settings.save(scoped, replace(settings.read(b).options, enabled=True))
    (source if missing == 'source' else destination).rmdir()
    # The period that succeeded is not missed; the current period is still open.
    success = datetime(2026, 11, 1, 10)
    b.marker.write_text(f'{success:%Y-%m-%d %H:%M}')
    boundary = success.replace(hour=9) + timedelta(days=(missed + 1) * period)
    monitor = status.Monitor(scoped)
    found = monitor.refresh(boundary)
    expected = status.Kind.SOURCE_UNAVAILABLE if missing == 'source' else status.Kind.UNAVAILABLE
    assert found.kind.value is expected
    assert found.missed_periods == missed
    assert found.indicator == (expected.value if missed < 3 else hue)
    before = monitor.refresh(boundary - timedelta(seconds=1))
    assert before.missed_periods == max(0, missed - 1)
    assert ('scheduled backup' in found.detail) == bool(missed)
    # A new success resets the count even if the drive has gone away again.
    b.marker.write_text(f'{boundary:%Y-%m-%d %H:%M}')
    reset = monitor.refresh(boundary + timedelta(minutes=1))
    assert reset.missed_periods == 0 and reset.indicator == expected.value
    # Off and paused backups keep their neutral indicators.
    b.marker.write_text(f'{success:%Y-%m-%d %H:%M}')
    settings.save(scoped, replace(settings.read(b).options, enabled=False))
    assert monitor.refresh(boundary).indicator == 'off'
    settings.save(scoped, replace(settings.read(b).options, enabled=True,
                  paused_until=f'{boundary + timedelta(days=1):%Y-%m-%d %H:%M}'), now=boundary)
    assert monitor.refresh(boundary).indicator == 'paused'


def test_never_succeeded_counts_from_first_recorded_attempt(backup, monkeypatch):
    backup.launchctl(monkeypatch, 'idle.txt')
    backup.log('destination_unavailable.log', 'backup-2026-11-01_03-00-00.log')
    monitor = status.Monitor()
    for day, count, hue in ((1, 0, 'unavailable'), (3, 2, 'unavailable'),
                            (4, 3, 'warning'), (6, 5, 'failed')):
        # Repeated checks and missing-destination logs are not extra missed backups.
        if day > 1:
            backup.log('destination_unavailable.log', f'backup-2026-11-{day:02d}_03-00-00.log')
        found = monitor.refresh(datetime(2026, 11, day, 12))
        assert found.missed_periods == count and found.indicator == hue


def test_no_success_or_attempt_does_not_invent_missed_backups(backup, monkeypatch):
    backup.launchctl(monkeypatch, 'idle.txt')
    found = status.Monitor().refresh(datetime(2026, 11, 30))
    assert found.missed_periods == 0


@pytest.mark.parametrize('frequency,elapsed,age', [
    ('daily', 0, 'today'), ('daily', 1, '1 day ago'), ('daily', 3, '3 days ago'),
    ('weekly', 0, 'this week'), ('weekly', 6, 'this week'),
    ('weekly', 7, '1 week ago'), ('weekly', 21, '3 weeks ago'),
])
def test_last_success_keeps_date_and_adds_schedule_age(
        backup, monkeypatch, frequency, elapsed, age):
    backup.launchctl(monkeypatch, 'idle.txt')
    backup.marker('2026-10-31 09:00')
    found = status.Monitor().refresh(datetime(2026, 11, 1))
    found = replace(found, schedule=replace(found.schedule, frequency=frequency))
    text = status.success_text(found, datetime(2026, 10, 31, 12) + timedelta(days=elapsed))
    assert text.endswith(f'({age})') and '09:00' in text
    compact = status.success_text(found, datetime(2026, 10, 31, 12) + timedelta(days=elapsed),
                                  compact=True)
    assert compact == f'31 Oct ({age})'


def test_age_across_year_and_future_marker(backup, monkeypatch):
    backup.launchctl(monkeypatch, 'idle.txt')
    backup.marker('2025-12-31 09:00')
    found = status.Monitor().refresh(datetime(2026, 1, 2))
    assert status.success_text(found, datetime(2026, 1, 2)) == '31 Dec 2025 09:00 (2 days ago)'
    future = status.Monitor().refresh(datetime(2025, 12, 30))
    assert future.missed_periods == 0
    assert status.success_text(future, datetime(2025, 12, 30)).endswith('(today)')
