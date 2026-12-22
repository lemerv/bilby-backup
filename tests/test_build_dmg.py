# pbm build-dmg: the release's disk image, made with the real hdiutil from a
# stand-in app in tmp_path, and the install text that goes with it.
import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from pbm import build_dmg, config
from pbm.core import APP_NAME, PbmError, run

needs_hdiutil = pytest.mark.skipif(not Path(build_dmg.HDIUTIL).exists(), reason="needs macOS")
XATTR = 'xattr -dr com.apple.quarantine "/Applications/Bilby Backup.app"'


def stand_in_app(folder: Path) -> Path:
    app = folder / f"{APP_NAME}.app"
    launcher = app / "Contents" / "MacOS" / APP_NAME
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\n")
    launcher.chmod(0o755)
    return app


def test_the_name_says_version_and_architecture():
    assert build_dmg.dmg_name("0.3.0") == "Bilby-Backup-0.3.0-arm64.dmg"


def test_without_a_built_app_it_says_what_to_do(tmp_path):
    with pytest.raises(PbmError, match="pbm build-app"):
        build_dmg.build_dmg(tmp_path / "none.app", tmp_path / "dist")
    assert not (tmp_path / "dist").exists()


@needs_hdiutil
def test_the_dmg_holds_the_app_applications_and_read_me(tmp_path):
    dist = tmp_path / "dist"
    app = stand_in_app(tmp_path)
    dmg = build_dmg.build_dmg(app, dist, "9.9.9")
    assert dmg == dist / "Bilby-Backup-9.9.9-arm64.dmg"
    checksum = (dist / f"{dmg.name}.sha256").read_text()
    assert checksum == f"{hashlib.sha256(dmg.read_bytes()).hexdigest()}  {dmg.name}\n"
    assert sorted(p.name for p in dist.iterdir()) == [dmg.name, f"{dmg.name}.sha256"]
    mount = tmp_path / "mount"
    mount.mkdir()
    attached = run([build_dmg.HDIUTIL, "attach", "-readonly", "-nobrowse", "-mountpoint",
                    str(mount), str(dmg)], 120, "hdiutil attach", capture_output=True)
    assert attached.returncode == 0
    try:
        names = sorted(os.listdir(mount))
        assert {f"{APP_NAME}.app", "Applications", "Read Me First.txt"} <= set(names)
        assert os.readlink(mount / "Applications") == "/Applications"
        assert os.access(mount / f"{APP_NAME}.app/Contents/MacOS/{APP_NAME}", os.X_OK)
        assert XATTR in (mount / "Read Me First.txt").read_text()
    finally:
        subprocess.run([build_dmg.HDIUTIL, "detach", str(mount)], capture_output=True,
                       timeout=120)
    # Again: the earlier pair is replaced, with nothing left beside it.
    build_dmg.build_dmg(app, dist, "9.9.9")
    assert sorted(p.name for p in dist.iterdir()) == [dmg.name, f"{dmg.name}.sha256"]


def test_a_failed_image_leaves_nothing(tmp_path):
    app = stand_in_app(tmp_path)

    def runner(command, *args, **kwargs):
        if command[0] == build_dmg.HDIUTIL:
            return subprocess.CompletedProcess(command, 1, "", "no space")
        return run(command, *args, **kwargs)
    with pytest.raises(PbmError, match="no space"):
        build_dmg.build_dmg(app, tmp_path / "dist", "9.9.9", runner)
    assert list((tmp_path / "dist").iterdir()) == []


def test_every_install_text_gives_the_same_steps():
    # Read Me First, every release's notes and the README say the same.
    texts = {"read me": build_dmg.READ_ME.read_text(),
             "release notes": (config.REPO / "packaging/release-notes-footer.md").read_text(),
             "README": (config.REPO / "README.md").read_text()}
    for name, text in texts.items():
        assert XATTR in text, name
        assert "Open Anyway" in text and "Privacy & Security" in text, name
        assert "notarized" in text, name


def test_the_apps_version_is_pyprojects():
    # The release workflow checks the tag against pyproject.toml; the app and
    # the DMG's name use core.VERSION.
    import tomllib

    from pbm.core import VERSION
    with (config.REPO / "pyproject.toml").open("rb") as stream:
        assert tomllib.load(stream)["project"]["version"] == VERSION


def test_the_workflows_pin_every_action_by_commit():
    import re
    for path in (config.REPO / ".github/workflows").glob("*.yml"):
        for used in re.findall(r"uses:\s*(\S+)", path.read_text()):
            if used.startswith("./"):
                continue
            assert re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", used), (path.name, used)
