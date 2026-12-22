# pbm.setup: first launch and updates (Phase 14).
import fcntl
import os
from pathlib import Path

import pytest

from pbm import config, settings, setup
from pbm.core import PbmError


def test_the_app_runs_only_from_applications():
    applications = Path("/Applications")
    assert setup.misplaced(None) is None   # python -m pbm: no bundle
    assert setup.misplaced(applications / "Bilby Backup.app") is None
    for elsewhere in ("/Volumes/Bilby Backup/Bilby Backup.app",
                      "/Users/someone/Downloads/Bilby Backup.app",
                      "/Users/someone/Applications/Bilby Backup.app",
                      "/private/var/folders/ab/T/AppTranslocation/1234/d/Bilby Backup.app"):
        problem = setup.misplaced(Path(elsewhere))
        assert problem and "Applications folder" in problem


# --- the installed script --------------------------------------------------------


def cfg():
    return config.load()


def test_script_state_compares_with_the_shipped_script(backup):
    cfg().script.unlink()   # the fixture installs it
    assert setup.script_state(cfg()).kind == "missing"
    cfg().script.write_bytes(config.SCRIPT_SOURCE.read_bytes())
    assert setup.script_state(cfg()).kind == "current"
    cfg().script.write_text("# an older script\n")
    changed = setup.script_state(cfg())
    assert changed.kind == "changed" and setup.UPDATE in changed.text


def test_script_replacement_preserves_open_readers_and_cleans_up(tmp_path, monkeypatch):
    path = tmp_path / "support" / config.SCRIPT_NAME
    path.parent.mkdir()
    path.write_bytes(b"old script\n")
    write = Path.write_bytes

    def private_sibling(temporary, data):
        assert temporary.parent == path.parent and temporary != path
        assert temporary.stat().st_mode & 0o777 == 0o600
        return write(temporary, data)
    monkeypatch.setattr(Path, "write_bytes", private_sibling)
    with path.open("rb") as running:
        setup.write_script(path)
        assert running.read() == b"old script\n"
    assert path.read_bytes() == config.SCRIPT_SOURCE.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o755
    before = path.stat().st_ino

    def fail(source, target):
        assert source.parent == path.parent and target == path
        raise OSError("rename failed")
    monkeypatch.setattr(os, "rename", fail)
    with pytest.raises(OSError, match="rename failed"):
        setup.write_script(path)
    assert path.stat().st_ino == before
    assert list(path.parent.iterdir()) == [path]


def test_the_script_is_installed_only_while_idle_and_unlocked(backup, monkeypatch):
    cfg().script.unlink()
    backup.launchctl(monkeypatch, "running.txt")
    with pytest.raises(PbmError, match="running"):
        setup.update_script(cfg())
    assert not cfg().script.exists()
    backup.launchctl(monkeypatch, "idle.txt")
    cfg().lock.write_text("")
    with open(cfg().lock, "rb") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(PbmError, match="lock"):
            setup.update_script(cfg())
    assert not cfg().script.exists()
    assert "updated" in setup.update_script(cfg())
    assert cfg().script.read_bytes() == config.SCRIPT_SOURCE.read_bytes()


# --- first launch ------------------------------------------------------------------

def test_first_launch_installs_the_script_and_leaves_main_as_a_removed_record(backup):
    # No settings yet: main is skipped quietly from now on, and listed nowhere;
    # the first backup is made on the New Backup screen.
    cfg().script.unlink()
    assert setup.first_launch(cfg()) is False
    assert cfg().script.read_bytes() == config.SCRIPT_SOURCE.read_bytes()
    assert cfg().settings.read_bytes() == settings.DELETED_RECORD
    assert config.backups(cfg()) == [] and config.backups(cfg(), include_removed=True) == []
    assert setup.script_state(cfg()).kind == "current"
    with pytest.raises(PbmError, match="cannot be removed|turned off"):
        settings.save(cfg(), settings.Options(removed=True))   # main is never edited back


def test_first_launch_leaves_an_existing_main_backup_alone(backup):
    # A main backup set up before (this Mac's) carries on exactly as it was.
    cfg().script.unlink()
    text = f"destination={backup.root / 'dest'}\nfrequency=weekly\n"
    cfg().settings.write_text(text)
    assert setup.first_launch(cfg()) is True
    assert cfg().settings.read_text() == text and cfg().script.exists()
    assert [b.id for b in config.backups(cfg())] == ["main"]


def test_first_launch_never_hides_a_main_that_has_backed_up(backup):
    # Defaults with no settings file, but a successful backup: still main's.
    cfg().script.unlink()
    backup.marker("2026-12-01 03:00\n")
    assert setup.first_launch(cfg()) is True
    assert not cfg().settings.exists()


def test_first_launch_writes_nothing_while_a_backup_runs(backup, monkeypatch):
    cfg().script.unlink()
    backup.launchctl(monkeypatch, "running.txt")
    with pytest.raises(PbmError, match="running"):
        setup.first_launch(cfg())
    assert not cfg().script.exists() and not cfg().settings.exists()


def test_the_removed_record_never_replaces_a_file(backup):
    cfg().settings.write_text("name=Mine\n")
    assert settings.create_defaults(cfg(), deleted=True) is False
    assert cfg().settings.read_text() == "name=Mine\n"


def test_the_first_backup_starts_switched_on_and_others_off(backup):
    folder = str(backup.root / "dest")
    first = settings.create_backup(cfg(), settings.Options(name="Photos", destination=folder),
                                   enabled=True)
    later = settings.create_backup(cfg(), settings.Options(name="More", destination=folder))
    assert settings.read(first).options.enabled and not settings.read(later).options.enabled
