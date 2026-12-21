import os
import plistlib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbm import config, place_icons, settings
from pbm.core import run
from test_proposals import LATER, make_file, make_log, write_list


def supported_script(cfg):
    cfg.script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    return config.load()


def test_settings_switch_is_capability_gated_for_each_photos_backup(qapp):
    from pbm.gui.backup_options import BackupOptions

    cfg = supported_script(config.load())
    added = config.backup_paths(cfg, 'b2')
    added.settings.parent.mkdir(parents=True)
    destination = cfg.destination.parent / 'Added'
    added.settings.write_text(f'name=Added Photos\ndestination={destination}\n')
    editor = BackupOptions()
    try:
        for current in cfg, cfg.for_backup(added):
            editor.show_config(current)
            editor.worker.wait()
            assert not editor.cleanup_group.isHidden()
            assert editor.cleanup.isEnabled() and not editor.cleanup.isChecked()
            editor.cleanup.click()
            editor.worker.wait()
            assert settings.read(current).options.cleanup
            assert 'Clean up removed photos' in settings.read(current).options.summary()
        editor.show_config(replace(cfg, cleanup_proposals=False))
        editor.worker.wait()
        assert editor.cleanup_group.isHidden()
        added.settings.write_text('kind=folder\n')
        editor.show_config(cfg.for_backup(added))
        editor.worker.wait()
        assert editor.cleanup_group.isHidden()
    finally:
        editor.stop()


def capture(widget, appearance, scene, qapp):
    out = os.environ.get('PBM_PHASE_13_SCREENSHOTS')
    if out:
        qapp.processEvents()
        path = Path(out) / f'{appearance}-{scene}.png'
        assert widget.grab().save(str(path)), path


@pytest.mark.parametrize('appearance', ['light', 'dark'])
def test_cleanup_review_move_and_screenshots(qapp, backup, monkeypatch, tmp_path, appearance):
    from PySide6.QtWidgets import QDialogButtonBox, QLabel

    from pbm.gui import theme
    from pbm.gui.main_window import MainWindow

    export = tmp_path / 'Photos Export'
    export.mkdir()
    monkeypatch.setenv('PBM_DEST', str(export))
    cfg = supported_script(config.load())
    cfg.plist.write_bytes(plistlib.dumps({'Label': cfg.label, 'StartInterval': 900}))
    cfg.settings.write_text('name=Photos Library\ncleanup=yes\n')
    cfg.lock.touch()
    monkeypatch.setattr(place_icons, 'icon_png', lambda place: b'')
    backup.marker('2026-11-30 09:30')
    backup.launchctl(monkeypatch, 'through_app.txt')
    paths = []
    for name, size in [
        ('2024/08/17/IMG_0102.HEIC', 4_200_000),
        ('2024/08/17/IMG_0102.MOV', 17_400_000),
        ('2024/08/17/IMG_0102.HEIC.xmp', 2_150),
        ('2025/01/26/Grandma’s garden.jpg', 3_815_000),
        ('2025/01/26/Grandma’s garden.jpg.xmp', 1_880),
        ('2025/01/26/album notes.txt', 740),
    ]:
        path = make_file(export, name)
        with path.open('r+b') as stream:
            stream.truncate(size)
        paths.append(path)
    write_list(make_log(backup, processed=2700), *paths)
    finder_calls = []

    def runner(args, *options, **kwargs):
        if args[0] == config.OPEN:
            finder_calls.append(args[1:])
            return SimpleNamespace(returncode=0)
        return run(args, *options, **kwargs)

    with monkeypatch.context() as colours:
        colours.setattr(theme, 'is_dark', lambda: appearance == 'dark')
        window = MainWindow(runner=runner)
        window.timer.stop()
        window.show()
        try:
            window.show_tab(window.settings)
            window.wait()
            editor = window.settings.options
            assert editor.cleanup.isChecked()
            assert 'Photos Export Removed' in editor.cleanup_note.text()
            window.settings.ensureWidgetVisible(editor.cleanup_group, 0, 88)
            capture(window, appearance, 'settings', qapp)

            window.show_tab(window.dashboard)
            window.wait()
            cleanup = window.dashboard.cleanup
            assert cleanup.isVisible() and cleanup.review_button.isEnabled()
            assert '6 files are no longer in this backup' in cleanup.text.text()
            capture(window, appearance, 'dashboard', qapp)
            cleanup.review_button.click()
            review = cleanup.review
            assert review is not None and review.isVisible()
            assert review.files.model().rowCount() == 6
            assert review.files.model().index(0, 0).data() == '2024/08/17/IMG_0102.HEIC'
            assert not any('more than 1%' in label.text() for label in review.findChildren(QLabel))
            buttons = review.findChild(QDialogButtonBox)
            cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
            assert cancel.isDefault() and not review.move_button.isDefault()
            capture(review, appearance, 'review', qapp)

            backup.launchctl(monkeypatch, 'running.txt')
            window.refresh()
            window.wait()
            assert not cleanup.review_button.isEnabled()
            assert 'A backup is running' in cleanup.review_button.toolTip()
            assert not review.move_button.isEnabled()
            assert 'A backup is running' in review.move_button.toolTip()
            cancel.click()
            assert all(path.exists() for path in paths)

            backup.launchctl(monkeypatch, 'through_app.txt')
            write_list(make_log(backup, name=LATER, processed=99), *paths)
            window.refresh()
            window.wait()
            cleanup.review_button.click()
            review = cleanup.review
            assert review is not None
            assert any('more than 1%' in label.text() for label in review.findChildren(QLabel))
            capture(review, appearance, 'review-over-threshold', qapp)
            review.move_button.click()
            window.wait()
            qapp.processEvents()
            assert not cleanup.isVisible()
            result = cleanup.result
            assert result is not None and '6 files moved to Photos Export Removed/' in result.text()
            capture(result, appearance, 'result', qapp)
            finder, = [button for button in result.buttons() if button.text() == 'Show in Finder']
            finder.click()
            window.wait()
            assert len(finder_calls) == 1 and Path(finder_calls[0][0]).parent.name == (
                'Photos Export Removed')
            assert all(not path.exists() for path in paths)
        finally:
            window.close()
            qapp.processEvents()
    theme.apply()
