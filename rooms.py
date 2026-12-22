"""Room recognition and fishing areas.

Save the reference picture (stand in the room, camera in its default position):
    python rooms.py capture GARDEN
Mark the room's fishing areas with the mouse (as many as you like):
    python rooms.py areas GARDEN
Mark the waiting spot beside the water:
    python rooms.py spot GARDEN
See which room is open now:
    python rooms.py
"""
import json
import os
import re
import sys

import cv2

from util import path, write_atomic

ROOMS_DIR = path("rooms")
AREAS_FILE = path("rooms", "areas.json")
SPOTS_FILE = path("rooms", "spots.json")

# Fishing areas (x, y, width, height) relative to the game window; rooms/areas.json has priority
DEFAULT_AREAS = {
    "GARDEN": [[145, 270, 470, 215]],
    # everything below the chat bubbles, without the "Fishing Spot" box on the right
    "SNOUTHILL_PIER": [[0, 180, 790, 300], [790, 180, 170, 190]],
    # fountain lake (2 parts: the jet in the middle looks like the shadow of a fish),
    # canal under the bridge, lake by the bus (without the "Fishing Spot" box)
    "INFOBUS_PARK": [[285, 280, 62, 70], [395, 295, 55, 55], [145, 360, 160, 65], [780, 200, 180, 170]],
}

# Waiting spot by the water: an avatar that is far away does not walk to the fish when it is clicked
DEFAULT_SPOTS = {
    "GARDEN": [420, 385],
    "SNOUTHILL_PIER": [450, 385],
    "INFOBUS_PARK": [395, 365],
}

MIN_SCORE = 0.5
_SIZE = (240, 120)


def _load(file):
    if os.path.exists(file):
        with open(file, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save(file, name, value):
    write_atomic(file, json.dumps({**_load(file), name: value}, indent=2) + "\n")


def load_areas():
    return {**DEFAULT_AREAS, **_load(AREAS_FILE)}


def load_spots():
    return {**DEFAULT_SPOTS, **_load(SPOTS_FILE)}


def room_names():
    return sorted(set(load_areas()) | {f[:-4] for f in os.listdir(ROOMS_DIR) if f.endswith(".png")})


def _prep(frame):
    # drop the bottom bar (the same in every room) and shrink: avatars and bubbles become small noise
    h = frame.shape[0]
    grey = cv2.cvtColor(frame[: int(h * 0.88)], cv2.COLOR_BGR2GRAY)
    return cv2.resize(grey, _SIZE, interpolation=cv2.INTER_AREA)


_refs = {}


def _load_refs():
    if not _refs and os.path.isdir(ROOMS_DIR):
        for f in sorted(os.listdir(ROOMS_DIR)):
            img = cv2.imread(os.path.join(ROOMS_DIR, f)) if f.endswith(".png") else None
            if img is not None:
                _refs[f[:-4]] = _prep(img)
    return _refs


def detect_room(frame):
    """Takes the whole game window; returns (name, score), with name None if no room is similar enough."""
    cur = _prep(frame)
    best, best_score = None, -1.0
    for name, ref in _load_refs().items():
        score = float(cv2.matchTemplate(cur, ref, cv2.TM_CCOEFF_NORMED)[0][0])
        if score > best_score:
            best, best_score = name, score
    return (best if best_score >= MIN_SCORE else None), best_score


def _mark_spot(name, frame):
    clicked = []
    title = f"{name}: click the waiting spot beside the water (ESC cancels)"
    cv2.imshow(title, frame)
    cv2.setMouseCallback(title, lambda ev, x, y, *_: ev == cv2.EVENT_LBUTTONDOWN and clicked.append([x, y]))
    while not clicked and cv2.waitKey(50) != 27:
        pass
    cv2.destroyAllWindows()
    if not clicked:
        sys.exit("Nothing saved.")
    _save(SPOTS_FILE, name, clicked[0])
    print(f"Waiting spot of {name}: {clicked[0]}")


def _mark_areas(name, frame):
    title = f"{name}: drag each area and press ENTER; ESC finishes"
    rects = [list(map(int, r)) for r in cv2.selectROIs(title, frame, showCrosshair=False)]
    cv2.destroyAllWindows()
    if not rects:
        sys.exit("No area marked, nothing saved.")
    _save(AREAS_FILE, name, rects)
    print(f"{len(rects)} area(s) saved for {name}: {rects}")
    if not os.path.exists(os.path.join(ROOMS_DIR, f"{name}.png")):
        _capture(name, frame)


def _capture(name, frame):
    cv2.imwrite(os.path.join(ROOMS_DIR, f"{name}.png"), frame)
    print(f"Reference saved: rooms/{name}.png")


if __name__ == "__main__":
    from window_utils import GameWindow, GameWindowError

    actions = {"capture": _capture, "areas": _mark_areas, "spot": _mark_spot}
    cmd = sys.argv[1] if len(sys.argv) > 1 else None
    if cmd and (cmd not in actions or len(sys.argv) != 3):
        sys.exit(__doc__)
    room = sys.argv[2].strip().upper().replace(" ", "_") if cmd else ""
    if cmd and not re.fullmatch(r"[A-Z0-9_]{1,40}", room):  # it becomes a file name
        sys.exit("Invalid room name: use letters, digits and _ (e.g. INFOBUS_PARK)")
    try:
        shot = GameWindow().screenshot()
    except GameWindowError as e:
        sys.exit(str(e))
    if cmd:
        os.makedirs(ROOMS_DIR, exist_ok=True)
        actions[cmd](room, shot)
    elif not _load_refs():
        sys.exit("There is no reference in rooms/. Use: python rooms.py capture <ROOM>")
    else:
        found, similarity = detect_room(shot)
        print(f"Room: {found or 'unknown'} (score {similarity:.2f})")
