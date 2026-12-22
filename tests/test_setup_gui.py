# The first-launch screen and Update Backup Script (Phase 14), offscreen,
# against stand-ins: the fake launcher and launchctl, never SMAppService.
import pytest

from pbm import config, settings
from tests.test_gui import close, settle


class NewBackup:
    # Stands in for the New Backup screen (BackupList.create): the options it
    # "created", or None for Cancel. The real screen is tested below.
    def __init__(self, folder=None):
        self.folder = folder
        self.asked = []

    def __call__(self, first=False):
        self.asked.append(first)
        return None if self.folder is None else settings.Options(destination=self.folder)


@pytest.fixture
def first_window(qapp, backup, monkeypatch):
    # No script installed, no settings: a first launch. The New Backup screen
    # is the stand-in, set before the first refresh is drawn.
    from pbm.gui.main_window import MainWindow
    monkeypatch.delenv("PBM_DEST")
    backup.install_app()
    (backup.root / "backup.sh").unlink()
    backup.launchctl(monkeypatch, None)       # not loaded: the job isn't set up
    made = []

    def make(screen=None):
        w = MainWindow(refresh_seconds=3600)
        w.callout.welcome.add_backup = screen or NewBackup()
        made.append(w)
        settle(w)
        return w
    yield make
    close(made)


def test_first_launch_opens_the_new_backup_screen_then_offers_scheduled_backups(
        first_window, backup):
    screen = NewBackup(str(backup.root / "dest"))
    w = first_window(screen)
    welcome = w.callout.welcome
    cfg = config.load()
    assert screen.asked == [True]   # by itself, once, as the first backup
    assert cfg.script.read_bytes() == config.SCRIPT_SOURCE.read_bytes()
    assert cfg.settings.read_bytes() == settings.DELETED_RECORD   # main: skipped quietly
    # Part 2: shown until answered.
    assert welcome.currentWidget() is welcome.welcome
    assert welcome.welcome.currentWidget() is welcome.ready
    assert "ready to back up to" in welcome.done_text.text()
    offered = []
    w.setup.set_up = lambda: offered.append(True)
    welcome.set_up.click()
    assert offered == [True] and welcome.currentWidget() is welcome.content
    assert backup.calls() == [] and screen.asked == [True]


def test_cancelling_it_shows_no_backups_yet(first_window, backup):
    screen = NewBackup()
    w = first_window(screen)
    welcome = w.callout.welcome
    assert screen.asked == [True] and config.load().script.exists()
    assert welcome.currentWidget() is welcome.welcome
    assert welcome.welcome.currentWidget() is welcome.empty
    assert w.backup_list.list.count() == 0
    assert not w.toolbar_actions["run"].isEnabled()
    assert not w.toolbar_actions["photos"].isEnabled()
    # Add Backup opens the same screen; first launch doesn't run again.
    welcome.add_button.click()
    assert screen.asked == [True, True]
    again = first_window(screen)
    assert screen.asked == [True, True]   # a later opening: not a first launch
    assert again.callout.welcome.currentWidget() is again.callout.welcome.welcome
    assert backup.calls() == []


def test_the_first_backup_made_shows_the_window_as_usual(first_window, backup):
    # The New Backup screen made a backup (here directly), switched on.
    folder = str(backup.root / "dest")

    def create(first=False):
        made = settings.create_backup(config.load(), settings.Options(
            name="Pictures", destination=folder), enabled=first)
        assert settings.read(made).options.enabled
        return settings.Options(destination=folder)
    w = first_window(create)
    welcome = w.callout.welcome
    welcome.finish(False)
    settle(w)
    assert welcome.currentWidget() is welcome.content
    assert [w.backup_list.list.item(i).data(0x0100) for i in range(w.backup_list.list.count())] \
        == ["b2"]
    assert w.snapshot.cfg.backup_id == "b2"


def test_an_existing_main_backup_is_left_alone(first_window, backup):
    # Settings from before (this Mac's): the script goes in, nothing else changes.
    text = f"destination={backup.root / 'dest'}\n"
    (backup.state / "backup-settings").write_text(text)
    screen = NewBackup()
    w = first_window(screen)
    welcome = w.callout.welcome
    assert screen.asked == [] and config.load().script.exists()
    assert (backup.state / "backup-settings").read_text() == text
    assert welcome.welcome.currentWidget() is welcome.ready
    assert welcome.done_text.text() == "Bilby Backup is ready."
    welcome.finish(False)
    settle(w)
    assert welcome.currentWidget() is welcome.content and w.backup_list.list.count() == 1


def test_a_problem_is_shown_and_add_backup_tries_again(first_window, backup, monkeypatch):
    shown = []
    monkeypatch.setattr("pbm.gui.first_launch.message",
                        lambda parent, title, text: type("Box", (), {
                            "exec": lambda self: shown.append(text)})())
    import fcntl
    lock = config.load().lock
    lock.write_text("")
    screen = NewBackup()
    with open(lock, "rb") as held:
        fcntl.flock(held, fcntl.LOCK_EX)   # a backup starting meanwhile
        w = first_window(screen)
    welcome = w.callout.welcome
    assert shown and "lock" in shown[0] and screen.asked == []
    assert not config.load().script.exists() and welcome.add_button.isEnabled()
    assert welcome.add_button.text() == "Continue"
    welcome.add_button.click()
    settle(w)
    assert config.load().script.exists() and screen.asked == [True]


@pytest.mark.parametrize("kind", ["photos", "folder"])
def test_the_new_backup_screen_makes_the_first_backup_switched_on(qapp, backup, tmp_path, kind):
    from pbm import service
    from pbm.gui.backup_dialog import EXPECT, BackupDialog
    from tests.test_service import Volumes
    cfg = config.load()
    cfg.settings.write_bytes(settings.DELETED_RECORD)
    dialog = BackupDialog(None, cfg, runner=Volumes({"/": True}), first=True)
    labels = [label.text() for label in dialog.findChildren(type(dialog.feedback))]
    assert EXPECT in labels
    dialog.choose_kind(kind)
    if kind == "folder":
        source = tmp_path / "Documents"
        source.mkdir()
        dialog.source_chosen(service.SourceCheck(str(source), volume="internal", bytes=1))
    dialog.name.setText("First")
    folder = tmp_path / "Copies"
    folder.mkdir()
    dialog.chosen(str(folder))
    dialog.save()
    dialog.worker.wait()
    qapp.processEvents()
    assert dialog.created is not None and dialog.created_options.destination == str(folder)
    options = settings.read(dialog.created).options
    assert options.enabled and options.kind == kind
    assert [b.id for b in config.backups(cfg)] == [dialog.created.id]
    dialog.deleteLater()
    later = BackupDialog(None, cfg, runner=Volumes({"/": True}))   # the + button: still off
    assert EXPECT not in [label.text() for label in later.findChildren(type(later.feedback))]
    later.deleteLater()


def test_update_backup_script_after_an_update(qapp, backup, monkeypatch):
    from pbm.gui.main_window import MainWindow
    backup.install_app()
    backup.launchctl(monkeypatch, "idle.txt")
    (backup.root / "backup.sh").write_text("# the previous version's script\n")
    w = MainWindow(refresh_seconds=3600)
    w.wait()
    try:
        assert w.callout.welcome.currentWidget() is w.callout.welcome.content
        note = w.callout.update_note
        assert note is not None and "new backup script" in note.text.text()
        assert note.button.text() == "Update Backup Script…"
        w.setup.ask = lambda *args, **kwargs: True
        w.setup.tell = lambda *args, **kwargs: None
        note.button.click()
        settle(w)
        assert config.load().script.read_bytes() == config.SCRIPT_SOURCE.read_bytes()
        assert w.callout.update_note is None and backup.calls() == []
    finally:
        close([w])


@pytest.mark.parametrize('appearance', ['light', 'dark'])
def test_setup_screenshots(first_window, backup, monkeypatch, qapp, appearance):
    # Captured only with PBM_SETUP_SCREENSHOTS set to a folder; always checks the screens.
    import os

    from pbm.gui import theme
    from pbm.gui.backup_dialog import BackupDialog
    from tests.test_service import Volumes
    out = os.environ.get('PBM_SETUP_SCREENSHOTS')

    def grab(widget, scene):
        if out:
            qapp.processEvents()
            assert widget.grab().save(f'{out}/{appearance}-{scene}.png')

    with monkeypatch.context() as colours:
        colours.setattr(theme, 'is_dark', lambda: appearance == 'dark')
        w = first_window()
        w.restyle()
        w.show()
        screen = w.callout.welcome
        assert screen.currentWidget() is screen.welcome   # kept through restyle
        grab(w, 'no-backups')
        dialog = BackupDialog(w, config.load(), runner=Volumes({"/": True}), first=True)
        dialog.choose_kind('photos')
        dialog.show()
        grab(dialog, 'first-backup')
        dialog.close()
        dialog.deleteLater()
        screen.add_backup = NewBackup(str(backup.root / "dest"))
        screen.add_button.click()
        settle(w)
        assert screen.welcome.currentWidget() is screen.ready
        grab(w, 'first-launch-ready')
        screen.finish(False)
        config.load().script.write_text("# the previous version's script\n")
        settle(w)
        assert w.callout.update_note is not None
        grab(w, 'update-script')
