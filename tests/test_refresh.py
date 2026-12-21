"""The refresh keeps the launcher's setup answer for a while (gui/refresh.py)."""

from types import SimpleNamespace

from pbm import launchd, service
from pbm.gui.refresh import Refresher

LOADED = launchd.AgentState(loaded=True, state="not running")
GONE = launchd.AgentState(loaded=False)


def counting(monkeypatch):
    asked: list[bool] = []

    def setup_state(cfg, agent):
        asked.append(bool(agent.loaded))
        return service.Setup("set up" if agent.loaded else "not set up", "")
    monkeypatch.setattr(service, "setup_state", setup_state)
    return asked


def test_the_launchers_answer_is_kept_for_ten_seconds(monkeypatch):
    asked = counting(monkeypatch)
    now = [100.0]
    refresher = Refresher(monitor=SimpleNamespace(), history=SimpleNamespace(),
                          clock=lambda: now[0])
    cfg = SimpleNamespace(legacy=False)
    assert refresher.setup_state(cfg, GONE).kind == "not set up"
    now[0] += 9.9
    refresher.setup_state(cfg, GONE)
    assert asked == [False]                           # kept
    now[0] += 0.1
    refresher.setup_state(cfg, GONE)
    assert asked == [False, False]                    # 10 s on: asked again


def test_a_recheck_asks_at_once_and_a_loaded_job_is_never_kept(monkeypatch):
    asked = counting(monkeypatch)
    refresher = Refresher(monitor=SimpleNamespace(), history=SimpleNamespace(), clock=lambda: 0.0)
    cfg = SimpleNamespace(legacy=False)
    refresher.setup_state(cfg, GONE)
    refresher.recheck_setup = True
    refresher.setup_state(cfg, GONE)
    assert asked == [False, False] and not refresher.recheck_setup
    # Loaded: free to read every time, and it drops the kept answer, so an
    # Uninstall straight after gets a fresh one.
    assert refresher.setup_state(cfg, LOADED).kind == "set up"
    refresher.setup_state(cfg, GONE)
    assert asked == [False, False, True, False]

