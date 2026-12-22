# What one refresh reads, off the UI thread (main_window runs take() on a
# tasks.Background). The window only draws the Snapshot it returns.
#
# The Monitor keeps the newest log's place between refreshes, so each one
# reads only the bytes added since the last; History parses each other log
# once and caches it. Background runs one refresh at a time, so neither is
# used from two threads at once. Whether the backup is set up comes from
# launchd's answer, asking the app's launcher only when the job isn't loaded:
# that answer starts a process, so it's kept for SETUP_SECONDS unless the
# window asks for a fresh one (after Set Up or Uninstall, on coming back to the
# app from Login Items). Whether the installed script is the one the app
# ships (pbm.setup) is read again only when the script's file changes.

from __future__ import annotations

from dataclasses import dataclass, replace
import time
from datetime import datetime
from typing import Callable, Optional

from pbm import active, config, launchd, logs, marker, service, setup
from pbm.config import Backup, Config
from pbm.history import History, Row
from pbm.setup import ScriptState
from pbm.status import BackupStatus, Monitor


@dataclass(frozen=True)
class BackupSnapshot:
    backup: Backup
    cfg: Config
    status: BackupStatus
    history: tuple[Row, ...]


@dataclass(frozen=True)
class Snapshot:
    status: BackupStatus
    cfg: Config
    history: tuple[Row, ...]   # newest first
    taken: datetime
    setup: service.Setup       # whether the backup's job is set up
    backups: tuple[BackupSnapshot, ...] = ()
    script: Optional[ScriptState] = None   # first launch, or an update to install
    last_check: Optional[datetime] = None  # when the schedule last started the launcher


SETUP_SECONDS = 10.0   # how long the launcher's answer is kept


class Refresher:
    def __init__(self, monitor: Optional[Monitor] = None, history: Optional[History] = None,
                 setup_seconds: float = SETUP_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self.monitor = monitor or Monitor()
        self.history = history or History()
        self.monitors: dict[str, Monitor] = {"main": self.monitor}
        self.histories: dict[str, History] = {"main": self.history}
        self.selected = "main"
        self.setup_seconds = setup_seconds
        self.clock = clock
        self.asked: Optional[tuple[float, service.Setup]] = None   # the launcher's last answer
        self.script = setup.ScriptWatch()
        self.recheck_setup = False   # set on the UI thread; the next take() asks again

    def take(self) -> Snapshot:
        # Installation or replacement of the script must update option support.
        cfg = self.monitor.load_config()
        now = datetime.now()
        agent = launchd.read(cfg.launchctl, cfg.target, self.monitor.runner)
        record = active.read(cfg, agent.running, now.timestamp())
        deadline = time.monotonic() + 0.5
        found = []
        for backup in config.backups(cfg):
            scoped = cfg.for_backup(backup)
            monitor = self.monitors.setdefault(backup.id, Monitor(runner=self.monitor.runner))
            monitor.cfg = scoped
            status = monitor.refresh(now, agent, record)
            running, live = monitor.live(status)
            history = self.histories.setdefault(backup.id, History())
            rows = history.rows(logs.find_runs(backup.logs), running, live,
                                budget=max(0.0, deadline - time.monotonic()))
            if status.last_result is not None:
                last = status.last_result.value.path
                last_row = next((row for row in rows if row.path == last), None)
                if last_row is not None:
                    result = status.last_result
                    result = replace(result, value=replace(result.value,
                                                          metadata=last_row.metadata))
                    status = replace(status, last_result=result,
                                     missing_warning=last_row.missing_warning)
            found.append(BackupSnapshot(backup, scoped, status, tuple(rows)))
        keep = {item.backup.id for item in found}
        self.monitors = {key: value for key, value in self.monitors.items() if key in keep}
        self.histories = {key: value for key, value in self.histories.items() if key in keep}
        if found:
            chosen = next((item for item in found if item.backup.id == self.selected), found[0])
        else:
            # No backups yet: main's own view, listed nowhere, behind the
            # window's "No backups yet".
            main = config.main_backup(cfg)
            self.monitor.cfg = cfg.for_backup(main)
            chosen = BackupSnapshot(main, self.monitor.cfg,
                                    self.monitor.refresh(now, agent, record), ())
        state = self.setup_state(cfg, agent)
        return Snapshot(chosen.status, chosen.cfg, chosen.history, now, state, tuple(found),
                        self.script.state(cfg), marker.last_check(cfg.last_check))

    def setup_state(self, cfg: Config, agent: launchd.AgentState) -> service.Setup:
        # setup_state asks the launcher only in this case; elsewhere it's free.
        asks = agent.loaded is False
        if not asks:
            self.asked = None   # a later answer must be fresh (after Uninstall, say)
            return service.setup_state(cfg, agent)
        now = self.clock()
        if self.recheck_setup or self.asked is None or now - self.asked[0] >= self.setup_seconds:
            self.recheck_setup = False
            self.asked = (now, service.setup_state(cfg, agent))
        return self.asked[1]
