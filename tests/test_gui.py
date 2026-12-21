# The window, offscreen, against temporary copies of the backup and the
# stand-in launchctl (conftest.isolated). Nothing here reaches the real agent.

import time

import pytest

from pbm.status import Kind


@pytest.fixture
def window(qapp, backup, monkeypatch):
    from pathlib import Path
    from pbm.gui.main_window import MainWindow
    script = Path(__file__).resolve().parent.parent / "src/pbm/backup_system/osxphotos-backup.sh"
    # Existing window tests also guard the pre-update single-backup experience.
    # The multi-backup window is covered in test_multiple_gui.py.
    raw = script.read_text().replace('BACKUPS_DIR=', '# BACKUPS_DIR=')
    (backup.root / "backup.sh").write_text(raw)
    made = []

    def make():
        w = MainWindow(refresh_seconds=3600)
        w.wait()
        made.append(w)
        return w
    yield make
    close(made)


def close(windows):
    # Closed and deleted: a window left alive is restyled by every later
    # window's style sheet, which made each test slower than the last.
    from PySide6.QtCore import QCoreApplication, QEvent
    for w in windows:
        w.close()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def fresh(path):
    import os
    t = time.time()
    os.utime(path, (t, t))


def test_dashboard_while_running(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("completed.log", "backup-2026-11-07_03-00-00.log")
    fresh(backup.log("interrupted.log", "backup-2026-11-08_03-16-02.log"))
    w = window()
    d = w.dashboard
    assert d.status.kind.value is Kind.RUNNING
    assert d.badge.text() == "Running"
    assert not d.progress_box.isHidden()
    assert d.bar.maximum() == 3 and d.bar.value() == 2
    assert d.count.text() == "2 of 3 · 66.7%"
    assert d.current.full == "Beach (2) [copy].jpg"
    assert d.result_badge.text() == "Completed"
    assert d.tiles["exported"].number.text() == "3"
    assert "pid 90958" in d.agent.text()
    assert "every 15 minutes" in d.interval.text() and "next check" in d.interval.text()
    assert "Updated" in w.statusBar().currentMessage()
    # Refreshing keeps the same badges (replacing them made them flash).
    badge, result_badge = d.badge, d.result_badge
    w.refresh()
    w.wait()
    assert d.badge is badge and d.result_badge is result_badge
    assert d.badge.text() == "Running"
    w.restyle()
    assert d.badge is not badge and d.badge.text() == "Running"


def test_progress_is_hidden_once_the_run_has_ended(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("interrupted.log")
    w = window()
    d = w.dashboard
    assert d.badge.text() == "Interrupted"
    assert d.progress_box.isHidden()


def test_failed_counts_are_shown(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle_failed.txt")
    backup.log("failed_errors.log")
    w = window()
    d = w.dashboard
    assert d.badge.text() == "Failed"
    assert d.tiles["missing"].number.text() == "1" and d.tiles["error"].number.text() == "1"
    assert "missing files or errors" in d.last_why.text()


def test_stalled(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("interrupted.log", mtime=time.time() - 3600)
    d = window().dashboard
    assert d.badge.text() == "Running, stalled"
    assert not d.stalled.isHidden() and "hasn't grown for 60 minutes" in d.stalled.text.text()


def test_skipped_today_and_not_loaded(window, backup, monkeypatch):
    from datetime import date
    backup.launchctl(monkeypatch, None)
    backup.log("completed.log")
    backup.marker(date.today().isoformat())
    d = window().dashboard
    assert not d.skipped.isHidden()
    assert "isn't loaded" not in d.notes.text.text()   # the setup callout explains it
    assert d.agent.text() == "not loaded"


def test_schedule_folder_and_unavailable_run_on_the_dashboard(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log", "backup-2026-11-07_03-00-00.log")
    backup.log("destination_unavailable.log", "backup-2026-11-14_03-00-04.log")
    (backup.root / "backup.sh").write_text('SETTINGS_FILE="x"\nUNAVAILABLE_FILE="y"\n')
    (backup.state / "backup-settings").write_text(
        "frequency=weekly\nweekday=sat\nstart_hour=3\n"
        "destination=/Volumes/Photo Drive/Photos Export\n")
    d = window().dashboard
    assert d.badge.text() == "Destination not available"
    assert "wasn't there (/Volumes/Photo Drive/Photos Export)" in d.detail.text()
    assert d.result_badge.text() == "Destination not available"
    assert d.last_why.text() == "the export folder wasn't there: /Volumes/Photo Drive/Photos Export"
    assert d.plan.text() == "Weekly on Saturday, from 03:00"
    assert d.folder.text().endswith("(not there now)")
    assert not d.waiting.isHidden() and "isn't there now" in d.waiting.text.text()
    assert d.upload_note.isHidden()        # not in iCloud Drive


def test_refresh_reads_only_new_bytes(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    path = backup.log("interrupted.log")
    fresh(path)
    w = window()
    added = b"Exporting IMG_0003.mov (CCCC-3.mov) (3/3)\n"
    with path.open("ab") as out:
        out.write(added)
    w.refresh()
    w.wait()
    assert w.snapshot.status.bytes_read == len(added)
    assert w.dashboard.bar.value() == 3


def test_restyle_keeps_the_status(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    w = window()
    w.restyle()
    assert w.dashboard.badge.text() == "Completed"


# --- Logs and History ------------------------------------------------------------------

def test_history_table(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("completed.log", "backup-2026-11-06_03-00-00.log")
    backup.log("failed_errors.log", "backup-2026-11-07_03-00-00.log")
    fresh(backup.log("interrupted.log", "backup-2026-11-08_03-16-02.log"))
    w = window()
    t = w.history.table
    assert t.rowCount() == 3
    assert [t.item(i, 2).text() for i in range(3)] == ["Running", "Failed", "Completed"]
    assert t.item(0, 3).text() == "2 of 3" and t.item(0, 1).text() == "running"
    assert t.item(1, 8).text() == "1" and t.item(1, 9).text() == "1"
    assert t.item(2, 1).text() == "4:39" and t.item(2, 4).text() == "3"


def test_history_double_click_opens_the_log(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    old = backup.log("failed_errors.log", "backup-2026-11-07_03-00-00.log")
    backup.log("completed.log", "backup-2026-11-08_03-16-02.log")
    w = window()
    w.history.double_clicked(1, 0)
    w.wait()
    assert w.tabs.currentWidget() is w.logs and w.logs.path == old
    assert "ERROR: Export reported missing files" in w.logs.view.toPlainText()


def test_logs_open_at_the_newest_and_follow(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("completed.log", "backup-2026-11-07_03-00-00.log")
    path = backup.log("interrupted.log", "backup-2026-11-08_03-16-02.log")
    fresh(path)
    w = window()
    w.show_tab(w.logs)
    w.wait()
    view = w.logs.view
    assert w.logs.path == path
    assert view.toPlainText().splitlines()[0].startswith("Backup started:")
    assert w.logs.note.text() == "The whole log."
    with path.open("a") as out:
        out.write("Exporting IMG_0003.mov (CCCC-3.mov) (3/3)\nExported IMG_0003.mo")
    w.refresh()
    w.wait()
    assert view.toPlainText().splitlines()[-1] == "Exporting IMG_0003.mov (CCCC-3.mov) (3/3)"
    with path.open("a") as out:
        out.write("v to /x\n")
    w.refresh()
    w.wait()
    assert view.toPlainText().splitlines()[-1] == "Exported IMG_0003.mov to /x"


def test_logs_errors_only_and_search(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle_failed.txt")
    backup.log("failed_errors.log")
    w = window()
    logs_tab = w.logs
    logs_tab.show_filter.setCurrentText("Errors and warnings")
    w.wait()
    shown = logs_tab.view.toPlainText().splitlines()
    assert shown[0].startswith("Warning: export database")   # a warning, not an error
    assert "ERROR: Export reported missing files or errors" in shown
    assert not any(line.startswith("Exporting") for line in shown)
    assert "errors and warnings" in logs_tab.note.text()
    logs_tab.show_filter.setCurrentText("Everything")
    logs_tab.search.setText("beach")
    logs_tab.filter_changed()
    w.wait()
    shown = logs_tab.view.toPlainText().splitlines()
    assert shown and all("beach" in line.lower() for line in shown)
    logs_tab.search.setText("no such text")
    logs_tab.filter_changed()
    w.wait()
    assert logs_tab.view.toPlainText() == "" and logs_tab.note.text().startswith("No matching")


def test_log_show_choices_search_following_and_replacement(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, 'idle.txt')
    older = backup.log('metadata-excerpts.log', 'backup-2026-11-07_03-00-00.log')
    path = backup.log('metadata-excerpts.log')
    w = window()
    w.show_tab(w.logs)
    tab = w.logs
    tab.show_filter.setCurrentText('Metadata updates')
    w.wait()
    assert 'IMG_0103.HEIC.xmp' in tab.view.toPlainText()
    assert 'IMG_0104.JPG' not in tab.view.toPlainText()
    assert tab.note.text().startswith('1 metadata update')
    tab.show_run(older)
    w.wait()
    assert tab.show_filter.currentText() == 'Metadata updates'
    tab.show_run(path)
    w.wait()
    with path.open('a') as out:
        out.write('Exporting a.jpg (U.jpg) (1/1)\nWriting XMP sidecar /export/a.jpg.xmp\n')
    tab.tick()
    w.wait()
    assert 'a.jpg.xmp' not in tab.view.toPlainText()
    with path.open('a') as out:
        out.write('Processed: 1 photo, error: 0\n')
    tab.tick()
    w.wait()
    assert 'a.jpg.xmp' in tab.view.toPlainText()
    assert tab.note.text().startswith('2 metadata updates')
    tab.search.setText('0103')
    tab.filter_changed()
    w.wait()
    assert len(tab.view.toPlainText().splitlines()) == 1
    tab.show_filter.setCurrentText('Updated photos')
    w.wait()
    assert tab.view.toPlainText() == '' and 'No updated photos' in tab.note.text()
    tab.search.clear()
    tab.show_filter.setCurrentText('Changes only')
    w.wait()
    shown = tab.view.toPlainText()
    assert 'Exported new file' in shown and 'Error exporting photo' in shown
    assert 'Exporting ' not in shown and 'Touched date' not in shown
    path.write_text('Backup started: replacement\n')
    tab.tick()
    w.wait()
    assert tab.view.toPlainText() == 'Backup started: replacement'


def test_history_metadata_column_and_dashboard_count_come_from_full_log(
        window, backup, monkeypatch):
    from pbm import logs
    backup.launchctl(monkeypatch, 'idle.txt')
    path = backup.log('metadata-excerpts.log')
    # Put the metadata outside Monitor's head and tail. History already reads
    # every line, and its count must supply Last run without another read.
    path.write_text('Exporting a.jpg (U.jpg) (1/1)\n' +
                    ' ' * logs.HEAD_BYTES + '\nWriting XMP sidecar /export/a.jpg.xmp\n' +
                    'Exporting b.jpg (V.jpg) (1/1)\n' +
                    ' ' * logs.TAIL_BYTES + '\nProcessed: 1 photo, error: 0\n' +
                    'Backup finished: Sun Nov  8 03:20:41 AEDT 2026, exit code: 0\n')
    w = window()
    assert w.history.table.horizontalHeaderItem(6).text() == 'Metadata'
    assert w.history.table.item(0, 6).text() == '1'
    assert w.dashboard.last_metadata.text() == 'Metadata updated: 1'
    assert not w.dashboard.last_metadata.isHidden()
    path.write_text('Backup finished: Sun Nov  8 03:20:41 AEDT 2026, exit code: 0\n')
    w.refresh()
    w.wait()
    assert w.dashboard.last_metadata.isHidden()


def test_logs_copy(window, backup, monkeypatch, qapp):
    from PySide6.QtGui import QGuiApplication
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    w = window()
    w.show_tab(w.logs)
    w.wait()
    w.logs.copy()
    assert QGuiApplication.clipboard().text().startswith("Backup started:")


def test_a_big_log_opens_at_its_end(window, backup, monkeypatch):
    from pbm.gui import logs_view
    monkeypatch.setattr(logs_view, "TAIL_BYTES", 1000)
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    w = window()
    w.show_tab(w.logs)
    w.wait()
    text = w.logs.view.toPlainText()
    assert text.splitlines()[-1].startswith("Backup finished:")
    assert not text.startswith("Backup started:")
    assert "Show in Finder opens the whole log" in w.logs.note.text()


def test_log_view_caps_its_lines(qapp, backup):
    from pbm.gui import logs_view
    tab = logs_view.LogsTab(lambda path: None)
    assert tab.view.maximumBlockCount() == logs_view.MAX_LINES


# --- Run Backup Now, Open folders, Settings ----------------------------------------
# Against the stand-in launchctl only: it records a kickstart in kickstarts.txt.

def answer(w, button: str):
    # Clicks `button` on the next question Run Backup Now asks, once it's open.
    from PySide6.QtCore import QTimer
    seen = []

    def click():
        box = w.run_action.asked
        if box is None:
            QTimer.singleShot(10, click)
            return
        default = box.defaultButton()
        seen.append((box.text(), box.informativeText(),
                     default.text().replace("&", "") if default is not None else ""))
        target = next(b for b in box.buttons() if b.text().replace("&", "") == button)
        target.click()
    QTimer.singleShot(10, click)
    return seen


def kickstarts(tmp_path) -> list[str]:
    path = tmp_path / "kickstarts.txt"
    return path.read_text().splitlines() if path.exists() else []


def test_run_backup_now_is_disabled_and_refused_while_running(window, backup, monkeypatch,
                                                              tmp_path):
    backup.launchctl(monkeypatch, "running.txt")
    fresh(backup.log("interrupted.log"))
    w = window()
    assert not w.toolbar_actions["run"].isEnabled()
    assert "running" in w.toolbar_actions["run"].toolTip()
    seen = answer(w, "OK")
    w.run_backup()   # as if clicked anyway: the check refuses
    w.wait()
    assert seen and "running now" in seen[0][1]
    assert kickstarts(tmp_path) == []


def test_run_backup_now_when_idle(window, backup, monkeypatch, tmp_path):
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    w = window()
    assert w.toolbar_actions["run"].isEnabled()
    seen = answer(w, "Cancel")
    w.run_backup()
    w.wait()
    assert seen[0][0] == "Run the backup now?" and kickstarts(tmp_path) == []
    answer(w, "Run Backup")
    w.run_backup()
    w.wait()
    target = w.snapshot.cfg.target
    assert kickstarts(tmp_path) == [f"kickstart {target}"]


def test_run_backup_now_explains_a_skip_day_first(window, backup, monkeypatch, tmp_path):
    from datetime import date
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    backup.marker(date.today().isoformat())
    (backup.root / "backup.sh").write_text("# old installed script\n")
    w = window()
    seen = answer(w, "Run Anyway")
    w.run_backup()
    w.wait()
    assert seen[0][0] == "Run the backup anyway?" and "already succeeded" in seen[0][1]
    assert seen[0][2] == "Cancel" and "Installing the update" in seen[0][1]
    assert len(kickstarts(tmp_path)) == 1


def test_run_backup_now_reports_a_failure(window, backup, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_LAUNCHCTL_KICK_STATUS", "5")
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    w = window()
    answer(w, "Run Backup")
    w.run_backup()
    seen = []
    from PySide6.QtCore import QTimer

    def close_failure():
        box = w.run_action.asked
        if box is None or box.text() != "The backup didn't start":
            QTimer.singleShot(10, close_failure)
            return
        seen.append(box.informativeText())
        box.buttons()[0].click()
    QTimer.singleShot(10, close_failure)
    w.wait()
    assert seen and "exit status 5" in seen[0]


def test_folder_buttons_use_the_runner(qapp, backup, monkeypatch):
    import subprocess
    from pbm.gui.main_window import MainWindow
    commands = []

    def runner(command, timeout, on_timeout, **kw):
        commands.append(list(command))
        if command[1] == "print":
            return subprocess.CompletedProcess(command, 113, "Could not find service", "")
        return subprocess.CompletedProcess(command, 0, "", "")
    w = MainWindow(refresh_seconds=3600, runner=runner)
    w.wait()
    w.open_folder("logs")
    w.open_folder("destination")
    w.wait()
    assert commands == [["/usr/bin/open", str(backup.logs)],
                        ["/usr/bin/open", str(backup.root / "dest")]]
    close([w])


def test_settings_tab_shows_paths_and_sources(window, backup, monkeypatch):
    from PySide6.QtWidgets import QLabel
    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("completed.log")
    w = window()
    w.show_tab(w.settings)
    w.wait()
    texts = [label.text() for widget in (w.settings, w.app_settings.view)
             for label in widget.findChildren(QLabel)]
    assert str(backup.logs) in texts and "from PBM_LOGS" in texts
    assert any("never opened" in t for t in texts)
    assert any("every 15 minutes" in t for t in texts)
    assert any(t == "0.78.0 (from backup-2026-11-08_03-16-02.log)" for t in texts)


def test_app_icon_renders(qapp):
    from PySide6.QtCore import QSize

    from pbm.gui import theme
    icon = theme.app_icon()
    assert not icon.isNull()
    assert QSize(1024, 1024) in icon.availableSizes()
    image = icon.pixmap(256, 256).toImage()
    assert image.pixelColor(4, 4).alpha() == 0          # outside the squircle
    assert image.pixelColor(128, 30).alpha() == 255     # the blue body


def test_menu_bar_name_is_the_apps():
    # Run from Python, the bundle is Python.app; the name is set in memory.
    import sys

    from pbm.gui import macos
    from pbm.gui.app import APP_NAME
    if sys.platform != "darwin":
        assert macos.set_app_name(APP_NAME) is False
        return
    assert macos.set_app_name(APP_NAME) is True
    assert macos.app_name() == APP_NAME


def test_settings_save_on_worker_and_preserve_edits_across_refresh_and_restyle(
        window, backup, monkeypatch, qapp):
    import os
    from PySide6.QtCore import QThread
    from pbm import config, settings
    cfg = config.load()
    cfg.settings.write_bytes(b"# keep\r\nfuture=yes\r\n")
    open_file, atomic_replace = os.open, os.replace
    read_threads, save_threads = [], []

    def checked_open(path, flags, *args, **kwargs):
        if path == cfg.settings:
            read_threads.append(QThread.currentThread() != qapp.thread())
        return open_file(path, flags, *args, **kwargs)

    def checked_replace(source, destination):
        save_threads.append(QThread.currentThread() != qapp.thread())
        return atomic_replace(source, destination)

    monkeypatch.setattr(os, "open", checked_open)
    monkeypatch.setattr(os, "replace", checked_replace)
    cfg.settings.write_bytes(b"# keep\r\nfuture=yes\r\nexternal=keep\r\n")
    w = window()
    editor = w.settings.options
    assert editor.skip_shared.isChecked() and editor.missing_failure.isChecked()
    assert editor.retry_button.isHidden() and not save_threads
    # Each change saves at once, in the background; no Save button.
    editor.missing_failure.setChecked(False)
    assert editor.saving and editor.feedback.text() == "Saving…"
    w.wait()
    assert read_threads and all(read_threads) and save_threads == [True]
    assert editor.feedback.text() == "Saved. Changes apply from the next run."
    assert not editor.dirty and editor.retry_button.isHidden()
    assert settings.read(cfg).options == settings.Options(True, False)
    assert b"external=keep\r\n" in cfg.settings.read_bytes()
    w.refresh()
    w.wait()
    w.restyle()
    w.wait()
    assert w.settings.options is editor and not editor.missing_failure.isChecked()


def test_settings_edits_during_a_save_are_saved_once_after_it(window, backup, monkeypatch):
    import os
    from pbm import config, settings
    cfg = config.load()
    atomic_replace = os.replace
    saves = []

    def counted(source, destination):
        saves.append(destination)
        return atomic_replace(source, destination)

    monkeypatch.setattr(os, "replace", counted)
    w = window()
    editor = w.settings.options
    editor.missing_failure.setChecked(False)     # starts a save
    editor.skip_shared.setChecked(False)         # these wait for it
    editor.skip_shared.setChecked(True)
    editor.skip_shared.setChecked(False)
    assert editor.missing_failure.isEnabled()    # controls stay usable while saving
    w.wait()
    assert len(saves) == 2                       # never overlapping, never one per click
    assert settings.read(cfg).options == settings.Options(False, False)
    assert not editor.dirty and not editor.saving
    editor.skip_shared.setChecked(True)          # saves True…
    editor.skip_shared.setChecked(False)         # …then, after it, what's on screen
    w.wait()
    assert len(saves) == 4
    assert settings.read(cfg).options == settings.Options(False, False)


def test_settings_read_and_save_errors_are_visible_and_retryable(window, backup):
    from pbm import config, settings
    cfg = config.load()
    cfg.settings.mkdir()
    w = window()
    editor = w.settings.options
    assert "Couldn't read backup settings" in editor.feedback.text()
    assert not editor.skip_shared.isEnabled() and editor.retry_button.isHidden()
    cfg.settings.rmdir()
    w.refresh()
    w.wait()
    cfg.settings.mkdir()     # became unreadable between load and the change
    editor.missing_failure.setChecked(False)
    w.wait()
    assert "Couldn't read backup settings" in editor.feedback.text()
    assert editor.dirty and not editor.retry_button.isHidden()
    # Shown at the top of the tab too, scrolled into view.
    assert not editor.save_error.isHidden()
    assert "wasn't saved. Couldn't read backup settings" in editor.save_error.text.text()
    assert not editor.missing_failure.isChecked()     # the choice stays on screen
    w.refresh()
    w.wait()
    assert not editor.missing_failure.isChecked()     # a refresh never undoes it
    cfg.settings.rmdir()
    editor.retry_button.click()
    w.wait()
    assert "Saved." in editor.feedback.text() and editor.save_error.isHidden()
    assert not settings.read(cfg).options.missing_is_failure


def test_a_failed_save_scrolls_its_callout_into_view(window, backup):
    from PySide6.QtWidgets import QApplication
    from pbm import config
    cfg = config.load()
    w = window()
    w.resize(1100, 600)
    w.tabs.setCurrentWidget(w.settings)
    bar = w.settings.verticalScrollBar()
    bar.setValue(bar.maximum())
    bottom = bar.value()
    assert bottom > 0
    cfg.settings.mkdir()
    w.settings.options.missing_failure.setChecked(False)
    w.wait()
    QApplication.processEvents()
    assert bar.value() < bottom
    cfg.settings.rmdir()


def test_settings_require_installed_script_support_and_refresh_detects_replacement(window, backup):
    from test_config import SCRIPT
    from pbm import config, settings

    script = backup.root / "backup.sh"
    updated = script.read_bytes()
    script.write_text(SCRIPT)     # old-style fixture: hard-coded options, no settings reader
    w = window()
    editor = w.settings.options
    assert not editor.skip_shared.isEnabled() and not editor.missing_failure.isEnabled()
    assert "doesn't use these options yet" in editor.applicability.text()
    assert "next run" not in editor.applicability.text()
    editor.dirty = True
    editor.save()     # the handler must refuse even when called directly
    w.wait()
    assert not config.load().settings.exists()

    script.write_bytes(updated)
    w.refresh()
    w.wait()
    assert editor.skip_shared.isEnabled()
    editor.missing_failure.setChecked(False)
    w.wait()
    assert not settings.read(config.load()).options.missing_is_failure
    script.write_text(SCRIPT)
    w.refresh()
    w.wait()
    assert "next run" not in editor.feedback.text()
    assert not editor.skip_shared.isEnabled()


def test_saved_confirmation_survives_refresh_until_edit_or_document_change(window, backup):
    from pbm import config

    w = window()
    editor = w.settings.options
    editor.missing_failure.setChecked(False)
    w.wait()
    saved = editor.feedback.text()
    assert saved == "Saved. Changes apply from the next run."
    for _ in range(2):
        w.refresh()
        w.wait()
        w.restyle()
        w.wait()
        assert editor.feedback.text() == saved
    editor.skip_shared.setChecked(False)
    assert editor.feedback.text() == "Saving…"
    w.wait()
    assert editor.feedback.text() == saved
    config.load().settings.write_text(
        "skip_shared_albums=no\nmissing_is_failure=no\nfuture=value\n")
    w.refresh()
    w.wait()
    assert "Saved." not in editor.feedback.text()
    assert "Ignoring backup setting" in editor.feedback.text()


def test_settings_fifo_reports_error_and_recovers_on_refresh(window, backup):
    import os
    from pbm import config

    cfg = config.load()
    os.mkfifo(cfg.settings)
    w = window()
    editor = w.settings.options
    assert "not a regular file" in editor.feedback.text()
    assert not editor.skip_shared.isEnabled() and editor.retry_button.isHidden()
    cfg.settings.unlink()
    w.refresh()
    w.wait()
    assert editor.skip_shared.isEnabled()
    assert not editor.feedback.text()


def test_history_selection_follows_run_when_logs_are_added_or_removed(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "idle.txt")
    older = backup.log("completed.log", "backup-2026-11-07_03-00-00.log")
    selected = backup.log("completed_missing.log")
    w = window()
    assert "from 0 to 450" in w.history.comparison.text.text()
    before = w.history.run_settings.text()
    new = backup.log("completed.log", "backup-2026-11-09_03-00-00.log")
    w.refresh()
    w.wait()
    assert w.history.table.currentRow() == 1
    assert w.history.run_settings.text() == before
    assert "from 0 to 450" in w.history.comparison.text.text()
    w.restyle()
    assert w.history.table.currentRow() == 1
    selected.unlink()
    w.refresh()
    w.wait()
    assert w.history.table.currentRow() == 0
    assert new.name in w.history.run_settings.text()
    assert w.history.comparison.isHidden()
    older.unlink()
    new.unlink()
    w.refresh()
    w.wait()
    assert w.history.table.currentRow() == -1
    assert not w.history.run_settings.text()


def test_quit_drops_queued_refresh_before_waiting_for_settings_save(window, monkeypatch):
    w = window()
    editor = w.settings.options
    editor.missing_failure.setChecked(False)     # starts a save
    assert editor.saving
    backgrounds = (w.checks, w.doing, w.logs.reader)
    for background in backgrounds:
        background.pending = (lambda: None, lambda task: None)
    actual_wait = editor.worker.wait

    def checked_wait():
        assert all(background.pending is None for background in backgrounds)
        actual_wait()

    monkeypatch.setattr(editor.worker, "wait", checked_wait)
    w.close()
    assert not editor.saving and not editor.dirty


def test_stopped_background_ignores_late_results_and_new_work(qapp):
    import threading

    from PySide6.QtCore import QCoreApplication, QObject

    from pbm.gui import tasks
    parent = QObject()
    worker = tasks.Background(parent)
    release = threading.Event()
    done: list = []
    worker.start(lambda: release.wait(5), done.append)
    task = worker.task
    assert task is not None
    worker.stop(0)            # left running, as a slow read is on quit
    release.set()
    task.wait()
    tasks.left_running.remove(task)
    QCoreApplication.processEvents()   # the late finished signal
    worker.start(lambda: None, done.append)
    QCoreApplication.processEvents()
    assert done == [] and worker.task is None


def test_quit_ignores_a_refresh_that_finishes_while_a_save_waits(window, monkeypatch):
    import threading
    w = window()
    w.wait()
    release = threading.Event()
    late: list = []
    w.checks.start(lambda: release.wait(5), late.append)
    running = w.checks.task
    assert running is not None
    editor = w.settings.options
    editor.missing_failure.setChecked(False)     # starts a save
    actual_wait = editor.worker.wait

    def wait_after_the_refresh_ends():
        release.set()
        running.wait()
        actual_wait()       # processes events, including the refresh's finished

    monkeypatch.setattr(editor.worker, "wait", wait_after_the_refresh_ends)
    w.close()
    assert late == [] and not editor.saving and not editor.dirty
    assert w.logs.reader.task is None and w.doing.task is None


@pytest.mark.parametrize("failed_gaps", [False, True])
def test_completed_missing_and_rise_warning_are_shown_from_logs(
        window, backup, monkeypatch, failed_gaps):
    from pbm import config
    backup.launchctl(monkeypatch, "idle.txt")
    prior = backup.log("completed_missing.log", "backup-2026-11-07_03-00-00.log")
    prior.write_text(prior.read_text().replace("missing: 450", "missing: 407"))
    if failed_gaps:
        backup.log("failed_no_summary.log", "backup-2026-11-07_12-00-00.log")
        backup.log("failed_no_summary.log", "backup-2026-11-07_13-00-00.log")
    backup.log("completed_missing.log")
    # Today's file has different settings: the run display must use its log.
    config.load().settings.write_text("skip_shared_albums=no\nmissing_is_failure=yes\n")
    w = window()
    assert w.dashboard.badge.text() == "Completed, 450 missing"
    assert w.dashboard.result_badge.text() == "Completed, 450 missing"
    assert w.dashboard.last_settings.text() == (
        "Shared albums skipped\nMissing items don't fail the run")
    assert w.dashboard.last_schedule.parentWidget().isHidden()
    assert w.dashboard.last_destination.parentWidget().isHidden()
    assert not w.dashboard.missing_rise.isHidden()
    assert "from 407 to 450" in w.dashboard.missing_rise.text.text()
    assert w.history.table.item(0, 2).text() == "Completed, 450 missing"
    assert "Completed, 450 missing" in w.logs.runs.itemText(0)
    assert "Missing items don't fail the run" in w.history.run_settings.text()
    assert w.history.table.item(0, 8).text() == "450 (was 407)"
    assert "from 407 to 450" in w.history.comparison.text.text()
    assert w.snapshot.status.missing_warning
    assert prior.name in w.snapshot.status.missing_warning
    assert prior.name in w.history.comparison.text.text()


@pytest.mark.parametrize("close_during_save", [False, True])
def test_settings_background_refresh_cannot_erase_queued_save(
        window, backup, monkeypatch, close_during_save):
    import os
    from threading import Event
    from pbm import config, settings
    cfg = config.load()
    w = window()
    editor = w.settings.options
    started, release = Event(), Event()
    actual_open = os.open

    def slow_open(path, flags, *args, **kwargs):
        if path == cfg.settings and not release.is_set():
            started.set()
            assert release.wait(3)
        return actual_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", slow_open)
    editor.show_config(cfg)
    assert started.wait(3)
    editor.missing_failure.setChecked(False)     # queued behind the slow read
    assert editor.saving
    if close_during_save:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, release.set)
        w.close()
    else:
        release.set()
        w.wait()
    assert settings.read(cfg).options == settings.Options(True, False)
    assert not editor.missing_failure.isChecked() and not editor.dirty


def test_closing_finishes_a_settings_save(window, backup):
    from pbm import config, settings
    w = window()
    editor = w.settings.options
    editor.missing_failure.setChecked(False)     # starts a save
    w.close()
    assert settings.read(config.load()).options == settings.Options(True, False)


def test_running_settings_and_selected_history_settings_come_from_each_log(
        window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("completed_missing.log", "backup-2026-11-07_03-00-00.log")
    path = backup.log("interrupted.log")
    path.write_text("Settings: skip_shared_albums=no, missing_is_failure=yes\n" + path.read_text())
    fresh(path)
    w = window()
    assert not w.dashboard.run_settings.isHidden()
    assert w.dashboard.run_settings.text() == (
        "Settings:\nShared albums included\nMissing items fail the run")
    assert w.dashboard.last_settings.text() == (
        "Shared albums skipped\nMissing items don't fail the run")
    assert w.dashboard.last_schedule.parentWidget().isHidden()
    assert w.dashboard.last_destination.parentWidget().isHidden()
    assert "Shared albums included" in w.history.run_settings.text()
    w.history.table.selectRow(1)
    assert "Shared albums skipped" in w.history.run_settings.text()
    assert w.history.comparison.isHidden()


def test_dashboard_retry_is_busy_and_the_last_run_says_it_was_retried(window, backup, monkeypatch):
    backup.launchctl(monkeypatch, "running.txt")
    backup.log("completed.log", "backup-2026-11-07_03-00-00.log")
    fresh(backup.log("retrying.log", "backup-2026-11-13_11-40-02.log"))
    w = window()
    d = w.dashboard
    assert d.badge.text() == "Running"
    assert (d.bar.minimum(), d.bar.maximum()) == (0, 0)   # busy, never back to the start
    assert d.count.text() == "Retrying after downloading 2 evicted sidecars"
    assert "runs once more" in d.progress_note.text()
    assert d.last_retry.parentWidget().isHidden()   # the last ended run wasn't retried

    backup.launchctl(monkeypatch, "idle.txt")
    backup.log("retried_completed.log", "backup-2026-11-13_11-40-02.log")
    w = window()
    d = w.dashboard
    assert d.badge.text() == "Completed" and d.progress_box.isHidden()
    assert d.tiles["error"].number.text() == "0"
    assert not d.last_retry.parentWidget().isHidden()
    assert d.last_retry.text().startswith("First pass: 2 errors; retried")
    t = w.history.table
    t.selectRow(0)
    assert "First pass: 2 errors" in w.history.run_settings.text()
    assert "First pass: 2 errors" in t.item(0, 2).toolTip()


def test_history_refills_only_changed_rows_and_keeps_column_sizing(qapp, monkeypatch):
    # A running row changes every refresh; refilling all rows with columns sized
    # to contents held the UI thread for seconds with 130+ logs (2026-11-13).
    from dataclasses import replace
    from datetime import datetime, timedelta
    from pathlib import Path

    from PySide6.QtWidgets import QHeaderView

    from pbm.gui.history_view import HistoryTab
    from pbm.history import RUNNING, Row
    start = datetime(2026, 11, 13, 12)
    rows = tuple(Row(Path(f"/l/backup-{i}.log"), start - timedelta(hours=i),
                     start - timedelta(hours=i), start - timedelta(hours=i, minutes=-3),
                     "failed", {"processed": 3, "missing": 384, "error": 0}, 3, 3, 1, None,
                     10, True) for i in range(1, 40))
    running = Row(Path("/l/backup-0.log"), start, start, None, RUNNING, {}, 1, 3, 0, None,
                  10, False)
    tab = HistoryTab(lambda path: None)
    tab.set_rows((running, *rows))
    filled: list[int] = []
    original = tab.fill
    monkeypatch.setattr(tab, "fill", lambda i, row: (filled.append(i), original(i, row)))
    tab.set_rows((replace(running, n=2), *rows))
    assert filled == [0]
    assert tab.table.item(0, 3).text() == "2 of 3"
    filled.clear()
    tab.set_rows((replace(running, path=Path("/l/new.log")), *rows))
    assert filled == list(range(len(rows) + 1))
    header = tab.table.horizontalHeader()
    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.ResizeToContents
    assert header.sectionResizeMode(2) == QHeaderView.ResizeMode.Stretch


# --- setting up and uninstalling the backup (stand-in launcher and launchctl) ------------

def respond(action, *buttons):
    # Clicks each button in turn on the questions and messages `action` opens.
    from PySide6.QtCore import QTimer
    seen: list = []   # (text, informative text, box) for each one answered
    queue = list(buttons)

    def click():
        box = action.asked
        if box is None or (seen and seen[-1][2] is box):
            QTimer.singleShot(10, click)
            return
        seen.append((box.text(), box.informativeText(), box))
        wanted = queue.pop(0)
        target = next(b for b in box.buttons() if b.text().replace("&", "") == wanted)
        target.click()
        if queue:
            QTimer.singleShot(10, click)
    QTimer.singleShot(10, click)
    return seen


def settle(w):
    # Until the action, its message and the refresh after it are done.
    for _ in range(3):
        w.wait()
        w.refresh()
    w.wait()


def test_not_set_up_offers_setup_and_registers_on_yes(window, backup, monkeypatch):
    backup.install_app()
    backup.launchctl(monkeypatch, None)                    # launchd has no job
    w = window()
    note = w.callout.note
    assert note is not None and "isn't set up" in note.text.text()
    assert note.button is not None and note.button.text() == "Set Up Backup…"
    # Settings › Backup job shows the same callout, and its button sets up too.
    in_settings = w.app_settings.view.setup_note
    assert in_settings is not None and in_settings.text.text() == note.text.text()
    assert in_settings.button is not None and in_settings.button.text() == "Set Up Backup…"
    assert not w.app_settings.view.uninstall_button.isEnabled()
    seen = respond(w.setup, "Cancel")
    note.button.click()
    settle(w)
    assert seen[0][0] == "Set up the backup?" and backup.calls() == []
    seen = respond(w.setup, "Set Up", "OK")
    in_settings.button.click()
    settle(w)
    assert backup.calls() == ["service register"]
    assert seen[1][0] == "Done" and "set up" in seen[1][1]
    assert w.snapshot.cfg.settings.read_text().startswith("skip_shared_albums=yes")


def test_a_destination_problem_needs_start_anyway(window, backup, monkeypatch):
    backup.install_app()
    backup.launchctl(monkeypatch, None)
    w = window()
    (w.snapshot.cfg.destination / "2024").mkdir()
    seen = respond(w.setup, "Cancel")
    w.setup.set_up()
    settle(w)
    assert seen[0][0] == "The export folder doesn't look ready" and backup.calls() == []
    assert seen[0][2].defaultButton().text() == "Cancel"
    respond(w.setup, "Start Anyway", "OK")
    w.setup.set_up()
    settle(w)
    assert backup.calls() == ["service register"]


def test_needs_approval_opens_login_items(qapp, backup, monkeypatch):
    from pbm.core import run
    from pbm.gui.main_window import MainWindow
    from pbm.gui.setup_action import LOGIN_ITEMS_URL
    backup.install_app()
    (backup.root / "backup.sh").write_text("# installed script\n")
    backup.launchctl(monkeypatch, None)
    (backup.root.parent / "service-state").write_text("2")
    opened = []

    def runner(command, *args, **kwargs):
        if command[0] == "/usr/bin/open":
            opened.append(command[1:])
            return type("Done", (), {"returncode": 0, "stderr": ""})()
        return run(command, *args, **kwargs)
    w = MainWindow(refresh_seconds=3600, runner=runner)
    w.wait()
    try:
        note = w.callout.note
        assert note is not None and "Login Items" in note.text.text()
        assert note.button is not None and note.button.text() == "Open Login Items…"
        assert w.app_settings.view.setup_note is not None
        assert w.app_settings.view.setup_note.button.text() == "Open Login Items…"
        note.button.click()
        w.wait()
        assert opened == [[LOGIN_ITEMS_URL]] and backup.calls() == []
    finally:
        close([w])


def test_set_up_shows_no_offer_and_uninstall_asks_first(window, backup, monkeypatch):
    backup.install_app()
    backup.launchctl(monkeypatch, "idle.txt")
    w = window()
    assert w.callout.note is None
    assert w.app_settings.view.setup_note is None
    assert w.app_settings.view.uninstall_button.isEnabled()
    seen = respond(w.setup, "Cancel")
    w.app_settings.view.uninstall_button.click()
    settle(w)
    assert seen[0][0] == "Stop scheduled backups?" and "stay" in seen[0][1]
    assert seen[0][2].defaultButton().text() == "Cancel" and backup.calls() == []
    assert w.app_settings.view.uninstall_button.text() == "Stop Scheduled Backups…"
    seen = respond(w.setup, "Stop Scheduled Backups", "OK")
    w.app_settings.view.uninstall_button.click()
    settle(w)
    assert backup.calls() == ["service unregister"] and "still there" in seen[1][1]


def test_the_old_agent_is_explained_without_buttons(window, backup, monkeypatch):
    import plistlib

    from pbm import config
    backup.install_app()
    legacy = backup.root / "legacy"
    legacy.mkdir()
    (legacy / "agent.plist").write_bytes(plistlib.dumps({"Label": config.LABEL}))
    backup.launchctl(monkeypatch, "idle.txt")
    w = window()
    note = w.callout.note
    assert note is not None and note.button is None and "install-app" in note.text.text()
    assert w.app_settings.view.setup_note is not None
    assert w.app_settings.view.setup_note.button is None
    assert not w.app_settings.view.uninstall_button.isEnabled()



def test_missing_script_is_actionable_and_refresh_notices_reinstallation(window, backup,
                                                                        monkeypatch):
    from pbm import config
    from pbm.gui.widgets import Callout
    backup.install_app()
    backup.launchctl(monkeypatch, "idle.txt")
    w = window()
    script = w.snapshot.cfg.script
    script.unlink()
    w.refresh()
    settle(w)
    for note in (w.callout.note, w.app_settings.view.setup_note):
        assert note is not None and note.button is None
        assert "backup script isn't there" in note.text.text()
        assert ".venv/bin/pbm install-app" in note.text.text()
    for tab in (w.callout, w.app_settings.view):
        warnings = [note for note in tab.findChildren(Callout)
                    if not note.isHidden() and note.text.text() == w.snapshot.cfg.script_problem]
        assert len(warnings) == 1
    w.restyle()
    assert w.snapshot.cfg.script_problem not in w.dashboard.notes.text.text()
    script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    w.refresh()
    settle(w)
    assert w.callout.note is None and w.app_settings.view.setup_note is None


def test_fix_appears_only_after_two_consecutive_refusals(window, backup, monkeypatch):
    # First refusal has no Fix on either tab; the ready state offers it.
    from conftest import FIXTURES
    backup.install_app()
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "refused.txt")
    after = backup.root / "after.txt"
    after.write_text((FIXTURES / "launchctl" / "through_app.txt").read_text().replace(
        "EEEEEEEE-0000-4000-8000-000000000005", "5E5E5E5E-0000-4000-8000-000000000001"))
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REREGISTERED", str(after))
    w = window()
    w.snapshot.cfg.lock.write_bytes(b"")
    note = w.callout.note
    assert note is not None and "Run Backup Now once more" in note.text.text()
    assert note.button is None and "click nothing else" in note.text.text()
    assert w.app_settings.view.setup_note is not None
    assert w.app_settings.view.setup_note.button is None
    assert w.app_settings.view.uninstall_button.isEnabled()
    assert w.toolbar_actions["run"].isEnabled()
    assert backup.calls() == []

    backup.launchctl(monkeypatch, "needs_update.txt")
    w.refresh()
    settle(w)
    note = w.callout.note
    assert note is not None and note.button is not None
    assert note.button.text() == "Fix Backup Job…"
    assert w.app_settings.view.setup_note.button.text() == "Fix Backup Job…"
    seen = respond(w.setup, "Cancel")
    note.button.click()
    settle(w)
    assert seen[0][0] == "Fix the backup job?" and backup.calls() == []
    seen = respond(w.setup, "Fix", "OK")
    w.app_settings.view.setup_note.button.click()
    settle(w)
    assert backup.calls() == ["service unregister", "service register"]
    assert seen[1][0] == "Done" and seen[1][1].startswith("Fixed")
    assert w.callout.note is None and w.app_settings.view.setup_note is None


def test_fix_with_the_same_record_explains_the_count_reset(window, backup, monkeypatch):
    from conftest import FIXTURES
    backup.install_app()
    (backup.root.parent / "service-state").write_text("1")
    backup.launchctl(monkeypatch, "needs_update.txt")
    monkeypatch.setenv("FAKE_LAUNCHCTL_PRINT_REREGISTERED",
                       str(FIXTURES / "launchctl" / "through_app.txt"))   # the same record
    w = window()
    w.snapshot.cfg.lock.write_bytes(b"")
    seen = respond(w.setup, "Fix", "OK")
    w.callout.note.button.click()
    settle(w)
    assert seen[1][0] == "The backup job wasn't fixed"
    assert "resets macOS's count" in seen[1][1]
    assert "Run Backup Now twice in a row" in seen[1][1]

# --- Phase 7: schedule and export folder in Settings ------------------------------

def answer_folder(editor, *buttons):
    # Clicks each button in turn, on the questions the folder change asks. An
    # answered box is marked on the Qt object: PySide may reuse a wrapper for
    # a new box at the same address, so Python identity can't tell them apart.
    from PySide6.QtCore import QTimer
    seen = []
    queue = list(buttons)

    def click():
        box = editor.folder_action.asked
        if box is None or box.property("answered"):
            if queue:
                QTimer.singleShot(10, click)
            return
        box.setProperty("answered", True)
        default = box.defaultButton()
        seen.append((box.text(), box.informativeText(),
                     default.text().replace("&", "") if default else None))
        want = queue.pop(0)
        target = next(b for b in box.buttons() if b.text().replace("&", "") == want)
        target.click()
        if queue:
            QTimer.singleShot(10, click)
    QTimer.singleShot(10, click)
    return seen


def folder_editor(window, backup, chosen):
    import subprocess
    w = window()
    editor = w.settings.options
    editor.folder_action.choose = lambda parent, start: str(chosen)

    def volumes(command, timeout, on_timeout, **kwargs):     # never the real mount
        return subprocess.CompletedProcess(command, 1, "", "")
    editor.folder_action.runner = volumes
    return w, editor


def test_schedule_controls_save_every_key(window, backup):
    from pbm import config, settings
    w = window()
    editor = w.settings.options
    assert editor.frequency.isEnabled() and editor.change_folder.isEnabled()
    assert editor.weekday.isHidden()
    # The retry limit the installed script declares (FAILED_RETRIES=3).
    assert ("a failed run is tried again at the next checks, up to 3 more times a period, "
            "then waits for the next period") in editor.schedule_note.text()
    editor.frequency.setCurrentIndex(1)
    assert not editor.weekday.isHidden()
    editor.weekday.setCurrentIndex(6)
    editor.start_hour.setCurrentIndex(2)
    w.wait()
    assert settings.read(config.load()).options == settings.Options(
        frequency="weekly", weekday="sun", start_hour=2)
    w.refresh()
    w.wait()
    assert w.dashboard.plan.text() == "Weekly on Sunday, from 02:00"


def test_schedule_controls_wait_for_a_script_that_reads_them(window, backup):
    (backup.root / "backup.sh").write_text('SETTINGS_FILE="$HOME/x"\n')
    w = window()
    editor = w.settings.options
    w.wait()
    assert editor.skip_shared.isEnabled()
    assert not editor.frequency.isEnabled() and not editor.change_folder.isEnabled()
    assert "doesn't read the schedule or export folder yet" in editor.applicability.text()
    assert "a failed run retries every check until it succeeds" in editor.schedule_note.text()


def test_first_export_folder_needs_no_guidance(window, backup, tmp_path):
    from pbm import config, settings
    chosen = tmp_path / "Photo Drive"
    chosen.mkdir()
    w, editor = folder_editor(window, backup, chosen)
    seen = answer_folder(editor, "Use This Folder")
    editor.change_folder.click()
    w.wait()
    assert seen and "hasn't exported anything yet" in seen[0][1]
    assert "already holds files" not in seen[0][1] and seen[0][2] == "Use This Folder"
    assert editor.destination == str(chosen) and editor.folder.text() == str(chosen)
    assert settings.read(config.load()).options.destination == str(chosen)   # saved at once
    assert not editor.dirty


def test_moved_export_needs_year_folders(window, backup, tmp_path):
    (backup.state / "export.db").write_text("")          # named only, never opened
    chosen = tmp_path / "moved"
    chosen.mkdir()
    w, editor = folder_editor(window, backup, chosen)
    seen = answer_folder(editor, "I've Moved the Export Here", "OK")
    editor.change_folder.click()
    w.wait()
    assert "has exported before" in seen[0][1] and "no year folders" in seen[1][1]
    assert editor.destination is None and not editor.dirty
    (chosen / "2024").mkdir()
    answer_folder(editor, "I've Moved the Export Here")
    editor.change_folder.click()
    w.wait()
    from pbm import config, settings
    assert editor.destination == str(chosen) and not editor.dirty
    assert settings.read(config.load()).options.destination == str(chosen)


def test_first_export_into_a_folder_holding_files_warns_with_cancel_default(window, backup,
                                                                           tmp_path):
    chosen = tmp_path / "Old Export"
    chosen.mkdir()
    (chosen / "2024").mkdir()
    w, editor = folder_editor(window, backup, chosen)
    seen = answer_folder(editor, "Cancel")
    editor.change_folder.click()
    w.wait()
    assert "already holds files" in seen[0][1] and seen[0][2] == "Cancel"
    assert editor.destination is None
    answer_folder(editor, "Use This Folder")
    editor.change_folder.click()
    w.wait()
    assert editor.destination == str(chosen)


def test_fresh_export_warns_about_files_and_needs_a_second_yes(window, backup, tmp_path):
    (backup.state / "export.db").write_text("")
    chosen = tmp_path / "fresh"
    chosen.mkdir()
    (chosen / "something.jpg").write_text("")
    w, editor = folder_editor(window, backup, chosen)
    seen = answer_folder(editor, "Start a Fresh Export Here", "Cancel")
    editor.change_folder.click()
    w.wait()
    # 2026-12-15: a folder holding files warns instead of refusing; Cancel stays the default.
    assert "already holds files" in seen[1][1] and editor.destination is None
    assert seen[1][2] == "Cancel"
    (chosen / "something.jpg").unlink()
    seen = answer_folder(editor, "Start a Fresh Export Here", "Cancel")
    editor.change_folder.click()
    w.wait()
    assert "exported again" in seen[1][1] and editor.destination is None
    answer_folder(editor, "Start a Fresh Export Here", "Start a Fresh Export Here")
    editor.change_folder.click()
    w.wait()
    assert editor.destination == str(chosen)


def test_unusable_folder_is_refused(window, backup):
    w, editor = folder_editor(window, backup, backup.state)
    seen = answer_folder(editor, "OK")
    editor.change_folder.click()
    w.wait()
    assert "state folder" in seen[0][1] and editor.destination is None



def test_run_again_question_explains_repeat_and_defaults_to_run(window, backup, monkeypatch,
                                                              tmp_path):
    from datetime import date
    backup.launchctl(monkeypatch, "idle.txt")
    backup.marker(date.today().isoformat())
    w = window()
    seen = answer(w, "Cancel")
    w.run_backup()
    w.wait()
    assert seen[0][0] == "Run the backup now?" and seen[0][2] == "Run Backup"
    assert "will back up again" in seen[0][1] and "8½ minutes" in seen[0][1]
    assert "only new or changed photos" in seen[0][1]
    assert not kickstarts(tmp_path) and not w.snapshot.cfg.run_now.exists()
    answer(w, "Run Backup")
    w.run_backup()
    w.wait()
    assert len(kickstarts(tmp_path)) == 1 and w.snapshot.cfg.run_now.exists()



@pytest.mark.parametrize("manual", [False, True])
def test_manual_run_details_in_dashboard_and_history(window, backup, monkeypatch, manual):
    backup.launchctl(monkeypatch, "idle.txt")
    path = backup.log("completed.log")
    if manual:
        path.write_text("Requested: Run Backup Now at 2026-11-08 03:16:00\n" + path.read_text())
    w = window()
    assert w.dashboard.last_requested.isHidden() == (not manual)
    assert ("Started by Run Backup Now" in w.dashboard.last_requested.text()) == manual
    assert ("Started by Run Backup Now" in w.history.table.item(0, 0).toolTip()) == manual
    w.history.table.selectRow(0)
    assert ("Started by Run Backup Now" in w.history.run_settings.text()) == manual


@pytest.mark.parametrize('recorded,expected', [
    ('skip_shared_albums=yes, missing_is_failure=no, frequency=weekly, weekday=sat, '
     'start_hour=3, destination=/Volumes/Photo Drive/Photos Export',
     ("Shared albums skipped\nMissing items don't fail the run",
      'Weekly on Saturday, from 03:00', 'Photo Drive › Photos Export')),
    ('skip_shared_albums=no, missing_is_failure=yes',
     ('Shared albums included\nMissing items fail the run', None, None)),
    (None, ('not recorded in this log', None, None)),
    ('skip_shared_albums=yes, missing_is_failure=no, frequency=daily, weekday=sun, start_hour=2',
     ("Shared albums skipped\nMissing items don't fail the run", 'Daily, from 02:00', None)),
    ('skip_shared_albums=yes, missing_is_failure=no, destination=/Volumes/Archive/Photos',
     ("Shared albums skipped\nMissing items don't fail the run", None, 'Archive › Photos')),
])
def test_last_run_settings_facts_use_only_recorded_log_values(
        window, backup, monkeypatch, recorded, expected):
    from dataclasses import replace
    from pbm import config
    backup.launchctl(monkeypatch, 'idle.txt')
    path = backup.log('completed.log')
    if recorded is not None:
        path.write_text('Settings: ' + recorded + '\n' + path.read_text())
    # Deliberately different current settings cannot supply missing evidence.
    config.load().settings.write_text('frequency=weekly\nweekday=mon\nstart_hour=9\n'
                                      'destination=/Volumes/Other/Export\n')
    w = window()
    d = w.dashboard
    labels = (d.last_settings, d.last_schedule, d.last_destination)
    for label, text in zip(labels, expected):
        assert label.text() == (text or '')
        assert label.parentWidget().isHidden() == (text is None)
    assert all(label.wordWrap() for label in labels)
    # A later run lacking evidence must clear/hide the previous run's facts.
    snapshot = w.snapshot.status
    result = snapshot.last_result
    missing = replace(result, value=replace(result.value, options=None))
    d.show_status(replace(snapshot, last_result=missing))
    assert d.last_settings is labels[0]  # labels update in place
    assert d.last_settings.text() == 'not recorded in this log'
    assert not d.last_settings.parentWidget().isHidden()
    assert d.last_schedule.parentWidget().isHidden()
    assert d.last_destination.parentWidget().isHidden()
    # Restoring recorded evidence makes the same rows available again.
    d.show_status(snapshot)
    for label, text in zip(labels, expected):
        assert label.parentWidget().isHidden() == (text is None)


@pytest.mark.parametrize('dark', [False, True])
def test_setup_banner_and_scroll_track_have_an_opaque_readable_surface(
        window, backup, monkeypatch, dark):
    from PySide6.QtGui import QColor
    from pbm.gui import theme
    monkeypatch.setattr(theme, 'is_dark', lambda: dark)
    backup.launchctl(monkeypatch, None)
    backup.log('failed_errors.log')
    w = window()
    w.show()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert not w.callout.isHidden()
    body = w.centralWidget()
    image = body.grab().toImage()
    ratio = image.devicePixelRatio()
    # Margins beside the translucent setup callout must be painted by its
    # parent, so it cannot composite against a dark or transparent surface.
    point = w.callout.mapTo(body, w.callout.rect().topLeft())
    background = image.pixelColor(int((point.x() + 2) * ratio), int((point.y() + 2) * ratio))
    assert background.alpha() == 255
    assert background.name() == theme.colours().window
    assert theme.contrast(QColor(theme.colours().text), background) >= 4.5
    # The visible scroll track has the same opaque backing, even on light.
    point = w.dashboard.mapTo(body, w.dashboard.rect().topRight())
    track = image.pixelColor(int(point.x() * ratio), int((point.y() + 20) * ratio))
    assert track.alpha() == 255
