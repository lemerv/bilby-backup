# The one place the backup system's paths are defined (docs/architecture.md,
# Paths and configuration). Where practical they're read from the real
# configuration: the job's plist (plistlib) and the script's own variable lines
# (DEST=, DB=, LOG_DIR=, STATE_DIR=, SUCCESS_FILE=). Built-in defaults are used
# only when a read fails. A PBM_* environment variable overrides each one, for
# tests and spikes.
#
# The job's plist lives in the app bundle; its script lives in Application
# Support so script edits don't change the bundle's signature. Until this
# Mac is migrated, the old LaunchAgent in ~/Library/LaunchAgents is what
# launchd runs, so its plist is read while it's there. job_plist() is the
# bundle's plist as `pbm install-app` writes it, from the same paths.
#
# Every value records where it came from (Config.sources), for the
# Settings/About tab. Reading only: nothing here writes, and the export
# database is only named, never opened.

from __future__ import annotations

import os
import plistlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

from pbm.core import APP_NAME

# The job's label. A label is never given a new program: macOS's background-item
# record for a job keeps the program it was first made with and refuses any
# other (docs/backup-system.md, The job's label). So the job runs through the
# app under a new label.
LABEL = "local.photos-backup.job"
# The label before that: the old LaunchAgent's (before Phase 6), and the app's
# job's until 2026-11-13. install-app retires a job still registered under it.
OLD_LABEL = "com.local.osxphotos-backup"
INTERVAL = 900   # seconds: the job's StartInterval, as before Phase 6
APP_FOLDER = "Applications"   # under the home folder: where `pbm install-app` puts the app
SCRIPT_NAME = "osxphotos-backup.sh"
# The source install-app copies into Application Support, outside the signed bundle.
SCRIPT_SOURCE = Path(__file__).resolve().parent / "backup_system" / SCRIPT_NAME
LOCKF = "/usr/bin/lockf"
# The launcher's mode that runs the job's lockf command as its child, so the
# job's file access counts as the app's (docs/backup-system.md, Whose
# permissions the job has).
BACKUP_MODE = "--backup"
# The code-signing identity install-app signs with when the keychain has it: a
# fixed identity keeps the app's permissions across rebuilds (ad hoc otherwise).
SIGNING_IDENTITY = "Photos Backup Local Signing"
BASH = "/bin/bash"
LAUNCHCTL = "/bin/launchctl"
OPEN = "/usr/bin/open"
PS = "/bin/ps"
MOUNT = "/sbin/mount"          # read-only: which volume a folder is on, and its kind
DISKUTIL = "/usr/sbin/diskutil"   # read-only: `info -plist`, whether a disk is internal
# The app bundle's own log (pbm install-app), under the home folder. Not the
# backup's logs, which come from the script.
APP_LOG_FOLDER = "Library/Logs/photos-backup"
APP_LOG = "app.log"
STALL_MINUTES = 10   # a running export whose log hasn't grown for this long is "stalled"

# A folder under this is in iCloud Drive (uploaded by iCloud, which the app can't see).
ICLOUD_DRIVE = "/Library/Mobile Documents/com~apple~CloudDocs/"

# Whose Finder icons the sidebar shows (pbm.place_icons), read-only. Finder's
# own iCloud Drive item, because the iCloud Drive folder's icon is a plain folder.
PHOTOS_APP = "/System/Applications/Photos.app"
ICLOUD_DRIVE_ICON = ("/System/Library/CoreServices/Finder.app/Contents/Applications/"
                     "iCloud Drive.app")
STARTUP_DISK = "/"
VOLUMES = "/Volumes/"
# Stand-ins when the real place isn't there now (an unplugged drive, a moved folder).
EXTERNAL_DISK_ICON = ("/System/Library/Extensions/IOStorageFamily.kext/Contents/Resources/"
                      "External.icns")
FOLDER_ICON = ("/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/"
               "GenericFolderIcon.icns")

# Where each value came from, as the Settings tab shows it.
DEFAULT = "built-in default"


# The PBM_* override for each value (PBM_<KEY> unless named here).
ENV_NAMES = {"destination": "PBM_DEST", "export_db": "PBM_DB"}


def env_name(key: str) -> str:
    return ENV_NAMES.get(key, f"PBM_{key.upper()}")


@dataclass(frozen=True)
class Config:
    label: str
    uid: int
    app: Path             # the app bundle, which holds the job's plist
    plist: Path           # the plist launchd runs: the bundle's, or the old LaunchAgent's
    script: Path
    legacy_plist: Path    # the LaunchAgent from before Phase 6 (migrated once, then gone)
    legacy_script: Path
    lock: Path
    logs: Path            # the folder of backup-*.log
    state: Path           # the script's STATE_DIR
    marker: Path          # the success marker
    settings: Path        # the backup options
    run_now: Path         # one-off run-again request consumed by the script
    export_db: Path       # named only; never opened
    destination: Path
    interval: Optional[int]   # StartInterval in seconds; None if the plist couldn't be read
    launchctl: str
    stall_minutes: float
    filename_template: Optional[str] = None
    export_by_date: Optional[bool] = None
    not_hidden: Optional[bool] = None   # None: the script couldn't be read
    reads_settings: bool = False   # the installed script declares SETTINGS_FILE=
    reads_run_again: bool = False  # the installed script consumes manual run-again requests
    # The installed script reads the schedule and destination keys (Phase 7):
    # it declares UNAVAILABLE_FILE=. Without it they'd be ignored.
    reads_schedule: bool = False
    legacy: bool = False   # the old LaunchAgent's plist is there: this Mac isn't migrated yet
    sources: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)   # reads that failed, in words
    script_problem: Optional[str] = None   # actionable installation failure, if unreadable
    reads_backups: bool = False
    # Phase 9: the installed script reads what's-included and metadata keys and
    # writes a report beside each log; it declares REPORT_EXTENSION=.
    reads_selection: bool = False
    # Phase 9c: an off backup still runs once for Run Backup Now; the installed
    # script declares REQUESTS_RUN_WHILE_OFF=yes.
    stop_and_pause: bool = False   # installed script handles TERM and paused_until
    folder_backups: bool = False  # installed script supports kind=folder
    keeps_removed_setting: bool = False
    cleanup_proposals: bool = False
    # Retries after a failed run before scheduled checks wait for the next
    # period, as the installed script declares it (FAILED_RETRIES=); None: an
    # older script that retries at every check.
    failed_retries: Optional[int] = None
    runs_while_off: bool = False
    # osxphotos, for listing album names only (pbm.albums); the backup finds its own.
    osxphotos: Path = Path("/opt/homebrew/bin/osxphotos")
    preferences: Path = Path()   # the app's own choices file (pbm.preferences)
    backup_id: str = "main"
    primary: Optional[Backup] = None   # original paths, retained by scoped views

    @property
    def active(self) -> Path:
        return self.state / "active"

    @property
    def failed_attempts(self) -> Path:
        # Beside the selected backup's success marker, as the script keeps it.
        return self.marker.parent / "failed-attempts"

    @property
    def backups_dir(self) -> Path:
        return self.state / "backups"

    def for_backup(self, backup: Backup) -> Config:
        from dataclasses import replace
        return replace(self, primary=main_backup(self), backup_id=backup.id,
                       settings=backup.settings, marker=backup.marker, run_now=backup.run_now,
                       logs=backup.logs, export_db=backup.export_db)

    @property
    def target(self) -> str:
        # launchctl's service target for what runs the backup now:
        # gui/<uid>/<label>, the old LaunchAgent's label while it's there.
        return f"gui/{self.uid}/{OLD_LABEL if self.legacy else self.label}"

    @property
    def job_target(self) -> str:
        # The app's own job, whatever runs now.
        return f"gui/{self.uid}/{self.label}"

    @property
    def domain(self) -> str:
        return f"gui/{self.uid}"

    @property
    def launcher(self) -> Path:
        # The app's executable, which registers the job (SMAppService acts for
        # the bundle of the process that calls it).
        return self.app / "Contents" / "MacOS" / APP_NAME


def bundle_paths(app: Path, label: str) -> dict[str, Path]:
    # Only the job's plist sits inside the app bundle.
    contents = app / "Contents"
    return {"plist": contents / "Library" / "LaunchAgents" / f"{label}.plist"}


def preferences_path(env: Optional[Mapping[str, str]] = None,
                     home: Optional[Path] = None) -> Path:
    # The app's preferences file without loading the rest (read once at launch).
    env = os.environ if env is None else env
    override = env.get(env_name("preferences"))
    return Path(override).expanduser() if override else \
        default_paths(home or Path.home(), LABEL)["preferences"]


def default_paths(home: Path, label: str) -> dict[str, Path]:
    state = home / ".local/share/osxphotos"
    app = home / APP_FOLDER / f"{APP_NAME}.app"
    return {
        "app": app,
        **bundle_paths(app, label),
        "script": home / "Library/Application Support" / APP_NAME / SCRIPT_NAME,
        # The app's own choices (the accent colour), never the backup's.
        "preferences": home / "Library/Application Support" / APP_NAME / "preferences",
        "legacy_plist": home / "Library/LaunchAgents" / f"{OLD_LABEL}.plist",
        "legacy_script": home / ".local/bin" / SCRIPT_NAME,
        "lock": state / "backup.lock",
        "logs": home / "Library/Logs/osxphotos-backup",
        "state": state,
        "marker": state / "last-successful-backup",
        "settings": state / "backup-settings",
        "run_now": state / "run-now",
        "export_db": state / ".osxphotos_export.db",
        "destination": home / "Library/Mobile Documents/com~apple~CloudDocs/# Pictures"
                              "/iCloud Photos Export",
    }


def job_plist(app: Path, home: Optional[Path] = None, label: str = LABEL) -> dict[str, Any]:
    # The job as the app registers it: the same lockf, lock file, interval and
    # launchd logs as the LaunchAgent before Phase 6, with the script outside
    # the bundle. launchd starts the app's own program (BundleProgram, relative to
    # the bundle), which runs the lockf command as its child, so macOS counts
    # the job's file access as the app's. No RunAtLoad: the first run comes at
    # the next interval.
    paths = default_paths(home or Path.home(), label)
    script = paths["script"]
    return {
        "Label": label,
        "BundleProgram": f"Contents/MacOS/{APP_NAME}",
        "ProgramArguments": [APP_NAME, BACKUP_MODE,
                             LOCKF, "-k", "-t", "0", str(paths["lock"]), BASH, str(script)],
        "StandardErrorPath": str(paths["logs"] / "launchd.stderr.log"),
        "StandardOutPath": str(paths["logs"] / "launchd.stdout.log"),
        "StartInterval": INTERVAL,
    }


# --- the plist ---------------------------------------------------------------------

@dataclass
class PlistFacts:
    label: Optional[str] = None
    interval: Optional[int] = None
    script: Optional[Path] = None
    lock: Optional[Path] = None
    stdout: Optional[Path] = None


def read_plist(path: Path) -> PlistFacts:
    # Raises OSError or plistlib.InvalidFileException (ValueError) if unreadable.
    with path.open("rb") as f:
        data = plistlib.load(f)
    facts = PlistFacts()
    if isinstance(data.get("Label"), str):
        facts.label = data["Label"]
    interval = data.get("StartInterval")
    if isinstance(interval, int) and not isinstance(interval, bool) and interval > 0:
        facts.interval = interval
    if isinstance(data.get("StandardOutPath"), str):
        facts.stdout = Path(data["StandardOutPath"])
    args = data.get("ProgramArguments")
    if isinstance(args, list) and all(isinstance(a, str) for a in args):
        facts.lock, facts.script = lockf_arguments(args)
    return facts


def lockf_arguments(args: list[str]) -> tuple[Optional[Path], Optional[Path]]:
    # (lock file, script) from "lockf [-kns] [-t seconds] file command …";
    # the script is the first argument of the command ending in .sh. Without
    # lockf, only the script. A leading "<launcher> --backup" (the app's job
    # since it runs through the app) is skipped.
    if len(args) > 1 and args[1] == BACKUP_MODE:
        args = args[2:]
    lock: Optional[Path] = None
    rest = args[1:]
    if args and Path(args[0]).name == "lockf":
        i = 0
        while i < len(rest) and rest[i].startswith("-"):
            i += 2 if rest[i] == "-t" else 1
        if i < len(rest):
            lock = Path(rest[i])
            rest = rest[i + 1:]
    script = next((Path(a) for a in rest if a.endswith(".sh")), None)
    return lock, script


# --- the script's variable lines ---------------------------------------------------

ASSIGNMENT = re.compile(r"""^([A-Z_][A-Z0-9_]*)=(?:"([^"]*)"|'([^']*)'|(\S*))\s*$""")
REFERENCE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def script_variables(text: str, home: Path) -> dict[str, str]:
    # NAME="value" lines at the start of a line, with $HOME and earlier
    # variables expanded. A value needing anything more (a command, an unknown
    # variable) is left out, so its default is used instead.
    found: dict[str, str] = {}
    known = {"HOME": str(home)}
    for line in text.splitlines():
        match = ASSIGNMENT.match(line.strip())
        if not match:
            continue
        name = match.group(1)
        double, single, bare = match.group(2), match.group(3), match.group(4)
        if single is not None:
            value: Optional[str] = single
        else:
            raw = double if double is not None else bare
            value = None if ("$(" in raw or "`" in raw) else expand(raw, known)
        if value is not None:
            found[name] = value
            known[name] = value
    return found


def expand(raw: str, known: Mapping[str, str]) -> Optional[str]:
    missing = False

    def swap(m: re.Match) -> str:
        nonlocal missing
        name = m.group(1) or m.group(2)
        if name not in known:
            missing = True
            return ""
        return known[name]
    value = REFERENCE.sub(swap, raw)
    return None if missing or "$" in value else value


# --- putting it together -----------------------------------------------------------

def load(env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> Config:
    # Reads the plist and the script. Never raises for a missing or odd file:
    # the defaults are used and Config.problems says why.
    env = os.environ if env is None else env
    home = home or Path.home()
    sources: dict[str, str] = {}
    problems: list[str] = []

    label = env.get(env_name("label")) or LABEL
    sources["label"] = env_name("label") if env.get(env_name("label")) else DEFAULT
    defaults = default_paths(home, label)
    values: dict[str, Path] = {}

    def choose(key: str, *candidates: tuple[Optional[Path], str]) -> None:
        override = env.get(env_name(key))
        if override:
            values[key], sources[key] = Path(override).expanduser(), env_name(key)
            return
        for value, source in candidates:
            if value is not None:
                values[key], sources[key] = value, source
                return
        values[key], sources[key] = defaults[key], DEFAULT

    choose("app")
    for key, value in bundle_paths(values["app"], label).items():
        defaults[key] = value
    choose("legacy_plist")
    choose("legacy_script")
    # While the old LaunchAgent is there, it's what launchd runs (until migrated).
    legacy = os.path.lexists(values["legacy_plist"])
    choose("plist", (values["legacy_plist"] if legacy else None, "the old LaunchAgent"))
    plist = PlistFacts()
    try:
        plist = read_plist(values["plist"])
    except FileNotFoundError:
        problems.append(f"The backup's job isn't installed: {values['plist']}")
    except (OSError, ValueError) as exc:
        problems.append(f"The backup job's plist couldn't be read: {exc}")
    expected = OLD_LABEL if legacy else label
    if plist.label and plist.label != expected and not env.get(env_name("label")):
        problems.append(f"The plist's Label is {plist.label}, not {expected}")

    choose("script", (plist.script, "the plist's ProgramArguments"))
    variables: dict[str, str] = {}
    script_text = ""
    script_problem = None
    try:
        script_text = values["script"].read_text(encoding="utf-8", errors="replace")
        variables = script_variables(script_text, home)
    except FileNotFoundError:
        script_problem = f"The backup script isn't there: {values['script']}."
    except OSError as exc:
        script_problem = f"The backup script couldn't be read: {exc}."
    if script_problem:
        script_problem += " Run .venv/bin/pbm install-app in the project folder to reinstall it."
        problems.append(script_problem)

    def from_script(name: str) -> tuple[Optional[Path], str]:
        value = variables.get(name)
        return (Path(value) if value else None), f"the script's {name}= line"

    choose("preferences")
    choose("lock", (plist.lock, "the plist's ProgramArguments (lockf)"))
    choose("logs", from_script("LOG_DIR"),
           (plist.stdout.parent if plist.stdout else None, "the plist's StandardOutPath"))
    choose("state", from_script("STATE_DIR"))
    # The file the installed script reads, so a save lands where the backup looks.
    choose("settings", from_script("SETTINGS_FILE"),
           (values["state"] / defaults["settings"].name, "the state folder"))
    choose("run_now", (values["state"] / defaults["run_now"].name, "the state folder"))
    choose("marker", from_script("SUCCESS_FILE"))
    choose("export_db", from_script("DB"))
    choose("destination", from_script("DEST"))
    if env.get(env_name("state")) and not env.get(env_name("marker")):
        # Pointing the state folder elsewhere (tests) moves the marker with it.
        values["marker"], sources["marker"] = values["state"] / defaults["marker"].name, \
            env_name("state")
    if env.get(env_name("state")) and not env.get(env_name("settings")):
        values["settings"], sources["settings"] = \
            values["state"] / defaults["settings"].name, env_name("state")
    if env.get(env_name("state")) and not env.get(env_name("export_db")):
        values["export_db"], sources["export_db"] = \
            values["state"] / defaults["export_db"].name, env_name("state")

    interval = plist.interval
    sources["interval"] = "the plist's StartInterval" if interval else "unknown"
    try:
        stall = float(env.get(env_name("stall_minutes")) or STALL_MINUTES)
        sources["stall_minutes"] = (env_name("stall_minutes")
                                    if env.get(env_name("stall_minutes")) else DEFAULT)
    except ValueError:
        stall = STALL_MINUTES
        sources["stall_minutes"] = DEFAULT
    launchctl = env.get(env_name("launchctl")) or LAUNCHCTL
    sources["launchctl"] = env_name("launchctl") if env.get(env_name("launchctl")) else DEFAULT
    uid = int(env.get(env_name("uid")) or os.getuid())
    options_text = "\n".join(line for line in script_text.splitlines()
                             if not line.lstrip().startswith("#"))
    filename = re.search(r'--filename\s+"([^"\n]*)"', options_text)
    sources["filename_template"] = "the script's --filename option" if filename else "unknown"
    by_date = True if re.search(r"^\s*--export-by-date\s*(?:\\)?$", options_text,
                                re.MULTILINE) else None
    sources["export_by_date"] = "the script's --export-by-date option" if by_date else "unknown"
    not_hidden = (bool(re.search(r"^\s*--not-hidden\s*(?:\\)?$", options_text, re.MULTILINE))
                  if script_text else None)
    sources["not_hidden"] = "the script's options" if script_text else "unknown"

    return Config(label=label, uid=uid, app=values["app"], plist=values["plist"],
                  script=values["script"], legacy_plist=values["legacy_plist"],
                  legacy_script=values["legacy_script"], legacy=legacy,
                  lock=values["lock"], logs=values["logs"], state=values["state"],
                  marker=values["marker"], settings=values["settings"], run_now=values["run_now"],
                  export_db=values["export_db"], filename_template=filename.group(1)
                  if filename else None, export_by_date=by_date, not_hidden=not_hidden,
                  reads_settings=bool(variables.get("SETTINGS_FILE")),
                  reads_schedule=bool(variables.get("UNAVAILABLE_FILE")),
                  reads_backups=bool(variables.get("BACKUPS_DIR")),
                  reads_selection=bool(variables.get("REPORT_EXTENSION")),
                  runs_while_off=variables.get(RUN_WHILE_OFF) == "yes",
                  stop_and_pause=variables.get("STOP_AND_PAUSE") == "yes",
                  folder_backups=variables.get("FOLDER_BACKUPS") == "yes",
                  keeps_removed_setting=variables.get("KEEP_REMOVED_SETTING") == "yes",
                  cleanup_proposals=variables.get("CLEANUP_PROPOSALS") == "yes",
                  failed_retries=int(variables["FAILED_RETRIES"])
                  if re.fullmatch(r"[0-9]{1,3}", variables.get("FAILED_RETRIES", ""))
                  else None,
                  osxphotos=Path(env.get(env_name("osxphotos")) or Config.osxphotos),
                  preferences=values["preferences"],
                  reads_run_again=supports_run_again(script_text),
                  destination=values["destination"], interval=interval, launchctl=launchctl,
                  stall_minutes=stall, sources=sources, problems=problems,
                  script_problem=script_problem)


@dataclass(frozen=True)
class Backup:
    id: str
    settings: Path
    marker: Path
    unavailable: Path
    run_now: Path
    export_db: Path
    logs: Path


def valid_id(value: str) -> bool:
    return re.fullmatch(r"[a-z0-9]+", value) is not None


def main_backup(cfg: Config) -> Backup:
    return cfg.primary or Backup("main", cfg.settings, cfg.marker,
                                 cfg.state / "destination-unavailable", cfg.run_now,
                                 cfg.export_db, cfg.logs)


def backup_paths(cfg: Config, identifier: str) -> Backup:
    if not valid_id(identifier):
        raise ValueError("A backup id must contain only lower-case letters and digits.")
    if identifier == "main":
        return main_backup(cfg)
    folder = cfg.backups_dir / identifier
    return Backup(identifier, folder / "backup-settings", folder / "last-successful-backup",
                  folder / "destination-unavailable", folder / "run-now",
                  folder / ".osxphotos_export.db", main_backup(cfg).logs / identifier)


def backups(cfg: Config, include_removed: bool = False) -> list[Backup]:
    from pbm import settings
    found = [main_backup(cfg)]
    if not cfg.reads_backups:
        return found
    if cfg.backups_dir.is_symlink():
        return found
    try:
        entries = sorted(cfg.backups_dir.iterdir())
    except OSError:
        return found
    for entry in entries:
        if entry.name == "main" or not valid_id(entry.name) or entry.is_symlink():
            continue
        backup = backup_paths(cfg, entry.name)
        if not entry.is_dir() or not backup.settings.is_file() or backup.settings.is_symlink():
            continue
        document = settings.read(backup)
        if document.deleted:
            continue   # its records are gone; nothing is checked against it
        if include_removed or (document.error is None and not document.options.removed):
            found.append(backup)
    return found


def supports_run_again(text: str) -> bool:
    # Evidence from the installed script, as for --not-hidden: comments alone
    # aren't support. Keep the request's filename in this paths module only.
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    return 'RUN_NOW_FILE="$STATE_DIR/run-now"' in code and "kind=run-again)" in code


RUN_WHILE_OFF = "REQUESTS_RUN_WHILE_OFF"


def read_run_while_off(path: Path) -> bool:
    # The installed script runs an off backup for its request (Phase 9c), read
    # now: preflight's final re-check sees an install or downgrade since.
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return script_variables(text, Path.home()).get(RUN_WHILE_OFF) == "yes"


def read_run_again(path: Path) -> bool:
    # preflight calls this on Background, including its final re-check, so an
    # install or downgrade while the question is open is reflected.
    try:
        return supports_run_again(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return False


def read_stop_pause(path: Path) -> bool:
    # Actions check the currently installed script again before a signal/save.
    return script_declares(path, 'STOP_AND_PAUSE')


def script_declares(path: Path, key: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return script_variables(text, Path.home()).get(key) == "yes"


def read_folder_backups(path: Path) -> bool:
    return script_declares(path, 'FOLDER_BACKUPS')
