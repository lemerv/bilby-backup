"""Read a finished Photos run's clean-up proposal using file metadata only."""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pbm import log_files, settings
from pbm.config import Backup, Config

IMAGE_EXTENSIONS = frozenset({
    '.3fr', '.arw', '.avif', '.bmp', '.cr2', '.cr3', '.crw', '.dcr', '.dng', '.erf',
    '.fff', '.gif', '.heic', '.heif', '.hif', '.ico', '.iiq', '.j2k', '.jp2', '.jpeg',
    '.jpg', '.jxl', '.kdc', '.mef', '.mos', '.mrw', '.nef', '.nrw', '.orf', '.pef',
    '.png', '.psd', '.raf', '.raw', '.rw2', '.rwl', '.sr2', '.srf', '.srw', '.tif',
    '.tiff', '.webp', '.x3f',
})
VIDEO_EXTENSIONS = frozenset({'.mov', '.mp4', '.m4v'})


@dataclass(frozen=True)
class ListIdentity:
    path: Path
    st_size: int
    st_mtime_ns: int
    st_dev: int
    st_ino: int

    @classmethod
    def of(cls, path: Path, info: os.stat_result) -> ListIdentity:
        return cls(path, info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)


@dataclass(frozen=True)
class ListSource:
    identity: ListIdentity
    log: Path
    started: datetime
    export_folder: Path
    processed: int

    @property
    def removed_folder(self) -> Path:
        export = self.export_folder
        return export.with_name(f'{export.name} Removed')


@dataclass(frozen=True)
class Proposal:
    source: ListSource
    paths: tuple[Path, ...]
    photos: int
    videos: int
    sidecars: int
    other: int
    total_bytes: int
    skipped: int

    @property
    def over_threshold(self) -> bool:
        return (self.photos + self.videos) * 100 > self.source.processed


def identify(destination: str, log: Path, started: datetime, processed: int) -> ListSource | None:
    if processed <= 0:
        return None
    path = log.with_suffix('.cleanup')
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
            return None
        root = Path(os.path.realpath(destination, strict=True))
        if not root.name or not root.is_dir():
            return None
    except (OSError, ValueError):
        return None
    return ListSource(ListIdentity.of(path, info), log, started, root, processed)


def checked_file(raw: str, export: Path, parents: dict[Path, Path] | None = None
                 ) -> tuple[Path, os.stat_result] | None:
    """Return the resolved path and lstat of a regular, visible file inside export."""
    if not raw.startswith('/') or raw.startswith('//') or os.path.normpath(raw) != raw:
        return None
    path = Path(raw)
    if not path.name or path.name.startswith('.'):
        return None
    try:
        parent = parents.get(path.parent) if parents is not None else None
        if parent is None:
            parent = Path(os.path.realpath(path.parent, strict=True))
            if parents is not None:
                parents[path.parent] = parent
        resolved = parent / path.name
        if resolved == export or not resolved.is_relative_to(export):
            return None
        info = resolved.lstat()
        return (resolved, info) if stat.S_ISREG(info.st_mode) else None
    except (OSError, ValueError):
        return None


def read_list(source: ListSource) -> Proposal | None:
    path = source.identity.path
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or ListIdentity.of(path, info) != source.identity:
                return None
            data = stream.read(source.identity.st_size)
            if len(data) != source.identity.st_size or (
                    ListIdentity.of(path, os.fstat(stream.fileno())) != source.identity):
                return None
    except OSError:
        return None
    entries = data.split(b'\0')
    skipped = int(bool(entries.pop()))  # only a NUL-terminated entry is complete
    paths: dict[Path, None] = {}
    parents: dict[Path, Path] = {}
    photos = videos = sidecars = other = total = 0
    for entry in entries:
        try:
            found = checked_file(entry.decode('utf-8'), source.export_folder, parents)
        except UnicodeError:
            found = None
        if found is None or found[0] in paths:
            skipped += 1
            continue
        file, info = found
        paths[file] = None
        total += info.st_size
        ext = file.suffix.lower()
        if ext in IMAGE_EXTENSIONS:
            photos += 1
        elif ext in VIDEO_EXTENSIONS:
            videos += 1
        elif ext == '.xmp':
            sidecars += 1
        else:
            other += 1
    return (Proposal(source, tuple(paths), photos, videos, sidecars, other, total, skipped)
            if paths else None)


def read(cfg: Config, backup: Backup) -> Proposal | None:
    scoped = cfg.for_backup(backup)
    document = settings.read(scoped)
    options = document.options
    if document.error or options.kind != 'photos' or options.removed:
        return None
    found = log_files.newest_finished(backup.logs)
    if found is None:
        return None
    run, processed = found
    folder = settings.destination(scoped, options)
    if folder is None:
        return None
    source = identify(folder, run.path, run.started, processed)
    return read_list(source) if source is not None else None
