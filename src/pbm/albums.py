"""The Photos library's album names, for choosing what a backup includes (Phase 9).

Runs `osxphotos albums --json`, which reads the library's database and prints each
album's folder path and photo count. It never exports, and it never touches the
backup, its export database or the destination. It's the one osxphotos command
the app runs itself, approved by the user on 2026-11-15 (test_guards records it).
Shared albums are left out: the backup's albums are the user's own.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable, Optional

from pbm.config import Config
from pbm.core import PbmError, run

TIMEOUT = 180   # it reads the whole library first: tens of seconds for ~40,000 photos


@dataclass(frozen=True)
class Album:
    name: str     # "Folder/Album" for an album in a folder, as --album takes it
    count: int


@dataclass(frozen=True)
class AlbumList:
    albums: tuple[Album, ...] = ()
    error: Optional[str] = None


def parse(text: str) -> tuple[Album, ...]:
    found = json.loads(text).get("albums") or {}
    if not isinstance(found, dict):
        raise ValueError("no album list")
    return tuple(sorted((Album(str(name), int(count)) for name, count in found.items()
                         if str(name).strip()), key=lambda a: a.name.casefold()))


def list_albums(cfg: Config, runner: Callable = run) -> AlbumList:
    try:
        done = runner([str(cfg.osxphotos), "albums", "--json"], TIMEOUT,
                      "Listing the albums took too long. Quit Photos if it's busy, then "
                      "try again.", capture_output=True, text=True)
    except PbmError as exc:
        return AlbumList(error=str(exc))
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        return AlbumList(error="Couldn't list the albums in Photos" +
                         (f": {detail[-1]}" if detail else f" (exit code {done.returncode}).")
                         + " Check that Photos Backup may access Photos in System Settings › "
                           "Privacy & Security › Photos.")
    try:
        return AlbumList(parse(done.stdout))
    except (ValueError, TypeError, AttributeError) as exc:
        return AlbumList(error=f"Couldn't read the album list from osxphotos: {exc}")
