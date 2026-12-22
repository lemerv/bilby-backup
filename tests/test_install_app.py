# pbm install-app: the bundle, built into tmp_path (never ~/Applications).
# The full build compiles the launcher with the real clang, packs the icon
# with iconutil and signs with codesign; it's skipped where those aren't
# there. Its slow steps (the bundled Python, its packages, rsync) are the
# stand-ins of conftest.build_steps.

import os
from datetime import datetime
import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbm import config
from pbm.core import APP_NAME, PbmError, run
from pbm.build_app import BUNDLE_ID, info_plist, launcher_source
from pbm.install_app import InstallPlan, backup_changes, describe_changes, install, \
    is_our_app, plan_install, signing_identity, signing_text


def can_build() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        return subprocess.run(["/usr/bin/xcrun", "--find", "clang"], capture_output=True,
                              timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.fixture(autouse=True)
def install_home(tmp_path, monkeypatch):
    # Bundle tests install the runner too: never write into the real home.
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


needs_tools = pytest.mark.skipif(not can_build(), reason="needs macOS and clang")


def old_job(home, script=None):
    # The job's plist before Phase 14, with the lockf command and launchd's
    # logs in it (the old LaunchAgent's and pre-move bundles' too).
    command = config.job_command(home)
    stdout, stderr = config.job_logs(home)
    return {**config.job_plist(), "ProgramArguments": [
        APP_NAME, config.BACKUP_MODE, *command[:-1], str(script or command[-1])],
        "StandardOutPath": str(stdout), "StandardErrorPath": str(stderr)}


def test_info_plist_names_the_app():
    info = info_plist()
    assert info["CFBundleName"] == info["CFBundleDisplayName"] == APP_NAME
    assert info["CFBundleExecutable"] == APP_NAME
    assert info["CFBundleIdentifier"] == BUNDLE_ID
    assert info["CFBundleIconFile"] == "AppIcon"
    assert "LSUIElement" not in info                      # a normal app, in the Dock
    # The job's Photos access counts as the app's: without a reason, macOS kills it.
    assert "photos" in info["NSPhotoLibraryUsageDescription"]


def test_no_compiler_is_explained(tmp_path):
    def runner(command, *args, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="")
    with pytest.raises(PbmError, match="xcode-select --install"):
        plan_install(tmp_path, runner)


def test_the_signing_certificate_is_used_only_when_valid_and_named():
    def answer(stdout, returncode=0):
        def runner(command, *args, **kwargs):
            assert command[:2] == ["/usr/bin/security", "find-identity"]   # reads only
            return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
        return runner
    listed = ('  1) 1111111111111111111111111111111111111111 "Apple Development: x"\n'
              '  2) ABCDEF0123456789ABCDEF0123456789ABCDEF01 "Bilby Backup Local Signing"\n'
              "     2 valid identities found\n")
    assert signing_identity(answer(listed)) == "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
    assert signing_identity(answer("     0 valid identities found\n")) is None
    assert signing_identity(answer(listed, returncode=1)) is None
    similar = '  1) ABCDEF0123456789ABCDEF0123456789ABCDEF01 "Bilby Backup Local Signing 2"\n'
    assert signing_identity(answer(similar)) is None

    plan = InstallPlan(Path("/a.app"), False)
    assert "ad hoc" in signing_text(plan) and "new-mac.md" in signing_text(plan)
    signed = InstallPlan(Path("/a.app"), False, identity="ABC")
    assert "ad hoc" not in signing_text(signed)


def test_launcher_loads_the_bundled_python_and_runs_a_fixed_command():
    source = launcher_source()
    assert '"lib/libpython3.13.dylib"' in source and "PYTHONHOME" in source
    assert '"-I", "-B", "-u", launch' in source and "__PYVENV_LAUNCHER__" not in source
    assert f'@"{config.LABEL}.plist"' in source and "agentServiceWithPlistName" in source
    for relative in config.launcher_paths().values():
        assert f'"{relative}"' in source
    assert "/Users/" not in source                         # the same launcher for everyone


@pytest.fixture
def backup_launcher(tmp_path):
    # The launcher compiled with a fake lockf (a shell script) in place of
    # /usr/bin/lockf, so --backup can be run without the real backup.
    if not can_build():
        pytest.skip("needs macOS and clang")
    from pbm.build_app import compile_launcher
    fake = tmp_path / "fake-lockf"
    fake.write_text('#!/bin/sh\nexec /bin/sh -c "$FAKE_LOCKF" fake-lockf "$@"\n')
    fake.chmod(0o755)
    macos = tmp_path / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    (tmp_path / "Contents" / "Resources" / "bin").mkdir(parents=True)
    launcher = macos / APP_NAME
    compile_launcher(tmp_path / "launcher.m", launcher, defines=(f'-DBACKUP_LOCKF="{fake}"',))
    return SimpleNamespace(launcher=str(launcher), fake=str(fake), folder=tmp_path,
                           tools=tmp_path / "Contents" / "Resources" / "bin")


def run_backup(launcher, command, script, **kwargs):
    env = {**os.environ, "FAKE_LOCKF": script}
    return subprocess.Popen([launcher.launcher, "--backup", *command], env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)


def job_output():
    stdout, stderr = config.job_logs(Path.home())
    return (stdout.read_text() if stdout.exists() else "",
            stderr.read_text() if stderr.exists() else "")


def test_backup_mode_notes_when_the_schedule_checked(backup_launcher):
    # Each start touches last-check beside the lock (user, 2026-12-22), so the
    # window can say when the schedule last checked; never the backup's files.
    from pbm import marker
    note = Path.home() / config.launcher_paths()["last_check"]
    note.parent.mkdir(parents=True, exist_ok=True)
    assert marker.last_check(note) is None
    run_backup(backup_launcher, [], "exit 0").wait(timeout=30)
    seen = marker.last_check(note)
    assert seen is not None and abs((datetime.now() - seen).total_seconds()) < 60
    assert note.read_bytes() == b""


def test_backup_mode_runs_the_fixed_lockf_command_and_returns_its_exit_code(backup_launcher):
    seen = backup_launcher.folder / "seen"
    done = run_backup(backup_launcher, [], f'printf "%s|" "$@" > "{seen}"; '
                      f'printf "%s" "$PATH" > "{seen}.path"; echo out; echo err >&2; exit 75')
    out, err = done.communicate(timeout=30)
    assert done.returncode == 75                           # lockf's "held" code passes through
    command = config.job_command(Path.home())
    assert seen.read_text() == "|".join(command[1:]) + "|"
    # Its output goes to launchd's old log files, appended, not to launchd.
    assert (out, err) == ("", "") and job_output() == ("out\n", "err\n")
    run_backup(backup_launcher, [], "echo again").wait(timeout=30)
    assert job_output()[0] == "out\nagain\n"
    # The bundle's tools come first, so the script finds its osxphotos and rsync.
    tools = Path((seen.parent / "seen.path").read_text().split(":")[0])
    assert tools.resolve() == backup_launcher.tools.resolve()


# getiopolicy_np's values (sys/resource.h): the policy type and scope, off and on.
MATERIALIZE_DATALESS, SCOPE_PROCESS, MATERIALIZE_OFF, MATERIALIZE_ON = 3, 0, 1, 2
READ_POLICY = ("import ctypes; libc = ctypes.CDLL(None); "
               f"print(libc.getiopolicy_np({MATERIALIZE_DATALESS}, {SCOPE_PROCESS}))")


def as_launchd_starts_it() -> None:
    # In the child before exec: downloading dataless files off, as a launchd
    # job starts (the system default). A session from Terminal has it on.
    import ctypes
    ctypes.CDLL(None).setiopolicy_np(MATERIALIZE_DATALESS, SCOPE_PROCESS, MATERIALIZE_OFF)


def test_backup_mode_lets_the_job_download_evicted_files(backup_launcher):
    # The launcher turns it on, and lockf's children (the script, osxphotos)
    # inherit it.
    control = subprocess.run([sys.executable, "-c", READ_POLICY], capture_output=True,
                             text=True, timeout=30, preexec_fn=as_launchd_starts_it)
    assert control.stdout.strip() == str(MATERIALIZE_OFF)
    seen = backup_launcher.folder / "policy"
    done = run_backup(backup_launcher, [],
                      f'{sys.executable} -c "{READ_POLICY}" > "{seen}"',
                      preexec_fn=as_launchd_starts_it)
    done.communicate(timeout=30)
    assert done.returncode == 0 and job_output()[1] == ""
    assert seen.read_text().strip() == str(MATERIALIZE_ON)


def test_backup_mode_accepts_no_command(backup_launcher):
    made = backup_launcher.folder / "made"
    for command in (["/usr/bin/touch", str(made)], [backup_launcher.fake, "-k", "/l", "/s.sh"]):
        done = run_backup(backup_launcher, command, f'touch "{made}"')
        _, err = done.communicate(timeout=30)
        assert done.returncode == 64 and "takes no arguments" in err and not made.exists()


def test_backup_mode_passes_a_stop_on_and_reports_a_killed_child(backup_launcher):
    import signal
    import time
    ready, stopped = backup_launcher.folder / "ready", backup_launcher.folder / "stopped"
    script = (f'trap \'touch "{stopped}"; exit 3\' TERM; touch "{ready}"; '
              'while :; do sleep 0.1; done')
    going = run_backup(backup_launcher, [], script)
    deadline = time.monotonic() + 30
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    going.send_signal(signal.SIGTERM)
    assert going.wait(timeout=30) == 3 and stopped.exists()

    killed = run_backup(backup_launcher, [], "kill -KILL $$")
    assert killed.wait(timeout=30) == 128 + signal.SIGKILL


@needs_tools
def test_the_swap_runs_inside_the_callers_hold(tmp_path, build_steps):
    plan = plan_install(tmp_path / "apps")
    script = config.default_paths(Path.home(), config.LABEL)["script"]
    seen = []

    def around(swap):
        seen.append((plan.app.exists(), script.exists()))
        swap()
        seen.append((plan.app.exists(), script.exists()))
    install(plan, around_swap=around, steps=build_steps)
    # The app installs its own script (pbm.setup): install-app never does.
    assert seen == [(False, False), (True, False)]

    def refuse(swap):
        raise PbmError("A backup is running")
    with pytest.raises(PbmError, match="running"):
        install(plan_install(tmp_path / "apps"), around_swap=refuse, steps=build_steps)
    assert not script.exists()
    assert [p.name for p in (tmp_path / "apps").iterdir()] == [f"{APP_NAME}.app"]


@needs_tools
def test_build_replace_and_refuse(tmp_path, build_steps):
    apps = tmp_path / "apps"
    plan = plan_install(apps)
    assert not plan.exists
    install(plan, steps=build_steps)

    contents = plan.app / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == BUNDLE_ID
    launcher = contents / "MacOS" / APP_NAME
    assert os.access(launcher, os.X_OK)
    assert launcher.read_bytes()[:4] in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")  # Mach-O
    assert "from pbm.gui.app import main" in (contents / "Resources" / "launch.py").read_text()
    assert (contents / "Resources" / "AppIcon.icns").stat().st_size > 10_000
    assert is_our_app(plan.app)

    # The job ships inside; the script is installed by the app itself, outside
    # the signed bundle (pbm.setup), never by install-app.
    paths = {**config.bundle_paths(plan.app, config.LABEL),
             "script": config.default_paths(Path.home(), config.LABEL)["script"]}
    assert not (contents / "Resources" / config.SCRIPT_NAME).exists()
    assert not paths["script"].exists()
    assert plistlib.loads(paths["plist"].read_bytes()) == config.job_plist()
    assert info["LSMinimumSystemVersion"] == "13.0"
    assert run(["/usr/bin/codesign", "--verify", "--deep", str(plan.app)], 60, "codesign",
               capture_output=True).returncode == 0
    # A --service mode it doesn't know registers nothing (the real modes are
    # never run in tests: this bundle has the real app's bundle id).
    done = run([str(launcher), "--service", "nonsense"], 30, "launcher", capture_output=True,
               text=True)
    assert done.returncode == 64 and done.stdout.startswith("error unknown --service mode")

    # Again: replaced in place, with nothing left beside it.
    # A pre-move bundle's copy must disappear on replacement.
    (contents / "Resources" / config.SCRIPT_NAME).write_text("# pre-move copy\n")
    again = plan_install(apps)
    assert again.exists
    install(again, steps=build_steps)
    assert not (contents / "Resources" / config.SCRIPT_NAME).exists()
    assert [p.name for p in apps.iterdir()] == [f"{APP_NAME}.app"]

    # Someone else's app of the same name is never replaced.
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / f"{APP_NAME}.app" / "Contents").mkdir(parents=True)
    with pytest.raises(PbmError, match="wasn't made by pbm"):
        plan_install(tmp_path / "other", run)


# --- what install-app changes in the backup (stand-ins only) -------------------------

def natural(monkeypatch, backup):
    # config chooses the plist and script itself, as on a real Mac.
    monkeypatch.delenv("PBM_PLIST")
    monkeypatch.delenv("PBM_SCRIPT")
    app = backup.root / "Bilby Backup.app"
    return InstallPlan(app, app.exists())


def install_job(plan, plist=None):
    paths = config.bundle_paths(plan.app, config.LABEL)
    paths["plist"].parent.mkdir(parents=True, exist_ok=True)
    paths["plist"].write_bytes(plistlib.dumps(plist or config.job_plist()))
    arguments = (plist or config.job_plist())["ProgramArguments"]
    script = Path(arguments[-1] if len(arguments) > 2 else config.job_command(Path.home())[-1])
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_bytes(config.SCRIPT_SOURCE.read_bytes())


def test_a_registered_job_is_registered_again_only_when_its_plist_changes(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    backup.install_app()
    install_job(plan)
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "idle.txt")
    changes = backup_changes(plan, config.load())
    assert changes.registration == "enabled" and "registered" in changes.runs_from
    assert changes.plist_diff == () and changes.script_diff == ()
    assert not changes.reregister                          # a rebuild alone doesn't help
    assert "registered again" not in "\n".join(describe_changes(changes))
    stale = config.job_plist()
    stale["StartInterval"] = 600
    install_job(plan, stale)
    changes = backup_changes(plan, config.load())
    assert changes.reregister and changes.plist_diff
    assert "registered again" in "\n".join(describe_changes(changes))
    assert backup.calls() == []                            # status only: nothing changed


def test_script_diff_reads_the_installed_script(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    backup.install_app()
    install_job(plan)
    script = Path(config.job_command(Path.home())[-1])
    script.write_text("# installed version\n")
    backup.launchctl(monkeypatch, "idle.txt")
    cfg = config.load()
    changes = backup_changes(plan, cfg)
    assert cfg.script == script
    assert changes.script_diff[0] == f"--- {script}"
    assert "-# installed version" in changes.script_diff
    assert changes.reregister is False   # not registered in this fixture


def test_refused_while_a_run_is_going_or_launchd_is_silent(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    backup.launchctl(monkeypatch, "running.txt")
    assert "running now" in (backup_changes(plan, config.load()).refused or "")
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_STATUS", "5")
    assert "Couldn't ask launchd" in (backup_changes(plan, config.load()).refused or "")


def test_nothing_set_up_offers_setup(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    changes = backup_changes(plan, config.load())
    assert changes.offer_setup and "isn't set up" in changes.runs_from
    assert changes.script_diff and changes.plist_diff     # everything is new
    assert "set up the backup" in "\n".join(describe_changes(changes))


def answers(monkeypatch, *replies):
    queue = list(replies)
    monkeypatch.setattr("builtins.input", lambda prompt="": queue.pop(0))
    return queue


def fake_build(monkeypatch, backup, plan, events):
    import pbm.install_app as installing

    def build(plan_, runner=None, around_swap=lambda swap: swap(), steps=None):
        def swap():
            events.append("swap")
            install_job(plan)
            backup.install_app()
        around_swap(swap)
        return installing.Signature("same", "same")
    monkeypatch.setattr(installing, "plan_install", lambda folder: plan)
    monkeypatch.setattr(installing, "install", build)


def test_install_app_asks_and_holds_the_lock_while_swapping(backup, monkeypatch, capsys):
    from pbm import __main__ as front, service
    plan = natural(monkeypatch, backup)
    backup.install_app()
    install_job(plan, {**config.job_plist(), "StartInterval": 600})
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "idle.txt")
    config.load().lock.write_bytes(b"")
    events: list[str] = []
    fake_build(monkeypatch, backup, plan, events)
    real_hold = service.held_lock

    def watched(cfg):
        events.append("lock")
        return real_hold(cfg)
    monkeypatch.setattr(service, "held_lock", watched)

    answers(monkeypatch, "n")
    assert front.install_app() == 1 and events == [] and "Nothing changed" in \
        capsys.readouterr().out
    answers(monkeypatch, "y")
    assert front.install_app() == 0
    assert events == ["lock", "swap"]
    assert backup.calls() == ["service unregister", "service register"]


def test_install_app_refuses_while_running(backup, monkeypatch, capsys):
    from pbm import __main__ as front
    plan = natural(monkeypatch, backup)
    backup.launchctl(monkeypatch, "running.txt")
    events: list[str] = []
    fake_build(monkeypatch, backup, plan, events)
    answers(monkeypatch)                                   # never asked
    assert front.install_app() == 1 and events == []
    assert "running now" in capsys.readouterr().err


def test_install_app_sets_up_only_on_a_yes_and_asks_about_the_destination(backup, monkeypatch):
    from pbm import __main__ as front
    plan = natural(monkeypatch, backup)
    (config.load().destination / "2024").mkdir()           # files but no export database
    events: list[str] = []
    fake_build(monkeypatch, backup, plan, events)
    answers(monkeypatch, "y", "n")
    assert front.install_app() == 0 and backup.calls() == []
    (backup.root.parent / "service-state").write_text("0")
    answers(monkeypatch, "y", "y")                         # start anyway, by choice
    assert front.install_app() == 0 and backup.calls() == ["service register"]
    assert config.load().settings.exists()


# --- whose app it is ------------------------------------------------------------

def test_only_bilby_backups_bundle_id_is_ours(tmp_path):
    app = tmp_path / f"{APP_NAME}.app"
    (app / "Contents").mkdir(parents=True)
    for bundle_id, ours in ((BUNDLE_ID, True), ("local.photos-backup", False),
                            ("local.photos-backup-monitor", False), ("com.example.other", False)):
        (app / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": bundle_id}))
        assert is_our_app(app) is ours
    assert BUNDLE_ID == "io.github.lemerv.bilby-backup"


# --- the app's code signature (docs/backup-system.md, The rebuild problem) -----------

class Done:
    def __init__(self, stderr="", returncode=0):
        self.stderr, self.stdout, self.returncode = stderr, "", returncode


def test_cdhash_is_read_from_codesign(tmp_path):
    from pbm.install_app import cdhash
    seen = []

    def runner(command, *args, **kwargs):
        seen.append(command)
        return Done("Executable=/x\nIdentifier=io.github.lemerv.bilby-backup\n"
                    "CDHash=be1c0072bfea561bc1d8feab1c0e8ac6a6644f6b\nTeamIdentifier=not set\n")
    assert cdhash(tmp_path, runner) == "be1c0072bfea561bc1d8feab1c0e8ac6a6644f6b"
    assert seen == [["/usr/bin/codesign", "-dv", "--verbose=4", str(tmp_path)]]
    assert cdhash(tmp_path, lambda *a, **k: Done("not signed at all", 1)) is None

    def hangs(*args, **kwargs):
        raise PbmError("codesign took over a minute")
    assert cdhash(tmp_path, hangs) is None


def test_signature_text_says_what_a_rebuild_means():
    from pbm.install_app import Signature, signature_text
    assert signature_text(Signature(None, "b")) is None                 # a first install
    assert "unchanged" in signature_text(Signature("a", "a"))
    changed = signature_text(Signature("a", "b"))
    assert "refuses the job's next start" in changed
    assert "reconnects scheduled backups itself" in changed
    assert "Couldn't compare" in signature_text(Signature("a", None))


@needs_tools
def test_a_rebuild_reports_whether_the_signature_changed(tmp_path, monkeypatch, build_steps):
    apps = tmp_path / "apps"

    def build_app(plan):
        return install(plan, steps=build_steps)
    first = build_app(plan_install(apps))
    assert first.before is None and first.after and first.changed is None
    same = build_app(plan_install(apps))                    # nothing changed: same cdhash
    assert same.before == first.after and same.changed is False
    script = tmp_path / "changed.sh"
    script.write_text(config.SCRIPT_SOURCE.read_text() + "\n# changed\n")
    monkeypatch.setattr(config, "SCRIPT_SOURCE", script)
    changed = build_app(plan_install(apps))                 # script alone keeps the cdhash
    assert changed.before == first.after and changed.changed is False

    import pbm.build_app as building
    original = building.info_plist
    monkeypatch.setattr(building, "info_plist", lambda: {**original(), "PBMTest": "changed"})
    info_changed = build_app(plan_install(apps))
    assert info_changed.before == first.after and info_changed.changed is True
    source = building.launcher_source
    monkeypatch.setattr(building, "launcher_source", lambda: source().replace(
        "takes no arguments", "accepts no arguments"))
    launcher_changed = build_app(plan_install(apps))
    assert launcher_changed.before == info_changed.after and launcher_changed.changed is True


def test_install_app_says_when_the_signature_changes(backup, monkeypatch, capsys):
    import pbm.install_app as installing
    from pbm import __main__ as front
    plan = natural(monkeypatch, backup)
    backup.install_app()
    install_job(plan)
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "idle.txt")
    fake_build(monkeypatch, backup, plan, [])
    monkeypatch.setattr(installing, "install",
                        lambda *a, **k: installing.Signature("old", "new"))
    answers(monkeypatch, "y")
    assert front.install_app() == 0
    out = capsys.readouterr().out
    assert "changes the app's code signature" in out and "reconnects scheduled backups" in out
    assert backup.calls() == []                            # not registered again
