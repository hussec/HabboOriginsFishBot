"""Fishing holes (furniture) in your own room: find them by kind, choose the kind with missing fish, walk to a free tile
beside one and fish with a double click (the avatar does not walk to the hole by itself).

Test on a screenshot: python holes.py shot.png
"""
import sys
from datetime import datetime, timezone

import cv2
import numpy as np

import templates
from fish_map import SKIP_FILE, active, caught, load_fish

# picture in nav/common/ -> its fish in fish_data.json (by location, or by event for Arctic)
HOLE_TYPES = {
    "hole_arctic": {"event": "arcticdawn"},
    "hole_glukko": {"location": "Glukko Hole"},
    "hole_deepgrove": {"location": "Deepgrove Hole"},
    "hole_sandy": {"location": "Guest Room"},
}
MATCH = 0.75
FLOOR = (100, 151, 151)   # colour of the room's floor (BGR)
# neighbouring tiles on the isometric grid (a tile is 32x16 px)
NEIGHBOURS = [(16, 8), (-16, 8), (16, -8), (-16, -8)]
HOLE_ROTATE = 3600        # s on each kind of hole that has missing fish


def find_holes(frame):
    """[(kind, (x, y) centre)] of every visible hole."""
    out = []
    for kind in HOLE_TYPES:
        t = templates.image(kind)
        r = cv2.matchTemplate(frame, t, cv2.TM_CCOEFF_NORMED)
        pts = []
        ys, xs = np.nonzero(r >= MATCH)
        for y, x in sorted(zip(ys, xs), key=lambda p: -r[p]):
            if all(abs(x - px) > 10 or abs(y - py) > 6 for px, py in pts):
                pts.append((x, y))
        out += [(kind, (int(x) + t.shape[1] // 2, int(y) + t.shape[0] // 2)) for x, y in pts]
    return out


def _fish_of(kind, fish):
    sel = HOLE_TYPES[kind]
    if "event" in sel:
        return [f for f in fish if f.get("event") == sel["event"]]
    return [f for f in fish if f.get("location") == sel["location"] and not f.get("event")]


def best_kinds(present, now=None):
    """Kinds present, ordered by missing fish that are active now (the first is the target), and the count of each."""
    now = now or datetime.now(timezone.utc)
    fish, have = load_fish(), caught() | caught(SKIP_FILE)
    score = {k: sum(1 for f in _fish_of(k, fish) if active(f, now) and f["name"].lower() not in have)
             for k in present}
    # these fish are around all day: one kind at a time, changing every HOLE_ROTATE s, so all of them get a chance
    wanted = [k for k in present if score[k] > 0]
    if wanted:
        first = wanted[int(now.timestamp() // HOLE_ROTATE) % len(wanted)]
        return [first] + sorted((k for k in present if k != first), key=lambda k: -score[k]), score
    return list(present), score


def stand_point(frame, hole, holes):
    """Free floor tile beside the hole for the avatar to stand on."""
    for dx, dy in NEIGHBOURS:
        x, y = hole[0] + dx, hole[1] + dy
        if not (1 <= x < frame.shape[1] - 1 and 1 <= y < frame.shape[0] - 1):
            continue
        if any(abs(x - hx) < 10 and abs(y - hy) < 6 for _, (hx, hy) in holes):
            continue
        patch = frame[y - 1:y + 2, x - 1:x + 2].astype(np.int16)
        if (np.abs(patch - FLOOR).max(axis=2) <= 18).all():
            return x, y
    return None


if __name__ == "__main__":
    for file in sys.argv[1:]:
        img = cv2.imread(file)
        found = find_holes(img)
        kinds = sorted({k for k, _ in found})
        _, missing = best_kinds(kinds) if kinds else ([], {})
        print(file, {k: sum(1 for kk, _ in found if kk == k) for k in kinds}, "missing now:", missing)
        for kind, c in found[:5]:
            print("  ", kind, c, "stand at", stand_point(img, c, found))
