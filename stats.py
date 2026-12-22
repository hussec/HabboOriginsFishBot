"""Summary of your fishing, from xp.csv and minigames.csv.

    python stats.py        # everything
    python stats.py 7      # last 7 days (1 = today)
"""
import csv
import os
import sys
from collections import Counter
from datetime import date, timedelta

from fish_map import caught, load_fish
from util import path


def _rows(file, since):
    if not os.path.exists(file):
        return []
    with open(file, encoding="utf-8", newline="") as f:
        return [r for r in csv.reader(f) if r and r[0][:1].isdigit() and r[0][:10] >= since]


def summary(days=None, folder=None):
    since = (date.today() - timedelta(days=days - 1)).isoformat() if days else ""
    file = (lambda n: os.path.join(folder, n)) if folder else path
    catches = [r for r in _rows(file("xp.csv"), since) if len(r) == 3]
    games = [r for r in _rows(file("minigames.csv"), since) if len(r) >= 7]
    xp = sum(int(r[2]) for r in catches if r[2].isdigit())
    hours = len({r[0][:13] for r in catches})  # clock hours with at least one catch
    out = [f"{'Last ' + str(days) + ' day(s)' if days else 'All time'}: {len(catches)} catches, {xp:,} XP"]
    if hours:
        out.append(f"  {len(catches) / hours:.1f} catches and {xp / hours:,.0f} XP per hour, over {hours} h with catches")
    if games:
        won = sum(r[6] == "won" for r in games)
        out.append(f"  minigames: {won} won of {len(games)} ({won / len(games):.0%})")
    for name, n in Counter(r[1] for r in catches).most_common(10):
        out.append(f"  {n:>5}  {name}")
    names = {f["name"].lower() for f in load_fish()}
    out.append(f"Collection: {len(caught() & names)} of {len(names)} fish")
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and not (sys.argv[1].isdigit() and 0 < int(sys.argv[1]) < 100000)):
        sys.exit(__doc__)
    print(summary(int(sys.argv[1]) if len(sys.argv) == 2 else None))
