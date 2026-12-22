"""The "Hook Havoc - Hold the Line" minigame: keep the needle in the middle with Q/E until the green bar is full.

Everything is measured relative to the green/red bar, so it works at any zoom.
Test on a screenshot: python minigame.py shot.png
"""
import sys
import time
from collections import deque

import cv2
import numpy as np

KEY_LEFT = "q"   # key that pushes the needle left (swap the two if yours are inverted)
KEY_RIGHT = "e"
DEAD_ZONE = 6     # degrees the needle may lean before a key is pressed
LOOKAHEAD = 0.4   # s ahead: the needle has inertia and used to overshoot the centre with the key still down
VEL_WINDOW = 0.3  # s of history used to measure its speed
MAX_GAP = 1       # s without a reading = another minigame, or detection was lost: the old speed means nothing


def _bar(hsv):
    """Progress bar: a wide strip, green on the left and dark red on the right."""
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    green = (h >= 45) & (h <= 75) & (s > 150) & (v > 100)
    red = ((h <= 8) | (h >= 170)) & (s > 150) & (v > 50) & (v < 190)
    _, _, stats, _ = cv2.connectedComponentsWithStats((green | red).astype(np.uint8))
    best = None
    for x, y, w, bh, area in stats[1:]:
        if w >= 40 and w > 5 * bh and area > 0.6 * w * bh and (best is None or w > best[2]):
            # green must start at the left end of the bar (or the bar is all red)
            row = y + bh // 2
            if green[row, x:x + 3].any() or not green[row, x:x + w].any():
                best = (x, y, w, bh)
    if best is None:
        return None, 0.0
    x, y, w, bh = best
    return best, float(green[y + bh // 2, x:x + w].mean())


def find_minigame(frame):
    """None, or {"progress": 0..1, "offset": needle angle in degrees, "dial": (x, y, w, h)}."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    bar, progress = _bar(hsv)
    if bar is None:
        return None
    bx, by, bw, bh = map(int, bar)

    # the dial is just below the bar (measured on video: from 0.25 to 1.05 bar widths)
    y0, y1 = by + bh + int(0.25 * bw), by + bh + int(1.05 * bw)
    x0, x1 = bx, bx + bw
    roi = hsv[y0:y1, x0:x1]
    if roi.size == 0:
        return None

    blue = (roi[..., 0] >= 95) & (roi[..., 0] <= 115) & (roi[..., 1] > 100) & (roi[..., 2] > 120)
    ys, xs = np.nonzero(blue)
    if len(xs) < max(1, 0.02 * roi.shape[0] * roi.shape[1]):
        return None
    dx0, dx1, dy0, dy1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    dial_w = dx1 - dx0 + 1

    # needle: nearly white pixels inside the blue part (this leaves out the grey rim of the dial)
    inner = roi[dy0:dy1, dx0 + dial_w // 8:dx1 - dial_w // 8]
    if inner.size == 0:  # a blue patch one line high (false positive)
        return None
    white = ((inner[..., 1] < 60) & (inner[..., 2] > 225)).astype(np.uint8)
    # only the biggest white patch: bits of the light grey rim pass the filter too
    n, labels, stats, _ = cv2.connectedComponentsWithStats(white)
    if n < 2:
        return None
    wy, wx = np.nonzero(labels == 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if len(wx) < 3:
        return None
    # lean = tip (top 30%) minus base (bottom 30%, next to the pivot)
    span = wy.max() - wy.min()
    if span < 3:
        return None
    tip = wy <= wy.min() + 0.3 * span
    base = wy >= wy.max() - 0.3 * span
    angle = np.degrees(np.arctan2(wx[tip].mean() - wx[base].mean(), wy[base].mean() - wy[tip].mean()))

    return {
        "progress": progress,
        "offset": float(angle),  # degrees: 0 = upright, + = right, - = left
        "dial": (x0 + dx0, y0 + dy0, dial_w, dy1 - dy0 + 1),
    }


_history = deque()     # (t, angle)


def key_for(state, now=None):
    """Key that brings the needle back to the middle (or None), going by where it is about to be."""
    now = time.time() if now is None else now
    if _history and now - _history[-1][0] > MAX_GAP:
        _history.clear()
    _history.append((now, state["offset"]))
    while now - _history[0][0] > 1:
        _history.popleft()
    old = [h for h in _history if now - h[0] >= VEL_WINDOW]
    t0, o0 = old[-1] if old else _history[0]
    vel = (state["offset"] - o0) / (now - t0) if now > t0 else 0.0
    predicted = state["offset"] + vel * LOOKAHEAD
    if predicted > DEAD_ZONE:
        return KEY_LEFT
    if predicted < -DEAD_ZONE:
        return KEY_RIGHT
    return None


if __name__ == "__main__":
    for file in sys.argv[1:]:
        _history.clear()
        st = find_minigame(cv2.imread(file))
        print(file, "no minigame" if st is None else
              f"progress={st['progress']:.0%} angle={st['offset']:+.0f} key={key_for(st)}")
