# One BackupStatus from the readers: what the dashboard and `pbm status` show
# (docs/backup-system.md, Run outcomes). Status comes from evidence, never
# guesses:
#
# - Running comes only from launchd (a pid, or state = running), never from
#   the lock file, which always exists.
# - Completed or Failed comes from the log's "Backup finished … exit code"
#   line; its Processed: summary gives the counts.
# - A log without a finished line is Running only while launchd runs the job,
#   and only the newest log; otherwise it's Interrupted.
# - Running but its log hasn't grown for stall_minutes: Stalled.
# - Progress from a run that has ended is history, never current.
# - No next-run time: launchd doesn't expose one.
#
# Every value carries where it came from and when it was read (Sourced).
#
# Monitor keeps the newest log's state between refreshes and reads only the
# bytes added since the last one; a log seen for the first time is read from
# its head and tail, not whole (docs/architecture.md, Reading logs).

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, Generic, Optional, TypeVar

from pbm import active, config, folders, launchd, logs, marker, proposals, settings
from pbm.core import run
from pbm.settings import Options
from pbm.text import duration, plural, result_title, short_date, size_text

T = TypeVar("T")


@dataclass(frozen=True)
class Sourced(Generic[T]):
    value: T
    source: str          # "launchctl print", "backup-….log (tail)", "the success marker", …
    read_at: datetime


class Kind(Enum):
    # The values are theme.STATUS_HUES' keys.
    RUNNING = "running"
    STALLED = "stalled"
    IDLE = "idle"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"
    OFF = "off"
    WAITING = "waiting"
    CHECKING = "checking"
    UP_TO_DATE = "up_to_date"
    DUE = "due"
    FIRST = "first"
    FIRST_COPY = 'first_copy'
    UNAVAILABLE = "unavailable"   # the last run found no destination (Phase 7)
    SOURCE_UNAVAILABLE = 'source_unavailable'
    WARNING = 'warning'

    @property
    def title(self) -> str:
        return {Kind.OFF: "Off", Kind.WAITING: "Waiting", Kind.CHECKING: "Checking backups",
                Kind.UP_TO_DATE: "Up to date", Kind.FIRST: "First export not done",
                Kind.FIRST_COPY: 'First copy not done',
                Kind.STALLED: "Running, stalled",
                Kind.UNAVAILABLE: "Destination not available",
                Kind.SOURCE_UNAVAILABLE: 'Source not available'}.get(self, self.value.capitalize())


@dataclass(frozen=True)
class Progress:
    n: Optional[int]           # the asset being exported (not the count finished)
    total: Optional[int]
    current: Optional[str]     # its name
    retry: Optional[int] = None   # retrying after downloading this many sidecars
    bytes: int | None = None
    size: int | None = None
    folder: bool = False

    @property
    def fraction(self) -> Optional[float]:
        if self.n is None or not self.total:
            return None
        return min(1.0, max(0.0, self.n / self.total))


@dataclass(frozen=True)
class RunInfo:
    # One run as its log shows it.
    path: Path
    started: datetime              # the log's file name (local time)
    started_text: Optional[str]    # "Backup started: …" as written
    finished: Optional[datetime]
    outcome: logs.Outcome
    exit_code: Optional[int]
    summary: Optional[dict[str, int]]
    error_lines: tuple[str, ...]
    size: int
    mtime: datetime                # when the log last grew
    total: Optional[int]
    n: Optional[int]
    current: Optional[str]
    version: Optional[str]         # osxphotos's
    complete: bool                 # every line read (False: head and tail only)
    options: Optional[Options] = None
    retry: Optional[int] = None    # the script retried after downloading this many sidecars
    retry_text: Optional[str] = None
    unavailable: Optional[str] = None    # the destination this run didn't find
    requested_text: Optional[str] = None  # Run Backup Now request time, from the log
    folder: bool = False
    current_bytes: int | None = None
    current_size: int | None = None
    brake: int | None = None
    folder_warning: str | None = None
    source_unavailable: bool = False
    metadata: int | None = None

    def count(self, key: str) -> Optional[int]:
        return None if self.summary is None else self.summary.get(key)

    @property
    def began(self) -> datetime:
        # The "Backup started:" line's time (the finish line's clock), else the file name's.
        return (logs.date_from_text(self.started_text) if self.started_text else None) \
            or self.started


@dataclass(frozen=True)
class BackupStatus:
    kind: Sourced[Kind]
    detail: str                              # one line saying why
    progress: Optional[Sourced[Progress]]    # only for a run that's running now
    run: Optional[Sourced[RunInfo]]          # the newest log's run, whatever its state
    last_result: Optional[Sourced[RunInfo]]  # the newest run that has ended
    last_success: Sourced[Optional[datetime]]   # the marker's time (00:00 for an old one)
    skipped_period: bool                     # a success this period: runs skip, no log
    agent: Sourced[launchd.AgentState]
    interval: Sourced[Optional[int]]         # seconds
    log_age: Optional[float]                 # seconds since the newest log last grew
    bytes_read: int                          # log bytes read by this refresh
    read_at: datetime
    notes: tuple[str, ...] = ()              # config problems and the like
    missing_warning: Optional[str] = None    # supplied from History's cached finished rows
    # The schedule the installed script follows now (settings.effective), when
    # the current period began, and the folder the next run exports to.
    schedule: Options = Options()
    period_start: Optional[datetime] = None
    destination: str = ""
    destination_there: Optional[bool] = None   # None: not checked
    queue_supported: bool = False
    backup_id: str = "main"
    backup_name: str = "iCloud Drive"
    success_has_time: bool = True              # False: an old marker, the day only
    runs_while_off: bool = False               # the installed script runs an off backup on request
    removed_bytes: int | None = None
    removed_exists: bool = False
    missed_periods: int = 0                    # completed schedule periods without success
    proposal: proposals.Proposal | None = None

    def removed_note(self) -> str:
        if self.schedule.kind != 'folder' or (
                not self.schedule.keep_removed and self.removed_bytes == 0
                and not self.removed_exists):
            return ''
        size = (size_text(self.removed_bytes) if self.removed_bytes is not None
                else 'size unavailable')
        return f'Removed: {size}. Existing archives stay until you delete them in Finder.'

    @property
    def indicator(self) -> str:
        if self.kind.value in (Kind.UNAVAILABLE, Kind.SOURCE_UNAVAILABLE):
            if self.missed_periods >= 5:
                return Kind.FAILED.value
            if self.missed_periods >= 3:
                return Kind.WARNING.value
        return self.kind.value.value


def run_info(run_file: logs.RunFile, state: logs.RunState) -> RunInfo:
    return RunInfo(path=run_file.path, started=run_file.started, started_text=state.started_text,
                   finished=state.finished, outcome=state.outcome, exit_code=state.exit_code,
                   summary=state.summary, error_lines=tuple(state.error_lines),
                   size=run_file.size, mtime=run_file.mtime, total=state.total, n=state.n,
                   current=state.current, version=state.version, complete=state.complete,
                   options=state.options, retry=state.retry, retry_text=state.retry_text(),
                   unavailable=state.unavailable, requested_text=state.requested_text,
                   folder=state.folder_mode, current_bytes=state.current_bytes,
                   current_size=state.current_size, brake=state.brake,
                   folder_warning=state.folder_warning,
                   metadata=state.metadata if state.complete else None,
                   source_unavailable=state.source_unavailable)


@dataclass
class Followed:
    run_file: logs.RunFile
    state: logs.RunState
    follower: logs.Follower


@dataclass
class Monitor:
    # Call refresh() from one thread at a time (gui/tasks.Background does).
    cfg: Optional[config.Config] = None
    runner: Callable = run
    load_config: Callable[[], config.Config] = config.load
    followed: Optional[Followed] = None
    ended: dict[Path, tuple[int, datetime, RunInfo]] = field(default_factory=dict)
    last_bytes: int = 0
    removed_cache: tuple[str, float, int | None, bool] | None = None
    proposal_cache: tuple[proposals.ListSource, float, proposals.Proposal | None] | None = None

    def config(self) -> config.Config:
        if self.cfg is None:
            self.cfg = self.load_config()
        return self.cfg

    def refresh(self, now: Optional[datetime] = None,
                agent: Optional[launchd.AgentState] = None,
                record: Optional[active.Record] = None) -> BackupStatus:
        cfg = self.config()
        agent = agent or launchd.read(cfg.launchctl, cfg.target, self.runner)
        when = now or datetime.now()
        if cfg.reads_backups and record is None:
            record = active.read(cfg, agent.running, when.timestamp())
        runs = logs.find_runs(cfg.logs)
        if self.ended:
            self.ended = {entry.path: self.ended[entry.path] for entry in runs
                          if entry.path in self.ended}
        selected = runs[-1] if runs else None
        if cfg.reads_backups and record is not None and record.backup == cfg.backup_id:
            selected = next((r for r in runs if r.path == record.log), selected)
        newest, bytes_read = self.follow(selected)
        previous = self.ended_run(runs[-2]) if len(runs) > 1 else None
        mark = marker.read(cfg.marker)
        self.last_bytes = bytes_read
        document = settings.read(cfg)
        options = settings.effective(cfg, document.options)
        destination = settings.destination(cfg, options)
        # Old installed single-backup scripts have no active protocol. Once
        # supported, only the exact active log may supply current progress.
        deciding_agent = agent
        owns = record is not None and record.backup == cfg.backup_id
        if cfg.reads_backups:
            deciding_agent = replace(agent, state="not running", pid=None)
            if owns:
                deciding_agent = agent
                if newest is not None and record is not None and newest.value.path != record.log:
                    previous, newest = newest, None
        status = decide(cfg, deciding_agent, newest, previous, mark, bytes_read, when,
                        options, os.path.isdir(destination))
        if status.kind.value is Kind.FAILED and cfg.failed_retries is not None:
            attempts = marker.failures(cfg.failed_attempts, settings.period_start(when, options))
            status = replace(status, detail=f"{status.detail.rstrip('.')}. "
                             f"{retry_note(attempts, cfg.failed_retries)}")
        if cfg.reads_backups:
            kind, detail = status.kind.value, status.detail
            evidence = status.kind.source
            request = settings.read_request(cfg, when.timestamp(),
                                            record.started if record else None)
            if owns and agent.running:
                evidence += " and the active record"
            elif options.removed or not options.enabled and (
                    request is None or not cfg.runs_while_off):
                # Phase 9c: an off backup still runs once for Run Backup Now
                # (its request shows Waiting below), with a script that does.
                kind, detail = Kind.OFF, (
                    "This backup is off. It runs only when you press Run Backup Now."
                    if cfg.runs_while_off and not options.removed else
                    "This backup is switched off.")
                evidence = f"{cfg.settings.name} (enabled/removed)"
            elif request is not None:
                kind = Kind.WAITING
                detail = ("Run Backup Now is queued behind the current backup." if agent.running
                          else "Run Backup Now is waiting for the next background check.")
                evidence = f"{cfg.run_now.name} (Run Backup Now request)"
            elif settings.paused(options, when):
                kind, detail = Kind.PAUSED, (settings.pause_description(options) +
                    ". Run Backup Now runs once and keeps this pause.")
                evidence = f"{cfg.settings.name} (paused_until)"
            elif agent.running and record is None:
                kind, detail = Kind.CHECKING, "The background job is checking backups."
                evidence = "launchctl print; no valid active record"
            elif agent.running is None:
                pass
            elif status.destination_there is False:
                kind, detail = Kind.UNAVAILABLE, "Waiting for the export folder to be available."
                evidence = "the export folder"
            elif status.kind.value in (Kind.FAILED, Kind.UNAVAILABLE, Kind.STOPPED,
                                       Kind.WARNING, Kind.SOURCE_UNAVAILABLE):
                pass
            elif mark.covers(settings.period_start(when, options)):
                kind, detail = Kind.UP_TO_DATE, "This period's backup has succeeded."
                evidence = status.last_success.source
            elif mark.at is None:
                kind = Kind.FIRST_COPY if options.kind == 'folder' else Kind.FIRST
                detail = 'This backup has not completed its first ' + (
                    'copy.' if options.kind == 'folder' else 'export.')
                evidence = status.last_success.source
            else:
                kind, detail = Kind.DUE, "This backup is due at the next background check."
                evidence = "the success marker and backup schedule"
            status = replace(status, kind=Sourced(kind, evidence, when), detail=detail,
                             agent=Sourced(agent, agent.source, agent.read_at),
                             queue_supported=True, runs_while_off=cfg.runs_while_off,
                             backup_id=cfg.backup_id,
                             backup_name=options.name)
        if document.error:
            status = replace(status, notes=status.notes + (document.error,))
        if options.kind == 'folder':
            if not os.path.isdir(options.source) and status.kind.value not in (
                    Kind.RUNNING, Kind.STALLED, Kind.OFF, Kind.PAUSED, Kind.WAITING, Kind.CHECKING):
                status = replace(status,
                                 kind=Sourced(Kind.SOURCE_UNAVAILABLE, 'source folder', when),
                                 detail='Source not available. Connect or unlock its drive.')
            key = destination + (str(status.last_result.value.mtime) if status.last_result else '')
            current = time.monotonic()
            if self.removed_cache is None or self.removed_cache[0] != key or \
                    current - self.removed_cache[1] > 60:
                exists = False
                try:
                    archive = Path(destination) / 'Removed'
                    if archive.is_symlink():
                        size = None
                    else:
                        exists = archive.is_dir()
                        size = folders.inventory(archive, skip=False).bytes if exists else 0
                except OSError:
                    size = None
                self.removed_cache = key, current, size, exists
            _, _, size, exists = self.removed_cache
            status = replace(status, removed_bytes=size, removed_exists=exists)
        elif not document.error and document.options.kind == 'photos' and not options.removed:
            status = replace(status, proposal=self.cleanup_proposal(runs, newest, previous,
                                                                   destination))
        else:
            self.proposal_cache = None
        missed = missed_periods(status, runs[0].started if runs else None, when)
        if missed and status.kind.value in (Kind.UNAVAILABLE, Kind.SOURCE_UNAVAILABLE):
            status = replace(status, detail=f"{status.detail} "
                             f"{plural(missed, 'scheduled backup')} missed.")
        return replace(status, missed_periods=missed)

    def cleanup_proposal(self, runs: list[logs.RunFile], newest: Sourced[RunInfo] | None,
                         previous: Sourced[RunInfo] | None, destination: str
                         ) -> proposals.Proposal | None:
        # A newer unfinished run can coexist with the last finished one.
        known = {item.value.path: item.value for item in (newest, previous) if item is not None}
        source = None
        for run_file in reversed(runs):
            info = known.get(run_file.path) or self.ended_run(run_file).value
            if info.outcome is logs.Outcome.UNFINISHED:
                continue
            if info.outcome is logs.Outcome.COMPLETED and not info.folder and (
                    info.count('error') == 0):
                source = proposals.identify(destination, info.path, info.started,
                                            info.count('processed') or 0)
            break
        if source is None:
            self.proposal_cache = None
            return None
        now = time.monotonic()
        cached = self.proposal_cache
        if cached is not None and cached[0] == source and now - cached[1] < 60:
            # A move always starts with the first reviewed file. Invalidate
            # immediately after any part of the move succeeds.
            if cached[2] is None or os.path.lexists(cached[2].paths[0]):
                return cached[2]
        proposal = proposals.read_list(source)
        self.proposal_cache = source, now, proposal
        return proposal

    def live(self, status: "BackupStatus") -> tuple[Optional[Path], Optional[logs.RunState]]:
        # The log launchd is running now and its state, for History; (None,
        # None) unless the last refresh found a run running.
        if status.progress is None or self.followed is None:
            return None, None
        return self.followed.run_file.path, self.followed.state

    def follow(self, newest: Optional[logs.RunFile]) -> tuple[Optional[Sourced[RunInfo]], int]:
        # The newest log: new bytes only, once it's been seen.
        if newest is None:
            self.followed = None
            return None, 0
        f = self.followed
        how = "new lines"
        if f is None or f.run_file.path != newest.path or f.run_file.inode != newest.inode:
            scanned = logs.scan(newest.path)
            if scanned is None:
                self.followed = None
                return None, 0
            f = self.followed = Followed(newest, scanned.state, scanned.follower)
            bytes_read = scanned.bytes_read
            how = "whole" if scanned.state.complete else "head and tail"
        else:
            read = f.follower.read()
            if read.reset:   # shrank or replaced: start again
                self.followed = None
                return self.follow(newest)
            f.state.feed_lines(read.lines)
            f.run_file = newest
            bytes_read = read.bytes_read
        return Sourced(run_info(newest, f.state), f"{newest.name} ({how})", datetime.now()), \
            bytes_read

    def ended_run(self, run_file: logs.RunFile) -> Sourced[RunInfo]:
        # An older log: its head and tail, cached by (size, mtime).
        cached = self.ended.get(run_file.path)
        if cached is None or cached[:2] != (run_file.size, run_file.mtime):
            scanned = logs.scan(run_file.path)
            state = scanned.state if scanned else logs.RunState(complete=False)
            cached = (run_file.size, run_file.mtime, run_info(run_file, state))
            self.ended[run_file.path] = cached
        return Sourced(cached[2], f"{run_file.name} (head and tail)", datetime.now())


def decide(cfg: config.Config, agent: launchd.AgentState, newest: Optional[Sourced[RunInfo]],
           previous: Optional[Sourced[RunInfo]], mark: marker.Marker, bytes_read: int,
           now: datetime, options: Options = Options(),
           destination_there: Optional[bool] = None) -> BackupStatus:
    running = agent.running
    agent_src = Sourced(agent, agent.source, agent.read_at)
    log_age = (now - newest.value.mtime).total_seconds() if newest else None
    unfinished = newest is not None and newest.value.outcome is logs.Outcome.UNFINISHED
    progress: Optional[Sourced[Progress]] = None
    notes = list(cfg.problems)

    def sourced_kind(kind: Kind, source: str) -> Sourced[Kind]:
        return Sourced(kind, source, now)

    if running is True:
        if newest is not None and newest.value.outcome is logs.Outcome.STOPPED:
            kind, detail = ended(newest, now)
        elif unfinished and newest is not None:
            info = newest.value
            stall = cfg.stall_minutes * 60
            progress = Sourced(Progress(info.n, info.total, info.current, info.retry,
                                       info.current_bytes, info.current_size, info.folder),
                               newest.source,
                               newest.read_at)
            if log_age is not None and log_age > stall:
                kind = sourced_kind(Kind.STALLED, f"launchctl print and {newest.source}")
                detail = (f"No new log lines for {minutes(log_age)}. It may be waiting for "
                          "iCloud downloads or Photos, checking files that haven't changed, "
                          "or the Mac may have slept.")
            else:
                kind = sourced_kind(Kind.RUNNING, f"launchctl print and {newest.source}")
                detail = (f"{'Copying' if info.folder else 'Exporting'} since "
                          f"{clock(info.started, now)}" if info.retry is None
                          else f"{retrying_text(info.retry)}; started {clock(info.started, now)}")
        else:
            kind = sourced_kind(Kind.RUNNING, "launchctl print")
            detail = ("launchd is running the backup; it hasn't started a log yet. If today's "
                      "backup already succeeded, it stops without one."
                      if newest is None or not unfinished else "")
        last = previous if unfinished else newest
    elif running is False:
        last = newest
        # Not loaded: the Dashboard's setup callout says so and what to do
        # (service.setup_state), and the agent's state reads "not loaded".
        if newest is None:
            kind = sourced_kind(Kind.IDLE, "launchctl print; no logs")
            detail = "Not running. No backup has written a log yet."
        else:
            kind, detail = ended(newest, now)
    else:
        last = newest if not unfinished else previous
        kind = sourced_kind(Kind.UNKNOWN, "launchctl print failed")
        detail = f"Couldn't ask launchd: {agent.error or 'no answer'}"
        if unfinished and log_age is not None:
            detail += f". The newest log last grew {minutes(log_age)} ago."
        elif newest is not None:
            detail += f". The newest log ended: {ended(newest, now)[0].value.title}."

    interval: Sourced[Optional[int]] = (
        Sourced(agent.interval, "launchctl print (run interval)", agent.read_at)
        if agent.interval else Sourced(cfg.interval, cfg.sources.get("interval", ""), now))
    last_success = Sourced(mark.at, f"the success marker ({mark.path.name})", mark.read_at)
    if mark.error:
        notes.append(f"The success marker couldn't be read: {mark.error}")
    start = settings.period_start(now, options)
    skipped = mark.covers(start) and kind.value not in (Kind.RUNNING, Kind.STALLED)
    return BackupStatus(kind=kind, detail=detail, progress=progress, run=newest,
                        last_result=last, last_success=last_success, skipped_period=skipped,
                        agent=agent_src,
                        interval=interval, log_age=log_age, bytes_read=bytes_read, read_at=now,
                        notes=tuple(notes), schedule=options, period_start=start,
                        destination=settings.destination(cfg, options),
                        destination_there=destination_there,
                        success_has_time=mark.has_time)


def retry_note(attempts: int, retries: int) -> str:
    # What the installed script does next after a failed run: it tries at each
    # check until the first attempt and `retries` retries have failed this
    # period. No time is given: launchd doesn't expose when the next check is.
    if attempts > retries:
        return (f"It has failed {plural(attempts, 'time')} this period, so it won't try "
                "again until the next period. Run Backup Now tries once more.")
    if attempts:
        return f"Attempt {attempts} of {retries + 1} this period; the next check tries again."
    return "The next check tries again."


def ended(run: Sourced[RunInfo], now: datetime) -> tuple[Sourced[Kind], str]:
    # A run launchd isn't running: its log's last word.
    info = run.value
    when = info.finished or info.mtime
    if info.outcome is logs.Outcome.WARNING:
        detail = (f'{info.brake:,} files would be removed. Nothing was changed. '
                  'Use Run Backup Now and explicitly allow removals for one run.'
                  if info.brake is not None else info.folder_warning or 'The copy did not run.')
        return Sourced(Kind.WARNING, run.source, now), detail
    if info.outcome is logs.Outcome.COMPLETED:
        return Sourced(Kind.COMPLETED, run.source, now), \
            (f"{result_title('completed', info.count('missing'))}. Not running. "
             f"The last backup finished {clock(when, now)}.")
    if info.outcome is logs.Outcome.STOPPED:
        return Sourced(Kind.STOPPED, run.source, now), \
            (f"Stopped {clock(when, now)}. A later run can carry on "
             "where it left off.")
    if info.outcome is logs.Outcome.FAILED:
        why = info.error_lines[-1] if info.error_lines else f"exit code {info.exit_code}"
        return Sourced(Kind.FAILED, run.source, now), \
            f"Not running. The last backup failed {clock(when, now)}: {why}"
    if info.outcome is logs.Outcome.UNAVAILABLE:
        if info.source_unavailable:
            return Sourced(Kind.SOURCE_UNAVAILABLE, run.source, now), \
                f'Source not available: {info.unavailable}. Connect or unlock the source drive.'
        if info.unavailable and info.unavailable.startswith("a different drive is mounted"):
            return Sourced(Kind.UNAVAILABLE, run.source, now), \
                f"Not running. At {clock(when, now)} {info.unavailable}, so nothing was exported."
        return Sourced(Kind.UNAVAILABLE, run.source, now), \
            (f"Not running. At {clock(when, now)} the export folder wasn't there "
             f"({info.unavailable}), so nothing was exported. The backup tries again every "
             "check; it logs this once a day.")
    return Sourced(Kind.INTERRUPTED, run.source, now), \
        (f"Not running. The last backup stopped without finishing; its log last grew "
         f"{clock(info.mtime, now)}.")


def outcome_kind(info: RunInfo, running_path: Optional[Path]) -> Kind:
    # A run's result for History: an unfinished log is Running only if it's the
    # one launchd is running now.
    if info.outcome is logs.Outcome.COMPLETED:
        return Kind.COMPLETED
    if info.outcome is logs.Outcome.STOPPED:
        return Kind.STOPPED
    if info.outcome is logs.Outcome.FAILED:
        return Kind.FAILED
    if info.outcome is logs.Outcome.UNAVAILABLE:
        return Kind.SOURCE_UNAVAILABLE if info.source_unavailable else Kind.UNAVAILABLE
    if info.outcome is logs.Outcome.WARNING:
        return Kind.WARNING
    return Kind.RUNNING if running_path == info.path else Kind.INTERRUPTED


# --- wording shared by `pbm status` and the dashboard ------------------------------

def missed_periods(s: BackupStatus, first_attempt: datetime | None, now: datetime) -> int:
    # Count closed periods only; the current period still has time to succeed.
    # With no marker, the first recorded attempt bounds what we can know.
    success = s.last_success.value
    anchor = success or first_attempt
    if anchor is None:
        return 0
    start = settings.period_start(anchor, s.schedule)
    current = settings.period_start(now, s.schedule)
    days = (current.date() - start.date()).days
    periods = days // (7 if s.schedule.frequency == 'weekly' else 1)
    return max(0, periods - (1 if success is not None else 0))


def backup_age(when: datetime, now: datetime, frequency: str) -> str:
    days = max(0, (now.date() - when.date()).days)
    if frequency == 'weekly':
        weeks = days // 7
        return f"{plural(weeks, 'week')} ago" if weeks else 'this week'
    return f"{plural(days, 'day')} ago" if days else 'today'


def success_text(s: BackupStatus, now: datetime, *, compact: bool = False) -> str:
    # A marker from before Phase 7 records only the day: no time is shown.
    success = s.last_success.value
    if success is None:
        return "none recorded"
    when = clock(success, now) if s.success_has_time and not compact else short_date(success, now)
    age = backup_age(success, now, s.schedule.frequency)
    day_only = '; the day only' if not s.success_has_time and not compact else ''
    return f"{when} ({age}{day_only})"


def skipped_text(s: BackupStatus) -> str:
    # Why checks this period stop at once.
    return ("This period's backup has succeeded: scheduled checks stop at once and write no log "
            f"until the next period begins ({s.schedule.schedule().lower()}).")

def minutes(seconds: float) -> str:
    whole = int(seconds // 60)
    if whole < 1:
        return plural(int(seconds), "second")
    if whole < 120:
        return plural(whole, "minute")
    if seconds < 2 * 86400:
        hours, rest = divmod(whole, 60)
        return plural(hours, "hour") + (f" {plural(rest, 'minute')}" if rest else "")
    return plural(int(seconds // 86400), "day")


def clock(when: Optional[datetime], now: Optional[datetime] = None) -> str:
    # "17:16" today, "8 Nov 17:16" otherwise.
    if when is None:
        return "unknown"
    now = now or datetime.now()
    return f"{when:%H:%M}" if when.date() == now.date() else f"{short_date(when, now)} {when:%H:%M}"


def ago(read_at: datetime, now: datetime) -> str:
    seconds = max(0.0, (now - read_at).total_seconds())
    return "just now" if seconds < 1.5 else f"{minutes(seconds)} ago"


def agent_text(agent: launchd.AgentState) -> str:
    if agent.loaded is None:
        return f"unknown ({agent.error or 'launchctl gave no answer'})"
    if not agent.loaded:
        return "not loaded"
    if agent.running:
        return f"loaded, running (pid {agent.pid})" if agent.pid else "loaded, running"
    return f"loaded, {agent.state}" if agent.state else "loaded, state unknown"


def interval_text(seconds: Optional[int]) -> str:
    if not seconds:
        return "unknown"
    if seconds % 60 == 0:
        return f"every {plural(seconds // 60, 'minute')}"
    return f"every {plural(seconds, 'second')}"


COUNT_KEYS = ("processed", "exported", "updated", "skipped", "missing", "error")
COUNT_TITLES = {"processed": "Processed", "exported": "Exported", "updated": "Updated",
                "skipped": "Skipped", "missing": "Missing", "error": "Errors",
                'copied': 'Copied', 'moved': 'Moved to Removed', 'removed': 'Deleted'}


def old_files_key(options: Options | None) -> str:
    if options and options.kind == 'folder' and not options.keep_removed:
        return 'removed'
    return 'moved'


def count_title(key: str, options: Options | None, *, lowercase: bool = False) -> str:
    if key == 'updated' and old_files_key(options) == 'removed':
        title = 'Overwritten'
    else:
        title = COUNT_TITLES[key]
    return title[0].lower() + title[1:] if lowercase else title


def retrying_text(sidecars: int) -> str:
    return f"Retrying after downloading {plural(sidecars, 'evicted sidecar')}"


def counts_text(info: RunInfo) -> str:
    if info.summary is None:
        return "no summary in the log"
    keys = ('copied', 'updated', old_files_key(info.options), 'skipped', 'error') \
        if info.folder else COUNT_KEYS
    return ", ".join(f"{count_title(k, info.options, lowercase=True)} {info.summary[k]:,}"
                     for k in keys if k in info.summary)


def describe(status: BackupStatus, now: Optional[datetime] = None) -> list[str]:
    # Lines for `pbm status`: what the dashboard shows, with each source.
    now = now or datetime.now()
    s = status
    title = (result_title("completed", s.run.value.count("missing"))
             if s.kind.value is Kind.COMPLETED and s.run else s.kind.value.title)
    lines = [f"Status:        {title}   [{s.kind.source}]"]
    if s.detail:
        lines.append(f"               {s.detail}")
    if s.progress:
        p = s.progress.value
        if p.retry is not None:
            lines.append(f"Progress:      {retrying_text(p.retry)}   [{s.progress.source}]")
        elif p.n is not None and p.total:
            lines.append(f"Progress:      {p.n:,} of {p.total:,} ({p.fraction:.1%})   "
                         f"[{s.progress.source}]")
        if p.current:
            lines.append(f"Current file:  {p.current}")
    if s.run:
        r = s.run.value
        lines.append(f"Newest log:    {r.path.name}, {r.size / 1e6:.1f} MB, last grew "
                     f"{ago(r.mtime, now)}")
        if r.options is not None:
            first, *rest = r.options.summary() or ["none recorded"]
            lines.append(f"Run settings:  {first}   [{r.path.name}]")
            lines += [f"               {line}" for line in rest]
        if s.progress:
            lines.append(f"Started:       {clock(r.started, now)}, "
                         f"elapsed {duration((now - r.started).total_seconds())}")
    if s.last_result:
        r = s.last_result.value
        kind = outcome_kind(r, None)
        when = r.finished or r.mtime
        lines.append(f"Last result:   {result_title(kind.value, r.count('missing'))}, "
                     f"{clock(when, now)}; {counts_text(r)}   "
                     f"[{s.last_result.source}]")
        if r.requested_text is not None:
            lines.append("               Started by Run Backup Now")
        if r.retry_text:
            lines.append(f"               {r.retry_text}")
    else:
        lines.append("Last result:   none yet")
    lines.append(f"Last success:  {success_text(s, now)}   [{s.last_success.source}]")
    if s.skipped_period:
        lines.append(f"               {skipped_text(s)}")
    lines.append(f"Job:           {agent_text(s.agent.value)}   [{s.agent.source}, "
                 f"{ago(s.agent.read_at, now)}]")
    a = s.agent.value
    if a.last_exit_text is not None:
        lines.append(f"Last exit:     {a.last_exit_text}")
    lines.append(f"Schedule:      {s.schedule.schedule()}; this period began "
                 f"{clock(s.period_start, now)}")
    lines.append(f"Checks:        {interval_text(s.interval.value)}   [{s.interval.source}]; "
                 "launchd doesn't say when the next check is")
    lines.append(f"Export folder: {s.destination}"
                 + ("" if s.destination_there is not False else "   (not there now)"))
    lines.append(f"Read:          {s.bytes_read:,} log bytes this refresh")
    lines.extend(f"Note:          {note}" for note in s.notes)
    if s.missing_warning:
        lines.append(f"Warning:       {s.missing_warning}")
    if config.ICLOUD_DRIVE in s.destination:
        lines.append("Exported files are written to iCloud Drive on this Mac; iCloud uploads "
                     "them on its own, which this app can't see.")
    return lines
