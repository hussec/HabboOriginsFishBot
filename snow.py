"""The snow event: take a ball from the snow pile and throw it at the snowman.

Only you can see the pile and the snowman, and the snowman changes its look on every hit, so the bot does not recognise
the drawing: it looks for snow-coloured patches and clicks them. The panel in the bottom right corner says what they are.
The snowman strikes back: before its ball lands a red square appears on the floor, and the bot steps off it.
"""
import time

import cv2
import numpy as np

from templates import available, find
from util import log

SCENE_BOTTOM = 480          # above the toolbar
WALK_TIME = 3               # s to walk beside the pile or snowman
PANEL_WAIT = 0.4            # s for the panel to change after the click
TILE = (32, 16)             # one floor tile on the isometric diagonal
SKIP_FOR = 300              # s without trying again the patches that are something else (boat, decoration)


def event_active(frame):
    return available("snow_pile", "snowman") and find(frame, "snow_icon", 0.8) is not None


def _blobs(mask, min_area):
    n, _, st, c = cv2.connectedComponentsWithStats(mask)
    return [(st[i], c[i]) for i in range(1, n) if st[i][4] >= min_area]


def candidates(frame):
    """Snow-coloured patches (pile, snowman and anything else bluish white), biggest first."""
    hsv = cv2.cvtColor(frame[:SCENE_BOTTOM], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (85, 8, 190), (125, 80, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))  # the snowman is dotted
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))   # drops the snowflakes
    mask[370:, 780:] = 0  # info panel (bottom right corner)
    mask[:65, :200] = 0   # event icons (clicking one leaves for the event's room)
    card = find(frame, "snow_icon", 0.8)
    if card and card[0] > 600:  # "Blizzard Flurry!" card on the right (it has a "Go" button)
        mask[:card[1] + 120, card[0] - 40:] = 0
    found = [(int(c[0]), int(c[1]), int(st[1] + st[3]), int(st[4])) for st, c in _blobs(mask, 80)]
    return sorted(found, key=lambda b: -b[3])


def danger_tile(frame):
    """Centre of the red square where the snowman's ball will land, or None."""
    hsv = cv2.cvtColor(frame[:SCENE_BOTTOM], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (0, 150, 180), (10, 255, 255)) | cv2.inRange(hsv, (170, 150, 180), (180, 255, 255))
    for st, c in _blobs(mask, 120):
        # a diamond tile (~45% of its box); the red building cut by the top of the screen has the same size
        if 25 <= st[2] <= 40 and 10 <= st[3] <= 22 and st[1] > 0 and st[4] >= 0.4 * st[2] * st[3]:
            return int(c[0]), int(c[1])
    return None


def _is_water(frame, x, y):
    h, s, v = cv2.cvtColor(frame[y:y + 1, x:x + 1], cv2.COLOR_BGR2HSV)[0, 0]
    return 90 <= h <= 130 and s >= 60


def _floor_near(frame, x, y, avoid=None):
    """A tile next to (x, y) that is neither water nor the red square."""
    height, width = frame.shape[:2]
    for dx, dy in ((TILE[0] // 2, TILE[1] // 2), (-TILE[0] // 2, TILE[1] // 2),
                   (TILE[0] // 2, -TILE[1] // 2), (-TILE[0] // 2, -TILE[1] // 2),
                   (TILE[0], TILE[1]), (-TILE[0], TILE[1]), (TILE[0], -TILE[1]), (-TILE[0], -TILE[1])):
        px, py = x + dx, y + dy
        if not (0 <= px < width and 0 <= py < min(height, SCENE_BOTTOM)) or _is_water(frame, px, py):
            continue
        if avoid and abs(px - avoid[0]) < 20 and abs(py - avoid[1]) < 12:
            continue
        return px, py
    return None


class SnowEvent:
    def __init__(self, game):
        self.game = game
        self.holding = False   # ball in hand
        self.last_ok = None    # last place the panel confirmed (clicking it again does not change the panel)
        self.not_target = {}   # (x//20, y//20, wanted) -> when the panel said it was something else

    def _dodge(self, frame, tile):
        dest = _floor_near(frame, *tile, avoid=tile)
        if not dest:
            self.holding = False  # nowhere to go: we get hit and lose the ball
            return
        dest = _floor_near(frame, *dest, avoid=tile) or dest  # two tiles away
        log("Snow: dodging the ball at", tile)
        self.game.click(*dest)
        time.sleep(1)

    def _is(self, key, want, x, y):
        """Click the patch and check the name on the info panel (it shows the clicked item, not the hovered one)."""
        before = self.game.screenshot()[370:, 780:]
        self.game.click(x, y)
        time.sleep(PANEL_WAIT)
        after = self.game.screenshot()
        # the panel did not change (the click hit the floor or a user): the name on it is from an older click
        stale = key != self.last_ok and cv2.absdiff(before, after[370:, 780:]).max() < 40
        return not stale and find(after, want, 0.8) is not None

    def step(self, frame):
        """One move of the event. Blocks for a few seconds."""
        # with empty hands a hit only stuns: not worth the time to dodge
        tile = danger_tile(frame) if self.holding else None
        if tile:
            return self._dodge(frame, tile)

        want = "snowman" if self.holding else "snow_pile"
        for x, y, bottom, _ in candidates(frame):
            key = (x // 20, y // 20, want)
            if time.time() - self.not_target.get(key, 0) < SKIP_FOR:
                continue
            if not self._is(key, want, x, y):
                self.not_target[key] = time.time()
                continue
            self.last_ok = key
            stand = None if self.holding else _floor_near(frame, x, bottom - TILE[1] // 2)  # you can throw from anywhere
            if stand:
                self.game.click(*stand)
                time.sleep(WALK_TIME)
            self.game.double_click(x, y)
            time.sleep(1.5)
            if self.holding:
                # after being hit the hand was empty and this did nothing. Either way it goes back to the pile,
                # so a lost ball only costs this try
                log("Snow: ball thrown at the snowman at", (x, y))
                self.holding = False
            else:
                # we got the ball if the pile is gone
                self.holding = not any(abs(cx - x) < 10 and abs(cy - y) < 10
                                       for cx, cy, _, _ in candidates(self.game.screenshot()))
                log("Snow:", "took a ball from the pile at" if self.holding else "could not take a ball at", (x, y))
            return None
        self.holding = False  # no snowman in sight: maybe there is no ball in hand; start again from the pile
        return None
