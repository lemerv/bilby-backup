import subprocess

from conftest import FAKE_LAUNCHCTL, FIXTURES
from pbm import launchd
from pbm.core import PbmError

PRINTS = FIXTURES / "launchctl"


def parsed(name: str, code: int = 0) -> launchd.AgentState:
    return launchd.parse_print((PRINTS / name).read_text(), code)


def test_running_as_recorded():
    a = parsed("running.txt")
    assert a.loaded and a.running and a.state == "running" and a.pid == 90958
    assert a.last_exit is None and a.last_exit_text == "(never exited)"
    assert a.runs == 1 and a.interval == 900


def test_nested_blocks_are_not_the_jobs_state():
    # Each coalition has "state = active": only the service's own field counts.
    assert parsed("running.txt").fields["state"] == "running"
    assert parsed("idle.txt").state == "not running"


def test_idle():
    a = parsed("idle.txt")
    assert a.loaded and a.running is False and a.pid is None
    assert a.last_exit == 0 and a.interval == 900


def test_idle_after_a_failure_and_never_run():
    assert parsed("idle_failed.txt").last_exit == 1
    a = parsed("never_ran.txt")
    assert a.last_exit is None and a.runs == 0 and a.running is False


def test_no_interval_printed():
    assert parsed("no_interval.txt").interval is None


def test_not_loaded():
    a = parsed("not_loaded.txt", 113)
    assert a.loaded is False and a.running is False


def test_unrecognised_output_is_unknown():
    assert launchd.parse_print("something new", 5).loaded is None
    assert launchd.parse_print("", 0).loaded is None
    assert launchd.parse_print("", 0).running is None


def test_loaded_without_state_or_pid_is_unknown_running():
    assert launchd.parse_print("x = {\n\truns = 2\n}\n").running is None


def test_read_through_the_stand_in(monkeypatch):
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT", str(PRINTS / "running.txt"))
    a = launchd.read(str(FAKE_LAUNCHCTL), "gui/501/io.github.lemerv.bilby-backup.job")
    assert a.running and a.pid == 90958
    monkeypatch.delenv("FAKE_LAUNCHCTL_PRINT")
    assert launchd.read(str(FAKE_LAUNCHCTL), "gui/501/x").loaded is False


def test_read_never_raises():
    def hangs(command, timeout, on_timeout, **kw):
        raise PbmError(on_timeout)
    a = launchd.read("/bin/launchctl", "gui/501/x", hangs)
    assert a.loaded is None and "10 seconds" in a.error


def test_read_runs_print_only():
    seen = []

    def runner(command, timeout, on_timeout, **kw):
        seen.append(list(command))
        return subprocess.CompletedProcess(command, 0, (PRINTS / "idle.txt").read_text(), "")
    launchd.read("/bin/launchctl", "gui/501/io.github.lemerv.bilby-backup.job", runner)
    assert seen == [["/bin/launchctl", "print", "gui/501/io.github.lemerv.bilby-backup.job"]]


def test_through_the_app_as_recorded():
    # Recorded 2026-11-14 on this Mac: the job runs the app's launcher.
    a = parsed("through_app.txt")
    assert a.loaded and a.running is False and a.last_exit == 0 and a.interval == 900
    assert a.btm_uuid == "EEEEEEEE-0000-4000-8000-000000000005"
    assert not a.refused_codesigning


def test_a_start_refused_for_code_signing():
    # Recorded 2026-11-14 11:31, after a rebuild that changed the signature.
    a = parsed("refused.txt")
    assert a.loaded and a.refused_codesigning and a.running is False
    assert a.btm_uuid == "EEEEEEEE-0000-4000-8000-000000000005"
    assert a.last_exit is None and a.fields["job state"] == "spawn failed"
    assert not parsed("idle.txt").refused_codesigning and parsed("idle.txt").btm_uuid is None
    assert a.needs_record_update and not parsed("through_app.txt").needs_record_update


def test_a_record_that_needs_updating():
    # Recorded 2026-11-14 11:37: launchd's own second attempt failed, and macOS
    # had made the new build's record.
    a = parsed("needs_update.txt")
    assert a.loaded and a.needs_record_update and not a.refused_codesigning
    assert a.last_exit == 78 and a.fields["job state"] == "spawn failed"
    assert a.btm_uuid == "EEEEEEEE-0000-4000-8000-000000000005"
