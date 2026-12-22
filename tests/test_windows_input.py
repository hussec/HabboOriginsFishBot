"""The Windows half of window_utils with pretend Windows modules: it must never click or type on another program."""
import importlib.util
import sys
import types

import pytest
from conftest import ROOT

GAME, OTHER = 11, 22


@pytest.fixture
def win(monkeypatch):
    w = types.SimpleNamespace(top=GAME, front=GAME, can_raise=True, rect=(0, 0, 960, 540), sent=[])

    def raise_window(h):
        if w.can_raise:
            w.top = w.front = h
    gui = types.ModuleType("win32gui")
    gui.error = type("error", (Exception,), {})
    gui.FindWindow = lambda c, t: GAME if t == "Habbo Hotel: Origins" else 0
    gui.GetClientRect = lambda h: w.rect
    gui.ClientToScreen = lambda h, p: (p[0] + 100, p[1] + 50)
    gui.WindowFromPoint = lambda p: w.top
    gui.GetAncestor = lambda h, f: h
    gui.GetForegroundWindow = lambda: w.front
    gui.SetForegroundWindow = raise_window
    con = types.ModuleType("win32con")
    con.GA_ROOT, con.VK_F1, con.WM_CLOSE = 2, 0x70, 16
    auto = types.ModuleType("pyautogui")
    for name in ("moveTo", "click", "doubleClick", "mouseDown", "mouseUp", "press", "write"):
        setattr(auto, name, lambda *a, _n=name, **k: w.sent.append((_n, *a)))
    mss = types.ModuleType("mss")
    mss.mss = object
    for name, m in {"win32gui": gui, "win32con": con, "win32api": types.ModuleType("win32api"), "pyautogui": auto,
                    "mss": mss}.items():
        monkeypatch.setitem(sys.modules, name, m)
    monkeypatch.setattr(sys, "platform", "win32")
    spec = importlib.util.spec_from_file_location("window_utils_win", f"{ROOT}/window_utils.py")
    w.module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w.module)
    w.game = w.module.GameWindow()
    return w


def test_clicks_the_game(win):
    win.game.click(10, 20)
    assert win.sent == [("moveTo", 110, 70, 0.2), ("click",)]


def test_brings_the_game_back_when_covered(win):
    win.top = win.front = OTHER
    win.game.click(10, 20)
    assert ("click",) in win.sent


def test_sends_nothing_to_another_program(win):
    win.top, win.front, win.can_raise = OTHER, OTHER, False
    win.game.click(10, 20)
    win.game.double_click(10, 20)
    win.game.mouse_down(10, 20)
    win.game.press("q")
    win.game.type_text("hello")
    assert win.sent == []


def test_sends_nothing_outside_the_window(win):
    win.game.click(-5, 20)
    win.game.click(960, 20)
    assert win.sent == []


def test_minimised_window(win):
    win.rect = (0, 0, 0, 0)
    with pytest.raises(win.module.GameWindowError):
        win.game.size()
