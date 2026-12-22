"""Fishing level: the real one from the official Habbo Origins API (set "player" in config.json) and the next level's
limit from the table at br.habbofishing.com/levels. Without them it is estimated by adding the XP of your catches (xp.csv)
to the last reading, kept in fishing_level.json.

    python xp_level.py                       show the level (and save the real one to fishing_level.json)
    python xp_level.py 83 4436747 4666226    save a reading by hand (level, total XP, XP of the next level)
"""
import csv
import json
import os
import re
import sys
import time
import urllib.parse

import web
from config import CONFIG
from util import path, write_atomic

LEVEL_FILE = path("fishing_level.json")
XP_LOG = path("xp.csv")
API = f"https://origins.habbo.{CONFIG['hotel']}/api/public"
LEVELS_URL = "https://br.habbofishing.com/levels"


def load():
    """The last reading, or None."""
    try:
        with open(LEVEL_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save(d):
    write_atomic(LEVEL_FILE, json.dumps(d, indent=1))


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def gained_since(since):
    if not os.path.exists(XP_LOG):
        return 0, 0
    with open(XP_LOG, encoding="utf-8", newline="") as f:
        rows = [r for r in csv.reader(f) if len(r) == 3 and r[0] >= since and r[2].isdigit()]
    return sum(int(r[2]) for r in rows), len(rows)


def official():
    """(level, XP) from the official API."""
    if not CONFIG["player"]:
        raise web.WebError('"player" is not set in config.json')
    try:
        uid = web.fetch_json(f"{API}/users?name={urllib.parse.quote(CONFIG['player'], safe='')}")["uniqueId"]
        d = web.fetch_json(f"{API}/skills/{urllib.parse.quote(uid, safe='')}?skillType=FISHING")
        return int(d["level"]), int(d["experience"])
    except (KeyError, TypeError, ValueError):
        raise web.WebError("unexpected answer from the official API") from None


def next_level_xp(level):
    """Total XP that level+1 needs, from the HabboFishing table."""
    m = re.search(rf">\s*{level + 1}\s*<.*?>\s*([\d,]+) XP\s*<", web.fetch(LEVELS_URL), re.S)
    return int(m.group(1).replace(",", "")) if m else None


def status():
    try:
        level, xp = official()
    except web.WebError as e:
        return f"(official level unavailable: {e}) {estimate()}"
    old = load() or {}
    nxt = old.get("next") if old.get("level") == level else None
    if not nxt:
        try:
            nxt = next_level_xp(level)
        except web.WebError:
            pass
    save({"level": level, "xp": xp, "next": nxt, "since": _now()})
    up = f"LEVEL UP to {level}! " if old.get("level") and level > old["level"] else ""
    left = f", {nxt - xp:,} to go for level {level + 1}" if nxt else ""
    return f"{up}Level {level}: {xp:,} XP (official){left}"


def estimate():
    d = load()
    if not d:
        return "No reading saved yet. Save one with: python xp_level.py <level> <total XP> <XP of the next level>"
    xp, n = gained_since(d["since"])
    total = d["xp"] + xp
    if d.get("next") and total >= d["next"]:
        # levelled up: the next limit only appears in the Fishing Shop
        d.update(level=d["level"] + 1, xp=total, next=None, since=_now())
        save(d)
        return f"LEVEL UP to {d['level']}! ({total:,} XP). See the next limit in the Fishing Shop."
    left = f", {d['next'] - total:,} to go for level {d['level'] + 1}" if d.get("next") else ", next limit unknown"
    return f"Level {d['level']}: {total:,} XP (+{xp:,} from {n} catches since {d['since']}){left}"


if __name__ == "__main__":
    if len(sys.argv) == 4 and all(a.isdigit() for a in sys.argv[1:]):
        save({"level": int(sys.argv[1]), "xp": int(sys.argv[2]), "next": int(sys.argv[3]), "since": _now()})
        print(estimate())
    elif len(sys.argv) == 1:
        print(status())
    else:
        sys.exit(__doc__)
