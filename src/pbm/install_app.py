# `pbm install-app`: builds the app bundle (pbm.build_app, exactly what a
# release ships) and installs it in /Applications, for development builds.
#
# Since Phase 6 the backup is the app's: the job is registered with
# SMAppService, which acts for the bundle of the process that calls it, so the
# launcher has --service status|register|unregister modes (pbm.service runs
# them). The job itself starts the launcher (--backup), which runs lockf and
# the script beneath it, so macOS counts the backup's file access as the app's.
# The bundle is signed with config.SIGNING_IDENTITY when the keychain has it,
# so macOS keeps the app's permissions across rebuilds; ad hoc otherwise.
#
# This writes only the bundle (built in a temporary folder beside it, then
# swapped in, with the caller holding the backup's lock). Since Phase 14 the
# app installs its own script (pbm.setup: first launch, Update Backup Script).
# The backup's state, logs, settings and export database are never touched here.

from __future__ import annotations

import difflib
import os
import plistlib
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from pbm import build_app, config, launchd, service
from pbm.build_app import BUNDLE_ID, Steps
from pbm.config import Config
from pbm.core import APP_NAME, PbmError, run
from pbm.setup import UPDATE

FOLDER = str(config.APPLICATIONS)
TOUCH = "/usr/bin/touch"
CODESIGN = "/usr/bin/codesign"
SECURITY = "/usr/bin/security"


@dataclass(frozen=True)
class InstallPlan:
    app: Path
    exists: bool           # an earlier build is there, to be replaced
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


def is_our_app(app: Path) -> bool:
    try:
        with (app / "Contents" / "Info.plist").open("rb") as handle:
            return plistlib.load(handle).get("CFBundleIdentifier") == BUNDLE_ID
    except (OSError, plistlib.InvalidFileException):
        return False


def plan_install(folder: Path, runner: Callable = run) -> InstallPlan:
    if not build_app.has_compiler(runner):
        raise PbmError("Building the app needs a C compiler. Install the Xcode Command Line "
                       "Tools with xcode-select --install, then run this again.")
    app = folder.expanduser().resolve() / f"{APP_NAME}.app"
    if app.exists() and not is_our_app(app):
        raise PbmError(f"{app} is there and wasn't made by pbm. Move it away first.")
    return InstallPlan(app, app.exists(), signing_identity(runner))


# --- what installing changes in the backup -------------------------------------------

@dataclass(frozen=True)
class BackupChanges:
    runs_from: str                 # what runs the backup now, in words
    script_diff: tuple[str, ...]   # unified diff, what runs now → what the app ships
    plist_diff: tuple[str, ...]
    registration: Optional[str]    # the installed app's job (service.STATUSES), if it has one
    agent: launchd.AgentState
    reregister: bool               # registered and its plist changes: registered again
    offer_setup: bool              # nothing runs the backup: offer to set it up after

    @property
    def refused(self) -> Optional[str]:
        agent = self.agent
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
    job = config.job_plist()
    new_plist = plistlib.dumps(job).decode()
    installed = config.bundle_paths(plan.app, cfg.label)["plist"]
    # Only a bundle that holds the job has the launcher's --service modes; an
    # earlier build would open the window instead.
    registration = service.registration(cfg, runner).status if installed.exists() else None
    agent = launchd.read(cfg.launchctl, cfg.target, runner)
    if registration == "enabled":
        runs_from = f"the app's job, registered with launchd ({plan.app})"
    elif agent.loaded:
        runs_from = f"a job launchd has loaded ({cfg.target})"
    else:
        runs_from = "nothing: the backup isn't set up"
    new_name = f"{plan.app.name}: {{}}"
    plist_diff = diff(plist_text(cfg.plist), new_plist, str(cfg.plist),
                      new_name.format(installed.name))
    return BackupChanges(
        runs_from=runs_from,
        script_diff=diff(text_of(cfg.script),
                         config.SCRIPT_SOURCE.read_text(encoding="utf-8"),
                         str(cfg.script), str(config.default_paths(Path.home(),
                                                                      cfg.label)["script"])),
        plist_diff=plist_diff,
        registration=registration, agent=agent,
        # Only a changed plist: launchd keeps the plist it loaded until the job
        # is registered again. Registering again doesn't help a rebuild whose
        # code signature changed: macOS keeps the old build's record until a
        # start has been refused (docs/backup-system.md, The rebuild problem).
        reregister=registration == "enabled" and bool(plist_diff),
        offer_setup=registration != "enabled" and agent.loaded is False)


def describe_changes(changes: BackupChanges) -> list[str]:
    lines = [f"The backup runs from {changes.runs_from}."]
    if changes.agent.running is False:
        lines.append("No backup is running now.")
    lines.append("The backup script: " + (
        f"this build's differs, as below. {APP_NAME} offers {UPDATE} on the Dashboard; "
        "install-app doesn't change it." if changes.script_diff else "unchanged."))
    lines.append("The job's plist: " + ("changes, as below." if changes.plist_diff else
                                        "unchanged."))
    if changes.reregister:
        lines.append("The job's plist changes, so the job is registered again for launchd to "
                     "load it (launchd's run count starts again from 0).")
    lines.append("While the app is replaced, the backup's lock is held, so a scheduled run "
                 "starting meanwhile exits at once.")
    if changes.offer_setup:
        lines.append("Then you'll be asked whether to set up the backup.")
    return lines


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
            "backup's next start is refused, open the app: it reconnects scheduled backups "
            "itself.")
    if not signature.changed:
        return "The app's code signature is unchanged, so the backup's job carries on as before."
    return ("This build changes the app's code signature. macOS's record of the backup's job "
            "is for the earlier build, so it refuses the job's next start (with a harmless "
            "\"quit unexpectedly\" message). Open the app and it reconnects scheduled backups "
            "itself, in about a minute. Script-only changes keep the signature; launcher, "
            "Info.plist and icon changes need this. Nothing is backed up until then.")


def swap_in(plan: InstallPlan, bundle: Path, work: Path) -> None:
    if plan.app.exists():
        if not is_our_app(plan.app):
            raise PbmError(f"{plan.app} changed and wasn't made by pbm; nothing replaced.")
        os.rename(plan.app, work / "old.app")
    os.rename(bundle, plan.app)


def install(plan: InstallPlan, runner: Callable = run,
            around_swap: Callable[[Callable[[], None]], None] = lambda swap: swap(),
            steps: Optional[Steps] = None) -> Signature:
    # Builds the bundle beside its destination (pbm.build_app), then swaps it
    # in. The swap runs inside around_swap, so the caller can hold the
    # backup's lock and register the job again before letting go. Returns the
    # installed and new builds' cdhashes.
    plan.app.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pbm-app-", dir=plan.app.parent))
    try:
        bundle = build_app.build(work / plan.app.name, plan.identity, runner, steps)
        signature = Signature(cdhash(plan.app, runner) if plan.app.exists() else None,
                              cdhash(bundle, runner))

        around_swap(lambda: swap_in(plan, bundle, work))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # Ask Launch Services to look again, so Finder shows the new icon. Best
    # effort: the app is in place either way.
    try:
        runner([TOUCH, str(plan.app)], 10, "touch took over 10 seconds.", capture_output=True)
    except PbmError:
        pass
    return signature
