"""Reads the pixel font of the game's chat bubbles, letter by letter, with a font learned from examples.

Teach it with a bubble whose text you know:  python chat_ocr.py learn bubble.png "You caught a Tuna! (+305 EXP)"
Read one:                                    python chat_ocr.py read bubble.png
"""
import json
import os
import re
import sys

import cv2
import numpy as np

from util import path, write_atomic

FONT_FILE = path("font.json")
SPACE_GAP = 4  # empty columns in a row that count as a space


def _ink(img):
    """Black text on the white of the bubble."""
    return (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) < 100).astype(np.uint8)


def _interior(img):
    """Only the white inside of the bubble: its dark border would become a 'letter'."""
    white = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) > 200
    rows = np.nonzero(white.mean(axis=1) > 0.5)[0]
    if len(rows) == 0:
        return img[:0]
    img = img[rows.min():rows.max() + 1]
    cols = np.nonzero((cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) > 200).mean(axis=0) > 0.3)[0]
    return img[:, cols.min():cols.max() + 1] if len(cols) else img[:, :0]


MAX_LINE = 13  # px: height of a line with an accent and a descender
LINE_GAP = 3  # empty rows between two lines of text (an accent is 1-2 px from its letter)


def _lines(ink):
    """(y0, y1) of each line of text: long names break the bubble in two."""
    rows = np.nonzero(ink.any(axis=1))[0]
    if len(rows) == 0:
        return []
    out, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > LINE_GAP:
            out.append((start, prev + 1))
            start = r
        prev = r
    out.append((start, prev + 1))
    # descenders (g, p) almost touch the line below: too tall = 2 lines, cut at the emptiest row
    split = []
    for y0, y1 in out:
        if y1 - y0 > MAX_LINE:
            counts = ink[y0 + 8:y1 - 5].sum(axis=1)
            cut = y0 + 8 + int(np.argmin(counts))
            split += [(y0, cut), (cut + 1, y1)]
        else:
            split.append((y0, y1))
    return split


def glyphs(img):
    """List of (letter bitmap, space before?, top) from left to right, line by line."""
    img = _interior(img)
    if img.size == 0:
        return []
    ink = _ink(img)
    out = []
    for n, (y0, y1) in enumerate(_lines(ink)):
        line = _glyphs_line(ink[y0:y1])
        if n and line:  # a line break counts as a space
            bm, _, top = line[0]
            line[0] = (bm, True, top)
        # top relative to the line, so both lines use the same ruler
        base = min(t for _, _, t in line) if line else 0
        out += [(bm, sp, t - base) for bm, sp, t in line]
    return out


def _glyphs_line(ink):
    cols = ink.any(axis=0)
    out, x, gap = [], 0, 0
    W = ink.shape[1]
    while x < W:
        if not cols[x]:
            gap += 1
            x += 1
            continue
        x0 = x
        while x < W and cols[x]:
            x += 1
        g = ink[:, x0:x]
        rows = np.nonzero(g.any(axis=1))[0]
        out.append((g[rows.min():rows.max() + 1], gap >= SPACE_GAP and bool(out), rows.min()))
        gap = 0
    return out


def _key(bitmap, top):
    # the top is part of the key: comma and apostrophe are the same drawing at different heights
    return f"{top}:{bitmap.shape[1]}:" + "".join("".join(map(str, r)) for r in bitmap)


_font = {"mtime": None, "chars": {}}


def load_font():
    """The learned font {key: letter}; read from disk again only when the file changes."""
    if os.path.exists(FONT_FILE):
        mtime = os.stat(FONT_FILE).st_mtime_ns
        if mtime != _font["mtime"]:
            with open(FONT_FILE, encoding="utf-8") as f:
                _font.update(chars=json.load(f), mtime=mtime)
    return _font["chars"]


def _save_font(font):
    write_atomic(FONT_FILE, json.dumps(font, ensure_ascii=False))


def learn(img, text):
    """Teach the letters of a bubble whose text is known. Returns how many new ones were learned."""
    gs = glyphs(img)
    chars = [c for c in text if c != " "]
    if len(gs) != len(chars):
        raise ValueError(f"{len(gs)} letters in the picture and {len(chars)} in the text: crop just the bubble's text")
    font = dict(load_font())
    new = 0
    for (bm, _, top), ch in zip(gs, chars):
        k = _key(bm, top)
        if font.get(k) not in (None, ch):
            raise ValueError(f"letter already taught as {font[k]!r}, now {ch!r}")
        new += k not in font
        font[k] = ch
    if new:
        _save_font(font)
    return new


MAX_DIFF = 1  # different pixels allowed (compression, border); beyond that the letter is unknown


def _match(font, bm, top):
    k = _key(bm, top)
    if k in font:
        return font[k]
    # small letters (l, !, i, ., ') differ by 1 pixel: only accept an exact match
    if bm.sum() < 10:
        return "?"
    # the most similar one of the same size and height
    prefix = f"{top}:{bm.shape[1]}:"
    best, best_d = "?", MAX_DIFF + 1
    for fk, ch in font.items():
        if fk.startswith(prefix) and len(fk) == len(k):
            d = sum(a != b for a, b in zip(fk, k))
            if d < best_d:
                best, best_d = ch, d
    return best


def read(img, font=None):
    """Text of the bubble; unknown letters become '?'."""
    font = font if font is not None else load_font()
    return "".join((" " if space else "") + _match(font, bm, top) for bm, space, top in glyphs(img))


def learn_known(img, text):
    """Teach only the letters that are not '?' (the name was worked out, but an XP digit may still be unknown)."""
    gs = glyphs(img)
    chars = [c for c in text if c != " "]
    if len(gs) != len(chars):
        return 0
    font = dict(load_font())
    new = 0
    for (bm, _, top), ch in zip(gs, chars):
        k = _key(bm, top)
        if ch != "?" and k not in font:
            font[k] = ch
            new += 1
    if new:
        _save_font(font)
    return new


def find_catch_bubbles(frame):
    """Cut out the "You caught a ..." bubbles: they have a dark blue capsule with the fish icon on the left."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    capsule = cv2.inRange(hsv, (100, 150, 110), (112, 255, 190))
    n, _, stats, _ = cv2.connectedComponentsWithStats(capsule)
    out = []
    for x, y, w, h, area in stats[1:]:
        if 18 <= w <= 45 and 10 <= h <= 40 and area >= 60:  # up to 40: two-line bubble
            band = frame[max(0, y - 3):y + h + 3, x + w:min(frame.shape[1], x + w + 320)]
            if not band.size:
                continue
            # the bubble ends where its middle strip stops being just black and white (the scenery starts)
            g = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
            mid = g[g.shape[0] // 2 - 3:g.shape[0] // 2 + 3]
            ok = (((mid > 200) | (mid < 100)).mean(axis=0) > 0.8).tolist() + [False] * 3
            end = next(i for i in range(len(ok) - 2) if not (ok[i] or ok[i + 1] or ok[i + 2]))
            if end > 20:
                out.append(((int(x), int(y)), band[:, :end]))
    return out


_GOLDEN = "GOLDEN "
# only used for names that are not in fish_data.json. The Portuguese text was read from the game; the English one is a guess
_PHRASE = re.compile(r"(?:pegou uma?|caught an?|GOLDEN) ([^!]+)$")


def _name_at_end(head, known):
    """Longest known name that `head` ends with, as a whole word; '?' stands for any letter. None if in doubt."""
    fits = [k for k in set(known)
            if len(k) <= len(head) and (len(k) == len(head) or head[-len(k) - 1] == " ")
            and any(c != "?" for c in head[-len(k):])
            and all(a in ("?", b) for a, b in zip(head[-len(k):], k))]
    exact = [k for k in fits if head.endswith(k)]
    fits = exact or fits
    longest = [k for k in fits if len(k) == max(map(len, fits))]
    return longest[0] if len(longest) == 1 else None


def parse_catch(text, known):
    """What a catch bubble says, or None if it is not one:
    {"name": fish or None if unreadable, "raw": the name as read, "golden": bool, "xp": int or None}.

    Works in any language: it looks for a fish name right before the "!", as in "You caught a Tuna! (+305 EXP)".
    """
    head, bang, tail = text.partition("!")
    phrase = _PHRASE.search(head)
    if not bang or not (phrase or re.search(r"XP\)$", tail)):
        return None
    name = _name_at_end(head, known)
    raw = head[-len(name):] if name else (phrase.group(1) if phrase else None)
    if not name and raw and "?" not in raw:
        name = raw  # a fish that is not in the list yet
    xp = re.search(r"\+(\d+) ?E?XP", tail)
    return {"name": name, "raw": raw, "golden": text.startswith(_GOLDEN), "xp": int(xp[1]) if xp else None}


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("learn", "read") or (sys.argv[1] == "learn") != (len(sys.argv) == 4):
        sys.exit(__doc__)
    picture = cv2.imread(sys.argv[2])
    if picture is None:
        sys.exit(f"Cannot read {sys.argv[2]}")
    if sys.argv[1] == "learn":
        print(learn(picture, sys.argv[3]), "new letters")
    print(read(picture))
