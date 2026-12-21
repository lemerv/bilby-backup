# One row per run, from the logs (the History tab). Each log is parsed whole
# once and cached by (path, size, mtime); only a log that changes is read
# again (docs/architecture.md, Reading logs).
#
# The run launchd is running now isn't parsed here: its row comes from the
# live state the status Monitor keeps (incremental), passed in as `live`.
# Any other log without a "Backup finished" line is Interrupted: only the
# newest log can be running.
#
# Parsing a big log (a first export's is tens of MB) takes a few seconds, so
# rows() parses for at most `budget` seconds a call; logs not reached yet are
# marked pending and read on the next call.

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Optional

from pbm import logs
from pbm.settings import Options

BUDGET = 0.5   # seconds of parsing per call

RUNNING, COMPLETED, FAILED, INTERRUPTED, PENDING, UNAVAILABLE, STOPPED = (
    "running", "completed", "failed", "interrupted", "pending", "unavailable", "stopped")


@dataclass(frozen=True)
class Row:
    path: Path
    started: datetime               # from the file name (sorting and display)
    began: datetime                 # the "Backup started:" line's time, else the file name's
    ended: Optional[datetime]       # the finish line's time; else when the log last grew
    result: str                     # RUNNING, COMPLETED, FAILED, INTERRUPTED, UNAVAILABLE, PENDING
    counts: dict[str, int]          # the Processed: summary; empty without one
    n: Optional[int]                # the last asset reached
    total: Optional[int]
    error_lines: int                # ERROR/Error lines in the log
    last_error: Optional[str]
    size: int
    complete: bool                  # every line was read
    options: Optional[Options] = None
    missing_warning: Optional[str] = None
    previous_missing: Optional[int] = None   # only when a rise is flagged
    retry_text: Optional[str] = None         # the first pass, when the script retried
    requested_text: Optional[str] = None     # Run Backup Now request time from this log
    folder: bool = False
    brake: int | None = None
    note: str | None = None
    source_unavailable: bool = False
    metadata: int | None = None

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def seconds(self) -> Optional[float]:
        if self.ended is None:
            return None
        # A finish before the start line's time (a clock change): the file name's start.
        began = self.began if self.began <= self.ended else self.started
        return max(0.0, (self.ended - began).total_seconds())

    def count(self, key: str) -> Optional[int]:
        return self.counts.get(key)


def row(run: logs.RunFile, state: logs.RunState, running: bool) -> Row:
    outcome = state.outcome
    if outcome is logs.Outcome.COMPLETED:
        result = COMPLETED
    elif outcome is logs.Outcome.STOPPED:
        result = STOPPED
    elif outcome is logs.Outcome.FAILED:
        result = FAILED
    elif outcome is logs.Outcome.UNAVAILABLE:
        result = UNAVAILABLE
    elif outcome is logs.Outcome.WARNING:
        result = 'warning'
    else:
        result = RUNNING if running else INTERRUPTED
    ended = state.finished or (None if running else run.mtime)
    return Row(path=run.path, started=run.started, began=state.started or run.started,
               ended=ended, result=result,
               counts=dict(state.summary or {}), n=state.n, total=state.total,
               error_lines=state.errors, last_error=state.error_lines[-1] if state.error_lines
               else None, size=run.size, complete=state.complete, options=state.options,
               retry_text=state.retry_text(), requested_text=state.requested_text,
               folder=state.folder_mode, brake=state.brake,
               source_unavailable=state.source_unavailable,
               metadata=state.metadata,
               note=state.folder_warning or (f'{state.brake:,} files would be removed; no copy ran.'
                                            if state.brake is not None else None))


def pending(run: logs.RunFile) -> Row:
    return Row(path=run.path, started=run.started, began=run.started, ended=None,
               result=PENDING, counts={}, n=None,
               total=None, error_lines=0, last_error=None, size=run.size, complete=False)


@dataclass
class History:
    cache: dict[Path, tuple[int, datetime, logs.RunState]] = field(default_factory=dict)
    parsed: int = 0      # logs parsed whole, in all (for tests)

    def rows(self, runs: list[logs.RunFile], running: Optional[Path] = None,
             live: Optional[logs.RunState] = None, budget: float = BUDGET) -> list[Row]:
        # Newest first. `running`: the log launchd is running now, whose
        # state is `live`.
        deadline = time.monotonic() + budget
        found: list[Row] = []
        for run in reversed(runs):
            if run.path == running and live is not None:
                found.append(row(run, live, True))
                continue
            cached = self.cache.get(run.path)
            if cached is not None and cached[:2] == (run.size, run.mtime):
                found.append(row(run, cached[2], False))
                continue
            if time.monotonic() > deadline:
                found.append(pending(run))
                continue
            state = logs.read_all(run.path)
            if state is None:
                found.append(pending(run))
                continue
            self.parsed += 1
            self.cache[run.path] = (run.size, run.mtime, state)
            found.append(row(run, state, False))
        known = {r.path for r in runs}
        for path in [p for p in self.cache if p not in known]:
            del self.cache[path]
        return missing_warnings(found)


def missing_warnings(rows: list[Row]) -> list[Row]:
    # Oldest to newest, using only cached rows. An unparsed row may be the
    # last finished run with a count: don't jump over it and invent a comparison.
    previous: Optional[Row] = None
    result = []
    for current in reversed(rows):
        warning = None
        previous_missing = None
        if current.result == PENDING:
            previous = None
        elif current.result in (COMPLETED, FAILED):
            before = previous.count("missing") if previous else None
            count = current.count("missing")
            if (current.options is not None and not current.options.missing_is_failure
                    and before is not None and count is not None and count > before):
                warning = (f"Missing files rose from {before:,} to {count:,} compared with "
                           f"the last finished run with a missing count "
                           f"({previous.name if previous else ''}).")
                previous_missing = before
            if count is not None:
                previous = current
        result.append(replace(current, missing_warning=warning, previous_missing=previous_missing))
    return list(reversed(result))
