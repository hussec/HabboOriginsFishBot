"""Fishing Derby, from br.habbofishing.com/derbies (the site uses UTC; this prints your local time).

    python derby.py            # live derby, next derbies and the Frenzy ranking
    python derby.py standard   # ranking of the Standard mode (weight)
"""
import html
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import web
from util import printable

URL = "https://br.habbofishing.com/derbies"
EVERY = timedelta(hours=4)  # one derby every 4 h (00:30, 04:30, ... UTC)
# labels on the site (Portuguese, which is what it serves at this address; English in case that changes)
REGISTRATION, ACTIVE = ("Inscrição", "Registration"), ("Ativo", "Active")


def _text(page):
    t = re.sub(r"<(script|style).*?</\1>", "", page, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    return [printable(line.strip()) for line in t.splitlines() if line.strip()]


def _utc(s, year):
    return datetime.strptime(f"{s} {year}", "%d %b %H:%M %Y").replace(tzinfo=timezone.utc)


def schedule(page):
    """The live derby (or None) and the start of the latest ones, newest first."""
    lines = _text(page)
    starts = [datetime.strptime(b, "%d %b %Y %H:%M").replace(tzinfo=timezone.utc)
              for a, b in zip(lines, lines[1:]) if a == "Derby" and re.match(r"\d+ \w+ \d{4} \d\d:\d\d$", b)]

    def window(labels):
        i = next(lines.index(x) for x in labels if x in lines)  # "13 Dec 12:30", "–", "12:40 UTC"
        a = _utc(lines[i + 1], starts[0].year if starts else datetime.now(timezone.utc).year)
        b = a.replace(hour=int(lines[i + 3][:2]), minute=int(lines[i + 3][3:5]))
        return a, b if b > a else b + timedelta(days=1)

    live = None
    try:
        url = re.search(r'href="([^"]+)"[^>]*>\s*(?:Ver derby ao vivo|View live derby)', page)
        live = {"status": lines[lines.index("Status") + 1] if "Status" in lines else "?",
                "registration": window(REGISTRATION), "active": window(ACTIVE),
                "url": html.unescape(url.group(1)) if url else None}
    except (StopIteration, IndexError, ValueError):
        pass  # no live derby on the page
    return live, starts


def next_derbies(starts, now=None, n=3):
    """The next starts (when registration opens), every 4 h from the latest derby listed."""
    now = now or datetime.now(timezone.utc)
    t = max(starts)
    if t <= now:
        t += EVERY * ((now - t) // EVERY + 1)
    return [t + EVERY * i for i in range(n)]


def derby_time(now=None):
    """Registration or a derby going on now? (xx:30-xx:55 UTC at hours 0, 4, 8, ...; needs no internet)"""
    now = now or datetime.now(timezone.utc)
    return now.hour % 4 == 0 and 30 <= now.minute < 55


def registration_time(now=None):
    """Registration open now? (xx:30-xx:40 UTC at hours 0, 4, 8, ...)"""
    now = now or datetime.now(timezone.utc)
    return now.hour % 4 == 0 and 30 <= now.minute < 40


def ranking(derby_url, mode, jar):
    """Ranking of the derby ('standard' or 'frenzy' mode): the site changes tab through Livewire."""
    page = web.fetch(derby_url, jar)
    try:
        snap = next(html.unescape(s) for s in re.findall(r'wire:snapshot="([^"]+)"', page) if "derby-leaderboard" in s)
        csrf = re.search(r'data-csrf="([^"]+)"', page).group(1)
        resp = web.livewire(derby_url, {"_token": csrf, "components": [
            {"snapshot": snap, "updates": {},
             "calls": [{"path": "", "method": "setParticipantMode", "params": [mode]}]}]}, jar)
        lines = _text(resp["components"][0]["effects"]["html"])
    except (StopIteration, AttributeError, KeyError, IndexError, TypeError, json.JSONDecodeError):
        raise web.WebError("the site has changed its format") from None
    rows = []
    for i, line in enumerate(lines):
        if line.isdigit() and i + 2 < len(lines) and lines[i + 2].startswith(("Weight", "Score")):
            rows.append((int(line), lines[i + 1], " ".join(x.lstrip("- ") for x in lines[i + 2:i + 5])))
    return rows


def local(t):
    return t.astimezone().strftime("%d/%m %H:%M")


def _main(mode):
    with tempfile.TemporaryDirectory() as tmp:
        jar = os.path.join(tmp, "jar")
        live, starts = schedule(web.fetch(URL, jar))
        if live:
            (ra, rb), (aa, ab) = live["registration"], live["active"]
            print(f"Derby {live['status']}: registration {local(ra)}-{rb.astimezone():%H:%M}, "
                  f"active {local(aa)}-{ab.astimezone():%H:%M}")
        if starts:
            print("Next (registration opens):", ", ".join(local(t) for t in next_derbies(starts)))
        if live and live["url"]:
            rows = ranking(live["url"], mode, jar)
            print(f"{mode.capitalize()} ranking:" + ("" if rows else " nobody yet"))
            for pos, name, info in rows[:10]:
                print(f"  {pos}. {name} - {info}")


if __name__ == "__main__":
    chosen = sys.argv[1] if len(sys.argv) > 1 else "frenzy"
    if chosen not in ("frenzy", "standard"):
        sys.exit(__doc__)
    try:
        _main(chosen)
    except web.WebError as e:
        sys.exit(f"Could not read the site: {e}")
