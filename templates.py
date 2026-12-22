"""Pictures of the game's interface that the bot looks for on the screen.

nav/common/  icons and texts that are the same in every hotel
nav/pt/      texts of the Brazilian hotel (com.br)
nav/en/, nav/es/   texts of the other hotels: each has to be cut out of your own game once

    python templates.py                 # which pictures are missing for your hotel, and what each one is for
    python templates.py capture close   # open that window in the game, run this and drag a box around the text
"""
import json
import os
import sys

import cv2
import numpy as np

from config import CONFIG, LANGUAGE
from util import log, path, write_atomic

# name -> (what to select in the game, what stops working without it)
LANGUAGE_TEMPLATES = {
    "tab_public": ("navigator: name of the Public Rooms tab", "changing rooms"),
    "tab_guest": ("navigator: name of the Guest Rooms tab", "changing rooms"),
    "go": ("navigator: the Go button under the room preview", "changing rooms"),
    "floating_garden": ("navigator: Floating Garden in the list", "going to the Floating Garden"),
    "outside_hotel": ("navigator: the Outside the Hotel category", "going to Snouthill Pier"),
    "my_rooms": ("navigator: My Rooms on the guest rooms tab", "going to your own room"),
    "fishing_room": ("navigator: the name of your own room with fishing holes", "going to your own room"),
    "close": ("the Close button of the hand (inventory)", "closing the hand"),
    "purse": ("title of the purse window", "closing the purse"),
    "games": ("title of the free game window", "closing the free game window"),
    "notice": ("title of the hotel notice window", "closing notices"),
    "notice_board": ("title of the notice board window", "closing the notice board"),
    "disconnected": ("title of the disconnected message", "reconnecting"),
    "connection_lost": ("title of the connection lost message", "reconnecting"),
    "reconnect": ("the button that enters again after losing the connection", "reconnecting"),
    "steam_login": ("the Steam logo with the login link under it", "reconnecting"),
    "open_shop": ("the button in Bob's window that opens the shop", "Derby registration"),
    "register": ("the register button in the Derby shop", "Derby registration"),
    "waves": ("the word Waves on the Kraken banner", "the Kraken event"),
    "weak_spot": ("the red weak spot text over the Kraken's eye", "the Kraken event"),
    "all_together": ("title of the window where everybody pulls the Kraken", "the Kraken event"),
    "kraken_join": ("the button that joins the Kraken event", "the Kraken event"),
    "snow_pile": ("info panel: name of the snow pile", "the snow event"),
    "snowman": ("info panel: name of the snowman", "the snow event"),
}

# where to click, in px from the centre of the picture (the X that closes the window, the arrow beside the text...)
OFFSETS = {
    "discovered": (87, 2), "games": (271, 4), "derby_store": (155, 2), "purse": (112, 2), "notice_board": (261, 1),
    "steam_login": (0, 12), "outside_hotel": (220, 0), "public_rooms": (-26, 0), "weak_spot": (4, 43),
    "all_together": (-47, 130),
}

# compared by their dark letters only: the background of a list item changes (grey, green, selected)
LIST_TEXT = {"infobus_park", "floating_garden", "outside_hotel", "snouthill_pier", "public_rooms", "close",
             "tab_guest", "tab_public", "my_rooms", "fishing_room", "discovered"}
LIST_BOTTOM = 370       # y where the navigator list ends; the preview below repeats the name of the selected room
GREY_MARGIN = 0.2       # a picture scoring this far below the threshold in greyscale cannot match in colour

_images = {}
_offsets = None
_last = {}  # conversions of the last frame: one frame is searched for many pictures


def _file(name):
    for folder in (LANGUAGE, "common"):
        f = path("nav", folder, f"{name}.png")
        if os.path.exists(f):
            return f
    return None


def image(name):
    """The picture, or None if it has not been captured for this language."""
    if name not in _images:
        f = _file(name)
        _images[name] = cv2.imread(f) if f else None
    return _images[name]


def available(*names):
    return all(image(n) is not None for n in names)


def offset(name):
    global _offsets
    if _offsets is None:
        _offsets = dict(OFFSETS)
        f = path("nav", LANGUAGE, "offsets.json")
        if os.path.exists(f):
            with open(f, encoding="utf-8") as fh:
                _offsets.update({k: (int(v[0]), int(v[1])) for k, v in json.load(fh).items()})
    return _offsets.get(name, (0, 0))


def dark(img):
    return (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) < 110).astype(np.uint8) * 255


def _converted(frame, kind, fn):
    if _last.get("frame") is not frame:
        _last.clear()
        _last["frame"] = frame
    if kind not in _last:
        _last[kind] = fn(frame)
    return _last[kind]


def _peak(img, tpl, method):
    if img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
        return 0.0, (0, 0)
    _, score, _, loc = cv2.minMaxLoc(cv2.matchTemplate(img, tpl, method))
    return score, loc


def find(frame, name, threshold=0.85):
    """Centre of the picture on the screen, or None."""
    t = image(name)
    if t is None:
        return None
    if name in LIST_TEXT:
        img = _converted(frame, "dark", lambda f: dark(f[:LIST_BOTTOM]))
        score, (x, y) = _peak(img, dark(t), cv2.TM_CCORR_NORMED)
    else:
        # most searches find nothing: greyscale rules those out in a third of the time
        grey = _converted(frame, "grey", lambda f: cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
        score, _ = _peak(grey, cv2.cvtColor(t, cv2.COLOR_BGR2GRAY), cv2.TM_CCOEFF_NORMED)
        if score < threshold - GREY_MARGIN:
            return None
        score, (x, y) = _peak(frame, t, cv2.TM_CCOEFF_NORMED)
    return (x + t.shape[1] // 2, y + t.shape[0] // 2) if score >= threshold else None


def find_target(frame, name, threshold=0.85):
    """Where to click for this picture (its centre plus its offset), or None."""
    pos = find(frame, name, threshold)
    if not pos:
        return None
    dx, dy = offset(name)
    return pos[0] + dx, pos[1] + dy


def missing():
    return [n for n in LANGUAGE_TEMPLATES if image(n) is None]


def warn_missing():
    names = missing()
    if names:
        broken = sorted({LANGUAGE_TEMPLATES[n][1] for n in names})
        log(f"{len(names)} interface pictures are missing for the '{CONFIG['hotel']}' hotel, so these are off: "
            f"{', '.join(broken)}. Fishing itself works. See: python templates.py")


def _capture(name):
    from window_utils import GameWindow
    frame = GameWindow().screenshot()
    title = f"{name}: drag a tight box around it, then ENTER (C cancels)"
    x, y, w, h = map(int, cv2.selectROI(title, frame, showCrosshair=False))
    cv2.destroyAllWindows()
    if not w or not h:
        sys.exit("Nothing saved.")
    clicked = []
    if name in OFFSETS:
        title = f"{name}: click where the bot should click (close button, arrow, eye...); ESC = usual place"
        cv2.imshow(title, frame)
        cv2.setMouseCallback(title, lambda ev, mx, my, *_: ev == cv2.EVENT_LBUTTONDOWN and clicked.append((mx, my)))
        while not clicked and cv2.waitKey(50) != 27:
            pass
        cv2.destroyAllWindows()
    folder = path("nav", LANGUAGE)
    os.makedirs(folder, exist_ok=True)
    cv2.imwrite(os.path.join(folder, f"{name}.png"), frame[y:y + h, x:x + w])
    if clicked:
        f, saved = os.path.join(folder, "offsets.json"), {}
        if os.path.exists(f):
            with open(f, encoding="utf-8") as fh:
                saved = json.load(fh)
        saved[name] = [clicked[0][0] - (x + w // 2), clicked[0][1] - (y + h // 2)]
        write_atomic(f, json.dumps(saved, indent=2) + "\n")
    print(f"Saved nav/{LANGUAGE}/{name}.png")


if __name__ == "__main__":
    known = sorted(set(LANGUAGE_TEMPLATES) | {f[:-4] for f in os.listdir(path("nav", "common")) if f.endswith(".png")})
    if len(sys.argv) == 3 and sys.argv[1] == "capture" and sys.argv[2] in known:
        _capture(sys.argv[2])
    elif len(sys.argv) == 1:
        names = missing()
        print(f"Hotel {CONFIG['hotel']} (language {LANGUAGE}): "
              + (f"{len(names)} pictures missing" if names else "every picture is there"))
        for n in names:
            what, feature = LANGUAGE_TEMPLATES[n]
            print(f"  {n:<16} {what}  [needed for {feature}]")
    else:
        sys.exit("Usage: python templates.py [capture <name>]\nNames: " + ", ".join(known))
