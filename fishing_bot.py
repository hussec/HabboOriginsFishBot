"""The fishing bot. Settings come from config.json; the options below override them.

    python fishing_bot.py                  fish in the current room
    python fishing_bot.py --auto-room      also go to the room with the most missing fish
    python fishing_bot.py --dry-run        only show what it would click
"""
import argparse
import csv
import os
import signal
import sys
import time

import cv2
import numpy as np

import botproc
import fish_map
import kraken
import snow
import templates
from chat_ocr import find_catch_bubbles, learn_known, parse_catch, read as read_bubble
from config import CONFIG
from derby import derby_time, registration_time
from holes import best_kinds, find_holes, stand_point
from minigame import find_minigame, key_for
from navigator import NAV_CLOSE, can_navigate, nav_open, navigate, reachable_site_rooms
from rooms import detect_room, load_areas, load_spots
from templates import find as find_ui, find_target
from util import CAPTURES_DIR, log, path, prune_captures
from vision import (FLOOR_HIGH, FLOOR_LOW, SCENE_BOTTOM, BobberMemory, FishDetector, dist, find_bobbers, floor_near,
                    is_fishing_bubble, my_feet, nearest)
from window_utils import DryRun, GameWindow, GameWindowError, key_pressed

# --- walking and casting ---
RECLICK_EVERY = 4        # s between clicks on the fish while walking to it
FISH_LOST_AFTER = 6      # s without seeing the fish near the target = give up on it
MOVE_TIMEOUT = 40        # s at most trying to get there and cast
FOLLOW_RADIUS = 60       # px a fish may have swum between two detections
BOBBER_RADIUS = 45       # px from the last click where our bobber lands (95% of the time within 40 px)
BOBBER_TRACK_R = 30      # px the bobber moves between readings (it falls in an arc and settles further on)
MIN_CAST_TIME = 0.4      # s at least from the 1st click until our bobber lands (walk + cast)
WALK_FIRST_DIST = 120    # px: further from the fish than this, the avatar walks closer before clicking it
STUCK_AFTER = 10         # s clicking without casting: walk closer again
AVATAR_STEP_R = 25       # px: when following the chosen fish only the avatar's feet are ignored
AVATAR_MASK_R = 80       # px around the avatar where no fish is looked for: its shadow on the edge of the pier,
                         # the line and the fish hanging from the rod all look like a fish's shadow
WALK_TIME = 8            # s for the avatar to reach the waiting spot when entering a room
SEARCH_RESET = 20        # s without finding a fish = start the search again

# --- line in the water ---
BUBBLE_GONE_AFTER = 1.5  # s without the "fishing" bubble = stopped fishing (it blinks between one fish and the next)
BOBBER_GONE_AFTER = 5    # s without our bobber nor the fishing bubble = finished
BOBBER_MEMORY = 60       # s a bobber that was seen still counts as another player's
LOOK_AROUND = 3          # s waiting for a fish seen nearby to move again before walking to a distant one
SPOT_KEEP = 4            # s a fish seen while fishing stays valid

# --- rooms ---
TOOLBAR_HEIGHT = 55      # bottom bar of the client, left out of the search
NAV_LEFT_OPEN = 15       # s with the navigator open while the bot is not using it = forgotten, close it
HOTEL_VIEW_SCORE = 0.3   # room recognition below this = hotel view (outside any room)
ROOM_LOST_AFTER = 30     # s without recognising the room = we are out of it (hotel view after reconnecting)
AUTO_ROOM_EVERY = 600    # s between checks of the best room for the missing fish
NAV_RETRY = 30           # s before trying to change room again; doubles on each failure, up to AUTO_ROOM_EVERY

# --- fishing holes in your own room ---
HOLE_ROOM = "MY_ROOM"    # room with fishing holes (furniture): fished by double click, not by shadow
HOLE_WAIT = 20           # s waiting for a fish after the double click before giving up on the hole
HOLE_BUBBLE_GONE = 4     # s without the little fish over the head = stopped fishing
HOLE_COOLDOWN = 120      # s without going back to an empty or blocked hole

# --- minigame ---
KEY_INTERVAL = 0.08      # s at least between keys
MINIGAME_SHOTS = 0.25    # s between saved screenshots
MINIGAME_RESULT_WAIT = 8  # s after it ends waiting for the catch bubble (= won)

# --- everything else ---
DIALOG_EVERY = 1.0       # s between checks for windows to close (the slowest part of a frame)
KRAKEN_EVERY = 0.5       # s between checks for the Kraken event
RETRY_LOST = 120         # s between tries to reconnect while the hotel is down
RETRY_LOGIN = 60         # s between clicks on Steam's login
DERBY_RETRY = 90         # s between tries while the registration icon is on the screen
DERBY_DONE = 30 * 60     # s without trying again after registering
BUBBLE_GONE = 25         # s without seeing a bubble = it left the screen (it takes ~20 s to go up)
AFTER_CATCH_SHOTS = 6    # s of screenshots after the line leaves the water (save_screenshots)
IDLE_SLEEP = 0.08        # s between frames; FAST_SLEEP during a minigame or the Kraken
FAST_SLEEP = 0.02

XP_LOG = path("xp.csv")                # date,fish,xp of each catch
MINIGAME_LOG = path("minigames.csv")   # one minigame per line
CATCH_STAMP = path("last_catch.stamp")  # touched on each catch: the remote control's watchdog looks at it


def append_csv(file, row, header=None):
    new = not os.path.exists(file)
    with open(file, "a", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        if new and header:
            out.writerow(header)
        out.writerow(row)


def save_shot(name, img):
    """Save a picture in captures/ with the time in its name."""
    os.makedirs(CAPTURES_DIR, exist_ok=True)
    now = time.time()
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
    cv2.imwrite(os.path.join(CAPTURES_DIR, f"{name}_{stamp}_{int(now * 10) % 10}.png"), img)


class Bot:
    def __init__(self, game, auto_room=False, debug=False, settings=CONFIG):
        self.game = game
        self.cfg = settings
        self.auto_room = auto_room
        self.debug = debug
        self.fish_names = [f["name"] for f in fish_map.load_fish()]
        self.fish = FishDetector(settings["motion_interval"])
        self.others = BobberMemory(BOBBER_MEMORY)
        self.snow = snow.SnowEvent(game)
        self._timers = {}

        self.state = "SEARCHING"
        self.search_start = time.time()
        self.target = None          # fish being chased
        self.avatar = None          # where the avatar is: waiting spot, or beside the last bobber
        self.click_pos = None
        self.spotted = []           # (position, time) of fish seen while fishing: where to go when the line comes out
        self.move_time = self.last_click = self.last_seen = 0
        self.my_bobber, self.bobber_seen, self.bubble_seen = None, 0, None

        self.room = None
        self.areas = None
        self.last_room = None       # last room recognised, to go back after a disconnection
        self.room_pending = None
        self.room_unknown_since = None
        self.nav_open_since = None
        self.next_room_check = 0
        self.nav_failures = 0

        self.blocked = False        # a window is in the way: no fishing until it closes
        self.last_close = self.last_retry = 0
        self.next_derby_try = 0
        self.bubbles = {}           # text -> (last time seen, lowest y) of the catch bubbles on the screen
        self.shots_until = 0

        self.minigame = None        # the one being played
        self.minigame_done = None   # finished, waiting for its result
        self.minigame_seen = 0
        self.last_key = 0

        self.in_kraken = False
        self.mouse_held = False     # holding the Kraken's arrow button
        self.last_eye = None        # clicked even when the eye is not red
        self.last_throw = 0
        self.in_snow = False

        self.hole = None
        self.hole_kind = "?"        # "?" = the bot has just started and does not know
        self.hole_fishing = False   # the fishing bubble has shown up on this hole
        self.hole_started = self.hole_until = self.hole_rotate_check = 0
        self.hole_cool = {}

    # ---------------- helpers ----------------

    def every(self, name, seconds):
        """True at most once every `seconds`."""
        now = time.time()
        if now - self._timers.get(name, 0) < seconds:
            return False
        self._timers[name] = now
        return True

    def shot(self, name, frame):
        if self.cfg["save_screenshots"]:
            save_shot(name, frame)

    def search_again(self):
        self.fish.reset()
        self.state = "SEARCHING"
        self.search_start = time.time()

    def release(self):
        """Let go of anything still held down (also called when the bot is stopped)."""
        if self.mouse_held:
            self.mouse_held = False
            self.game.mouse_up()

    # ---------------- rooms ----------------

    def update_room(self, frame):
        """Recognise the room and set its fishing areas; an unknown room uses the whole screen."""
        name, score = detect_room(frame)
        if name == self.room and self.fish.mask is not None and self.fish.mask.shape == frame.shape[:2]:
            return
        h, w = frame.shape[:2]
        areas = load_areas().get(name)
        if areas:
            log(f"Room: {name} (score {score:.2f}), {len(areas)} fishing area(s)")
        else:
            areas = [(0, 0, w, max(1, h - TOOLBAR_HEIGHT))]
            log(f"Room: {name or 'unknown'} (score {score:.2f}), no fishing areas marked: using the whole screen")
        entered = name != self.room
        self.room, self.areas = name, areas
        self.fish.set_areas(areas, frame.shape)
        if not entered:
            return
        self.avatar = self.hole = None  # positions from the previous room mean nothing here
        self.spotted = []
        spot = load_spots().get(name)
        if spot:
            log("Walking to the waiting spot", spot)
            self.game.click(*spot)
            time.sleep(WALK_TIME)
            self.target = self.avatar = tuple(spot)  # the fish closest to here is the first target

    def watch_room(self, frame):
        """Notice room changes made by hand, and disconnections."""
        if self.in_kraken or not self.every("room", 5):
            return
        seen, score = detect_room(frame)
        # after a disconnection the game comes back to the hotel view, which scores ~0.1; inside the room, with something
        # in front, it stays around 0.45
        if seen or score >= HOTEL_VIEW_SCORE:
            self.last_room, self.room_unknown_since = seen or self.last_room, None
        elif self.room_unknown_since is None:
            self.room_unknown_since = time.time()
        elif time.time() - self.room_unknown_since > ROOM_LOST_AFTER and self.room:
            log("Out of the room (disconnected and came back?)")
            self.update_room(frame)
            self.next_room_check = 0
        # the same new room twice in a row, ignoring "don't know"
        if seen and seen != self.room:
            if self.room_pending == seen:
                self.update_room(frame)
                self.search_again()
            self.room_pending = seen
        else:
            self.room_pending = None

    def _wanted_room(self):
        if not self.auto_room:
            return None if self.room else self.last_room
        xp_room = self.cfg["xp_room"]
        if derby_time() and can_navigate(xp_room):
            return xp_room  # Bob, who takes the Derby registrations, is in the public rooms
        return fish_map.best_room(reachable_site_rooms()) or xp_room or (None if self.room else self.last_room)

    def change_room(self):
        """Between one catch and the next, go to the room with the most missing fish (or back to the last one)."""
        if self.state != "SEARCHING" or not (self.auto_room or not self.room):
            return
        now = time.time()
        derby_due = (self.auto_room and self.cfg["derby"] and derby_time() and not self.nav_failures
                     and self.room != self.cfg["xp_room"] and self.every("derby_room", 30))
        if now < self.next_room_check and not derby_due:
            return
        self.next_room_check = now + AUTO_ROOM_EVERY
        room = self._wanted_room()
        if not room or room == self.room or not can_navigate(room):
            return
        log(f"{'Best room now' if self.auto_room else 'Going back to'}: {room}")
        if navigate(self.game, room, detect_room):
            self.nav_failures = 0
            self.update_room(self.game.screenshot())
            self.search_again()
        else:
            self.next_room_check = time.time() + min(NAV_RETRY * 2 ** self.nav_failures, AUTO_ROOM_EVERY)
            self.nav_failures += 1

    # ---------------- windows in the way ----------------

    def handle_dialogs(self, frame):
        """Close or answer whatever window is open. True if one is (no fishing meanwhile)."""
        return bool(self._close_forgotten_navigator(frame) or self._reconnect(frame) or self._register_derby(frame)
                    or self._close_windows(frame))

    def _close_forgotten_navigator(self, frame):
        # it covers the room, and recognition thinks we left it
        if not nav_open(frame):
            self.nav_open_since = None
        elif self.nav_open_since is None:
            self.nav_open_since = time.time()
        elif time.time() - self.nav_open_since > NAV_LEFT_OPEN:
            log("Closing the navigator that was left open")
            self.game.click(*NAV_CLOSE)
            self.nav_open_since = self.room_unknown_since = None
            return True
        return False

    def _close_windows(self, frame):
        if time.time() - self.last_close < 2:
            return False
        for name, what in (("discovered", "new fish notice"), ("games", "free game window"),
                           ("derby_store", "Derby shop"), ("purse", "purse"),
                           ("close", "hand")):  # the hand opens by itself when a fish arrives and covers part of the lake
            pos = find_target(frame, name)
            if pos:
                log("Closing the", what)
                self.shot(name, frame)
                self.game.click(*pos)
                self.last_close = time.time()
                return True
        return False

    def _reconnect(self, frame):
        now = time.time()
        # the hotel is down (e.g. maintenance): enter again every RETRY_LOST s
        if find_ui(frame, "connection_lost"):
            again = find_ui(frame, "reconnect")
            if again and now - self.last_retry > RETRY_LOST:
                log("Connection lost, trying to enter again")
                self.game.click(*again)
                self.last_retry = now
            return True
        if now - self.last_close < 2:
            return False

        # disconnected: OK on the message, Steam login (linked account, no password) and close the notices
        ok = find_ui(frame, "disconnected") and find_ui(frame, "disconnected_ok")
        if ok:
            log("Disconnected! Reconnecting")
            self.game.click(*ok)
            return self._reconnected()
        server = find_ui(frame, "enter_hotel")
        if server:
            log("Choosing the server: Enter Hotel")  # already selected when the game reopens
            self.game.click(*server)
            time.sleep(10)
            return True
        login = find_target(frame, "steam_login")
        if login:
            if now - self.last_retry >= RETRY_LOGIN:
                log("Logging in through Steam")
                self.game.click(*login)
                self.last_retry = now
                time.sleep(15)
                self._reconnected()
            return True
        board = find_target(frame, "notice_board")
        if board:
            log("Closing the notice board")
            self.game.click(*board)
            return self._reconnected()
        notice = find_ui(frame, "notice") and find_ui(frame, "notice_ok")
        if notice:
            log("Closing a hotel notice (maintenance)")
            self.game.click(*notice)
            self.last_close = time.time()
            return True
        return False

    def _reconnected(self):
        self.last_close = time.time()
        self.search_again()
        return True

    def _register_derby(self, frame):
        """The icon (FISH sign) is on the screen: click the fish over Bob's head and then the button for the shop."""
        if not (self.cfg["derby"] and self.state == "SEARCHING" and time.time() >= self.next_derby_try
                and registration_time() and templates.available("open_shop", "register")
                and find_ui(frame, "derby_icon")):
            return False
        bob = find_ui(frame, "bob_fish")
        if not bob:
            return False
        log("Derby open: registering with Bob")
        self.next_derby_try = time.time() + DERBY_RETRY
        self.game.click(*bob)
        clicked = time.time()
        for _ in range(30):  # with lag the shop takes over 10 s to open
            time.sleep(1)
            f = self.game.screenshot()
            if find_ui(f, "derby_store"):
                if self._register_in_shop(f):
                    self.next_derby_try = time.time() + DERBY_DONE
                break
            if time.time() - clicked > 8:  # do not click again while the shop loads
                # sometimes the 1st click does nothing (the avatar was fishing or walking): click Bob again
                self.game.click(*(find_ui(f, "open_shop") or find_ui(f, "bob_fish") or bob))
                clicked = time.time()
        else:
            log("The Derby shop did not open, trying again later")
        self.search_again()
        return True

    @staticmethod
    def _register_buttons(frame):
        t = templates.image("register")
        ys, xs = np.nonzero(cv2.matchTemplate(frame, t, cv2.TM_CCOEFF_NORMED) >= 0.85)
        return [(int(x) + t.shape[1] // 2, int(y) + t.shape[0] // 2) for x, y in zip(xs, ys)]

    def _register_in_shop(self, frame):
        """Two register buttons: Standard (weight) on top and Frenzy (most fish) below. The bot takes Frenzy.
        True if we are registered."""
        buttons = self._register_buttons(frame)
        for _ in range(5):  # with lag the shop opens empty and the buttons come later: that is not "already registered"
            if buttons:
                break
            time.sleep(1)
            buttons = self._register_buttons(self.game.screenshot())
        if not buttons:
            log("No register button in the Derby shop (already registered)")
            return True
        self.game.click(*max(buttons, key=lambda b: b[1]))
        log("Clicked register for the Frenzy Derby")
        for _ in range(20):  # the "registration was successful" bubble, or the shop without buttons, will do
            time.sleep(1)
            f = self.game.screenshot()
            if find_ui(f, "derby_ok") or (find_ui(f, "derby_store") and not self._register_buttons(f)):
                log("Derby registration confirmed")
                return True
        log("The Derby registration was not confirmed, trying again later")
        return False

    # ---------------- catches ----------------

    def read_catches(self, frame):
        """Catch bubbles: write the fish to caught.txt and xp.csv.

        A bubble stays on the screen for many seconds, going up. It is new if its text was not on the screen, or if an
        equal one shows up lower down (new bubbles come in from below).
        """
        now = time.time()
        found = [(y, band, read_bubble(band)) for (_, y), band in find_catch_bubbles(frame)]
        lowest = {}
        for y, band, text in found:
            if text not in lowest or y > lowest[text][0]:
                lowest[text] = (y, band)
        for text, (y, band) in lowest.items():
            seen_at, seen_y = self.bubbles.get(text, (0, 0))
            self.bubbles[text] = (now, y)
            if now - seen_at > BUBBLE_GONE or y > seen_y + 8:
                self._new_bubble(text, band, now)
        self.bubbles = {t: v for t, v in self.bubbles.items() if now - v[0] <= BUBBLE_GONE}

    def _new_bubble(self, text, band, now):
        catch = parse_catch(text, self.fish_names)
        if not catch:
            return
        name = catch["name"]
        if not name and any(t != text and "?" not in t and t.startswith(text.split("?")[0]) for t in self.bubbles):
            return  # a bubble already read that went up and is now cut by the Derby counter: do not count it again
        with open(CATCH_STAMP, "w"):
            pass
        for game in (self.minigame, self.minigame_done):  # a catch at the end of the minigame = won
            if game and (game is self.minigame or now - game["end"] < MINIGAME_RESULT_WAIT):
                game["catch"] = name or text
                break
        if not name:
            save_shot("bubble", band)
            log("Catch bubble with an unknown letter, saved in captures/ (teach it with chat_ocr.py):", text)
            return
        if "?" in catch["raw"]:
            i = text.index("!") - len(catch["raw"])
            learned = learn_known(band, text[:i] + name + text[i + len(name):])
            log(f"Name worked out from the fish list: {catch['raw']} -> {name} ({learned} letters learned)")
        new = name.lower() not in fish_map.caught()
        log(f"Caught: {'GOLDEN ' if catch['golden'] else ''}{name}" + ("  << NEW FISH!" if new else ""))
        append_csv(XP_LOG, [time.strftime("%Y-%m-%d %H:%M:%S"), name, "" if catch["xp"] is None else catch["xp"]])
        if new:
            with open(fish_map.CAUGHT_FILE, "a", encoding="utf-8") as f:
                f.write(name + "\n")

    # ---------------- Q/E minigame ----------------

    def play_minigame(self, frame):
        """True while the minigame is on the screen: it can appear in any state and takes every key."""
        mg = find_minigame(frame)
        now = time.time()
        if not mg:
            if self.minigame and now - self.minigame_seen >= 1:  # missing it for a frame or two does not end it
                log("Minigame over")
                self.minigame["end"] = now
                self.minigame, self.minigame_done = None, self.minigame
                self.search_again()
            return self.minigame is not None

        self.minigame_seen = now
        if not self.minigame:
            log("Minigame! Balancing the needle")
            self.release()
            if self.minigame_done:  # another one right after: close the previous with what we know
                self.finish_minigame(self.minigame_done)
                self.minigame_done = None
            self.minigame = {"start": now, "q": 0, "e": 0, "max": 0.0, "last": 0.0, "dir": ""}
            if self.cfg["save_screenshots"]:
                self.minigame["dir"] = os.path.join(CAPTURES_DIR, "minigames", time.strftime("%Y%m%d_%H%M%S"))
                os.makedirs(self.minigame["dir"], exist_ok=True)
        m = self.minigame
        m["max"], m["last"] = max(m["max"], mg["progress"]), mg["progress"]
        key = key_for(mg)
        pressed = bool(key) and now - self.last_key > KEY_INTERVAL
        if pressed:
            self.game.press(key)
            self.last_key = now
            m[key] += 1
        if m["dir"]:
            append_csv(os.path.join(m["dir"], "readings.csv"),
                       [f"{now - m['start']:.2f}", f"{mg['offset']:.1f}", f"{mg['progress']:.2f}", key if pressed else ""])
            self.minigame_shot(m, frame)
        if self.debug:
            x, y, w, h = mg["dial"]
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 255), 2)
            cv2.putText(frame, f"angle {mg['offset']:+.0f} key {key or '-'} bar {mg['progress']:.0%}",
                        (x, y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        return True

    def minigame_shot(self, m, frame):
        if self.every("minigame_shot", MINIGAME_SHOTS):
            cv2.imwrite(os.path.join(m["dir"], f"{time.time() - m['start']:06.2f}.jpg"), frame,
                        [cv2.IMWRITE_JPEG_QUALITY, 90])

    def wait_minigame_result(self, frame):
        m = self.minigame_done
        if not m:
            return
        if m["dir"] and time.time() - m["end"] < 3:
            self.minigame_shot(m, frame)
        if m.get("catch") or time.time() - m["end"] > MINIGAME_RESULT_WAIT:
            self.finish_minigame(m)
            self.minigame_done = None

    def finish_minigame(self, m):
        won = bool(m.get("catch")) or m["last"] >= 0.9
        append_csv(MINIGAME_LOG,
                   [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m["start"])), f"{m['end'] - m['start']:.1f}",
                    m["q"], m["e"], f"{m['max']:.2f}", f"{m['last']:.2f}", "won" if won else "lost",
                    m.get("catch") or "", m["dir"]],
                   ["start", "duration_s", "q_keys", "e_keys", "bar_max", "bar_end", "result", "fish", "folder"])
        with open(MINIGAME_LOG, encoding="utf-8", newline="") as f:
            today = [r for r in csv.reader(f) if r and r[0].startswith(time.strftime("%Y-%m-%d"))]
        wins = sum(r[6] == "won" for r in today)
        log(f"Minigame {'WON' if won else 'lost'} ({m.get('catch') or 'no catch bubble'}, bar at {m['last']:.0%}). "
            f"Today: {len(today)} played, {wins} won, {len(today) - wins} lost")

    # ---------------- Kraken event ----------------

    def play_kraken(self, frame):
        """No fishing during the event: hit the eye (phase 1), then hold and release with the arrow (phase 2)."""
        if not self.in_kraken and not self.every("kraken", KRAKEN_EVERY):
            return False
        pull, arrow = kraken.pull_action(frame) or (None, None)
        if pull is None and not kraken.event_active(frame):
            self.release()
            self.last_eye = None
            if self.in_kraken:
                log("The Kraken event is over, back to fishing")
                self.in_kraken = False
                self.shots_until = time.time() + 20  # see what the reward is
                self.search_again()
            return False

        if not self.in_kraken:
            log("Kraken event! Fishing is paused")
            self.in_kraken = True
        if pull == "hold" and not self.mouse_held:
            self.game.mouse_down(*arrow)
            self.mouse_held = True
        elif pull != "hold":
            self.release()
        if pull is not None:
            return True

        if time.time() - self.last_throw > 3:
            join = find_ui(frame, "kraken_join")
            if join:
                log("Joining the Kraken event")
                self.game.click(*join)
                self.last_throw = time.time()
                return True
        # without the "weak spot" text (the eye is not red) click where it was
        self.last_eye = kraken.weak_spot(frame) or self.last_eye
        if self.last_eye and time.time() - self.last_throw > 1:
            log("Harpoon at the Kraken's eye, at", self.last_eye)
            self.game.click(*self.last_eye)
            self.last_throw = time.time()
        return True

    # ---------------- snow event ----------------

    def play_snow(self, frame):
        """Snow gets in the way of fishing: play the event (pile -> ball -> snowman) until its icon goes away."""
        if not self.cfg["snow_event"]:
            return False
        if self.every("snow", 1):
            on = snow.event_active(frame) and not find_ui(frame, "frenzy_icon", 0.8)  # a frenzy is worth more
            if on and not self.in_snow:
                log("Snow event! Throwing balls at the snowman instead of fishing")
            elif self.in_snow and not on:
                log("The snow event is over, back to fishing")
                self.snow.holding = False
                self.search_again()
            self.in_snow = on
        if self.in_snow:
            self.snow.step(frame)
        return self.in_snow

    # ---------------- fishing holes (your own room) ----------------

    def fish_holes(self, frame):
        """Walk to the tile beside a hole, double click it and stay while the fishing bubble is over our head."""
        now = time.time()
        fishing = is_fishing_bubble(frame) is not None
        if self.hole:
            if fishing:
                self.hole_fishing, self.hole_until = True, now + HOLE_BUBBLE_GONE
            if self.hole_fishing and now > self.hole_until:
                log("Stopped fishing in the hole, choosing again")
                self.hole = None
            elif not self.hole_fishing and now - self.hole_started > HOLE_WAIT:
                log("Hole empty or blocked, trying another one")
                self.hole_cool[self._hole_key(self.hole)] = now + HOLE_COOLDOWN
                self.hole = None
            elif now - self.hole_rotate_check > 60:  # time for another kind of hole: leave even if fishing
                self.hole_rotate_check = now
                kinds = sorted({k for k, _ in find_holes(frame)})
                want = best_kinds(kinds)[0][0] if kinds else self.hole_kind
                if want != self.hole_kind:
                    log(f"Time to change to another kind of hole: {want[5:]}")
                    self.hole = self.hole_kind = None
        if self.hole or not self.every("holes", 1):
            return

        holes = find_holes(frame)
        if not holes:
            return
        order, missing = best_kinds(sorted({k for k, _ in holes}))
        if fishing and self.hole_kind in ("?", order[0]):
            # already fishing (the bot was restarted, or the kind did not change): clicking would interrupt it
            self.hole_kind = order[0]
            self.hole, self.hole_started, self.hole_fishing, self.hole_until = (0, 0), now, True, now + HOLE_BUBBLE_GONE
            return
        for kind in order:
            free = [c for k, c in holes if k == kind and self.hole_cool.get(self._hole_key(c), 0) < now]
            if free:
                break
        else:
            return
        hole = nearest(free, self.avatar) if self.avatar else free[0]
        spot = stand_point(frame, hole, holes)
        if spot and (self.avatar is None or dist(spot, self.avatar) > 4):
            self.game.click(*spot)  # the double click does not make the avatar walk
            time.sleep(2 + (dist(spot, self.avatar) / 60 if self.avatar else 3))
            self.avatar = spot
        log(f"Fishing in the {kind[5:]} hole at {hole} ({missing[kind]} missing fish of this kind are active)")
        self.game.double_click(*hole)
        self.hole, self.hole_started, self.hole_fishing, self.hole_kind = hole, time.time(), False, kind

    @staticmethod
    def _hole_key(pos):
        return pos[0] // 8, pos[1] // 8

    # ---------------- fishing by shadow ----------------

    def walk_near(self, frame, pos):
        """Walk to the floor beside the fish before clicking it (from afar the click sometimes does not cast)."""
        floor = floor_near(frame, pos)
        if floor:
            log("Walking closer to the fish, to", floor)
            self.game.click(*floor)
            self.wait_stopped(floor)
            self.avatar = floor

    def wait_stopped(self, floor, max_wait=20):
        """Wait for the avatar to arrive and stop: clicking a fish on the move casts half way, and the next step pulls the
        line out. Only looks at the wooden floor along the way, because the water moves by itself."""
        w, h = self.game.size()
        x0, y0, x1, y1 = 0, 0, w, min(h, SCENE_BOTTOM)  # without knowing where it starts from: the whole scene
        if self.avatar:
            xs, ys = zip(floor, self.avatar)
            x0, x1 = max(0, min(xs) - 120), min(w, max(xs) + 120)
            y0, y1 = max(0, min(ys) - 150), min(h, SCENE_BOTTOM, max(ys) + 60)

        def look():
            f = self.game.grab(x0, y0, x1 - x0, y1 - y0)
            wood = cv2.inRange(cv2.cvtColor(f, cv2.COLOR_BGR2HSV), FLOOR_LOW, FLOOR_HIGH)
            return cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.dilate(wood, np.ones((9, 9), np.uint8)) > 0

        time.sleep(0.6)
        prev, still, end = look(), 0, time.time() + max_wait
        while time.time() < end and still < 5:  # in a slow game the avatar rests for a moment between steps
            time.sleep(0.3)
            cur = look()
            moving = ((cv2.absdiff(cur[0], prev[0]) > 30) & (cur[1] | prev[1])).sum()
            still = still + 1 if moving < 40 else 0
            prev = cur
        time.sleep(0.3)

    def look_for_fish(self, seconds=3):
        """Fish near the target right now. Starts from scratch: comparing with frames from before the walk shows the
        avatar's own movement as fish."""
        self.fish.reset()
        end = time.time() + seconds
        while time.time() < end:
            near = [f for f in self.fish.detect(self.game.screenshot()) if dist(f, self.target) < FOLLOW_RADIUS * 2]
            if near:
                return near
            time.sleep(0.05)
        return []

    def click_fish(self):
        self.game.click(*self.target)
        self.click_pos, self.last_click = self.target, time.time()

    def search(self, frame):
        now = time.time()
        if now - self.search_start > SEARCH_RESET:
            log(f"{SEARCH_RESET} s without finding a fish, starting the search again")
            self.search_again()
            self.update_room(frame)
            return
        others = find_bobbers(frame)
        self.others.add(others)
        # other players' splashes and lines move the water like a fish: ignore whatever is on top of a bobber
        fish = [f for f in self.fish.detect(frame)
                if not (self.avatar and dist(f, self.avatar) <= AVATAR_MASK_R)
                and all(dist(f, b) > BOBBER_TRACK_R for b in others)]
        if not fish:
            return
        target = nearest(fish, self.avatar or self.target or fish[0])  # the closest to the avatar: less walking
        # a fish only shows when it moves: if while fishing we saw one closer than this (even our own bobber's, when the
        # line just slipped), wait for it to move again instead of crossing the room
        if self.avatar and now - self.search_start < LOOK_AROUND and any(
                now - t < SPOT_KEEP and dist(p, self.avatar) < dist(target, self.avatar) - FOLLOW_RADIUS
                for p, t in self.spotted):
            return
        self.target = target
        log("Fish found at", target, "- clicking")
        if not self.avatar or dist(self.avatar, target) > WALK_FIRST_DIST:
            self.walk_near(frame, target)
            # it swam while the avatar walked: click where it is now
            near = self.look_for_fish()
            if near:
                self.target = nearest(near, target)
        self.click_fish()
        self.state = "MOVING"
        self.move_time = self.last_seen = time.time()

    def move(self, frame):
        """Walk to the fish and cast: click it again until OUR bobber shows up (each click just corrects the way)."""
        now = time.time()
        fish = [f for f in self.fish.detect(frame)
                if abs(f[0] - self.target[0]) < FOLLOW_RADIUS and abs(f[1] - self.target[1]) < FOLLOW_RADIUS
                # the avatar's body is above its feet
                and not (self.avatar and dist(f, self.avatar) <= AVATAR_STEP_R and f[1] < self.avatar[1])]
        if fish:
            self.target = nearest(fish, self.target)
            self.last_seen = now

        # ours is a new bobber near the click. The ones already seen (even flickering) are other players', and so is one
        # that shows up right after the 1st click (ours only lands after walking and casting)
        bobbers, mine = find_bobbers(frame), None
        if now - self.move_time > MIN_CAST_TIME:
            new = [b for b in bobbers if dist(b, self.click_pos) < BOBBER_RADIUS and not self.others.has(b)]
            if new:
                mine = nearest(new, self.target)
            elif my_feet(frame):  # the bobber was not found but the fishing bubble is already over the avatar
                mine = self.click_pos
        if not mine:
            # near the click, at the start, it may be ours landing quickly: do not mark it as someone else's
            self.others.add([b for b in bobbers if now - self.move_time > MIN_CAST_TIME
                             or dist(b, self.click_pos) >= BOBBER_RADIUS])

        if mine:
            # stop clicking: a click with the line in the water counts as an auto click and locks the fishing state
            log("Line in the water at", mine, "- waiting for the fish")
            self.my_bobber = self.avatar = mine  # the avatar is on the edge, beside the bobber
            self.bobber_seen, self.bubble_seen = now, None
            self.state = "FISHING"
        elif now - self.last_seen > FISH_LOST_AFTER:
            log("The fish is gone, looking for another one")
            self.search_again()
        elif now - self.move_time > MOVE_TIMEOUT:
            log("Could not cast in time, starting again")
            self.search_again()
        elif now - self.last_click > RECLICK_EVERY:
            log("Clicking the fish again at", self.target)
            if now - self.move_time > STUCK_AFTER:
                self.walk_near(frame, self.target)  # cannot cast from here (people in the way?): walk closer
            self.click_fish()

    def wait_catch(self, frame):
        """Line in the water: no clicks. The fishing bubble rules, the bobber only counts before it shows up."""
        now = time.time()
        feet = my_feet(frame)
        if feet:
            self.avatar, self.bubble_seen = feet, now
        self.spotted = [(p, t) for p, t in self.spotted if now - t < SPOT_KEEP] + \
                       [(f, now) for f in self.fish.detect(frame) if dist(f, self.avatar) > AVATAR_MASK_R]
        if feet:
            self.bobber_seen = now
        elif self.bubble_seen:
            if now - self.bubble_seen > BUBBLE_GONE_AFTER:
                self._line_out(now)
        else:
            mine = [b for b in find_bobbers(frame) if dist(b, self.my_bobber) < BOBBER_TRACK_R]
            if mine:
                self.my_bobber, self.bobber_seen = nearest(mine, self.my_bobber), now
            elif now - self.bobber_seen > BOBBER_GONE_AFTER:
                self._line_out(now)

    def _line_out(self, now):
        log("The line is out of the water")
        self.shots_until = now + AFTER_CATCH_SHOTS
        self.search_again()

    # ---------------- main loop ----------------

    def step(self):
        """One frame. Returns how long to wait before the next."""
        frame = self.game.screenshot()
        if self.fish.mask is None or self.fish.mask.shape != frame.shape[:2]:
            self.update_room(frame)

        self.read_catches(frame)
        wait = IDLE_SLEEP
        # nothing else is worth the time while a minigame is on: the needle needs quick reactions
        if not self.in_kraken and self.play_minigame(frame):
            wait = FAST_SLEEP
        else:
            self.wait_minigame_result(frame)
            if time.time() < self.shots_until and self.every("shot", 0.5):
                self.shot("catch", frame)
            self._act(frame)
            if self.in_kraken:
                wait = FAST_SLEEP
        if self.debug:
            self.show_debug(frame)
        return wait

    def _act(self, frame):
        if self.play_kraken(frame):
            return
        self.watch_room(frame)
        if self.every("dialogs", DIALOG_EVERY):
            self.blocked = self.handle_dialogs(frame)
        if self.blocked:
            return
        self.change_room()
        if self.play_snow(frame):
            return
        if self.room == HOLE_ROOM:
            self.fish_holes(frame)
        elif self.state == "SEARCHING":
            self.search(frame)
        elif self.state == "MOVING":
            self.move(frame)
        else:
            self.wait_catch(frame)

    def toggle_debug(self):
        self.debug = not self.debug
        if not self.debug:
            cv2.destroyAllWindows()
        log("Debug window", "on" if self.debug else "off")

    def show_debug(self, frame):
        for x, y, w, h in self.areas or []:
            cv2.rectangle(frame, (x, y), (x + w, y + h), (255, 200, 0), 1)
        if self.avatar:
            cv2.circle(frame, self.avatar, AVATAR_MASK_R, (0, 0, 255), 1)
        if self.state == "FISHING":
            cv2.circle(frame, self.my_bobber, 8, (0, 0, 255), 2)
        elif self.target:
            cv2.circle(frame, self.target, 10, (0, 255, 0) if self.state == "SEARCHING" else (0, 255, 255), 2)
        cv2.putText(frame, f"STATE: {self.state}", (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.imshow("Fishing Debug", frame)
        if cv2.waitKey(1) == 27:  # ESC closes it
            self.toggle_debug()


def run(bot, reconnect, max_hours):
    """Run until stopped or max_hours have gone by. If the game closes, wait for it to come back."""
    start, was_paused = time.time(), False
    while not max_hours or time.time() - start < max_hours * 3600:
        if key_pressed("F1"):
            bot.toggle_debug()
        if key_pressed("F2"):
            botproc.set_paused(not botproc.paused())
        if key_pressed("F3"):
            log("F3: stopping")
            return
        if botproc.paused() != was_paused:
            was_paused = not was_paused
            log("Paused" if was_paused else "Resumed")
            bot.release()
            bot.search_again()
        if was_paused:
            time.sleep(0.2)
            continue
        if bot.every("prune", 3600):
            prune_captures(bot.cfg["captures_max_mb"], bot.cfg["captures_max_days"])
        try:
            time.sleep(bot.step())
        except GameWindowError as e:
            log(f"Lost the game window ({e}), waiting for it to come back")
            bot.mouse_held = False
            while True:
                if max_hours and time.time() - start >= max_hours * 3600:
                    return
                time.sleep(5)
                try:
                    bot.game = bot.snow.game = reconnect()
                    break
                except GameWindowError:
                    pass
            log("The game is back")
            bot.search_again()
    log(f"Stopping after {max_hours:g} h")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--auto-room", action=argparse.BooleanOptionalAction, default=CONFIG["auto_room"],
                    help="go to the room with the most missing fish")
    ap.add_argument("--debug", action=argparse.BooleanOptionalAction, default=CONFIG["debug"], help="debug window")
    ap.add_argument("--dry-run", action="store_true", help="only log the clicks and keys, without sending them")
    ap.add_argument("--max-hours", type=float, default=CONFIG["max_hours"], help="stop after this long (0 = no limit)")
    args = ap.parse_args()

    if not botproc.hold("fishing_bot"):
        sys.exit("The bot is already running")
    botproc.set_paused(False)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so that `finally` runs when it is stopped

    def connect():
        return DryRun(GameWindow()) if args.dry_run else GameWindow()

    try:
        game = connect()
    except GameWindowError as e:
        sys.exit(str(e))
    bot = Bot(game, args.auto_room, args.debug)
    log("Fishing bot started" + (" (dry run: nothing is clicked)" if args.dry_run else ""))
    templates.warn_missing()
    if sys.platform == "win32":
        log("F1 = debug window, F2 = pause, F3 = stop")
    log(f"Starting in {CONFIG['start_delay']} s: leave the game window in view")
    try:
        time.sleep(CONFIG["start_delay"])
        run(bot, connect, args.max_hours)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            bot.release()
        except Exception:
            pass  # the game is gone, there is nothing to let go of
        log("Fishing bot stopped")


if __name__ == "__main__":
    main()
