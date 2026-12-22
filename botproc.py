"""Starting, stopping and finding the bot and the remote control.

Each one holds an operating-system lock on <name>.lock while it runs and writes its PID there. That is how the others know
it is running. (Searching the process list for "fishing_bot.py" also matched, and killed, an editor with that file open.)
"""
import json
import os
import signal
import subprocess
import sys
import time

from util import open_private, path

WINDOWS = sys.platform == "win32"
BOT_LOG = path("bot.log")
PAUSE_FILE = path("pause.flag")
MAX_LOG = 5_000_000

if WINDOWS:
    import msvcrt

    def _try_lock(f, shared):
        f.seek(1 << 20)  # a byte far past the text: Windows also blocks reading the locked part
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(f):
        f.seek(1 << 20)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(f, shared):
        try:
            fcntl.flock(f, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(f):
        fcntl.flock(f, fcntl.LOCK_UN)


_held = {}  # keeps the lock files of this process open


def _lock_file(name):
    return path(f"{name}.lock")


def hold(name):
    """Mark this process as the running <name>. False if another one already is."""
    f = open(_lock_file(name), "a+", encoding="utf-8")
    for _ in range(10):  # someone may be checking the lock at this very moment
        if _try_lock(f, shared=False):
            f.seek(0)
            f.truncate()
            f.write(json.dumps({"pid": os.getpid(), "started": time.time(), "args": sys.argv[1:]}))
            f.flush()
            _held[name] = f
            return True
        time.sleep(0.1)
    f.close()
    return False


def info(name):
    """{"pid", "started", "args"} of the running process, or None if it is not running."""
    try:
        f = open(_lock_file(name), "r+", encoding="utf-8")
    except FileNotFoundError:
        return None
    with f:
        if _try_lock(f, shared=True):
            _unlock(f)
            return None
        f.seek(0)
        try:
            d = json.loads(f.read())
            return d if isinstance(d["pid"], int) and d["pid"] > 1 else None
        except (ValueError, KeyError, TypeError):
            return None  # it is still writing the file


def running(name):
    return info(name) is not None


def stop(name, wait=5):
    d = info(name)
    if not d:
        return False
    try:
        os.kill(d["pid"], signal.SIGTERM)
        end = time.time() + wait
        while time.time() < end:
            time.sleep(0.1)
            now = info(name)
            if not now or now["pid"] != d["pid"]:
                return True
        if not WINDOWS:
            os.kill(d["pid"], signal.SIGKILL)
    except ProcessLookupError:
        pass
    return True


def start_bot(auto_room, debug=False, env=None):
    """Start the bot on its own (it outlives whoever started it), writing to bot.log."""
    if running("fishing_bot"):
        return "the bot is already running"
    if os.path.exists(BOT_LOG) and os.path.getsize(BOT_LOG) > MAX_LOG:
        try:
            os.replace(BOT_LOG, BOT_LOG + ".1")
        except OSError:
            pass  # on Windows it cannot be moved while the panel is reading it
    args = [sys.executable, "-u", path("fishing_bot.py"), "--debug" if debug else "--no-debug",
            "--auto-room" if auto_room else "--no-auto-room"]
    with open_private(BOT_LOG, "a") as out:
        subprocess.Popen(args, cwd=path(), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         start_new_session=True)
    return "bot started"


def stop_bot():
    return "bot stopped" if stop("fishing_bot") else "the bot was not running"


def paused():
    return os.path.exists(PAUSE_FILE)


def set_paused(on):
    if on:
        open(PAUSE_FILE, "w").close()
    elif paused():
        os.remove(PAUSE_FILE)
    return "bot paused" if on else "bot resumed"
