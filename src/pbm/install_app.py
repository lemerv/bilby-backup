# `pbm install-app`: builds ~/Applications/Photos Backup.app, a small bundle
# that opens the window with this project's .venv. Not a frozen app: the code,
# Python and every library stay where they are, so the app runs whatever is
# checked out.
#
#   Photos Backup.app/Contents/
#     Info.plist
#     MacOS/Photos Backup           a tiny launcher (Objective-C, compiled here)
#     Resources/launch.py           imports pbm.gui and starts it, or shows an alert
#     Resources/AppIcon.icns        icons.APP, drawn with Qt, packed by iconutil
#     Library/LaunchAgents/<label>.plist   the backup's job (config.job_plist)
#
# Since Phase 6 the backup is the app's: the job is registered with
# SMAppService, which acts for the bundle of the process that calls it, so the
# launcher has --service status|register|unregister modes (pbm.service runs
# them). The job itself starts the launcher (--backup), which runs lockf and
# the script beneath it, so macOS counts the backup's file access as the app's.
# The bundle is signed with config.SIGNING_IDENTITY when the keychain has it,
# so macOS keeps the app's permissions across rebuilds; ad hoc otherwise.
#
# Why compiled: the launcher loads the Homebrew Python framework and runs
# Python inside its own process, so macOS shows the bundle's name and icon in
# the Dock, the menu bar and Activity Monitor. Two simpler designs fail:
#   - running .venv/bin/python: Homebrew's python is a stub that re-executes
#     Python.app's binary, so macOS shows the app as "Python"
#   - a shell script that execs a copy of the interpreter: the name is right,
#     but Accessibility sees a process "python" with pid 0, so window managers
#     (Rectangle and the like) can't find its windows
# __PYVENV_LAUNCHER__ is how Homebrew's stub tells the interpreter which venv it
# was started from; the launcher does the same.
#
# Python is loaded through Homebrew's opt path, which survives patch upgrades.
# If it moves anyway, the launcher shows an alert asking for `pbm install-app`
# again.
#
# This writes the script in Application Support (atomic replacement) and the bundle
# (built in a temporary folder beside it, then
# swapped in, with the caller holding the backup's lock) and, from the
# launcher, the app's own log. The backup's state, logs, settings and export
# database are never touched here. The app was called Photos Backup Monitor
# until Phase 6: a bundle of that name is removed after the new one is in, only
# if its bundle id is ours. Its bundle id was local.photos-backup-monitor and
# its job's label config.OLD_LABEL until 2026-11-13, renamed so macOS makes
# fresh background-item records (docs/backup-system.md, The job's label).

from __future__ import annotations

import difflib
import json
import os
import plistlib
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from pbm import config, launchd, service
from pbm.config import APP_LOG, APP_LOG_FOLDER, Config
from pbm.core import APP_NAME, VERSION, PbmError, run

BUNDLE_ID = "local.photos-backup"
OLD_BUNDLE_IDS = ("local.photos-backup-monitor",)   # earlier ids of this app, still ours
OLD_NAMES = ("Photos Backup Monitor",)   # earlier names of this app, removed if ours
FOLDER = "~/" + config.APP_FOLDER
LOG_LIMIT = 5_000_000   # bytes; the log moves to app.log.1 past this
XCRUN = "/usr/bin/xcrun"
ICONUTIL = "/usr/bin/iconutil"
TOUCH = "/usr/bin/touch"
OSASCRIPT = "/usr/bin/osascript"
CODESIGN = "/usr/bin/codesign"
SECURITY = "/usr/bin/security"
MACOS_MIN = "13.0"   # SMAppService
ICON_SIZES = (16, 32, 128, 256, 512)   # each at 1x and 2x


@dataclass(frozen=True)
class InstallPlan:
    app: Path
    venv: Path
    python_library: Path   # the framework's shared library, loaded by the launcher
    exists: bool           # an earlier build is there, to be replaced
    old: tuple[Path, ...] = ()   # the app under an earlier name, ours, to be removed
    # The SHA-1 of config.SIGNING_IDENTITY's certificate when the keychain has
    # it as a valid code-signing identity; None signs ad hoc.
    identity: Optional[str] = None


def signing_identity(runner: Callable = run) -> Optional[str]:
    # Reads only. A fixed identity keeps the app's permissions (iCloud Drive)
    # across rebuilds; ad hoc gives every build a new one, so macOS may treat
    # it as a new app. `-v` lists only identities the system trusts.
    try:
        found = runner([SECURITY, "find-identity", "-v", "-p", "codesigning"], 30,
                       "Looking for the signing certificate took over 30 seconds.",
                       capture_output=True, text=True)
    except PbmError:
        return None
    if found.returncode != 0:
        return None
    for line in found.stdout.splitlines():
        parts = line.split(None, 2)   # "1)", the SHA-1, the quoted name
        if len(parts) == 3 and parts[2].strip() == f'"{config.SIGNING_IDENTITY}"':
            return parts[1]
    return None


def signing_text(plan: InstallPlan) -> str:
    if plan.identity:
        return f"signed with the certificate {config.SIGNING_IDENTITY}"
    return (f"signed ad hoc: the certificate {config.SIGNING_IDENTITY} isn't in the keychain, "
            "so macOS may ask again for the app's permissions after each rebuild, or refuse "
            "the backup's iCloud Drive reads. To keep them, make the certificate once "
            "(docs/new-mac.md, Signing certificate) and run this again.")


def framework_library() -> Optional[Path]:
    library = Path(sys.base_prefix) / "Python"
    return library if library.is_file() else None


def has_compiler(runner: Callable = run) -> bool:
    # /usr/bin/clang is a shim that offers to install the tools; ask xcrun.
    found = runner([XCRUN, "--find", "clang"], 60,
                   "Looking for the C compiler (xcrun) took over a minute. Install the Xcode "
                   "Command Line Tools (xcode-select --install), then try again.",
                   capture_output=True, text=True)
    return found.returncode == 0 and bool(found.stdout.strip())


def is_our_app(app: Path) -> bool:
    try:
        with (app / "Contents" / "Info.plist").open("rb") as handle:
            return plistlib.load(handle).get("CFBundleIdentifier") in (BUNDLE_ID,
                                                                      *OLD_BUNDLE_IDS)
    except (OSError, plistlib.InvalidFileException):
        return False


def plan_install(folder: Path, runner: Callable = run) -> InstallPlan:
    if sys.prefix == sys.base_prefix:
        raise PbmError("Run this with the project's virtual environment: "
                       ".venv/bin/pbm install-app")
    library = framework_library()
    if library is None:
        raise PbmError(f"{sys.base_prefix} isn't a framework build of Python, so the app "
                       "can't be built from it.")
    if not has_compiler(runner):
        raise PbmError("Building the app needs a C compiler. Install the Xcode Command Line "
                       "Tools with xcode-select --install, then run this again.")
    app = folder.expanduser().resolve() / f"{APP_NAME}.app"
    if app.exists() and not is_our_app(app):
        raise PbmError(f"{app} is there and wasn't made by pbm. Move it away first.")
    old = tuple(path for name in OLD_NAMES
                if is_our_app(path := app.parent / f"{name}.app"))
    return InstallPlan(app, Path(sys.prefix), library, app.exists(), old,
                       signing_identity(runner))


# --- what installing changes in the backup -------------------------------------------

@dataclass(frozen=True)
class BackupChanges:
    runs_from: str                 # what runs the backup now, in words
    script_diff: tuple[str, ...]   # unified diff, what runs now → what the app ships
    plist_diff: tuple[str, ...]
    registration: Optional[str]    # the installed app's job (service.STATUSES), if it has one
    legacy: bool                   # the old LaunchAgent is there: offer to migrate after
    agent: launchd.AgentState
    reregister: bool               # registered and its plist changes: registered again
    offer_setup: bool              # nothing runs the backup: offer to set it up after
    # The installed app's job under config.OLD_LABEL, registered or loaded:
    # unregistered before the new bundle goes in (its launcher knows that label).
    retire: bool = False
    earlier_agent: Optional[launchd.AgentState] = None
    moves_script: bool = False     # pre-move bundle's Resources → Application Support

    @property
    def refused(self) -> Optional[str]:
        for agent in (self.agent, self.earlier_agent):
            if agent is None:
                continue
            if agent.running:
                pid = f" (pid {agent.pid})" if agent.pid else ""
                return f"A backup is running now{pid}. Run this again once it has finished."
            if agent.loaded is None or (agent.loaded and agent.running is None):
                return (f"Couldn't ask launchd whether a backup is running "
                        f"({agent.error or 'no answer'}). Try again in a moment.")
        return None


def text_of(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def plist_text(path: Path) -> str:
    # The plist as XML, whatever form it's saved in, so a diff is readable.
    try:
        with path.open("rb") as handle:
            return plistlib.dumps(plistlib.load(handle)).decode()
    except (OSError, ValueError):
        return ""


def diff(old: str, new: str, old_name: str, new_name: str) -> tuple[str, ...]:
    return tuple(difflib.unified_diff(old.splitlines(), new.splitlines(), old_name, new_name,
                                      lineterm=""))


def backup_changes(plan: InstallPlan, cfg: Config, runner: Callable = run) -> BackupChanges:
    # Reads only: what runs the backup now, and how the new bundle differs.
    job = config.job_plist(plan.app)
    new_plist = plistlib.dumps(job).decode()
    installed = config.bundle_paths(plan.app, cfg.label)["plist"]
    earlier = config.bundle_paths(plan.app, config.OLD_LABEL)["plist"]
    has_earlier = (not cfg.legacy and cfg.label != config.OLD_LABEL and earlier.exists()
                   and not installed.exists())
    # Only a bundle that holds the job has the launcher's --service modes; an
    # earlier build would open the window instead. The installed launcher
    # answers for the plist name built into it: the earlier label's, if that's
    # the plist the bundle holds.
    asked = (service.registration(cfg, runner).status
             if installed.exists() or has_earlier else None)
    registration = asked if installed.exists() else None
    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    earlier_agent = (launchd.read(cfg.launchctl, f"{cfg.domain}/{config.OLD_LABEL}", runner)
                     if has_earlier else None)
    retire = has_earlier and (asked in ("enabled", "requires approval")
                              or bool(earlier_agent and earlier_agent.loaded))
    current_plist = earlier if has_earlier else cfg.plist
    current_script = cfg.script
    if has_earlier:
        try:
            current_script = config.read_plist(current_plist).script or current_script
        except (OSError, ValueError):
            pass
    if cfg.legacy:
        runs_from = f"the old LaunchAgent ({cfg.legacy_plist})"
    elif retire:
        runs_from = f"the app's job under its earlier name, {config.OLD_LABEL} ({plan.app})"
    elif registration == "enabled":
        runs_from = f"the app's job, registered with launchd ({plan.app})"
    elif agent.loaded:
        runs_from = f"a job launchd has loaded ({cfg.target})"
    else:
        runs_from = "nothing: the backup isn't set up"
    new_name = f"{plan.app.name}: {{}}"
    plist_diff = diff(plist_text(current_plist), new_plist, str(current_plist),
                      new_name.format(installed.name))
    return BackupChanges(
        runs_from=runs_from,
        script_diff=diff(text_of(current_script),
                         config.SCRIPT_SOURCE.read_text(encoding="utf-8"),
                         str(current_script), str(config.default_paths(Path.home(),
                                                                      cfg.label)["script"])),
        plist_diff=plist_diff,
        registration=registration, legacy=cfg.legacy, agent=agent,
        # Only a changed plist: launchd keeps the plist it loaded until the job
        # is registered again. Registering again doesn't help a rebuild whose
        # code signature changed: macOS keeps the old build's record until a
        # start has been refused (docs/backup-system.md, The rebuild problem).
        reregister=registration == "enabled" and not cfg.legacy and bool(plist_diff),
        offer_setup=(not cfg.legacy and registration != "enabled"
                     and (agent.loaded is False or retire)),
        retire=retire, earlier_agent=earlier_agent,
        moves_script=current_script == plan.app / "Contents" / "Resources" / config.SCRIPT_NAME)


def describe_changes(changes: BackupChanges) -> list[str]:
    lines = [f"The backup runs from {changes.runs_from}."]
    if changes.agent.running is False:
        lines.append("No backup is running now.")
    lines.append("The script: " + ("changes, as below." if changes.script_diff else
                                   "unchanged."))
    lines.append("The job's plist: " + ("changes, as below." if changes.plist_diff else
                                        "unchanged."))
    if changes.reregister:
        lines.append("The job's plist changes, so the job is registered again for launchd to "
                     "load it (launchd's run count starts again from 0).")
    if changes.moves_script:
        lines.append("Moving the script out of this older bundle changes its signature one last "
                     "time for this move. Expect a refused start, then follow the app's "
                     "instructions: Run Backup Now once more, click nothing else, and use "
                     "Fix Backup Job… only when it appears.")
    if changes.retire:
        lines.append(f"The job has a new name ({config.LABEL}), so macOS makes a fresh "
                     f"background item for it. The job under the earlier name "
                     f"({config.OLD_LABEL}) is uninstalled first; nothing runs on a schedule "
                     "until you set up the backup again.")
    lines.append("While the app is replaced, the backup's lock is held, so a scheduled run "
                 "starting meanwhile exits at once.")
    if changes.legacy:
        lines.append("Then you'll be asked whether to move the backup into the app now. Until "
                     "then it keeps running from the old LaunchAgent.")
    elif changes.offer_setup:
        lines.append("Then you'll be asked whether to set up the backup.")
    return lines


def c_string(text: str) -> str:
    # A C string literal: JSON's escapes are valid C; non-ASCII stays UTF-8.
    return json.dumps(text, ensure_ascii=False)


def applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def alert_script(plan: InstallPlan) -> str:
    message = (f"The project, its .venv or Homebrew Python has moved or changed. Run "
               f"{plan.venv / 'bin' / 'pbm'} install-app to rebuild the app. Details: "
               f"~/{APP_LOG_FOLDER}/{APP_LOG}")
    return (f"display alert {applescript_string(APP_NAME + ' can’t start')} "
            f"message {applescript_string(message)}")


def launcher_source(plan: InstallPlan) -> str:
    return f"""// {APP_NAME} launcher, written by `pbm install-app`. Rebuild it with that
// command rather than editing this file.
//
// Loads the Python framework and runs Resources/launch.py in this process,
// with the project's venv and output going to the app's log.
//
// `--service status|register|unregister` instead registers or removes the
// backup's job (its plist inside this bundle) with SMAppService, which acts
// for this bundle, and prints "status <n>" (SMAppService.Status), with
// "error <text>" first if it failed. pbm.service runs these.
//
// `--backup lockf …` is how the job runs: launchd starts this program, which
// runs the lockf command as its child, so macOS counts the backup's file
// access as this app's. It exits with the child's exit code (128 + n if
// signal n ended it) and passes SIGTERM, SIGINT and SIGHUP on. It runs only
// lockf, nothing else. It first turns on downloading evicted (dataless)
// iCloud files for itself, which the child and its children inherit: a
// launchd job starts with it off, so reads of an evicted file fail with
// EDEADLK (man setiopolicy_np).
#import <Foundation/Foundation.h>
#import <ServiceManagement/ServiceManagement.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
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

#define PYTHON_LIBRARY {c_string(str(plan.python_library))}
#define VENV_PYTHON {c_string(str(plan.venv / "bin" / "python"))}
#define LOG_FOLDER {c_string(APP_LOG_FOLDER)}
#define LOG_NAME {c_string(APP_LOG)}
#define LOG_LIMIT {LOG_LIMIT}
#define JOB_PLIST @{c_string(config.LABEL + ".plist")}
#define BACKUP_MODE {c_string(config.BACKUP_MODE)}
#ifndef BACKUP_LOCKF
#define BACKUP_LOCKF {c_string(config.LOCKF)}
#endif

static volatile pid_t backup_child = 0;

static void pass_on(int signal_number) {{
    if (backup_child > 0)
        kill(backup_child, signal_number);
}}

static int backup(int argc, char **argv) {{
    // argv: the command after --backup, which must be lockf.
    if (argc < 1 || strcmp(argv[0], BACKUP_LOCKF) != 0) {{
        fprintf(stderr, "%s runs only %s\\n", BACKUP_MODE, BACKUP_LOCKF);
        return 64;
    }}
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

static void alert(void) {{
    const char *args[] = {{{c_string(OSASCRIPT)}, "-e", {c_string(alert_script(plan))}, NULL}};
    pid_t child = fork();
    if (child == 0) {{
        execv(args[0], (char *const *)args);
        _exit(1);
    }}
}}

static void open_log(void) {{
    // stdout and stderr to the log; left as they were if it can't be opened.
    const char *home = getenv("HOME");
    char path[PATH_MAX], old[PATH_MAX];
    struct stat info;
    if (!home)
        return;
    snprintf(path, sizeof path, "%s/%s", home, LOG_FOLDER);
    for (char *p = path + strlen(home) + 1; *p; p++)
        if (*p == '/') {{
            *p = 0;
            mkdir(path, 0755);
            *p = '/';
        }}
    mkdir(path, 0755);
    snprintf(path, sizeof path, "%s/%s/%s", home, LOG_FOLDER, LOG_NAME);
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
    char executable[PATH_MAX], resolved[PATH_MAX], launch[PATH_MAX];
    uint32_t size = sizeof executable;
    if (argc == 3 && strcmp(argv[1], "--service") == 0)
        return service(argv[2]);
    if (argc >= 2 && strcmp(argv[1], BACKUP_MODE) == 0)
        return backup(argc - 2, argv + 2);
    open_log();
    setenv("__PYVENV_LAUNCHER__", VENV_PYTHON, 1);

    void *library = dlopen(PYTHON_LIBRARY, RTLD_NOW | RTLD_GLOBAL);
    int (*py_main)(int, char **) = NULL;
    if (library)
        py_main = (int (*)(int, char **))dlsym(library, "Py_BytesMain");
    if (!py_main) {{
        fprintf(stderr, "Can't load Python from %s: %s\\n", PYTHON_LIBRARY, dlerror());
        alert();
        return 1;
    }}

    // launch.py is in Contents/Resources, beside this file's Contents/MacOS.
    if (_NSGetExecutablePath(executable, &size) != 0 || !realpath(executable, resolved))
        return 1;
    snprintf(launch, sizeof launch, "%s/../Resources/launch.py", dirname(resolved));
    char *args[] = {{argv[0], "-u", launch, NULL}};
    return py_main(3, args);
}}
"""


def launch_source(plan: InstallPlan) -> str:
    return f"""# Run by {APP_NAME}.app's launcher, written by `pbm install-app`, with the
# project's .venv. If the project can't be imported, it shows an alert.
import subprocess
import sys
import time
import traceback

print(f"--- {{time.strftime('%Y-%m-%d %H:%M:%S')}} starting", flush=True)
try:
    from pbm.gui.app import main
except Exception:
    traceback.print_exc()
    subprocess.run([{OSASCRIPT!r}, "-e", {alert_script(plan)!r}], timeout=60)
    sys.exit(1)
sys.exit(main())
"""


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


def remove_old(plan: InstallPlan) -> None:
    # The app under its earlier name, once the new one is in. Checked again
    # just before: someone else's app of that name is never removed.
    for old in plan.old:
        if is_our_app(old):
            shutil.rmtree(old)


def write_job(plan: InstallPlan, bundle: Path) -> None:
    # The job's plist, inside the bundle being built. The script stays outside.
    # The plist names where the bundle will be (plan.app), not this folder.
    paths = config.bundle_paths(bundle, config.LABEL)
    paths["plist"].parent.mkdir(parents=True)
    with paths["plist"].open("wb") as handle:
        plistlib.dump(config.job_plist(plan.app), handle)


def install_script(path: Path) -> None:
    # Called inside around_swap, while idle under the backup lock. Bash reads
    # incrementally: rename preserves an already-open script's old inode.
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        temporary.write_bytes(config.SCRIPT_SOURCE.read_bytes())
        temporary.chmod(0o755)
        os.rename(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# --- the app's code signature: whether the job's next start is refused -------------

@dataclass(frozen=True)
class Signature:
    # The installed app's cdhash before the swap (None: no app, or unreadable)
    # and the new build's. macOS's record for the backup's job only lets the
    # build it was made for start the job (docs/backup-system.md, The rebuild
    # problem), so a changed cdhash means the next start is refused.
    before: Optional[str]
    after: Optional[str]

    @property
    def changed(self) -> Optional[bool]:
        if self.before is None or self.after is None:
            return None
        return self.before != self.after


def cdhash(app: Path, runner: Callable = run) -> Optional[str]:
    # Reads only: `codesign -dv --verbose=4` prints "CDHash=<hex>" on stderr.
    try:
        done = runner([CODESIGN, "-dv", "--verbose=4", str(app)], 60,
                      "codesign took over a minute to read the app's signature.",
                      capture_output=True, text=True)
    except PbmError:
        return None
    for line in ((getattr(done, "stderr", "") or "") + (getattr(done, "stdout", "") or "")
                 ).splitlines():
        if line.startswith("CDHash="):
            return line.partition("=")[2].strip() or None
    return None


def signature_text(signature: Signature) -> Optional[str]:
    # What the rebuild means for the backup's job, or None for a first install.
    if signature.changed is None:
        return None if signature.before is None else (
            "Couldn't compare the app's code signature with the earlier build's. If the "
            "backup's next start is refused, follow the app's instructions; use Fix Backup "
            "Job… only when it appears.")
    if not signature.changed:
        return "The app's code signature is unchanged, so the backup's job carries on as before."
    return ("This build changes the app's code signature. macOS's record of the backup's job "
            "is for the earlier build, so it refuses the job's next start (with a harmless "
            "\"quit unexpectedly\" message). Press Run Backup Now once more and click nothing "
            "else. After the second consecutive refusal, wait for Fix Backup Job… to appear "
            "on the Dashboard and in Settings, then use it. Registering again too early "
            "resets macOS's count. Script-only changes now keep the signature; launcher, "
            "Info.plist and icon changes still need this repair. Nothing is backed up until fixed.")


def swap_in(plan: InstallPlan, bundle: Path, work: Path) -> None:
    if plan.app.exists():
        if not is_our_app(plan.app):
            raise PbmError(f"{plan.app} changed and wasn't made by pbm; nothing replaced.")
        os.rename(plan.app, work / "old.app")
    os.rename(bundle, plan.app)


def build_app(plan: InstallPlan, runner: Callable = run,
              around_swap: Callable[[Callable[[], None]], None] = lambda swap: swap()
              ) -> Signature:
    # Builds the bundle beside its destination, then swaps it in. The swap runs
    # inside around_swap, so the caller can hold the backup's lock and
    # register the job again before letting go. Returns the installed and new
    # builds' cdhashes.
    plan.app.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pbm-app-", dir=plan.app.parent))
    try:
        bundle = work / plan.app.name
        macos = bundle / "Contents" / "MacOS"
        resources = bundle / "Contents" / "Resources"
        macos.mkdir(parents=True)
        resources.mkdir()

        source = work / "launcher.m"
        source.write_text(launcher_source(plan), encoding="utf-8")
        built = runner([XCRUN, "clang", "-O2", "-Wall", "-fobjc-arc",
                        f"-mmacosx-version-min={MACOS_MIN}", "-framework", "Foundation",
                        "-framework", "ServiceManagement",
                        "-o", str(macos / APP_NAME), str(source)], 300,
                       "Compiling the launcher took over 5 minutes and was stopped. Try again.",
                       capture_output=True, text=True)
        if built.returncode != 0:
            raise PbmError(f"The launcher didn't compile:\n{built.stderr.strip()}")
        (resources / "launch.py").write_text(launch_source(plan), encoding="utf-8")
        write_job(plan, bundle)

        draw_iconset(work / "AppIcon.iconset")
        packed = runner([ICONUTIL, "-c", "icns", "-o", str(resources / "AppIcon.icns"),
                         str(work / "AppIcon.iconset")], 60,
                        "iconutil took over a minute and was stopped. Try again.",
                        capture_output=True, text=True)
        if packed.returncode != 0:
            raise PbmError(f"iconutil couldn't make the icon: {packed.stderr.strip()}")

        with (bundle / "Contents" / "Info.plist").open("wb") as handle:
            plistlib.dump(info_plist(), handle)
        signed = runner([CODESIGN, "--force", "--deep", "-s", plan.identity or "-",
                         str(bundle)], 120,
                        "codesign took over 2 minutes and was stopped. Try again.",
                        capture_output=True, text=True)
        if signed.returncode != 0:
            raise PbmError(f"codesign couldn't sign the app: {signed.stderr.strip()}")

        signature = Signature(cdhash(plan.app, runner) if plan.app.exists() else None,
                              cdhash(bundle, runner))
        def swap() -> None:
            install_script(config.default_paths(Path.home(), config.LABEL)["script"])
            swap_in(plan, bundle, work)
        around_swap(swap)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    remove_old(plan)
    # Ask Launch Services to look again, so Finder shows the new icon. Best
    # effort: the app is in place either way.
    try:
        runner([TOUCH, str(plan.app)], 10, "touch took over 10 seconds.", capture_output=True)
    except PbmError:
        pass
    return signature
