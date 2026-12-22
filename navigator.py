"""Changes room through the game's navigator, finding the list items by picture (nav/ folder, see templates.py).

Test: python navigator.py GARDEN
"""
import os
import sys
import time

import cv2

from templates import available, find, find_target
from util import CAPTURES_DIR, log

NAV_ICON = (720, 513)        # navigator button on the bottom bar
HOTEL_NAV_ICON = (523, 505)  # the same button on the hotel view (outside any room)
NAV_CLOSE = (924, 32)        # the X of the navigator window
SCROLL_CLICKS = 3            # clicks on the arrow per try (each one scrolls a little)
MAX_SCROLLS = 15

# room -> pictures to click, in order (templates.OFFSETS says when the click is beside the picture)
ROUTES = {
    "INFOBUS_PARK": ["tab_public", "infobus_park"],
    "GARDEN": ["tab_public", "floating_garden"],
    "SNOUTHILL_PIER": ["tab_public", "outside_hotel", "snouthill_pier"],
    "MY_ROOM": ["tab_guest", "my_rooms", "fishing_room"],  # your own room, with the fishing holes
}
OPENS_CATEGORY = {"outside_hotel"}
# room name on the site (fish_data.json) -> room in the bot
SITE_ROOMS = {"Infobus Park": "INFOBUS_PARK", "Port Hana": "GARDEN", "Snouthill Pier": "SNOUTHILL_PIER",
              # fishing holes (furniture) in your own room
              "Glukko Hole": "MY_ROOM", "Deepgrove Hole": "MY_ROOM", "Guest Room": "MY_ROOM"}


def can_navigate(room):
    """Are all the pictures needed to get there available for this hotel?"""
    return room in ROUTES and available("go", "tab_public", "tab_guest", *ROUTES[room])


def reachable_site_rooms():
    return {site: room for site, room in SITE_ROOMS.items() if can_navigate(room)}


def nav_open(frame):
    # the tabs are always there while the navigator is open ("Go" and "Public Rooms" depend on the page inside it)
    return bool(find(frame, "tab_public") or find(frame, "tab_guest"))


def _wait_for(game, name, tries, every=1.0):
    for i in range(tries):
        pos = find(game.screenshot(), name)
        if pos:
            return pos
        if i < tries - 1:
            time.sleep(every)
    return None


def _seek(game, name, back=True):
    """Find the item in the list: goes back to "Public Rooms" if inside a subcategory, and scrolls down."""
    frame = game.screenshot()
    pos = find(frame, name)
    if pos:
        return pos
    arrow_back = back and find_target(frame, "public_rooms")
    if arrow_back:
        game.click(*arrow_back)  # only the arrow goes back; clicking the text does nothing
        time.sleep(2)
        pos = find(game.screenshot(), name)
        if pos:
            return pos
    for _ in range(MAX_SCROLLS):
        arrow = find(game.screenshot(), "scroll_down")
        if not arrow:
            return None
        for _ in range(SCROLL_CLICKS):
            game.click(*arrow)
        time.sleep(0.3)
        pos = find(game.screenshot(), name)
        if pos:
            return pos
    return None


def _open_nav(game):
    for icon in (NAV_ICON, HOTEL_NAV_ICON):
        if nav_open(game.screenshot()):
            return True
        game.click(*icon)
        for _ in range(16):  # a slow game (1 FPS) takes about 5 s to open the navigator
            time.sleep(0.5)
            if nav_open(game.screenshot()):
                return True
    return False


def _walk_route(game, steps):
    """Click each step. False if one of them was not found."""
    opened = False
    for name in steps:
        # right after opening a category do not go back to Public Rooms: that would close it while it is still opening
        pos = _seek(game, name, back=not opened)
        for _ in range(4):  # with lag the list takes several seconds to open after the previous click
            if pos:
                break
            time.sleep(3)
            pos = _seek(game, name, back=False)
        if pos is None:
            log(f"Navigator: could not find '{name}'")
            return False
        # the list keeps moving after the arrow clicks, and thumbnails that load late push the rows down:
        # wait until the position settles (clicking the old place opened the category below)
        for _ in range(6):
            time.sleep(1.5)
            new = find(game.screenshot(), name)
            if new == pos:
                break
            pos = new or pos
        game.click(*(find_target(game.screenshot(), name) or pos))
        opened = name in OPENS_CATEGORY
        time.sleep(1.2)
    return True


def navigate(game, room, detect_room, timeout=20):
    """Go to the room. True once room recognition confirms we are there."""
    if not can_navigate(room):
        log(f"The navigator has no way to {room} (see: python templates.py)")
        return False
    if not _open_nav(game):
        log("Navigator: it did not open")
        return False

    steps = ROUTES[room]
    if find(game.screenshot(), steps[-1]):  # the navigator remembers the open subcategory: go straight to the room
        steps = steps[-1:]
    # with lag the list moves and sometimes the wrong category opens: start over from the beginning once
    if not _walk_route(game, steps) and not _walk_route(game, ROUTES[room]):
        return False

    go = _wait_for(game, "go", 11)  # with lag "Go" takes a while to appear after clicking the room
    if go is None:
        log("Navigator: could not find the Go button")
        os.makedirs(CAPTURES_DIR, exist_ok=True)
        cv2.imwrite(os.path.join(CAPTURES_DIR, f"nav_no_go_{time.strftime('%Y%m%d_%H%M%S')}.png"), game.screenshot())
        return False
    game.click(*go)

    end = time.time() + timeout
    while time.time() < end:
        time.sleep(1)
        if detect_room(game.screenshot())[0] == room:
            log(f"Entered {room}")
            return True
    log(f"Navigator: {room} did not load in {timeout} s")
    return False


if __name__ == "__main__":
    from rooms import detect_room
    from window_utils import GameWindow

    if len(sys.argv) != 2 or sys.argv[1] not in ROUTES:
        sys.exit(f"Usage: python navigator.py <{'|'.join(ROUTES)}>")
    sys.exit(0 if navigate(GameWindow(), sys.argv[1], detect_room) else 1)
