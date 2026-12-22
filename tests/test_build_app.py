# pbm.build_app: the self-contained bundle (Phase 14). Nothing here downloads,
# runs pip or builds the real rsync: the slow steps are conftest.build_steps,
# downloads come from a stand-in opener, and the cache is PBM_BUILD_CACHE in
# tmp_path. The full build (clang, iconutil, codesign) is skipped without them.

import hashlib
import io
import plistlib
import re
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbm import build_app, config
from pbm.build_app import Part, fetch, load_versions
from pbm.core import APP_NAME, PbmError, run


def can_build() -> bool:
    try:
        return subprocess.run(["/usr/bin/xcrun", "--find", "clang"], capture_output=True,
                              timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


needs_tools = pytest.mark.skipif(not can_build(), reason="needs macOS and clang")


# --- the pins ----------------------------------------------------------------------

def test_the_pins_agree_and_every_requirement_is_hashed():
    versions = load_versions()
    assert versions.python.version in versions.python.file
    assert versions.python.url.endswith(versions.python.file.replace("+", "%2B"))
    assert versions.rsync.url.endswith(versions.rsync.file)
    assert all(re.fullmatch(r"[0-9a-f]{64}", part.sha256)
               for part in (versions.python, versions.rsync))
    wanted = (config.REPO / "packaging" / "requirements-app.in").read_text()
    locked = config.APP_REQUIREMENTS.read_text()
    for name, version in versions.packages.items():
        assert f"{name}=={version}" in wanted
        assert f"{name.lower()}=={version} \\" in locked
    # pip --require-hashes: every pinned line goes on to its hashes.
    pins = re.findall(r"^([A-Za-z0-9_.-]+)==(\S+) \\\n\s+--hash=sha256:[0-9a-f]{64}", locked,
                      re.MULTILINE)
    lines = re.findall(r"^[A-Za-z0-9_.-]+==", locked, re.MULTILINE)
    assert len(pins) == len(lines) > 10


def test_unreadable_pins_are_explained(tmp_path):
    (tmp_path / "versions.toml").write_text("[python]\nversion = 1\n")
    with pytest.raises(PbmError, match="couldn't be read"):
        load_versions(tmp_path / "versions.toml")


def test_package_data_ships_the_script_and_icons():
    # Without them an installed pbm (the bundle's) has no script and no icons.
    text = (config.REPO / "pyproject.toml").read_text()
    assert '"backup_system/*.sh"' in text and '"app_icons/*.svg"' in text


# --- downloads ---------------------------------------------------------------------------

def part_for(data: bytes, name: str = "thing.tar.gz") -> Part:
    return Part("thing", "1", name, f"https://example.invalid/{name}",
                hashlib.sha256(data).hexdigest())


def opener_for(data: bytes, seen: list):
    def opener(url, timeout):
        seen.append((url, timeout))
        return io.BytesIO(data)
    return opener


def test_a_download_is_kept_only_if_its_hash_is_the_pinned_one(tmp_path):
    cache = config.build_cache()
    assert cache == tmp_path / "build-cache"               # tests never use the real cache
    data = b"the pinned file"
    part, seen = part_for(data), []
    path = fetch(part, cache, opener_for(data, seen))
    assert path == cache / part.file and path.read_bytes() == data and len(seen) == 1
    assert fetch(part, cache, opener_for(b"never read", seen)) == path and len(seen) == 1

    path.write_bytes(b"changed in the cache")              # replaced, never trusted
    assert fetch(part, cache, opener_for(data, seen)).read_bytes() == data and len(seen) == 2

    other = part_for(b"what was pinned", "other.tar.gz")
    with pytest.raises(PbmError, match="isn't the pinned file"):
        fetch(other, cache, opener_for(b"something else", seen))
    assert sorted(p.name for p in cache.iterdir()) == [part.file]   # nothing left behind

    def offline(url, timeout):
        raise OSError("no network")
    with pytest.raises(PbmError, match="Couldn't download"):
        fetch(other, cache, offline)
    assert sorted(p.name for p in cache.iterdir()) == [part.file]


def tarball(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755
            archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


def test_rsync_is_built_cleanly_once_per_pin(tmp_path, monkeypatch):
    cache = config.build_cache()
    data = tarball({"rsync-9.9/configure": b"#!/bin/sh\n", "rsync-9.9/COPYING": b"GPLv3\n"})
    part = Part("rsync", "9.9", "rsync-9.9.tar.gz", "https://example.invalid/r.tar.gz",
                hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(build_app, "fetch", lambda part_, cache_: (
        cache_.mkdir(parents=True, exist_ok=True),
        (cache_ / part_.file).write_bytes(data))[0] or cache_ / part_.file)
    commands = []

    def runner(command, timeout, message, cwd=None, **kwargs):
        commands.append(command)
        if "make" in command[3]:
            (Path(cwd) / "rsync").write_bytes(b"built")
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    built = build_app.build_rsync(part, cache, runner)
    assert (built / "rsync").read_bytes() == b"built" and (built / "COPYING").exists()
    configure = commands[0]
    assert configure[:3] == ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin"]   # a clean environment
    assert set(configure[4:]) == {"--disable-openssl", "--disable-xxhash", "--disable-zstd",
                                  "--disable-lz4", "--disable-idn", "--disable-md2man"}
    assert build_app.build_rsync(part, cache, runner) == built and len(commands) == 2
    assert [p.name for p in cache.iterdir() if p.name.startswith(".")] == []

    def fails(command, timeout, message, cwd=None, **kwargs):
        return SimpleNamespace(returncode=1, stdout="checking...", stderr="no compiler")
    with pytest.raises(PbmError, match="configure"):
        build_app.build_rsync(Part("rsync", "9.9", part.file, part.url, "0" * 64), cache, fails)


# --- trimming and signing -------------------------------------------------------------------

def make(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_trim_keeps_only_what_the_app_loads(tmp_path):
    resources = tmp_path / "Resources"
    python = resources / "python"
    site = python / "lib" / "python3.13" / "site-packages"
    pyside = site / "PySide6"
    for name in ("QtCore", "QtGui", "QtWidgets", "QtSvg", "QtDBus", "QtQml", "QtNetwork"):
        make(pyside / "Qt" / "lib" / f"{name}.framework" / name)
        make(pyside / f"{name}.abi3.so")
        make(pyside / f"{name}.pyi")
    for plugin in ("platforms/libqcocoa.dylib", "platforms/libqoffscreen.dylib",
                   "platforms/libqminimal.dylib", "styles/libqmacstyle.dylib",
                   "imageformats/libqsvg.dylib", "imageformats/libqicns.dylib",
                   "imageformats/libqjpeg.dylib", "iconengines/libqsvgicon.dylib",
                   "sqldrivers/libqsqlite.dylib"):
        make(pyside / "Qt" / "plugins" / plugin)
    for unused in ("Designer.app/x", "Qt/qml/x", "Qt/translations/x", "lupdate", "include/x"):
        make(pyside / unused)
    make(pyside / "__init__.py")
    for unused in ("site-packages/pip/__init__.py", "site-packages/pip-26.dist-info/RECORD",
                   "test/x.py", "idlelib/x.py", "tkinter/x.py",
                   "lib-dynload/_tkinter.cpython-313-darwin.so", "os.py",
                   "__pycache__/os.cpython-313.pyc", "site-packages/osxphotos/__init__.py",
                   "site-packages/osxphotos-0.78.0.dist-info/licenses/LICENSE"):
        make(python / "lib" / "python3.13" / unused)
    for name in ("libtcl9.0.dylib", "libtcl9tk9.0.dylib", "tcl9.0/x", "libpython3.13.dylib",
                 "libpython3.13.tbd.in", "pkgconfig/python3.pc"):
        make(python / "lib" / name)
    for name in ("python3", "python3.13", "python3-config", "python3.13-config", "pip3",
                 "osxphotos", "pyside6-designer"):
        make(python / "bin" / name)

    build_app.trim(resources)
    left = sorted(str(p.relative_to(resources)) for p in resources.rglob("*") if p.is_file())
    qt = "python/lib/python3.13/site-packages/PySide6"
    assert left == sorted([
        "python/bin/python3", "python/bin/python3.13", "python/lib/libpython3.13.dylib",
        "python/lib/python3.13/os.py",
        "python/lib/python3.13/site-packages/osxphotos/__init__.py",
        "python/lib/python3.13/site-packages/osxphotos-0.78.0.dist-info/licenses/LICENSE",
        f"{qt}/__init__.py",
        *(f"{qt}/{name}.abi3.so" for name in ("QtCore", "QtGui", "QtWidgets", "QtSvg")),
        *(f"{qt}/{name}.pyi" for name in ("QtCore", "QtGui", "QtWidgets", "QtSvg")),
        *(f"{qt}/Qt/lib/{name}.framework/{name}"
          for name in ("QtCore", "QtGui", "QtWidgets", "QtSvg", "QtDBus")),
        *(f"{qt}/Qt/plugins/{plugin}" for plugin in (
            "platforms/libqcocoa.dylib", "platforms/libqoffscreen.dylib",
            "styles/libqmacstyle.dylib", "imageformats/libqsvg.dylib",
            "imageformats/libqicns.dylib", "iconengines/libqsvgicon.dylib")),
    ])


def test_signing_goes_from_the_inside_out(tmp_path):
    bundle = tmp_path / "A.app"
    resources = bundle / "Contents" / "Resources"
    mach_o = b"\xcf\xfa\xed\xfe" + b"\0" * 12
    deep = make(resources / "python/lib/python3.13/lib-dynload/_ssl.so", mach_o)
    library = make(resources / "python/lib/libpython3.13.dylib", mach_o)
    python = make(resources / "python/bin/python3.13", mach_o)
    rsync = make(resources / "bin/rsync", mach_o)
    framework = resources / "python/Qt/lib/QtCore.framework"
    make(framework / "Versions/A/QtCore", mach_o)          # signed with its framework
    make(resources / "launch.py", b"print()")              # not code
    make(resources / "bin/osxphotos", b"#!/bin/sh\n")
    seen = []

    def runner(command, *args, **kwargs):
        seen.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    build_app.sign(bundle, None, runner)
    assert [command[:4] for command in seen] == [["/usr/bin/codesign", "--force", "-s", "-"]] * 3
    assert seen[0][4:] == [str(deep), str(python), str(library), str(rsync)]   # deepest first
    assert seen[1][4:] == [str(framework)] and seen[2][4:] == [str(bundle)]
    build_app.sign(bundle, "ABC", runner)
    assert seen[-1][:4] == ["/usr/bin/codesign", "--force", "-s", "ABC"]

    def refuses(command, *args, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="no identity")
    with pytest.raises(PbmError, match="no identity"):
        build_app.sign(bundle, "ABC", refuses)


# --- what the bundle holds ------------------------------------------------------------------

def test_the_osxphotos_wrapper_runs_the_bundled_python():
    lines = build_app.OSXPHOTOS_WRAPPER.splitlines()
    assert lines[0] == "#!/bin/sh"
    assert lines[-1] == 'exec "$(dirname "$0")/../python/bin/python3" -I -B -m osxphotos "$@"'


def test_launch_py_runs_the_window_or_the_self_test():
    source = build_app.launch_source()
    compile(source, "launch.py", "exec")
    assert "from pbm.gui.app import main" in source
    assert 'sys.argv[1:] == ["--self-test"]' in source and "from pbm.self_test" in source


@needs_tools
def test_a_dist_build_has_every_part_and_replaces_the_earlier_one(tmp_path, build_steps):
    dist = tmp_path / "dist"
    app = build_app.build_dist(folder=dist, steps=build_steps)
    assert app == dist / f"{APP_NAME}.app" and [p.name for p in dist.iterdir()] == [app.name]
    contents = app / "Contents"
    resources = contents / "Resources"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == build_app.BUNDLE_ID
    job = plistlib.loads(config.bundle_paths(app, config.LABEL)["plist"].read_bytes())
    assert job == config.job_plist()
    assert (resources / "bin" / "osxphotos").read_text() == build_app.OSXPHOTOS_WRAPPER
    assert (resources / "bin" / "rsync").stat().st_mode & 0o111
    assert not (resources / "python" / "bin" / "pip3").exists()            # trimmed
    package = resources / "python/lib/python3.13/site-packages/pbm"
    assert (package / "backup_system" / config.SCRIPT_NAME).read_bytes() == \
        config.SCRIPT_SOURCE.read_bytes()
    assert not list(package.rglob("__pycache__"))
    licences = sorted(p.name for p in (resources / "licences").iterdir())
    assert licences == sorted(["README.txt", f"LICENSE-{APP_NAME}.txt", "LICENSE-Python.txt",
                               "LGPL-3.0.txt", "GPL-3.0.txt", "LICENSE-osxphotos.txt"])
    readme = (resources / "licences" / "README.txt").read_text()
    versions = load_versions()
    assert versions.rsync.url in readme and versions.rsync.sha256 in readme
    assert run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], 60,
               "codesign", capture_output=True).returncode == 0
    # Without Python the app says so, rather than opening nothing.
    done = run([str(contents / "MacOS" / APP_NAME), "--self-test"], 30, "launcher",
               capture_output=True, text=True)
    assert done.returncode == 1 and "Can't load Python" in done.stderr

    earlier = (contents / "Info.plist").stat().st_ino
    again = build_app.build_dist(folder=dist, steps=build_steps)
    assert again == app and (contents / "Info.plist").stat().st_ino != earlier
    assert [p.name for p in dist.iterdir()] == [app.name]


@needs_tools
def test_a_failed_build_leaves_nothing(tmp_path, build_steps):
    from dataclasses import replace

    def broken(resources):
        raise PbmError("pip failed")
    with pytest.raises(PbmError, match="pip failed"):
        build_app.build(tmp_path / "out" / "A.app", steps=replace(build_steps, packages=broken))
    assert list((tmp_path / "out").iterdir()) == []
    (tmp_path / "out" / "A.app").mkdir()
    with pytest.raises(PbmError, match="already there"):
        build_app.build(tmp_path / "out" / "A.app", steps=build_steps)


# --- the self-test --------------------------------------------------------------------------

def test_the_self_test_checks_the_bundles_own_tools(tmp_path, monkeypatch):
    from pbm import self_test
    app = tmp_path / "A.app"
    assert self_test.checks(None)[0].ok is False                # not run from a bundle
    seen = []

    def runner(command, *args, **kwargs):
        seen.append(command)
        out = {"osxphotos": "osxphotos, version 0.78.0\n",
               "rsync": "rsync  version 3.5.2  protocol version 32\n"}[Path(command[0]).name]
        return SimpleNamespace(returncode=0, stdout=out, stderr="")
    monkeypatch.setattr(self_test.sys, "prefix", str(app / "Contents/Resources/python"))
    found = self_test.checks(app, runner)
    assert [check.ok for check in found] == [True, True, True, True, True], found
    tools = app / "Contents/Resources/bin"
    assert seen == [[str(tools / "osxphotos"), "--version"], [str(tools / "rsync"), "--version"]]
    digest = hashlib.sha256(config.SCRIPT_SOURCE.read_bytes()).hexdigest()
    assert found[-1].line() == f"ok script sha256 {digest}"

    def missing(command, *args, **kwargs):
        raise PbmError(f"Couldn't run {command[0]}: no such file")
    monkeypatch.setattr(self_test.sys, "prefix", "/opt/homebrew")
    found = self_test.checks(app, missing)
    assert [check.ok for check in found] == [False, True, False, False, True]
    assert found[2].line().startswith("failed osxphotos: Couldn't run")
