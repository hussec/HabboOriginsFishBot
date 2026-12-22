"""Control panel of the bot: python control.py"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

import botproc
from config import CONFIG
from rooms import room_names
from util import open_private, path

LINUX = sys.platform != "win32"
ENV = {**os.environ, "PYTHONUNBUFFERED": "1"}
if LINUX:
    ENV["QT_QPA_PLATFORM"] = "xcb"  # OpenCV's Qt does not come with the wayland plugin
    ENV["GAME_DISPLAY"] = os.environ.get("GAME_DISPLAY", ":99")
    if not re.fullmatch(r":\d+(\.\d+)?", ENV["GAME_DISPLAY"]):
        sys.exit("GAME_DISPLAY must look like :99")

procs = {}  # name -> Popen of the small tools (room, paste...)
logs = queue.Queue()


def run(name, args):
    """Run one of the project's scripts and send its output to the log."""
    stop(name)
    p = subprocess.Popen([sys.executable, *args], cwd=path(), env=ENV, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    procs[name] = p

    def pump():
        for line in p.stdout:
            logs.put(f"[{name}] {line}")
        code = p.wait()
        if code > 0:
            logs.put(f"[{name}] ended with code {code}\n")
    threading.Thread(target=pump, daemon=True).start()


def stop(name):
    p = procs.pop(name, None)
    if p and p.poll() is None:
        p.terminate()


def follow_bot_log():
    """Show bot.log as it grows, whoever started the bot (this panel or the remote control)."""
    open_private(botproc.BOT_LOG, "a").close()
    f = open(botproc.BOT_LOG, encoding="utf-8", errors="replace")
    f.seek(0, os.SEEK_END)
    while True:
        line = f.readline()
        if line:
            logs.put(f"[bot] {line}")
            continue
        time.sleep(0.3)
        try:
            if os.path.getsize(botproc.BOT_LOG) < f.tell():  # a new log was started
                f.close()
                f = open(botproc.BOT_LOG, encoding="utf-8", errors="replace")
        except FileNotFoundError:
            pass


root = tk.Tk()
root.title("FishBot")
root.attributes("-topmost", True)
frm = ttk.Frame(root, padding=8)
frm.pack(fill="both", expand=True)
frm.columnconfigure(0, weight=1)
frm.columnconfigure(1, weight=1)


def button(text, command, row, column, span=1):
    b = ttk.Button(frm, text=text, command=command)
    b.grid(row=row, column=column, columnspan=span, sticky="ew")
    return b


# --- bot ---
debug_var = tk.BooleanVar(value=False)
auto_room_var = tk.BooleanVar(value=True)
started_here = False


def in_background(fn):
    """Stopping waits for the process to end: do not freeze the panel meanwhile."""
    threading.Thread(target=lambda: logs.put(f"[panel] {fn()}\n"), daemon=True).start()


def toggle_bot():
    global started_here
    if botproc.running("fishing_bot"):
        started_here = False
        in_background(botproc.stop_bot)
    else:
        started_here = True
        logs.put(f"[panel] {botproc.start_bot(auto_room_var.get(), debug_var.get(), ENV)}\n")


bot_btn = button("▶ Start bot", toggle_bot, 0, 0)
pause_btn = button("Pause", lambda: botproc.set_paused(not botproc.paused()), 0, 1)
opts = ttk.Frame(frm)
opts.grid(row=1, column=0, columnspan=2, sticky="w")
ttk.Checkbutton(opts, text="Debug window", variable=debug_var).pack(side="left")
ttk.Checkbutton(opts, text="Change room by itself", variable=auto_room_var).pack(side="left")
top_var = tk.BooleanVar(value=True)
ttk.Checkbutton(opts, text="Always on top", variable=top_var,
                command=lambda: root.attributes("-topmost", top_var.get())).pack(side="left")

# --- room ---
# editable list: type a new name (e.g. MY_LAKE) to add another room
names = room_names()
room_var = tk.StringVar(value=names[0] if names else "")
room_box = ttk.Combobox(frm, textvariable=room_var, values=names, width=16,
                        postcommand=lambda: room_box.configure(values=room_names()))
room_box.grid(row=2, column=0, sticky="ew")


def room_tool(cmd):
    return lambda: run("room", ["rooms.py", cmd, room_var.get()])


button("Detect room", lambda: run("room", ["rooms.py"]), 2, 1)
button("Save room reference", room_tool("capture"), 3, 0)
button("Mark the room's fishing areas", room_tool("areas"), 3, 1)
button("Mark the room's waiting spot", room_tool("spot"), 4, 0)
button("Statistics", lambda: run("stats", ["stats.py"]), 4, 1)

# --- Linux: the game's display and the clipboard ---
if LINUX:
    GAME_DISPLAY = ENV["GAME_DISPLAY"]

    def open_game():
        from window_utils import display_open
        if not display_open(GAME_DISPLAY):
            if GAME_DISPLAY != ":99":
                return f"display {GAME_DISPLAY} is not open"
            logs.put("[game] opening display :99\n")
            # start_new_session: the display and the game survive closing the panel
            subprocess.Popen(["sh", path("game_display.sh")], cwd=path(), start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(25):
                time.sleep(0.2)
                if display_open(GAME_DISPLAY):
                    break
            else:
                return "the display did not open (is Xwayland installed?)"
        try:
            subprocess.Popen(["steam", "steam://rungameid/3809900"], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            return f"could not run Steam: {e}"
        return "starting Habbo through Steam"

    def toggle_hidden():
        # Wayland does not let an app minimise another one's window: ask KWin with a script
        js = path(".toggle_game.js")
        with open_private(js) as f:
            f.write("for (const w of workspace.windowList())"
                    f" if (w.caption.endsWith({json.dumps('on ' + GAME_DISPLAY)})) w.minimized = !w.minimized;")
        q = ["qdbus-qt6", "org.kde.KWin", "/Scripting"]
        try:
            subprocess.run(q + ["org.kde.kwin.Scripting.unloadScript", "fishbot_toggle"], capture_output=True, timeout=5)
            subprocess.run(q + ["org.kde.kwin.Scripting.loadScript", js, "fishbot_toggle"], capture_output=True,
                           check=True, timeout=5)
            subprocess.run(q + ["org.kde.kwin.Scripting.start"], capture_output=True, check=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            logs.put(f"[game] could not hide/show it (this only works on KDE): {e}\n")

    button("Open game", lambda: in_background(open_game), 5, 0)
    button("Hide / show game", toggle_hidden, 5, 1)
    # clip99.py stops by itself after 60 s: a password is not left available forever
    button("Send clipboard to the game (60 s)", lambda: run("paste", ["clip99.py", "60"]), 6, 0, 2)


def start_remote():
    if botproc.running("remote"):
        return "the remote control is already running; its link is in remote.log"
    # its own session: it stays up after the panel is closed
    with open_private(path("remote.log")) as out:
        subprocess.Popen([sys.executable, "-u", path("remote.py")], cwd=path(), env=ENV, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    time.sleep(2)
    with open(path("remote.log"), encoding="utf-8", errors="replace") as f:
        return "".join(f"\n[remote] {line.rstrip()}" for line in f.readlines()[-6:])


def toggle_remote():
    if botproc.running("remote"):
        in_background(lambda: botproc.stop("remote") and "remote control stopped")
    else:
        in_background(start_remote)


remote_btn = button("", toggle_remote, 7, 0, 2)

# --- log ---
log_box = tk.Text(frm, height=14, width=76, state="disabled", bg="#111", fg="#ddd")
log_box.grid(row=8, column=0, columnspan=2, sticky="nsew", pady=(6, 0))
frm.rowconfigure(8, weight=1)


def tick():
    on, paused = botproc.running("fishing_bot"), botproc.paused()
    bot_btn.configure(text="■ Stop bot" if on else "▶ Start bot")
    pause_btn.configure(text="Resume" if paused else "Pause", state="normal" if on else "disabled")
    remote_btn.configure(text=("Stop" if botproc.running("remote") else "Start") + " remote control (phone)")
    lines = []
    while not logs.empty():
        lines.append(logs.get())
    if lines:
        log_box.configure(state="normal")
        log_box.insert("end", "".join(lines))
        log_box.delete("1.0", "end-1000l")  # keeps only the last 1000 lines
        log_box.see("end")
        log_box.configure(state="disabled")
    root.after(300, tick)


def on_close():
    for name in list(procs):
        stop(name)
    if started_here:
        botproc.stop_bot()
    root.destroy()


threading.Thread(target=follow_bot_log, daemon=True).start()
logs.put(f"[panel] hotel: {CONFIG['hotel']} (change it in config.json)\n")
root.protocol("WM_DELETE_WINDOW", on_close)
tick()
root.mainloop()
