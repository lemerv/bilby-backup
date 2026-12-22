# The app's self-test (Phase 14): `"<name>.app/Contents/MacOS/<name>" --self-test`
# runs it with the bundled Python, before a release and after a build. It
# checks what a build can get wrong: Qt loads, the bundled osxphotos and rsync
# start, and the Python is the bundle's. The script's SHA-256 is reported for
# pbm.build_app to compare with the repo's. It runs only `--version` of each
# tool: nothing is exported or copied, and Photos is never opened.

from __future__ import annotations

import hashlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from pbm import config
from pbm.core import PbmError, run


@dataclass(frozen=True)
class Check:
    ok: bool
    text: str

    def line(self) -> str:
        return f"{'ok' if self.ok else 'failed'} {self.text}"


def qt() -> Check:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    try:
        from PySide6.QtCore import qVersion
        from PySide6.QtSvg import QSvgRenderer   # noqa: F401 (loads QtSvg)
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        return Check(True, f"Qt {qVersion()} loads offscreen")
    except Exception as exc:   # anything Qt raises means the bundle is broken
        return Check(False, f"Qt doesn't load: {exc}")


def version(name: str, done: Callable[[], object], expect: str) -> Check:
    # A tool's --version: its first line must name what's expected.
    try:
        result: Any = done()
    except PbmError as exc:
        return Check(False, f"{name}: {exc}")
    first = (result.stdout or "").strip().splitlines()[:1]
    if result.returncode != 0 or not first or expect not in first[0]:
        return Check(False, f"{name} --version: exit {result.returncode}, "
                            f"{(result.stdout + result.stderr).strip()[-500:]}")
    return Check(True, f"{name}: {first[0]}")


def checks(bundle: Optional[Path] = None, runner: Callable = run) -> list[Check]:
    bundle = bundle or config.own_bundle()
    if bundle is None:
        return [Check(False, f"not run from the app: {sys.executable}")]
    tools = bundle / config.BUNDLE_BIN
    resources = bundle / "Contents" / "Resources"
    prefix = Path(sys.prefix).resolve()
    found = [Check(prefix == (resources / "python").resolve(),
                   f"Python {sys.version.split()[0]} from {prefix}"), qt()]
    found.append(version("osxphotos", lambda: runner(
        [str(tools / "osxphotos"), "--version"], 120, "osxphotos --version took over 2 minutes.",
        capture_output=True, text=True), "osxphotos"))
    found.append(version("rsync", lambda: runner(
        [str(tools / "rsync"), "--version"], 120, "rsync --version took over 2 minutes.",
        capture_output=True, text=True), "version 3."))
    script = config.SCRIPT_SOURCE
    try:
        digest = hashlib.sha256(script.read_bytes()).hexdigest()
        found.append(Check(True, f"script sha256 {digest}"))
    except OSError as exc:
        found.append(Check(False, f"script: {exc}"))
    return found
