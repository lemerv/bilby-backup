import plistlib
from pathlib import Path

from pbm import config

SCRIPT = '''#!/bin/bash
set -o pipefail
DEST="$HOME/Library/Mobile Documents/com~apple~CloudDocs/# Pictures/iCloud Photos Export"
DB="$HOME/.local/share/osxphotos/.osxphotos_export.db"
STATE_DIR="$HOME/.local/share/osxphotos"
LOG_DIR="$HOME/Library/Logs/osxphotos-backup"
SUCCESS_FILE="$STATE_DIR/last-successful-backup"
LOG="$LOG_DIR/backup-$(date +%Y-%m-%d_%H-%M-%S).log"
'''


def write_plist(path: Path, home: Path, **extra) -> None:
    data = {"Label": config.LABEL,
            "ProgramArguments": ["/usr/bin/lockf", "-k", "-t", "0",
                                 str(home / ".local/share/osxphotos/backup.lock"),
                                 "/bin/bash", str(home / "scripts/backup.sh")],
            "StandardOutPath": str(home / "logs-from-plist/launchd.stdout.log"),
            "StartInterval": 900, **extra}
    path.write_bytes(plistlib.dumps(data))


def setup(tmp_path: Path, script: str = SCRIPT) -> tuple[Path, dict[str, str]]:
    home = tmp_path / "home"
    (home / "scripts").mkdir(parents=True)
    plist = tmp_path / "agent.plist"
    write_plist(plist, home)
    (home / "scripts/backup.sh").write_text(script)
    return home, {"PBM_PLIST": str(plist)}


def test_keep_removed_requires_an_installed_capability(tmp_path):
    home, env = setup(tmp_path, SCRIPT + 'FOLDER_BACKUPS=yes\n# KEEP_REMOVED_SETTING=yes\n')
    cfg = config.load(env, home)
    assert cfg.folder_backups and not cfg.keeps_removed_setting
    cfg.script.write_text(SCRIPT + 'FOLDER_BACKUPS=yes\nKEEP_REMOVED_SETTING=no\n')
    assert not config.load(env, home).keeps_removed_setting
    cfg.script.write_text(SCRIPT + 'FOLDER_BACKUPS=yes\nKEEP_REMOVED_SETTING=yes\n')
    assert config.load(env, home).keeps_removed_setting


def test_cleanup_proposals_requires_an_installed_capability(tmp_path):
    home, env = setup(tmp_path, SCRIPT + '# CLEANUP_PROPOSALS=yes\n')
    cfg = config.load(env, home)
    assert not cfg.cleanup_proposals
    cfg.script.write_text(SCRIPT + 'CLEANUP_PROPOSALS=no\n')
    assert not config.load(env, home).cleanup_proposals
    cfg.script.write_text(SCRIPT + 'CLEANUP_PROPOSALS=yes\n')
    assert config.load(env, home).cleanup_proposals


def test_reads_the_plist_and_the_script(tmp_path):
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    assert cfg.script == home / "scripts/backup.sh"
    assert cfg.sources["script"] == "the plist's ProgramArguments"
    assert cfg.lock == home / ".local/share/osxphotos/backup.lock"
    assert cfg.interval == 900 and cfg.sources["interval"] == "the plist's StartInterval"
    assert cfg.destination == home / ("Library/Mobile Documents/com~apple~CloudDocs/"
                                      "# Pictures/iCloud Photos Export")
    assert cfg.sources["destination"] == "the script's DEST= line"
    assert cfg.export_db == home / ".local/share/osxphotos/.osxphotos_export.db"
    assert cfg.logs == home / "Library/Logs/osxphotos-backup"
    assert cfg.marker == home / ".local/share/osxphotos/last-successful-backup"
    assert cfg.sources["marker"] == "the script's SUCCESS_FILE= line"
    assert cfg.target.endswith("/local.photos-backup.job")
    assert cfg.problems == []
    assert not cfg.reads_settings     # the old-style script has no settings reader


def test_a_command_substitution_is_not_expanded(tmp_path):
    assert "LOG" not in config.script_variables(SCRIPT, tmp_path)


def test_logs_fall_back_to_the_plists_stdout_folder(tmp_path):
    home, env = setup(tmp_path, script="DEST=/x\n")
    cfg = config.load(env, home)
    assert cfg.logs == home / "logs-from-plist"
    assert cfg.sources["logs"] == "the plist's StandardOutPath"
    assert cfg.sources["state"] == config.DEFAULT


def test_missing_files_give_defaults_and_say_so(tmp_path):
    home = tmp_path / "home"
    cfg = config.load({"PBM_PLIST": str(tmp_path / "none.plist")}, home)
    assert cfg.interval is None and cfg.sources["interval"] == "unknown"
    assert cfg.destination == config.default_paths(home, config.LABEL)["destination"]
    assert len(cfg.problems) == 2
    assert not cfg.reads_settings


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


def test_lockf_arguments():
    lock, script = config.lockf_arguments(["/usr/bin/lockf", "-k", "-t", "0", "/l.lock",
                                           "/bin/bash", "/s.sh"])
    assert (lock, script) == (Path("/l.lock"), Path("/s.sh"))
    assert config.lockf_arguments(["/bin/bash", "/s.sh"]) == (None, Path("/s.sh"))
    through_app = ["Photos Backup", "--backup", "/usr/bin/lockf", "-k", "-t", "0", "/l.lock",
                   "/bin/bash", "/s.sh"]
    assert config.lockf_arguments(through_app) == (Path("/l.lock"), Path("/s.sh"))


def test_locked_export_options_are_read_from_repo_script(tmp_path):
    script = Path(__file__).resolve().parent.parent / "src/pbm/backup_system/osxphotos-backup.sh"
    cfg = config.load({"PBM_SCRIPT": str(script), "PBM_PLIST": str(tmp_path / "missing")}, tmp_path)
    assert cfg.filename_template == "{created.strftime,%Y-%m-%d_%H-%M-%S}_{original_name}"
    assert cfg.export_by_date is True
    assert cfg.not_hidden is True
    assert cfg.reads_settings and cfg.reads_schedule and cfg.reads_selection
    # The repo script's own DEST= stays the default; a destination setting is
    # applied on top (settings.destination).
    assert cfg.destination == tmp_path / ("Library/Mobile Documents/com~apple~CloudDocs/"
                                          "# Pictures/iCloud Photos Export")
    assert cfg.sources["filename_template"] == "the script's --filename option"


def test_schedule_and_destination_apply_only_with_a_script_that_reads_them(tmp_path):
    from dataclasses import replace

    from pbm import settings
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    assert not cfg.reads_schedule
    chosen = settings.Options(frequency="weekly", start_hour=3, destination="/Volumes/X")
    assert settings.effective(cfg, chosen) == settings.Options()
    assert settings.destination(cfg, chosen) == str(cfg.destination)
    new = replace(cfg, reads_schedule=True)
    assert settings.effective(new, chosen) == chosen
    assert settings.destination(new, chosen) == "/Volumes/X"
    assert settings.destination(new, settings.Options()) == str(cfg.destination)


def test_settings_path_is_the_one_the_script_declares(tmp_path):
    home, env = setup(tmp_path, script=SCRIPT +
                      'SETTINGS_FILE="$STATE_DIR/elsewhere-settings"\n')
    cfg = config.load(env, home)
    assert cfg.reads_settings
    assert cfg.settings == home / ".local/share/osxphotos/elsewhere-settings"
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
    assert not cfg.reads_settings
    assert cfg.settings == home / ".local/share/osxphotos/backup-settings"
    assert cfg.sources["settings"] == "the state folder"


def test_commented_settings_declaration_is_not_support(tmp_path):
    home, env = setup(tmp_path, script=SCRIPT + '\n# SETTINGS_FILE="backup-settings"\n')
    assert not config.load(env, home).reads_settings


def test_the_shipped_script_shape():
    # The script the app installs declares every path config reads.
    found = config.script_variables(config.SCRIPT_SOURCE.read_text(), Path.home())
    assert {"DEST", "DB", "LOG_DIR", "STATE_DIR", "SUCCESS_FILE"} <= set(found)


def test_the_bundle_holds_the_job_and_application_support_holds_the_script(tmp_path):
    home = tmp_path / "home"
    cfg = config.load({}, home)
    app = home / "Applications" / "Photos Backup.app"
    assert cfg.app == app and cfg.launcher == app / "Contents/MacOS/Photos Backup"
    assert cfg.plist == app / "Contents/Library/LaunchAgents/local.photos-backup.job.plist"
    assert cfg.script == home / "Library/Application Support/Photos Backup/osxphotos-backup.sh"
    assert cfg.sources["plist"] == config.DEFAULT and not cfg.legacy
    assert cfg.legacy_plist == home / "Library/LaunchAgents/com.local.osxphotos-backup.plist"
    assert cfg.legacy_script == home / ".local/bin/osxphotos-backup.sh"


def test_the_old_launchagent_is_read_while_it_is_there(tmp_path):
    home = tmp_path / "home"
    old = home / "Library/LaunchAgents/com.local.osxphotos-backup.plist"
    old.parent.mkdir(parents=True)
    write_plist(old, home, Label="com.local.osxphotos-backup")
    cfg = config.load({}, home)
    assert cfg.legacy and cfg.plist == old and cfg.sources["plist"] == "the old LaunchAgent"
    assert not any("Label" in problem for problem in cfg.problems)
    # launchd runs the old agent under its own label; the app's job keeps the new one.
    assert cfg.target.endswith("/com.local.osxphotos-backup")
    assert cfg.job_target.endswith("/local.photos-backup.job")
    assert cfg.script == home / "scripts/backup.sh"   # from its ProgramArguments


def test_pre_move_bundle_script_is_still_read_from_program_arguments(tmp_path):
    home = tmp_path / "home"
    paths = config.default_paths(home, config.LABEL)
    old_script = paths["app"] / "Contents/Resources" / config.SCRIPT_NAME
    old_script.parent.mkdir(parents=True)
    old_script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    job = config.job_plist(paths["app"], home)
    job["ProgramArguments"][-1] = str(old_script)
    paths["plist"].parent.mkdir(parents=True)
    paths["plist"].write_bytes(plistlib.dumps(job))
    cfg = config.load({}, home)
    assert cfg.script == old_script and cfg.reads_run_again and not cfg.problems
    assert config.read_run_again(cfg.script)


def test_unreadable_script_gives_an_install_command(tmp_path, monkeypatch):
    home, env = setup(tmp_path)
    original = Path.read_text

    def denied(path, *args, **kwargs):
        if path.name == "backup.sh":
            raise PermissionError("access denied")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", denied)
    cfg = config.load(env, home)
    assert cfg.script_problem and "couldn't be read" in cfg.script_problem
    assert ".venv/bin/pbm install-app" in cfg.script_problem
    assert cfg.script_problem in cfg.problems


def test_the_job_plist_names_the_script_in_application_support(tmp_path):
    home = tmp_path / "home"
    app = home / "Applications" / "Photos Backup.app"
    job = config.job_plist(app, home)
    assert job["Label"] == config.LABEL and job["StartInterval"] == 900
    assert "RunAtLoad" not in job
    lock, script = config.lockf_arguments(job["ProgramArguments"])
    assert lock == home / ".local/share/osxphotos/backup.lock"
    assert script == home / "Library/Application Support/Photos Backup/osxphotos-backup.sh"
    # launchd starts the app's own program, which runs the lockf command.
    assert job["BundleProgram"] == "Contents/MacOS/Photos Backup"
    assert job["ProgramArguments"][:6] == ["Photos Backup", "--backup",
                                           "/usr/bin/lockf", "-k", "-t", "0"]
    assert job["StandardOutPath"] == str(home / "Library/Logs/osxphotos-backup/launchd.stdout.log")
    # Read back through config, it gives the same paths the app watches.
    plist = app / "Contents/Library/LaunchAgents/local.photos-backup.job.plist"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(plistlib.dumps(job))
    script.parent.mkdir(parents=True)
    script.write_text(config.SCRIPT_SOURCE.read_text())
    cfg = config.load({}, home)
    assert cfg.script == script and cfg.lock == lock and cfg.interval == 900
    assert cfg.logs == home / "Library/Logs/osxphotos-backup" and cfg.problems == []



def test_run_again_support_and_state_path(tmp_path):
    home, env = setup(tmp_path)
    cfg = config.load(env, home)
    assert not cfg.reads_run_again and not config.read_run_again(cfg.script)
    assert cfg.run_now == cfg.state / "run-now"
    cfg.script.write_text(config.SCRIPT_SOURCE.read_text())
    cfg = config.load(env, home)
    assert cfg.reads_run_again and config.read_run_again(cfg.script)
    moved = config.load({**env, "PBM_STATE": str(tmp_path / "state")}, home)
    assert moved.run_now == tmp_path / "state/run-now"
    assert not config.supports_run_again('# RUN_NOW_FILE="$STATE_DIR/run-now"\n# kind=run-again)')
    cfg.script.unlink()
    assert not config.read_run_again(cfg.script)


def test_phase_9_keys_are_written_only_for_a_script_that_reads_them(tmp_path):
    from dataclasses import replace

    from pbm import settings
    home, env = setup(tmp_path)
    cfg = replace(config.load(env, home), reads_settings=True, reads_schedule=True,
                  reads_backups=True)
    chosen = settings.Options(live_videos=False, albums=("Family",))
    assert not cfg.reads_selection
    older = settings.render(b"", chosen, settings.written_keys(cfg))
    assert b"live_videos" not in older and b"album=" not in older
    newer = settings.render(b"album=Old\nlive_videos=yes\n", chosen,
                            settings.written_keys(replace(cfg, reads_selection=True)))
    assert newer == b"live_videos=no\n" + newer.split(b"live_videos=no\n", 1)[1]
    assert newer.endswith(b"album=Family\n") and b"album=Old" not in newer
    assert settings.parse(newer).options.albums == ("Family",)
