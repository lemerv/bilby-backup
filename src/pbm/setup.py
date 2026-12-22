# First launch and updates (Phase 14): where the app runs from, whether its
# backup script is installed and the same as the one it ships, and installing
# it. The app installs its own script: on first launch, and after an update
# when the user clicks Update Backup Script. install-app installs only the app.
#
# Writes (test_guards.py, approved by the user 2026-12-21 and 2026-12-22):
# - install_script: the bundled script into Application Support, through a
#   private sibling and an atomic rename, holding the backup's lock, only
#   while no backup runs. Moved here from install_app.
# - first_launch: the main backup's removed record (settings.create_defaults
#   with deleted), only when main has no settings file and has never backed
#   up, never replacing a file. The first backup is then made on the New
#   Backup screen, Photos or folder, as an ordinary added one: a Photos-only
#   default failed every day for someone without a Photos library.

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from pbm import config, controls, launchd, preferences, service, settings
from pbm.config import Config
from pbm.core import APP_NAME, VERSION, PbmError, run

UPDATE = "Update Backup Script"


def misplaced(bundle: Optional[Path], applications: Path = config.APPLICATIONS) -> Optional[str]:
    # Why the app can't run from where it is, or None. The job names a fixed
    # bundle, so the app runs only from Applications. Opened from the disk
    # image or Downloads, macOS runs a quarantined app from a random read-only
    # copy (App Translocation), which is never in Applications either.
    # None for `python -m pbm`, which has no bundle.
    if bundle is None or bundle.parent == applications:
        return None
    return (f"Drag {APP_NAME} into your Applications folder, then open it from there. It can't "
            f"back up from where it is now, because the backup's schedule needs to find the "
            f"app in Applications.")


# --- after an update: finishing it automatically -----------------------------------

FINISH_CHECKS = 60      # looks at launchd after asking for a start, up to a minute
FINISH_INTERVAL = 1.0   # seconds between looks


def finish_update(cfg: Config, runner: Callable = run, checks: int = FINISH_CHECKS,
                  interval: float = FINISH_INTERVAL,
                  sleep: Callable[[float], None] = time.sleep,
                  version: str = VERSION) -> Optional[str]:
    # Run by the window, without a click (user, 2026-12-22), when this version
    # first opens and whenever launchd shows a refused start. After an update
    # that changes the app's code signature, macOS refuses the job's starts and
    # makes a record for the new build only after two refusals in a row, with no
    # registration between them; registering again then takes it
    # (docs/backup-system.md, The rebuild problem). Does what's still missing:
    # a first start (an ordinary check: no Run Backup Now request), a second
    # one while the first is refused (nothing can start then), then
    # service.fix_job, which checks again while idle and under the lock.
    # Saves the version in the app's preferences once nothing is left to do.
    # Returns what it did, or None when nothing was needed; raises PbmError to
    # be tried again later.
    finished = preferences.read_finished(cfg.preferences) == version

    def done(text: Optional[str] = None, set_up: bool = True) -> Optional[str]:
        # A new version, or a refused start reconnected (text): macOS may have
        # forgotten this app's permissions, so ask now.
        if set_up and (text is not None or not finished):
            ask_for_access(cfg, runner)
        if not finished:
            preferences.save_finished(cfg.preferences, version)
        return text

    def wait(test: Callable[[launchd.AgentState], bool]) -> launchd.AgentState:
        for attempt in range(checks):
            seen = launchd.read(cfg.launchctl, cfg.target, runner)
            if seen.loaded and test(seen):
                return seen
            if attempt + 1 < checks:
                sleep(interval)
        raise PbmError(f"macOS hasn't finished checking the new {APP_NAME} yet.")

    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    if agent.loaded is None:
        raise PbmError(f"Couldn't ask launchd ({agent.error or 'no answer'}).")
    if not agent.loaded:
        return done(set_up=False)   # not set up: the first backup asks, as the setup screen says
    if agent.running:
        return done()   # it started
    if not (agent.refused_codesigning or agent.needs_record_update):
        if finished:
            return None
        before = agent.runs or 0
        controls.start_check(cfg, runner)
        agent = wait(lambda seen: seen.running is True or (seen.runs or 0) > before)
        if not agent.refused_codesigning:
            return done()   # it started: this version needed nothing
    if agent.refused_codesigning:
        controls.start_check(cfg, runner, refused_only=True)
        wait(lambda seen: seen.needs_record_update and not seen.refused_codesigning)
    return done(service.fix_job(cfg, runner))


# --- access, asked while the user is there ------------------------------------------

PHOTOS_TIMEOUT = 330   # the launcher waits up to 5 minutes for an answer
PHOTOS_ALLOWED = (3, 4)   # PHAuthorizationStatus authorized, limited


def photos_access(cfg: Config, runner: Callable = run, request: bool = False) -> Optional[int]:
    # Whether the app may read the Photos library (PHAuthorizationStatus), from
    # its launcher; with request, macOS asks first if this version hasn't been
    # answered. None when the launcher didn't say.
    done = runner([str(cfg.launcher), "--photos", "request" if request else "status"],
                  PHOTOS_TIMEOUT, "Asking macOS about Photos access took over 5 minutes.",
                  capture_output=True, text=True)
    for line in (getattr(done, "stdout", "") or "").splitlines():
        if line.startswith("photos ") and line[7:].strip().isdigit():
            return int(line[7:])
    return None


def ask_for_access(cfg: Config, runner: Callable = run) -> None:
    # After an update (user, 2026-12-22): macOS forgets this app's permissions
    # when its signature changes, so ask now, while the user is there, rather
    # than at the next scheduled backup. Photos first, only when a backup is
    # a Photos one; then a look inside each backup's folders, which is when
    # macOS asks about iCloud Drive or a drive. Asks nothing already allowed.
    folders: list[str] = []
    photos = False
    for backup in config.backups(cfg):
        scoped = cfg.for_backup(backup)
        options = settings.effective(scoped, settings.read(scoped).options)
        photos |= options.kind == "photos"
        folders += [f for f in (options.source if options.kind == "folder" else None,
                                settings.destination(scoped, options)) if f]
    if photos:
        photos_access(cfg, runner, request=True)
    for folder in dict.fromkeys(folders):
        try:
            with os.scandir(folder) as entries:
                next(entries, None)
        except OSError:
            pass   # not there or refused: the backup says so when it runs


# --- the installed script ------------------------------------------------------------

@dataclass(frozen=True)
class ScriptState:
    # "missing" (first launch), "current", "changed" (this version ships a
    # different script: offer Update Backup Script), "unreadable".
    kind: str
    text: str = ""


CHANGED = (f"This version of {APP_NAME} has a new backup script. Backups keep using the old "
           f"one until you click {UPDATE}.")


def script_state(cfg: Config, source: Path = config.SCRIPT_SOURCE) -> ScriptState:
    # Reads only: the installed script against the one this app ships.
    try:
        installed = cfg.script.read_bytes()
    except FileNotFoundError:
        return ScriptState("missing", f"{APP_NAME} isn't set up yet.")
    except OSError as exc:
        return ScriptState("unreadable", f"The backup script couldn't be read: {exc}. Quit "
                                         f"{APP_NAME} and open it again.")
    if installed == source.read_bytes():
        return ScriptState("current")
    return ScriptState("changed", CHANGED)


class ScriptWatch:
    # script_state for each refresh, compared again only when the installed
    # script's file changes (the two files are about 50 KB each).
    def __init__(self) -> None:
        self.seen: Optional[tuple[tuple[int, int, int], ScriptState]] = None

    def state(self, cfg: Config) -> ScriptState:
        try:
            found = cfg.script.stat()
        except OSError:
            return script_state(cfg)
        key = (found.st_ino, found.st_mtime_ns, found.st_size)
        if self.seen is None or self.seen[0] != key:
            self.seen = (key, script_state(cfg))
        return self.seen[1]


def install_script(cfg: Config, runner: Callable = run) -> None:
    # Only while no backup runs, holding the backup's lock so a scheduled run
    # starting meanwhile exits at once.
    service.idle(cfg, runner)
    with service.held_lock(cfg):
        write_script(cfg.script)


def write_script(path: Path, source: Path = config.SCRIPT_SOURCE) -> None:
    # Bash reads a script as it runs: the rename keeps a running script's old
    # file intact, and nothing ever sees a half-written one.
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        temporary.write_bytes(source.read_bytes())
        temporary.chmod(0o755)
        os.rename(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def update_script(cfg: Config, runner: Callable = run) -> str:
    # Update Backup Script: the user's click is the approval.
    install_script(cfg, runner)
    return "The backup script is updated. The next backup uses it."


# --- first launch ----------------------------------------------------------------------

def first_launch(cfg: Config, runner: Callable = run) -> bool:
    # Installs the script. Then, for a main backup that was never set up (no
    # settings file, no successful backup), writes its removed record, so the
    # first backup is made on the New Backup screen. A main backup with
    # settings carries on as before. Returns whether any backup is listed
    # (False: the window opens the New Backup screen).
    main = cfg.for_backup(config.main_backup(cfg))
    document = settings.read(main)
    if document.error:
        raise PbmError(document.error)
    install_script(main, runner)
    if not os.path.lexists(main.settings) and not os.path.lexists(main.marker):
        settings.create_defaults(main, deleted=True)
    return bool(config.backups(cfg))
