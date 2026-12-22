"""What the bot sees in a frame of the game: bobbers, fish shadows, the avatar and the floor. No clicks here."""
import time
from collections import deque

import cv2
import numpy as np

import templates

LOWER_WATER = np.array([90, 60, 40])    # HSV of the water
UPPER_WATER = np.array([130, 255, 255])
FLOOR_LOW = np.array([8, 120, 80])      # HSV of the pier's wood
FLOOR_HIGH = np.array([20, 200, 200])
SCENE_BOTTOM = 480                      # y of the bottom bar
HISTORY = 6                             # frames of motion added together
FISH_AREA = (50, 120)                   # px: a fish shadow is small; the splash rings of bobbers go over 120
_PAD = 8                                # px around the fishing areas, for the dilations


def dist(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def nearest(points, ref):
    return min(points, key=lambda p: dist(p, ref))


def find_bobbers(frame):
    """Bobbers on the water: black outline, 2 red px with 2 beige px on top (the same sprite in every room)."""
    # exact ranges per channel, done by OpenCV: this runs on every frame
    red = cv2.inRange(frame, (0x28, 0x27, 0xcb), (0x44, 0x43, 0xe7))
    ys, xs = np.nonzero(red[1:, 1:-2])
    if not len(xs):
        return []
    ys, xs = ys + 1, xs + 1
    f = frame.astype(np.int16)

    def beige(y, x):
        return np.abs(f[y, x] - (0xb7, 0xd8, 0xeb)).max(axis=1) <= 14

    def black(y, x):
        return f[y, x].max(axis=1) < 30

    ok = ((red[ys, xs + 1] > 0) & black(ys, xs - 1) & black(ys, xs + 2) & beige(ys - 1, xs) & beige(ys - 1, xs + 1))
    return [(int(x) + 1, int(y)) for x, y in zip(xs[ok], ys[ok])]


def is_fishing_bubble(frame):
    """Position of the "fishing" bubble over our avatar (only ours is shown), or None."""
    t = templates.image("fishing_bubble")
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(frame[:SCENE_BOTTOM], t, cv2.TM_CCOEFF_NORMED))
    return (x + t.shape[1] // 2, y + t.shape[0] // 2) if score >= 0.8 else None


def my_feet(frame):
    """Our avatar's feet, from the "fishing" bubble, or None if it is not fishing."""
    pos = is_fishing_bubble(frame)
    return (pos[0], pos[1] + 50) if pos else None


def floor_near(frame, pos, r=90):
    """The floor (not water, away from thin edges) closest to pos, or None."""
    x, y = pos
    x0, y0 = max(0, x - r), max(0, y - r)
    region = frame[y0:min(y + r, SCENE_BOTTOM), x0:x + r]
    if not region.size:
        return None
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    # wood of the pier or dirt (both colours of the planks have the same hue); closes the gaps between planks
    land = cv2.morphologyEx(cv2.inRange(hsv, FLOOR_LOW, FLOOR_HIGH), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    # away from the edge: a click on the end of a plank is outside the walkable floor and the avatar does not move
    inner = cv2.erode(land, np.ones((17, 17), np.uint8))
    land = inner if inner.any() else cv2.erode(land, np.ones((7, 7), np.uint8))
    ys, xs = np.nonzero(land)
    if not len(xs):
        return None
    i = np.argmin((xs + x0 - x) ** 2 + (ys + y0 - y) ** 2)
    return int(xs[i] + x0), int(ys[i] + y0)


class FishDetector:
    """Finds fish by the motion of shadows darker than the water, inside the room's fishing areas."""

    def __init__(self, interval):
        # The thresholds were tuned with ~0.3 s between frames. Comparing frames faster than that sees almost no motion.
        self.interval = interval
        self.mask = None
        self.reset()

    def set_areas(self, areas, shape):
        h, w = shape[:2]
        self.mask = np.zeros((h, w), np.uint8)
        for x, y, aw, ah in areas:
            self.mask[y:y + ah, x:x + aw] = 255
        ys, xs = np.nonzero(self.mask)
        if len(xs):  # only this box is processed
            self.box = (max(0, int(xs.min()) - _PAD), max(0, int(ys.min()) - _PAD),
                        min(w, int(xs.max()) + 1 + _PAD), min(h, int(ys.max()) + 1 + _PAD))
        else:
            self.box = (0, 0, w, h)
        self.reset()

    def reset(self):
        self.prev = self.prev_flakes = None
        self.history = deque(maxlen=HISTORY)
        self.last = 0

    def detect(self, frame, now=None):
        """[(x, y)] of the fish; empty while there is not enough history or it is too soon to compare again."""
        now = time.time() if now is None else now
        if now - self.last < self.interval:
            return []
        self.last = now
        x0, y0, x1, y1 = self.box
        frame, mask = frame[y0:y1, x0:x1], self.mask[y0:y1, x0:x1]
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        water_mask = cv2.bitwise_and(cv2.inRange(hsv, LOWER_WATER, UPPER_WATER), mask)
        water = water_mask > 0
        if not water.any():
            return []
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # fish = a shadow darker than the water; other players' bobbers and splashes are lighter.
        # Dark water (GARDEN): the shadow loses brightness (V). Nearly white water (INFOBUS): the shadow has the same V
        # but is more saturated, so it only shows in greyscale
        v = hsv[..., 2]
        darker = (v < np.median(v[water]) - 15) | (grey < np.median(grey[water]) - 15)
        # a falling snowflake (white, no colour) stirs the dark water at the edge like a fish: ignore where it goes by
        flakes = cv2.dilate(((hsv[..., 1] < 70) & (hsv[..., 2] > 190)).astype(np.uint8), np.ones((9, 9), np.uint8))

        prev, prev_flakes = self.prev, self.prev_flakes
        self.prev, self.prev_flakes = grey, flakes
        if prev is None:
            return []
        motion = cv2.threshold(cv2.absdiff(grey, prev), 8, 255, cv2.THRESH_BINARY)[1]
        motion[~(water & darker) | (flakes > 0) | (prev_flakes > 0)] = 0
        self.history.append(cv2.dilate(motion, np.ones((3, 3), np.uint8)))
        if len(self.history) < HISTORY:
            return []

        total = np.bitwise_or.reduce(self.history)
        contours, _ = cv2.findContours(total, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        fish = []
        for c in contours:
            if FISH_AREA[0] < cv2.contourArea(c) < FISH_AREA[1]:
                x, y, w, h = cv2.boundingRect(c)
                fish.append((x + w // 2 + x0, y + h // 2 + y0))
        return fish


class BobberMemory:
    """Positions of bobbers already seen, i.e. other players' (they flicker in the detector)."""

    def __init__(self, keep):
        self.keep = keep
        self._seen = {}

    def add(self, bobbers):
        now = time.time()
        for b in bobbers:
            self._seen[b] = now
        self._seen = {b: t for b, t in self._seen.items() if now - t <= self.keep}

    def has(self, b):
        return any(dist(b, p) <= 10 for p in self._seen)
