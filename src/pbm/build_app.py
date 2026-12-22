# pbm.build_app: builds the self-contained app bundle (Phase 14). The release
# workflow runs it (`pbm build-app`, into dist/), and so does `pbm install-app`,
# which then installs the bundle, so a development build is exactly what ships.
#
#   Bilby Backup.app/Contents/
#     Info.plist
#     MacOS/Bilby Backup             the launcher (Objective-C, compiled here)
#     Library/LaunchAgents/<label>.plist   the backup's job (config.job_plist)
#     Resources/AppIcon.icns         icons.APP, drawn with Qt, packed by iconutil
#     Resources/launch.py            starts the window, or the self-test
#     Resources/python/              python-build-standalone, with pbm, PySide6-
#                                    Essentials and osxphotos, trimmed
#     Resources/bin/osxphotos        a wrapper: the bundled Python -m osxphotos
#     Resources/bin/rsync            built from the pinned source
#     Resources/licences/            what the parts are licensed under
#
# Every part is pinned (packaging/versions.toml, requirements-app.txt) and
# checked by SHA-256. Downloads are kept in config.build_cache(); nothing is
# built in the checkout (a pip install of the repo would leave build/ in it).
# The launcher runs the bundled Python in its own process, so macOS shows the
# app's name and icon, with real pid (docs/architecture.md, App bundle); inside
# the bundle sys.executable is the launcher, never a Python.
#
# Writes only the bundle (built in a temporary folder beside its target, then
# moved into place) and the cache. Never the backup's state, logs or exports.

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import tarfile
import tempfile
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from pbm import config
from pbm.config import APP_LOG, APP_LOG_FOLDER
from pbm.core import APP_NAME, VERSION, PbmError, run

BUNDLE_ID = "io.github.lemerv.bilby-backup"
MACOS_MIN = "13.0"   # SMAppService
LOG_LIMIT = 5_000_000   # bytes; the app's log moves to app.log.1 past this
ICON_SIZES = (16, 32, 128, 256, 512)   # each at 1x and 2x
XCRUN = "/usr/bin/xcrun"
ICONUTIL = "/usr/bin/iconutil"
CODESIGN = "/usr/bin/codesign"
OSASCRIPT = "/usr/bin/osascript"
ENV = "/usr/bin/env"
MAKE = "/usr/bin/make"
DOWNLOAD_TIMEOUT = 300   # seconds, for each download
CHUNK = 1 << 20

PYTHON = "python3.13"   # the bundled Python's version folder and binary
# What the app imports from Qt (QtDBus is linked by QtGui), and the plugins it
# loads: verified in the spike (docs/architecture.md, The self-contained bundle).
QT_FRAMEWORKS = {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtDBus"}
QT_MODULES = {"QtCore", "QtGui", "QtWidgets", "QtSvg"}
QT_PLUGINS = {"platforms": {"libqcocoa.dylib", "libqoffscreen.dylib"},
              "styles": None, "imageformats": {"libqsvg.dylib", "libqicns.dylib"},
              "iconengines": None}   # None: every plugin in that folder
QT_UNUSED = ("*.app", "lupdate", "lrelease", "qml*", "uic", "rcc", "balsam*", "assistant",
             "designer", "linguist", "libpyside6qml*", "Qt/qml", "Qt/translations",
             "Qt/metatypes", "Qt/libexec", "include", "typesystems", "glue", "scripts")
PYTHON_UNUSED = ("lib/python3.13/site-packages/pip", "lib/python3.13/site-packages/pip-*",
                 "lib/python3.13/test", "lib/python3.13/idlelib", "lib/python3.13/tkinter",
                 "lib/python3.13/turtledemo", "lib/python3.13/lib-dynload/_tkinter*",
                 "lib/tcl*", "lib/tk*", "lib/itcl*", "lib/thread*", "lib/libtcl*",
                 "lib/libtk*", "lib/pkgconfig", "lib/*.tbd.in", "bin/python3*-config",
                 "include", "share")
# rsync without the optional libraries, so it links only to the system's
# (configure stops without --disable-idn).
RSYNC_CONFIGURE = ("--disable-openssl", "--disable-xxhash", "--disable-zstd",
                   "--disable-lz4", "--disable-idn", "--disable-md2man")
MACH_O = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}


# --- the pins -------------------------------------------------------------------

@dataclass(frozen=True)
class Part:
    name: str
    version: str
    file: str
    url: str
    sha256: str


@dataclass(frozen=True)
class Versions:
    python: Part
    rsync: Part
    packages: dict[str, str]


def load_versions(path: Path = config.VERSIONS) -> Versions:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return Versions(
            python=Part("python", data["python"]["version"], data["python"]["file"],
                        data["python"]["url"], data["python"]["sha256"]),
            rsync=Part("rsync", data["rsync"]["version"], data["rsync"]["file"],
                       data["rsync"]["url"], data["rsync"]["sha256"]),
            packages=dict(data["packages"]))
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise PbmError(f"{path} couldn't be read: {exc}") from exc


# --- downloads, kept in the cache and checked every time --------------------------

def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(part: Part, cache: Path, opener: Callable = urllib.request.urlopen) -> Path:
    # The part's file from the cache, or downloaded into it. Either way its
    # SHA-256 must be the pinned one: a cached file that isn't is replaced.
    target = cache / part.file
    if target.is_file() and sha256(target) == part.sha256:
        return target
    cache.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{part.file}-", dir=cache)
    temporary = Path(name)
    try:
        digest = hashlib.sha256()
        with os.fdopen(fd, "wb") as out, opener(part.url, timeout=DOWNLOAD_TIMEOUT) as response:
            while chunk := response.read(CHUNK):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != part.sha256:
            raise PbmError(f"{part.file} from {part.url} isn't the pinned file: its SHA-256 is "
                           f"{digest.hexdigest()}, not {part.sha256}. Nothing was built.")
        os.replace(temporary, target)
    except OSError as exc:
        raise PbmError(f"Couldn't download {part.url}: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return target


def unpack(tarball: Path, into: Path) -> None:
    # The "data" filter refuses absolute paths, links out of the folder and
    # device files.
    try:
        with tarfile.open(tarball, mode="r") as archive:
            archive.extractall(into, filter="data")
    except (OSError, tarfile.TarError) as exc:
        raise PbmError(f"Couldn't unpack {tarball.name}: {exc}") from exc


# --- rsync, built once per pin and kept in the cache --------------------------------

def build_rsync(part: Part, cache: Path, runner: Callable = run) -> Path:
    # The folder holding the built rsync and its COPYING, for this pin.
    built = cache / f"rsync-{part.version}-{part.sha256[:12]}"
    if (built / "rsync").is_file() and (built / "COPYING").is_file():
        return built
    tarball = fetch(part, cache)
    work = Path(tempfile.mkdtemp(prefix=".rsync-", dir=cache))
    try:
        unpack(tarball, work)
        source = work / f"rsync-{part.version}"
        clean = [ENV, "-i", "PATH=/usr/bin:/bin"]
        for command, minutes in (([*clean, "./configure", *RSYNC_CONFIGURE], 10),
                                 ([*clean, MAKE, f"-j{os.cpu_count() or 4}"], 20)):
            done = runner(command, minutes * 60,
                          f"Building rsync ({command[3]}) took over {minutes} minutes.",
                          cwd=source, capture_output=True, text=True)
            if done.returncode != 0:
                raise PbmError(f"Building rsync failed at {command[3]}:\n"
                               f"{(done.stdout + done.stderr)[-2000:]}")
        ready = work / "built"
        ready.mkdir()
        shutil.copy2(source / "rsync", ready / "rsync")
        shutil.copy2(source / "COPYING", ready / "COPYING")
        shutil.rmtree(built, ignore_errors=True)
        os.rename(ready, built)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return built


# --- the bundled Python ------------------------------------------------------------

def bundled_python(resources: Path) -> Path:
    return resources / "python" / "bin" / "python3"


def site_packages(resources: Path) -> Path:
    return resources / "python" / "lib" / PYTHON / "site-packages"


def install_python(part: Part, cache: Path, resources: Path) -> None:
    # The tarball holds one folder, python/.
    unpack(fetch(part, cache), resources)
    if not bundled_python(resources).exists():
        raise PbmError(f"{part.file} has no python/bin/python3.")


def install_packages(resources: Path, cache: Path, requirements: Path = config.APP_REQUIREMENTS,
                     runner: Callable = run) -> None:
    # Every package pinned with its hashes, wheels only, nothing else
    # resolved. pip keeps its downloads in the build cache.
    done = runner([str(bundled_python(resources)), "-I", "-m", "pip", "install",
                   "--require-hashes", "--no-deps", "--only-binary", ":all:", "--no-compile",
                   "--disable-pip-version-check",
                   "--cache-dir", str(cache / "pip"), "-r", str(requirements)], 1800,
                  "Installing the app's packages took over 30 minutes.",
                  capture_output=True, text=True)
    if done.returncode != 0:
        raise PbmError(f"Installing the app's packages failed:\n{done.stderr[-3000:]}")


def install_pbm(resources: Path, package: Path = config.PACKAGE) -> None:
    # pbm itself, copied: building a wheel would need setuptools in the
    # bundled Python and leave build/ in the checkout.
    shutil.copytree(package, site_packages(resources) / "pbm",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def remove(folder: Path, patterns: tuple[str, ...]) -> None:
    for pattern in patterns:
        for path in list(folder.glob(pattern)):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()


def trim(resources: Path) -> None:
    # What the app never loads: Qt's other frameworks, modules, plugins and
    # tools; pip, Tcl/Tk and Python's tests. Each package's licence stays in
    # its dist-info.
    pyside = site_packages(resources) / "PySide6"
    for framework in (pyside / "Qt" / "lib").glob("*.framework"):
        if framework.stem not in QT_FRAMEWORKS:
            shutil.rmtree(framework)
    for module in pyside.glob("*.abi3.so"):
        name = module.name.removesuffix(".abi3.so")
        if name not in QT_MODULES:
            module.unlink()
            (pyside / f"{name}.pyi").unlink(missing_ok=True)
    remove(pyside, QT_UNUSED)
    for plugins in (pyside / "Qt" / "plugins").glob("*"):
        keep = QT_PLUGINS.get(plugins.name, set())
        if not plugins.is_dir() or keep == set():
            remove(plugins.parent, (plugins.name,))
        elif keep is not None:
            remove(plugins, tuple(p.name for p in plugins.iterdir() if p.name not in keep))
    python = resources / "python"
    remove(python, PYTHON_UNUSED)
    # Console scripts name the temporary build folder: only Python stays.
    remove(python / "bin", tuple(p.name for p in (python / "bin").iterdir()
                                 if not p.name.startswith("python")))
    remove(python, ("**/__pycache__",))


def compile_python(resources: Path, runner: Callable = run) -> None:
    # Bytecode for everything, checked by hash and never against the source,
    # so Python never writes into the signed bundle (the launcher also runs it
    # with -B).
    done = runner([str(bundled_python(resources)), "-I", "-m", "compileall", "-q", "-j", "0",
                   "--invalidation-mode", "unchecked-hash",
                   str(resources / "python" / "lib" / PYTHON)], 1200,
                  "Compiling the bundled Python took over 20 minutes.",
                  capture_output=True, text=True)
    if done.returncode != 0:
        raise PbmError(f"Compiling the bundled Python failed:\n{done.stdout[-3000:]}")


# --- the launcher -------------------------------------------------------------------

def c_string(text: str) -> str:
    # A C string literal: JSON's escapes are valid C; non-ASCII stays UTF-8.
    return json.dumps(text, ensure_ascii=False)


def applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def alert_script() -> str:
    message = (f"{APP_NAME}’s own copy of Python is missing or damaged. Download the app "
               f"again, or rebuild it with pbm install-app. Details: ~/{APP_LOG_FOLDER}/{APP_LOG}")
    return (f"display alert {applescript_string(APP_NAME + ' can’t start')} "
            f"message {applescript_string(message)}")


def launcher_source() -> str:
    paths = config.launcher_paths()
    return f"""// {APP_NAME} launcher, written by pbm.build_app. Rebuild the app rather than
// editing this file.
//
// Runs the bundle's own Python (Resources/python) in this process, with
// Resources/launch.py, so macOS shows the app's name with its real pid.
// Output goes to the app's log. `--self-test` runs pbm's self-test instead,
// with output to the terminal.
//
// `--service status|register|unregister` registers or removes the backup's
// job (its plist inside this bundle) with SMAppService, which acts for this
// bundle, and prints "status <n>" (SMAppService.Status), with "error <text>"
// first if it failed. pbm.service runs these.
//
// `--photos status|request` says whether the app may read the Photos library,
// and `request` asks macOS first if needed (pbm.setup, after an update).
//
// `--backup`, alone, is how the job runs: launchd starts this program, which
// runs `lockf -k -t 0 <lock> /bin/bash <script>` under the user's home folder
// as its child, so macOS counts the backup's file access as this app's. It
// accepts no other command. Its output is appended to launchd's log files.
// Each start touches LAST_CHECK, so the window can say when the schedule last
// checked.
// The bundle's tools (Resources/bin: osxphotos, rsync) come first on PATH. It
// exits with the child's exit code (128 + n if signal n ended it) and passes
// SIGTERM, SIGINT and SIGHUP on. It first turns on downloading evicted
// (dataless) iCloud files for itself, which the child and its children
// inherit: a launchd job starts with it off, so reads of an evicted file fail
// with EDEADLK (man setiopolicy_np).
#import <Foundation/Foundation.h>
#import <ServiceManagement/ServiceManagement.h>
#import <Photos/Photos.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <pwd.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

#define LOG_FOLDER {c_string(APP_LOG_FOLDER)}
#define LOG_NAME {c_string(APP_LOG)}
#define LOG_LIMIT {LOG_LIMIT}
#define JOB_PLIST @{c_string(config.LABEL + ".plist")}
#define BACKUP_MODE {c_string(config.BACKUP_MODE)}
#define BASH {c_string(config.BASH)}
#define LOCK {c_string(paths["lock"])}
#define SCRIPT {c_string(paths["script"])}
#define JOB_STDOUT {c_string(paths["stdout"])}
#define JOB_STDERR {c_string(paths["stderr"])}
#define LAST_CHECK {c_string(paths["last_check"])}
#define PYTHON_LIBRARY {c_string("lib/lib" + PYTHON + ".dylib")}
#ifndef BACKUP_LOCKF
#define BACKUP_LOCKF {c_string(config.LOCKF)}
#endif

static volatile pid_t backup_child = 0;
static char resources[PATH_MAX];   // Contents/Resources, resolved

static void pass_on(int signal_number) {{
    if (backup_child > 0)
        kill(backup_child, signal_number);
}}

static const char *home_folder(void) {{
    const char *home = getenv("HOME");
    if (home && *home)
        return home;
    struct passwd *user = getpwuid(getuid());
    return user ? user->pw_dir : NULL;
}}

static void make_parents(char *path) {{
    // mkdir -p of the folder holding path.
    for (char *p = path + 1; *p; p++)
        if (*p == '/') {{
            *p = 0;
            mkdir(path, 0755);
            *p = '/';
        }}
}}

static void append_to(int descriptor, const char *home, const char *relative) {{
    char path[PATH_MAX];
    snprintf(path, sizeof path, "%s/%s", home, relative);
    make_parents(path);
    int log = open(path, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (log < 0)
        return;   // left as launchd gave it
    dup2(log, descriptor);
    close(log);
}}

static void note_check(const char *home) {{
    // When the schedule last checked: this file's modification time, set now
    // (empty; never the backup's own files). Skipped if it can't be written.
    char path[PATH_MAX];
    snprintf(path, sizeof path, "%s/%s", home, LAST_CHECK);
    int note = open(path, O_WRONLY | O_CREAT | O_NOFOLLOW, 0644);
    if (note < 0)
        return;
    futimens(note, NULL);
    close(note);
}}

static int backup(void) {{
    const char *home = home_folder();
    if (!home) {{
        fprintf(stderr, "No home folder for the backup\\n");
        return 78;
    }}
    append_to(STDOUT_FILENO, home, JOB_STDOUT);
    append_to(STDERR_FILENO, home, JOB_STDERR);
    note_check(home);
    char lock[PATH_MAX], script[PATH_MAX], tools[PATH_MAX], path[PATH_MAX * 2];
    snprintf(lock, sizeof lock, "%s/%s", home, LOCK);
    snprintf(script, sizeof script, "%s/%s", home, SCRIPT);
    snprintf(tools, sizeof tools, "%s/bin", resources);
    const char *inherited = getenv("PATH");
    snprintf(path, sizeof path, "%s:%s", tools, inherited && *inherited ? inherited :
             "/usr/bin:/bin:/usr/sbin:/sbin");
    setenv("PATH", path, 1);
    char *argv[] = {{BACKUP_LOCKF, "-k", "-t", "0", lock, BASH, script, NULL}};

    // Without it the backup still runs; reads of evicted files fail as before.
    if (setiopolicy_np(IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES, IOPOL_SCOPE_PROCESS,
                       IOPOL_MATERIALIZE_DATALESS_FILES_ON) != 0)
        fprintf(stderr, "Couldn't turn on downloading evicted iCloud files: %s\\n",
                strerror(errno));
    int passed[] = {{SIGTERM, SIGINT, SIGHUP}};
    sigset_t held, none, defaults;
    sigemptyset(&held);
    sigemptyset(&none);
    struct sigaction action;
    memset(&action, 0, sizeof action);
    action.sa_handler = pass_on;
    sigemptyset(&action.sa_mask);
    for (size_t i = 0; i < sizeof passed / sizeof passed[0]; i++) {{
        sigaddset(&held, passed[i]);
        sigaction(passed[i], &action, NULL);
    }}
    // Held until the child's pid is known, so none is lost; the child starts
    // with nothing held and the default handlers.
    sigprocmask(SIG_BLOCK, &held, NULL);
    defaults = held;
    posix_spawnattr_t attributes;
    posix_spawnattr_init(&attributes);
    posix_spawnattr_setflags(&attributes, POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF);
    posix_spawnattr_setsigmask(&attributes, &none);
    posix_spawnattr_setsigdefault(&attributes, &defaults);
    pid_t child;
    int failed = posix_spawn(&child, argv[0], NULL, &attributes, argv, environ);
    posix_spawnattr_destroy(&attributes);
    if (!failed)
        backup_child = child;
    sigprocmask(SIG_UNBLOCK, &held, NULL);
    if (failed) {{
        fprintf(stderr, "Couldn't start %s: %s\\n", argv[0], strerror(failed));
        return 71;
    }}
    int status;
    while (waitpid(child, &status, 0) < 0)
        if (errno != EINTR) {{
            fprintf(stderr, "Lost track of %s: %s\\n", argv[0], strerror(errno));
            return 71;
        }}
    if (WIFEXITED(status))
        return WEXITSTATUS(status);
    if (WIFSIGNALED(status))
        return 128 + WTERMSIG(status);
    return 1;
}}

static int service(const char *mode) {{
    @autoreleasepool {{
        SMAppService *job = [SMAppService agentServiceWithPlistName:JOB_PLIST];
        NSError *error = nil;
        BOOL done = YES;
        if (strcmp(mode, "register") == 0)
            done = [job registerAndReturnError:&error];
        else if (strcmp(mode, "unregister") == 0)
            done = [job unregisterAndReturnError:&error];
        else if (strcmp(mode, "status") != 0) {{
            printf("error unknown --service mode: %s\\n", mode);
            return 64;
        }}
        if (!done)
            printf("error %s\\n", error.localizedDescription.UTF8String);
        printf("status %ld\\n", (long)job.status);
        return done ? 0 : 1;
    }}
}}

static int photos(const char *mode) {{
    // `--photos status|request`: whether this app may read the Photos library,
    // as "photos <n>" (PHAuthorizationStatus: 0 not asked, 1 restricted, 2
    // denied, 3 allowed, 4 limited). `request` shows macOS's question first if
    // it hasn't been answered for this app, waiting up to 5 minutes.
    @autoreleasepool {{
        PHAuthorizationStatus status =
            [PHPhotoLibrary authorizationStatusForAccessLevel:PHAccessLevelReadWrite];
        if (strcmp(mode, "request") == 0) {{
            if (status == PHAuthorizationStatusNotDetermined) {{
                dispatch_semaphore_t answered = dispatch_semaphore_create(0);
                __block PHAuthorizationStatus got = status;
                [PHPhotoLibrary requestAuthorizationForAccessLevel:PHAccessLevelReadWrite
                                                           handler:^(PHAuthorizationStatus now) {{
                    got = now;
                    dispatch_semaphore_signal(answered);
                }}];
                dispatch_semaphore_wait(answered,
                                        dispatch_time(DISPATCH_TIME_NOW, 300 * NSEC_PER_SEC));
                status = got;
            }}
        }} else if (strcmp(mode, "status") != 0) {{
            printf("error unknown --photos mode: %s\\n", mode);
            return 64;
        }}
        printf("photos %ld\\n", (long)status);
        return 0;
    }}
}}

static void alert(void) {{
    const char *args[] = {{{c_string(OSASCRIPT)}, "-e", {c_string(alert_script())}, NULL}};
    pid_t child = fork();
    if (child == 0) {{
        execv(args[0], (char *const *)args);
        _exit(1);
    }}
}}

static void open_log(void) {{
    // stdout and stderr to the app's log; left as they were if it can't be opened.
    const char *home = home_folder();
    char path[PATH_MAX], old[PATH_MAX];
    struct stat info;
    if (!home)
        return;
    snprintf(path, sizeof path, "%s/%s/%s", home, LOG_FOLDER, LOG_NAME);
    make_parents(path);
    if (stat(path, &info) == 0 && info.st_size > LOG_LIMIT) {{
        snprintf(old, sizeof old, "%s.1", path);
        rename(path, old);
    }}
    int log = open(path, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (log < 0)
        return;
    dup2(log, STDOUT_FILENO);
    dup2(log, STDERR_FILENO);
    close(log);
}}

int main(int argc, char **argv) {{
    char executable[PATH_MAX], resolved[PATH_MAX], raw[PATH_MAX], home[PATH_MAX];
    char library[PATH_MAX], launch[PATH_MAX];
    uint32_t size = sizeof executable;
    if (argc == 3 && strcmp(argv[1], "--service") == 0)
        return service(argv[2]);
    if (argc == 3 && strcmp(argv[1], "--photos") == 0)
        return photos(argv[2]);
    if (_NSGetExecutablePath(executable, &size) != 0 || !realpath(executable, resolved))
        return 70;
    snprintf(raw, sizeof raw, "%s/../Resources", dirname(resolved));
    if (!realpath(raw, resources))
        snprintf(resources, sizeof resources, "%s", raw);
    if (argc >= 2 && strcmp(argv[1], BACKUP_MODE) == 0) {{
        if (argc != 2) {{
            fprintf(stderr, "%s takes no arguments: it runs only the backup's lockf command\\n",
                    BACKUP_MODE);
            return 64;
        }}
        return backup();
    }}
    int self_test = argc == 2 && strcmp(argv[1], "--self-test") == 0;
    if (!self_test)
        open_log();

    snprintf(home, sizeof home, "%s/python", resources);
    snprintf(library, sizeof library, "%s/%s", home, PYTHON_LIBRARY);
    snprintf(launch, sizeof launch, "%s/launch.py", resources);
    setenv("PYTHONHOME", home, 1);
    void *python = dlopen(library, RTLD_NOW | RTLD_GLOBAL);
    int (*py_main)(int, char **) = NULL;
    if (python)
        py_main = (int (*)(int, char **))dlsym(python, "Py_BytesMain");
    if (!py_main) {{
        fprintf(stderr, "Can't load Python from %s: %s\\n", library, dlerror());
        if (!self_test)
            alert();
        return 1;
    }}
    // -I: nothing from the environment or the user's site-packages; -B: no
    // bytecode written into the signed bundle.
    char *args[] = {{argv[0], "-I", "-B", "-u", launch, self_test ? "--self-test" : NULL, NULL}};
    return py_main(self_test ? 6 : 5, args);
}}
"""


def launch_source() -> str:
    return f"""# Run by {APP_NAME}.app's launcher with the bundled Python (pbm.build_app).
import subprocess
import sys
import time
import traceback

if sys.argv[1:] == ["--self-test"]:
    from pbm.self_test import checks
    found = checks()
    for check in found:
        print(check.line(), flush=True)
    sys.exit(0 if all(check.ok for check in found) else 1)
print(f"--- {{time.strftime('%Y-%m-%d %H:%M:%S')}} starting", flush=True)
try:
    from pbm.gui.app import main
except Exception:
    traceback.print_exc()
    subprocess.run([{OSASCRIPT!r}, "-e", {alert_script()!r}], timeout=60)
    sys.exit(1)
sys.exit(main())
"""


# The bundle's osxphotos, for the script (through PATH) and pbm.albums: the
# bundled Python, never sys.executable (the launcher, inside the bundle).
OSXPHOTOS_WRAPPER = """#!/bin/sh
# osxphotos from the app's own Python (pbm.build_app).
exec "$(dirname "$0")/../python/bin/python3" -I -B -m osxphotos "$@"
"""


def compile_launcher(source: Path, target: Path, runner: Callable = run,
                     defines: tuple[str, ...] = ()) -> None:
    source.write_text(launcher_source(), encoding="utf-8")
    built = runner([XCRUN, "clang", "-O2", "-Wall", "-fobjc-arc",
                    f"-mmacosx-version-min={MACOS_MIN}", *defines,
                    "-framework", "Foundation", "-framework", "ServiceManagement",
                    "-framework", "Photos",
                    "-o", str(target), str(source)], 300,
                   "Compiling the launcher took over 5 minutes and was stopped. Try again.",
                   capture_output=True, text=True)
    if built.returncode != 0:
        raise PbmError(f"The launcher didn't compile:\n{built.stderr.strip()}")


def has_compiler(runner: Callable = run) -> bool:
    # /usr/bin/clang is a shim that offers to install the tools; ask xcrun.
    found = runner([XCRUN, "--find", "clang"], 60,
                   "Looking for the C compiler (xcrun) took over a minute. Install the Xcode "
                   "Command Line Tools (xcode-select --install), then try again.",
                   capture_output=True, text=True)
    return found.returncode == 0 and bool(found.stdout.strip())


# --- Info.plist, the icon, the job and the licences ----------------------------------

USAGE = {
    "NSPhotoLibraryUsageDescription":
        f"{APP_NAME} exports your photos and videos to your backup folder.",
    "NSRemovableVolumesUsageDescription":
        f"{APP_NAME} writes the backup to the drive you chose as its export folder.",
    "NSNetworkVolumesUsageDescription":
        f"{APP_NAME} writes the backup to the network share you chose as its export folder.",
}


def info_plist() -> dict:
    return {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "CFBundleIconFile": "AppIcon",
        "LSMinimumSystemVersion": MACOS_MIN,
        "NSHighResolutionCapable": True,
        # Since the job runs through the app, macOS counts the backup's access
        # as the app's, and refuses (kills) a Photos request from an app with
        # no reason given (found 2026-11-13, docs/backup-system.md, Whose
        # permissions the job has). macOS shows these in its prompts.
        **USAGE,
    }


def draw_iconset(iconset: Path) -> None:
    # icons.APP as the PNGs iconutil wants: each size at 1x and 2x.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    from pbm.gui.icons import APP
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841 (needed to paint)
    renderer = QSvgRenderer(QByteArray(APP.encode()))
    iconset.mkdir()
    for size in ICON_SIZES:
        for scale in (1, 2):
            pixels = size * scale
            image = QImage(pixels, pixels, QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(painter, QRectF(0, 0, pixels, pixels))
            painter.end()
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            if not image.save(str(iconset / name)):
                raise PbmError(f"couldn't save {name}")


def make_icon(work: Path, resources: Path, runner: Callable = run) -> None:
    draw_iconset(work / "AppIcon.iconset")
    packed = runner([ICONUTIL, "-c", "icns", "-o", str(resources / "AppIcon.icns"),
                     str(work / "AppIcon.iconset")], 60,
                    "iconutil took over a minute and was stopped. Try again.",
                    capture_output=True, text=True)
    if packed.returncode != 0:
        raise PbmError(f"iconutil couldn't make the icon: {packed.stderr.strip()}")


def write_job(bundle: Path) -> None:
    # The job's plist, the same for everyone: it names no paths.
    plist = config.bundle_paths(bundle, config.LABEL)["plist"]
    plist.parent.mkdir(parents=True)
    with plist.open("wb") as handle:
        plistlib.dump(config.job_plist(), handle)


def licences_text(versions: Versions) -> str:
    python, rsync = versions.python, versions.rsync
    pyside = versions.packages.get("PySide6-Essentials", "?")
    osxphotos = versions.packages.get("osxphotos", "?")
    return f"""{APP_NAME} {VERSION} and what it's built from

{APP_NAME}: MIT licence (LICENSE-{APP_NAME}.txt).
  https://github.com/lemerv/bilby-backup

Python {python.version}, python-build-standalone {python.url.split('/')[-2]}: the Python
Software Foundation licence (LICENSE-Python.txt, and the licences of the
libraries it includes).
  https://github.com/astral-sh/python-build-standalone

PySide6-Essentials and Shiboken6 {pyside}, with Qt 6: LGPLv3 (LGPL-3.0.txt, which
adds to GPL-3.0.txt). They are separate libraries in Resources/python/lib/
python3.13/site-packages/PySide6 and shiboken6, and can be replaced.
  Source: https://download.qt.io/official_releases/QtForPython/pyside6/
  Qt source: https://download.qt.io/official_releases/qt/

osxphotos {osxphotos}: MIT licence (LICENSE-osxphotos.txt).
  https://github.com/RhetTbull/osxphotos
The other Python packages osxphotos uses keep their licences in their
.dist-info folders in Resources/python/lib/python3.13/site-packages.

rsync {rsync.version}: GPLv3 (GPL-3.0.txt), built unchanged from
  {rsync.url}
  SHA-256 {rsync.sha256}
"""


def write_licences(resources: Path, versions: Versions, rsync: Path) -> None:
    folder = resources / "licences"
    folder.mkdir()
    packages = site_packages(resources)
    copies = {
        f"LICENSE-{APP_NAME}.txt": config.APP_LICENCE,
        "LICENSE-Python.txt": resources / "python" / "lib" / PYTHON / "LICENSE.txt",
        "LGPL-3.0.txt": config.LICENCES / "LGPL-3.0.txt",
        "GPL-3.0.txt": rsync / "COPYING",
        "LICENSE-osxphotos.txt": next(
            (packages.glob("osxphotos-*.dist-info/licenses/LICENSE*")),
            packages / "osxphotos-missing-licence"),
    }
    for name, source in copies.items():
        if not source.is_file():
            raise PbmError(f"The licence for {name} isn't there: {source}")
        shutil.copy2(source, folder / name)
    (folder / "README.txt").write_text(licences_text(versions), encoding="utf-8")


# --- signing, from the inside out -------------------------------------------------------

def is_mach_o(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(4) in MACH_O
    except OSError:
        return False


def code_to_sign(bundle: Path) -> tuple[list[Path], list[Path]]:
    # (every Mach-O file outside a framework, deepest first; the frameworks).
    # The launcher is signed with the bundle.
    resources = bundle / "Contents" / "Resources"
    frameworks = sorted(resources.rglob("*.framework"))
    files = [path for path in resources.rglob("*")
             if path.is_file() and not path.is_symlink() and is_mach_o(path)
             and not any(parent.suffix == ".framework" for parent in path.parents)]
    files.sort(key=lambda path: (-len(path.parts), str(path)))
    return files, frameworks


def sign(bundle: Path, identity: Optional[str], runner: Callable = run) -> None:
    # Ad hoc ("-") without an identity. Any later change in Resources needs
    # the bundle signed again.
    files, frameworks = code_to_sign(bundle)
    batches = [files[i:i + 200] for i in range(0, len(files), 200)]
    for paths in (*batches, frameworks, [bundle]):
        if not paths:
            continue
        signed = runner([CODESIGN, "--force", "-s", identity or "-", *map(str, paths)], 600,
                        "codesign took over 10 minutes and was stopped. Try again.",
                        capture_output=True, text=True)
        if signed.returncode != 0:
            raise PbmError(f"codesign couldn't sign the app: {signed.stderr.strip()[-2000:]}")


def verify(bundle: Path, runner: Callable = run) -> None:
    done = runner([CODESIGN, "--verify", "--deep", "--strict", str(bundle)], 600,
                  "codesign took over 10 minutes to check the app.",
                  capture_output=True, text=True)
    if done.returncode != 0:
        raise PbmError(f"The app's signature doesn't check out: {done.stderr.strip()[-2000:]}")


# --- putting it together -----------------------------------------------------------------

@dataclass(frozen=True)
class Steps:
    # The slow parts, which tests replace: each takes the bundle's Resources.
    python: Callable[[Path], None]
    packages: Callable[[Path], None]
    rsync: Callable[[], Path]   # the folder with the built rsync and its COPYING
    compile: Callable[[Path], None]


def real_steps(versions: Versions, cache: Path, runner: Callable = run) -> Steps:
    return Steps(python=lambda resources: install_python(versions.python, cache, resources),
                 packages=lambda resources: install_packages(resources, cache, runner=runner),
                 rsync=lambda: build_rsync(versions.rsync, cache, runner),
                 compile=lambda resources: compile_python(resources, runner))


def build(target: Path, identity: Optional[str] = None, runner: Callable = run,
          steps: Optional[Steps] = None, versions: Optional[Versions] = None) -> Path:
    # Builds the bundle at target, which mustn't exist: in a temporary folder
    # beside it, moved into place only when it's signed and checked.
    if target.exists() or target.is_symlink():
        raise PbmError(f"{target} is already there.")
    if not has_compiler(runner):
        raise PbmError("Building the app needs a C compiler. Install the Xcode Command Line "
                       "Tools with xcode-select --install, then run this again.")
    versions = versions or load_versions()
    steps = steps or real_steps(versions, config.build_cache(), runner)
    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pbm-build-", dir=target.parent))
    try:
        bundle = work / target.name
        contents = bundle / "Contents"
        resources = contents / "Resources"
        (contents / "MacOS").mkdir(parents=True)
        resources.mkdir()

        steps.python(resources)
        steps.packages(resources)
        install_pbm(resources)
        trim(resources)
        steps.compile(resources)
        tools = resources / "bin"
        tools.mkdir()
        rsync = steps.rsync()
        shutil.copy2(rsync / "rsync", tools / "rsync")
        (tools / "osxphotos").write_text(OSXPHOTOS_WRAPPER, encoding="utf-8")
        (tools / "osxphotos").chmod(0o755)
        write_licences(resources, versions, rsync)

        compile_launcher(work / "launcher.m", contents / "MacOS" / APP_NAME, runner)
        (resources / "launch.py").write_text(launch_source(), encoding="utf-8")
        write_job(bundle)
        make_icon(work, resources, runner)
        with (contents / "Info.plist").open("wb") as handle:
            plistlib.dump(info_plist(), handle)

        sign(bundle, identity, runner)
        verify(bundle, runner)
        os.rename(bundle, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return target


def build_dist(identity: Optional[str] = None, folder: Path = config.DIST,
               runner: Callable = run, steps: Optional[Steps] = None) -> Path:
    # `pbm build-app`: dist/<name>.app, replacing an earlier build there only
    # once the new one is ready.
    target = folder / f"{APP_NAME}.app"
    folder.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pbm-dist-", dir=folder))
    try:
        built = build(work / target.name, identity, runner, steps)
        if target.exists():
            os.rename(target, work / "earlier.app")
        os.rename(built, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return target


def size_of(folder: Path) -> int:
    return sum(path.lstat().st_size for path in folder.rglob("*") if not path.is_dir())
