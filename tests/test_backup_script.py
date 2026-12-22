"""Invoke only the repo script, with HOME temporary and osxphotos a PATH stub.

No library, real agent, destination or export database is ever used.
"""

import os
import re
import shlex
import signal
import subprocess
import time
from pathlib import Path

import pytest

from pbm import log_files
from pbm.config import SCRIPT_SOURCE as SCRIPT
from pbm.logs import read_all
from pbm.settings import Options
from test_marker import FAILURE_CASES, FAILURE_PERIOD
from test_settings import CASES, PERIODS

SUMMARY = "Processed: 3 photos, exported: 0, missing: 0, error: 0"


DEST = "Library/Mobile Documents/com~apple~CloudDocs/# Pictures/iCloud Photos Export"

# Stubs on PATH. osxphotos prints out.<n> and exits with code.<n> on its nth
# call, recording its arguments; cat records each sidecar it reads (the
# download) and fails with STUB_CAT_EXIT and STUB_CAT_MESSAGE when set; stat is
# only stubbed when a test wants a file to look dataless for its first
# STUB_DATALESS checks.
OSXPHOTOS_STUB = """#!/bin/bash
n=$(( $(cat "$STUB/calls" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$STUB/calls"
printf "%s\\n" "$@" > "$STUB/args.$n"
if [ -f "$STUB/hook" ]; then /bin/bash "$STUB/hook" "$n" "$@"; fi
cat "$STUB/out.$n" 2>/dev/null
exit "$(cat "$STUB/code.$n" 2>/dev/null || echo 0)"
"""
CAT_STUB = """#!/bin/bash
if [ "$1" = -- ] && [ "${2%.xmp}" != "$2" ]; then
    printf "%s\\n" "$2" >> "$STUB/reads"
    if [ "${STUB_CAT_EXIT:-0}" -ne 0 ]; then
        printf "%b" "$STUB_CAT_MESSAGE" >&2
        exit "$STUB_CAT_EXIT"
    fi
fi
exec /bin/cat "$@"
"""
DATALESS_STAT_STUB = """#!/bin/bash
n=$(( $(cat "$STUB/stat" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$STUB/stat"
if [ "$n" -le "$STUB_DATALESS" ]; then echo "compressed,dataless"; else echo "-"; fi
"""
# date at a chosen time, FAKE_NOW: calls that parse their own date (-f) pass through.
DATE_STUB = """#!/bin/bash
if [ -f "$STUB/clock" ]; then FAKE_NOW=$(/bin/cat "$STUB/clock"); fi
for a in "$@"; do { [ "$a" = -f ] || [ "$a" = -r ]; } && exec /bin/date "$@"; done
exec /bin/date -j -f "%Y-%m-%d %H:%M:%S" "$FAKE_NOW" "$@"
"""


def run_script(tmp_path, raw=None, summary=SUMMARY, code=0, marker=None,
               passes=None, read_exit=0, dataless=0, timeout=30, now=None,
               dest=True, read_message="", request=None, request_symlink=False, hook=None,
               disk_uuid=None, stop_when=None, stop_signal=signal.SIGTERM, folder_rsync=None,
               temporaries=None):
    # `passes`: [(output, exit code), …] for osxphotos's calls; by default one
    # call printing `summary` and exiting `code`.
    home = tmp_path / "home"
    state = home / "Library/Application Support/Bilby Backup"
    state.mkdir(parents=True, exist_ok=True)
    if request is not None:
        request_file = state / "run-now"
        if request_symlink:
            target = tmp_path / "request-target"
            target.write_text(request)
            request_file.symlink_to(target)
        else:
            request_file.write_text(request)
    if raw is not None:
        (state / "backup-settings").write_bytes(raw)
    if dest and not re.search(rb"^destination=", raw or b"", re.MULTILINE):
        # The script has no built-in export folder (Phase 14): the main
        # backup's settings name it, as the migration writes on this Mac.
        with (state / "backup-settings").open("ab") as settings:
            start = b"\n" if raw and not raw.endswith(b"\n") else b""
            settings.write(start + f"destination={home / DEST}\n".encode())
    if marker:
        (state / "last-successful-backup").write_text(marker)
    if dest:
        (home / DEST).mkdir(parents=True, exist_ok=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    stubs = {"osxphotos": OSXPHOTOS_STUB, "cat": CAT_STUB}
    if disk_uuid is not None:
        import plistlib
        (state / 'volume.plist').write_bytes(plistlib.dumps({'VolumeUUID': disk_uuid}))
        # Like the real diskutil (checked 2026-11-15): a disk such as disk5s1
        # answers; a folder inside a volume is "Could not find disk", exit 1.
        stubs['diskutil'] = ('#!/bin/bash\n'
                             'case "$3" in disk[0-9]*) ;; *) exit 1 ;; esac\n'
                             '/bin/cat "$HOME/Library/Application Support/Bilby Backup/'
                             'volume.plist"\n')
    if dataless:
        stubs["stat"] = DATALESS_STAT_STUB
    if temporaries is not None:
        # Records each temporary file the script makes, so a test can check none is left.
        stubs['mktemp'] = ('#!/bin/bash\n'
                           'made=$(/usr/bin/mktemp "$@") || exit $?\n'
                           f'echo "$made" >> "{temporaries}"\n'
                           'echo "$made"\n')
    if now:
        stubs["date"] = DATE_STUB
    for name, text in stubs.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o700)
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    (stub / "calls").unlink(missing_ok=True)
    if hook is not None:
        (stub / "hook").write_text(hook)
    for n, (output, exit_code) in enumerate(passes or [(summary, code)], start=1):
        (stub / f"out.{n}").write_text(output + "\n")
        (stub / f"code.{n}").write_text(str(exit_code))
    env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin:/usr/sbin:/sbin",
           "STUB": str(stub), "STUB_CAT_EXIT": str(read_exit),
           "STUB_CAT_MESSAGE": read_message, "STUB_DATALESS": str(dataless),
           "PBM_CLEANUP_LIST": str(stub / "inherited-list"),
           "FAKE_NOW": f"{now}:00" if now else ""}
    if folder_rsync is not None:
        env['PBM_FOLDER_RSYNC'] = str(folder_rsync)
    command = ["/bin/bash", str(SCRIPT)]
    if stop_when:
        lock = state / "test.lock"
        command = ["/usr/bin/lockf", "-k", "-t", "0", str(lock), *command]
        with subprocess.Popen(command, env=env, cwd=tmp_path, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as process:
            try:
                deadline = time.monotonic() + timeout
                while not (stub / stop_when).exists():
                    assert process.poll() is None, process.communicate()
                    assert time.monotonic() < deadline, "stub did not become ready"
                    time.sleep(0.02)
                record = dict(line.split("=", 1) for line in (state / "active").read_text()
                              .splitlines())
                os.kill(int(record["pid"]), stop_signal)
                stdout, stderr = process.communicate(timeout=10)
                result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate(timeout=5)
        # lockf must have left and released the exact lock, even with -k.
        acquired = subprocess.run(["/usr/bin/lockf", "-k", "-t", "0", str(lock),
                                   "/usr/bin/true"], capture_output=True, timeout=5)
        assert acquired.returncode == 0
    else:
        result = subprocess.run(command, env=env, cwd=tmp_path,
                                capture_output=True, text=True, timeout=timeout)
    logs = sorted((home / "Library/Logs/Bilby Backup").glob("backup-*.log"))
    text = logs[-1].read_text() if logs else ""
    assert not (state / "export.db").exists()
    assert not (tmp_path / "PWNED").exists()
    args = stub / "args.1"
    for arg_file in stub.glob("args.*"):
        assert "--cleanup" not in arg_file.read_text().splitlines()
    return result, text, args.read_text().splitlines() if args.exists() else [], state


@pytest.mark.parametrize("raw, expected, warnings", [(None, Options(), 0), *CASES])
def test_script_and_python_parse_the_same_settings(tmp_path, raw, expected, warnings):
    result, text, args, state = run_script(tmp_path, raw)
    assert result.returncode == 0, result.stderr
    line = f"Settings: {expected.describe()}"
    # Settings whose destination= lines are all bad name no export folder (the
    # helper adds one only when there's no such line): logged, nothing run.
    unset = expected.destination is None and re.search(rb"^destination=", raw or b"", re.M)
    if expected.destination is None:
        line += ", destination=" + ("" if unset else str(tmp_path / 'home' / DEST))
    chosen = "".join(f"Album: {name}\n" for name in expected.albums)
    assert line + "\n" + chosen in text
    assert text.count("WARNING: Ignoring backup setting on line") == warnings
    if unset:
        assert not args and NO_FOLDER in text
        return
    if expected.destination is not None:
        # Not a real folder in the test: logged as unavailable, nothing run.
        assert not args and f"Destination not available: {expected.destination}\n" in text
        return
    assert ("--not-shared" in args) == expected.skip_shared_albums
    assert args[0] == "export" and "--update" in args and "--cleanup" not in args
    assert "--not-hidden" in args and "--hidden" not in args
    assert (state / "last-successful-backup").exists()


@pytest.mark.parametrize("raw, summary, code, expected", [
    (None, "Processed: 3 photos, missing: 407, error: 0", 0, 1),
    (b"missing_is_failure=no", "Processed: 3 photos, missing: 407, error: 0", 0, 0),
    (b"missing_is_failure=no", "Processed: 3 photos, missing: 407, error: 1", 0, 1),
    (b"missing_is_failure=no", SUMMARY, 7, 7),
    (b"missing_is_failure=no", "No summary", 0, 1),
    (None, "Processed: 3 photos, missing: 0, error: 2", 0, 1),
])
def test_success_policy_and_marker(tmp_path, raw, summary, code, expected):
    result, text, args, state = run_script(tmp_path, raw, summary, code)
    assert args and result.returncode == (0 if expected == 0 else 1)
    assert f"exit code: {expected}\n" in text
    assert (state / "last-successful-backup").exists() == (expected == 0)
    if expected == 0:
        assert "WARNING: Export reported missing files; missing_is_failure=no" in text


def settings_line(tmp_path, options=Options()):
    return f"Settings: {options.describe()}, destination={tmp_path / 'home' / DEST}\n"


def test_last_summary_and_todays_marker(tmp_path):
    from datetime import date
    # The old one-date marker still counts for the day (default schedule).
    result, text, args, _ = run_script(tmp_path, marker=date.today().isoformat())
    assert result.returncode == 0 and not text and not args


def test_last_summary_wins(tmp_path):
    result, _, _, _ = run_script(tmp_path, summary="Processed: 1 photo, missing: 4, error: 2\n"
                                + SUMMARY)
    assert result.returncode == 0


def test_unreadable_settings_use_defaults_with_a_warning(tmp_path):
    path = tmp_path / "home/Library/Application Support/Bilby Backup/backup-settings"
    path.mkdir(parents=True)
    result, text, args, _ = run_script(tmp_path, dest=False)
    assert result.returncode == 0
    assert "WARNING: Backup settings could not be read; using defaults" in text
    # The defaults name no export folder (Phase 14), so nothing runs.
    assert settings_line(tmp_path).replace(str(tmp_path / "home" / DEST), "") in text
    assert not args and NO_FOLDER in text


# --- Phase 7: the schedule --------------------------------------------------------

def schedule(frequency, weekday, hour):
    return f"frequency={frequency}\nweekday={weekday}\nstart_hour={hour}\n".encode()


def minute_before(stamp):
    from datetime import datetime, timedelta
    return (datetime.fromisoformat(stamp) - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")


@pytest.mark.parametrize("now, frequency, weekday, hour, start", PERIODS)
def test_script_skips_only_after_a_success_in_this_period(tmp_path, now, frequency, weekday,
                                                          hour, start):
    raw = schedule(frequency, weekday, hour)
    result, text, args, _ = run_script(tmp_path / "skip", raw, marker=start, now=now)
    assert result.returncode == 0 and not text and not args
    result, text, args, state = run_script(tmp_path / "run", raw, marker=minute_before(start),
                                           now=now)
    assert result.returncode == 0 and args, text
    # The marker records when this run started.
    assert (state / "last-successful-backup").read_text() == f"{now}\n"


@pytest.mark.parametrize("marker, runs", [
    ("2026-11-13", False),            # the old format: from that day's 00:00
    ("2026-13-40", False),            # compared as text (pbm.marker does the same)
    ("2026-11-12", True),
    ("2026-11-13 01:59", True),       # before today's 02:00 start
    ("garbage", True),
    ("2026-11-13 1:00", True),
    ("", True),
])
def test_marker_formats(tmp_path, marker, runs):
    raw = schedule("daily", "sun", 0 if len(marker) == 10 or not marker else 2)
    result, text, args, _ = run_script(tmp_path, raw, marker=marker or None,
                                       now="2026-11-13 10:00")
    assert result.returncode == 0 and bool(args) == runs


def test_failed_run_writes_no_marker_and_retries_next_check(tmp_path):
    raw = schedule("weekly", "sun", 2)
    result, _, _, state = run_script(tmp_path, raw, summary=FAILED_SUMMARY,
                                     marker="2026-11-08 02:00", now="2026-11-15 03:00")
    assert result.returncode == 1
    assert (state / "last-successful-backup").read_text() == "2026-11-08 02:00"


FAILED_SUMMARY = "Processed: 3 photos, missing: 0, error: 2"


def failed_runs(tmp_path, times, **kwargs):
    # One scheduled check at each time, every one failing; how many exported.
    exported = 0
    for when in times:
        _, _, args, state = run_script(tmp_path, summary=FAILED_SUMMARY, now=when, **kwargs)
        exported += bool(args)
        (tmp_path / "stub/args.1").unlink(missing_ok=True)
    return exported, state


def test_first_attempt_and_three_retries_then_quiet_until_next_period(tmp_path):
    raw = schedule("daily", "sun", 9)
    times = ["2026-11-17 09:00", "2026-11-17 09:15", "2026-11-17 09:30", "2026-11-17 09:45",
             "2026-11-17 10:00", "2026-11-17 23:45"]
    exported, state = failed_runs(tmp_path, times, raw=raw)
    assert exported == 4
    assert (state / "failed-attempts").read_text().splitlines() == times[:4]
    assert not (state / "last-successful-backup").exists()
    # The next period counts afresh, and its first record drops the old ones.
    exported, state = failed_runs(tmp_path, ["2026-11-18 08:59", "2026-11-18 09:00"], raw=raw)
    assert exported == 1
    assert (state / "failed-attempts").read_text() == "2026-11-18 09:00\n"


def test_run_backup_now_runs_after_retries_are_used_up_and_counts(tmp_path):
    state = tmp_path / "home/Library/Application Support/Bilby Backup"
    state.mkdir(parents=True)
    used = [f"{REQUEST_NOW[:11]}0{n}:00" for n in range(1, 5)]
    (state / "failed-attempts").write_text("\n".join(used) + "\n")
    result, text, args, _ = run_script(tmp_path, summary=FAILED_SUMMARY, now=REQUEST_NOW,
                                       request=request_text())
    assert result.returncode == 1 and args and "Requested:" in text
    assert (state / "failed-attempts").read_text().splitlines() == used + [REQUEST_NOW]


@pytest.mark.parametrize("content, count", FAILURE_CASES)
def test_only_whole_well_formed_lines_from_this_period_count(tmp_path, content, count):
    state = tmp_path / "home/Library/Application Support/Bilby Backup"
    state.mkdir(parents=True)
    (state / "failed-attempts").write_text(content)
    assert FAILURE_PERIOD == datetime(2026, 11, 17, 9)
    _, _, args, _ = run_script(tmp_path, schedule("daily", "sun", 9), now="2026-11-17 12:00")
    assert bool(args) == (count <= 3)   # the first attempt and three retries


def test_success_leaves_failed_attempts_alone_and_skips_the_period(tmp_path):
    state = tmp_path / "home/Library/Application Support/Bilby Backup"
    state.mkdir(parents=True)
    (state / "failed-attempts").write_text("2026-11-17 09:00\n")
    result, _, args, _ = run_script(tmp_path, schedule("daily", "sun", 9), now="2026-11-17 09:15")
    assert result.returncode == 0 and args
    assert (state / "failed-attempts").read_text() == "2026-11-17 09:00\n"
    assert (state / "last-successful-backup").read_text() == "2026-11-17 09:15\n"


def test_failed_attempts_symlink_is_replaced_not_followed(tmp_path):
    state = tmp_path / "home/Library/Application Support/Bilby Backup"
    state.mkdir(parents=True)
    target = tmp_path / "elsewhere"
    target.write_text("2026-11-17 09:00\n" * 4)
    (state / "failed-attempts").symlink_to(target)
    temporaries = tmp_path / "temporaries"
    _, _, args, _ = run_script(tmp_path, summary=FAILED_SUMMARY, now="2026-11-17 12:00",
                               temporaries=temporaries)
    assert args   # a symlink is no record: the check runs
    assert target.read_text() == "2026-11-17 09:00\n" * 4
    assert not (state / "failed-attempts").is_symlink()
    assert (state / "failed-attempts").read_text() == "2026-11-17 12:00\n"
    assert not any(Path(p).exists() for p in temporaries.read_text().split())


def test_settings_warnings_wait_for_a_run(tmp_path):
    result, text, args, _ = run_script(tmp_path, b"nonsense\n", marker="2026-11-13 00:00",
                                       now="2026-11-13 10:00")
    assert not text and not args
    result, text, args, _ = run_script(tmp_path / "run", b"nonsense\n", now="2026-11-13 10:00")
    assert "WARNING: Ignoring backup setting on line 1" in text and args
    assert text.index("Backup started") < text.index("WARNING") < text.index("Settings:")


# --- Phase 7: the destination -----------------------------------------------------

def test_destination_setting_is_exported_to_as_data(tmp_path):
    folder = tmp_path / "Photo Drive" / "# Export's $(touch PWNED)"
    folder.mkdir(parents=True)
    raw = f"destination={folder}\n".encode()
    result, text, args, _ = run_script(tmp_path, raw)
    assert result.returncode == 0
    assert args[1] == str(folder)
    assert f", destination={folder}\n" in text


def test_a_bad_destination_setting_is_ignored(tmp_path):
    result, text, args, _ = run_script(tmp_path, b"destination=relative/x\n")
    assert not args and NO_FOLDER in text                  # no built-in folder to fall back on
    assert "WARNING: Ignoring backup setting on line 1" in text


def test_unavailable_destination_logs_once_a_day_and_writes_no_marker(tmp_path):
    raw = b"destination=/Volumes/Not Plugged In\n"
    result, text, args, state = run_script(tmp_path, raw, now="2026-11-13 10:00")
    assert result.returncode == 0 and not args
    assert "Destination not available: /Volumes/Not Plugged In\n" in text
    assert text.rstrip().endswith("exit code: 0")
    assert ", destination=/Volumes/Not Plugged In\n" in text
    assert not (state / "last-successful-backup").exists()
    assert (state / "destination-unavailable").read_text() == "2026-11-13\n"
    logs = tmp_path / "home/Library/Logs/Bilby Backup"
    assert len(list(logs.glob("backup-*.log"))) == 1
    run_script(tmp_path, raw, now="2026-11-13 10:15")
    assert len(list(logs.glob("backup-*.log"))) == 1          # quiet for the rest of the day
    run_script(tmp_path, raw, now="2026-11-14 00:05")
    assert len(list(logs.glob("backup-*.log"))) == 2          # once more the next day


NO_FOLDER = "Destination not available: no export folder is set (choose one in Settings)\n"


def test_no_export_folder_is_logged_once_a_day_and_nothing_runs(tmp_path):
    # No built-in export folder (Phase 14): settings without destination=.
    result, text, args, state = run_script(tmp_path, dest=False, now="2026-11-13 10:00")
    assert result.returncode == 0 and not args and NO_FOLDER in text
    assert ", destination=\n" in text and text.rstrip().endswith("exit code: 0")
    assert not (state / "last-successful-backup").exists()
    logs = tmp_path / "home/Library/Logs/Bilby Backup"
    run_script(tmp_path, dest=False, now="2026-11-13 10:15")
    assert len(list(logs.glob("backup-*.log"))) == 1          # quiet for the rest of the day


# --- evicted sidecars: download, then retry once ----------------------------------

def test_script_syntax():
    result = subprocess.run(["/bin/bash", "-n", str(SCRIPT)], capture_output=True,
                            text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def deadlock(path, quote="'"):
    return ("Error exporting photo (77777777-0000-4000-8000-00000000000C: IMG_0101.HEIC) "
            f"as IMG_0101.HEIC: [Errno 11] Resource deadlock avoided: {quote}{path}{quote}")


def sidecars(tmp_path, *names):
    folder = tmp_path / "home" / DEST / "2026/01/31"
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / name for name in names]
    for path in paths:
        path.write_text("<x:xmpmeta/>")
    return paths


FAILED = "Processed: 3 photos, exported: 0, missing: 0, error: 2"
CLEAN = "Processed: 3 photos, exported: 0, updated: 2, missing: 0, error: 0"


def reads(tmp_path):
    path = tmp_path / "stub/reads"
    return path.read_text().splitlines() if path.exists() else []


def osxphotos_calls(tmp_path):
    path = tmp_path / "stub/calls"
    return int(path.read_text()) if path.exists() else 0


def test_retry_after_downloading_evicted_sidecars_succeeds(tmp_path):
    a, b = sidecars(tmp_path, "IMG_0101.HEIC.xmp", "Mum's IMG_2.jpg.xmp")
    first = "\n".join([deadlock(a), deadlock(b, '"'), deadlock(a), FAILED])
    result, text, _, state = run_script(tmp_path, passes=[(first, 0), (CLEAN, 0)])
    assert result.returncode == 0, text
    assert sorted(reads(tmp_path)) == sorted([str(a), str(b)])
    assert f"Downloaded evicted sidecar: {a}\n" in text
    assert f"Downloaded evicted sidecar: {b}\n" in text
    assert "Retrying after downloading 2 evicted sidecars\n" in text
    assert osxphotos_calls(tmp_path) == 2
    # The identical command both times.
    stub = tmp_path / "stub"
    # The same export, adding to the run's one report instead of replacing it.
    first = (stub / "args.1").read_text().splitlines()
    second = (stub / "args.2").read_text().splitlines()
    report = first.index("--report") + 1
    assert first[report].endswith(".csv") and Path(first[report]).stem.startswith("backup-")
    assert second == first[:report + 1] + ["--append"] + first[report + 1:]
    # The second summary decides, and it comes after the retry line.
    assert text.index("Retrying after") < text.index(CLEAN) < text.index("exit code: 0")
    assert (state / "last-successful-backup").exists()


def test_retry_that_still_errors_fails_without_marker(tmp_path):
    (a,) = sidecars(tmp_path, "IMG_0101.HEIC.xmp")
    first = "\n".join([deadlock(a), FAILED])
    second = "\n".join([deadlock(a), "Processed: 3 photos, missing: 0, error: 1"])
    result, text, _, state = run_script(tmp_path, passes=[(first, 0), (second, 0)])
    assert result.returncode == 1
    assert osxphotos_calls(tmp_path) == 2 and len(reads(tmp_path)) == 1
    assert "ERROR: Export reported missing files or errors" in text
    assert not (state / "last-successful-backup").exists()


def test_retry_exit_code_is_the_result(tmp_path):
    (a,) = sidecars(tmp_path, "IMG_0101.HEIC.xmp")
    result, text, _, _ = run_script(tmp_path, passes=[(deadlock(a) + "\n" + FAILED, 0),
                                                       (CLEAN, 3)])
    assert result.returncode == 1 and "exit code: 3\n" in text


def test_retry_keeps_missing_policy(tmp_path):
    missing = "Processed: 3 photos, missing: 384, error: 0"
    for folder, raw, expected in [(tmp_path / "yes", None, 1),
                                  (tmp_path / "no", b"missing_is_failure=no", 0)]:
        (a,) = sidecars(folder, "IMG_0101.HEIC.xmp")
        passes = [(deadlock(a) + "\n" + FAILED, 0), (missing, 0)]
        result, text, _, _ = run_script(folder, raw, passes=passes)
        assert result.returncode == expected
        assert osxphotos_calls(folder) == 2
    assert "WARNING: Export reported missing files; missing_is_failure=no" in text


LONG = "x" * 400


@pytest.mark.parametrize("read_exit, message, dataless, reason", [
    (1, "", 0, "read failed, exit code 1: no message"),
    (1, "cat: x.xmp: Resource deadlock avoided\\n  more detail\\n", 0,
     "read failed, exit code 1: cat: x.xmp: Resource deadlock avoided more detail"),
    (1, LONG, 0, f"read failed, exit code 1: {LONG[:300]}"),
    (0, "", 1, "still dataless after reading"),
])
def test_failed_downloads_mean_no_retry(tmp_path, read_exit, message, dataless, reason):
    (a,) = sidecars(tmp_path, "IMG_0101.HEIC.xmp")
    result, text, _, state = run_script(tmp_path, passes=[(deadlock(a) + "\n" + FAILED, 0)],
                                        read_exit=read_exit, read_message=message,
                                        dataless=dataless)
    assert result.returncode == 1 and osxphotos_calls(tmp_path) == 1
    assert f"WARNING: Could not download evicted sidecar ({reason}): {a}\n" in text
    assert "WARNING: No evicted sidecars downloaded; not retrying\n" in text
    assert "Retrying after" not in text
    assert not (state / "last-successful-backup").exists()


def test_only_regular_sidecars_inside_the_export_folder_are_downloaded(tmp_path):
    (good,) = sidecars(tmp_path, "IMG_0101.HEIC.xmp")
    folder = good.parent
    outside = tmp_path / "home/elsewhere.xmp"
    outside.write_text("x")
    not_xmp = folder / "IMG_0101.HEIC"
    not_xmp.write_text("x")
    link = folder / "link.xmp"
    link.symlink_to(outside)
    rejected = [outside, not_xmp, link, folder / "absent.xmp",
                f"{folder}/../01/x.xmp", f"{folder}/back\\\\slash.xmp"]
    first = "\n".join([*(deadlock(p) for p in rejected), deadlock(good), FAILED])
    result, text, _, _ = run_script(tmp_path, passes=[(first, 0), (CLEAN, 0)])
    assert reads(tmp_path) == [str(good)]
    assert result.returncode == 0
    assert text.count("WARNING: Not downloading") == len(rejected)
    assert "Retrying after downloading 1 evicted sidecars\n" in text


def test_no_retry_without_deadlock_errors_or_after_osxphotos_fails(tmp_path):
    result, text, _, _ = run_script(tmp_path, summary=FAILED)
    assert result.returncode == 1 and osxphotos_calls(tmp_path) == 1
    assert not reads(tmp_path) and "Retrying" not in text
    (a,) = sidecars(tmp_path / "crash", "IMG_0101.HEIC.xmp")
    result, text, _, _ = run_script(tmp_path / "crash", passes=[(deadlock(a), 2)])
    assert result.returncode == 1 and osxphotos_calls(tmp_path / "crash") == 1
    assert not reads(tmp_path / "crash")


def test_at_most_max_sidecars_are_downloaded(tmp_path):
    paths = sidecars(tmp_path, *(f"IMG_{i:03}.HEIC.xmp" for i in range(201)))
    first = "\n".join([*(deadlock(p) for p in paths), FAILED])
    # About 0.1 s a download (the timeout's polling), so this takes ~20 s.
    result, text, _, _ = run_script(tmp_path, passes=[(first, 0), (CLEAN, 0)], timeout=90)
    assert len(reads(tmp_path)) == 200
    assert ("WARNING: More than 200 evicted sidecars; tried only the first 200 "
            "(200 downloaded)\n") in text
    assert "Retrying after downloading 200 evicted sidecars\n" in text


def function_from_script(name):
    # The script's own function text, so its timeout is tested without a
    # two-minute wait or a test-only override in the backup script.
    text = SCRIPT.read_text()
    start = text.index(f"{name}() {{")
    return text[start:text.index("\n}\n", start) + 3]


def run_download(tmp_path, cat_body):
    # download_sidecar from the script, with a one-second timeout.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "cat").write_text(f"#!/bin/bash\n{cat_body}\n")
    (bin_dir / "cat").chmod(0o700)
    program = (f"PATH={bin_dir}:$PATH\nDOWNLOAD_OUTPUT={tmp_path / 'out'}\n"
               f"set -m\nDOWNLOAD_TIMEOUT=1\n{function_from_script('end_child')}"
               f"{function_from_script('start_child')}"
               f"{function_from_script('run_wait')}"
               f"{function_from_script('is_dataless')}"
               f"{function_from_script('download_sidecar')}"
               'download_sidecar /nonexistent.xmp; echo "status $?"\n')
    return subprocess.run(["/bin/bash", "-c", program], capture_output=True, text=True,
                          timeout=10).stdout.strip()


def test_download_timeout_stops_a_hung_read(tmp_path):
    assert run_download(tmp_path, "sleep 30") == "status 124"


# --- Explicit run-again requests -------------------------------------------------

from datetime import datetime, timedelta  # noqa: E402

REQUEST_NOW = "2026-11-14 10:00"
REQUEST_SECONDS = int(datetime(2026, 11, 14, 10).timestamp())


def request_text(seconds=REQUEST_SECONDS, kind="run-again"):
    return f"kind={kind}\nrequested={seconds}\n"


@pytest.mark.parametrize("mark", [None, "2026-11-14 08:00"])
@pytest.mark.parametrize("extra", ["", "job=x\n"])
def test_fresh_request_runs_and_is_consumed(tmp_path, mark, extra):
    result, text, args, state = run_script(
        tmp_path, marker=mark, now=REQUEST_NOW, request=request_text() + extra)
    assert result.returncode == 0 and args
    assert "Requested: Run Backup Now at 2026-11-14 10:00:00\n" in text
    assert text.index("Backup started:") < text.index("Requested:") < text.index("Settings:")
    assert (state / "last-successful-backup").read_text() == "2026-11-14 10:00\n"
    assert not (state / "run-now").exists()
    # A following scheduled check still skips, without creating another log.
    run_script(tmp_path, now="2026-11-14 10:15")
    assert len(list((tmp_path / "home/Library/Logs/Bilby Backup").glob("backup-*.log"))) == 1


@pytest.mark.parametrize("raw_request, symlink", [
    (request_text(REQUEST_SECONDS - 901), False),
    (request_text(REQUEST_SECONDS + 61), False),
    ("garbage", False), ("kind=run-again\nrequested=oops", False),
    (request_text(kind="check-now"), False), (request_text(), True),
    (request_text("9" * 500), False), (request_text("$(touch PWNED)"), False),
])
def test_bad_request_is_consumed_and_period_still_skips(tmp_path, raw_request, symlink):
    result, text, args, state = run_script(
        tmp_path, marker="2026-11-14 08:00", now=REQUEST_NOW,
        request=raw_request, request_symlink=symlink)
    assert result.returncode == 0 and not text and not args
    assert not (state / "run-now").is_symlink() and not (state / "run-now").exists()
    if symlink:
        assert (tmp_path / "request-target").read_text() == raw_request


@pytest.mark.parametrize("offset", [-900, 60])
def test_request_expiry_boundaries_are_inclusive(tmp_path, offset):
    result, text, args, _ = run_script(tmp_path, marker="2026-11-14 08:00", now=REQUEST_NOW,
                                      request=request_text(REQUEST_SECONDS + offset))
    assert result.returncode == 0 and args and "Requested:" in text


def test_invalid_request_warning_waits_for_a_log(tmp_path):
    result, text, args, _ = run_script(tmp_path, now=REQUEST_NOW, request="bad")
    assert args and "WARNING: Ignoring invalid or expired Run Backup Now request" in text
    assert "Requested:" not in text


def test_manual_unavailable_destination_logs_again_without_a_marker(tmp_path):
    run_script(tmp_path, now="2026-11-14 09:00", dest=False)
    result, text, args, state = run_script(tmp_path, now=REQUEST_NOW, dest=False,
                                         request=request_text())
    assert result.returncode == 0 and not args
    assert "Destination not available:" in text and "Requested:" in text
    assert not (state / "last-successful-backup").exists()
    assert not (state / "run-now").exists()
    assert len(list((tmp_path / "home/Library/Logs/Bilby Backup").glob("backup-*.log"))) == 2


def test_failed_manual_export_does_not_write_a_marker(tmp_path):
    result, text, args, state = run_script(tmp_path, now=REQUEST_NOW, code=7,
                                         request=request_text())
    assert result.returncode == 1 and args and "Requested:" in text
    assert not (state / "last-successful-backup").exists()
    assert not (state / "run-now").exists()


# Phase 9: each setting's osxphotos options, as data, never as shell code.
@pytest.mark.parametrize("raw, present, absent", [
    (None, ["--sidecar", "xmp", "--album-keyword", "--person-keyword", "--keyword-template"],
     ["--skip-raw", "--skip-raw-jpeg", "--skip-live", "--skip-bursts", "--skip-edited",
      "--skip-original-if-edited", "--album", "--folder", "--cleanup", "--cleanup-command"]),
    (b"raw_pairs=raw", ["--skip-raw-jpeg"], ["--skip-raw"]),
    (b"raw_pairs=jpeg", ["--skip-raw"], ["--skip-raw-jpeg"]),
    (b"live_videos=no", ["--skip-live"], []),
    (b"bursts=selected", ["--skip-bursts"], []),
    (b"edited=original", ["--skip-edited"], ["--skip-original-if-edited"]),
    (b"edited=edited", ["--skip-original-if-edited"], ["--skip-edited"]),
    (b"album_keywords=no", ["--sidecar", "--person-keyword"], ["--album-keyword"]),
    (b"person_keywords=no", ["--sidecar", "--album-keyword"], ["--person-keyword"]),
    (b"xmp_sidecar=no", [], ["--sidecar", "--album-keyword", "--person-keyword",
                             "--keyword-template"]),
    (b"cleanup=yes", ["--cleanup-command", "--cleanup-command-error"], ["--cleanup"]),
])
def test_settings_choose_osxphotos_options(tmp_path, raw, present, absent):
    result, text, args, state = run_script(tmp_path, raw)
    assert result.returncode == 0, text
    for option in present:
        assert option in args
    for option in absent:
        assert option not in args
    for fixed in ("--update", "--not-hidden", "--export-by-date", "--touch-file", "--report"):
        assert fixed in args


def test_albums_are_passed_as_data_and_logged(tmp_path):
    raw = b"album=Family\nalbum=Trips/2025 $(touch PWNED)\nalbum=Work; touch PWNED\n" \
          b"folder=Trips\n"
    result, text, args, state = run_script(tmp_path, raw)
    assert result.returncode == 0, text
    pairs = [(args[i], args[i + 1]) for i in range(len(args) - 1)
             if args[i] in ("--album", "--folder")]
    assert pairs == [("--album", "Family"), ("--album", "Trips/2025 $(touch PWNED)"),
                     ("--album", "Work; touch PWNED")]
    assert ", albums=3, destination=" in text
    assert "Album: Family\nAlbum: Trips/2025 $(touch PWNED)\nAlbum: Work; touch PWNED\n" in text
    assert "WARNING: Ignoring backup setting on line 4" in text     # folder= isn't a key


@pytest.mark.parametrize("summary", [
    "Processed: 0 photos, exported: 0, missing: 0, error: 0",
    "Did not find any photos to export",
])
def test_chosen_albums_matching_nothing_fail_the_run(tmp_path, summary):
    result, text, args, state = run_script(tmp_path, b"album=Renamed\n", summary)
    assert result.returncode == 1
    assert "ERROR: No photos found in the chosen albums or folders; check they still exist " \
           "in Photos\n" in text
    assert "exit code: 1\n" in text
    assert not (state / "last-successful-backup").exists()


def test_whole_library_with_nothing_found_is_unchanged(tmp_path):
    # Without albums, an empty library run behaves as before Phase 9.
    result, text, args, state = run_script(
        tmp_path, None, "Processed: 0 photos, exported: 0, missing: 0, error: 0")
    assert result.returncode == 0 and "No photos found in the chosen" not in text


WRITE_REPORT = 'for a in "$@"; do [ "$prev" = --report ] && printf "a,b\\n" > "$a"; prev=$a; done\n'


def test_report_sits_beside_the_log_compressed(tmp_path):
    result, text, args, state = run_script(tmp_path, hook=WRITE_REPORT)
    logs = sorted((tmp_path / "home/Library/Logs/Bilby Backup").glob("backup-*.log"))
    report = Path(args[args.index("--report") + 1])
    assert report == logs[-1].with_suffix(".csv")
    assert "--append" not in args
    import gzip
    assert not report.exists() and gzip.decompress(
        report.with_suffix(".csv.gz").read_bytes()) == b"a,b\n"
    assert "WARNING" not in text and result.returncode == 0


def test_only_the_newest_30_reports_are_kept_and_nothing_else_removed(tmp_path):
    logs = tmp_path / "home/Library/Logs/Bilby Backup"
    logs.mkdir(parents=True)
    old = [logs / f"backup-2020-01-{day:02d}_03-00-00.csv.gz" for day in range(1, 32)]
    for path in old:
        path.write_bytes(b"x")
    others = [logs / "backup-2020-01-01_03-00-00.log", logs / "notes.csv.gz",
              logs / "backup-2020-01-01.csv.gz", logs / "backup-2019-12-31_03-00-00.csv.txt"]
    for path in others:
        path.write_bytes(b"keep")
    result, text, args, state = run_script(tmp_path, hook=WRITE_REPORT)
    reports = sorted(logs.glob("backup-*_*.csv.gz"))
    assert len(reports) == 30 and reports[-1].stat().st_size > 1      # this run's, compressed
    assert reports[0] == old[2]                                        # the two oldest went
    assert all(path.read_bytes() == b"keep" for path in others)
    assert result.returncode == 0


def test_leftover_reports_are_compressed_and_then_counted(tmp_path):
    # A stopped run leaves its report uncompressed; the next run compresses it.
    import gzip
    logs = tmp_path / "home/Library/Logs/Bilby Backup"
    (logs / "b2").mkdir(parents=True)
    leftover = logs / "backup-2026-11-13_18-28-39.csv"
    leftover.write_bytes(b"partial")
    clash = logs / "backup-2026-11-12_03-00-00.csv"       # a .csv.gz of its name exists
    clash.write_bytes(b"clash")
    clash.with_suffix(".csv.gz").write_bytes(b"kept")
    target = tmp_path / "target.csv"
    target.write_bytes(b"target")
    link = logs / "backup-2026-11-11_03-00-00.csv"
    link.symlink_to(target)
    others = [logs / "b2/backup-2026-11-13_18-28-39.csv", logs / "notes.csv",
              logs / "backup-2026-11-13.csv"]
    for path in others:
        path.write_bytes(b"keep")
    old = [logs / f"backup-2020-01-{day:02d}_03-00-00.csv.gz" for day in range(1, 30)]
    for path in old:
        path.write_bytes(b"x")
    result, text, args, state = run_script(tmp_path, now=REQUEST_NOW, hook=WRITE_REPORT)
    assert result.returncode == 0 and "WARNING" not in text
    assert not leftover.exists()
    assert gzip.decompress(leftover.with_suffix(".csv.gz").read_bytes()) == b"partial"
    assert clash.read_bytes() == b"clash" and clash.with_suffix(".csv.gz").read_bytes() == b"kept"
    assert link.is_symlink() and target.read_bytes() == b"target"
    assert all(path.read_bytes() == b"keep" for path in others)
    assert "Tidied: 1 leftover reports compressed, 0 logs from before 2026-08-16 removed\n" in text
    # 29 old + the clash + the leftover + this run's: the two oldest went.
    reports = sorted(logs.glob("backup-*_*.csv.gz"))
    assert len(reports) == 30 and reports[0] == old[2]


def make_logs(folder, stamps):
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"backup-{stamp}.log" for stamp in stamps]
    for path in paths:
        path.write_text("Backup started: old\n")
    return paths


def days(start, count):
    first = datetime.strptime(start, "%Y-%m-%d")
    return [(first + timedelta(days=n)).strftime("%Y-%m-%d_03-00-00") for n in range(count)]


def test_logs_older_than_90_days_go_but_the_newest_30_stay(tmp_path):
    logs = tmp_path / "home/Library/Logs/Bilby Backup"
    # The cutoff is 90 days before 2026-11-14 10:00: 2026-08-16 10:00.
    old = make_logs(logs, days("2026-06-01", 30) + ["2026-08-16_09-59-59"])
    edge = make_logs(logs, ["2026-08-16_10-00-00"])
    recent = make_logs(logs, days("2026-11-01", 5))
    others = [logs / "backup-2026-01-01.log", logs / "notes.log",
              logs / "backup-2026-01-01_03-00-00.log.gz",
              *make_logs(logs / "b2", days("2026-01-01", 40))]
    for path in others[:3]:
        path.write_text("keep")
    target = tmp_path / "target.log"
    target.write_text("target")
    link = logs / "backup-2026-01-02_03-00-00.log"
    link.symlink_to(target)
    result, text, args, state = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0 and "WARNING" not in text
    # 31 old, the edge, 5 recent and this run's: 38, so 8 of the old go.
    remaining = sorted(p for p in logs.glob("backup-*_*.log") if not p.is_symlink())
    assert len(remaining) == 30 and remaining[0] == old[8]
    assert not any(path.exists() for path in old[:8])
    assert all(path.exists() for path in old[8:] + edge + recent)
    assert all(path.exists() for path in others) and link.is_symlink()
    assert target.read_text() == "target"
    assert "Tidied: 0 leftover reports compressed, 8 logs from before 2026-08-16 removed\n" in text


def test_logs_from_within_90_days_all_stay(tmp_path):
    logs = tmp_path / "home/Library/Logs/Bilby Backup"
    kept = make_logs(logs, ["2026-08-16_10-00-00"] + days("2026-08-17", 60))
    result, text, args, state = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0
    assert all(path.exists() for path in kept) and "Tidied:" not in text


def test_a_backup_with_few_logs_keeps_even_old_ones(tmp_path):
    logs = tmp_path / "home/Library/Logs/Bilby Backup"
    kept = make_logs(logs, days("2025-01-01", 29))
    result, text, args, state = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0
    assert all(path.exists() for path in kept) and "Tidied:" not in text


# Stop uses real lockf/caffeinate, a temporary HOME and sleeping stubs only.
STOP_HOOK = """echo "$$ $PPID" > "$STUB/pids"
sleep 60 &
echo "$!" >> "$STUB/pids"
touch "$STUB/ready"
wait
"""


def assert_stub_children_gone(root):
    for pid in (root / 'stub/pids').read_text().split():
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)


@pytest.mark.parametrize('stubborn', [False, True])
def test_term_stops_export_children_whole_pass_and_releases_lock(tmp_path, stubborn):
    hook = ("trap '' TERM\n" if stubborn else '') + STOP_HOOK
    result, text, _, state = run_script(tmp_path, hook=hook, stop_when='ready')
    assert result.returncode == 143
    assert 'Backup stopped: ' in text and 'Backup finished:' not in text
    assert not (state / 'last-successful-backup').exists()
    assert not (state / 'active').exists()
    assert_stub_children_gone(tmp_path)


@pytest.mark.parametrize('pause, runs, warns', [
    ('resume', False, False), ('2026-11-14 10:01', False, False),
    ('2026-11-14 10:00', True, False), ('2026-11-14 09:59', True, False),
    ('2026-02-30 10:00', True, True), ('2026-11-14 24:00', True, True),
    ('$(touch PWNED)', True, True), ('garbage', True, True), ('', True, True),
    ('0000-01-01 02:00', True, True),
])
def test_pause_gate_before_schedule_and_invalid_values_warn(tmp_path, pause, runs, warns):
    result, text, args, _ = run_script(tmp_path, raw=f'paused_until={pause}\n'.encode(),
                                      now=REQUEST_NOW)
    assert result.returncode == 0
    assert bool(args) == runs
    assert ('WARNING: Ignoring backup setting' in text) == warns
    if runs and not warns:
        assert f', paused_until={pause}, destination=' in text


@pytest.mark.parametrize('pause', ['resume', '2026-11-15 10:00', '2027-10-03 02:00'])
def test_requested_run_bypasses_pause_and_preserves_it(tmp_path, pause):
    raw = f'paused_until={pause}\ndestination={tmp_path / "home" / DEST}\n'.encode()
    result, text, args, state = run_script(tmp_path, raw=raw, now=REQUEST_NOW,
                                          request=request_text(), marker=REQUEST_NOW)
    assert result.returncode == 0 and args
    assert 'Requested: Run Backup Now' in text
    assert f'paused_until={pause}' in text
    assert (state / 'backup-settings').read_bytes() == raw
    before = list((tmp_path / "home/Library/Logs/Bilby Backup").glob("*.log"))
    result, _, args, _ = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0 and not (tmp_path / "stub/calls").exists()
    assert list((tmp_path / "home/Library/Logs/Bilby Backup").glob("*.log")) == before


def test_stop_interrupts_sidecar_download_and_leaves_no_child(tmp_path):
    path = tmp_path / 'home' / DEST / 'test.xmp'
    path.parent.mkdir(parents=True)
    path.write_text('sidecar')
    hook = """/bin/cat > "$HOME/../bin/cat" <<'STUB'
#!/bin/bash
if [ "$1" = -- ]; then
    echo "$$" > "$STUB/pids"
    sleep 60 &
    echo "$!" >> "$STUB/pids"
    touch "$STUB/ready"
    wait
else
    exec /bin/cat "$@"
fi
STUB
"""
    result, text, _, state = run_script(
        tmp_path, summary=f"Resource deadlock avoided: '{path}'\n{SUMMARY}",
        hook=hook, stop_when='ready')
    assert result.returncode == 143 and 'Backup stopped: ' in text
    assert not (state / 'active').exists()
    assert not (state / 'last-successful-backup').exists()
    assert_stub_children_gone(tmp_path)



def test_stop_after_summary_does_not_write_a_marker_or_claim_success(tmp_path):
    from pbm import logs
    result, text, _, state = run_script(tmp_path, hook=f'echo "{SUMMARY}"\n' + STOP_HOOK,
                                        stop_when='ready')
    parsed = logs.RunState()
    parsed.feed_lines(text.splitlines())
    assert result.returncode == 143 and parsed.outcome is logs.Outcome.STOPPED
    assert parsed.summary['processed'] == 3
    assert not (state / 'last-successful-backup').exists()


CLEANUP_TEMPLATE = r'''printf '%s\0' {filepath|shell_quote} >> "$PBM_CLEANUP_LIST"'''


def cleanup_command(*paths):
    # Simulate the per-path rendering in the stub, with Bash running printf.
    return ''.join(CLEANUP_TEMPLATE.replace('{filepath|shell_quote}', shlex.quote(str(path)))
                   + '\n' for path in paths)


def test_cleanup_list_preserves_the_exact_template_and_path_bytes(tmp_path):
    paths = sidecars(tmp_path, "Mum's photo.xmp", 'quotes " newline\n$(touch PWNED) {x} %.xmp')
    result, text, args, _ = run_script(tmp_path, raw=b"cleanup=yes\n",
                                       hook=cleanup_command(*paths))
    assert result.returncode == 0
    at = args.index('--cleanup-command')
    assert args[at:at + 4] == ['--cleanup-command', CLEANUP_TEMPLATE,
                              '--cleanup-command-error', 'continue']
    log, = (tmp_path / 'home/Library/Logs/Bilby Backup').glob('*.log')
    assert log.with_suffix('.cleanup').read_bytes() == b''.join(
        os.fsencode(path) + b'\0' for path in paths)
    assert "Clean-up list: 2 files\n" in text
    assert not log.with_suffix('.cleanup.partial').exists()
    # The script's copy of the summary sits just before its finished line,
    # after osxphotos's clean-up output, where the app's readers look.
    assert f"\nFinal summary: {SUMMARY}\nBackup finished: " in text
    assert "First pass summary:" not in text
    assert log_files.newest_finished(log.parent)[1] == 3


@pytest.mark.parametrize('summary, code, reason', [
    (SUMMARY, 3, 'the export failed'),
    ('', 0, 'the export failed'),
    (SUMMARY.replace('3 photos', '0 photos'), 0, 'no positive photo count'),
    (SUMMARY.replace('error: 0', 'error: 1'), 0, 'the export failed'),
    (SUMMARY.replace(', error: 0', ''), 0, 'the export summary does not report zero errors'),
    (f'Error running command "printf"\n{SUMMARY}', 0, 'a clean-up command failed'),
])
def test_unclean_run_discards_the_list(tmp_path, summary, code, reason):
    _, text, _, _ = run_script(tmp_path, raw=b"cleanup=yes\n", summary=summary, code=code,
                                hook=cleanup_command('/mock/old.jpg'))
    assert f'Clean-up list discarded: {reason}' in text
    assert not list((tmp_path / 'home/Library/Logs/Bilby Backup').glob('*.cleanup*'))


def test_cleanup_publication_failure_is_a_warning(tmp_path):
    hook = cleanup_command('/mock/old.jpg') + 'mkdir "${PBM_CLEANUP_LIST%.partial}"\n'
    result, text, _, state = run_script(tmp_path, raw=b"cleanup=yes\n", hook=hook)
    assert result.returncode == 0 and (state / 'last-successful-backup').exists()
    assert 'Clean-up list discarded: could not publish the list' in text
    logs = tmp_path / 'home/Library/Logs/Bilby Backup'
    assert not list(logs.glob('*.cleanup.partial')) and not list(logs.glob('*.cleanup/*'))


def test_stop_never_publishes_a_list_even_after_a_clean_summary(tmp_path):
    hook = cleanup_command('/mock/old.jpg') + f'echo "{SUMMARY}"\n' + STOP_HOOK
    result, text, _, _ = run_script(tmp_path, raw=b"cleanup=yes\n", hook=hook, stop_when='ready')
    assert result.returncode == 143 and 'Backup stopped:' in text
    assert not list((tmp_path / 'home/Library/Logs/Bilby Backup').glob('*.cleanup'))


@pytest.mark.parametrize('last', [CLEAN, ''])
def test_cleanup_retry_replaces_the_partial_and_needs_its_own_summary(tmp_path, last):
    sidecar, = sidecars(tmp_path, 'evicted.xmp')
    first = deadlock(sidecar) + '\n' + FAILED
    hook = ('if [ "$1" -eq 1 ]; then\n' + cleanup_command('/mock/first.jpg')
            + 'else\n' + cleanup_command('/mock/last.jpg') + 'fi\n')
    result, text, _, _ = run_script(tmp_path, raw=b"cleanup=yes\n", hook=hook,
                                    passes=[(first, 0), (last, 0)])
    assert 'Retrying after downloading 1 evicted sidecars' in text
    logs = tmp_path / 'home/Library/Logs/Bilby Backup'
    assert f'\nFirst pass summary: {FAILED}\n' in text
    if last:
        assert result.returncode == 0
        cleanup, = logs.glob('*.cleanup')
        assert cleanup.read_bytes() == b'/mock/last.jpg\0'
        assert f'\nFirst pass summary: {FAILED}\nFinal summary: {CLEAN}\nBackup finished: ' in text
        assert log_files.newest_finished(logs)[1] == 3
        log, = logs.glob('*.log')
        assert read_all(log).summary['updated'] == 2
    else:
        assert not list(logs.glob('*.cleanup*'))
        assert 'Final summary:' not in text


def test_cleanup_off_passes_no_options_or_list_environment(tmp_path):
    hook = 'if [ -n "${PBM_CLEANUP_LIST+x}" ]; then touch "$STUB/list-env"; fi\n'
    result, text, args, _ = run_script(tmp_path, raw=b"cleanup=no\n", hook=hook)
    assert result.returncode == 0 and 'Clean-up list' not in text
    assert '--cleanup-command' not in args and '--cleanup-command-error' not in args
    assert not (tmp_path / 'stub/list-env').exists()


def test_tidy_removes_its_own_partials_and_lists_for_pruned_logs(tmp_path):
    logs = tmp_path / 'home/Library/Logs/Bilby Backup'
    old = make_logs(logs, days('2025-01-01', 31))
    files = [old[0].with_suffix('.cleanup'), old[-1].with_suffix('.cleanup'),
             logs / 'backup-2026-11-14_09-45-00.cleanup.partial',
             logs / 'b2/backup-2026-11-14_09-45-00.cleanup.partial']
    files[-1].parent.mkdir()
    for path in files:
        path.write_bytes(b'keep')
    result, _, _, _ = run_script(tmp_path, now=REQUEST_NOW)
    assert result.returncode == 0
    assert [path.exists() for path in files] == [False, True, False, True]


def test_a_new_run_never_reuses_a_leftover_lists_stamp(tmp_path):
    logs = tmp_path / 'home/Library/Logs/Bilby Backup'
    logs.mkdir(parents=True)
    leftover = logs / 'backup-2026-11-14_10-00-00.cleanup'
    leftover.write_bytes(b'/mock/previous.jpg\0')
    result, text, _, _ = run_script(tmp_path, raw=b'cleanup=yes\n', now=REQUEST_NOW,
                                    hook=cleanup_command('/mock/new.jpg'))
    assert result.returncode == 0 and 'Clean-up list: 1 files' in text
    assert not leftover.with_suffix('.log').exists()
    assert leftover.read_bytes() == b'/mock/previous.jpg\0'
    assert (logs / 'backup-2026-11-14_10-00-01.cleanup').read_bytes() == b'/mock/new.jpg\0'


def test_stopping_a_requested_repeat_preserves_the_previous_success_marker(tmp_path):
    # A previous success is evidence, never erased by stopping a later repeat.
    result, text, _, state = run_script(tmp_path, hook=STOP_HOOK, stop_when='ready',
                                        request=request_text(), marker=REQUEST_NOW,
                                        now=REQUEST_NOW)
    assert result.returncode == 143 and 'Backup stopped:' in text
    assert (state / 'last-successful-backup').read_text() == REQUEST_NOW



@pytest.mark.parametrize('sent', [signal.SIGHUP, signal.SIGINT])
def test_other_interruptions_clean_up_without_claiming_an_explicit_stop(tmp_path, sent):
    from pbm import logs
    result, text, _, state = run_script(tmp_path, hook=STOP_HOOK, stop_when='ready',
                                        stop_signal=sent)
    assert result.returncode == 1
    parsed = logs.RunState()
    parsed.feed_lines(text.splitlines())
    assert parsed.outcome is logs.Outcome.UNFINISHED and 'Backup stopped:' not in text
    assert not (state / 'active').exists()
    assert not (state / 'last-successful-backup').exists()
    assert_stub_children_gone(tmp_path)


# --- Phase 14: which rsync a folder backup uses ------------------------------------------

def chosen_rsync(tmp_path, *on_path: str, override: str = "") -> str:
    # The script's own lines that choose rsync, run with only these on PATH.
    lines = SCRIPT.read_text().splitlines()
    start = lines.index("FOLDER_RSYNC=$(command -v rsync)")
    end = lines.index("FOLDER_RSYNC=${PBM_FOLDER_RSYNC:-$FOLDER_RSYNC}")
    folders = []
    for n, path in enumerate(on_path):
        folder = tmp_path / f"p{n}" / path.lstrip("/")
        folder.parent.mkdir(parents=True, exist_ok=True)
        folder.write_text("#!/bin/sh\n")
        folder.chmod(0o755)
        folders.append(str(folder.parent))
    code = "\n".join(lines[start:end + 1]) + '\nprintf "%s" "$FOLDER_RSYNC"\n'
    done = subprocess.run(["/bin/bash", "-c", code], capture_output=True, text=True, timeout=10,
                          env={"PATH": ":".join(folders + ["/usr/bin", "/bin"]),
                               "PBM_FOLDER_RSYNC": override})
    found = done.stdout
    for n in range(len(on_path)):
        found = found.replace(str(tmp_path / f"p{n}"), "")
    return found


def test_folder_backups_use_the_apps_rsync_else_homebrews_never_macos(tmp_path):
    bundled = "/Applications/Bilby Backup.app/Contents/Resources/bin/rsync"
    assert chosen_rsync(tmp_path, bundled) == bundled
    assert chosen_rsync(tmp_path) == "/opt/homebrew/bin/rsync"          # macOS's openrsync
    assert chosen_rsync(tmp_path, "/usr/local/bin/rsync") == "/opt/homebrew/bin/rsync"
    assert chosen_rsync(tmp_path, override="/test/rsync") == "/test/rsync"
