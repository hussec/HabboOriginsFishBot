"""Copies the desktop clipboard (Wayland) to the game's display (:99).

Copy the text as usual, run `python clip99.py` and press Ctrl+V in the game. The text is offered for 60 s
(or `python clip99.py <seconds>`), until something else is copied inside :99, or until Ctrl+C.
Any program running on :99 can read it during that time.
"""
import os
import select
import subprocess
import sys
import time

from Xlib import X, Xatom, display
from Xlib.protocol import event

MAX_BYTES = 200_000  # an X property holds about 256 KB in one go


def main(seconds):
    try:
        text = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        sys.exit("Could not read the clipboard (is it empty? is wl-clipboard installed?)")
    if len(text) > MAX_BYTES:
        sys.exit("The clipboard is too big to send")

    d = display.Display(os.environ.get("GAME_DISPLAY", ":99"))
    win = d.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
    clipboard, targets, utf8 = (d.intern_atom(a) for a in ("CLIPBOARD", "TARGETS", "UTF8_STRING"))
    for sel in (clipboard, Xatom.PRIMARY):
        win.set_selection_owner(sel, X.CurrentTime)
    d.flush()
    print(f"Ready to paste in the game for {seconds} s (Ctrl+C to stop)", flush=True)

    owned, end = 2, time.time() + seconds
    while owned and time.time() < end:
        if not d.pending_events():
            select.select([d.fileno()], [], [], max(0, end - time.time()))
            if not d.pending_events():
                continue
        e = d.next_event()
        if e.type == X.SelectionClear:
            owned -= 1
        elif e.type == X.SelectionRequest:
            prop = e.property or e.target
            if e.target == targets:
                e.requestor.change_property(prop, Xatom.ATOM, 32, [targets, utf8, Xatom.STRING])
            elif e.target in (utf8, Xatom.STRING):
                e.requestor.change_property(prop, e.target, 8, text)
            else:
                prop = X.NONE
            e.requestor.send_event(event.SelectionNotify(
                time=e.time, requestor=e.requestor, selection=e.selection, target=e.target, property=prop))
            d.flush()
    print("The text is no longer available to the game")


if __name__ == "__main__":
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and not sys.argv[1].isdigit()):
        sys.exit(__doc__)
    try:
        main(int(sys.argv[1]) if len(sys.argv) == 2 else 60)
    except KeyboardInterrupt:
        pass
