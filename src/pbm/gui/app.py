# Starts the window: `python -m pbm` or `pbm`. The app's name and icon, garbage collected
# on the UI thread, the stall watchdog before the window, unexpected errors shown in a
# dialog, and an exit that doesn't destroy a background read still running.

from __future__ import annotations

import os
import sys
import traceback

from PySide6.QtWidgets import QApplication, QMessageBox

from pbm.core import APP_NAME
from pbm.gui import macos, theme
from pbm.gui.collector import collect_on_ui_thread
from pbm.gui.widgets import Popup



def report_unexpected(kind, value, tb) -> None:
    # Errors in Qt slots would otherwise only reach stderr.
    text = "".join(traceback.format_exception(kind, value, tb))
    print(text, file=sys.stderr)
    box = Popup(QMessageBox.Icon.Critical, APP_NAME, "Something went wrong.")
    box.setInformativeText(str(value))
    box.setDetailedText(text)
    box.exec()


def main() -> int:
    macos.set_app_name(APP_NAME)   # before the QApplication: see macos.py
    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert isinstance(app, QApplication)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(theme.app_icon())
    collect_on_ui_thread(app)
    # The accent colour, before the first window so it never opens in the default.
    # A one-off read of a few bytes before the event loop starts: the recorded
    # exception to "the UI thread never reads files" (approved 2026-11-15).
    from pbm import config, preferences, setup
    app.setProperty("pbmAccent", preferences.read_accent(config.preferences_path()))
    # Only from Applications (Phase 14): from the disk image or Downloads,
    # say to move it and quit. Its own path only, no file read.
    if problem := setup.misplaced(config.own_bundle()):
        box = Popup(QMessageBox.Icon.Information, APP_NAME,
                          f"Move {APP_NAME} to Applications")
        box.setInformativeText(problem)
        box.exec()
        return 1

    from pbm.gui import tasks
    from pbm.gui.main_window import MainWindow
    from pbm.gui.watchdog import Watchdog
    watchdog = Watchdog(app)   # before the window: see watchdog.py
    window = MainWindow()
    sys.excepthook = report_unexpected
    window.show()
    code = app.exec()
    watchdog.quitting()
    if tasks.left_running:
        # Destroying a running QThread aborts, so exit without tearing down.
        print(f"--- {len(tasks.left_running)} background read(s) still waiting; quit without "
              f"them", file=sys.stderr, flush=True)
        sys.stdout.flush()
        os._exit(code)
    return code
