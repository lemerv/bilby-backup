# The backup's job as the app's own (Phase 6): registering it with
# SMAppService, removing it, migrating this Mac from the old LaunchAgent, and
# the lock held while any of that happens. The only module that registers,
# unregisters, boots out or takes backup.lock (tests/test_guards.py).
#
# Registering needs the app's own process: SMAppService acts for the bundle of
# the process that calls it. So each change runs the app's launcher with
# `--service status|register|unregister`, which prints `status <n>` (the
# SMAppService.Status value) and, when it fails, `error <text>` first.
#
# Found 2026-11-13 with a throwaway job (docs/architecture.md, The backup's
# job): a registration survives the bundle being swapped at the same path, and
# the job runs the new bundle's script; but launchd keeps the plist it loaded
# at registration, so a changed plist needs unregister then register.
#
# The lock: backup.lock opened read-only (never created, written or removed)
# and flock'ed exclusively, the BSD lock lockf(1) takes. While it's held, a
# scheduled run's `lockf -t 0` exits at once without starting the script.

from __future__ import annotations

import ctypes
import errno
import fcntl
import functools
import json
import os
import plistlib
import shutil
import stat
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, Optional

from pbm import active, config, folders, launchd, proposals, settings
from pbm.config import DISKUTIL, ICLOUD_DRIVE, MOUNT, Backup, Config
from pbm.core import APP_NAME, PbmError, run

SERVICE_TIMEOUT = 30   # seconds for the launcher to answer
LAUNCHCTL_TIMEOUT = 30
STATUSES = {0: "not registered", 1: "enabled", 2: "requires approval", 3: "not found"}
LOGIN_ITEMS = "System Settings › General › Login Items & Extensions"
MANAGED_BY = "com.apple.xpc.ServiceManagement"   # launchctl print's managed_by for the app's job
LOAD_CHECKS = 10        # after registering, how often to look for the loaded job
LOAD_INTERVAL = 0.5     # seconds between looks


@dataclass(frozen=True)
class Registration:
    status: Optional[str]          # a STATUSES value; None when it couldn't be asked
    error: Optional[str] = None


def parse_service(output: str, returncode: int) -> Registration:
    status: Optional[str] = None
    error: Optional[str] = None
    for line in output.splitlines():
        word, _, rest = line.strip().partition(" ")
        if word == "status" and rest.strip().lstrip("-").isdigit():
            status = STATUSES.get(int(rest), f"unknown ({rest.strip()})")
        elif word == "error":
            error = rest.strip()
    if returncode != 0 and error is None:
        error = output.strip() or f"the app's launcher exited with {returncode}"
    return Registration(status if returncode == 0 or status else None, error)


def ask(cfg: Config, verb: str, runner: Callable = run) -> Registration:
    # Never raises: a missing app or a launcher that hangs gives status None.
    if not cfg.launcher.is_file():
        return Registration(None, f"{APP_NAME} isn't installed at {cfg.app}. Run "
                                  ".venv/bin/pbm install-app in the project folder.")
    try:
        done = runner([str(cfg.launcher), "--service", verb], SERVICE_TIMEOUT,
                      f"{APP_NAME} didn't answer in {SERVICE_TIMEOUT} seconds.",
                      capture_output=True, text=True)
    except PbmError as exc:
        return Registration(None, str(exc))
    output = (getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or "")
    return parse_service(output, int(getattr(done, "returncode", 1)))


def registration(cfg: Config, runner: Callable = run) -> Registration:
    return ask(cfg, "status", runner)


def change(cfg: Config, verb: str, runner: Callable) -> Registration:
    result = ask(cfg, verb, runner)
    if result.error is not None:
        raise PbmError(f"Couldn't {verb} the backup's job: {result.error}")
    return result


def register(cfg: Config, runner: Callable = run) -> Registration:
    return change(cfg, "register", runner)


def unregister(cfg: Config, runner: Callable = run) -> Registration:
    return change(cfg, "unregister", runner)


# --- the lock ------------------------------------------------------------------------

@contextmanager
def held_lock(cfg: Config) -> Iterator[bool]:
    # Yields True while holding backup.lock, or False if there's no lock file
    # (no run has ever started here). Raises PbmError if a run holds it.
    try:
        fd = os.open(cfg.lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        yield False
        return
    except OSError as exc:
        raise PbmError(f"Couldn't open the backup's lock file {cfg.lock}: {exc}") from exc
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PbmError("A backup is running (it holds the backup's lock). Wait for it to "
                           "finish, then try again.") from None
        yield True
    finally:
        os.close(fd)   # releases the lock


def idle(cfg: Config, runner: Callable = run) -> launchd.AgentState:
    # launchd's view now; raises PbmError unless it's known that nothing runs.
    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    if agent.loaded is None or (agent.loaded and agent.running is None):
        raise PbmError(f"Couldn't ask launchd whether a backup is running "
                       f"({agent.error or 'no answer'}). Try again in a moment.")
    if agent.running:
        pid = f" (pid {agent.pid})" if agent.pid else ""
        raise PbmError(f"A backup is running now{pid}. Wait for it to finish, then try again.")
    return agent


# --- Photos clean-up ------------------------------------------------------------

@dataclass(frozen=True)
class MoveResult:
    moved: int
    failed: int
    error: str | None
    target: Path
    folders_removed: int


def move_removed_photos(cfg: Config, backup: Backup, proposal: proposals.Proposal,
                        runner: Callable = run, now: datetime | None = None) -> MoveResult:
    with held_lock(cfg) as held:
        if not held:
            raise PbmError("Couldn't lock the backup. Check its setup and try again.")
        idle(cfg, runner)
        if active.read(cfg, True) is not None:
            raise PbmError('A backup is running. Wait for it to finish, then try again.')
        fresh = proposals.read(cfg, backup)
        if fresh is None or fresh.source != proposal.source or fresh.paths != proposal.paths:
            raise PbmError('The clean-up list changed. Close this review and review it again.')
        archive = fresh.source.removed_folder
        _check_removed_folder(cfg, backup, archive)
        target, made = _make_removed_folder(fresh.source.export_folder, archive,
                                            now or datetime.now())
        return _move_proposal_files(fresh, target, made)


def _check_removed_folder(cfg: Config, selected: Backup, archive: Path) -> None:
    if any(folders.overlaps(archive, protected)
           for protected in (cfg.state, config.main_backup(cfg).logs, cfg.app)):
        raise PbmError('The Removed folder overlaps backup state, logs or the app. '
                       'Choose a different export folder and review a new list.')
    for backup in config.backups(cfg, include_removed=True):
        if backup.id == selected.id:
            continue
        scoped = cfg.for_backup(backup)
        document = settings.read(scoped)
        if document.error:
            raise PbmError(document.error)
        options = settings.effective(scoped, document.options)
        # The archive sits beside a Photos export, so it may lie inside a folder
        # backup's source as that export may (agreed 2026-12-02).
        if folders.overlaps(archive, settings.destination(scoped, options)) or (
                options.source and folders.overlaps(archive, options.source)
                and not folders.contains(options.source, archive)):
            raise PbmError(f'The Removed folder overlaps {options.name}’s source or destination. '
                           'Choose a separate export folder and review a new list.')


# What the move made: the archive folder's and the dated folder's (st_dev, st_ino).
Made = tuple[tuple[int, int], tuple[int, int]]


def _make_removed_folder(export: Path, archive: Path, now: datetime) -> tuple[Path, Made]:
    try:
        # Checked before anything is created: an export folder at the top of
        # its own volume (a drive or a share) has its parent on another one.
        if export.stat().st_dev != archive.parent.stat().st_dev:
            raise PbmError('The Removed folder would be on a different volume from the export '
                           'folder, so nothing was moved. Choose an export folder inside a '
                           'folder on its volume.')
        archive.mkdir(exist_ok=True)
        info = archive.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise PbmError(f'{archive} must be a real folder. Check it in Finder and try again.')
        if export.stat().st_dev != info.st_dev:
            raise PbmError('The Removed folder is on a different volume. Make it available on '
                           'the export folder’s volume, then try again.')
        for stamp in (now.strftime('%Y-%m-%d %H-%M'), now.strftime('%Y-%m-%d %H-%M-%S')):
            target = archive / stamp
            try:
                target.mkdir()
            except FileExistsError:
                continue
            made = target.lstat()
            return target, ((info.st_dev, info.st_ino), (made.st_dev, made.st_ino))
    except OSError as exc:
        raise PbmError(f"Couldn't prepare {archive}. Check it in Finder and try again. "
                       f"{exc}") from exc
    raise PbmError('Both dated Removed folders already exist. Try again in a moment.')


RENAME_EXCL = 0x4   # <stdio.h>: renamex_np fails with EEXIST if the destination exists


@functools.cache
def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _exclusive_rename(source: Path, destination: Path) -> int:
    # 0, or the errno. Checks and renames in one step, so it never replaces.
    if _libc().renamex_np(os.fsencode(source), os.fsencode(destination), RENAME_EXCL) == 0:
        return 0
    return ctypes.get_errno()


def _rename_new(source: Path, destination: Path,
                exclusive: Callable[[Path, Path], int] = _exclusive_rename) -> None:
    # Rename, never replacing a file. Found 2026-12-01 on disk images: APFS,
    # HFS+ and FAT support RENAME_EXCL; exFAT refuses an existing destination
    # but answers ENOTSUP for a free one, so there the move checks, then
    # renames, inside the dated folder it has just made.
    code = exclusive(source, destination)
    if code == 0:
        return
    if code == errno.EEXIST:
        raise FileExistsError('The destination file already exists.')
    if code != errno.ENOTSUP:
        raise OSError(code, os.strerror(code))
    if os.path.lexists(destination):
        raise FileExistsError('The destination file already exists.')
    os.rename(source, destination)


def _remove_made_folder(target: Path, made: Made) -> None:
    # The dated folder this move made, only if it's still that folder, in the
    # archive folder that was checked, and empty (approved 2026-12-01).
    try:
        parent, info = target.parent.lstat(), target.lstat()
        if ((parent.st_dev, parent.st_ino), (info.st_dev, info.st_ino)) == made:
            os.rmdir(target)
    except OSError:
        pass


def _move_proposal_files(proposal: proposals.Proposal, target: Path, made: Made) -> MoveResult:
    export = proposal.source.export_folder
    moved: list[Path] = []
    failed = 0
    error = None
    try:
        with (target / 'moved.txt').open('x', encoding='utf-8') as record:
            record.write(f'Source list: {proposal.source.identity.path}\n'
                         f'Run: {proposal.source.log} ({proposal.source.started:%Y-%m-%d %H:%M})\n')
            record.flush()
            for path in proposal.paths:
                relative = path.relative_to(export)
                try:
                    found = proposals.checked_file(str(path), export)
                    if found is None or found[0] != path:
                        raise OSError('The source file changed. Review the list again.')
                    destination = target / relative
                    if destination.parent.resolve() != destination.parent:
                        raise OSError('The destination folder has changed.')
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if destination.parent.resolve(strict=True) != destination.parent:
                        raise OSError('The destination folder has changed.')
                    _rename_new(path, destination)
                except OSError as exc:
                    failed = 1
                    error = f'{relative}: {exc}'
                    break
                moved.append(path)
                try:
                    record.write(json.dumps(str(relative), ensure_ascii=False) + '\n')
                    record.flush()
                except OSError as exc:
                    # Moved, so counted as moved. Closing may still write the
                    # line, so the record is unconfirmed, not known missing.
                    error = (f'{relative} was moved, but its line in moved.txt could not be '
                             f'confirmed. {exc}')
                    break
    except OSError as exc:
        if not moved:
            # Nothing moved: remove the dated folder this move just made, if
            # still empty (approved 2026-12-01). Failing that, it stays.
            _remove_made_folder(target, made)
            raise PbmError(f"Couldn't write moved.txt in {target}. Check the folder and try "
                           f"again. {exc}") from exc
        error = error or f"Couldn't confirm moved.txt was completely written. {exc}"
    return MoveResult(len(moved), failed, error, target, _remove_empty_parents(export, moved))


def _remove_empty_parents(export: Path, moved: list[Path]) -> int:
    removed: set[Path] = set()
    for folder in sorted({path.parent for path in moved}, key=lambda path: -len(path.parts)):
        while folder != export:
            if folder not in removed:
                try:
                    if folder.resolve(strict=True) != folder:
                        break
                    os.rmdir(folder)
                except OSError:
                    break   # a folder still containing anything must stay
                removed.add(folder)
            folder = folder.parent
    return len(removed)


# --- the destination ---------------------------------------------------------------

# --- deleting a backup's own records (approved 2026-12-15) ------------------------

@dataclass(frozen=True)
class RemovedBackup:
    backup: Backup
    name: str
    kind: str
    destination: str


def removed_backups(cfg: Config) -> list[RemovedBackup]:
    """Backups removed before deletion existed, whose records are still kept."""
    found = []
    for backup in config.backups(cfg, include_removed=True):
        document = settings.read(backup)
        if backup.id == 'main' or document.error or not document.options.removed:
            continue
        options = document.options
        found.append(RemovedBackup(backup, options.name or backup.id, options.kind,
                                   options.destination or ''))
    return found


@dataclass(frozen=True)
class DeleteResult:
    files: int             # state files deleted (the settings file kept as the record)
    logs: bool             # its logs folder was deleted
    left: tuple[str, ...]  # what was found but not deleted, by name


def delete_backup(cfg: Config, backup: Backup, runner: Callable = run) -> DeleteResult:
    """Remove a backup and delete its own records; never its destination or source.

    Only while the job is idle, under the backup lock. The settings file is
    replaced first by the record that keeps the id, so an interrupted delete
    leaves a removed backup the script skips; running it again finishes it.
    The export database is unlinked by name, never opened.
    """
    if backup.id == 'main' or not config.valid_id(backup.id):
        raise PbmError('The first backup can be turned off, but cannot be removed.')
    folder = backup.settings.parent
    if folder != cfg.backups_dir / backup.id or folder.is_symlink() or not folder.is_dir():
        raise PbmError(f"The backup's folder isn't where it should be: {folder}")
    logs = backup.logs
    if logs != config.main_backup(cfg).logs / backup.id:
        raise PbmError(f"The backup's logs folder isn't where it should be: {logs}")
    with held_lock(cfg) as held:
        if not held:
            raise PbmError("Couldn't lock the backup. Check its setup and try again.")
        idle(cfg, runner)
        if active.read(cfg, True) is not None:
            raise PbmError('A backup is running. Wait for it to finish, then try again.')
        if backup.settings.is_symlink() or not backup.settings.is_file():
            raise PbmError(f"The backup's settings aren't a regular file: {backup.settings}")
        _write_deleted_record(backup.settings)
        files, left = 0, []
        with os.scandir(folder) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                if entry.name == backup.settings.name:
                    continue
                if entry.is_dir(follow_symlinks=False):
                    left.append(entry.name)
                    continue
                os.unlink(entry.path)
                files += 1
        removed_logs = False
        if logs.is_symlink():
            left.append(str(logs))
        elif logs.is_dir():
            shutil.rmtree(logs)
            removed_logs = True
        return DeleteResult(files, removed_logs, tuple(left))


def _write_deleted_record(path: Path) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(settings.DELETED_RECORD)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise PbmError(f"Couldn't delete the backup's settings: {exc}") from exc


def destination_problem(cfg: Config) -> Optional[str]:
    # Why starting the schedule now could do harm, or None. Looks only at
    # names: the export database is never opened. The folder is the one the
    # next run exports to (settings.destination).
    folder = settings.destination(cfg, settings.read(cfg).options)
    if not os.path.isdir(folder):
        return (f"The export folder isn't there: {folder}. If it's in iCloud Drive, wait until "
                "iCloud Drive has synced on this Mac; if it's on a drive or a network share, "
                "connect it.")
    try:
        with os.scandir(folder) as entries:
            has_files = any(not entry.name.startswith(".") for entry in entries)
    except OSError as exc:
        return f"The export folder couldn't be read: {exc}"
    if has_files and not os.path.lexists(cfg.export_db):
        return (f"The export folder already holds files, but there's no export database at "
                f"{cfg.export_db}. Without it the backup exports the whole library again. Bring "
                "it across from the old Mac first (docs/new-mac.md).")
    return None


# --- choosing a destination (Phase 7) --------------------------------------------

VOLUME_TIMEOUT = 10
NETWORK_TYPES = ("smbfs", "afpfs", "nfs", "webdav", "cifs")
ACCESS_NOTE = {
    "external": "It's on an external drive. When the drive isn't connected, each check skips "
                "and logs it once a day. macOS may ask once whether Photos Backup may use files on "
                "removable volumes, during a background run; allow it, or the run fails.",
    "network": "It's on a network share. When the share isn't mounted (the NAS asleep, a "
               "different network), each check skips and logs it once a day; macOS doesn't "
               "mount it for the backup. macOS may ask once whether Photos Backup may use files on "
               "network volumes, during a background run; allow it, or the run fails.",
    "icloud": "It's in iCloud Drive: files are written on this Mac and iCloud uploads them on "
              "its own, which the app can't see.",
}


@dataclass(frozen=True)
class DestinationCheck:
    path: str
    problem: Optional[str] = None   # it can't be used: why
    volume: str = "unknown"         # "internal", "external", "network", "icloud", "unknown"
    empty: bool = False             # no files other than dot files
    years: tuple[str, ...] = ()     # its year folders (the export's YYYY/MM/DD layout)
    has_export_db: bool = False     # the backup has exported before (the database is there)
    volume_uuid: str = ""
    current: str = ""               # the folder the next run exports to now
    folder: bool = False
    mirror_present: bool = False
    warning: str | None = None

    @property
    def note(self) -> Optional[str]:
        return ACCESS_NOTE.get(self.volume)


def mount_point(path: str, mounts: list[tuple[str, str, str]]) -> Optional[tuple[str, str, str]]:
    # The (device, mount point, options) holding path: the longest mount point
    # that contains it. Lines of `mount` are "<device> on <point> (<type>, …)".
    found = None
    for mount in mounts:
        point = mount[1].rstrip("/") + "/"
        if (path + "/").startswith(point) and (found is None or len(mount[1]) > len(found[1])):
            found = mount
    return found


def parse_mounts(text: str) -> list[tuple[str, str, str]]:
    mounts = []
    for line in text.splitlines():
        device, on, rest = line.partition(" on ")
        point, paren, options = rest.rpartition(" (")
        if on and paren:
            mounts.append((device, point, options.rstrip(")")))
    return mounts


def volume_info(path: str, runner: Callable = run) -> tuple[str, str]:
    # Verified on this Mac (2026-11-13) only for the internal disk: `mount`
    # says "(apfs, local, …)", `diskutil info -plist /` has Internal true. An
    # external drive and a network share are inferred from the same fields
    # (to verify): no "local" means network; Internal false means external.
    if ICLOUD_DRIVE in path + "/":
        return "icloud", ""
    try:
        done = runner([MOUNT], VOLUME_TIMEOUT, "mount didn't answer.", capture_output=True,
                      text=True)
        mount = mount_point(path, parse_mounts(done.stdout or ""))
        if mount is None:
            return "unknown", ""
        options = [part.strip() for part in mount[2].split(",")]
        if options[0] in NETWORK_TYPES or "local" not in options:
            return "network", ""
        done = runner([DISKUTIL, "info", "-plist", mount[1]], VOLUME_TIMEOUT,
                      "diskutil didn't answer.", capture_output=True)
        info = plistlib.loads(done.stdout) if done.returncode == 0 and done.stdout else {}
    except (PbmError, ValueError, plistlib.InvalidFileException):
        return "unknown", ""
    if not isinstance(info, dict):
        return "unknown", ""
    if info.get("Internal") is True:
        return "internal", ""
    if info.get("Internal") is False:
        uuid = info.get("VolumeUUID")
        if isinstance(uuid, str) and settings.valid("volume_uuid", uuid):
            return "external", uuid
        return "external", ""
    return "unknown", ""


def volume_kind(path: str, runner: Callable = run) -> str:
    return volume_info(path, runner)[0]


@dataclass(frozen=True)
class SourceCheck:
    path: str
    problem: str | None = None
    volume: str = 'unknown'
    volume_uuid: str = ''
    files: int = 0
    bytes: int = 0
    warning: str | None = None


def source_check(cfg: Config, path: str, destination: str | None = None,
                 runner: Callable = run) -> SourceCheck:
    """The chooser's actual read runs on Background, in the existing launcher."""
    if not path or settings.destination_problem(path):
        return SourceCheck(path, 'Choose an absolute source folder path.')
    real = os.path.realpath(path)
    if folders.overlaps(real, cfg.state) or folders.overlaps(real, config.main_backup(cfg).logs):
        return SourceCheck(path, 'The source must not overlap backup state or logs.')
    if not os.path.isdir(real):
        return SourceCheck(path, 'Source not available: connect or unlock its drive.')
    if os.path.basename(path).casefold() == 'removed':
        return SourceCheck(path, 'The source name Removed is reserved for the archive folder.')
    source_volume = volume_info(real, runner)
    if source_volume[0] == 'network':
        return SourceCheck(path, 'Network shares cannot be folder sources: a disconnected share '
                           'can look empty and make a mirror remove files.')
    if source_volume[0] == 'unknown' or (source_volume[0] == 'external' and not source_volume[1]):
        return SourceCheck(path, "Couldn't identify the source drive. Reconnect it and try again.")
    for backup in config.backups(cfg, include_removed=True):
        document = settings.read(backup)
        if document.error:
            return SourceCheck(path, document.error)
        options = document.options
        other = settings.destination(cfg, options)
        if folders.overlaps(real, other) and not folders.source_may_hold(real, other,
                                                                         options.kind):
            removed = ' (removed, its files kept)' if options.removed else ''
            return SourceCheck(path, f'The source overlaps the destination of '
                               f'{options.name}{removed}: {other}. Choose another folder.')
    if destination and folders.overlaps(real, destination):
        return SourceCheck(path, 'The source and destination must not contain each other.')
    try:
        found = folders.inventory(real)
        if destination and ICLOUD_DRIVE in os.path.realpath(destination):
            mirror = folders.mirror(destination, path)
            first = not mirror.is_dir() or folders.inventory(mirror).files == 0
            free = os.statvfs(destination)
            if first and free.f_bavail * free.f_frsize < found.bytes:
                return SourceCheck(path, 'Not enough free space on this Mac for the first '
                                   'iCloud copy. Free space and try again.')
    except OSError as exc:
        return SourceCheck(path, f"The source couldn't be read: {exc}. Allow Photos Backup access.")
    warning = None
    if destination and folders.same_place(source_volume,
                                          volume_info(os.path.realpath(destination), runner)):
        warning = ('The original and backup are in the same place. One failure of this drive '
                   'or iCloud account can lose both copies together.')
    return SourceCheck(path, volume=source_volume[0], volume_uuid=source_volume[1],
                       files=found.files, bytes=found.bytes, warning=warning)


def folder_destination_check(cfg: Config, path: str, options: settings.Options,
                             runner: Callable = run, adding: bool = False) -> DestinationCheck:
    from dataclasses import replace
    found = destination_check(cfg, path, runner, adding, kind='folder')
    if found.problem:
        return found
    source = source_check(cfg, options.source, path, runner)
    return replace(found, folder=True, problem=source.problem, warning=source.warning,
                   has_export_db=os.path.lexists(cfg.marker),
                   mirror_present=folders.mirror(path, options.source).is_dir())


def destination_check(cfg: Config, path: str, runner: Callable = run,
                      adding: bool = False, kind: str = 'photos') -> DestinationCheck:
    # Whether a folder can be the export folder, what it's on, and what's in
    # it (names only). Reads only; never creates the folder.
    reason = settings.destination_problem(path)
    if reason:
        return DestinationCheck(path, f"The folder {reason}.")
    if not os.path.isdir(path):
        return DestinationCheck(path, f"{path} isn't a folder that's there now.")
    if not os.access(path, os.W_OK):
        return DestinationCheck(path, f"{path} can't be written to.")
    real = os.path.realpath(path)
    for name, inside in (("state folder", cfg.state),
                         ("logs folder", config.main_backup(cfg).logs)):
        if (real + "/").startswith(os.path.realpath(inside) + "/"):
            return DestinationCheck(path, f"The export folder can't be inside the backup's "
                                          f"{name} ({inside}).")
    for backup in config.backups(cfg, include_removed=True):
        doc = settings.read(backup)
        if doc.error:
            return DestinationCheck(path, "Another backup's settings couldn't be checked: "
                                    + doc.error)
        mine = not adding and backup.id == cfg.backup_id
        if doc.options.kind == 'folder' and doc.options.source and \
                folders.overlaps(real, doc.options.source) and \
                (mine or not folders.source_may_hold(doc.options.source, real, kind)):
            return DestinationCheck(path, "The destination overlaps the source of "
                                    f"{doc.options.name}: {doc.options.source}.")
        if mine:
            continue
        other = os.path.realpath(settings.destination(cfg, doc.options))
        if real == other or real.startswith(other + "/") or other.startswith(real + "/"):
            return DestinationCheck(path, "The export folder overlaps another backup's folder "
                                    f"({doc.options.name}: {other}). Choose a separate folder.")
    try:
        with os.scandir(path) as entries:
            visible = [entry for entry in entries if not entry.name.startswith(".")]
        names = [entry.name for entry in visible if entry.is_dir(follow_symlinks=False)]
        empty = not visible
    except OSError as exc:
        return DestinationCheck(path, f"The folder couldn't be read: {exc}")
    years = tuple(sorted(name for name in names if len(name) == 4 and name.isdigit()
                         and name.isascii()))
    volume, uuid = volume_info(real, runner)
    return DestinationCheck(path, volume=volume, volume_uuid=uuid, empty=empty, years=years,
                            has_export_db=os.path.lexists(cfg.export_db),
                            current=settings.destination(cfg, settings.read(cfg).options))


# --- what the window shows ---------------------------------------------------------

@dataclass(frozen=True)
class Setup:
    # "set up", "old agent", "not set up", "needs approval", "no app",
    # "unknown", "script problem", "refused" (wait for the second refusal),
    # and "needs fix" (macOS is ready for registration after a rebuild).
    kind: str
    text: str


LOADED_KINDS = ("set up", "refused", "needs fix", "script problem")   # Uninstall applies
FIX = "Fix Backup Job"


def setup_state(cfg: Config, agent: launchd.AgentState, runner: Callable = run) -> Setup:
    # Whether the backup's job is set up. Asks the launcher only when launchd
    # doesn't have the job loaded.
    if cfg.legacy:
        return Setup("old agent", "The backup still runs from the LaunchAgent in "
                                  f"{cfg.legacy_plist.parent}. Run .venv/bin/pbm install-app in "
                                  "the project folder to move it into the app.")
    if cfg.script_problem and (agent.loaded or cfg.launcher.is_file()):
        return Setup("script problem", cfg.script_problem)
    if agent.loaded and agent.refused_codesigning:
        return Setup("refused", REFUSED)     # first refusal: do not register again yet
    if agent.loaded and agent.needs_record_update:
        return Setup("needs fix", READY)     # second consecutive refusal: ready to register
    if agent.loaded:
        return Setup("set up", f"Registered with launchd as {APP_NAME}'s background item.")
    if agent.loaded is None:
        return Setup("unknown", f"Couldn't ask launchd ({agent.error or 'no answer'}).")
    found = registration(cfg, runner)
    if found.status is None:
        kind = "no app" if not cfg.launcher.is_file() else "unknown"
        return Setup(kind, found.error or "The app didn't say whether the backup is set up.")
    if found.status == "requires approval":
        return Setup("needs approval", f"macOS is waiting for you to allow {APP_NAME} in "
                                       f"{LOGIN_ITEMS}.")
    if found.status == "enabled":
        return Setup("unknown", "Registered, but launchd hasn't loaded the job. Log out and in "
                                "again, or stop scheduled backups and set them up again.")
    return Setup("not set up", "The backup isn't set up: nothing runs on a schedule.")


# --- after a rebuild: the refused start ------------------------------------------
# The app has no Team ID, so macOS's record for the job only lets the build it
# was made for start it. After a rebuild that changes the app's code
# signature, the next start is refused. macOS makes a record for the new build
# after two consecutive refusals without registration between them (observed
# three times, not documented by Apple; launchd made that
# attempt itself at 11:36:53 on 2026-11-14). launchd flags the job "needs LWCR
# update" from the first refusal and keeps the old record until the job is
# registered again; the first refusal's exit reason is code signing, the
# second's isn't (EX_CONFIG) (docs/backup-system.md, The rebuild problem). macOS's records
# themselves (sfltool dumpbtm) need an administrator's password, so the app
# tells only from launchd: registering again took the new record when
# launchd's "BTM uuid" changes.

REFUSED = (f"macOS refused to start the backup because {APP_NAME} was rebuilt. "
           "Press Run Backup Now once more and click nothing else. A second refusal is "
           f"expected; wait for the app to refresh. {FIX}… will appear when macOS is ready. "
           "Registering again too early resets macOS's count. Nothing is backed up until fixed.")
READY = (f"macOS refused to start the backup because {APP_NAME} was rebuilt, and has now made "
         f"a record for the new build. Click {FIX}… to use it; nothing is backed up until then.")


def fix_job(cfg: Config, runner: Callable = run, checks: int = LOAD_CHECKS,
            interval: float = LOAD_INTERVAL) -> str:
    # Registers the job again, only while idle and holding the lock, then
    # checks whether launchd took a different record: if not, macOS hadn't
    # made the new build's record yet. Registering too early resets its count,
    # so refuse the first-refusal state even if called from a stale GUI button.
    if cfg.legacy:
        raise PbmError("The backup runs from the old LaunchAgent, not from the app.")
    agent = idle(cfg, runner)
    if not agent.loaded:
        raise PbmError("The backup isn't set up, so there's nothing to fix. Set it up instead.")
    if agent.refused_codesigning:
        raise PbmError(REFUSED)
    if not agent.needs_record_update:
        raise PbmError("launchd doesn't show a refused start, so there's nothing to fix.")
    before = agent.btm_uuid
    with held_lock(cfg):
        reregister(cfg, runner)
    now = agent
    for attempt in range(checks):
        now = launchd.read(cfg.launchctl, cfg.job_target, runner)
        if now.loaded and now.btm_uuid is not None and now.btm_uuid != before:
            return ("Fixed: the backup's job now uses macOS's record for this build. The next "
                    "check, within 15 minutes, runs as usual (launchd's run count starts again "
                    "from 0).")
        if attempt + 1 < checks:
            time.sleep(interval)
    if now.loaded and before is not None and now.btm_uuid == before:
        raise PbmError("macOS hasn't made a record for the new build yet, so the job still uses "
                       "the old one. Registering again too early resets macOS's count. "
                       "Press Run Backup Now twice in a row, waiting for each refusal, and "
                       f"click nothing else. Wait until {FIX}… appears before using it.")
    raise PbmError("The job was registered again, but launchd didn't say which record it uses. "
                   "Wait for the app to refresh and follow its instructions. If a start is "
                   "refused, let two starts be refused in a row without registering again; "
                   f"use {FIX}… only when it appears.")


# --- setting up, uninstalling, migrating ---------------------------------------------

@dataclass(frozen=True)
class SetupCheck:
    allowed: bool
    message: str
    confirm: Optional[str] = None   # a destination problem: only by the user's explicit choice


def setup_check(cfg: Config, runner: Callable = run) -> SetupCheck:
    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    state = setup_state(cfg, agent, runner)
    if state.kind != "not set up":
        return SetupCheck(False, state.text)
    options = settings.effective(cfg, settings.read(cfg).options)
    steps = (f"The backup will check every 15 minutes in the background and back up "
             f"{options.schedule().lower()} until it succeeds, exporting to "
             f"{settings.destination(cfg, options)}.")
    if not os.path.lexists(cfg.settings):
        steps += " Its settings start at the defaults (shared albums skipped, missing files " \
                 "fail the run)."
    problem = destination_problem(cfg)
    return SetupCheck(True, steps, problem)


def set_up(cfg: Config, start_anyway: bool = False, runner: Callable = run) -> str:
    # Registers the job. Checks again first; a destination problem stops it
    # unless the user chose to start anyway. Returns what happened, in words.
    verdict = setup_check(cfg, runner)
    if not verdict.allowed:
        raise PbmError(verdict.message)
    if verdict.confirm and not start_anyway:
        raise PbmError(verdict.confirm)
    wrote = settings.create_defaults(cfg)
    result = register(cfg, runner)
    note = " Default settings saved." if wrote else ""
    if result.status == "requires approval":
        return f"Registered. macOS asks you to allow {APP_NAME} in {LOGIN_ITEMS}.{note}"
    return f"The backup is set up. The first run starts within 15 minutes.{note}"


def uninstall(cfg: Config, runner: Callable = run) -> str:
    # Removes the job from launchd. Photos, exports, the export database, logs,
    # marker and settings all stay.
    if cfg.legacy:
        raise PbmError("The backup runs from the old LaunchAgent, not from the app. Move it into "
                       "the app with pbm install-app first.")
    idle(cfg, runner)
    with held_lock(cfg):
        unregister(cfg, runner)
    return ("Scheduled backups are stopped: nothing runs on a schedule now. The exported photos, "
            "export databases, logs and settings are all still there.")


def reregister(cfg: Config, runner: Callable = run) -> Registration:
    # launchd keeps the plist it loaded, and macOS's record it took, until the
    # job is registered again: install-app after a changed plist, fix_job after
    # macOS has made a record for a rebuilt app. Called with the lock held.
    unregister(cfg, runner)
    return register(cfg, runner)


def retire_earlier(cfg: Config, runner: Callable = run) -> Registration:
    # install-app, before the new bundle replaces one whose job has an earlier
    # label (config.OLD_LABEL): unregisters it through the installed launcher,
    # which has the earlier plist name built in, so nothing keeps the old job
    # (and macOS's record of its program) once the new one is set up. Called
    # with the lock held, after install-app checked that it isn't running.
    result = unregister(cfg, runner)
    if result.status not in ("not registered", "not found"):
        raise PbmError(f"The app's job under its earlier name is still registered (SMAppService "
                       f"said {result.status}). Nothing was replaced; try again in a moment.")
    return result


def app_job_loaded(cfg: Config, runner: Callable = run, checks: int = LOAD_CHECKS,
                   interval: float = LOAD_INTERVAL) -> bool:
    # Whether launchd has the app's registered job loaded: managed_by says
    # ServiceManagement. SMAppService's status isn't evidence on its own: with
    # the old LaunchAgent loaded under the same label it already said
    # "enabled" before anything was registered (found 2026-11-13).
    for attempt in range(checks):
        agent = launchd.read(cfg.launchctl, cfg.job_target, runner)
        if agent.loaded and agent.fields.get("managed_by") == MANAGED_BY:
            return True
        if attempt + 1 < checks:
            time.sleep(interval)
    return False


def migrate(cfg: Config, runner: Callable = run, checks: int = LOAD_CHECKS,
            interval: float = LOAD_INTERVAL) -> str:
    # Once, on a Mac set up before Phase 6, with the user's go: boot out the
    # old LaunchAgent, register the app's job, check that launchd has loaded
    # it, then remove the old script and plist. Only while idle, holding the
    # lock. If registering fails or the job doesn't appear, the app's job is
    # unregistered, the old agent is loaded again and nothing is removed.
    if not cfg.legacy:
        raise PbmError("There's no old LaunchAgent to move.")
    if not cfg.launcher.is_file():
        raise PbmError(f"{APP_NAME} isn't installed at {cfg.app}.")
    agent = idle(cfg, runner)
    with held_lock(cfg):
        if agent.loaded:
            launchctl(cfg, ["bootout", cfg.domain, str(cfg.legacy_plist)], runner)
        try:
            result = register(cfg, runner)
            if not app_job_loaded(cfg, runner, checks, interval):
                approval = (f" macOS is waiting for you to allow {APP_NAME} in {LOGIN_ITEMS}; "
                            "allow it, then move the backup again."
                            if result.status == "requires approval" else "")
                raise PbmError("The app's job was registered, but launchd didn't load it "
                               f"(SMAppService said {result.status}).{approval} The old "
                               "LaunchAgent is running the backup again; nothing was removed.")
        except PbmError:
            if agent.loaded:
                try:
                    unregister(cfg, runner)
                except PbmError:
                    pass
                launchctl(cfg, ["bootstrap", cfg.domain, str(cfg.legacy_plist)], runner)
            raise
        for old in (cfg.legacy_script, cfg.legacy_plist):
            try:
                os.unlink(old)
            except FileNotFoundError:
                pass
    return (f"The backup now runs as {APP_NAME}'s job. The old script and LaunchAgent are "
            "removed; the schedule, logs, settings and export database are unchanged.")


def launchctl(cfg: Config, args: list[str], runner: Callable) -> None:
    done = runner([cfg.launchctl, *args], LAUNCHCTL_TIMEOUT,
                  f"launchctl {args[0]} didn't answer in {LAUNCHCTL_TIMEOUT} seconds.",
                  capture_output=True, text=True)
    if getattr(done, "returncode", 1) != 0:
        output = ((getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or ""))
        raise PbmError(f"launchctl {args[0]} failed (exit status {done.returncode}): "
                       f"{output.strip() or 'no message'}")


def save_backup_options(cfg: Config, options: settings.Options,
                        runner: Callable = run) -> settings.Document:
    """Recheck a folder at Save, then let the one settings writer save it.

    The name, on/off state and pause are edited apart from Save (the sidebar,
    switch and Dashboard), so they're taken from the file as it is now, never from the form.
    """
    from dataclasses import replace
    document = settings.read(cfg)
    if document.error:
        raise PbmError(document.error)
    current = document.options
    options = replace(options, name=current.name, enabled=current.enabled,
                      removed=current.removed, paused_until=current.paused_until)
    if options.kind != current.kind:
        raise PbmError('Create a new backup to choose a different backup kind.')
    # A one-run override was confirmed with old versions kept; the script reads
    # this setting only when that run starts, so it must not change under it.
    if (options.kind == 'folder' and current.keep_removed and not options.keep_removed
            and settings.removal_override_waiting(cfg)):
        raise PbmError('A run that allows removals once is waiting, and it was confirmed with '
                       'old versions kept. Turn this off after that run finishes.')
    if options.kind == 'folder' and (options.source != current.source or
                                     options.destination != current.destination):
        source = source_check(cfg, options.source, options.destination, runner)
        if source.problem:
            raise PbmError(source.problem)
        options = replace(options, source_uuid=source.volume_uuid)
    if options.destination != current.destination:
        found = destination_check(cfg, settings.destination(cfg, options), runner,
                                  kind=options.kind)
        if found.problem:
            raise PbmError(found.problem)
        if found.volume == 'external' and not found.volume_uuid:
            raise PbmError("Couldn't identify this external drive. Reconnect it and try again.")
        options = replace(options, volume_uuid=found.volume_uuid)
    return settings.save(cfg, options)


def create_backup(cfg: Config, options: settings.Options,
                  runner: Callable = run) -> config.Backup:
    from dataclasses import replace
    destination = options.destination
    if destination is None:
        raise PbmError("Choose an export folder for the new backup.")
    if options.kind == 'folder':
        source = source_check(cfg, options.source, options.destination, runner)
        if source.problem:
            raise PbmError(source.problem)
        options = replace(options, source_uuid=source.volume_uuid)
    found = destination_check(cfg, destination, runner, adding=True, kind=options.kind)
    if found.problem:
        raise PbmError(found.problem)
    if found.volume == 'external' and not found.volume_uuid:
        raise PbmError("Couldn't identify this external drive. Reconnect it and try again.")
    return settings.create_backup(cfg, replace(options, volume_uuid=found.volume_uuid))


def update_backup(cfg: Config, *, name: str | None = None, enabled: bool | None = None,
                  removed: bool | None = None) -> settings.Document:
    """Sidebar edits reread settings so they cannot undo another saved edit."""
    from dataclasses import replace
    document = settings.read(cfg)
    if document.error:
        raise PbmError(document.error)
    options = document.options
    return settings.save(cfg, replace(options, name=options.name if name is None else name,
                                      enabled=options.enabled if enabled is None else enabled,
                                      removed=options.removed if removed is None else removed))
