"""The backup's options and schedule, and their file: the app's settings write.

Foundation: config owns the path; logs share Options without reading this file.
Unknown lines survive saves byte for byte. Values are data, never shell code:
the script parses the same keys with the same rules (tests/test_backup_script.py).
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Optional

from pbm.config import ICLOUD_DRIVE, Backup, Config, backup_paths
from pbm.core import PbmError

FREQUENCIES = ("daily", "weekly")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
KEYS = ("skip_shared_albums", "missing_is_failure", "frequency", "weekday", "start_hour",
        "destination")
PAUSE_KEYS = ("paused_until",)
PAUSE_CHOICES = ("1 hour", "Until tomorrow", "1 week", "Until I resume")
PAUSE_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}\Z")
BACKUP_KEYS = ("name", "enabled", "removed", "volume_uuid")
FOLDER_KEYS = ("kind", "source", "source_uuid")
# The removal stop (user, 2026-12-22): with keep_removed=no, a run that would
# delete more than this share of the backup's files stops and asks. 5–95% in
# steps of 5, or never. With keep_removed=yes it never stops: Removed keeps them.
KEEP_REMOVED_KEYS = ("keep_removed", "removal_stop")
REMOVAL_STOPS: tuple[Optional[int], ...] = (*range(5, 100, 5), None)
YES_NO = ("skip_shared_albums", "missing_is_failure")
# Phase 9: what's included and the sidecar metadata, in the Settings line's order.
CHOICES = {"raw_pairs": ("both", "raw", "jpeg"), "bursts": ("all", "selected"),
           "edited": ("both", "original", "edited")}
SWITCHES = ("live_videos", "xmp_sidecar", "album_keywords", "person_keywords", "cleanup")
SELECTION_KEYS = ("raw_pairs", "live_videos", "bursts", "edited", "xmp_sidecar",
                  "album_keywords", "person_keywords", "cleanup")
# Repeatable: one line per album ("Folder/Album" for an album in a folder). No
# folder= key: osxphotos applies --album and --folder in turn, so a photo would
# have to match both, never either.
LIST_KEYS = ("album",)
MAX_ALBUMS = 50
# 0 to 23 without a leading zero: Bash reads 08 as a bad octal number.
HOUR = re.compile(r"^(?:[0-9]|1[0-9]|2[0-3])$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def destination_problem(value: str) -> Optional[str]:
    # An absolute folder path, written plainly: the script checks the same.
    if not value.startswith("/") or value == "/":
        return "must be an absolute path to a folder"
    if value.endswith("/") or "//" in value:
        return "must not end with / or contain //"
    if any(part in (".", "..") for part in value.split("/")):
        return "must not contain . or .. folders"
    if CONTROL.search(value):
        return "must not contain control characters"
    return None


def folder_text(path: str) -> str:
    # A folder as a person reads it: "iCloud Drive › # Pictures › Export",
    # "Backup Drive › Photos" (under /Volumes), otherwise the path itself.
    cloud = ICLOUD_DRIVE.rstrip("/")
    if cloud in path:
        rest = path.split(cloud, 1)[1].strip("/")
        return " › ".join(["iCloud Drive", *filter(None, rest.split("/"))])
    if path.startswith("/Volumes/") and len(path) > len("/Volumes/"):
        return " › ".join(path[len("/Volumes/"):].split("/"))
    return path


def album_problem(value: str) -> Optional[str]:
    if not value.strip():
        return "must not be empty"
    if len(value) > 255:
        return "must be at most 255 characters"
    if any(unicodedata.category(char) in ("Cc", "Cs") for char in value):
        return "must not contain control characters"
    return None


def valid(key: str, value: str) -> bool:
    if key == "paused_until":
        return value == "resume" or pause_time(value) is not None
    if key in LIST_KEYS:
        return album_problem(value) is None
    if key in CHOICES:
        return value in CHOICES[key]
    if key in SWITCHES:
        return value in ("yes", "no")
    if key in ("enabled", "removed", "keep_removed"):
        return value in ("yes", "no")
    if key == "removal_stop":
        return value in (removal_stop_text(stop) for stop in REMOVAL_STOPS)
    if key == "name":
        return bool(value.strip()) and len(value) <= 60 and all(
            unicodedata.category(char) not in ("Cc", "Cs") for char in value)
    if key == "kind":
        return value in ("photos", "folder")
    if key == "source":
        return not value or destination_problem(value) is None
    if key in ("volume_uuid", "source_uuid"):
        return not value or re.fullmatch(r"[A-Za-z0-9-]{1,80}", value) is not None
    if key in YES_NO:
        return value in ("yes", "no")
    if key == "frequency":
        return value in FREQUENCIES
    if key == "weekday":
        return value in WEEKDAYS
    if key == "start_hour":
        return bool(HOUR.match(value))
    if key == "destination":
        return destination_problem(value) is None
    return False


@dataclass(frozen=True)
class Options:
    skip_shared_albums: bool = True
    missing_is_failure: bool = True
    frequency: str = "daily"
    weekday: str = "sun"
    start_hour: int = 0
    destination: Optional[str] = None     # None: the script's built-in DEST
    # From a log: the keys its Settings line recorded (older logs lack the
    # schedule and destination). None: all of them.
    recorded: Optional[tuple[str, ...]] = field(default=None, compare=False)
    name: str = "iCloud Drive"
    enabled: bool = True
    removed: bool = False
    volume_uuid: str = ""
    kind: str = "photos"
    source: str = ""
    source_uuid: str = ""
    keep_removed: bool = True
    removal_stop: Optional[int] = 10     # percent; None: never stops
    # Phase 9. Defaults are the behaviour before it, so nothing changes until chosen.
    raw_pairs: str = "both"
    live_videos: bool = True
    bursts: str = "all"
    edited: str = "both"
    xmp_sidecar: bool = True
    album_keywords: bool = True
    person_keywords: bool = True
    cleanup: bool = False
    paused_until: Optional[str] = None
    albums: tuple[str, ...] = ()     # none: the whole library

    def values(self) -> dict[str, str]:
        # The Settings line's keys in its order; albums as a count.
        if self.kind == "folder":
            values = dict(kind=self.kind, source=self.source, source_uuid=self.source_uuid,
                          frequency=self.frequency, weekday=self.weekday,
                          start_hour=str(self.start_hour),
                          keep_removed="yes" if self.keep_removed else "no",
                          removal_stop=removal_stop_text(self.removal_stop))
            if self.paused_until is not None:
                values['paused_until'] = self.paused_until
            if self.destination is not None:
                values['destination'] = self.destination
            return values
        found = {key: "yes" if getattr(self, key) else "no" for key in YES_NO}
        found.update(frequency=self.frequency, weekday=self.weekday,
                     start_hour=str(self.start_hour))
        found.update({key: (("yes" if getattr(self, key) else "no") if key in SWITCHES
                            else getattr(self, key)) for key in SELECTION_KEYS})
        found.update(albums=str(len(self.albums)))
        if self.paused_until is not None:
            found["paused_until"] = self.paused_until
        if self.destination is not None:
            found["destination"] = self.destination
        return found

    def describe(self) -> str:
        values = self.values()
        keys = self.recorded if self.recorded is not None else tuple(values)
        return ", ".join(f"{key}={values[key]}" for key in keys if key in values)

    def summary_parts(self) -> tuple[list[str], Optional[str], Optional[str]]:
        """Recorded option lines, schedule and folder name, each defined once.

        Missing categories stay absent: current settings never fill gaps in a log.
        The folder name has no sentence prefix, so a labelled fact can use it too.
        """
        keys = self.recorded if self.recorded is not None else tuple(self.values())
        lines = []
        if self.kind == 'folder':
            lines.append('Folder: ' + folder_text(self.source))
            if "keep_removed" in keys:
                lines.append("Deleted and replaced files kept in Removed" if self.keep_removed
                             else "Exact mirror. Edits overwrite the backup copy.")
            if "removal_stop" in keys and not self.keep_removed:
                lines.append("Never stops before deleting" if self.removal_stop is None else
                             f"Stops and asks when more than {self.removal_stop}% of the "
                             "files are gone")
        if "skip_shared_albums" in keys:
            lines.append("Shared albums " + ("skipped" if self.skip_shared_albums
                                             else "included"))
        if "missing_is_failure" in keys:
            lines.append("Missing items " + ("fail the run" if self.missing_is_failure
                                             else "don't fail the run"))
        if "raw_pairs" in keys:
            lines.extend(self.selection_lines())
        if "paused_until" in keys and self.paused_until is not None:
            lines.append(pause_description(self))
        schedule = self.schedule() if "frequency" in keys else None
        destination = (folder_text(self.destination)
                       if "destination" in keys and self.destination is not None else None)
        return lines, schedule, destination

    def summary(self) -> list[str]:
        # Keep the existing sentence form for History, running notes and status.
        lines, schedule, destination = self.summary_parts()
        if schedule is not None:
            lines.append(schedule)
        if destination is not None:
            lines.append(f"{'Copies' if self.kind == 'folder' else 'Exports'} to {destination}")
        return lines

    def selection_lines(self) -> list[str]:
        # Only what differs from the whole library with everything: short and plain.
        lines = []
        if self.albums:
            lines.append("Only " + ", ".join(self.albums))
        elif self.recorded is not None and "albums" in self.recorded and self.albums_count:
            lines.append(f"Only {self.albums_count} albums")
        lines.extend(text for value, text in [
            (self.raw_pairs == "raw", "RAW+JPEG pairs: RAW only"),
            (self.raw_pairs == "jpeg", "RAW+JPEG pairs: JPEG only"),
            (not self.live_videos, "Live Photo videos skipped"),
            (self.bursts == "selected", "Bursts: chosen photo only"),
            (self.edited == "original", "Edited photos: original only"),
            (self.edited == "edited", "Edited photos: edited version only"),
            (not self.xmp_sidecar, "No XMP sidecars"),
            (self.xmp_sidecar and not self.album_keywords, "No album keywords"),
            (self.xmp_sidecar and not self.person_keywords, "No people keywords"),
            (self.cleanup, "Clean up removed photos"),
        ] if value)
        return lines

    # From a log: the counts its Settings line recorded (names follow on lines of their own).
    albums_count: int = field(default=0, compare=False)

    def schedule(self) -> str:
        hour = f"{self.start_hour:02d}:00"
        if self.frequency == "weekly":
            return f"Weekly on {DAY_NAMES[WEEKDAYS.index(self.weekday)]}, from {hour}"
        return f"Daily, from {hour}"

    def problem(self) -> Optional[str]:
        # Why these options can't be saved, or None.
        if not valid('kind', self.kind) or not valid('source_uuid', self.source_uuid):
            return 'The backup kind or source drive identity is invalid.'
        if self.kind == 'folder' and (not self.source or not valid('source', self.source)):
            return 'Choose an absolute source folder path without control characters.'
        if self.kind == 'folder' and type(self.keep_removed) is not bool:
            return 'Keeping deleted and replaced files must be yes or no.'
        if self.kind == 'folder' and self.removal_stop not in REMOVAL_STOPS:
            return 'The removal stop must be 5–95% in steps of 5, or never.'
        if any(type(getattr(self, key)) is not bool for key in YES_NO):
            return "Backup options must be yes or no."
        if type(self.enabled) is not bool or type(self.removed) is not bool:
            return "Enabled and removed must be yes or no."
        if not valid("name", self.name):
            return "The name must be 1–60 characters on one line, without control characters."
        if not valid("volume_uuid", self.volume_uuid):
            return "The volume UUID is invalid."
        if self.frequency not in FREQUENCIES or self.weekday not in WEEKDAYS:
            return "The schedule must be daily or weekly on a day of the week."
        if type(self.start_hour) is not int or not 0 <= self.start_hour <= 23:
            return "The start hour must be from 0 to 23."
        if self.destination is not None:
            reason = destination_problem(self.destination)
            if reason:
                return f"The export folder {reason}."
        for key, values in CHOICES.items():
            if getattr(self, key) not in values:
                return f"{key} must be one of {', '.join(values)}."
        if any(type(getattr(self, key)) is not bool for key in SWITCHES):
            return "Backup options must be yes or no."
        if len(self.albums) > MAX_ALBUMS:
            return f"Choose at most {MAX_ALBUMS} albums."
        for name in self.albums:
            if type(name) is not str or (reason := album_problem(name)):
                return f"An album name {reason or 'must be text'}."
        if self.paused_until is not None and not valid("paused_until", self.paused_until):
            return "The pause must end at a local time (YYYY-MM-DD HH:MM) or on Resume."
        return None


def removal_stop_text(stop: Optional[int]) -> str:
    return "never" if stop is None else str(stop)


def pause_time(value: str | None) -> datetime | None:
    if value is None or not PAUSE_TIME.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def paused(options: Options, now: datetime | None = None) -> bool:
    until = pause_time(options.paused_until)
    return options.paused_until == "resume" or (
        until is not None and until > (now or datetime.now()))


def pause_description(options: Options) -> str:
    return ("Paused until you resume" if options.paused_until == "resume" else
            f"Paused until {options.paused_until}")


def pause_end(choice: str, options: Options, now: datetime | None = None) -> str:
    when = now or datetime.now()
    if choice == "Until I resume":
        return "resume"
    if choice == "Until tomorrow":
        until = (when + timedelta(days=1)).replace(hour=options.start_hour, minute=0)
    elif choice in ("1 hour", "1 week"):
        until = when + (timedelta(hours=1) if choice == "1 hour" else timedelta(weeks=1))
    else:
        raise PbmError("Choose a pause length from the Pause menu.")
    return until.strftime("%Y-%m-%d %H:%M")


def update_pause(cfg: Config, choice: str | None, now: datetime | None = None) -> Document:
    # Immediate Dashboard action. Read the latest file so Settings changes,
    # the on/off switch and another backup's state cannot overwrite it.
    document = read(cfg)
    if document.error:
        raise PbmError(document.error)
    until = pause_end(choice, document.options, now) if choice is not None else None
    return save(cfg, replace(document.options, paused_until=until), now=now)


def period_start(now: datetime, options: Options) -> datetime:
    # When the current backup period began: the start hour today (daily) or on
    # the chosen weekday (weekly), or the one before if that's still ahead. A
    # success at or after it means the script skips; the script's
    # period_start computes the same.
    start = now.replace(hour=options.start_hour, minute=0, second=0, microsecond=0)
    if options.frequency == "weekly":
        start -= timedelta(days=(now.weekday() - WEEKDAYS.index(options.weekday)) % 7)
        if start > now:
            start -= timedelta(days=7)
    elif start > now:
        start -= timedelta(days=1)
    return start


def effective(cfg: Config, options: Options) -> Options:
    # What the script will use: the main backup is always Photos, and only a
    # folder backup keeps or deletes replaced files.
    if cfg.backup_id == 'main':
        options = replace(options, kind='photos', source='', source_uuid='')
    if options.kind != 'folder':
        options = replace(options, keep_removed=True)
    return options


def destination(cfg: Config, options: Options) -> str | None:
    # The folder the next run exports to; None until one is chosen (no
    # built-in folder since Phase 14: the script then logs it and stops).
    chosen = effective(cfg, options).destination
    if chosen is not None:
        return chosen
    return str(cfg.destination) if cfg.destination is not None else None


# What's left of a deleted backup (2026-12-15): its settings file holds only
# this line, so the id is never given out again and old logs never mix with
# new ones. The script skips it as removed, without a warning, and finds no
# destination in it; the app lists it nowhere and checks nothing against it.
DELETED_RECORD = b"removed=yes\n"


@dataclass(frozen=True)
class Document:
    options: Options = Options()
    raw: bytes = b""
    problems: tuple[str, ...] = ()
    error: Optional[str] = None

    @property
    def deleted(self) -> bool:
        return self.error is None and self.raw == DELETED_RECORD


def parse(raw: bytes) -> Document:
    values: dict[str, str] = {}
    lists: dict[str, list[str]] = {key: [] for key in LIST_KEYS}
    problems = []
    # Match Bash read's LF boundaries and optional CR, not splitlines' extra separators.
    for number, line in enumerate(raw.decode("utf-8", errors="surrogateescape").split("\n"), 1):
        # macOS Bash 3.2 truncates each read line at its first NUL.
        line = line.partition("\0")[0].removesuffix("\r")
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator and key in LIST_KEYS and valid(key, value):
            if value not in lists[key]:
                lists[key].append(value)    # repeated: each adds one, duplicates once
        elif (separator and key in (*KEYS, *BACKUP_KEYS, *SELECTION_KEYS,
                                     *PAUSE_KEYS, *FOLDER_KEYS, *KEEP_REMOVED_KEYS)
              and valid(key, value)):
            values[key] = value     # last valid assignment wins, as in the script
        else:
            problems.append(f"Ignoring backup setting on line {number}: unknown key or bad value")
    options = replace(from_values(values), albums=tuple(lists["album"]))
    return Document(options, raw, tuple(problems))


def from_values(values: dict[str, str]) -> Options:
    # Options from validated text values; a key left out keeps its default.
    default = Options()

    def yes(key: str) -> bool:
        return values[key] == "yes" if key in values else bool(getattr(default, key))
    return Options(
        skip_shared_albums=yes("skip_shared_albums"),
        missing_is_failure=yes("missing_is_failure"),
        frequency=values.get("frequency", default.frequency),
        weekday=values.get("weekday", default.weekday),
        start_hour=int(values["start_hour"]) if "start_hour" in values else default.start_hour,
        paused_until=values.get("paused_until"),
        destination=values.get("destination"), name=values.get("name", default.name),
        enabled=yes("enabled"), removed=yes("removed"),
        volume_uuid=values.get("volume_uuid", ""),
        kind=values.get('kind', 'photos'), source=values.get('source', ''),
        source_uuid=values.get('source_uuid', ''),
        keep_removed=values.get('kind') != 'folder' or yes('keep_removed'),
        removal_stop=(default.removal_stop if 'removal_stop' not in values else
                      None if values['removal_stop'] == 'never' else int(values['removal_stop'])),
        raw_pairs=values.get("raw_pairs", default.raw_pairs),
        bursts=values.get("bursts", default.bursts),
        edited=values.get("edited", default.edited),
        live_videos=yes("live_videos"), xmp_sidecar=yes("xmp_sidecar"),
        album_keywords=yes("album_keywords"), person_keywords=yes("person_keywords"),
        cleanup=yes("cleanup"),
        albums_count=int(values.get("albums", "0")))


def read(cfg: Config | Backup) -> Document:
    try:
        # Opening a FIFO must not wait for a writer. Check the opened object,
        # rather than the path, so replacement between open and fstat is safe.
        with open(os.open(cfg.settings, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError("not a regular file")
            return parse(stream.read())
    except FileNotFoundError:
        return Document()
    except OSError as exc:
        return Document(error=f"Couldn't read backup settings: {exc}. Check {cfg.settings}.")


def written_keys(cfg: Config) -> tuple[str, ...]:
    # The keys the script reads. Other keys' lines are kept as written.
    return (*KEYS, *BACKUP_KEYS, *SELECTION_KEYS, *LIST_KEYS, *PAUSE_KEYS, *FOLDER_KEYS,
            *KEEP_REMOVED_KEYS)


def render(raw: bytes, options: Options, keys: tuple[str, ...] = KEYS) -> bytes:
    all_values = dict(options.values(), name=options.name,
                      enabled="yes" if options.enabled else "no",
                      removed="yes" if options.removed else "no", volume_uuid=options.volume_uuid,
                      kind=options.kind, source=options.source, source_uuid=options.source_uuid)
    values = {key: value for key, value in all_values.items() if key in keys}
    lists = {"album": options.albums}
    result = bytearray()
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    seen: set[str] = set()
    lines = raw.split(b"\n")
    for i, content in enumerate(lines):
        ending = b"\n" if i < len(lines) - 1 else b""
        if content.endswith(b"\r"):
            content, ending = content[:-1], b"\r" + ending
        key = content.partition(b"=")[0].decode("utf-8", errors="surrogateescape")
        if b"=" in content and key in keys and key in LIST_KEYS:
            seen.add(key)       # every old line goes; the chosen ones follow at the end
        elif b"=" in content and key in keys:
            # A known key: its new value once, or dropped (an unset destination).
            if key not in seen and key in values:
                result.extend(f"{key}={values[key]}".encode() + ending)
            seen.add(key)
        else:
            result.extend(content + ending)
    pending = [(key, value) for key, value in values.items() if key not in seen]
    pending += [(key, name) for key in LIST_KEYS if key in keys for name in lists[key]]
    for key, value in pending:
        if result and not result.endswith(b"\n"):
            result.extend(newline)
        result.extend(f"{key}={value}".encode() + newline)
    return bytes(result)


def save(cfg: Config, options: Options, now: datetime | None = None) -> Document:
    # Read again so unknown lines added since the UI loaded are preserved.
    problem = options.problem()
    if problem:
        raise PbmError(problem)
    if cfg.backup_id == "main" and options.removed:
        raise PbmError("The first backup can be turned off, but cannot be removed.")
    if options.kind == 'folder' and cfg.backup_id == 'main':
        raise PbmError('A folder backup must be an added backup.')
    if cfg.backup_id != "main" and options.destination is None:
        raise PbmError("An added backup must have an explicit export folder.")
    current = read(cfg)
    if current.error:
        raise PbmError(current.error)
    if options.paused_until is not None and not paused(options, now):
        options = replace(options, paused_until=None)
    data = render(current.raw, options, written_keys(cfg))
    temporary: str | None = None
    try:
        # No mkdir: setting up the backup makes the folder. All writes
        # are this file or its temporary sibling, never a caller-selected path.
        fd, temporary = tempfile.mkstemp(prefix=f".{cfg.settings.name}.", dir=cfg.settings.parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, cfg.settings)
    except OSError as exc:
        raise PbmError(f"Couldn't save backup settings: {exc}. Check that the backup's "
                       f"settings folder exists and is writable: {cfg.settings.parent}") from exc
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    return parse(data)


def create_defaults(cfg: Config, options: Options | None = None, deleted: bool = False) -> bool:
    # Setting up the backup (Phase 6): the defaults, only when there's no
    # settings file. With deleted (first launch since 2026-12-22), the main
    # backup's removed record instead (DELETED_RECORD): the first backup is
    # then an ordinary added one, Photos or folder, and the script skips main
    # quietly. Never replaces a file, even one that appears meanwhile: the
    # temporary sibling is hard-linked into place, which fails if the name is
    # taken. Makes the state folder if it's missing, as the script would.
    # Returns whether it wrote the file.
    if os.path.lexists(cfg.settings):
        return False
    temporary: str | None = None
    try:
        cfg.settings.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{cfg.settings.name}.", dir=cfg.settings.parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(DELETED_RECORD if deleted else
                         render(b"", options or Options(), written_keys(cfg)))
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, cfg.settings)
    except FileExistsError:
        return False
    except OSError as exc:
        raise PbmError(f"Couldn't write the default backup settings: {exc}. Check that this "
                       f"folder is writable: {cfg.settings.parent}") from exc
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    return True


def create_backup(cfg: Config, options: Options, enabled: bool = False) -> Backup:
    """Reserve a never-used id and create only its settings; exports are untouched.

    An added backup starts off; the first one, made on first launch or when
    there are none, starts on (user, 2026-12-22)."""
    options = replace(options, enabled=enabled, removed=False, recorded=None)
    if problem := options.problem():
        raise PbmError(problem)
    if options.destination is None:
        raise PbmError("Choose an export folder for the new backup.")
    if cfg.backups_dir.is_symlink():
        raise PbmError("The backups folder must not be a symbolic link.")
    try:
        cfg.backups_dir.mkdir(exist_ok=True)
        # Count removed folders and incomplete creations too. mkdir reserves the
        # id exclusively; a simultaneous creator retries with the next number.
        number = max((int(p.name[1:]) for p in cfg.backups_dir.iterdir()
                      if re.fullmatch(r"b[0-9]+", p.name)), default=1) + 1
        while True:
            backup = backup_paths(cfg, f"b{number}")
            try:
                backup.settings.parent.mkdir()
                break
            except FileExistsError:
                number += 1
        with backup.settings.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(render(b"", options, (*KEYS, *BACKUP_KEYS, *FOLDER_KEYS)))
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise PbmError(f"Couldn't create the backup settings: {exc}") from exc
    return backup


@dataclass(frozen=True)
class Request:
    requested: int
    backup: str
    allow_removals: bool = False


def read_request(cfg: Config, now: float | None = None,
                 pass_started: int | None = None) -> Request | None:
    """The script's request protocol, bounded and nonblocking, read only."""
    try:
        with open(os.open(cfg.run_now, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW),
                  "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            raw = stream.read(513)
        if len(raw) > 512:
            return None
        values = dict(line.split("=", 1) for line in raw.decode("ascii").splitlines()
                      if "=" in line)
        text = values.get("requested", "").lstrip("0")
        if not text.isascii() or not text.isdigit() or len(text) > 12:
            return None
        seconds = int(text)
        current = time.time() if now is None else now
        lower = (current if pass_started is None else pass_started) - 900
        identifier = values.get("backup", "main")
        if values.get("kind") != "run-again" or identifier != cfg.backup_id:
            return None
        if lower <= seconds <= current + 60:
            return Request(seconds, identifier, values.get('allow_removals') == 'yes')
    except (OSError, ValueError, UnicodeError):
        pass
    return None


def removal_override_waiting(cfg: Config, now: float | None = None) -> bool:
    # A queued request stays valid for the whole pass, which may have started
    # long ago, so no lower bound: the script removes the file at this
    # backup's next turn, so a stale one lasts at most one pass.
    request = read_request(cfg, now, pass_started=0)
    return request is not None and request.allow_removals
