"""The album list, from a stand-in for `osxphotos albums --json`: osxphotos never runs."""
import json
import subprocess
from dataclasses import replace
from pathlib import Path

from pbm import albums, config
from pbm.core import PbmError


def runner_for(stdout="", code=0, stderr="", raises=None, calls=None):
    def runner(command, timeout, on_timeout, **kwargs):
        if calls is not None:
            calls.append((command, timeout, kwargs))
        if raises:
            raise PbmError(on_timeout)
        return subprocess.CompletedProcess(command, code, stdout, stderr)
    return runner


def cfg():
    return replace(config.load(), osxphotos=Path("/x/osxphotos"))


def test_lists_own_albums_sorted_with_counts_and_never_shared():
    calls = []
    out = json.dumps({"albums": {"trips/Japan": 12, "Family": 340, "  ": 1},
                      "shared albums": {"Shared with Mum": 9}}, ensure_ascii=False)
    found = albums.list_albums(cfg(), runner_for(out, calls=calls))
    assert found.error is None
    assert found.albums == (albums.Album("Family", 340), albums.Album("trips/Japan", 12))
    command, timeout, kwargs = calls[0]
    assert command == ["/x/osxphotos", "albums", "--json"]
    assert timeout == albums.TIMEOUT and kwargs == {"capture_output": True, "text": True}


def test_failures_say_what_happened_and_what_to_check():
    denied = albums.list_albums(cfg(), runner_for(code=1, stderr="Traceback\nPermissionError: "
                                                               "Operation not permitted"))
    assert denied.albums == () and "Operation not permitted" in denied.error
    assert "Privacy & Security › Photos" in denied.error
    assert "took too long" in albums.list_albums(cfg(), runner_for(raises=True)).error
    assert "Couldn't read the album list" in albums.list_albums(cfg(), runner_for("not json")).error
    assert "Couldn't read" in albums.list_albums(cfg(), runner_for('{"albums": [1]}')).error
    assert albums.list_albums(cfg(), runner_for('{"albums": {}}')) == albums.AlbumList()


def test_path_override(monkeypatch):
    monkeypatch.setenv("PBM_OSXPHOTOS", "/elsewhere/osxphotos")
    assert config.load().osxphotos == Path("/elsewhere/osxphotos")
