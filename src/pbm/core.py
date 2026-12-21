# Shared by every core module. Core modules never print or prompt: they
# return dataclasses and raise PbmError. The GUI is the front end that shows
# them.

from __future__ import annotations

import subprocess
from typing import Sequence

VERSION = "0.2.0"   # keep in step with pyproject.toml
APP_NAME = "Photos Backup"   # the window, the menu bar and the app bundle


class PbmError(Exception):
    # A problem that stops an action before anything happens (launchctl
    # missing, a command timing out). The message says what to do about it.
    pass


def run(command: Sequence[str], timeout: float, on_timeout: str,
        **kwargs) -> subprocess.CompletedProcess:
    # subprocess.run with a timeout, as an argument list (never a shell). A
    # command that doesn't finish in time is killed, and PbmError(on_timeout)
    # says what to do about it.
    try:
        return subprocess.run(list(command), timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise PbmError(on_timeout) from exc
    except OSError as exc:
        raise PbmError(f"Couldn't run {command[0]}: {exc.strerror or exc}") from exc
