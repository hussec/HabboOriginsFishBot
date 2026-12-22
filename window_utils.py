"""Seeing and controlling the game window. Every coordinate is relative to the game's client area.

Nothing is sent outside the game: clicks beyond its edges are refused, and on Windows the game must really be the window
under the pointer (otherwise the click would land on whatever is covering it).
"""
import os
import sys
import threading
import time

import cv2
import numpy as np

from util import log


class GameWindowError(Exception):
    """The game window is closed, minimised or cannot be read."""


class _Base:
    _warned = 0

    def size(self):
        raise NotImplementedError

    def grab(self, x, y, w, h):
        raise NotImplementedError

    def screenshot(self):
        w, h = self.size()
        return self.grab(0, 0, w, h)

    def _inside(self, x, y):
        w, h = self.size()
        if 0 <= x < w and 0 <= y < h:
            return True
        self._refuse(f"click at {x},{y} is outside the game")
        return False

    def _refuse(self, why):
        if time.time() - self._warned > 5:
            self._warned = time.time()
            log("Input not sent:", why)


if sys.platform == "win32":
    import pyautogui
    import win32api
    import win32con
    import win32gui
    from mss import mss

    WINDOW_TITLE = "Habbo Hotel: Origins"
    _local = threading.local()  # mss only works in the thread that created it

    def key_pressed(name):
        """F1..F12 pressed since the last call? Asks about that one key; no system-wide keyboard hook."""
        return bool(win32api.GetAsyncKeyState(win32con.VK_F1 + int(name[1:]) - 1) & 1)

    class GameWindow(_Base):
        def __init__(self, title=WINDOW_TITLE):
            self.title = title
            self._hwnd()

        def _hwnd(self):
            hwnd = win32gui.FindWindow(None, self.title)
            if not hwnd:
                raise GameWindowError(f"window '{self.title}' not found: is the game open?")
            return hwnd

        def _rect(self):
            hwnd = self._hwnd()
            try:
                left, top, right, bottom = win32gui.GetClientRect(hwnd)
                sx, sy = win32gui.ClientToScreen(hwnd, (left, top))
            except win32gui.error as e:
                raise GameWindowError(f"the game window was closed: {e}") from None
            if right <= left or bottom <= top:
                raise GameWindowError("the game window is minimised")
            return sx, sy, right - left, bottom - top

        def size(self):
            return self._rect()[2:]

        def grab(self, x, y, w, h):
            sx, sy, _, _ = self._rect()
            if not hasattr(_local, "sct"):
                _local.sct = mss()
            img = np.array(_local.sct.grab({"left": sx + x, "top": sy + y, "width": w, "height": h}))
            return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

        def _raise_window(self):
            try:
                win32gui.SetForegroundWindow(self._hwnd())
                time.sleep(0.15)
            except win32gui.error:
                pass  # Windows may refuse while you are using another program

        def _move(self, x, y):
            """Put the pointer over (x, y) of the game. False if another window is in the way."""
            if not self._inside(x, y):
                return False
            hwnd = self._hwnd()
            for attempt in range(2):
                sx, sy, _, _ = self._rect()
                point = (sx + x, sy + y)
                if win32gui.GetAncestor(win32gui.WindowFromPoint(point), win32con.GA_ROOT) == hwnd:
                    pyautogui.moveTo(*point, 0.2)
                    return True
                if attempt == 0:
                    self._raise_window()
            self._refuse("another window is covering the game")
            return False

        def _focused(self):
            if win32gui.GetForegroundWindow() != self._hwnd():
                self._raise_window()
            if win32gui.GetForegroundWindow() == self._hwnd():
                return True
            self._refuse("the game is not the active window")
            return False

        def hover(self, x, y):
            self._move(x, y)

        def click(self, x, y):
            if self._move(x, y):
                pyautogui.click()

        def double_click(self, x, y):
            if self._move(x, y):
                pyautogui.doubleClick()

        def mouse_down(self, x, y):
            if self._move(x, y):
                pyautogui.mouseDown()

        def mouse_up(self):
            pyautogui.mouseUp()

        def press(self, key):
            if self._focused():
                pyautogui.press(key)

        def press_special(self, name):
            """Escape, Return or BackSpace."""
            self.press({"Return": "enter"}.get(name, name.lower()))

        def type_text(self, text):
            if self._focused():
                pyautogui.write(text, interval=0.02)

        def close(self):
            win32gui.PostMessage(self._hwnd(), win32con.WM_CLOSE, 0, 0)

else:
    from Xlib import XK, X, display, error
    from Xlib.ext import xtest

    WINDOW_TITLE = "Habbo Origins"  # under Proton the title is "Habbo Origins: Keystone"
    _X_ERRORS = (error.XError, error.ConnectionClosedError, error.DisplayError, OSError)

    def key_pressed(name):
        return False  # no global hotkeys on Linux: use the control panel, or ESC on the debug window

    def display_open(name):
        try:
            display.Display(name).close()
            return True
        except Exception:
            return False

    def game_display():
        """Where the game runs: GAME_DISPLAY, else :99 (game_display.sh) if it is open, else the desktop."""
        # Xwayland uses an abstract socket, with no file in /tmp: connecting is the only reliable check
        return os.environ.get("GAME_DISPLAY") or (":99" if display_open(":99") else os.environ.get("DISPLAY"))

    class GameWindow(_Base):
        def __init__(self, title=WINDOW_TITLE):
            name = game_display()
            try:
                self.d = display.Display(name)
                self.root = self.d.screen().root
                self.win = self._find(self.root, title)
            except _X_ERRORS as e:
                raise GameWindowError(f"cannot open display {name}: {e}") from None
            if self.win is None:
                self.d.close()
                raise GameWindowError(f"window '{title}' not found on display {name}: is the game open?")
            if name == os.environ.get("DISPLAY"):
                log("Warning: the game is on your own desktop, so the bot will use your mouse. See game_display.sh")

        def _find(self, win, title):
            # recursive: without a window manager there is no _NET_CLIENT_LIST
            try:
                name = win.get_wm_name()
                children = win.query_tree().children
            except error.XError:
                return None  # closed while we were looking
            # starts with, not contains: a browser tab may mention the game in its title
            if isinstance(name, str) and name.startswith((title, "Habbo Hotel: Origins")):
                return win
            for child in children:
                found = self._find(child, title)
                if found:
                    return found
            return None

        def size(self):
            try:
                g = self.win.get_geometry()
            except _X_ERRORS as e:
                raise GameWindowError(f"the game window was closed: {e}") from None
            return g.width, g.height

        def grab(self, x, y, w, h):
            try:
                raw = self.win.get_image(x, y, w, h, X.ZPixmap, 0xFFFFFFFF)
            except _X_ERRORS as e:
                raise GameWindowError(f"cannot read the game window: {e}") from None
            return np.frombuffer(raw.data, np.uint8).reshape(h, w, 4)[..., :3].copy()

        def _button(self, event):
            xtest.fake_input(self.d, event, 1)
            self.d.sync()

        def hover(self, x, y):
            if not self._inside(x, y):
                return False
            pos = self.root.translate_coords(self.win, x, y)  # client -> root
            # the game (~25 FPS) has to see the mouse arrive and rest on the target, otherwise it ignores the click
            start = self.root.query_pointer()
            for i in range(1, 11):
                xtest.fake_input(self.d, X.MotionNotify,
                                 x=start.root_x + (pos.x - start.root_x) * i // 10,
                                 y=start.root_y + (pos.y - start.root_y) * i // 10)
                self.d.sync()
                time.sleep(0.02)
            return True

        def click(self, x, y):
            if not self.hover(x, y):
                return False
            time.sleep(0.15)
            self._button(X.ButtonPress)
            time.sleep(0.05)
            self._button(X.ButtonRelease)
            return True

        def double_click(self, x, y):
            # one click() takes ~0.4 s (arrive + rest); two in a row would not count as a double click
            if self.click(x, y):
                time.sleep(0.08)
                self._button(X.ButtonPress)
                time.sleep(0.03)
                self._button(X.ButtonRelease)

        def mouse_down(self, x, y):
            if self.hover(x, y):
                time.sleep(0.15)
                self._button(X.ButtonPress)

        def mouse_up(self):
            self._button(X.ButtonRelease)

        def press(self, key):
            # goes to the window under the pointer (:99 has no window manager; the bot has already clicked the game)
            self._key(XK.string_to_keysym(key))

        def press_special(self, name):
            """Return, Escape, BackSpace..."""
            self._key(XK.string_to_keysym(name))

        def type_text(self, text):
            # Latin-1 (includes á, ç, ê...): the keysym is the character's own code
            for ch in text:
                if ch.isprintable() and ord(ch) < 256:
                    self._key(ord(ch))
                    time.sleep(0.02)

        def _key(self, keysym):
            code = self.d.keysym_to_keycode(keysym)
            if not code:
                return
            # capitals and symbols are on the key's 2nd level: hold Shift
            shift = self.d.keycode_to_keysym(code, 0) != keysym
            shift_code = self.d.keysym_to_keycode(XK.XK_Shift_L)
            if shift:
                xtest.fake_input(self.d, X.KeyPress, shift_code)
            xtest.fake_input(self.d, X.KeyPress, code)
            self.d.sync()
            time.sleep(0.03)
            xtest.fake_input(self.d, X.KeyRelease, code)
            if shift:
                xtest.fake_input(self.d, X.KeyRelease, shift_code)
            self.d.sync()


class DryRun:
    """Looks at the game but only logs what it would click or press."""

    def __init__(self, game):
        self._game = game
        self.size, self.grab, self.screenshot = game.size, game.grab, game.screenshot

    def __getattr__(self, name):
        if name not in ("click", "double_click", "hover", "mouse_down", "mouse_up", "press", "press_special", "type_text"):
            raise AttributeError(name)
        return lambda *args: log("[dry run]", name, *args)
