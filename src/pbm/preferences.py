"""The app's own choices, never the backup's: today only the accent colour.

A short `key=value` file beside the installed script (config.preferences). Unknown
lines are kept on save. Saved atomically through a temporary sibling; nothing
else is written. Approved as an app-only write by the user 2026-11-15.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from pbm import accent
from pbm.core import PbmError


def read_accent(path: Path) -> str:
    # The chosen accent's id; the default when the file is missing, unreadable or odd.
    try:
        with open(path, "rb") as stream:
            lines = stream.read(4096).decode("utf-8", errors="replace").splitlines()
    except OSError:
        return accent.DEFAULT
    values = dict(line.split("=", 1) for line in lines if "=" in line)
    return accent.choice(values.get("accent"))


def save_accent(path: Path, choice: str) -> None:
    try:
        with open(path, "rb") as stream:
            kept = [line for line in stream.read(4096).decode("utf-8", errors="replace")
                    .splitlines() if not line.startswith("accent=")]
    except FileNotFoundError:
        kept = []
    except OSError as exc:
        raise PbmError(f"Couldn't read the app's preferences: {exc}") from exc
    data = "\n".join([*kept, f"accent={accent.choice(choice)}"]) + "\n"
    temporary: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data.encode("utf-8"))
        os.replace(temporary, path)
        temporary = None
    except OSError as exc:
        raise PbmError(f"Couldn't save the accent colour: {exc}. Check that this folder is "
                       f"writable: {path.parent}") from exc
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
