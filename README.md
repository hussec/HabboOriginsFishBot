# 🎣 HabboOriginsFishBot

An auto-fishing bot for Habbo Hotel: Origins. It looks at the game window with computer vision (OpenCV) and clicks like a
player would; it does not read or change the game's memory, files or network traffic.

- 🎬 Video: https://youtu.be/dTrKskl54Vw
- 🎬 Linux demo (panel, remote control, changing rooms): [demo.mp4](demo.mp4)

> ⚠️ **Bots may break the Habbo terms of service and can get your account banned.** This project is for educational
> purposes. Use it at your own risk.

## ✨ What it does

- Finds fish by the motion of their shadows, casts at the closest one and waits without clicking until it is caught
- Plays the Q/E minigame (Hook Havoc)
- Reads the catch bubble and keeps your collection, XP and statistics
- Goes to the room with the most missing fish, fishes in the holes of your own room, signs up for the Frenzy Derby, plays the
  Kraken event, closes windows and reconnects by itself (these need [interface pictures](#-hotel-and-language))
- Control panel, remote control from your phone, pause, time limit and dry run

## 📦 Installation

You need Python 3.10 or newer (and `curl`, which Windows 10+ and Linux already have).

```bash
git clone https://github.com/hussec/HabboOriginsFishBot.git
cd HabboOriginsFishBot
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

On Windows the last line is `.venv\Scripts\pip install -r requirements.txt`, and below use `.venv\Scripts\python`.

## 🎮 Usage

### Windows

1. Open the Habbo Origins client **without the "XL" option**: the coordinates are for the standard 960x540 size.
2. Enter a fishing room, with the water in view, and run:

```bash
python fishing_bot.py
```

**F1** shows or hides the debug window, **F2** pauses and **F3** stops the bot. The game window must stay visible: if another
window covers it the bot brings the game to the front, or skips the click. It never clicks on another program.

![Habbo Origins client](prints/2.png)

### Linux (Steam/Proton), even with the window minimised

The game runs on a separate X server (`:99`). The bot sees and clicks in there, without using your mouse.

1. Open the display (needs Xwayland):

```bash
./game_display.sh &
```

2. In Steam: Habbo Hotel Origins → Properties → Launch options: `DISPLAY=:99 %command%`
3. Open the game, enter a room and run:

```bash
GAME_DISPLAY=:99 .venv/bin/python fishing_bot.py
```

The debug window closes with **ESC**. To paste text into the game, copy it on your desktop, run `.venv/bin/python clip99.py`
(it offers the text for 60 s) and press Ctrl+V in the game.

### Options

| Option | What it does |
| --- | --- |
| `--auto-room` / `--no-auto-room` | go to the room with the most missing fish |
| `--debug` / `--no-debug` | debug window |
| `--dry-run` | only show what it would click, without touching the game. Good for a first try |
| `--max-hours 2` | stop after 2 hours |

### Control panel

`python control.py` opens a small window to start, pause and stop the bot, mark rooms, see statistics and follow the log. On
Linux it can also open and hide the game (hiding works on KDE only).

## ⚙️ Settings

Copy `config.example.json` to `config.json` and change what you need. Each setting is explained in [config.py](config.py).
The main ones:

| Setting | Default | |
| --- | --- | --- |
| `hotel` | `"com"` | `com`, `com.br` or `es` |
| `player` | `""` | your Habbo name, to read your official fishing level with `python xp_level.py` |
| `xp_room` | `"SNOUTHILL_PIER"` | where to go when no missing fish is around; choose one your level can enter |
| `max_hours` | `0` | stop after this many hours (0 = no limit) |
| `save_screenshots` | `false` | keep screenshots of catches and minigames in `captures/` |
| `remote_bind` | `"127.0.0.1"` | address of the remote control |

## 🌍 Hotel and language

The bot recognises buttons and window titles **by picture**, so it needs pictures in the language of your hotel. The set in
`nav/pt/` is from the Brazilian hotel (`com.br`) and is complete. **For the English and Spanish hotels you have to cut them
out of your own game once.** Until then fishing, the minigame and your own statistics work, but changing rooms, reconnecting,
closing windows, the Derby and the events are off.

See what is missing and what each picture is for:

```bash
python templates.py
```

Open the window in the game and capture its picture, one at a time:

```bash
python templates.py capture close
```

Start with `tab_public`, `tab_guest`, `go`, `floating_garden` and `outside_hotel`, which are the ones for changing rooms.

Catch bubbles are read in any language, by looking for a fish's name before the "!". If a letter is unknown the bubble is
saved in `captures/`, and you can teach it:

```bash
python chat_ocr.py learn captures/bubble.png "You caught a Tuna! (+305 EXP)"
```

## 📱 Remote control

`python remote.py` serves a page to see and click the game, type, and start, pause or stop the bot. It prints a private link.

By default it only answers this computer. To use it from your phone, connect both to a VPN (Tailscale, WireGuard...) and set
`remote_bind` to this computer's address **on the VPN**. Do not open the port on your router: whoever has the link controls
your game.

- `python remote.py --new-token` makes the old links stop working.
- For HTTPS set `remote_cert` and `remote_key` to your PEM files.
- If the bot catches nothing for `watchdog_minutes` it restarts the game and the bot, at most 3 times in a row.

## 🗺️ Rooms

The bot recognises the room by comparing the screen with a picture in `rooms/`. Floating Garden (`GARDEN`, "Port Hana" on the
fishing site), Infobus Park and Snouthill Pier come ready. To add another one, stand in it with the camera in its default
position and use the panel or:

```bash
python rooms.py areas MY_LAKE
```

```bash
python rooms.py spot MY_LAKE
```

The first marks where the water is (drag a box, ENTER, repeat, ESC to finish). The second marks where to wait beside it.
Rooms without areas use the whole screen.

**Fishing holes in your own room:** in the room recognised as `MY_ROOM` the bot fishes in the furniture holes (Arctic, Glukko,
Deepgrove and Sandy). Save your own room with `python rooms.py capture MY_ROOM`.

## 🐟 Tools

| Command | |
| --- | --- |
| `python stats.py 7` | catches, XP per hour and minigames of the last 7 days |
| `python fish_map.py now` | missing fish that are active now |
| `python fish_map.py update` | download the fish list again |
| `python derby.py` | next derbies and ranking |
| `python xp_level.py` | fishing level |

The fish you have caught are in `caught.txt`, one per line: add the ones you already had. Fish in `skip.txt` are ignored when
choosing a room.

## 🔧 How it works

1. **SEARCHING**: compares frames and looks for small moving shadows, darker than the water, inside the fishing areas.
2. **MOVING**: walks to the fish and clicks it again every 4 s until *our* bobber lands (a new one, close to the click).
3. **FISHING**: the line is in the water. It does not click, because the game's anti auto click would lock the fishing state.
   It ends when the fishing bubble over the avatar goes away.

![Bot running](prints/1.png)
![Fish found by motion](prints/3.png)

In the minigame it measures the angle of the needle and presses **Q** or **E** to bring it back to the middle. If the keys are
inverted for you, swap `KEY_LEFT` and `KEY_RIGHT` in `minigame.py`.

![Q/E minigame](prints/minigame.png)
![Golden fish bubble](prints/minigame_golden.png)

(These screenshots are from the Brazilian hotel.)

| File | |
| --- | --- |
| `fishing_bot.py` | main loop and decisions |
| `vision.py` | fish, bobbers, avatar and floor |
| `templates.py`, `nav/` | interface pictures |
| `window_utils.py` | seeing and controlling the window (Windows and Linux) |
| `navigator.py`, `rooms.py`, `holes.py` | rooms and fishing holes |
| `minigame.py`, `kraken.py`, `snow.py`, `derby.py` | minigame and events |
| `chat_ocr.py`, `font.json` | reading the catch bubbles |
| `remote.py`, `control.py`, `botproc.py` | remote control, panel, starting and stopping |
| `web.py` | the only code that uses the internet, limited to a fixed list of sites |

Run the tests with:

```bash
pip install pytest && python -m pytest
```

## 🔒 Privacy

Everything stays on your computer. The bot itself never goes online; only `fish_map.py update`, `derby.py` and `xp_level.py`
do, to the fishing site and the official Habbo API. `config.json`, the remote control's token, logs, screenshots and your
history are in `.gitignore`. Screenshots can show other players' chat, so look at them before sharing.

## 📄 Licence

GNU General Public License v3. See [LICENSE](LICENSE).

## Credits

- MrCR - Developer and enthusiast
- cori01 - Showed up in the screenshot :D
- Claude (Anthropic) - Pair programming: Linux port, Derby, Kraken and official API
- [habbofishing.com](https://br.habbofishing.com) - Derby schedule and ranking, level table and rooms
- [Habbo Origins public API](https://www.habbo.com.br/api/public/api-docs/) - Official fishing level and XP

**Made with ❤️ for the Habbo Origins community**
