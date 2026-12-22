#!/bin/sh
# Opens a separate X server (:99) in its own window. The game runs inside it, so the bot can see and click there
# without using your mouse, and the window can be minimised.
# Run it BEFORE opening the game.

# The game reopens at its last saved position; anywhere but (0,0) it falls outside the 960x540 display.
# Moving the window afterwards does not help: Wine still thinks it is in the old place and the mouse is misaligned.
PREFS="$HOME/.local/share/Steam/steamapps/compatdata/3809900/pfx/drive_c/users/steamuser/AppData/Roaming/Habbo/Origins/prefs.json"
[ -f "$PREFS" ] && sed -i -E 's/("window\.(x|y)": )-?[0-9]+/\10/' "$PREFS"

# -nolisten tcp: never reachable from the network, whoever can connect sees the screen and can type into the game
exec Xwayland :99 -geometry 960x540 -decorate -nolisten tcp
