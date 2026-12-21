# Wording shared by the core and the window. No imports from the rest of
# pbm, so any module can use it.

from __future__ import annotations

from datetime import datetime
from typing import Optional


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def size_text(size: int) -> str:
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    if size >= 1e6:
        return f"{size / 1e6:.0f} MB"
    return f"{size / 1e3:.0f} KB"


def some(items: list[str], limit: int = 3) -> str:
    text = ", ".join(items[:limit])
    return text + (f" and {len(items) - limit} more" if len(items) > limit else "")


def duration(seconds: float) -> str:
    # "1:02:03" or "2:03".
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def error_text(exc: BaseException) -> str:
    return str(exc) or type(exc).__name__


def short_date(when: Optional[datetime], now: Optional[datetime] = None) -> str:
    # "8 Nov" (this year) or "8 Nov 2025", in local time; "" with no date.
    if when is None:
        return ""
    when = when.astimezone() if when.tzinfo else when
    now = now or datetime.now()
    return f"{when:%-d %b}" if when.year == now.year else f"{when:%-d %b %Y}"


def result_title(result: str, missing: int | None) -> str:
    if result == "completed" and missing:
        return f"Completed, {missing:,} missing"
    if result == "unavailable":
        return "Destination not available"
    if result == 'source_unavailable':
        return 'Source not available'
    return result.capitalize()


# Before a backup's first export: turning it on, or Run Backup Now while it's off.
FIRST_EXPORT = ("Its first export can take about a day and downloads any originals not on "
                "this Mac from iCloud.")
FIRST_COPY = ('Its first run copies the source folder and needs enough free space at the '
              'destination. Hidden files are included.')


def folder_retention_text(keep_removed: bool) -> str:
    if keep_removed:
        return 'Deleted and replaced files move into Removed and stay until you delete them.'
    return 'The backup permanently deletes removed files and overwrites edited files.'
