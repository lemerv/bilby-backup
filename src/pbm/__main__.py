# `python -m pbm` (or `pbm`): the window. `python -m pbm status`: the status
# as the dashboard shows it, printed once, with where each part came from.
# `pbm install-app`: builds the app bundle (pbm/build_app.py) and installs it
# (pbm/install_app.py), with the backup's job inside; asks before changing
# anything, then offers to move the old LaunchAgent into the app or to set the
# backup up. `pbm build-app`: builds the bundle into dist/ only, as a release
# does; it installs nothing and changes nothing in the backup. `pbm build-dmg`:
# the release's disk image of that build, into dist/ (pbm/build_dmg.py).
# The front end: the only place outside the GUI that prints.

from __future__ import annotations

import sys
from typing import Optional, Sequence

USAGE = """usage: pbm [status | build-app | build-dmg | install-app]

  pbm              open the Bilby Backup window
  pbm status       print the backup's status once (read-only)
  pbm build-app    build the self-contained app into dist/, as a release
                   does; installs nothing
  pbm build-dmg    make the downloadable disk image of dist/Bilby
                   Backup.app, and its .sha256, in dist/
  pbm install-app  build the app and install it as /Applications/Bilby
                   Backup.app, which holds the backup's job; shows what
                   changes and asks first"""


def status() -> int:
    from pbm import active, config, launchd, service, settings
    from pbm.status import Monitor, describe
    cfg = config.load()
    agent = launchd.read(cfg.launchctl, cfg.target)
    record = active.read(cfg, agent.running)
    for backup in config.backups(cfg):
        scoped = cfg.for_backup(backup)
        print(f"Backup: {backup.id} — {settings.read(backup).options.name}")
        found = Monitor(cfg=scoped).refresh(agent=agent, record=record)
        for line in describe(found):
            print(line)
        print()
    print(f"Setup:         {service.setup_state(cfg, agent).text}")
    return 0


def ask(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        print()
        return False


def install_app() -> int:
    # Builds the app, showing what changes in the backup and asking first;
    # then, separately, offers to set up.
    from pathlib import Path

    from pbm import config, service
    from pbm.core import PbmError
    from pbm.install_app import FOLDER, backup_changes, describe_changes, install, \
        plan_install, signature_text, signing_text
    try:
        plan = plan_install(Path(FOLDER))
        cfg = config.load()
        changes = backup_changes(plan, cfg)
        print(f"{'Replacing' if plan.exists else 'Building'} {plan.app}")
        print("  self-contained: its own Python, PySide6, osxphotos and rsync, from the "
              "pinned versions (packaging/versions.toml)")
        print(f"  {signing_text(plan)}")
        print()
        for line in describe_changes(changes):
            print(line)
        for line in (*changes.script_diff, *changes.plist_diff):
            print(f"  {line}")
        if changes.refused:
            raise PbmError(changes.refused)
        if not ask("\nGo ahead?"):
            print("Nothing changed.")
            return 1

        def around_swap(swap) -> None:
            with service.held_lock(cfg):
                swap()
                if changes.reregister:
                    service.reregister(config.load())
        print("\nBuilding: the first build downloads about 150 MB and takes a few minutes.")
        signature = install(plan, around_swap=around_swap)
        print(f"Done. Open it from {plan.app.parent} or Spotlight; drag it to the Dock to keep "
              "it.")
        if note := signature_text(signature):
            print(note)
        if changes.offer_setup:
            return set_up()
    except PbmError as exc:
        print(f"pbm install-app: {exc}", file=sys.stderr)
        return 1
    return 0


def build_app() -> int:
    # Builds dist/<name>.app; nothing is installed, registered or started.
    from pbm import build_app, config
    from pbm.core import PbmError
    from pbm.install_app import signing_identity
    identity = signing_identity()
    print(f"Building into {config.DIST}, signed "
          f"{'with ' + config.SIGNING_IDENTITY if identity else 'ad hoc'}. The first "
          "build downloads about 150 MB and takes a few minutes.")
    try:
        app = build_app.build_dist(identity)
    except PbmError as exc:
        print(f"pbm build-app: {exc}", file=sys.stderr)
        return 1
    print(f"Built {app} ({build_app.size_of(app) / 1e6:.0f} MB).")
    return 0


def build_dmg() -> int:
    # dist/<name>-<version>-arm64.dmg from dist/<name>.app; installs nothing.
    from pbm import build_dmg, config
    from pbm.core import APP_NAME, PbmError
    try:
        dmg = build_dmg.build_dmg(config.DIST / f"{APP_NAME}.app")
    except PbmError as exc:
        print(f"pbm build-dmg: {exc}", file=sys.stderr)
        return 1
    print(f"Made {dmg} ({dmg.stat().st_size / 1e6:.0f} MB) and {dmg.name}.sha256.")
    return 0


def set_up() -> int:
    from pbm import config, service
    check = service.setup_check(config.load())
    print()
    if not check.allowed:
        print(check.message)
        return 0
    print(check.message)
    if check.confirm:
        print(f"\nNot starting the schedule: {check.confirm}")
        if not ask("Start it anyway?"):
            print("Not set up. Set it up later from the app's Dashboard.")
            return 0
    elif not ask("Set up the backup now?"):
        print("Not set up. Set it up later from the app's Dashboard.")
        return 0
    print(service.set_up(config.load(), start_anyway=check.confirm is not None))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["status"]:
        return status()
    if args == ["install-app"]:
        return install_app()
    if args == ["build-app"]:
        return build_app()
    if args == ["build-dmg"]:
        return build_dmg()
    if args in (["-h"], ["--help"], ["help"]):
        print(USAGE)
        return 0
    if args:
        print(USAGE, file=sys.stderr)
        return 2
    from pbm.gui.app import main as gui
    return gui()


if __name__ == "__main__":
    sys.exit(main())
