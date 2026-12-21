# The actions, through a recording runner: nothing here runs open or launchctl.
import subprocess

import pytest

from pbm import controls
from pbm.core import PbmError


class Recorder:
    def __init__(self, code: int = 0, stdout: str = "", stderr: str = ""):
        self.commands: list[list[str]] = []
        self.code, self.stdout, self.stderr = code, stdout, stderr

    def __call__(self, command, timeout, on_timeout, **kw):
        assert timeout > 0 and on_timeout
        self.commands.append(list(command))
        return subprocess.CompletedProcess(command, self.code, self.stdout, self.stderr)


def test_reveal_and_open_folder(tmp_path):
    log = tmp_path / "backup-2026-11-08_17-16-02.log"
    log.write_text("x\n")
    runner = Recorder()
    controls.reveal(log, runner)
    controls.open_folder(tmp_path, runner)
    assert runner.commands == [["/usr/bin/open", "-R", str(log)], ["/usr/bin/open", str(tmp_path)]]


def test_missing_things_and_failures(tmp_path):
    with pytest.raises(PbmError, match="isn't there any more"):
        controls.reveal(tmp_path / "gone.log", Recorder())
    with pytest.raises(PbmError, match="folder isn't there"):
        controls.open_folder(tmp_path / "gone", Recorder())
    with pytest.raises(PbmError, match="no such app"):
        controls.open_folder(tmp_path, Recorder(1, stderr="no such app"))


# --- Run Backup Now: always against recorded launchctl output ----------------------

from datetime import datetime  # noqa: E402

from conftest import FIXTURES  # noqa: E402
from pbm import config, launchd, marker  # noqa: E402

PRINTS = FIXTURES / "launchctl"
TODAY = datetime(2026, 11, 8, 10, 0)


def agent(name: str, code: int = 0) -> launchd.AgentState:
    return launchd.parse_print((PRINTS / name).read_text(), code)


def no_marker(tmp_path) -> marker.Marker:
    return marker.read(tmp_path / "none")


def test_check_refuses_while_running_or_unknown(tmp_path):
    m = no_marker(tmp_path)
    running = controls.check(agent("running.txt"), m, TODAY)
    assert not running.allowed and "pid 90958" in running.message
    assert not controls.check(agent("not_loaded.txt", 113), m, TODAY).allowed
    assert not controls.check(launchd.AgentState(loaded=None, error="x"), m, TODAY).allowed
    assert not controls.check(launchd.parse_print("x = {\n\truns = 1\n}\n"), m, TODAY).allowed


def test_check_allows_when_idle_and_asks_when_todays_marker_is_there(backup):
    idle = agent("idle.txt")
    plain = controls.check(idle, marker.read(backup.state / "none"), TODAY)
    assert plain.allowed and plain.confirm is None
    todays = controls.check(idle, marker.read(backup.marker("2026-11-08")), TODAY)
    assert todays.allowed and "stop at once" in todays.confirm
    yesterdays = controls.check(idle, marker.read(backup.marker("2026-11-07")), TODAY)
    assert yesterdays.confirm is None


def test_check_follows_the_weekly_schedule(backup):
    from pbm.settings import Options
    idle = agent("idle.txt")
    weekly = Options(frequency="weekly", weekday="sun", start_hour=2)   # 2026-11-08 is a Sunday
    done = marker.read(backup.marker("2026-11-08 02:30"))
    assert "weekly on sunday" in controls.check(idle, done, TODAY, weekly).confirm
    before_start = marker.read(backup.marker("2026-11-08 01:59"))
    assert controls.check(idle, before_start, TODAY, weekly).confirm is None
    # Wednesday: Sunday's success still covers this week's period.
    assert controls.check(idle, done, datetime(2026, 11, 11, 9), weekly).confirm
    assert controls.check(idle, done, datetime(2026, 11, 15, 2), weekly).confirm is None


class Launchctl(Recorder):
    # `launchctl print` answers from a fixture; kickstart is only recorded.
    def __init__(self, printed: str, kick_code: int = 0):
        super().__init__()
        self.printed, self.kick_code = printed, kick_code

    def __call__(self, command, timeout, on_timeout, **kw):
        assert timeout > 0
        self.commands.append(list(command))
        if command[1] == "print":
            return subprocess.CompletedProcess(command, 0, (PRINTS / self.printed).read_text(), "")
        return subprocess.CompletedProcess(command, self.kick_code, "", "kick failed"
                                           if self.kick_code else "")


def test_kickstart_command_and_never_minus_k(backup):
    cfg = config.load()
    runner = Launchctl("idle.txt")
    controls.kickstart(cfg, runner=runner, now=TODAY)
    kick = runner.commands[-1]
    assert kick == [cfg.launchctl, "kickstart", f"gui/{cfg.uid}/local.photos-backup.job"]
    assert "-k" not in kick and "-p" not in kick
    assert [c[1] for c in runner.commands] == ["print", "kickstart"]   # checked just before


def test_kickstart_is_refused_while_running(backup):
    runner = Launchctl("running.txt")
    with pytest.raises(PbmError, match="running now"):
        controls.kickstart(config.load(), runner=runner, now=TODAY)
    assert [c[1] for c in runner.commands] == ["print"]


def test_kickstart_needs_confirming_on_a_skip_day(backup):
    backup.marker("2026-11-08")
    runner = Launchctl("idle.txt")
    with pytest.raises(PbmError, match="already succeeded"):
        controls.kickstart(config.load(), runner=runner, now=TODAY)
    assert [c[1] for c in runner.commands] == ["print"]
    controls.kickstart(config.load(), confirm_skip=True, runner=runner, now=TODAY)
    assert runner.commands[-1][1] == "kickstart"


def test_kickstart_failure_says_so(backup):
    with pytest.raises(PbmError, match=r"exit status 5\): kick failed"):
        controls.kickstart(config.load(), runner=Launchctl("idle.txt", 5), now=TODAY)


def test_the_stand_in_records_kickstarts(backup, monkeypatch, tmp_path):
    # The app's own runner (core.run) against fake-launchctl, as the GUI tests use it.
    backup.launchctl(monkeypatch, "idle.txt")
    cfg = config.load()
    assert cfg.launchctl.endswith("fake-launchctl")
    controls.kickstart(cfg, now=TODAY)
    assert (tmp_path / "kickstarts.txt").read_text().split() == ["kickstart", cfg.target]



def test_supported_repeat_question(backup):
    cfg = config.load()
    cfg.script.write_text(config.SCRIPT_SOURCE.read_text())
    backup.marker("2026-11-08")
    verdict = controls.preflight(cfg, Launchctl("idle.txt"), TODAY)
    assert verdict.allowed and verdict.run_again
    assert "will back up again" in verdict.confirm
    assert "only new or changed photos" in verdict.confirm and "8½ minutes" in verdict.confirm
    # A downgrade is detected by the background preflight even with an old cfg.
    cfg.script.write_text("# old script\n")
    verdict = controls.preflight(cfg, Launchctl("idle.txt"), TODAY)
    assert not verdict.run_again and "will stop at once" in verdict.confirm
    assert "Installing the update" in verdict.confirm


@pytest.mark.parametrize("supported", [False, True])
@pytest.mark.parametrize("marked", [False, True])
def test_request_written_atomically_before_launch(backup, supported, marked):
    cfg = config.load()
    if supported:
        cfg.script.write_text(config.SCRIPT_SOURCE.read_text())
    if marked:
        backup.marker("2026-11-08")
    recorded = Launchctl("idle.txt")

    def runner(command, timeout, on_timeout, **kw):
        if command[1] == "kickstart":
            expected = f"kind=run-again\nrequested={int(TODAY.timestamp())}\n"
            assert cfg.run_now.read_text() == expected
            assert cfg.run_now.stat().st_mode & 0o777 == 0o600
            assert not list(cfg.run_now.parent.glob(f".{cfg.run_now.name}.*"))
        return recorded(command, timeout, on_timeout, **kw)

    controls.kickstart(cfg, confirm_skip=True, runner=runner, now=TODAY)
    assert cfg.run_now.is_file()


@pytest.mark.parametrize("failure", ["nonzero", "timeout"])
def test_failed_start_removes_request(backup, failure):
    cfg = config.load()
    recorded = Launchctl("idle.txt", 5)

    def runner(command, timeout, on_timeout, **kw):
        if command[1] == "kickstart":
            assert cfg.run_now.is_file()
            if failure == "timeout":
                raise PbmError(on_timeout)
        return recorded(command, timeout, on_timeout, **kw)

    with pytest.raises(PbmError, match="15 seconds" if failure == "timeout" else "exit status 5"):
        controls.kickstart(cfg, runner=runner, now=TODAY)
    assert not cfg.run_now.exists()
    assert not list(cfg.run_now.parent.glob(f".{cfg.run_now.name}.*"))


@pytest.mark.parametrize("running", [True, False])
def test_recheck_refusal_never_writes_request(backup, running):
    cfg = config.load()
    backup.marker("2026-11-08")
    with pytest.raises(PbmError):
        controls.kickstart(cfg, runner=Launchctl("running.txt" if running else "idle.txt"),
                           now=TODAY)
    assert not cfg.run_now.exists()


def test_request_write_failure_never_starts_job(backup):
    from dataclasses import replace
    cfg = config.load()
    cfg = replace(cfg, run_now=cfg.state / "missing" / cfg.run_now.name)
    runner = Launchctl("idle.txt")
    with pytest.raises(PbmError, match="Couldn't write"):
        controls.kickstart(cfg, runner=runner, now=TODAY)
    assert [c[1] for c in runner.commands] == ["print"]


def test_failed_atomic_replace_cleans_up_and_never_starts(backup, monkeypatch):
    cfg = config.load()
    # A directory can't be replaced by a file; exercise a real filesystem error.
    cfg.run_now.mkdir()
    runner = Launchctl("idle.txt")
    with pytest.raises(PbmError, match="Couldn't write"):
        controls.kickstart(cfg, runner=runner, now=TODAY)
    assert [c[1] for c in runner.commands] == ["print"]
    assert not list(cfg.run_now.parent.glob(f".{cfg.run_now.name}.*"))


# Stop checks all evidence with a fake ps answer and records signals only.

class StopRunner(Launchctl):
    def __init__(self, cfg, *, printed='running.txt', command=None, born=None, code=0):
        super().__init__(printed)
        self.command = command if command is not None else f'/bin/bash {cfg.script}'
        self.born = born or TODAY
        self.ps_code = code

    def __call__(self, command, timeout, on_timeout, **kwargs):
        if command[0] == config.PS:
            self.commands.append(command)
            output = f'{self.born:%a %b %d %H:%M:%S %Y} {self.command}\n'
            return subprocess.CompletedProcess(command, self.ps_code, output, '')
        return super().__call__(command, timeout, on_timeout, **kwargs)


def stop_record(cfg, *, backup_id='main', pid=None, started=None):
    import os
    from pbm import active
    pid = os.getpid() if pid is None else pid
    seconds = int((started or TODAY).timestamp())
    record = active.Record(backup_id, pid, cfg.logs / 'backup-2026-11-08_10-00-00.log', seconds)
    cfg.active.write_text(f'backup={backup_id}\npid={pid}\nlog={record.log}\nstarted={seconds}\n')
    return record


def stop_config():
    cfg = config.load()
    cfg.script.write_text(config.SCRIPT_SOURCE.read_text())
    return config.load()


def test_stop_signals_only_the_verified_script_and_rechecks_expected_record(backup):
    import signal
    cfg = stop_config()
    record = stop_record(cfg)
    runner, sent = StopRunner(cfg), []
    checked = controls.stop_preflight(cfg, runner, TODAY)
    assert checked.record == record
    controls.stop(cfg, record, runner, TODAY, lambda *args: sent.append(args))
    assert sent == [(record.pid, signal.SIGTERM)]
    assert not any(command[1] in ('kickstart', 'kill') for command in runner.commands)


@pytest.mark.parametrize('printed', ['idle.txt', 'not_loaded.txt', 'never_ran.txt'])
def test_stop_refuses_without_launchd_running(backup, printed):
    cfg = stop_config()
    record = stop_record(cfg)
    with pytest.raises(PbmError, match='launchd has not confirmed'):
        controls.stop(cfg, record, StopRunner(cfg, printed=printed), TODAY,
                      lambda *_: pytest.fail('unexpected signal'))


@pytest.mark.parametrize('kind', ['missing', 'dead', 'partial', 'future', 'other_backup'])
def test_stop_refuses_invalid_active_evidence(backup, kind):
    from datetime import timedelta
    cfg = stop_config()
    record = stop_record(cfg)
    if kind == 'missing':
        cfg.active.unlink()
    elif kind == 'dead':
        stop_record(cfg, pid=2147483647)
    elif kind == 'partial':
        cfg.active.write_text('backup=main\npid=123')
    elif kind == 'future':
        stop_record(cfg, started=TODAY + timedelta(minutes=2))
    else:
        stop_record(cfg, backup_id='b2')
    with pytest.raises(PbmError, match='valid active record'):
        controls.stop(cfg, record, StopRunner(cfg), TODAY,
                      lambda *_: pytest.fail('unexpected signal'))


@pytest.mark.parametrize('command, code', [
    ('/bin/bash /another.sh', 0), ('/bin/sleep 10', 0),
    ('/bin/bash SCRIPT --extra', 0), ('', 1),
])
def test_stop_refuses_wrong_process_command(backup, command, code):
    cfg = stop_config()
    record = stop_record(cfg)
    with pytest.raises(PbmError, match='verify that the active PID'):
        controls.stop(cfg, record, StopRunner(cfg, command=command.replace('SCRIPT',
                      str(cfg.script)), code=code), TODAY,
                      lambda *_: pytest.fail('unexpected signal'))


def test_stop_rejects_pid_reuse_and_a_different_run_since_confirmation(backup):
    from datetime import timedelta
    cfg = stop_config()
    record = stop_record(cfg)
    with pytest.raises(PbmError, match='verify that the active PID'):
        controls.stop(cfg, record, StopRunner(cfg, born=TODAY + timedelta(seconds=2)), TODAY,
                      lambda *_: pytest.fail('unexpected signal'))
    newer = stop_record(cfg, started=TODAY + timedelta(seconds=1))
    with pytest.raises(PbmError, match='changed since confirmation'):
        controls.stop(cfg, record, StopRunner(cfg), TODAY,
                      lambda *_: pytest.fail('unexpected signal'))
    assert newer != record


def test_stop_needs_installed_support_and_reports_signal_failure(backup):
    cfg = config.load()
    record = stop_record(cfg)
    cfg.script.write_text('STOP_AND_PAUSE=no\n')
    with pytest.raises(PbmError, match='Install the update'):
        controls.stop_preflight(cfg, StopRunner(cfg), TODAY)
    cfg.script.write_text(config.SCRIPT_SOURCE.read_text())

    def denied(*args):
        raise PermissionError('denied')
    with pytest.raises(PbmError, match="Couldn't stop the backup"):
        controls.stop(cfg, record, StopRunner(cfg), TODAY, denied)



def test_stop_refuses_an_active_record_that_changes_during_ps(backup):
    cfg = stop_config()
    expected = stop_record(cfg)
    runner = StopRunner(cfg)

    def changed(command, *args, **kwargs):
        result = runner(command, *args, **kwargs)
        if command[0] == config.PS:
            cfg.active.unlink()
        return result
    with pytest.raises(PbmError, match='changed during the check'):
        controls.stop(cfg, expected, changed, TODAY, lambda *_: pytest.fail('unexpected signal'))


def test_stop_confirmation_names_queued_backups_even_while_off(backup):
    from pbm import settings
    cfg = stop_config()
    folder = backup.root / 'USB'
    folder.mkdir()
    other = settings.create_backup(cfg, settings.Options(name='USB Photos',
                                                        destination=str(folder)))
    other.run_now.write_text(f'kind=run-again\nrequested={int(TODAY.timestamp())}\n'
                             f'backup={other.id}\n')
    stop_record(cfg)
    checked = controls.stop_preflight(cfg, StopRunner(cfg), TODAY)
    assert checked.name == 'iCloud Drive' and checked.waiting == ('USB Photos',)



def test_stop_question_explains_a_previous_success_marker(backup):
    cfg = stop_config()
    stop_record(cfg)
    backup.marker(TODAY.strftime('%Y-%m-%d %H:%M'))
    checked = controls.stop_preflight(cfg, StopRunner(cfg), TODAY)
    assert 'Scheduled checks still skip' in checked.continuation
    assert 'Run Backup Now' in checked.continuation
