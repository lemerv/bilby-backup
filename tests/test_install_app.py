# pbm install-app: the bundle, built into tmp_path (never ~/Applications).
# The full build compiles the launcher with the real clang and packs the icon
# with iconutil; it's skipped where those aren't there.

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbm import config
from pbm.core import APP_NAME, PbmError, run
from pbm.install_app import BUNDLE_ID, InstallPlan, backup_changes, build_app, \
    describe_changes, info_plist, is_our_app, launcher_source, plan_install, signing_identity, \
    signing_text


def can_build() -> bool:
    if sys.platform != "darwin" or sys.prefix == sys.base_prefix:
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


needs_tools = pytest.mark.skipif(not can_build(), reason="needs macOS, a venv and clang")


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
    if sys.prefix == sys.base_prefix:
        pytest.skip("needs the project's venv")
    with pytest.raises(PbmError, match="xcode-select --install"):
        plan_install(tmp_path, runner)


def test_the_signing_certificate_is_used_only_when_valid_and_named():
    def answer(stdout, returncode=0):
        def runner(command, *args, **kwargs):
            assert command[:2] == ["/usr/bin/security", "find-identity"]   # reads only
            return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
        return runner
    listed = ('  1) 1111111111111111111111111111111111111111 "Apple Development: x"\n'
              '  2) ABCDEF0123456789ABCDEF0123456789ABCDEF01 "Photos Backup Local Signing"\n'
              "     2 valid identities found\n")
    assert signing_identity(answer(listed)) == "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
    assert signing_identity(answer("     0 valid identities found\n")) is None
    assert signing_identity(answer(listed, returncode=1)) is None
    similar = '  1) ABCDEF0123456789ABCDEF0123456789ABCDEF01 "Photos Backup Local Signing 2"\n'
    assert signing_identity(answer(similar)) is None

    plan = InstallPlan(Path("/a.app"), Path("/v"), Path("/p"), False)
    assert "ad hoc" in signing_text(plan) and "new-mac.md" in signing_text(plan)
    signed = InstallPlan(Path("/a.app"), Path("/v"), Path("/p"), False, identity="ABC")
    assert "ad hoc" not in signing_text(signed)


@needs_tools
def test_launcher_names_python_and_the_venv(tmp_path):
    plan = plan_install(tmp_path)
    source = launcher_source(plan)
    assert str(plan.python_library) in source
    assert str(plan.venv / "bin" / "python") in source
    assert "__PYVENV_LAUNCHER__" in source and "launch.py" in source
    assert f'@"{config.LABEL}.plist"' in source and "agentServiceWithPlistName" in source


@pytest.fixture
def backup_launcher(tmp_path):
    # The launcher compiled with a fake lockf (a shell script) in place of
    # /usr/bin/lockf, so --backup can be run without the real backup.
    if not can_build():
        pytest.skip("needs macOS, a venv and clang")
    fake = tmp_path / "fake-lockf"
    fake.write_text('#!/bin/sh\nexec /bin/sh -c "$FAKE_LOCKF" fake-lockf "$@"\n')
    fake.chmod(0o755)
    source = tmp_path / "launcher.m"
    source.write_text(launcher_source(plan_install(tmp_path / "apps")))
    launcher = tmp_path / "launcher"
    built = run(["/usr/bin/xcrun", "clang", "-O2", "-Wall", "-fobjc-arc",
                 f'-DBACKUP_LOCKF="{fake}"', "-framework", "Foundation",
                 "-framework", "ServiceManagement", "-o", str(launcher), str(source)],
                300, "clang", capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    return SimpleNamespace(launcher=str(launcher), fake=str(fake), folder=tmp_path)


def run_backup(launcher, command, script, **kwargs):
    env = {**os.environ, "FAKE_LOCKF": script}
    return subprocess.Popen([launcher.launcher, "--backup", *command], env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)


def test_backup_mode_runs_lockf_and_returns_its_exit_code(backup_launcher):
    seen = backup_launcher.folder / "seen"
    done = run_backup(backup_launcher, [backup_launcher.fake, "-k", "/a lock", "/s.sh"],
                      f'printf "%s|" "$@" > "{seen}"; echo out; exit 75')
    out, _ = done.communicate(timeout=30)
    assert done.returncode == 75 and out == "out\n"   # lockf's "held" exit code passes through
    assert seen.read_text() == "-k|/a lock|/s.sh|"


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
    done = run_backup(backup_launcher, [backup_launcher.fake],
                      f'{sys.executable} -c "{READ_POLICY}" > "{seen}"',
                      preexec_fn=as_launchd_starts_it)
    _, err = done.communicate(timeout=30)
    assert done.returncode == 0 and err == ""
    assert seen.read_text().strip() == str(MATERIALIZE_ON)


def test_backup_mode_refuses_anything_but_lockf(backup_launcher):
    made = backup_launcher.folder / "made"
    done = run_backup(backup_launcher, ["/usr/bin/touch", str(made)], "exit 0")
    _, err = done.communicate(timeout=30)
    assert done.returncode == 64 and "runs only" in err and not made.exists()
    done = run_backup(backup_launcher, [], "exit 0")
    assert done.wait(timeout=30) == 64


def test_backup_mode_passes_a_stop_on_and_reports_a_killed_child(backup_launcher):
    import signal
    import time
    ready, stopped = backup_launcher.folder / "ready", backup_launcher.folder / "stopped"
    script = (f'trap \'touch "{stopped}"; exit 3\' TERM; touch "{ready}"; '
              'while :; do sleep 0.1; done')
    going = run_backup(backup_launcher, [backup_launcher.fake], script)
    deadline = time.monotonic() + 30
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    going.send_signal(signal.SIGTERM)
    assert going.wait(timeout=30) == 3 and stopped.exists()

    killed = run_backup(backup_launcher, [backup_launcher.fake], "kill -KILL $$")
    assert killed.wait(timeout=30) == 128 + signal.SIGKILL


@needs_tools
def test_the_swap_runs_inside_the_callers_hold(tmp_path):
    plan = plan_install(tmp_path / "apps")
    script = config.default_paths(Path.home(), config.LABEL)["script"]
    seen = []

    def around(swap):
        seen.append((plan.app.exists(), script.exists()))
        swap()
        seen.append((plan.app.exists(), script.exists()))
    build_app(plan, around_swap=around)
    assert seen == [(False, False), (True, True)]
    before = script.stat().st_ino

    def refuse(swap):
        raise PbmError("A backup is running")
    with pytest.raises(PbmError, match="running"):
        build_app(plan_install(tmp_path / "apps"), around_swap=refuse)
    assert script.stat().st_ino == before
    assert [p.name for p in (tmp_path / "apps").iterdir()] == [f"{APP_NAME}.app"]


def test_script_replacement_preserves_open_readers_and_cleans_up(tmp_path, monkeypatch):
    from pbm.install_app import install_script
    path = tmp_path / "support" / config.SCRIPT_NAME
    path.parent.mkdir()
    path.write_bytes(b"old script\n")
    write = Path.write_bytes

    def private_sibling(temporary, data):
        assert temporary.parent == path.parent and temporary != path
        assert temporary.stat().st_mode & 0o777 == 0o600
        return write(temporary, data)
    monkeypatch.setattr(Path, "write_bytes", private_sibling)
    with path.open("rb") as running:
        install_script(path)
        assert running.read() == b"old script\n"
    assert path.read_bytes() == config.SCRIPT_SOURCE.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o755
    before = path.stat().st_ino

    def fail(source, target):
        assert source.parent == path.parent and target == path
        raise OSError("rename failed")
    monkeypatch.setattr(os, "rename", fail)
    with pytest.raises(OSError, match="rename failed"):
        install_script(path)
    assert path.stat().st_ino == before
    assert list(path.parent.iterdir()) == [path]


@needs_tools
def test_build_replace_and_refuse(tmp_path):
    apps = tmp_path / "apps"
    plan = plan_install(apps)
    assert not plan.exists
    build_app(plan)

    contents = plan.app / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == BUNDLE_ID
    launcher = contents / "MacOS" / APP_NAME
    assert os.access(launcher, os.X_OK)
    assert launcher.read_bytes()[:4] in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")  # Mach-O
    assert "from pbm.gui.app import main" in (contents / "Resources" / "launch.py").read_text()
    assert (contents / "Resources" / "AppIcon.icns").stat().st_size > 10_000
    assert is_our_app(plan.app)

    # The job ships inside; the script is outside the signed bundle.
    paths = {**config.bundle_paths(plan.app, config.LABEL),
             "script": config.default_paths(Path.home(), config.LABEL)["script"]}
    assert not (contents / "Resources" / config.SCRIPT_NAME).exists()
    assert paths["script"].read_bytes() == config.SCRIPT_SOURCE.read_bytes()
    assert os.access(paths["script"], os.X_OK)
    assert plistlib.loads(paths["plist"].read_bytes()) == config.job_plist(plan.app)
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
    build_app(again)
    assert not (contents / "Resources" / config.SCRIPT_NAME).exists()
    assert [p.name for p in apps.iterdir()] == [f"{APP_NAME}.app"]

    # The app under its earlier name goes once the new one is in, if it's ours.
    old = apps / "Photos Backup Monitor.app"
    old.mkdir()
    build_app(plan)   # a stale plan, made before the old app was there: kept
    assert old.exists()
    (old / "Contents").mkdir()
    (old / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": BUNDLE_ID}))
    renamed = plan_install(apps)
    assert renamed.old == (old,)
    build_app(renamed)
    assert [p.name for p in apps.iterdir()] == [f"{APP_NAME}.app"]

    # Someone else's app under the earlier name is never removed.
    (old / "Contents").mkdir(parents=True)
    assert plan_install(apps).old == ()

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
    app = backup.root / "Photos Backup.app"
    return InstallPlan(app, Path(sys.prefix), Path("/nowhere/Python"), app.exists())


def install_job(plan, plist=None):
    paths = config.bundle_paths(plan.app, config.LABEL)
    paths["plist"].parent.mkdir(parents=True, exist_ok=True)
    paths["plist"].write_bytes(plistlib.dumps(plist or config.job_plist(plan.app)))
    script = Path((plist or config.job_plist(plan.app))["ProgramArguments"][-1])
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_bytes(config.SCRIPT_SOURCE.read_bytes())


def test_the_old_launchagent_is_reported_and_offered_for_migration(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    legacy = backup.root / "legacy"
    legacy.mkdir()
    (legacy / "backup.sh").write_bytes(config.SCRIPT_SOURCE.read_bytes())
    old = config.job_plist(plan.app)
    old["ProgramArguments"][-1] = str(legacy / "backup.sh")
    (legacy / "agent.plist").write_bytes(plistlib.dumps(old))
    backup.launchctl(monkeypatch, "idle.txt")
    changes = backup_changes(plan, config.load())
    assert changes.legacy and "old LaunchAgent" in changes.runs_from
    assert changes.script_diff == ()                       # the same script
    assert any(str(legacy / "backup.sh") in line for line in changes.plist_diff
               if line.startswith("-"))
    assert not changes.reregister and not changes.offer_setup and changes.refused is None
    text = "\n".join(describe_changes(changes))
    assert "The script: unchanged" in text and "move the backup into the app" in text
    assert backup.calls() == []                            # nothing asked of the launcher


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
    stale = config.job_plist(plan.app)
    stale["StartInterval"] = 600
    install_job(plan, stale)
    changes = backup_changes(plan, config.load())
    assert changes.reregister and changes.plist_diff
    assert "registered again" in "\n".join(describe_changes(changes))
    assert backup.calls() == []                            # status only: nothing changed


@pytest.mark.parametrize("bundled", [True, False])
def test_script_diff_reads_the_current_location(backup, monkeypatch, bundled):
    plan = natural(monkeypatch, backup)
    backup.install_app()
    job = config.job_plist(plan.app)
    if bundled:
        job["ProgramArguments"][-1] = str(plan.app / "Contents/Resources" / config.SCRIPT_NAME)
    install_job(plan, job)
    script = Path(job["ProgramArguments"][-1])
    script.write_text("# installed version\n")
    backup.launchctl(monkeypatch, "idle.txt")
    cfg = config.load()
    changes = backup_changes(plan, cfg)
    assert cfg.script == script and not config.read_run_again(cfg.script)
    assert changes.script_diff[0] == f"--- {script}"
    assert "-# installed version" in changes.script_diff
    assert changes.reregister is False   # not registered in this fixture
    assert changes.moves_script is bundled
    text = "\n".join(describe_changes(changes))
    assert ("one last time for this move" in text) is bundled
    if bundled:
        assert "once more, click nothing else" in text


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
    import pbm.install_app as install

    def build(plan_, runner=None, around_swap=lambda swap: swap()):
        def swap():
            events.append("swap")
            install_job(plan)
            backup.install_app()
        around_swap(swap)
        return install.Signature("same", "same")
    monkeypatch.setattr(install, "plan_install", lambda folder: plan)
    monkeypatch.setattr(install, "build_app", build)


def test_install_app_asks_and_holds_the_lock_while_swapping(backup, monkeypatch, capsys):
    from pbm import __main__ as front, service
    plan = natural(monkeypatch, backup)
    backup.install_app()
    install_job(plan, {**config.job_plist(plan.app), "StartInterval": 600})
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


def test_install_app_migrates_only_on_a_yes(backup, monkeypatch, capsys):
    from pbm import __main__ as front
    plan = natural(monkeypatch, backup)
    legacy = backup.root / "legacy"
    legacy.mkdir()
    (legacy / "agent.plist").write_bytes(plistlib.dumps(config.job_plist(plan.app)))
    (legacy / "backup.sh").write_text("#!/bin/bash\n")
    backup.launchctl(monkeypatch, "idle.txt")
    events: list[str] = []
    fake_build(monkeypatch, backup, plan, events)
    answers(monkeypatch, "y", "")                          # build: yes; migrate: default no
    assert front.install_app() == 0 and events == ["swap"]
    assert backup.calls() == [] and len(list(legacy.iterdir())) == 2
    answers(monkeypatch, "y", "y")                         # launchd never shows the app's job
    assert front.install_app() == 1
    assert "didn't load it" in capsys.readouterr().err
    assert backup.calls()[-1].startswith("bootstrap") and len(list(legacy.iterdir())) == 2
    (backup.root.parent / "service-state").write_text("0")
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REGISTERED",
                       str(Path(__file__).parent / "fixtures/launchctl/registered.txt"))
    answers(monkeypatch, "y", "y")
    assert front.install_app() == 0
    assert backup.calls()[-1] == "service register" and list(legacy.iterdir()) == []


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


# --- the rename of 2026-11-13: the job under its earlier label is retired ----------

def test_the_earlier_bundle_id_is_still_ours(tmp_path):
    app = tmp_path / f"{APP_NAME}.app"
    (app / "Contents").mkdir(parents=True)
    for bundle_id, ours in (("local.photos-backup-monitor", True), (BUNDLE_ID, True),
                            ("com.example.other", False)):
        (app / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": bundle_id}))
        assert is_our_app(app) is ours
    assert BUNDLE_ID == "local.photos-backup"


def install_earlier_job(plan):
    # The bundle as built before the rename: its plist under config.OLD_LABEL.
    plist = {**config.job_plist(plan.app), "Label": config.OLD_LABEL}
    path = config.bundle_paths(plan.app, config.OLD_LABEL)["plist"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(plist))
    return path


def earlier_job_registered(backup, monkeypatch, plan):
    # The installed launcher reports its (earlier) job registered, and launchd
    # shows a job until it's unregistered.
    backup.install_app()
    install_earlier_job(plan)
    (backup.root.parent / "service-state").write_text("1")
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REGISTERED",
                       str(Path(__file__).parent / "fixtures/launchctl/idle.txt"))


def test_a_job_under_the_earlier_label_is_retired(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    earlier_job_registered(backup, monkeypatch, plan)
    changes = backup_changes(plan, config.load())
    assert changes.retire and changes.offer_setup and changes.refused is None
    assert config.OLD_LABEL in changes.runs_from
    assert changes.registration is None                    # the new label isn't registered
    assert any(config.OLD_LABEL in line for line in changes.plist_diff if line.startswith("-"))
    assert any(config.LABEL in line for line in changes.plist_diff if line.startswith("+"))
    assert "new name" in "\n".join(describe_changes(changes))
    assert backup.calls() == []                            # status only


def test_nothing_to_retire_when_the_earlier_job_is_gone(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    backup.install_app()
    install_earlier_job(plan)                              # unregistered, launchd has nothing
    changes = backup_changes(plan, config.load())
    assert not changes.retire and changes.offer_setup


def test_install_app_retires_the_earlier_job_before_the_swap_then_sets_up(backup, monkeypatch):
    from pbm import __main__ as front, service
    plan = natural(monkeypatch, backup)
    earlier_job_registered(backup, monkeypatch, plan)
    config.load().lock.write_bytes(b"")
    events: list[str] = []
    fake_build(monkeypatch, backup, plan, events)
    real_unregister = service.unregister

    def watched(cfg, runner=run):
        events.append("unregister")
        return real_unregister(cfg, runner)
    monkeypatch.setattr(service, "unregister", watched)
    answers(monkeypatch, "y", "y")                         # build: yes; set up: yes
    assert front.install_app() == 0
    assert events == ["unregister", "swap"]
    assert backup.calls() == ["service unregister", "service register"]


def test_install_app_replaces_nothing_if_the_earlier_job_stays(backup, monkeypatch, capsys):
    from pbm import __main__ as front
    plan = natural(monkeypatch, backup)
    earlier_job_registered(backup, monkeypatch, plan)
    monkeypatch.setenv("FAKE_SERVICE_FAIL", "unregister")
    events: list[str] = []
    fake_build(monkeypatch, backup, plan, events)
    answers(monkeypatch, "y")
    assert front.install_app() == 1 and events == []
    assert "Couldn't unregister" in capsys.readouterr().err


def test_a_running_earlier_job_refuses(backup, monkeypatch):
    plan = natural(monkeypatch, backup)
    earlier_job_registered(backup, monkeypatch, plan)
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REGISTERED",
                       str(Path(__file__).parent / "fixtures/launchctl/running.txt"))
    assert "running now" in (backup_changes(plan, config.load()).refused or "")


# --- the app's code signature (docs/backup-system.md, The rebuild problem) -----------

class Done:
    def __init__(self, stderr="", returncode=0):
        self.stderr, self.stdout, self.returncode = stderr, "", returncode


def test_cdhash_is_read_from_codesign(tmp_path):
    from pbm.install_app import cdhash
    seen = []

    def runner(command, *args, **kwargs):
        seen.append(command)
        return Done("Executable=/x\nIdentifier=local.photos-backup\n"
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
    assert "refuses the job's next start" in changed and "Fix Backup Job" in changed
    assert "second consecutive refusal" in changed and "click nothing else" in changed
    assert "Couldn't compare" in signature_text(Signature("a", None))


@needs_tools
def test_a_rebuild_reports_whether_the_signature_changed(tmp_path, monkeypatch):
    apps = tmp_path / "apps"
    first = build_app(plan_install(apps))
    assert first.before is None and first.after and first.changed is None
    same = build_app(plan_install(apps))                    # nothing changed: same cdhash
    assert same.before == first.after and same.changed is False
    script = tmp_path / "changed.sh"
    script.write_text(config.SCRIPT_SOURCE.read_text() + "\n# changed\n")
    monkeypatch.setattr(config, "SCRIPT_SOURCE", script)
    changed = build_app(plan_install(apps))                 # script alone keeps the cdhash
    assert changed.before == first.after and changed.changed is False
    installed = config.default_paths(Path.home(), config.LABEL)["script"]
    assert installed.read_bytes() == script.read_bytes()

    import pbm.install_app as install
    original = install.info_plist
    monkeypatch.setattr(install, "info_plist", lambda: {**original(), "PBMTest": "changed"})
    info_changed = build_app(plan_install(apps))
    assert info_changed.before == first.after and info_changed.changed is True
    source = install.launcher_source
    monkeypatch.setattr(install, "launcher_source", lambda plan: source(plan).replace(
        "only %s", "only the command %s"))
    launcher_changed = build_app(plan_install(apps))
    assert launcher_changed.before == info_changed.after and launcher_changed.changed is True


def test_install_app_says_when_the_signature_changes(backup, monkeypatch, capsys):
    import pbm.install_app as install
    from pbm import __main__ as front
    plan = natural(monkeypatch, backup)
    backup.install_app()
    install_job(plan)
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "idle.txt")
    fake_build(monkeypatch, backup, plan, [])
    monkeypatch.setattr(install, "build_app",
                        lambda *a, **k: install.Signature("old", "new"))
    answers(monkeypatch, "y")
    assert front.install_app() == 0
    out = capsys.readouterr().out
    assert "changes the app's code signature" in out and "Fix Backup Job" in out
    assert backup.calls() == []                            # not registered again
