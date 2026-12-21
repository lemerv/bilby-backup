# The app's actions: showing things in Finder and asking launchd to run the
# backup now. Everything here runs a command, so the window calls it on
# tasks.Background, never on the UI thread.

from __future__ import annotations

import os
import signal
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from pbm import active, launchd, logs, marker, settings
from pbm.config import (BASH, OPEN, PS, Backup, Config, backups, read_folder_backups,
                        read_run_again, read_run_while_off, read_stop_pause, script_declares)
from pbm.core import PbmError, run
from pbm.settings import Options
from pbm.text import FIRST_COPY, FIRST_EXPORT, folder_retention_text

OPEN_TIMEOUT = 30


def open_in_finder(args: list[str], runner: Callable = run) -> None:
    # `open <folder>` or `open -R <file>`. Raises PbmError saying what went wrong.
    done = runner([OPEN, *args], OPEN_TIMEOUT, "Finder didn't answer in 30 seconds. Try again.",
                  capture_output=True, text=True)
    if getattr(done, "returncode", 0) != 0:
        message = (getattr(done, "stderr", "") or "").strip()
        raise PbmError(message or f"open exited with {done.returncode}")


def reveal(path: Path, runner: Callable = run) -> None:
    # Shows the file selected in a Finder window.
    if not path.exists():
        raise PbmError(f"{path.name} isn't there any more.")
    open_in_finder(["-R", str(path)], runner)


def open_folder(path: Path, runner: Callable = run) -> None:
    if not path.is_dir():
        raise PbmError(f"The folder isn't there: {path}")
    open_in_finder([str(path)], runner)


# --- Run Backup Now -------------------------------------------------------------------
#
# The one way the app starts a backup: `launchctl kickstart gui/<uid>/<label>`,
# without -k (which would kill a running export first), as an argument list,
# with a timeout. A fresh one-off run-again request tells the installed
# script to skip only its period check. Locking, destination and success
# policy still belong to the job. Old installed scripts retain the explicit
# skip-day warning until the update is installed.

KICKSTART_TIMEOUT = 15


@dataclass(frozen=True)
class Check:
    allowed: bool
    message: str                   # why not; or what will happen
    confirm: Optional[str] = None  # to ask before going ahead (this period's marker)
    queued: bool = False
    run_again: bool = False        # installed script understands the explicit request
    first_export: bool = False     # an off backup's first export: confirm asks first
    removals: int | None = None    # the latest folder brake; never an implicit override
    folder: bool = False
    keep_removed: bool = True


def check(agent: launchd.AgentState, mark: marker.Marker, now: Optional[datetime] = None,
          options: Options = Options(), run_again: bool = False) -> Check:
    if agent.loaded is None:
        return Check(False, "Couldn't ask launchd whether a backup is running "
                            f"({agent.error or 'no answer'}). Try again in a moment.")
    if not agent.loaded:
        return Check(False, "The backup's job isn't loaded in launchd, so it can't be run. Set "
                            "the backup up from the Dashboard.")
    if agent.running is None:
        return Check(False, "launchd didn't say whether a backup is running. Try again in a "
                            "moment.")
    if agent.running:
        pid = f" (pid {agent.pid})" if agent.pid else ""
        return Check(False, f"A backup is running now{pid}. Wait for it to finish.")
    if mark.covers(settings.period_start(now or datetime.now(), options)):
        if run_again:
            return Check(True, "The backup will run again.",
                         confirm="This period's backup has already succeeded "
                                 f"({options.schedule().lower()}). " + (
                                     'It will copy changed files and preview removals again.'
                                     if options.kind == 'folder' else
                                     "It will back up again, exporting only new or changed photos. "
                                     "This takes about 8½ minutes when nothing is new."),
                         run_again=True)
        return Check(True, "launchd will start the backup script, which will stop at once.",
                     confirm="This period's backup has already succeeded "
                             f"({options.schedule().lower()}), so the script will stop at "
                             "once: it won't export anything or write a log. launchd will "
                             "still count a run, with exit code 0.\n\n"
                             "Installing the update lets Run Backup Now run again.")
    return Check(True, "launchd will start the backup now, as it does every interval. It runs "
                       "in the background, and the Dashboard follows it.", run_again=run_again)


def preflight(cfg: Config, runner: Callable = run, now: Optional[datetime] = None,
              backup: Optional[Backup] = None) -> Check:
    # The check, from launchd, the marker and the schedule as they are now.
    if backup is not None:
        cfg = cfg.for_backup(backup)
    document = settings.read(cfg)
    if document.error:
        return Check(False, document.error)
    if document.options.kind == 'folder':
        if not read_folder_backups(cfg.script):
            return Check(False, 'Install the folder-backup update before running this backup.')
        support = script_declares(cfg.script, 'KEEP_REMOVED_SETTING')
        cfg = replace(cfg, folder_backups=True, keeps_removed_setting=support)
    options = settings.effective(cfg, document.options)
    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    queued = False
    off = False
    if cfg.reads_backups:
        if options.removed:
            return Check(False, "This backup has been removed.")
        if not options.enabled:
            # Phase 9c: an off backup runs once for its request, if the
            # installed script does that; an older one would drop the request.
            if not read_run_while_off(cfg.script):
                return Check(False, "This backup is switched off. Turn it on first, or "
                                    "install the update to run it with Run Backup Now while "
                                    "it's off.")
            off = True
        record = active.read(cfg, agent.running, now.timestamp() if now else None)
        if agent.running:
            if record is not None and record.backup == cfg.backup_id:
                return Check(False, "This backup is running now. Wait for it to finish.")
            if settings.read_request(cfg, now.timestamp() if now else None,
                                     record.started if record else None):
                return Check(False, "This backup is already queued.")
            queued = True
    deciding_agent = replace(agent, state="not running", pid=None) if queued else agent
    mark = marker.read(cfg.marker)
    verdict = check(deciding_agent, mark, now, options, read_run_again(cfg.script))
    if off and verdict.allowed:
        verdict = replace(verdict, message="This backup is off, so it runs this once, not on "
                                           "its schedule. " + verdict.message)
        if mark.at is None:
            first = (f'{FIRST_COPY} {folder_retention_text(options.keep_removed)}'
                     if options.kind == 'folder' else FIRST_EXPORT)
            verdict = replace(verdict, first_export=True,
                              confirm="This backup is off, so it runs this once, not on its "
                                      "schedule. " + first)
    if settings.paused(options, now) and verdict.allowed:
        verdict = replace(verdict, message="This backup is paused. It runs this once and "
                                           "keeps its pause. " + verdict.message)
    if options.kind == 'folder' and verdict.allowed:
        runs = logs.find_runs(cfg.logs)
        scanned = logs.scan(runs[-1].path) if runs else None
        if scanned is not None and scanned.state.brake is not None:
            count = scanned.state.brake
            effect = ('Old versions stay in Removed.' if options.keep_removed else
                      'Allowing removals will permanently delete these files from the backup. '
                      'Edited files will be overwritten.')
            verdict = replace(verdict, removals=count,
                              confirm=f'The last preview would remove {count:,} files. '
                              'Run normally to check again, or explicitly allow removals once. '
                              + effect)
    verdict = replace(verdict, folder=options.kind == 'folder', keep_removed=options.keep_removed)
    if queued and verdict.allowed:
        return replace(verdict, queued=True,
                       message="The backup will wait for the current backup to finish, then run.")
    return verdict


def kickstart_command(cfg: Config) -> list[str]:
    return [cfg.launchctl, "kickstart", cfg.target]


def kickstart(cfg: Config, backup: Optional[Backup] = None,
              confirm_skip: bool = False, runner: Callable = run,
              now: Optional[datetime] = None, allow_removals: bool = False,
              confirmed_keep_removed: bool | None = None) -> str:
    # Checks again first (a run may have started since the button was
    # clicked), then asks launchd. Raises PbmError when refused or failed;
    # returns what launchctl printed.
    if backup is not None:
        cfg = cfg.for_backup(backup)
    verdict = preflight(cfg, runner, now)
    if not verdict.allowed:
        raise PbmError(verdict.message)
    if verdict.confirm and not confirm_skip:
        raise PbmError(verdict.confirm)
    if allow_removals and settings.read(cfg).options.kind != 'folder':
        raise PbmError('Allow removals applies only to a folder backup.')
    if allow_removals and verdict.removals is None:
        raise PbmError('The removal warning changed. Check the Dashboard and try again.')
    if allow_removals and confirmed_keep_removed is not None and (
            verdict.keep_removed != confirmed_keep_removed):
        raise PbmError('The backup’s removal setting changed. Check the Dashboard and try again.')
    # Same-directory atomic replacement: the job sees all labelled lines or
    # none. A private temporary file also avoids following an existing link.
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=f".{cfg.run_now.name}.", dir=cfg.run_now.parent)
        with os.fdopen(fd, "wb") as request:
            seconds = int(now.timestamp() if now is not None else time.time())
            target = f"backup={cfg.backup_id}\n" if cfg.reads_backups else ""
            if allow_removals:
                # The script honours the override only in the mode confirmed here.
                kept = 'yes' if verdict.keep_removed else 'no'
                target += f'allow_removals=yes\nkeep_removed={kept}\n'
            request.write(f"kind=run-again\nrequested={seconds}\n{target}".encode("ascii"))
            request.flush()
            os.fsync(request.fileno())
        os.replace(temporary, cfg.run_now)
    except OSError as exc:
        raise PbmError(f"Couldn't write the Run Backup Now request: {exc}. Try again.") from exc
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    if verdict.queued:
        return "Queued. This backup will run when the current backup finishes."
    try:
        done = runner(kickstart_command(cfg), KICKSTART_TIMEOUT,
                      "launchctl didn't answer in 15 seconds. Check the Dashboard: the backup may "
                      "have started anyway.", capture_output=True, text=True)
        output = ((getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or "")).strip()
        code = getattr(done, "returncode", 1)
        if code != 0:
            raise PbmError(f"launchd didn't start the backup (launchctl exit status {code})"
                           + (f": {output}" if output else "."))
    except PbmError as exc:
        try:
            cfg.run_now.unlink(missing_ok=True)
        except OSError as cleanup:
            raise PbmError(f"{exc} Couldn't remove the Run Backup Now request: {cleanup}") from exc
        raise
    return output


# --- Stop ---------------------------------------------------------------------

@dataclass(frozen=True)
class StopCheck:
    record: active.Record
    waiting: tuple[str, ...] = ()
    name: str = ""
    continuation: str = "A later run can carry on where it left off."


def stop_preflight(cfg: Config, runner: Callable = run,
                   now: Optional[datetime] = None) -> StopCheck:
    """Read-only evidence for the confirmation; stop rechecks it after the dialog."""
    if not read_stop_pause(cfg.script):
        raise PbmError("Install the update first to use Stop and Pause.")
    when = now or datetime.now()
    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    if agent.loaded is not True or agent.running is not True or agent.pid is None:
        raise PbmError("launchd has not confirmed a running backup. Refresh and try again.")
    record = active.read(cfg, agent.running, when.timestamp())
    if record is None or record.backup != cfg.backup_id:
        raise PbmError("There is no valid active record for this backup. Refresh and try again.")
    selected = settings.read(cfg)
    name = selected.options.name if not selected.error else f"backup {cfg.backup_id}"
    options = selected.options
    if not options.enabled:
        continuation = "This backup stays off. Run Backup Now can carry on where it left off."
    elif settings.paused(options, when):
        continuation = "The pause stays in place. Run Backup Now can carry on where it left off."
    elif marker.read(cfg.marker).covers(settings.period_start(when, options)):
        continuation = ("This period already has a successful backup. Scheduled checks still skip; "
                        "Run Backup Now can carry on this repeat.")
    else:
        continuation = "It can carry on at the next background check."
    waiting = []
    for backup in backups(cfg):
        if backup.id == cfg.backup_id:
            continue
        scoped = cfg.for_backup(backup)
        document = settings.read(scoped)
        if document.error or document.options.removed:
            continue
        options = document.options
        request = settings.read_request(scoped, when.timestamp(), record.started)
        # These are candidates, not an invented view of the script's frozen
        # ordering. The confirmation says they may be waiting in this pass.
        if request or (options.enabled and not settings.paused(options, when)
                       and not marker.read(scoped.marker).covers(
                settings.period_start(when, options))):
            waiting.append(options.name)
    # A PID existing isn't enough: PID reuse or a stale record must not signal
    # an unrelated process. Require the exact interpreter + script command and
    # a process birth no later than this export's record, with bounded ps IO.
    done = runner([PS, "-ww", "-p", str(record.pid), "-o", "lstart=", "-o", "command="], 5,
                  "Couldn't verify the backup process in 5 seconds. Refresh and try again.",
                  capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
    fields = (getattr(done, "stdout", "") or "").strip().split(None, 5)
    try:
        born = datetime.strptime(" ".join(fields[:5]), "%a %b %d %H:%M:%S %Y")
        command = fields[5]
        verified = (done.returncode == 0 and born.timestamp() <= record.started + 1
                    and command in (f"{BASH} {cfg.script}", f"{BASH} -- {cfg.script}"))
    except (ValueError, IndexError):
        verified = False
    if not verified:
        raise PbmError("Couldn't verify that the active PID is still the backup script. "
                       "Nothing was stopped. Refresh and try again.")
    if active.read(cfg, True, when.timestamp()) != record:
        raise PbmError("The running backup changed during the check. Refresh and try again.")
    return StopCheck(record, tuple(waiting), name, continuation)


def stop(cfg: Config, expected: active.Record, runner: Callable = run,
         now: Optional[datetime] = None, sender: Callable = os.kill) -> str:
    """The only nonzero process signal in the app, to the verified script only."""
    checked = stop_preflight(cfg, runner, now)
    if checked.record != expected:
        raise PbmError("The running backup changed since confirmation. Nothing was stopped.")
    try:
        sender(checked.record.pid, signal.SIGTERM)
    except OSError as exc:
        raise PbmError(f"Couldn't stop the backup: {exc}. Refresh and try again.") from exc
    return "Stop requested. A later run can carry on where it left off."
