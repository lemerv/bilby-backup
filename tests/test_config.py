import plistlib
from pathlib import Path

from pbm import config

SCRIPT = '''#!/bin/bash
set -o pipefail
DEST="$HOME/Library/Mobile Documents/com~apple~CloudDocs/# Pictures/iCloud Photos Export"
DB="$HOME/Library/Application Support/Bilby Backup/export.db"
STATE_DIR="$HOME/Library/Application Support/Bilby Backup"
LOG_DIR="$HOME/Library/Logs/Bilby Backup"
SUCCESS_FILE="$STATE_DIR/last-successful-backup"
LOG="$LOG_DIR/backup-$(date +%Y-%m-%d_%H-%M-%S).log"
'''


def write_plist(path: Path, home: Path, **extra) -> None:
    path.write_bytes(plistlib.dumps({**config.job_plist(), **extra}))


def setup(tmp_path: Path, script: str = SCRIPT) -> tuple[Path, dict[str, str]]:
    home = tmp_path / "home"
    tmp_path.mkdir(parents=True, exist_ok=True)
    plist = tmp_path / "agent.plist"
    write_plist(plist, home)
    installed = Path(config.job_command(home)[-1])
    installed.parent.mkdir(parents=True)
    installed.write_text(script)
    return home, {"PBM_PLIST": str(plist)}


def test_reads_the_plist_and_the_script(tmp_path):
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    assert cfg.script == Path(config.job_command(home)[-1])
    assert cfg.sources["script"] == "the launcher's fixed command"
    assert cfg.lock == home / "Library/Application Support/Bilby Backup/backup.lock"
    assert cfg.interval == 300 and cfg.sources["interval"] == "the plist's StartInterval"
    # No built-in export folder (Phase 14): the user chooses one.
    assert cfg.destination is None and cfg.sources["destination"] == "none: chosen in Settings"
    assert cfg.export_db == home / "Library/Application Support/Bilby Backup/export.db"
    assert cfg.logs == home / "Library/Logs/Bilby Backup"
    assert cfg.marker == home / "Library/Application Support/Bilby Backup/last-successful-backup"
    assert cfg.sources["marker"] == "the script's SUCCESS_FILE= line"
    assert cfg.target.endswith("/io.github.lemerv.bilby-backup.job")
    assert cfg.problems == []


def test_a_command_substitution_is_not_expanded(tmp_path):
    assert "LOG" not in config.script_variables(SCRIPT, tmp_path)


def test_logs_fall_back_to_the_launchers_log_folder(tmp_path):
    home, env = setup(tmp_path, script="DEST=/x\n")
    cfg = config.load(env, home)
    assert cfg.logs == home / "Library/Logs/Bilby Backup"
    assert cfg.sources["logs"] == "the launcher's own log files"
    assert cfg.sources["state"] == config.DEFAULT


def test_missing_files_give_defaults_and_say_so(tmp_path):
    home = tmp_path / "home"
    cfg = config.load({"PBM_PLIST": str(tmp_path / "none.plist")}, home)
    assert cfg.interval is None and cfg.sources["interval"] == "unknown"
    assert cfg.destination is None
    assert len(cfg.problems) == 2


def test_a_broken_plist_is_a_problem_not_an_error(tmp_path):
    bad = tmp_path / "bad.plist"
    bad.write_text("not a plist")
    cfg = config.load({"PBM_PLIST": str(bad)}, tmp_path)
    assert any("couldn't be read" in p for p in cfg.problems)


def test_overrides_win(tmp_path):
    home, env = setup(tmp_path)
    env.update(PBM_DEST="/elsewhere", PBM_STATE=str(tmp_path / "state"), PBM_STALL_MINUTES="3",
               PBM_LAUNCHCTL="/fake")
    cfg = config.load(env, home)
    assert cfg.destination == Path("/elsewhere") and cfg.sources["destination"] == "PBM_DEST"
    assert cfg.marker == tmp_path / "state/last-successful-backup"
    assert cfg.stall_minutes == 3 and cfg.launchctl == "/fake"


def test_locked_export_options_are_read_from_repo_script(tmp_path):
    script = Path(__file__).resolve().parent.parent / "src/pbm/backup_system/bilby-backup.sh"
    cfg = config.load({"PBM_SCRIPT": str(script), "PBM_PLIST": str(tmp_path / "missing")}, tmp_path)
    assert cfg.filename_template == "{created.strftime,%Y-%m-%d_%H-%M-%S}_{original_name}"
    assert cfg.export_by_date is True
    assert cfg.not_hidden is True
    assert cfg.destination is None   # no built-in folder (Phase 14)
    assert cfg.sources["filename_template"] == "the script's --filename option"


def test_the_schedule_and_destination_apply(tmp_path):
    from pbm import settings
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    chosen = settings.Options(frequency="weekly", start_hour=3, destination="/Volumes/X")
    assert settings.effective(cfg, chosen) == chosen
    assert settings.destination(cfg, chosen) == "/Volumes/X"
    assert settings.destination(cfg, settings.Options()) is None   # none chosen: no run


def test_settings_path_is_the_one_the_script_declares(tmp_path):
    home, env = setup(tmp_path, script=SCRIPT +
                      'SETTINGS_FILE="$STATE_DIR/elsewhere-settings"\n')
    cfg = config.load(env, home)
    assert cfg.settings == home / "Library/Application Support/Bilby Backup/elsewhere-settings"
    assert cfg.sources["settings"] == "the script's SETTINGS_FILE= line"
    cfg = config.load({**env, "PBM_STATE": str(tmp_path / "state")}, home)
    assert cfg.settings == tmp_path / "state/backup-settings"
    assert cfg.sources["settings"] == "PBM_STATE"


def test_hidden_photos_included_unless_the_script_passes_not_hidden(tmp_path):
    home, env = setup(tmp_path / "a", script=SCRIPT + "#    --not-hidden \\\n")
    assert config.load(env, home).not_hidden is False
    home, env = setup(tmp_path / "b", script=SCRIPT + "    --not-hidden \\\n")
    assert config.load(env, home).not_hidden is True
    cfg = config.load({**env, "PBM_SCRIPT": str(tmp_path / "missing.sh")}, home)
    assert cfg.not_hidden is None and cfg.sources["not_hidden"] == "unknown"


def test_without_a_declaration_settings_sit_in_the_state_folder(tmp_path):
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    assert cfg.settings == home / "Library/Application Support/Bilby Backup/backup-settings"
    assert cfg.sources["settings"] == "the state folder"


def test_a_commented_settings_declaration_is_ignored(tmp_path):
    home, env = setup(tmp_path, script=SCRIPT + '\n# SETTINGS_FILE="elsewhere"\n')
    assert config.load(env, home).sources["settings"] == "the state folder"


def test_the_shipped_script_shape():
    # The script the app installs declares every path config reads.
    found = config.script_variables(config.SCRIPT_SOURCE.read_text(), Path.home())
    assert {"DEST", "DB", "LOG_DIR", "STATE_DIR", "SUCCESS_FILE"} <= set(found)


def test_the_bundle_holds_the_job_and_application_support_holds_the_script(tmp_path):
    home = tmp_path / "home"
    cfg = config.load({}, home)
    app = Path("/Applications/Bilby Backup.app")
    assert cfg.app == app and cfg.launcher == app / "Contents/MacOS/Bilby Backup"
    assert cfg.plist == app / f"Contents/Library/LaunchAgents/{config.LABEL}.plist"
    assert cfg.script == home / "Library/Application Support/Bilby Backup/bilby-backup.sh"
    assert cfg.sources["plist"] == config.DEFAULT
    assert cfg.target.endswith("/io.github.lemerv.bilby-backup.job")


def test_unreadable_script_gives_an_install_command(tmp_path, monkeypatch):
    home, env = setup(tmp_path)
    original = Path.read_text

    def denied(path, *args, **kwargs):
        if path.name == config.SCRIPT_NAME:
            raise PermissionError("access denied")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", denied)
    cfg = config.load(env, home)
    assert cfg.script_problem and "couldn't be read" in cfg.script_problem
    assert "open it again" in cfg.script_problem
    assert cfg.script_problem in cfg.problems


def test_the_job_plist_names_no_paths_and_the_launcher_runs_the_same_command(tmp_path):
    home = tmp_path / "home"
    app = home / "Applications" / "Bilby Backup.app"
    job = config.job_plist()
    # The same for everyone (Phase 14): launchd starts the app's own program
    # with --backup alone, and the launcher builds the command.
    assert job == {"Label": config.LABEL, "BundleProgram": "Contents/MacOS/Bilby Backup",
                   "ProgramArguments": ["Bilby Backup", "--backup"], "StartInterval": 300}
    command = config.job_command(home)
    assert command == ["/usr/bin/lockf", "-k", "-t", "0",
                       str(home / "Library/Application Support/Bilby Backup/backup.lock"),
                       "/bin/bash",
                       str(home / "Library/Application Support/Bilby Backup/bilby-backup.sh")]
    assert config.job_logs(home) == (home / "Library/Logs/Bilby Backup/launchd.stdout.log",
                                     home / "Library/Logs/Bilby Backup/launchd.stderr.log")
    assert config.launcher_paths() == {
        "lock": "Library/Application Support/Bilby Backup/backup.lock",
        "script": "Library/Application Support/Bilby Backup/bilby-backup.sh",
        "stdout": "Library/Logs/Bilby Backup/launchd.stdout.log",
        "stderr": "Library/Logs/Bilby Backup/launchd.stderr.log",
        "last_check": "Library/Application Support/Bilby Backup/last-check"}
    # Read back through config, it gives the same paths the app watches.
    plist = app / "Contents/Library/LaunchAgents/io.github.lemerv.bilby-backup.job.plist"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(plistlib.dumps(job))
    script = Path(command[-1])
    script.parent.mkdir(parents=True)
    script.write_text(config.SCRIPT_SOURCE.read_text())
    cfg = config.load({"PBM_APP": str(app)}, home)
    assert cfg.script == script and cfg.lock == Path(command[4]) and cfg.interval == 300
    assert cfg.logs == home / "Library/Logs/Bilby Backup" and cfg.problems == []
    assert cfg.sources["script"] == cfg.sources["lock"] == "the launcher's fixed command"


def test_the_app_finds_its_own_bundle_and_its_osxphotos(tmp_path, monkeypatch):
    app = tmp_path / "Somewhere" / "Bilby Backup.app"
    assert config.own_bundle(str(app / "Contents/MacOS/Bilby Backup")) == app
    assert config.own_bundle("/opt/homebrew/bin/python3") is None
    assert config.own_bundle(str(tmp_path / "Contents/MacOS/x")) is None   # not an .app
    home = tmp_path / "home"
    assert config.load({}, home).osxphotos == Path("/opt/homebrew/bin/osxphotos")
    monkeypatch.setattr(config.sys, "executable", str(app / "Contents/MacOS/Bilby Backup"))
    cfg = config.load({}, home)
    assert cfg.app == app and cfg.sources["app"] == "this app"
    assert cfg.osxphotos == app / "Contents/Resources/bin/osxphotos"



def test_the_run_now_request_sits_in_the_state_folder(tmp_path):
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    assert cfg.run_now == cfg.state / "run-now"
    moved = config.load({**env, "PBM_STATE": str(tmp_path / "state")}, home)
    assert moved.run_now == tmp_path / "state/run-now"


def test_phase_9_keys_are_written(tmp_path):
    from pbm import settings
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    chosen = settings.Options(live_videos=False, albums=("Family",))
    written = settings.render(b"album=Old\nlive_videos=yes\n", chosen,
                              settings.written_keys(cfg))
    assert written == b"live_videos=no\n" + written.split(b"live_videos=no\n", 1)[1]
    assert written.endswith(b"album=Family\n") and b"album=Old" not in written
    assert settings.parse(written).options.albums == ("Family",)
