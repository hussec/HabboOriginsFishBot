"""Fish map (data from br.habbofishing.com/fishopedia, hours in UTC).

    python fish_map.py update   # download the data again to fish_data.json
    python fish_map.py          # fish by room
    python fish_map.py now      # missing fish that are active now (the ones you have are in caught.txt)
"""
import html
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import web
from util import path, printable, write_atomic

DATA_FILE = path("fish_data.json")
CAUGHT_FILE = path("caught.txt")
SKIP_FILE = path("skip.txt")  # fish you have given up on: ignored when choosing the best room (one per line)
LEVEL_FILE = path("fishing_level.json")  # fishing level (xp_level.py)
URL = "https://br.habbofishing.com/fishopedia"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _unwrap(x):
    # Livewire wraps lists and objects as [value, {"s": "arr"}]
    if isinstance(x, list) and len(x) == 2 and isinstance(x[1], dict) and "s" in x[1]:
        return _unwrap(x[0])
    if isinstance(x, list):
        return [_unwrap(i) for i in x]
    if isinstance(x, dict):
        return {k: _unwrap(v) for k, v in x.items()}
    return x


def _valid(f):
    """Is this entry safe to use? It comes from a website, and the bot plans its day with it."""
    if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not 0 < len(f["name"]) <= 60:
        return False
    if f["name"] != printable(f["name"]) or not isinstance(f.get("location"), (str, type(None))):
        return False
    hours, days = f.get("active_hours"), f.get("active_days")
    if hours and not (isinstance(hours, dict) and all(isinstance(hours.get(k), int) and 0 <= hours[k] <= 24
                                                      for k in ("from", "to"))):
        return False
    return not days or (isinstance(days, list) and all(d in DAYS for d in days))


def update():
    """The Fishopedia lazy-loads its list through Livewire: repeat the call the browser makes."""
    with tempfile.TemporaryDirectory() as tmp:
        jar = os.path.join(tmp, "jar")
        page = web.fetch(URL, jar)
        try:
            snapshot = html.unescape(re.search(r'wire:snapshot="([^"]+)"', page).group(1))
            arg = re.search(r"__lazyLoad\(&#039;([^&]+)&#039;\)", page).group(1)
            csrf = re.search(r'data-csrf="([^"]+)"', page).group(1)
            resp = web.livewire(URL, {"_token": csrf, "components": [
                {"snapshot": snapshot, "updates": {}, "calls": [{"path": "", "method": "__lazyLoad", "params": [arg]}]}]},
                jar)
            fish = _unwrap(json.loads(resp["components"][0]["snapshot"])["data"]["allFish"])
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            fish = None
    if not isinstance(fish, list) or not fish or not all(map(_valid, fish)):
        sys.exit("The site has changed its format; nothing was saved")
    write_atomic(DATA_FILE, json.dumps(
        {"source": URL, "fetched_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "hours_timezone": "UTC", "fish": fish}, ensure_ascii=False, indent=1))
    print(f"{len(fish)} fish saved to fish_data.json")


def load_fish():
    with open(DATA_FILE, encoding="utf-8") as f:
        return json.load(f)["fish"]


def active(fish, now):
    """Is this fish around now? (hours in UTC; the window may cross midnight, and then belongs to the day it starts)"""
    hours, days = fish.get("active_hours"), fish.get("active_days")
    if not hours or not days or not fish.get("location"):
        return False
    start, end, h = hours["from"], hours["to"], now.hour
    if start < end:
        return start <= h < end and DAYS[now.weekday()] in days
    if h >= start:
        return DAYS[now.weekday()] in days
    return h < end and DAYS[(now - timedelta(days=1)).weekday()] in days


def fishing_level():
    """Fish above our level do not bite; without the file nothing is filtered."""
    try:
        with open(LEVEL_FILE, encoding="utf-8") as f:
            return int(json.load(f)["level"])
    except (OSError, ValueError, KeyError, TypeError):
        return 99


def _level(fish):
    """Minimum fishing level; "?" or empty (holes, events) counts as 0."""
    lv = str(fish.get("level") or "")
    return int(lv) if lv.isdigit() else 0


def missing_now(fish, now, have):
    """Missing fish that are around now (without the Derby and events)."""
    ignore, level = have | caught(SKIP_FILE), fishing_level()
    return [f for f in fish if active(f, now) and not f.get("event") and f["location"] != "All locations"
            and f["name"].lower() not in ignore and _level(f) <= level]


def best_room(site_rooms, now=None):
    """Of the rooms in site_rooms {name on the site: name in the bot}, the one with the most missing fish now, or None."""
    now = now or datetime.now(timezone.utc)
    counts = {}
    for f in missing_now(load_fish(), now, caught()):
        room = site_rooms.get(f["location"])
        if room:  # tie: the room whose fish have the highest level (more XP)
            n, lvl = counts.get(room, (0, 0))
            counts[room] = (n + 1, max(lvl, _level(f)))
    return max(counts, key=counts.get) if counts else None


def caught(file=CAUGHT_FILE):
    if not os.path.exists(file):
        return set()
    with open(file, encoding="utf-8") as f:
        return {line.strip().lower() for line in f if line.strip()}


def _when(fish):
    hours, days = fish.get("active_hours"), fish.get("active_days")
    if not hours:
        return "?"
    h = "all day" if (hours["from"], hours["to"]) == (0, 24) else f"{hours['from']:02d}-{hours['to']:02d}h UTC"
    return f"{h}, {'every day' if days and len(days) == 7 else ','.join(days or [])}"


def _main(cmd):
    if cmd == "update":
        return update()
    fish = load_fish()
    if cmd == "now":
        now = datetime.now(timezone.utc)
        todo = missing_now(fish, now, caught())
        print(f"{now:%a %H:%M} UTC: {len(todo)} missing fish are active now")
        for f in sorted(todo, key=lambda f: (f["location"], -(f.get("rarity") or 0))):
            print(f"  {f['location']:<16} {f['name']:<22} rarity {f.get('rarity')}  catch rate {f.get('catch_rate')}%  "
                  f"level {f.get('level')}")
    elif not cmd:
        by_room = {}
        for f in fish:
            by_room.setdefault(f.get("location") or "(no location on the site)", []).append(f)
        for room, items in sorted(by_room.items()):
            print(f"\n== {room} ({len(items)})")
            for f in sorted(items, key=_level):
                print(f"  {f['name']:<22} level {str(f.get('level')):<4} {_when(f)}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        _main(sys.argv[1] if len(sys.argv) > 1 else "")
    except web.WebError as e:
        sys.exit(f"Could not download: {e}")
