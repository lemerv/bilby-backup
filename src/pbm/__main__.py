# `python -m pbm` (or `pbm`): the window. `python -m pbm status`: the status
# as the dashboard shows it, printed once, with where each part came from.
# `pbm install-app`: builds the app bundle (pbm/install_app.py), with the
# backup's job inside; asks before changing anything, then offers to move the
# old LaunchAgent into the app or to set the backup up.
# The front end: the only place outside the GUI that prints.

from __future__ import annotations

import sys
from typing import Optional, Sequence

USAGE = """usage: pbm [status | install-app]

  pbm              open the Photos Backup window
  pbm status       print the backup's status once (read-only)
  pbm install-app  build ~/Applications/Photos Backup.app, which opens
                   the window with this project's .venv and holds the backup's
                   job; shows what changes and asks first"""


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
    # then, separately, offers to migrate the old LaunchAgent or set up.
    from pathlib import Path

    from pbm import config, service
    from pbm.core import PbmError
    from pbm.install_app import FOLDER, backup_changes, build_app, describe_changes, \
        plan_install, signature_text, signing_text
    try:
        plan = plan_install(Path(FOLDER))
        cfg = config.load()
        changes = backup_changes(plan, cfg)
        print(f"{'Replacing' if plan.exists else 'Building'} {plan.app}")
        print(f"  runs {plan.venv} with {plan.python_library}")
        print(f"  {signing_text(plan)}")
        for old in plan.old:
            print(f"  then removes {old} (this app's earlier name)")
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
                if changes.retire:
                    service.retire_earlier(cfg)   # through the installed launcher
                swap()
                if changes.reregister:
                    service.reregister(config.load())
        signature = build_app(plan, around_swap=around_swap)
        print(f"Done. Open it from {plan.app.parent} or Spotlight; drag it to the Dock to keep "
              "it.")
        if note := signature_text(signature):
            print(note)
        if changes.legacy:
            return migrate()
        if changes.offer_setup:
            return set_up()
    except PbmError as exc:
        print(f"pbm install-app: {exc}", file=sys.stderr)
        return 1
    return 0


def migrate() -> int:
    from pbm import config, service
    print("\nThe backup still runs from the old LaunchAgent. Moving it into the app: boots it "
          "out, registers the app's job (the same schedule, lock, logs, settings and "
          "export database), then removes the old script and plist. Nothing is exported now.")
    if not ask("Move the backup into the app now?"):
        print("Not moved: the old LaunchAgent keeps running the backup. Run install-app again "
              "to move it later.")
        return 0
    print(service.migrate(config.load()))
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
