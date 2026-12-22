# The success marker (docs/backup-system.md, The script): one line, written by
# the script only on success. Since Phase 7 it holds when the successful run
# started, "YYYY-MM-DD HH:MM"; before then only the day, "YYYY-MM-DD", which
# counts from that day's 00:00 (as the script reads it). While it's within the
# current period, the script exits at once and writes no log. A reader:
# never written here.

from __future__ import annotations

import re
import stat
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

MAX_BYTES = 256
# Exactly the two forms the script accepts, on its first line as `head -n 1`
# gives it (no trimming: a stray space or CR makes it no marker, there too).
FORMAT = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})(?: ([0-9]{2}:[0-9]{2}))?")


@dataclass(frozen=True)
class Marker:
    path: Path
    exists: bool
    at: Optional[datetime] = None   # None: missing, empty or not a marker
    text: str = ""                  # what the file holds, trimmed
    error: Optional[str] = None
    read_at: datetime = field(default_factory=datetime.now)

    @property
    def day(self) -> Optional[date]:
        return self.at.date() if self.at else None

    has_time: bool = False          # False: written before Phase 7 (a day only)
    # "YYYY-MM-DD HH:MM" as the script compares it, as text: a well-formed
    # but impossible date (2026-13-40) still counts there, so it does here.
    stamp: Optional[str] = None

    def covers(self, period_start: datetime) -> bool:
        # A success in this period: the script would skip.
        return self.stamp is not None and self.stamp >= f"{period_start:%Y-%m-%d %H:%M}"


def parse(first_line: str) -> tuple[Optional[str], Optional[datetime], bool]:
    # (stamp, when if it's a real date, whether it had a time)
    m = FORMAT.fullmatch(first_line)
    if not m:
        return None, None, False
    stamp = f"{m.group(1)} {m.group(2) or '00:00'}"
    try:
        at: Optional[datetime] = datetime.fromisoformat(stamp)
    except ValueError:
        at = None
    return stamp, at, bool(m.group(2))


def read(path: Path) -> Marker:
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_BYTES)
    except FileNotFoundError:
        return Marker(path, exists=False)
    except OSError as exc:
        return Marker(path, exists=True, error=exc.strerror or str(exc))
    text = raw.decode("utf-8", errors="replace")
    stamp, at, has_time = parse(text.split("\n")[0])
    return Marker(path, exists=True, at=at, has_time=has_time, stamp=stamp, text=text.strip())


# Failed attempts (docs/backup-system.md, Retries after a failed run): the
# script adds each finished failed run's start, "YYYY-MM-DD HH:MM", one a line,
# keeping only its period's. Counted exactly as the script counts them: whole,
# well-formed lines among the first 20; a symlink or unreadable file is none.
FAILURE_LINE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}")
FAILURE_LINES = 20
FAILURE_BYTES = 64 * 1024


def failures(path: Path, period_start: datetime) -> int:
    try:
        if path.is_symlink() or not path.is_file():
            return 0
        with path.open("rb") as f:
            raw = f.read(FAILURE_BYTES)
    except OSError:
        return 0
    # The text after the last newline is a cut-off line, which `read` skips.
    lines = raw.decode("utf-8", errors="replace").split("\n")[:-1][:FAILURE_LINES]
    start = f"{period_start:%Y-%m-%d %H:%M}"
    return sum(1 for line in lines if FAILURE_LINE.fullmatch(line) and line >= start)


# When the schedule last checked (config.LAST_CHECK): the launcher touches an
# empty file each time launchd starts it, whether or not a backup follows.
# None when it isn't there, or isn't a regular file.
def last_check(path: Path) -> Optional[datetime]:
    try:
        found = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(found.st_mode):
        return None
    return datetime.fromtimestamp(found.st_mtime)
