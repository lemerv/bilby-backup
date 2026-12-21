import os
import time

import pytest

from pbm import logs
from pbm.history import COMPLETED, FAILED, INTERRUPTED, PENDING, RUNNING, UNAVAILABLE, History


def runs(backup):
    return logs.find_runs(backup.logs)


def test_rows_newest_first_with_outcomes(backup):
    backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    backup.log("failed_errors.log", "backup-2026-11-06_03-00-00.log")
    backup.log("interrupted.log", "backup-2026-11-07_03-00-00.log")
    backup.log("half_written.log", "backup-2026-11-08_03-00-00.log")
    rows = History().rows(runs(backup))
    assert [r.result for r in rows] == [INTERRUPTED, INTERRUPTED, FAILED, COMPLETED]
    completed = rows[-1]
    assert completed.count("exported") == 3 and completed.seconds == 4 * 60 + 39
    failed = rows[-2]
    assert failed.count("missing") == 1 and failed.error_lines == 2
    assert failed.last_error == "ERROR: Export reported missing files or errors"
    # An interrupted run ends when its log last grew.
    assert rows[0].ended is not None and rows[0].n == 2


def test_unavailable_destination_row_is_not_a_failure_or_a_baseline(backup):
    backup.log("completed_missing.log", "backup-2026-11-05_03-00-00.log")
    backup.log("destination_unavailable.log", "backup-2026-11-06_03-00-00.log")
    rows = History().rows(runs(backup))
    unavailable = rows[0]
    assert unavailable.result == UNAVAILABLE and unavailable.counts == {}
    assert unavailable.options.destination == "/Volumes/Photo Drive/Photos Export"
    assert unavailable.missing_warning is None
    from pbm.text import result_title
    assert result_title(unavailable.result, None) == "Destination not available"


def test_each_log_is_parsed_once(backup):
    backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    path = backup.log("interrupted.log", "backup-2026-11-07_03-00-00.log")
    history = History()
    history.rows(runs(backup))
    history.rows(runs(backup))
    assert history.parsed == 2
    with path.open("a") as out:
        out.write("Backup finished: Sun Nov  8 03:20:41 AEDT 2026, exit code: 0\n")
    t = time.time() + 5
    os.utime(path, (t, t))
    rows = history.rows(runs(backup))
    assert history.parsed == 3 and rows[0].result == COMPLETED


def test_the_running_log_comes_from_the_live_state(backup):
    backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    path = backup.log("interrupted.log", "backup-2026-11-07_03-00-00.log")
    live = logs.RunState(n=5, total=9, complete=False)
    history = History()
    rows = history.rows(runs(backup), running=path, live=live)
    assert rows[0].result == RUNNING and rows[0].n == 5 and rows[0].ended is None
    assert history.parsed == 1   # only the finished log


def test_a_budget_leaves_the_rest_pending(backup):
    backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    backup.log("completed.log", "backup-2026-11-06_03-00-00.log")
    history = History()
    rows = history.rows(runs(backup), budget=-1)
    assert [r.result for r in rows] == [PENDING, PENDING]
    assert [r.result for r in history.rows(runs(backup))] == [COMPLETED, COMPLETED]


def test_deleted_logs_leave_the_cache(backup):
    path = backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    history = History()
    history.rows(runs(backup))
    path.unlink()
    assert history.rows(runs(backup)) == [] and history.cache == {}


@pytest.mark.parametrize("before, current, warning", [(407, 450, True), (407, 407, False),
                                                    (450, 407, False), (0, 1, True)])
def test_missing_rise_compares_previous_finished_cached_run(backup, before, current, warning):
    prior = backup.log("completed_missing.log", "backup-2026-11-05_03-00-00.log")
    prior.write_text(prior.read_text().replace("missing: 450", f"missing: {before}"))
    backup.log("interrupted.log", "backup-2026-11-07_03-00-00.log")
    latest = backup.log("completed_missing.log")
    latest.write_text(latest.read_text().replace("missing: 450", f"missing: {current}"))
    history = History()
    rows = history.rows(runs(backup))
    assert bool(rows[0].missing_warning) is warning
    assert rows[-1].missing_warning is None
    if warning:
        assert f"from {before:,} to {current:,}" in rows[0].missing_warning
    history.rows(runs(backup))
    assert history.parsed == 3


def test_missing_rise_waits_for_pending_previous_run(backup):
    backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    backup.log("completed_missing.log")
    history = History()
    assert history.rows(runs(backup))[0].missing_warning
    middle = backup.log("completed_missing.log", "backup-2026-11-06_03-00-00.log")
    middle.write_text(middle.read_text().replace("missing: 450", "missing: 500"))
    rows = history.rows(runs(backup), budget=-1)
    assert rows[1].result == PENDING and rows[0].missing_warning is None
    assert history.rows(runs(backup))[0].missing_warning is None


def test_missing_rise_requires_recorded_policy_and_prior_count(backup):
    older = backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    newest = backup.log("completed_missing.log")
    newest.write_text(newest.read_text().replace("missing_is_failure=no", "missing_is_failure=yes"))
    assert History().rows(runs(backup))[0].missing_warning is None
    newest.write_text(newest.read_text().replace("missing_is_failure=yes", "missing_is_failure=no"))
    older.write_text(older.read_text().replace("missing: 0, ", ""))
    assert History().rows(runs(backup))[0].missing_warning is None


def test_failed_run_with_tolerated_missing_still_compares(backup):
    backup.log("completed.log", "backup-2026-11-05_03-00-00.log")
    path = backup.log("completed_missing.log")
    path.write_text(path.read_text().replace("exit code: 0", "exit code: 1")
                    .replace("error: 0", "error: 1"))
    rows = History().rows(runs(backup))
    assert rows[0].result == FAILED and rows[0].missing_warning


@pytest.mark.parametrize("before, current, warning", [(407, 450, True), (407, 407, False),
                                                    (450, 407, False), (0, 1, True)])
@pytest.mark.parametrize("baseline_exit", [0, 1])
def test_missing_comparison_skips_finished_runs_without_counts(
        backup, before, current, warning, baseline_exit):
    prior = backup.log("completed_missing.log", "backup-2026-11-05_03-00-00.log")
    prior.write_text(prior.read_text().replace("missing: 450", f"missing: {before}")
                     .replace("exit code: 0", f"exit code: {baseline_exit}"))
    backup.log("failed_no_summary.log", "backup-2026-11-06_03-00-00.log")
    no_count = backup.log("completed_missing.log", "backup-2026-11-07_03-00-00.log")
    no_count.write_text(no_count.read_text().replace("missing: 450, ", "")
                       .replace("exit code: 0", "exit code: 1"))
    latest = backup.log("completed_missing.log")
    latest.write_text(latest.read_text().replace("missing: 450", f"missing: {current}"))
    history = History()
    rows = history.rows(runs(backup))
    assert [r.result for r in rows[1:3]] == [FAILED, FAILED]
    assert all(r.count("missing") is None and r.missing_warning is None for r in rows[1:3])
    assert bool(rows[0].missing_warning) is warning
    assert rows[0].previous_missing == (before if warning else None)
    if warning:
        assert f"from {before:,} to {current:,}" in rows[0].missing_warning
        assert f"last finished run with a missing count ({prior.name})" in rows[0].missing_warning
    assert history.rows(runs(backup)) == rows
    assert history.parsed == 4     # the comparison uses cached counts on refresh


def test_retried_runs_show_the_last_summary_and_the_first_pass(backup):
    from pbm import logs
    from pbm.history import COMPLETED, FAILED, History
    backup.log("retried_completed.log", "backup-2026-11-13_11-40-02.log")
    backup.log("retried_failed.log", "backup-2026-11-13_11-51-25.log")
    failed, completed = History().rows(logs.find_runs(backup.logs))
    assert completed.result == COMPLETED and completed.count("error") == 0
    assert completed.count("exported") == 1 and completed.error_lines == 0
    assert completed.retry_text == ("First pass: 2 errors; retried after downloading "
                                    "2 evicted sidecars.")
    assert failed.result == FAILED and failed.count("error") == 1
    assert failed.last_error == "ERROR: Export reported missing files or errors"
    assert failed.retry_text.endswith("1 evicted sidecar.")



@pytest.mark.parametrize("manual", [False, True])
def test_manual_request_evidence_in_history_and_live_rows(backup, manual):
    path = backup.log("completed.log")
    if manual:
        path.write_text("Requested: Run Backup Now at 2026-11-08 03:16:00\n" + path.read_text())
    expected = "2026-11-08 03:16:00" if manual else None
    assert History().rows(runs(backup))[0].requested_text == expected
    state = logs.read_all(path)
    rows = History().rows(runs(backup), running=path, live=state)
    assert rows[0].requested_text == expected


def test_metadata_uses_the_existing_cached_read_and_live_state(backup):
    path = backup.log('metadata-excerpts.log')
    history = History()
    rows = history.rows(runs(backup))
    assert rows[0].metadata == 1 and history.parsed == 1
    assert history.rows(runs(backup)) == rows and history.parsed == 1
    state = logs.read_all(path)
    state.feed_lines(['Exporting edited version of a.jpg (U.jpg)',
                      'Writing XMP sidecar /export/a.jpg.xmp'])
    assert history.rows(runs(backup), running=path, live=state)[0].metadata == 1
    state.feed_lines(['Processed: 1 photo, error: 0'])
    assert history.rows(runs(backup), running=path, live=state)[0].metadata == 2
    assert history.parsed == 1
