"""The Kraken event.

Phase 1, the hunt: click the red eye, which is always just below the "weak spot" text.
Phase 2, pulling: the "all together" window shows an arrow, > to hold and < to release.
Test on a screenshot: python kraken.py shot.png
"""
import sys

import cv2
import numpy as np

import templates

_red_weak_spot = None


def _best(img, tpl, method=cv2.TM_CCOEFF_NORMED):
    if img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
        return 0.0, (0, 0)
    _, score, _, loc = cv2.minMaxLoc(cv2.matchTemplate(img, tpl, method))
    return score, loc


def _red_text(img):
    # the text is dark red: compare that colour only, because the background (water, pier, Kraken) changes
    return (np.abs(img.astype(np.int16) - (0x30, 0x3e, 0xa2)).max(axis=2) <= 28).astype(np.uint8) * 255


def event_active(frame):
    """Is the event banner (the waves bar) on the screen?"""
    t = templates.image("waves")
    return t is not None and _best(frame[:200], t)[0] >= 0.85


def weak_spot(frame):
    """Where to click on the Kraken's eye, or None."""
    global _red_weak_spot
    t = templates.image("weak_spot")
    if t is None:
        return None
    if _red_weak_spot is None:
        _red_weak_spot = _red_text(t)
    score, (x, y) = _best(_red_text(frame), _red_weak_spot, cv2.TM_CCORR_NORMED)
    if score < 0.8:
        return None
    dx, dy = templates.offset("weak_spot")
    return x + t.shape[1] // 2 + dx, y + t.shape[0] // 2 + dy


def pull_action(frame):
    """('hold' | 'release', arrow position) in the pulling window, or None if it is not open."""
    arrow = templates.find_target(frame, "all_together")
    if not arrow:
        return None
    ax, ay = arrow
    region = frame[max(0, ay - 30):ay + 30, max(0, ax - 30):ax + 30]
    hold, _ = _best(region, templates.image("arrow_hold"))
    release, _ = _best(region, templates.image("arrow_release"))
    if max(hold, release) < 0.7:
        return None
    return ("hold" if hold > release else "release"), (ax, ay)


if __name__ == "__main__":
    for file in sys.argv[1:]:
        f = cv2.imread(file)
        print(file, "event" if event_active(f) else "-", "eye:", weak_spot(f), "pull:", pull_action(f))
