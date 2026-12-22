# pbm.service against stand-ins only: the fake launcher (never SMAppService)
# and the fake launchctl (never launchd). The lock is a temporary file.

import fcntl
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from pbm import config, service, settings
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


def test_without_an_export_folder_nothing_is_set_up(backup, monkeypatch):
    # No built-in folder (Phase 14): nothing runs until one is chosen.
    monkeypatch.delenv("PBM_DEST")
    backup.install_app()
    assert service.destination_problem(cfg()) == service.NO_FOLDER
    check = service.setup_check(cfg())
    assert not check.allowed and check.message == service.NO_FOLDER
    with pytest.raises(PbmError, match="No export folder"):
        service.set_up(cfg())
    assert backup.calls() == [] and not cfg().settings.exists()


def test_set_up_writes_defaults_and_registers(backup):
    backup.install_app()
    message = service.set_up(cfg())
    assert "set up" in message and "Default settings saved" in message
    assert backup.calls() == ["service register"]
    assert cfg().settings.read_text().startswith("skip_shared_albums=yes\nmissing_is_failure=yes\n")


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


def test_reregister(backup):
    backup.install_app()
    assert service.reregister(cfg()).status == "enabled"
    assert backup.calls() == ["service unregister", "service register"]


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
    assert "was updated" in state.text and "reconnecting scheduled backups" in state.text
    with pytest.raises(PbmError, match="reconnecting scheduled backups"):
        service.fix_job(cfg(), interval=0)
    assert backup.calls() == []                            # launchd only: nothing else asked


def test_a_record_that_needs_updating_is_ready_to_fix(backup, monkeypatch):
    refused_job(backup, monkeypatch)
    backup.launchctl(monkeypatch, "needs_update.txt")
    agent = service.launchd.read(cfg().launchctl, cfg().target)
    state = service.setup_state(cfg(), agent)
    assert state.kind == "needs fix" and "reconnecting scheduled backups" in state.text
    assert service.fix_job(cfg(), interval=0).startswith("Done")
    assert backup.calls() == ["service unregister", "service register"]


def test_fix_registers_again_and_sees_the_new_record(backup, monkeypatch):
    refused_job(backup, monkeypatch)
    assert service.fix_job(cfg(), interval=0).startswith("Done")
    assert backup.calls() == ["service unregister", "service register"]


def test_fix_says_when_macos_has_no_new_record_yet(backup, monkeypatch):
    refused_job(backup, monkeypatch, remade=False)
    with pytest.raises(PbmError, match="hasn't finished checking") as error:
        service.fix_job(cfg(), checks=2, interval=0)
    assert "tries again in a minute" in str(error.value)
    assert backup.calls() == ["service unregister", "service register"]


# --- Finishing an update (Phase 14, automatic): setup.finish_update ---------------

def finished_version():
    from pbm import preferences
    return preferences.read_finished(cfg().preferences)


def test_finish_update_after_one_refusal_retries_then_fixes(backup, monkeypatch):
    # One refused start: ask launchd for the second (no Run Backup Now
    # request), wait for it to show, then register again.
    from pbm import setup
    refused_job(backup, monkeypatch, ready=False)
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_KICKED", str(PRINTS / "needs_update.txt"))
    assert setup.finish_update(cfg(), interval=0, version="9.9").startswith("Done")
    assert backup.calls() == [f"kickstart {cfg().target}", "service unregister",
                              "service register", "photos request"]
    assert not cfg().run_now.exists() and finished_version() == "9.9"


def test_finish_update_after_two_refusals_only_fixes(backup, monkeypatch):
    from pbm import setup
    refused_job(backup, monkeypatch)
    assert setup.finish_update(cfg(), interval=0, version="9.9").startswith("Done")
    assert backup.calls() == ["service unregister", "service register", "photos request"]


def test_finish_update_waits_for_the_second_refusal_and_never_registers_early(backup,
                                                                              monkeypatch):
    # launchd still shows the first refusal after the retry: stop without
    # registering, which would reset macOS's count; nothing is saved.
    from pbm import setup
    refused_job(backup, monkeypatch, ready=False)
    with pytest.raises(PbmError, match="hasn't finished checking"):
        setup.finish_update(cfg(), checks=3, interval=0, version="9.9")
    assert backup.calls() == [f"kickstart {cfg().target}"]
    assert finished_version() != "9.9"


def test_a_new_version_starts_a_check_and_saves_when_it_ran(backup, monkeypatch):
    # The first opening of a version asks for an ordinary start; it ran
    # (launchd's run count went up without a refusal), so nothing else is done.
    from pbm import setup
    backup.install_app()
    backup.launchctl(monkeypatch, "through_app.txt")
    ran = backup.root / "ran.txt"
    ran.write_text((PRINTS / "through_app.txt").read_text().replace("runs = 13", "runs = 14"))
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_KICKED", str(ran))
    assert setup.finish_update(cfg(), interval=0, version="9.9") is None
    calls = [f"kickstart {cfg().target}", "photos request"]   # asked while the user is there
    assert backup.calls() == calls and not cfg().run_now.exists()
    assert finished_version() == "9.9"
    assert setup.finish_update(cfg(), interval=0, version="9.9") is None   # once only
    assert backup.calls() == calls


def test_a_new_version_whose_start_is_refused_finishes_the_update(backup, monkeypatch):
    # The first ordinary start is refused, then the second; then Fix.
    from pbm import setup
    backup.install_app()
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "through_app.txt")
    refused = backup.root / "refused.txt"
    refused.write_text((PRINTS / "refused.txt").read_text())
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_KICKED", str(refused))
    calls = []
    def second(seconds):
        # After the second kickstart, launchd shows the second refusal.
        if backup.calls().count(f"kickstart {cfg().target}") == 2 and not calls:
            calls.append(1)
            refused.write_text((PRINTS / "needs_update.txt").read_text())
    after = backup.root / "after.txt"
    after.write_text((PRINTS / "through_app.txt").read_text().replace(
        "EEEEEEEE-0000-4000-8000-000000000005", NEW))
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REREGISTERED", str(after))
    config.load().lock.write_bytes(b"")
    assert setup.finish_update(cfg(), interval=0, sleep=second, version="9.9").startswith("Done")
    assert backup.calls() == [f"kickstart {cfg().target}", f"kickstart {cfg().target}",
                              "service unregister", "service register", "photos request"]
    assert finished_version() == "9.9"


def test_finish_update_saves_when_not_set_up(backup, monkeypatch):
    from pbm import setup
    backup.install_app()
    backup.launchctl(monkeypatch, None)
    assert setup.finish_update(cfg(), interval=0, version="9.9") is None
    assert backup.calls() == [] and finished_version() == "9.9"


def test_start_check_only_when_refused_if_asked(backup, monkeypatch):
    # The second start is asked only while launchd shows the first refusal.
    from pbm import controls
    backup.install_app()
    backup.launchctl(monkeypatch, "through_app.txt")
    with pytest.raises(PbmError, match="isn't waiting to be started"):
        controls.start_check(cfg(), refused_only=True)
    assert backup.calls() == []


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


def test_photos_access_reads_the_launchers_answer(backup, monkeypatch):
    from pbm import setup
    backup.install_app()
    monkeypatch.setenv("FAKE_PHOTOS", "0")
    assert setup.photos_access(cfg()) == 0
    assert setup.photos_access(cfg(), request=True) == 0
    assert backup.calls() == ["photos status", "photos request"]


def test_after_an_update_photos_access_is_asked_only_with_a_photos_backup(backup, monkeypatch):
    # Folder backups only (main is the removed record of a first launch since
    # 2026-12-22): no Photos request, and each backup's folders are looked in.
    from pbm import setup
    backup.install_app()
    source = backup.root / "source"
    source.mkdir()
    cfg().settings.write_bytes(settings.DELETED_RECORD)
    settings.create_backup(cfg(), settings.Options(name="Docs", kind="folder", source=str(source),
                                                   destination=str(backup.root / "dest")))
    looked = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda path: (looked.append(str(path)), real(path))[1])
    setup.ask_for_access(cfg())
    assert backup.calls() == []
    assert looked[-2:] == [str(source), str(backup.root / "dest")]
    settings.create_backup(cfg(), settings.Options(name="Photos",
                                                   destination=str(backup.root / "dest")))
    setup.ask_for_access(cfg())
    assert backup.calls() == ["photos request"]
