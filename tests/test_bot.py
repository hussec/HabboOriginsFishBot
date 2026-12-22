"""Whole fishing sessions against a pretend game."""
import csv
import time

import cv2
import numpy as np
import pytest
from conftest import picture

import botproc
import fish_map
import fishing_bot
import rooms
import templates
from window_utils import GameWindowError

SETTINGS = {**fishing_bot.CONFIG, "motion_interval": 0.25, "save_screenshots": False, "derby": False}


class PretendGame:
    """The pier with one swimming fish. A click on it makes the avatar cast, and it bites a few seconds later."""

    def __init__(self):
        self.base = picture("rooms", "SNOUTHILL_PIER.png")
        self.golden = picture("prints", "minigame_golden.png")[::2, ::2]  # it was saved at 2x
        self.bubble = templates.image("fishing_bubble")
        self.start = time.time()
        self.cast_at = None
        self.caught_at = None
        self.events = []
        self.closed = False

    def size(self):
        return 960, 540

    def fish(self):
        t = time.time() - self.start
        return int(560 + 25 * np.sin(t / 2)), int(300 + 6 * np.sin(t / 3))

    def screenshot(self):
        if self.closed:
            raise GameWindowError("closed")
        f, now = self.base.copy(), time.time()
        if self.cast_at and now - self.cast_at > 5:
            self.cast_at, self.caught_at = None, now
        if self.cast_at and now - self.cast_at > 1:
            f[250:250 + self.bubble.shape[0], 500:500 + self.bubble.shape[1]] = self.bubble
        if not self.cast_at:
            cv2.ellipse(f, self.fish(), (7, 3), 0, 0, 360, (120, 90, 20), -1)
        if self.caught_at and now - self.caught_at < 10:
            y = 100 - int(now - self.caught_at) * 5
            f[y:y + 40, 100:350] = self.golden
        return f

    def grab(self, x, y, w, h):
        return self.screenshot()[y:y + h, x:x + w]

    def click(self, x, y):
        self.events.append(("click", x, y))
        fx, fy = self.fish()
        if not self.cast_at and abs(x - fx) < 30 and abs(y - fy) < 20:
            self.cast_at = time.time()

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a: self.events.append((name, *a))


@pytest.fixture
def files(monkeypatch, tmp_path):
    monkeypatch.setattr(fishing_bot, "XP_LOG", str(tmp_path / "xp.csv"))
    monkeypatch.setattr(fishing_bot, "MINIGAME_LOG", str(tmp_path / "minigames.csv"))
    monkeypatch.setattr(fishing_bot, "CATCH_STAMP", str(tmp_path / "stamp"))
    monkeypatch.setattr(fish_map, "CAUGHT_FILE", str(tmp_path / "caught.txt"))
    monkeypatch.setattr(fish_map.caught, "__defaults__", (str(tmp_path / "caught.txt"),))
    monkeypatch.setattr(fishing_bot, "CAPTURES_DIR", str(tmp_path / "captures"))
    monkeypatch.setattr(botproc, "PAUSE_FILE", str(tmp_path / "pause"))
    return tmp_path


def play(bot, seconds):
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(bot.step())


def test_catches_a_fish_and_records_it_once(clock, files):
    game = PretendGame()
    bot = fishing_bot.Bot(game, settings=SETTINGS)
    play(bot, 40)
    assert game.caught_at
    rows = list(csv.reader(open(files / "xp.csv")))
    assert rows and all(r[1:] == ["Mahi Mahi", "1825"] for r in rows)
    assert (files / "caught.txt").read_text() == "Mahi Mahi\n"
    assert (files / "stamp").exists()


def test_never_clicks_with_the_line_in_the_water(clock, files):
    game = PretendGame()
    bot = fishing_bot.Bot(game, settings=SETTINGS)
    seen = 0
    for _ in range(1500):
        before = len(game.events)
        fishing = bot.state == "FISHING"
        time.sleep(bot.step())
        if fishing:
            seen += 1
            assert len(game.events) == before
        if seen > 20:
            break
    assert seen > 20


def test_minigame_presses_the_key_that_centres_the_needle_and_is_logged(clock, files):
    game = PretendGame()
    bot = fishing_bot.Bot(game, settings=SETTINGS)
    bot.update_room(game.screenshot())
    small = picture("prints", "minigame.png")
    frame = np.zeros((540, 960, 3), np.uint8)
    frame[:350, :560] = small
    assert bot.play_minigame(frame)
    for _ in range(20):
        time.sleep(0.1)
        assert bot.play_minigame(game.base) == (time.time() - bot.minigame_seen < 1)
    assert bot.minigame is None
    time.sleep(9)
    bot.wait_minigame_result(game.base)
    rows = list(csv.reader(open(files / "minigames.csv")))
    assert len(rows) == 2 and rows[1][6] == "lost"


def test_kraken_button_is_released_when_the_bot_stops(clock, files):
    game = PretendGame()
    bot = fishing_bot.Bot(game, settings=SETTINGS)
    bot.mouse_held = True
    bot.release()
    bot.release()
    assert [e for e in game.events if e[0] == "mouse_up"] == [("mouse_up",)]


def test_survives_the_game_closing_and_stops_after_max_hours(clock, files):
    game = PretendGame()
    bot = fishing_bot.Bot(game, settings=SETTINGS)
    game.closed = True
    back = PretendGame()
    tries = []

    def reconnect():
        tries.append(1)
        if len(tries) < 3:
            raise GameWindowError("not yet")
        return back
    start = time.time()
    fishing_bot.run(bot, reconnect, 0.01)
    assert bot.game is back and len(tries) == 3
    assert 36 <= time.time() - start < 80


def test_closes_a_window_in_the_way(clock, files, portuguese):
    game = PretendGame()
    game.base[100:100 + 15, 300:300 + 85] = templates.image("purse")
    bot = fishing_bot.Bot(game, settings=SETTINGS)
    assert bot.handle_dialogs(game.base)
    assert game.events[-1] == ("click", 300 + 42 + 112, 100 + 7 + 2)


def test_fishes_in_a_hole(clock, files):
    game = PretendGame()
    game.base = picture("rooms", "MY_ROOM.png")
    game.fish = lambda: (5, 5)
    bot = fishing_bot.Bot(game, settings=SETTINGS)
    bot.update_room(game.base)
    assert bot.room == "MY_ROOM"
    bot.fish_holes(game.base)
    assert game.events[-1][0] == "double_click" and bot.hole


def test_failed_navigation_backs_off(clock, files, monkeypatch):
    game = PretendGame()
    bot = fishing_bot.Bot(game, auto_room=True, settings=SETTINGS)
    tries = []
    monkeypatch.setattr(fishing_bot, "can_navigate", lambda r: True)
    monkeypatch.setattr(bot, "_wanted_room", lambda: "GARDEN")
    monkeypatch.setattr(fishing_bot, "navigate", lambda *a: tries.append(time.time()) or False)
    for _ in range(3600):
        bot.change_room()
        time.sleep(1)
    gaps = [round(b - a) for a, b in zip(tries, tries[1:])]
    assert gaps[:3] == [30, 60, 120] and max(gaps) == 600


def test_every_room_reference_is_recognised():
    for name in ("GARDEN", "INFOBUS_PARK", "SNOUTHILL_PIER", "MY_ROOM"):
        assert rooms.detect_room(picture("rooms", f"{name}.png"))[0] == name
