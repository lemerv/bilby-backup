# `pbm build-dmg` (Phase 14): the downloadable disk image, from a built app.
# The release workflow runs it after `pbm build-app`, and so can anyone on a
# Mac, to try the DMG before a release. It writes only into dist/:
#
#   Bilby-Backup-<version>-arm64.dmg, holding Bilby Backup.app, a link to
#   /Applications and Read Me First.txt (packaging/read-me-first.txt);
#   and its .sha256, in `shasum -a 256` form.
#
# The window is staged in a temporary folder beside them, the app copied with
# ditto (which keeps its signature), and hdiutil makes a compressed,
# read-only image (ULFO: LZFSE, macOS 10.11 or later). An earlier DMG of the
# same version is replaced only once the new one is made.

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import Callable

from pbm import config
from pbm.core import APP_NAME, VERSION, PbmError, run

DITTO = "/usr/bin/ditto"
HDIUTIL = "/usr/bin/hdiutil"
READ_ME = config.REPO / "packaging" / "read-me-first.txt"
READ_ME_NAME = "Read Me First.txt"
DMG_TIMEOUT = 600


def dmg_name(version: str = VERSION) -> str:
    return f"{APP_NAME.replace(' ', '-')}-{version}-arm64.dmg"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def build_dmg(app: Path, folder: Path = config.DIST, version: str = VERSION,
              runner: Callable = run) -> Path:
    # dist/<name>-<version>-arm64.dmg and its .sha256, from a built app.
    if not (app / "Contents" / "MacOS" / APP_NAME).is_file():
        raise PbmError(f"There's no built app at {app}. Run pbm build-app first.")
    target = folder / dmg_name(version)
    checksum = target.with_name(target.name + ".sha256")
    folder.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pbm-dmg-", dir=folder))
    try:
        window = work / APP_NAME
        window.mkdir()
        copied = runner([DITTO, str(app), str(window / app.name)], DMG_TIMEOUT,
                        "Copying the app took over 10 minutes.", capture_output=True, text=True)
        if copied.returncode != 0:
            raise PbmError(f"ditto couldn't copy the app: {(copied.stderr or '').strip()}")
        (window / "Applications").symlink_to("/Applications")
        shutil.copy2(READ_ME, window / READ_ME_NAME)
        made = work / target.name
        done = runner([HDIUTIL, "create", "-volname", APP_NAME, "-srcfolder", str(window),
                       "-format", "ULFO", "-fs", "HFS+", "-ov", str(made)], DMG_TIMEOUT,
                      "Making the disk image took over 10 minutes.", capture_output=True,
                      text=True)
        if done.returncode != 0:
            raise PbmError(f"hdiutil couldn't make the disk image: "
                           f"{(done.stderr or done.stdout or '').strip()}")
        (work / checksum.name).write_text(f"{sha256_of(made)}  {target.name}\n",
                                          encoding="utf-8")
        os.replace(made, target)
        os.replace(work / checksum.name, checksum)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return target
