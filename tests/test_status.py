import time
from pathlib import Path
from datetime import date, datetime, timedelta

import pytest

from pbm import status
from pbm.settings import Options
from pbm.status import Kind, Monitor

NOW = datetime(2026, 11, 8, 4, 0, 0)


def monitor() -> Monitor:
    return Monitor()


def fresh(path) -> None:
    # The log grew a moment ago.
    t = time.time()
    import os
    os.utime(path, (t, t))


def test_running_with_progress(backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    path = backup.log("interrupted.log")
    fresh(path)
    s = monitor().refresh()
    assert s.kind.value is Kind.RUNNING
    assert "launchctl print" in s.kind.source and path.name in s.kind.source
    p = s.progress.value
    assert (p.n, p.total, p.current) == (2, 3, "Beach (2) [copy].jpg")
    assert s.last_result is None
    assert s.interval.value == 900 and "launchctl" in s.interval.source


def test_running_but_stalled(backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    old = time.time() - 30 * 60
    backup.log("interrupted.log", mtime=old)
    s = monitor().refresh()
    assert s.kind.value is Kind.STALLED
    assert "30 minutes" in s.detail
    assert s.progress is not None   # still the running run's progress


def test_stall_minutes_override(backup, monkeypatch):
    monkeypatch.setenv("PBM_STALL_MINUTES", "60")
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("interrupted.log", mtime=time.time() - 30 * 60)
    assert monitor().refresh().kind.value is Kind.RUNNING


def test_running_before_a_log_exists(backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("completed.log")
    s = monitor().refresh()
    assert s.kind.value is Kind.RUNNING and s.progress is None
    assert s.last_result.value.path.name == "backup-2026-11-08_03-16-02.log"
    assert "hasn't started a log yet" in s.detail


@pytest.mark.parametrize("fixture, kind", [("completed.log", Kind.COMPLETED),
                                           ("failed_errors.log", Kind.FAILED),
                                           ("failed_no_summary.log", Kind.FAILED),
                                           ("failed_osxphotos.log", Kind.FAILED),
                                           ("interrupted.log", Kind.INTERRUPTED),
                                           ("half_written.log", Kind.INTERRUPTED),
                                           ("empty.log", Kind.INTERRUPTED)])
def test_not_running_shows_the_last_runs_end(backup, monkeypatch, fixture, kind):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log(fixture)
    s = monitor().refresh()
    # Not running: a failure shows as such; otherwise what's due next (no
    # success marker here, so the first export).
    assert s.kind.value is (kind if kind is Kind.FAILED else Kind.FIRST)
    assert s.progress is None   # an ended run's progress is history, never current
    assert s.last_result is not None


def test_failed_says_why(backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle_failed.txt")
    backup.log("failed_errors.log")
    s = monitor().refresh()
    assert "Export reported missing files or errors" in s.detail
    assert s.last_result.value.count("missing") == 1


def test_idle_without_logs(backup, monkeypatch):
    backup.launchctl(monkeypatch, "never_ran.txt")
    s = monitor().refresh()
    assert s.kind.value is Kind.FIRST and s.run is None and s.last_result is None


def test_not_loaded(backup, monkeypatch):
    backup.launchctl(monkeypatch, None)
    backup.log("completed.log")
    s = monitor().refresh()
    assert s.kind.value is Kind.FIRST
    assert s.agent.value.loaded is False
    assert not any("isn't loaded" in n for n in s.notes)   # the setup callout explains it


def test_launchd_unknown(backup, monkeypatch):
    monkeypatch.setenv("PBM_LAUNCHCTL", str(backup.root / "no-such-launchctl"))
    backup.log("interrupted.log")
    s = monitor().refresh()
    assert s.kind.value is Kind.UNKNOWN and "Couldn't ask launchd" in s.detail


def test_only_the_newest_log_can_be_running(backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("interrupted.log", "backup-2026-11-07_03-00-00.log")
    fresh(backup.log("interrupted.log", "backup-2026-11-08_03-16-02.log"))
    s = monitor().refresh()
    assert s.kind.value is Kind.RUNNING
    last = s.last_result.value
    assert last.path.name == "backup-2026-11-07_03-00-00.log"
    assert status.outcome_kind(last, s.run.value.path) is Kind.INTERRUPTED
    assert status.outcome_kind(s.run.value, s.run.value.path) is Kind.RUNNING


def test_skipped_this_period(backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    backup.marker(date.today().isoformat())
    s = monitor().refresh()
    midnight = datetime.combine(date.today(), datetime.min.time())
    assert s.skipped_period and s.last_success.value == midnight
    assert "success marker" in s.last_success.source
    assert s.schedule == Options() and s.period_start == midnight
    assert not s.success_has_time and status.success_text(s, datetime.now()).endswith(
        "(today; the day only)")
    backup.marker((date.today() - timedelta(days=1)).isoformat())
    assert not monitor().refresh().skipped_period


def test_weekly_schedule_and_destination_follow_the_settings(backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    script = backup.root / "backup.sh"
    settings_file = backup.state / "backup-settings"
    settings_file.write_text("frequency=weekly\nweekday=sun\nstart_hour=2\n"
                             f"destination={backup.root / 'elsewhere'}\n")
    backup.marker("2026-11-08 02:10")                              # a Sunday
    wednesday = datetime(2026, 11, 11, 9, 0)
    script.write_text('SETTINGS_FILE="$HOME/x"\nUNAVAILABLE_FILE="$HOME/y"\n')
    s = monitor().refresh(wednesday)
    assert s.schedule.frequency == "weekly" and s.skipped_period
    assert s.period_start == datetime(2026, 11, 8, 2, 0)
    assert s.destination == str(backup.root / "elsewhere") and s.destination_there is False
    text = "\n".join(status.describe(s, wednesday))
    assert "Weekly on Sunday, from 02:00" in text and "(not there now)" in text
    assert "iCloud Drive" not in text


def test_interval_falls_back_to_the_plist(backup, monkeypatch, tmp_path):
    import plistlib
    plist = backup.root / "agent.plist"
    plist.write_bytes(plistlib.dumps({"Label": "io.github.lemerv.bilby-backup.job",
                                      "StartInterval": 600}))
    backup.launchctl(monkeypatch, "no_interval.txt")
    s = monitor().refresh()
    assert s.interval.value == 600 and s.interval.source == "the plist's StartInterval"


def test_refresh_reads_only_new_bytes(backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    path = backup.log("interrupted.log")
    m = monitor()
    first = m.refresh()
    assert first.bytes_read == path.stat().st_size
    assert m.refresh().bytes_read == 0
    added = b"Exporting IMG_0003.mov (CCCC-3.mov) (3/3)\n"
    with path.open("ab") as out:
        out.write(added)
    s = m.refresh()
    assert s.bytes_read == len(added) and s.progress.value.n == 3
    # Finishing: the same log, new lines; launchd still says running.
    with path.open("ab") as out:
        out.write(b"Processed: 3 photos, exported: 3, missing: 0, error: 0\n"
                  b"Backup finished: Sun Nov  8 03:20:41 AEDT 2026, exit code: 0\n")
    s = m.refresh()
    assert s.kind.value is Kind.RUNNING and s.progress is None
    assert s.last_result.value.count("exported") == 3


def test_a_new_log_is_picked_up(backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log", "backup-2026-11-07_03-00-00.log")
    m = monitor()
    assert m.refresh().kind.value is Kind.FIRST
    backup.launchctl(monkeypatch, "running.txt")
    fresh(backup.log("interrupted.log", "backup-2026-11-08_03-16-02.log"))
    s = m.refresh()
    assert s.kind.value is Kind.RUNNING
    assert s.last_result.value.path.name == "backup-2026-11-07_03-00-00.log"


def test_describe_names_its_sources(backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    fresh(backup.log("interrupted.log"))
    lines = status.describe(monitor().refresh())
    text = "\n".join(lines)
    assert "Progress:      2 of 3" in text
    assert "launchd doesn't say when the next check is" in text
    assert "iCloud uploads" not in text     # the test's export folder isn't in iCloud Drive


def test_wording():
    assert status.minutes(30) == "30 seconds"
    assert status.minutes(125 * 60) == "2 hours 5 minutes"
    assert status.interval_text(900) == "every 15 minutes"
    assert status.clock(NOW.replace(hour=3), NOW) == "03:00"
    assert status.clock(NOW - timedelta(days=2), NOW) == "6 Nov 04:00"
    assert Kind.STALLED.title == "Running, stalled"


def test_exit_zero_with_missing_completes_and_records_run_settings(backup, monkeypatch):
    from pbm.settings import Options
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed_missing.log")
    s = monitor().refresh()
    assert s.kind.value is Kind.FIRST          # no success marker in this test
    assert s.last_result.value.options == Options(True, False)
    text = "\n".join(status.describe(s))
    assert "Last result:   Completed, 450 missing" in text
    assert "Run settings:  Shared albums skipped   [" in text
    assert "\n               Missing items don't fail the run" in text


# --- a retried run ------------------------------------------------------------------

def test_retrying_is_running_with_first_pass_progress(backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    fresh(backup.log("retrying.log"))
    s = monitor().refresh()
    assert s.kind.value is Kind.RUNNING
    assert s.detail.startswith("Retrying after downloading 2 evicted sidecars; started")
    p = s.progress.value
    assert (p.n, p.total, p.retry) == (3, 3, 2)   # never back to the start
    text = "\n".join(status.describe(s))
    assert "Progress:      Retrying after downloading 2 evicted sidecars" in text


@pytest.mark.parametrize("fixture, kind, errors", [("retried_completed.log", Kind.COMPLETED, 0),
                                                   ("retried_failed.log", Kind.FAILED, 1)])
def test_retried_run_is_judged_by_its_last_summary(backup, monkeypatch, fixture, kind, errors):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log(fixture)
    s = monitor().refresh()
    assert s.kind.value is (kind if kind is Kind.FAILED else Kind.FIRST)
    r = s.last_result.value
    assert r.count("error") == errors and r.retry_text.startswith("First pass: 2 errors")
    if kind is Kind.FAILED:
        # The reason is the second pass's, not an error the retry fixed.
        # (The installed script adds its retry note after it.)
        assert ": ERROR: Export reported missing files or errors. " in s.detail
    assert r.retry_text in "\n".join(status.describe(s))



@pytest.mark.parametrize("manual", [False, True])
def test_status_carries_manual_request_from_log(backup, monkeypatch, manual):
    backup.launchctl(monkeypatch, "idle.txt")
    path = backup.log("completed.log")
    if manual:
        path.write_text("Requested: Run Backup Now at 2026-11-08 03:16:00\n" + path.read_text())
    s = monitor().refresh()
    assert s.last_result.value.requested_text == ("2026-11-08 03:16:00" if manual else None)
    assert ("Started by Run Backup Now" in "\n".join(status.describe(s))) == manual


def test_no_export_folder_chosen(backup, monkeypatch):
    # No built-in folder (Phase 14): the status says so, and nothing reads "".
    monkeypatch.delenv("PBM_DEST")
    backup.launchctl(monkeypatch, "idle.txt")
    s = monitor().refresh()
    assert s.kind.value is Kind.UNAVAILABLE and "No export folder" in s.detail
    assert s.destination == "" and s.destination_there is False
    assert "Export folder: none chosen" in status.describe(s)


def test_opening_an_unchosen_folder_is_refused(tmp_path, monkeypatch):
    from pbm import controls
    from pbm.core import PbmError
    monkeypatch.chdir(tmp_path)   # Path("") is "." : never open the current folder
    with pytest.raises(PbmError, match="No export folder"):
        controls.open_folder(Path(""), runner=lambda *a, **k: pytest.fail("ran"))
