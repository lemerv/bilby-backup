"""Shared run-file discovery and the log evidence used by the readers."""
from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

RUN_NAME = re.compile(r"^backup-(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-(\d\d)\.log$")
TAIL_BYTES = 256 * 1024
RETRY_TEXT = "Retrying after downloading "
# The script's copies of the export summaries, written just before its
# Backup finished: line, so they're always in the tail however long the
# clean-up list osxphotos printed after the summary (approved 2026-12-01).
FIRST_PASS_TEXT = "First pass summary: "
FINAL_TEXT = "Final summary: "

@dataclass(frozen=True)
class RunFile:
    path: Path
    started: datetime   # from the file name, local time
    size: int
    mtime: datetime
    inode: int

    @property
    def name(self) -> str:
        return self.path.name


def started_from_name(name: str) -> datetime | None:
    match = RUN_NAME.match(name)
    if not match:
        return None
    try:
        y, mo, d, h, mi, sec = (int(g) for g in match.groups())
        return datetime(y, mo, d, h, mi, sec)
    except ValueError:
        return None


def find_runs(folder: Path) -> list[RunFile]:
    # Oldest first. A missing or unreadable folder has no runs.
    runs = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return []
    for entry in entries:
        started = started_from_name(entry.name)
        if started is None:
            continue
        try:
            st = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                continue
        except OSError:
            continue
        runs.append(RunFile(Path(entry.path), started, st.st_size,
                            datetime.fromtimestamp(st.st_mtime), st.st_ino))
    runs.sort(key=lambda r: (r.started, r.name))
    return runs


# --- lines ----------------------------------------------------------------------------

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
BOLD = re.compile(r"\*\*")
BACKTICKS = re.compile(r"`([^`]*)`")
EMPHASIS = re.compile(r"(?<![\w])__(?=\S)|(?<=\S)__(?![\w])")


def plain(line: str) -> str:
    # The line for matching: no ANSI escapes, **bold**, `code` or __emphasis__
    # markers. (Underscores inside a name, like a__b.jpg, stay.)
    line = ANSI.sub("", line)
    line = BOLD.sub("", line)
    line = BACKTICKS.sub(r"\1", line)
    return EMPHASIS.sub("", line).strip()

STOPPED = re.compile(r"^Backup stopped:\s*(.+)$")

FINISHED = re.compile(r"^Backup finished:\s*(.*),\s*exit code:\s*(-?\d+)\s*$")

# At most 18 digits: a longer number is left out, never parsed or cut short.
PAIR = re.compile(r"([A-Za-z][A-Za-z ]*?):\s*(\d{1,18})(?!\d)")

RETRY = re.compile(r"^Retrying after downloading (\d+) evicted sidecars?$")


def summary_counts(line: str) -> dict[str, int]:
    # "Processed: 37 photos, exported: 40, updated EXIF data: 0" →
    # {"processed": 37, "exported": 40, "updated exif data": 0}
    return {key.strip().lower(): int(value) for key, value in PAIR.findall(line)}


def decode(data: bytes) -> list[str]:
    # Complete lines only: `data` ends at a newline or the caller has dropped
    # the rest. UTF-8 with replacement, so a bad byte never stops a read.
    text = data.decode("utf-8", errors="replace")
    return re.split(r'\r\n|\r|\n', text)[:-1] if text else []


def split_complete(data: bytes) -> tuple[bytes, bytes]:
    # (up to and including the last newline, the rest)
    cut = max(data.rfind(b"\n"), data.rfind(b"\r")) + 1
    return data[:cut], data[cut:]


def tail_lines(path: Path, size: int = TAIL_BYTES) -> tuple[list[str], int, int]:
    # (the last whole lines in about `size` bytes, the offset after the last
    # newline, the inode). A last line without its newline is left out.
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return [], 0, 0
            start = max(0, st.st_size - size)
            f.seek(start)
            data = f.read(st.st_size - start)
    except OSError:
        return [], 0, 0
    skip = data.find(b"\n") + 1 if start else 0
    body, _ = split_complete(data[skip:])
    return decode(body), start + skip + len(body), st.st_ino


def eligible_count(line: str) -> int:
    counts = summary_counts(line)
    return counts.get('processed', 0) if counts.get('error') == 0 else 0


def newest_finished(folder: Path) -> tuple[RunFile, int] | None:
    """Return the newest ended log and its eligible Photos count (zero if ineligible).

    The count comes only from the script's Final summary: line, which every
    run that publishes a clean-up list writes just before its finished line.
    """
    for run in reversed(find_runs(folder)):
        lines, _, _ = tail_lines(run.path)
        finished = False
        for raw in reversed(lines):
            line = plain(raw)
            if STOPPED.match(line):
                return run, 0
            if not finished:
                match = FINISHED.match(line)
                if match is not None:
                    if match[2] != '0':
                        return run, 0
                    finished = True
            elif line.startswith(FINAL_TEXT):
                return run, eligible_count(line[len(FINAL_TEXT):])
            elif line.startswith(('Processed:', FIRST_PASS_TEXT)) or RETRY.match(line):
                break   # the script wrote no final summary
        if finished:
            return run, 0
    return None
