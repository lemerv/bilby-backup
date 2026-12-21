# What launchd says about the LaunchAgent: `launchctl print gui/<uid>/<label>`
# (docs/backup-system.md, The LaunchAgent). A reader: it runs one read-only
# command and returns what it found.
#
# Only the service's own fields are read (one tab in). Nested blocks have
# fields of the same name ("state = active" in each coalition), which say
# nothing about the job. Every field is optional: what isn't printed is None,
# shown as unknown. Output seen so far is in tests/fixtures/launchctl/.

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional, Sequence

from pbm.core import PbmError, run

TIMEOUT = 10   # seconds

FIELD = re.compile(r"^\t([^\t=][^=]*?) = (.*)$")
SECONDS = re.compile(r"^(\d+)\s*seconds?$")
LEADING_INT = re.compile(r"^(-?\d+)")
NOT_FOUND = ("could not find service", "not find service", "no such process")


@dataclass
class AgentState:
    loaded: Optional[bool]          # None: launchctl couldn't be asked, or said something new
    state: Optional[str] = None     # "running", "not running", …
    pid: Optional[int] = None
    last_exit: Optional[int] = None
    last_exit_text: Optional[str] = None   # as printed: "(never exited)", "0", …
    runs: Optional[int] = None
    interval: Optional[int] = None  # seconds, "run interval = 900 seconds"
    fields: dict[str, str] = field(default_factory=dict)
    error: Optional[str] = None
    read_at: datetime = field(default_factory=datetime.now)
    source: str = "launchctl print"

    @property
    def running(self) -> Optional[bool]:
        # True with a pid or state = running; False when loaded with neither;
        # None when not known.
        if self.loaded is None:
            return None
        if not self.loaded:
            return False
        if self.pid is not None or self.state == "running":
            return True
        if self.state is not None:
            return False
        return None

    @property
    def btm_uuid(self) -> Optional[str]:
        # The background-item record launchd took when the job was
        # registered (docs/backup-system.md, The rebuild problem). A new one
        # after registering again means macOS had made a record for a new build.
        found = self.fields.get("BTM uuid")
        return found.upper() if found else None

    @property
    def refused_codesigning(self) -> bool:
        # The last start was refused for code signing: "last exit reason =
        # OS_REASON_CODESIGNING", with "job state = spawn failed" and no last
        # exit code (recorded 2026-11-14 11:31), as when macOS's record is for
        # an earlier build.
        return "CODESIGNING" in self.fields.get("last exit reason", "").upper()

    @property
    def needs_record_update(self) -> bool:
        # launchd's own flag that the job's record no longer fits the app:
        # "properties = … | needs LWCR update | …". Seen 2026-11-14 from the
        # first refused start (11:31, with the code-signing exit reason) and
        # still after the second (11:37, "last exit code = 78: EX_CONFIG", no
        # exit reason, by when macOS had made the new build's record). Gone
        # once the job is registered with a matching record.
        return "needs lwcr update" in self.fields.get("properties", "").lower()


def parse_print(text: str, returncode: int = 0, read_at: Optional[datetime] = None) -> AgentState:
    when = read_at or datetime.now()
    if returncode != 0:
        lower = text.lower()
        if any(phrase in lower for phrase in NOT_FOUND):
            return AgentState(loaded=False, read_at=when, error=text.strip() or None)
        return AgentState(loaded=None, read_at=when,
                          error=(text.strip() or f"launchctl print exited with {returncode}"))
    fields: dict[str, str] = {}
    for line in text.splitlines():
        m = FIELD.match(line)
        if m and m.group(1).strip() not in fields:
            fields[m.group(1).strip()] = m.group(2).strip()
    if not fields:
        return AgentState(loaded=None, read_at=when,
                          error="launchctl print gave nothing recognisable")
    agent = AgentState(loaded=True, fields=fields, read_at=when)
    agent.state = fields.get("state")
    agent.pid = to_int(fields.get("pid"))
    agent.runs = to_int(fields.get("runs"))
    exit_text = fields.get("last exit code")
    if exit_text is not None:
        agent.last_exit_text = exit_text
        m = LEADING_INT.match(exit_text)
        agent.last_exit = int(m.group(1)) if m else None
    interval = fields.get("run interval")
    if interval is not None and (m := SECONDS.match(interval)):
        agent.interval = int(m.group(1))
    return agent


def to_int(text: Optional[str]) -> Optional[int]:
    if text is None:
        return None
    m = LEADING_INT.match(text)
    return int(m.group(1)) if m else None


Runner = Callable[..., object]


def print_command(launchctl: str, target: str) -> list[str]:
    return [launchctl, "print", target]


def read(launchctl: str, target: str, runner: Callable = run) -> AgentState:
    # Never raises: a launchctl that's missing or hangs gives loaded=None.
    command: Sequence[str] = print_command(launchctl, target)
    try:
        done = runner(command, TIMEOUT, "launchctl didn't answer in 10 seconds.",
                      capture_output=True, text=True)
    except PbmError as exc:
        return AgentState(loaded=None, error=str(exc))
    output = (getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or "")
    return parse_print(output, int(getattr(done, "returncode", 1)))
