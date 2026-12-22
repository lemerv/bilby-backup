# The one place the backup system's paths are defined (docs/architecture.md,
# Paths and configuration). Where practical they're read from the real
# configuration: the job's plist (plistlib) and the script's own variable lines
# (DB=, LOG_DIR=, STATE_DIR=, SUCCESS_FILE=). Built-in defaults are used
# only when a read fails. A PBM_* environment variable overrides each one, for
# tests and spikes.
#
# The job's plist lives in the app bundle; its script lives in Application
# Support so script edits don't change the bundle's signature. job_plist() is the
# bundle's plist as `pbm install-app` writes it: since Phase 14 it names no
# paths, and the launcher builds the command from job_command.
#
# Every value records where it came from (Config.sources), for the
# Settings/About tab. Reading only: nothing here writes, and the export
# database is only named, never opened.

from __future__ import annotations

import os
import plistlib
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

from pbm.core import APP_NAME

# The job's label. A label is never given a new program: macOS's background-item
# record for a job keeps the program it was first made with and refuses any
# other (docs/backup-system.md, The job's label). So the job runs through the
# app under its own label.
LABEL = "io.github.lemerv.bilby-backup.job"
INTERVAL = 300   # seconds: the job's StartInterval (every 5 minutes: user, 2026-12-22)
INTERVAL_MINUTES = INTERVAL // 60
# In the state folder: touched by the launcher each time the job starts it, so
# the window can say when the schedule last checked (user, 2026-12-22).
LAST_CHECK = "last-check"
# Where the app lives: the DMG installs it here, and so does `pbm install-app`.
# The job names a fixed bundle, so the app runs only from here (setup.misplaced).
APPLICATIONS = Path("/Applications")
SCRIPT_NAME = "bilby-backup.sh"
# The source install-app copies into Application Support, outside the signed bundle.
SCRIPT_SOURCE = Path(__file__).resolve().parent / "backup_system" / SCRIPT_NAME
LOCKF = "/usr/bin/lockf"
# The launcher's mode that runs the job's lockf command as its child, so the
# job's file access counts as the app's (docs/backup-system.md, Whose
# permissions the job has).
BACKUP_MODE = "--backup"
# The code-signing identity install-app signs with when the keychain has it: a
# fixed identity keeps the app's permissions across rebuilds (ad hoc otherwise).
SIGNING_IDENTITY = "Bilby Backup Local Signing"
BASH = "/bin/bash"
LAUNCHCTL = "/bin/launchctl"
OPEN = "/usr/bin/open"
PS = "/bin/ps"
MOUNT = "/sbin/mount"          # read-only: which volume a folder is on, and its kind
DISKUTIL = "/usr/sbin/diskutil"   # read-only: `info -plist`, whether a disk is internal
# The app bundle's own log (pbm install-app), under the home folder. Not the
# backup's logs, which come from the script.
APP_LOG_FOLDER = f"Library/Logs/{APP_NAME}"
APP_LOG = "app.log"
STALL_MINUTES = 10   # a running export whose log hasn't grown for this long is "stalled"
# Inside the app bundle (Phase 14), the bundled tools: the osxphotos wrapper
# and rsync, which the launcher puts first on the job's PATH.
BUNDLE_BIN = "Contents/Resources/bin"
HOMEBREW_OSXPHOTOS = Path("/opt/homebrew/bin/osxphotos")
# Building the app (pbm.build_app), only from a checkout of the repo: the
# pins, the hashed requirements, the built app (git-ignored) and the cache of
# verified downloads, outside the repo so a fresh checkout reuses it.
REPO = Path(__file__).resolve().parents[2]
VERSIONS = REPO / "packaging" / "versions.toml"
LICENCES = REPO / "packaging" / "licences"
APP_REQUIREMENTS = REPO / "requirements-app.txt"
APP_LICENCE = REPO / "LICENSE"
DIST = REPO / "dist"
PACKAGE = Path(__file__).resolve().parent   # pbm itself, copied into the bundle


def build_cache(env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> Path:
    env = os.environ if env is None else env
    override = env.get(env_name("build_cache"))
    return Path(override).expanduser() if override else \
        (home or Path.home()) / "Library/Caches/bilby-backup-build"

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
    plist: Path           # the job's plist, in the bundle
    script: Path
    lock: Path
    logs: Path            # the folder of backup-*.log
    state: Path           # the script's STATE_DIR
    marker: Path          # the success marker
    settings: Path        # the backup options
    run_now: Path         # one-off run-again request consumed by the script
    export_db: Path       # named only; never opened
    # The export folder when the settings name none: none (Phase 14, no
    # built-in folder: the user chooses one on first launch). PBM_DEST sets
    # one, for tests only.
    destination: Optional[Path]
    interval: Optional[int]   # StartInterval in seconds; None if the plist couldn't be read
    launchctl: str
    stall_minutes: float
    filename_template: Optional[str] = None
    export_by_date: Optional[bool] = None
    not_hidden: Optional[bool] = None   # None: the script couldn't be read
    sources: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)   # reads that failed, in words
    script_problem: Optional[str] = None   # actionable installation failure, if unreadable
    # Retries after a failed run before scheduled checks wait for the next
    # period, as the installed script declares it (FAILED_RETRIES=); None:
    # the script couldn't be read.
    failed_retries: Optional[int] = None
    # osxphotos, for listing album names only (pbm.albums); the backup finds its own.
    # The bundle's own wrapper when the app runs from its bundle (Phase 14),
    # otherwise Homebrew's.
    osxphotos: Path = HOMEBREW_OSXPHOTOS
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
    def last_check(self) -> Path:
        # Beside the lock, as the launcher names it (launcher_paths).
        return self.lock.parent / LAST_CHECK

    @property
    def target(self) -> str:
        # launchctl's service target for the app's job: gui/<uid>/<label>.
        return f"gui/{self.uid}/{self.label}"

    @property
    def domain(self) -> str:
        return f"gui/{self.uid}"

    @property
    def launcher(self) -> Path:
        # The app's executable, which registers the job (SMAppService acts for
        # the bundle of the process that calls it).
        return self.app / "Contents" / "MacOS" / APP_NAME


def own_bundle(executable: Optional[str] = None) -> Optional[Path]:
    # The app bundle this process runs from, or None (python -m pbm). Inside
    # the bundle sys.executable is the launcher, Contents/MacOS/<name>: the
    # launcher runs Python in its own process.
    path = Path(executable or sys.executable)
    if path.parent.name == "MacOS" and path.parent.parent.name == "Contents" and \
            path.parents[2].suffix == ".app":
        return path.parents[2]
    return None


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
    state = home / "Library/Application Support" / APP_NAME
    app = APPLICATIONS / f"{APP_NAME}.app"
    return {
        "app": app,
        **bundle_paths(app, label),
        "script": state / SCRIPT_NAME,
        # The app's own choices (the accent colour), never the backup's.
        "preferences": state / "preferences",
        "lock": state / "backup.lock",
        "logs": home / "Library/Logs" / APP_NAME,
        "state": state,
        "marker": state / "last-successful-backup",
        "settings": state / "backup-settings",
        "run_now": state / "run-now",
        "export_db": state / "export.db",
    }


def job_plist(label: str = LABEL) -> dict[str, Any]:
    # The job as the app registers it, the same for everyone (Phase 14): it
    # names no paths, since a prebuilt app can't know the user's home folder.
    # launchd starts the app's own program (BundleProgram, relative to the
    # bundle) with --backup alone, and the launcher builds the command itself
    # (job_command) and appends its output to launchd's logs (job_logs), so
    # macOS counts the job's file access as the app's. No RunAtLoad: the first
    # run comes at the next interval.
    return {
        "Label": label,
        "BundleProgram": f"Contents/MacOS/{APP_NAME}",
        "ProgramArguments": [APP_NAME, BACKUP_MODE],
        "StartInterval": INTERVAL,
    }


def job_command(home: Path, label: str = LABEL) -> list[str]:
    # What the launcher runs for the job, built from the user's home folder:
    # the same lockf, lock file and script as the job before Phase 14.
    paths = default_paths(home, label)
    return [LOCKF, "-k", "-t", "0", str(paths["lock"]), BASH, str(paths["script"])]


def job_logs(home: Path, label: str = LABEL) -> tuple[Path, Path]:
    # (stdout, stderr): launchd's logs before Phase 14, which the launcher now
    # appends to itself.
    logs = default_paths(home, label)["logs"]
    return logs / "launchd.stdout.log", logs / "launchd.stderr.log"


# The launcher is compiled once for everyone, so it takes these paths relative
# to the home folder and adds $HOME when the job runs.
_HOME = Path("/HOME")


def home_relative(path: Path) -> str:
    return str(path.relative_to(_HOME))


def launcher_paths() -> dict[str, str]:
    command = job_command(_HOME)
    stdout, stderr = job_logs(_HOME)
    return {"lock": home_relative(Path(command[4])), "script": home_relative(Path(command[6])),
            "stdout": home_relative(stdout), "stderr": home_relative(stderr),
            "last_check": home_relative(Path(command[4]).parent / LAST_CHECK)}


# --- the plist ---------------------------------------------------------------------

@dataclass
class PlistFacts:
    label: Optional[str] = None
    interval: Optional[int] = None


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
    return facts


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

    bundle = own_bundle()
    choose("app", (bundle, "this app"))
    for key, value in bundle_paths(values["app"], label).items():
        defaults[key] = value
    choose("plist")
    plist = PlistFacts()
    try:
        plist = read_plist(values["plist"])
    except FileNotFoundError:
        problems.append(f"The backup's job isn't installed: {values['plist']}")
    except (OSError, ValueError) as exc:
        problems.append(f"The backup job's plist couldn't be read: {exc}")
    if plist.label and plist.label != label and not env.get(env_name("label")):
        problems.append(f"The plist's Label is {plist.label}, not {label}")

    # The job names no paths (Phase 14): the launcher's fixed command does.
    fixed = job_command(home, label)
    choose("script", (Path(fixed[6]), "the launcher's fixed command"))
    variables: dict[str, str] = {}
    script_text = ""
    script_problem = None
    try:
        script_text = values["script"].read_text(encoding="utf-8", errors="replace")
        variables = script_variables(script_text, home)
    except FileNotFoundError:
        # The window's setup screen installs it (pbm.setup, Phase 14).
        script_problem = (f"The backup script isn't there: {values['script']}. Click "
                          "Continue on the setup screen to install it.")
    except OSError as exc:
        script_problem = (f"The backup script couldn't be read: {exc}. Quit {APP_NAME} and "
                          "open it again.")
    if script_problem:
        problems.append(script_problem)

    def from_script(name: str) -> tuple[Optional[Path], str]:
        value = variables.get(name)
        return (Path(value) if value else None), f"the script's {name}= line"

    choose("preferences")
    choose("lock", (Path(fixed[4]), "the launcher's fixed command"))
    choose("logs", from_script("LOG_DIR"),
           (job_logs(home, label)[0].parent, "the launcher's own log files"))
    choose("state", from_script("STATE_DIR"))
    # The file the installed script reads, so a save lands where the backup looks.
    choose("settings", from_script("SETTINGS_FILE"),
           (values["state"] / defaults["settings"].name, "the state folder"))
    choose("run_now", (values["state"] / defaults["run_now"].name, "the state folder"))
    choose("marker", from_script("SUCCESS_FILE"))
    choose("export_db", from_script("DB"))
    override = env.get(env_name("destination"))
    destination = Path(override).expanduser() if override else None
    sources["destination"] = env_name("destination") if override else "none: chosen in Settings"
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
                  script=values["script"],
                  lock=values["lock"], logs=values["logs"], state=values["state"],
                  marker=values["marker"], settings=values["settings"], run_now=values["run_now"],
                  export_db=values["export_db"], filename_template=filename.group(1)
                  if filename else None, export_by_date=by_date, not_hidden=not_hidden,
                  failed_retries=int(variables["FAILED_RETRIES"])
                  if re.fullmatch(r"[0-9]{1,3}", variables.get("FAILED_RETRIES", ""))
                  else None,
                  osxphotos=Path(env.get(env_name("osxphotos")) or
                                 (bundle / BUNDLE_BIN / "osxphotos" if bundle
                                  else HOMEBREW_OSXPHOTOS)),
                  preferences=values["preferences"],
                  destination=destination, interval=interval, launchctl=launchctl,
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
                  folder / "export.db", main_backup(cfg).logs / identifier)


def backups(cfg: Config, include_removed: bool = False) -> list[Backup]:
    from pbm import settings
    # Main holding the removed record (first launch since 2026-12-22, when
    # the first backup is an added one) is listed nowhere, like a deleted one.
    found = [] if settings.read(main_backup(cfg)).deleted else [main_backup(cfg)]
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


