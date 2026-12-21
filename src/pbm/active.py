"""Read the script's active record; launchd remains the authority on liveness."""
from __future__ import annotations

import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from pbm.config import Config, backup_paths, valid_id


@dataclass(frozen=True)
class Record:
    backup: str
    pid: int
    log: Path
    started: int


def read(cfg: Config, running: bool | None, now: float | None = None) -> Record | None:
    if running is not True:
        return None
    try:
        with open(os.open(cfg.active, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            raw = stream.read(4097)
        if len(raw) > 4096 or not raw.endswith(b'\n'):
            return None
        values = dict(line.split('=', 1) for line in raw.decode('utf-8').splitlines())
        identifier = values['backup']
        if not valid_id(identifier):
            return None
        pid, started = int(values['pid']), int(values['started'])
        if pid <= 0 or started <= 0 or started > (time.time() if now is None else now) + 60:
            return None
        log = Path(values['log'])
        if log.parent != backup_paths(cfg, identifier).logs or not re.fullmatch(
                r'backup-\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.log', log.name):
            return None
        os.kill(pid, 0)   # dead script: a stale record from an interrupted pass
        return Record(identifier, pid, log, started)
    except (OSError, ValueError, KeyError, UnicodeError):
        return None
