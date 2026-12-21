# Shared fixtures. For Qt: one offscreen QApplication, garbage collected on
# the UI thread, and an exit that skips Qt's teardown.
#
# Tests never read the live backup folders or query the real LaunchAgent:
# point the PBM_* paths at temporary copies (docs/architecture.md#testing).

from pathlib import Path

import pytest

_exit_status = 0


def pytest_sessionfinish(session, exitstatus):
    global _exit_status
    _exit_status = int(exitstatus)


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    # After a GUI test, background threads may still be running when Python
    # tears Qt down, and Qt then aborts: a crash report and a "Python quit
    # unexpectedly" pop-up after every run. Once the results are printed, leave
    # without the teardown.
    import os
    import sys
    if "PySide6.QtWidgets" in sys.modules:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(_exit_status)


@pytest.fixture(scope="session")
def qapp():
    # One QApplication for every GUI test, on the offscreen platform: no
    # windows appear on screen.
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from pbm.gui.collector import collect_on_ui_thread
    app = QApplication.instance() or QApplication([])
    collect_on_ui_thread(app)   # as the app does: see collector.py
    return app


@pytest.fixture(autouse=True)
def collect_garbage():
    # Once the qapp is made, Python no longer collects by itself: collect after
    # each test, on this thread, for tests that never run Qt's event loop.
    yield
    import gc
    if not gc.isenabled():
        from pbm.gui.collector import collect_due
        collect_due()


# --- the backup system, as temporary copies -------------------------------------

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FAKE_LAUNCHCTL = FIXTURES / "launchctl" / "fake-launchctl"
FAKE_LAUNCHER = FIXTURES / "fake-launcher"
REFERENCE = Path(__file__).resolve().parent.parent / "reference"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    # Every test: the PBM_* paths point into tmp_path, and launchctl is the
    # stand-in, so nothing can read the live logs or reach the real agent.
    backup = tmp_path / "backup"
    for name in ("logs", "state", "dest"):
        (backup / name).mkdir(parents=True)
    env = {"PBM_PLIST": backup / "agent.plist", "PBM_SCRIPT": backup / "backup.sh",
           "PBM_LOGS": backup / "logs", "PBM_STATE": backup / "state",
           "PBM_SETTINGS": backup / "state" / "backup-settings",
           "PBM_DEST": backup / "dest", "PBM_DB": backup / "state" / "export.db",
           "PBM_LOCK": backup / "state" / "backup.lock", "PBM_LAUNCHCTL": FAKE_LAUNCHCTL,
           "PBM_APP": backup / "Photos Backup.app",
           "PBM_LEGACY_PLIST": backup / "legacy" / "agent.plist",
           "PBM_LEGACY_SCRIPT": backup / "legacy" / "backup.sh",
           "PBM_PREFERENCES": backup / "preferences"}
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    for key in ("PBM_RUN_NOW", "PBM_MARKER", "PBM_LABEL", "PBM_STALL_MINUTES", "PBM_UID",
                "FAKE_LAUNCHCTL_PRINT", "FAKE_LAUNCHCTL_PRINT_STATUS",
                "FAKE_LAUNCHCTL_KICK_STATUS", "FAKE_LAUNCHCTL_BOOT_STATUS",
                "FAKE_LAUNCHCTL_PRINT_REGISTERED", "FAKE_LAUNCHCTL_PRINT_REREGISTERED",
                "FAKE_SERVICE_FAIL",
                "FAKE_SERVICE_REGISTERS_AS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("FAKE_LAUNCHCTL_LOG", str(tmp_path / "kickstarts.txt"))
    monkeypatch.setenv("FAKE_SERVICE_STATE", str(tmp_path / "service-state"))
    return backup


@pytest.fixture
def backup(isolated):
    return Backup(isolated)


class Backup:
    # Helpers to set up the temporary backup folders.
    def __init__(self, root: Path):
        self.root = root
        self.logs = root / "logs"
        self.state = root / "state"

    def log(self, fixture: str, name: str = "backup-2026-11-08_03-16-02.log",
            mtime: float | None = None) -> Path:
        import os
        path = self.logs / name
        path.write_bytes((FIXTURES / "logs" / fixture).read_bytes())
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def marker(self, text: str) -> Path:
        path = self.state / "last-successful-backup"
        path.write_text(text)
        return path

    def install_app(self) -> Path:
        # The stand-in launcher where the app's would be (PBM_APP).
        import shutil
        launcher = self.root / "Photos Backup.app" / "Contents" / "MacOS" / "Photos Backup"
        launcher.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FAKE_LAUNCHER, launcher)
        return launcher

    def calls(self) -> list[str]:
        # What the stand-ins recorded: kickstarts, bootouts, service verbs.
        log = self.root.parent / "kickstarts.txt"
        return log.read_text().splitlines() if log.exists() else []

    def launchctl(self, monkeypatch, fixture: str | None) -> None:
        if fixture is None:
            monkeypatch.delenv("FAKE_LAUNCHCTL_PRINT", raising=False)
        else:
            monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT", str(FIXTURES / "launchctl" / fixture))
