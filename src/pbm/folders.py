"""Read-only folder inventory and resolved-path checks, shared by the app's workers."""
from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

SKIP = frozenset({'.DS_Store', '.Spotlight-V100', '.fseventsd', '.Trashes',
                  '.TemporaryItems', '.DocumentRevisions-V100'})


@dataclass(frozen=True)
class Inventory:
    files: int = 0
    bytes: int = 0


def inventory(path: str | Path, skip: bool = True, seconds: float = 30) -> Inventory:
    """Metadata only, including hidden files; never follow a directory symlink."""
    pending = [str(path)]
    files = size = 0
    deadline = time.monotonic() + seconds
    while pending:
        if time.monotonic() > deadline:
            raise OSError('Counting this folder took too long. Try again when the drive responds.')
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if skip and entry.name in SKIP:
                    continue
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry.path)
                else:
                    files += 1
                    size += info.st_size
    return Inventory(files, size)


def overlaps(first: str | Path, second: str | Path) -> bool:
    first, second = os.path.realpath(first), os.path.realpath(second)
    return first == second or first.startswith(second.rstrip('/') + '/') or \
        second.startswith(first.rstrip('/') + '/')


def contains(outer: str | Path, inner: str | Path) -> bool:
    """Whether inner is strictly inside outer, after resolving symlinks."""
    outer, inner = os.path.realpath(outer), os.path.realpath(inner)
    return inner != outer and inner.startswith(outer.rstrip('/') + '/')


def source_may_hold(source: str | Path, destination: str | Path, kind: str) -> bool:
    """A folder source may contain a Photos export folder (agreed 2026-12-02):
    the folder backup only reads it, and runs never overlap. A folder backup's
    destination never: two mirrors could copy each other without end."""
    return kind == 'photos' and contains(source, destination)


def mirror(destination: str, source: str) -> Path:
    return Path(destination) / Path(source).name


def same_place(source: tuple[str, str], destination: tuple[str, str]) -> bool:
    first, second = source[0], destination[0]
    if first == second and first in ('icloud', 'internal'):
        return True
    return first == second == 'external' and bool(source[1]) and source[1] == destination[1]
