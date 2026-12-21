"""The app's preferences file: the accent colour only, saved atomically."""
from pathlib import Path

import pytest

from pbm import config, preferences
from pbm.core import PbmError


def test_missing_odd_and_saved(tmp_path):
    path = tmp_path / "Photos Backup/preferences"
    assert preferences.read_accent(path) == "tan"
    path.parent.mkdir()
    path.write_bytes(b"accent=neon\n")
    assert preferences.read_accent(path) == "tan"
    path.write_bytes(b"future=1\naccent=heather\n")
    assert preferences.read_accent(path) == "heather"
    preferences.save_accent(path, "dusty-blue")
    assert path.read_text() == "future=1\naccent=dusty-blue\n"
    assert sorted(p.name for p in path.parent.iterdir()) == ["preferences"]   # no leftovers


def test_save_makes_the_folder_and_reports_failure(tmp_path):
    path = tmp_path / "new/preferences"
    preferences.save_accent(path, "sand")
    assert preferences.read_accent(path) == "sand"
    path.parent.chmod(0o500)
    try:
        with pytest.raises(PbmError, match="Couldn't save the accent colour"):
            preferences.save_accent(path, "tan")
    finally:
        path.parent.chmod(0o700)
    assert preferences.read_accent(path) == "sand"


def test_path_without_loading_config(monkeypatch, tmp_path):
    monkeypatch.delenv("PBM_PREFERENCES", raising=False)
    assert config.preferences_path(home=tmp_path) == \
        tmp_path / "Library/Application Support/Photos Backup/preferences"
    monkeypatch.setenv("PBM_PREFERENCES", str(tmp_path / "p"))
    assert config.preferences_path() == Path(tmp_path / "p") == config.load().preferences
