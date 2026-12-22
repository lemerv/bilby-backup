# Reading the backup's logs (docs/backup-system.md, Log format; and
# docs/architecture.md, Reading logs). A reader: it reads files and returns
# what it found, and never raises for bad content.
#
# - find_runs: the backup-<time>.log files, oldest first.
# - parse_line: one line to an Event. ANSI escapes and Markdown markers are
#   stripped for matching only; the line itself is shown as written.
# - RunState: what a run's lines say, fed one Event at a time.
# - scan / read_all: a run's state from its head and tail (a big live log), or
#   from every line (a finished log, once, for History).
# - Follower: incremental reading from a saved offset. A shrunk or replaced
#   file starts again from 0; a last line without its newline is held back.

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import BinaryIO, Callable, Iterable, Iterator, Optional

from pbm import folder_log
from pbm.log_files import (FINAL_TEXT, FINISHED, FIRST_PASS_TEXT, RETRY, RETRY_TEXT, STOPPED,
                           TAIL_BYTES, decode, split_complete, summary_counts)
from pbm.log_files import RunFile as RunFile
from pbm.log_files import find_runs as find_runs
from pbm.log_files import plain as plain
from pbm.log_files import started_from_name as started_from_name
from pbm.log_files import tail_lines as tail_lines
from pbm.settings import Options, from_values
from pbm.text import plural

HEAD_BYTES = 64 * 1024
CHUNK = 1024 * 1024
MAX_ERRORS_KEPT = 50   # error lines a RunState keeps, for the dashboard


class Kind(Enum):
    STARTED = "started"
    REQUESTED = "requested"  # an explicit Run Backup Now request
    VERSION = "version"      # osxphotos version: 0.78.0
    SETTINGS = "settings"    # the effective options recorded by this run
    CHOSEN = "chosen"        # Album: <name>, after the Settings line
    UNAVAILABLE = "unavailable"   # Destination not available: <path> (Phase 7)
    TOTAL = "total"          # Exporting 64605 photos to …
    PROGRESS = "progress"    # Exporting <name> (<uuid>.<ext>) (n/total)
    EXPORTED = "exported"    # Exported <name> to <path>
    BLOCK = "block"          # Exporting edited version … (no progress counter)
    NEW = "new"
    UPDATED = "updated"
    SIDECAR = "sidecar"      # a write attempt, not yet a metadata update
    METADATA = "metadata"    # confirmed when the photo block closes
    MISSING = "missing"
    NOTE = "note"            # the script's other notes
    SUMMARY = "summary"      # Processed: 37 photos, exported: 40, …
    RETRY = "retry"          # Retrying after downloading n evicted sidecars
    FIRST_PASS = "first_pass"   # First pass summary: Processed: … (the script's copy)
    FINAL = "final"          # Final summary: Processed: … (the script's copy)
    ERROR = "error"
    WARNING = "warning"
    STOPPED = "stopped"
    FINISHED = "finished"    # Backup finished: <date>, exit code: n
    FOLDER_INVENTORY = 'folder_inventory'
    FOLDER_PREVIEW = 'folder_preview'
    FOLDER_COPY = 'folder_copy'
    FOLDER_FILE = 'folder_file'
    FOLDER_BYTES = 'folder_bytes'
    FOLDER_STATS = 'folder_stats'
    FOLDER_SUMMARY = 'folder_summary'
    FOLDER_WARNING = 'folder_warning'
    BRAKE = 'brake'
    SOURCE_UNAVAILABLE = 'source_unavailable'


@dataclass(frozen=True)
class Event:
    kind: Kind
    text: str = ""                       # the date text, file name or message
    n: Optional[int] = None              # progress: this asset; finished: the exit code
    total: Optional[int] = None
    uuid: str = ""
    counts: dict[str, int] = field(default_factory=dict)   # summary
    options: Optional[Options] = None
    export_line: str = ""    # unsplit: names and destinations can both contain " to "


REQUESTED = re.compile(r"^Requested: Run Backup Now at (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)$")
STARTED = re.compile(r"^Backup started:\s*(.*)$")
VERSION = re.compile(r"^osxphotos version:\s*(\S+)")
TOTAL = re.compile(r"^Exporting (\d+) (?:photos?|assets?|items?) to ")
# Read from the line's end: the name may hold spaces and brackets.
PROGRESS = re.compile(r"^Exporting (?P<name>.*) \((?P<uuid>[^()]*)\) "
                      r"\((?P<n>\d+)/(?P<total>\d+)\)$")
EXPORTED = re.compile(r"^Exported (?!new file |updated file )(?P<name>.+?) to (?P<to>.+)$")
ERROR = re.compile(r"^(?:ERROR|Error|error)\b|^Traceback \(most recent call last\)|"
                   r"^[A-Za-z_.]*(?:Error|Exception): |^osxphotos: error")
WARNING = re.compile(r"^(?:WARNING|Warning|warning)\b")
# The script's own lines, matched as written: a destination may hold anything
# plain() would strip. Older logs have only the first two keys.
SETTINGS = re.compile(r"^Settings: skip_shared_albums=(?P<skip_shared_albums>yes|no), "
                      r"missing_is_failure=(?P<missing_is_failure>yes|no)"
                      r"(?:, frequency=(?P<frequency>daily|weekly), "
                      r"weekday=(?P<weekday>mon|tue|wed|thu|fri|sat|sun), "
                      r"start_hour=(?P<start_hour>[0-9]|1[0-9]|2[0-3]))?"
                      # Phase 9: what's included and the metadata, then the counts.
                      r"(?:, raw_pairs=(?P<raw_pairs>both|raw|jpeg), "
                      r"live_videos=(?P<live_videos>yes|no), bursts=(?P<bursts>all|selected), "
                      r"edited=(?P<edited>both|original|edited), "
                      r"xmp_sidecar=(?P<xmp_sidecar>yes|no), "
                      r"album_keywords=(?P<album_keywords>yes|no), "
                      r"person_keywords=(?P<person_keywords>yes|no), "
                      r"cleanup=(?P<cleanup>yes|no), albums=(?P<albums>\d{1,4}))?"
                      r"(?:, paused_until=(?P<paused_until>resume|[0-9]{4}-[0-9]{2}-[0-9]{2} "
                      r"[0-9]{2}:[0-9]{2}))?"
                      r"(?:, destination=(?P<destination>/.*))?$")
# Each chosen album, on the lines after the Settings line.
CHOSEN = re.compile(r"^Album: (?P<name>.+)$")
UNAVAILABLE = re.compile(r"^Destination not available: "
                         r"((?:/|a different drive is mounted at /).*)$")
# Counts of work done, added across the two passes of a retried run (files the
# first pass exported are skipped by the second). The rest come from the last
# summary, which is the one the script judges the run by.
ADDED_ACROSS_PASSES = ("exported", "updated", "updated exif data", "touched date")


def parse_line(raw: str) -> Optional[Event]:
    folder = folder_log.parse(raw)
    if folder is not None:
        return Event(Kind[folder.kind], folder.text, folder.n, folder.total,
                     counts=folder.counts, options=folder.options)
    line = plain(raw)
    if not line:
        return None
    first = line[0]
    if first == "E":
        if line.startswith("Exporting "):
            if (m := PROGRESS.match(line)):
                return Event(Kind.PROGRESS, m.group("name"), int(m.group("n")),
                             int(m.group("total")), m.group("uuid"))
            if (m := TOTAL.match(line)):
                return Event(Kind.TOTAL, total=int(m.group(1)))
            return Event(Kind.BLOCK, line)
        if line.startswith("Exported "):
            for prefix, kind in (("Exported new file ", Kind.NEW),
                                 ("Exported updated file ", Kind.UPDATED)):
                if line.startswith(prefix):
                    return Event(kind, line[len(prefix):])
            m = EXPORTED.match(line)
            return Event(Kind.EXPORTED, m.group("name"), export_line=line) if m else None
    elif first == "B":
        if (m := STOPPED.match(line)):
            return Event(Kind.STOPPED, m.group(1).strip())
        if (m := FINISHED.match(line)):
            return Event(Kind.FINISHED, m.group(1).strip(), int(m.group(2)))
        if (m := STARTED.match(line)):
            return Event(Kind.STARTED, m.group(1).strip())
    elif first == "P" and line.startswith("Processed:"):
        return Event(Kind.SUMMARY, line, counts=summary_counts(line))
    elif first == "F":
        for prefix, kind in ((FINAL_TEXT, Kind.FINAL), (FIRST_PASS_TEXT, Kind.FIRST_PASS)):
            if line.startswith(prefix):
                summary = line[len(prefix):]
                if summary.startswith("Processed:"):
                    return Event(kind, summary, counts=summary_counts(summary))
    elif first == "o" and (m := VERSION.match(line)):
        return Event(Kind.VERSION, m.group(1))
    elif first == "S" and (m := SETTINGS.match(raw.rstrip("\r\n"))):
        found = {key: value for key, value in m.groupdict().items() if value is not None}
        return Event(Kind.SETTINGS, options=replace(from_values(found), recorded=tuple(found)))
    elif first == "A" and (m := CHOSEN.match(raw.rstrip("\r\n"))):
        return Event(Kind.CHOSEN, m.group("name"))
    elif first == "D" and (m := UNAVAILABLE.match(raw.rstrip("\r\n"))):
        return Event(Kind.UNAVAILABLE, m.group(1))
    elif first == "R":
        if (m := REQUESTED.match(line)):
            return Event(Kind.REQUESTED, m.group(1))
        if (m := RETRY.match(line)):
            return Event(Kind.RETRY, line, n=int(m.group(1)))
    if WARNING.match(line):
        return Event(Kind.WARNING, line)
    if ERROR.match(line):
        return Event(Kind.ERROR, line)
    if line.startswith("Writing XMP sidecar ") and line.endswith(".xmp"):
        return Event(Kind.SIDECAR, line[len("Writing XMP sidecar "):-4])
    if line.startswith("Skipping missing "):
        return Event(Kind.MISSING, line)
    if line.startswith(("Backup: ", "Downloaded evicted sidecar: ", "Tidied: ")):
        return Event(Kind.NOTE, line)
    return None


class Level(Enum):
    ERROR = "error"
    WARNING = "warning"


def level(raw: str) -> Optional[Level]:
    # For the log viewer's colours and its errors-only filter. The "export
    # database … different directory" line, in every run, is a warning.
    event = parse_line(raw)
    if event is None:
        return None
    if event.kind is Kind.ERROR:
        return Level.ERROR
    if event.kind is Kind.WARNING:
        return Level.WARNING
    if event.kind is Kind.FINISHED and event.n:
        return Level.ERROR
    if event.kind is Kind.SUMMARY and (event.counts.get("missing") or event.counts.get("error")):
        return Level.ERROR
    return None


@dataclass
class Classifier:
    # Emit (line number, kind) in order. Only a candidate sidecar and the
    # following few lines wait for the block to close. EOF is not a boundary:
    # a live/unfinished block can still report an error on the next read.
    number: int = 0
    active: bool = False
    exported: list[str] = field(default_factory=list)
    pending: list[tuple[int, Kind | None]] = field(default_factory=list)

    def feed(self, event: Event | None) -> list[tuple[int, Kind | None]]:
        self.number += 1
        kind = event.kind if event else None
        ready = []
        if kind in (Kind.BLOCK, Kind.PROGRESS, Kind.TOTAL, Kind.SUMMARY, Kind.RETRY,
                    Kind.STARTED, Kind.STOPPED, Kind.FINISHED):
            ready, self.pending = self.pending, []
            self.exported = []
            self.active = kind in (Kind.BLOCK, Kind.PROGRESS)
        if event is not None:
            if kind is Kind.EXPORTED and self.active:
                self.exported.append(event.export_line)
            elif kind is Kind.SIDECAR and self.active and not any(
                    line.endswith(" to " + event.text) for line in self.exported):
                kind = Kind.METADATA
            elif kind is Kind.ERROR and event.text.startswith("Error exporting photo"):
                ready += [(n, Kind.SIDECAR if k is Kind.METADATA else k)
                          for n, k in self.pending]
                self.pending = []
        current = (self.number, kind)
        if self.pending or kind is Kind.METADATA:
            self.pending.append(current)
        else:
            ready.append(current)
        return ready


class Show(Enum):
    EVERYTHING = "Everything"
    CHANGES = "Changes only"
    NEW = "New photos"
    UPDATED = "Updated photos"
    METADATA = "Metadata updates"
    MISSING = "Missing items"
    ERRORS = "Errors and warnings"

    def accepts(self, line: str, kind: Kind | None) -> bool:
        if self is Show.EVERYTHING:
            return True
        if self is Show.ERRORS:
            return level(line) is not None
        if self is Show.CHANGES:
            return kind in (Kind.NEW, Kind.UPDATED, Kind.METADATA, Kind.MISSING,
                            Kind.ERROR, Kind.WARNING, Kind.STARTED, Kind.REQUESTED,
                            Kind.SETTINGS, Kind.CHOSEN, Kind.SUMMARY, Kind.FINISHED,
                            Kind.STOPPED, Kind.RETRY, Kind.UNAVAILABLE, Kind.NOTE)
        return kind is {Show.NEW: Kind.NEW, Show.UPDATED: Kind.UPDATED,
                        Show.METADATA: Kind.METADATA, Show.MISSING: Kind.MISSING}[self]


# --- dates as `date` prints them --------------------------------------------------

MONTHS = {m: i for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), start=1)}
DATE_TEXT = re.compile(r"^\w{3}\s+(\w{3})\s+(\d{1,2})\s+(\d\d):(\d\d):(\d\d)(?:\s+\S+)?\s+(\d{4})$")


def date_from_text(text: str) -> Optional[datetime]:
    # "Sun Nov  8 17:16:02 AEDT 2026" → local time, the zone's name ignored
    # (the Mac's own zone wrote it). None for anything else.
    m = DATE_TEXT.match(text.strip())
    if not m or m.group(1) not in MONTHS:
        return None
    try:
        return datetime(int(m.group(6)), MONTHS[m.group(1)], int(m.group(2)),
                        int(m.group(3)), int(m.group(4)), int(m.group(5)))
    except ValueError:
        return None


# --- a run's state ----------------------------------------------------------------

class Outcome(Enum):
    # What the log alone shows. Whether an unfinished run is Running or
    # Interrupted needs launchd too (pbm.status, pbm.history).
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"
    UNFINISHED = "unfinished"
    UNAVAILABLE = "unavailable"   # the destination wasn't there: nothing exported, no marker
    WARNING = 'warning'           # removal brake or an existing archive minute


@dataclass
class RunState:
    started_text: Optional[str] = None     # as the log wrote it
    requested_text: Optional[str] = None   # readable request time; only from this log
    version: Optional[str] = None          # osxphotos's
    options: Optional[Options] = None      # only from this log; old logs stay unknown
    total: Optional[int] = None
    n: Optional[int] = None                # the asset being exported (not the count done)
    current: Optional[str] = None          # its name
    exported_lines: int = 0
    summary: Optional[dict[str, int]] = None
    stopped_text: Optional[str] = None
    finished_text: Optional[str] = None
    exit_code: Optional[int] = None
    errors: int = 0                        # error lines read
    warnings: int = 0
    error_lines: list[str] = field(default_factory=list)   # the last MAX_ERRORS_KEPT
    lines: int = 0                         # lines read
    complete: bool = True                  # False: only the head and tail were read
    # A retried run (the script downloaded evicted sidecars and ran the export
    # again): how many it downloaded, and the first pass's summary and error
    # count. From the retry line on, summary and errors are the second pass's;
    # n and total stay where the first pass got to, so progress never goes back.
    retry: Optional[int] = None
    first_summary: Optional[dict[str, int]] = None
    first_errors: int = 0
    unavailable: Optional[str] = None      # Destination not available: the folder (Phase 7)
    source_unavailable: bool = False
    folder_mode: bool = False
    copying: bool = False
    current_bytes: int | None = None
    current_size: int | None = None
    brake: int | None = None
    brake_limit: int | None = None    # the stop's percent; older logs lack it
    folder_warning: str | None = None
    folder_stats: dict[str, int] = field(default_factory=dict)
    metadata: int = 0
    classifier: Classifier = field(default_factory=Classifier, repr=False)

    def feed(self, event: Optional[Event]) -> None:
        self.lines += 1
        self.metadata += sum(kind is Kind.METADATA for _, kind in self.classifier.feed(event))
        if event is None:
            return
        kind = event.kind
        if kind.name.startswith('FOLDER_') or kind in (Kind.BRAKE, Kind.SOURCE_UNAVAILABLE):
            self.folder_mode = True
        if kind is Kind.FOLDER_INVENTORY:
            self.folder_stats.update(event.counts)
        elif kind is Kind.FOLDER_PREVIEW:
            self.total = event.counts.get('transfers')
        elif kind is Kind.FOLDER_COPY:
            self.copying, self.n, self.current_bytes = True, 0, 0
        elif kind is Kind.FOLDER_FILE:
            if (self.copying or self.options is None) and event.counts.get('transfer'):
                self.current, self.current_size, self.current_bytes = event.text, event.n, 0
        elif kind is Kind.FOLDER_BYTES:
            if self.copying or self.options is None:
                self.current_bytes = event.n
                if 'completed' in event.counts:
                    self.n = event.counts['completed']
        elif kind is Kind.FOLDER_STATS:
            if not self.copying and self.options is not None:
                return  # preview statistics describe a plan, not completed work
            self.folder_stats.update(event.counts)
            if 'transferred' in self.folder_stats:
                transferred = self.folder_stats['transferred']
                copied = self.folder_stats.get('copied', 0)
                updated = max(0, transferred - copied)
                removed = self.folder_stats.get('removed', 0)
                skipped = max(0, self.folder_stats.get('source', 0) - transferred)
                self.summary = dict(copied=copied, updated=updated, removed=removed,
                                    moved=removed + updated,
                                    skipped=skipped, error=self.errors)
        elif kind is Kind.FOLDER_SUMMARY:
            self.summary = dict(event.counts)
            self.summary['moved'] = self.summary.get('removed', 0) + self.summary.get('updated', 0)
            if 'source' in self.folder_stats:
                self.summary['processed'] = self.folder_stats['source']
        elif kind is Kind.BRAKE:
            self.brake = event.counts.get('removals')
            self.brake_limit = event.counts.get('limit')
        elif kind is Kind.FOLDER_WARNING:
            self.folder_warning = event.text
        elif kind is Kind.SOURCE_UNAVAILABLE:
            self.unavailable, self.source_unavailable = event.text, True
        if kind is Kind.PROGRESS:
            if self.retry is None:
                self.n, self.total = event.n, event.total
            self.current = event.text
        elif kind is Kind.EXPORTED:
            self.exported_lines += 1
        elif kind is Kind.TOTAL:
            if self.retry is None:
                self.total = event.total
        elif kind is Kind.RETRY:
            self.retry = event.n
            self.first_summary, self.summary = self.summary, None
            self.first_errors, self.errors = self.errors, 0
            self.error_lines = []
            self.current = None
        elif kind is Kind.STARTED:
            self.started_text = event.text
        elif kind is Kind.REQUESTED:
            self.requested_text = event.text
        elif kind is Kind.VERSION:
            self.version = event.text
        elif kind is Kind.SETTINGS:
            self.options = event.options
            self.folder_mode = event.options is not None and event.options.kind == 'folder'
        elif kind is Kind.CHOSEN and self.options is not None and self.summary is None \
                and self.total is None:
            # Only the lines straight after the Settings line, never osxphotos's own.
            self.options = replace(self.options, albums=(*self.options.albums, event.text))
        elif kind is Kind.UNAVAILABLE:
            self.unavailable = event.text
        elif kind is Kind.SUMMARY:
            self.summary = dict(event.counts)
            if self.retry is not None and self.first_summary:
                for key in ADDED_ACROSS_PASSES:
                    if key in self.summary and key in self.first_summary:
                        self.summary[key] += self.first_summary[key]
        elif kind is Kind.FIRST_PASS:
            self.first_summary = dict(event.counts)
        elif kind is Kind.FINAL:
            # The script's own copies, just before its finished line: they
            # settle the summary even if the head-and-tail read missed a pass.
            self.summary = dict(event.counts)
            if self.first_summary:
                for key in ADDED_ACROSS_PASSES:
                    if key in self.summary and key in self.first_summary:
                        self.summary[key] += self.first_summary[key]
        elif kind is Kind.STOPPED:
            self.stopped_text = event.text
        elif kind is Kind.FINISHED:
            self.finished_text, self.exit_code = event.text, event.n
        elif kind is Kind.ERROR:
            self.errors += 1
            self.error_lines.append(event.text)
            del self.error_lines[:-MAX_ERRORS_KEPT]
            if self.folder_mode and self.summary is not None:
                self.summary['error'] = self.errors
        elif kind is Kind.WARNING:
            self.warnings += 1

    def feed_lines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.feed(parse_line(line))

    @property
    def outcome(self) -> Outcome:
        if self.stopped_text is not None:
            return Outcome.STOPPED
        if self.exit_code is None:
            return Outcome.UNFINISHED
        if self.exit_code == 0 and (self.brake is not None or self.folder_warning is not None):
            return Outcome.WARNING
        if self.exit_code == 0 and self.unavailable is not None:
            return Outcome.UNAVAILABLE
        return Outcome.COMPLETED if self.exit_code == 0 else Outcome.FAILED

    @property
    def finished(self) -> Optional[datetime]:
        text = self.stopped_text or self.finished_text
        return date_from_text(text) if text else None

    @property
    def started(self) -> Optional[datetime]:
        return date_from_text(self.started_text) if self.started_text else None

    def fraction(self) -> Optional[float]:
        if self.n is None or not self.total:
            return None
        return min(1.0, max(0.0, self.n / self.total))

    def retry_text(self) -> Optional[str]:
        # "First pass: 13 errors; retried after downloading 13 evicted sidecars."
        if self.retry is None:
            return None
        return retry_text(self.retry, self.first_summary, self.first_errors)


def retry_text(retry: int, first_summary: Optional[dict[str, int]], first_errors: int) -> str:
    errors = first_summary.get("error") if first_summary else None
    errors = first_errors if errors is None else errors
    return (f"First pass: {plural(errors, 'error')}; retried after downloading "
            f"{plural(retry, 'evicted sidecar')}.")


# --- reading bytes -------------------------------------------------------------------

@dataclass
class Scan:
    state: RunState
    follower: "Follower"     # positioned after the last complete line read
    bytes_read: int


def scan(path: Path, head: int = HEAD_BYTES, tail: int = TAIL_BYTES) -> Optional[Scan]:
    # A run's state from its first `head` and last `tail` bytes (all of it if
    # small), and a Follower to carry on from the end. None if unreadable.
    try:
        with path.open("rb") as f:
            st = os.fstat(f.fileno())
            size = st.st_size
            if size <= head + tail:
                data = f.read(size)
                lines, rest = split_complete(data)
                state = RunState()
                state.feed_lines(decode(lines))
                return Scan(state, Follower(path, st.st_ino, len(data), rest), len(data))
            first = f.read(head)
            f.seek(size - tail)
            last = f.read(tail)
            # The head's last whole line ends at head_end; the tail begins
            # mid-line, and its first whole line starts `skip` bytes in.
            head_end = len(split_complete(first)[0])
            skip = last.find(b"\n") + 1
            # A retried run's retry line, and the first pass's summary and
            # errors just before it, can fall between them.
            middle = retry_window(f, head_end, size - tail + skip, size)
    except OSError:
        return None
    state = RunState(complete=False)
    state.feed_lines(decode(first[:head_end]))
    if middle:
        state.classifier = Classifier()  # no block context across an unread gap
        state.feed_lines(decode(middle))
    body, rest = split_complete(last[skip:])
    state.classifier = Classifier()
    state.feed_lines(decode(body))
    return Scan(state, Follower(path, st.st_ino, size, rest), len(first) + len(last))


RETRY_WINDOW = 256 * 1024   # bytes before the retry line: the first summary, downloads


def retry_window(f: BinaryIO, start: int, end: int, size: int,
                 window: int = RETRY_WINDOW) -> bytes:
    # The whole lines in [start, end) from up to `window` bytes before the
    # retry line through it, if one starts in [start, size); else b"". `start`
    # and `end` are line starts: the head's lines end at one, the tail's begin
    # at the other, so nothing is returned twice. A retry line in the tail
    # still brings the first pass's lines just before the tail. Reads the gap
    # once (bytes, no decoding): a few ms for a few MB. Lines end in LF: none
    # of the 176 real logs had a bare CR (checked 2026-12-01).
    needle = b"\n" + RETRY_TEXT.encode()
    offset = max(0, start - 1)   # the newline that ends the head's last line
    f.seek(offset)
    carry = b""
    found = -1
    while offset < size:
        data = f.read(min(CHUNK, size - offset))
        if not data:
            break
        at = (carry + data).find(needle)
        if at >= 0:
            found = offset - len(carry) + at + 1   # where the retry line starts
            break
        offset += len(data)
        carry = data[-(len(needle) - 1):]
    if found < start:
        return b""
    begin = max(start, found - window)
    if begin >= end:
        return b""   # the tail has the retry line and the lines before it
    # From the byte before `begin`, so a window that starts on a line start
    # keeps that line: the first newline found is the one before it.
    f.seek(begin - 1 if begin > start else begin)
    data = f.read(end - f.tell())
    if begin > start:
        data = data[data.find(b"\n") + 1:]
    if found >= end:
        return data
    line_end = data.find(b"\n", found - (end - len(data)))
    return data[:line_end + 1] if line_end >= 0 else b""


def read_all(path: Path) -> Optional[RunState]:
    # Every line, streamed in chunks (for History: once per log, cached).
    state = RunState()
    try:
        for lines in Follower(path).chunks():
            state.feed_lines(lines)
    except OSError:
        return None
    return state


def head_lines(path: Path, size: int = HEAD_BYTES) -> list[str]:
    try:
        with path.open("rb") as f:
            data = f.read(size)
    except OSError:
        return []
    complete, rest = split_complete(data)
    return decode(complete) + ([rest.decode("utf-8", errors="replace")]
                               if rest and len(data) < size else [])


def matching(path: Path, keep: Callable[[str], bool],
             limit: int, show: Show = Show.EVERYTHING
             ) -> tuple[list[tuple[int, str]], int, int, "Follower"]:
    # Lines that `keep` accepts, with their line numbers (from 1), at most
    # `limit` (the last ones). Returns (found, how many matched in all, lines
    # read, a Follower to carry on from). For search and errors-only.
    found: list[tuple[int, str]] = []
    follower = Follower(path)
    try:
        for lines in follower.chunks():
            found.extend(follower.select(lines, keep, show))
            if len(found) > limit * 2:
                del found[:-limit]
    except OSError:
        return [], 0, 0, Follower(path)
    return found[-limit:], follower.matches, follower.classifier.number, follower


@dataclass
class Read:
    lines: list[str]
    bytes_read: int
    reset: bool          # the file shrank or was replaced: start again from these lines
    missing: bool = False


@dataclass
class Follower:
    # Where reading a log got to. read() returns the whole lines added since.
    path: Path
    inode: Optional[int] = None
    offset: int = 0
    partial: bytes = b""   # a last line still without its newline
    classifier: Classifier = field(default_factory=Classifier, repr=False)
    held: dict[int, str] = field(default_factory=dict, repr=False)
    matches: int = 0

    def select(self, lines: Iterable[str], keep: Callable[[str], bool],
               show: Show = Show.EVERYTHING) -> list[tuple[int, str]]:
        found = []
        for line in lines:
            ready: list[tuple[int, Kind | None]]
            if show in (Show.EVERYTHING, Show.ERRORS):
                self.classifier.number += 1
                ready = [(self.classifier.number, None)]
            else:
                ready = self.classifier.feed(parse_line(line))
            self.held[self.classifier.number] = line
            for number, kind in ready:
                raw = self.held.pop(number)
                if show.accepts(raw, kind) and keep(raw):
                    found.append((number, raw))
        self.matches += len(found)
        return found

    def read(self, limit: Optional[int] = None) -> Read:
        # At most `limit` new bytes (the rest next time).
        try:
            with self.path.open("rb") as f:
                st = os.fstat(f.fileno())
                reset = False
                if (self.inode is not None and st.st_ino != self.inode) or st.st_size < self.offset:
                    self.offset, self.partial, reset = 0, b"", True
                    self.classifier, self.held, self.matches = Classifier(), {}, 0
                self.inode = st.st_ino
                if st.st_size == self.offset:
                    return Read([], 0, reset)
                f.seek(self.offset)
                want = st.st_size - self.offset
                data = f.read(want if limit is None else min(want, limit))
        except FileNotFoundError:
            return Read([], 0, False, missing=True)
        except OSError:
            return Read([], 0, False)
        self.offset += len(data)
        complete, self.partial = split_complete(self.partial + data)
        return Read(decode(complete), len(data), reset)

    def chunks(self) -> Iterator[list[str]]:
        # The whole file from the offset, CHUNK bytes at a time (raises OSError).
        with self.path.open("rb") as f:
            self.inode = os.fstat(f.fileno()).st_ino
            f.seek(self.offset)
            while data := f.read(CHUNK):
                self.offset += len(data)
                complete, self.partial = split_complete(self.partial + data)
                yield decode(complete)
