# pbm.service against stand-ins only: the fake launcher (never SMAppService)
# and the fake launchctl (never launchd). The lock is a temporary file.

import fcntl
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from pbm import config, service
from pbm.core import PbmError


@pytest.fixture(autouse=True)
def installed_script(isolated):
    (isolated / "backup.sh").write_text("# installed script\n")


def cfg():
    return config.load()


def test_parse_service_output():
    assert service.parse_service("status 1\n", 0) == service.Registration("enabled")
    assert service.parse_service("status 2", 0).status == "requires approval"
    failed = service.parse_service("error Operation not permitted\nstatus 0\n", 1)
    assert failed.status == "not registered" and failed.error == "Operation not permitted"
    assert service.parse_service("", 1) == service.Registration(
        None, "the app's launcher exited with 1")
    assert service.parse_service("status 9", 0).status == "unknown (9)"


def test_without_the_app_nothing_is_asked(backup):
    found = service.registration(cfg())
    assert found.status is None and "pbm install-app" in (found.error or "")
    state = service.setup_state(cfg(), service.launchd.AgentState(loaded=False))
    assert state.kind == "no app"


def test_setup_states(backup, monkeypatch):
    backup.install_app()
    c = cfg()
    loaded = service.launchd.AgentState(loaded=True, state="not running")
    gone = service.launchd.AgentState(loaded=False)
    assert service.setup_state(c, loaded).kind == "set up"
    assert service.setup_state(c, service.launchd.AgentState(loaded=None)).kind == "unknown"
    assert service.setup_state(c, gone).kind == "not set up"
    (backup.root.parent / "service-state").write_text("2")
    assert service.setup_state(c, gone).kind == "needs approval"
    legacy = backup.root / "legacy" / "agent.plist"
    legacy.parent.mkdir()
    legacy.write_bytes(plistlib.dumps({"Label": config.OLD_LABEL}))
    assert service.setup_state(cfg(), loaded).kind == "old agent"


def test_destination_problems(backup):
    c = cfg()
    assert service.destination_problem(c) is None                    # empty: a first export
    (c.destination / ".DS_Store").write_text("")
    assert service.destination_problem(c) is None                    # hidden files don't count
    (c.destination / "2024").mkdir()
    assert "no export database" in service.destination_problem(c)
    c.export_db.write_text("")                                       # named only, never opened
    assert service.destination_problem(c) is None
    c.destination.rename(c.destination.with_name("gone"))
    assert "isn't there" in service.destination_problem(c)


def test_set_up_writes_defaults_and_registers(backup):
    backup.install_app()
    message = service.set_up(cfg())
    assert "set up" in message and "Default settings saved" in message
    assert backup.calls() == ["service register"]
    assert cfg().settings.read_text() == "skip_shared_albums=yes\nmissing_is_failure=yes\n"


def test_set_up_never_overwrites_settings(backup):
    backup.install_app()
    cfg().settings.write_text("missing_is_failure=no\n")
    assert "Default settings" not in service.set_up(cfg())
    assert cfg().settings.read_text() == "missing_is_failure=no\n"


def test_set_up_refuses_a_destination_problem_unless_chosen(backup):
    backup.install_app()
    (cfg().destination / "2024").mkdir()
    check = service.setup_check(cfg())
    assert check.allowed and "no export database" in (check.confirm or "")
    with pytest.raises(PbmError, match="no export database"):
        service.set_up(cfg())
    assert backup.calls() == [] and not cfg().settings.exists()
    service.set_up(cfg(), start_anyway=True)
    assert backup.calls() == ["service register"]


def test_set_up_refused_when_already_set_up_or_old_agent(backup, monkeypatch):
    backup.install_app()
    backup.launchctl(monkeypatch, "idle.txt")
    assert not service.setup_check(cfg()).allowed
    with pytest.raises(PbmError, match="Registered"):
        service.set_up(cfg())
    assert backup.calls() == []


def test_set_up_needing_approval_says_where(backup, monkeypatch):
    backup.install_app()
    monkeypatch.setenv("FAKE_SERVICE_REGISTERS_AS", "2")
    assert "Login Items" in service.set_up(cfg())


def test_uninstall_unregisters_only_when_idle(backup, monkeypatch):
    backup.install_app()
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "running.txt")
    with pytest.raises(PbmError, match="running now"):
        service.uninstall(cfg())
    backup.launchctl(monkeypatch, "idle.txt")
    assert "still there" in service.uninstall(cfg())
    assert backup.calls() == ["service unregister"]


def hold(lock):
    # Another process holding the lock, as lockf does during a run.
    code = ("import fcntl, os, sys, time; fd = os.open(sys.argv[1], os.O_RDONLY); "
            "fcntl.flock(fd, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)")
    holder = subprocess.Popen([sys.executable, "-c", code, str(lock)], stdout=subprocess.PIPE,
                              text=True)
    assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
    return holder


def test_the_lock_is_held_read_only_and_refused_while_a_run_has_it(backup):
    c = cfg()
    with service.held_lock(c) as held:
        assert held is False                       # no lock file: nothing created
    assert not c.lock.exists()
    c.lock.write_bytes(b"")
    os.chmod(c.lock, 0o444)                       # read-only is enough
    before = os.stat(c.lock)
    with service.held_lock(c) as held:
        assert held
        fd = os.open(c.lock, os.O_RDONLY)
        with pytest.raises(BlockingIOError):      # what a run's lockf -t 0 meets
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.close(fd)
    after = os.stat(c.lock)
    assert (after.st_mtime_ns, after.st_size, after.st_ino) == \
        (before.st_mtime_ns, before.st_size, before.st_ino)
    holder = hold(c.lock)
    try:
        with pytest.raises(PbmError, match="holds the backup's lock"):
            with service.held_lock(c):
                pass
    finally:
        holder.kill()
        holder.wait()


def test_uninstall_refused_while_the_lock_is_held(backup, monkeypatch):
    backup.install_app()
    backup.launchctl(monkeypatch, "idle.txt")
    cfg().lock.write_bytes(b"")
    holder = hold(cfg().lock)
    try:
        with pytest.raises(PbmError, match="lock"):
            service.uninstall(cfg())
    finally:
        holder.kill()
        holder.wait()
    assert backup.calls() == []


def legacy(backup):
    folder = backup.root / "legacy"
    folder.mkdir()
    (folder / "agent.plist").write_bytes(plistlib.dumps({"Label": config.OLD_LABEL}))
    (folder / "backup.sh").write_text("#!/bin/bash\n")
    return folder


REGISTERED = str(Path(__file__).parent / "fixtures" / "launchctl" / "registered.txt")


def test_migrate_boots_out_registers_then_removes_the_old_files(backup, monkeypatch):
    backup.install_app()
    old = legacy(backup)
    backup.launchctl(monkeypatch, "idle.txt")
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REGISTERED", REGISTERED)
    c = cfg()
    assert c.legacy
    assert "now runs as" in service.migrate(c, checks=2, interval=0)
    assert backup.calls() == [f"bootout {c.domain} {old / 'agent.plist'}", "service register"]
    assert list(old.iterdir()) == []
    assert not cfg().legacy


def test_migrate_refused_while_running(backup, monkeypatch):
    backup.install_app()
    old = legacy(backup)
    backup.launchctl(monkeypatch, "running.txt")
    with pytest.raises(PbmError, match="running now"):
        service.migrate(cfg())
    assert backup.calls() == [] and len(list(old.iterdir())) == 2


def test_migrate_puts_the_old_agent_back_if_registering_fails(backup, monkeypatch):
    backup.install_app()
    old = legacy(backup)
    backup.launchctl(monkeypatch, "idle.txt")
    monkeypatch.setenv("FAKE_SERVICE_FAIL", "register")
    c = cfg()
    with pytest.raises(PbmError, match="Operation not permitted"):
        service.migrate(c, checks=2, interval=0)
    assert backup.calls() == [f"bootout {c.domain} {old / 'agent.plist'}", "service register",
                              "service unregister", f"bootstrap {c.domain} {old / 'agent.plist'}"]
    assert len(list(old.iterdir())) == 2          # nothing removed


def test_migrate_stops_if_bootout_fails(backup, monkeypatch):
    backup.install_app()
    old = legacy(backup)
    backup.launchctl(monkeypatch, "idle.txt")
    monkeypatch.setenv("FAKE_LAUNCHCTL_BOOT_STATUS", "5")
    with pytest.raises(PbmError, match="bootout failed"):
        service.migrate(cfg(), checks=2, interval=0)
    assert len(backup.calls()) == 1 and len(list(old.iterdir())) == 2


def test_reregister(backup):
    backup.install_app()
    assert service.reregister(cfg()).status == "enabled"
    assert backup.calls() == ["service unregister", "service register"]


def test_migrate_puts_the_old_agent_back_if_launchd_does_not_load_the_job(backup, monkeypatch):
    # What this Mac showed: SMAppService says "enabled" while the old agent
    # holds the label, so register succeeds without loading anything.
    backup.install_app()
    old = legacy(backup)
    backup.launchctl(monkeypatch, "idle.txt")      # no managed_by: still the old agent
    (backup.root.parent / "service-state").write_text("1")
    c = cfg()
    with pytest.raises(PbmError, match="didn't load it"):
        service.migrate(c, checks=3, interval=0)
    assert backup.calls() == [f"bootout {c.domain} {old / 'agent.plist'}", "service register",
                              "service unregister", f"bootstrap {c.domain} {old / 'agent.plist'}"]
    assert len(list(old.iterdir())) == 2          # nothing removed


def test_migrate_waiting_for_approval_says_so_and_puts_the_old_agent_back(backup, monkeypatch):
    backup.install_app()
    old = legacy(backup)
    backup.launchctl(monkeypatch, "idle.txt")
    monkeypatch.setenv("FAKE_SERVICE_REGISTERS_AS", "2")
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REGISTERED", REGISTERED)
    with pytest.raises(PbmError, match="Login Items"):
        service.migrate(cfg(), checks=2, interval=0)
    assert backup.calls()[-1].startswith("bootstrap") and len(list(old.iterdir())) == 2


def test_app_job_loaded_needs_managed_by(backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    assert not service.app_job_loaded(cfg(), checks=1)
    backup.launchctl(monkeypatch, "registered.txt")
    assert service.app_job_loaded(cfg(), checks=1)


# --- choosing a destination (Phase 7) ------------------------------------------

MOUNT_OUTPUT = """/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)
/dev/disk3s5 on /System/Volumes/Data (apfs, local, journaled, nobrowse, protect, root data)
/dev/disk5s1 on /Volumes/Photo Drive (apfs, local, nodev, nosuid, journaled, noowners)
//me@nas._smb._tcp.local/photo on /Volumes/photo (smbfs, nodev, nosuid, mounted by me)
"""


class Volumes:
    # mount and diskutil as recorded (the first two lines from this Mac,
    # 2026-11-13; the drive and share are made up until verified).
    def __init__(self, internal=None):
        self.internal = {"/": True, "/Volumes/Photo Drive": False} if internal is None \
            else internal
        self.calls = []

    def __call__(self, command, timeout, on_timeout, **kwargs):
        self.calls.append(list(command))
        if command[0] == config.MOUNT:
            return subprocess.CompletedProcess(command, 0, MOUNT_OUTPUT, "")
        point = command[-1]
        if point not in self.internal:
            return subprocess.CompletedProcess(command, 1, b"", b"")
        return subprocess.CompletedProcess(
            command, 0, plistlib.dumps({"Internal": self.internal[point]}), b"")


@pytest.mark.parametrize("path, kind", [
    ("/Users/me/Pictures", "internal"),
    ("/Volumes/Photo Drive/Export", "external"),
    ("/Volumes/Photo Drive", "external"),
    ("/Volumes/Photo Drive 2/x", "internal"),       # not a prefix match on the name
    ("/Volumes/photo/Backups", "network"),
    ("/Users/me/Library/Mobile Documents/com~apple~CloudDocs/# Pictures/X", "icloud"),
])
def test_volume_kind(path, kind):
    assert service.volume_kind(path, Volumes()) == kind


def test_volume_kind_unknown_when_a_command_fails():
    def failing(command, timeout, on_timeout, **kwargs):
        raise PbmError("mount didn't answer.")
    assert service.volume_kind("/Volumes/X", failing) == "unknown"
    assert service.volume_kind("/Users/x", Volumes({})) == "unknown"


def test_destination_check(backup, tmp_path):
    c = cfg()
    runner = Volumes({"/": True})
    assert "absolute path" in service.destination_check(c, "relative", runner).problem
    assert "isn't a folder" in service.destination_check(c, str(tmp_path / "none"),
                                                         runner).problem
    inside = backup.state / "x"
    inside.mkdir()
    assert "state folder" in service.destination_check(c, str(inside), runner).problem
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    (fresh / ".DS_Store").write_text("")
    found = service.destination_check(c, str(fresh), runner)
    assert found.problem is None and found.empty and not found.years
    moved = tmp_path / "moved"
    for name in ("2019", "2026", "notes", "１２３４"):
        (moved / name).mkdir(parents=True)
    (moved / "2020").write_text("a file, not a year folder")
    found = service.destination_check(c, str(moved), runner)
    assert found.years == ("2019", "2026") and not found.empty
    assert list(backup.state.iterdir()) == [inside]      # reads only


# --- after a rebuild: the refused start (docs/backup-system.md, The rebuild problem) --

PRINTS = Path(__file__).resolve().parent / "fixtures" / "launchctl"
NEW = "5E5E5E5E-0000-4000-8000-000000000001"


def refused_job(backup, monkeypatch, remade=True, ready=True):
    # launchd's last start was refused (recorded 2026-11-14 11:31, record
    # EEEEEEEE). After registering again, launchd shows NEW if macOS had made
    # the new build's record (remade), else the same record again.
    backup.install_app()
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "needs_update.txt" if ready else "refused.txt")
    after = backup.root / "after.txt"
    text = (PRINTS / "through_app.txt").read_text()
    after.write_text(text.replace("EEEEEEEE-0000-4000-8000-000000000005", NEW) if remade
                     else text)
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REREGISTERED", str(after))
    config.load().lock.write_bytes(b"")


def test_first_refusal_waits_without_reregistering(backup, monkeypatch):
    refused_job(backup, monkeypatch, ready=False)
    agent = service.launchd.read(cfg().launchctl, cfg().target)
    state = service.setup_state(cfg(), agent)
    assert state.kind == "refused" and state.kind in service.LOADED_KINDS
    assert "Run Backup Now once more" in state.text and "Fix Backup Job" in state.text
    assert "click nothing else" in state.text and "will appear when macOS is ready" in state.text
    with pytest.raises(PbmError, match="Run Backup Now once more"):
        service.fix_job(cfg(), interval=0)
    assert backup.calls() == []                            # launchd only: nothing else asked


def test_a_record_that_needs_updating_is_ready_to_fix(backup, monkeypatch):
    refused_job(backup, monkeypatch)
    backup.launchctl(monkeypatch, "needs_update.txt")
    agent = service.launchd.read(cfg().launchctl, cfg().target)
    state = service.setup_state(cfg(), agent)
    assert state.kind == "needs fix" and "has now made a record" in state.text
    assert service.fix_job(cfg(), interval=0).startswith("Fixed")
    assert backup.calls() == ["service unregister", "service register"]


def test_fix_registers_again_and_sees_the_new_record(backup, monkeypatch):
    refused_job(backup, monkeypatch)
    assert service.fix_job(cfg(), interval=0).startswith("Fixed")
    assert backup.calls() == ["service unregister", "service register"]


def test_fix_says_when_macos_has_no_new_record_yet(backup, monkeypatch):
    refused_job(backup, monkeypatch, remade=False)
    with pytest.raises(PbmError, match="hasn't made a record for the new build yet") as error:
        service.fix_job(cfg(), checks=2, interval=0)
    assert "resets macOS's count" in str(error.value)
    assert "twice in a row" in str(error.value)
    assert "Wait until Fix Backup Job… appears before using it" in str(error.value)
    assert backup.calls() == ["service unregister", "service register"]


def test_fix_refuses_without_a_refused_start(backup, monkeypatch):
    backup.install_app()
    backup.launchctl(monkeypatch, "through_app.txt")
    with pytest.raises(PbmError, match="nothing to fix"):
        service.fix_job(cfg(), interval=0)
    assert backup.calls() == []


def test_fix_refuses_while_running_and_while_the_lock_is_held(backup, monkeypatch):
    refused_job(backup, monkeypatch)
    backup.launchctl(monkeypatch, "running.txt")
    with pytest.raises(PbmError, match="running now"):
        service.fix_job(cfg(), interval=0)
    refused_job(backup, monkeypatch)
    with open(cfg().lock, "rb") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(PbmError, match="holds the backup's lock"):
            service.fix_job(cfg(), interval=0)
    assert backup.calls() == []
