"""Helpers shared by every module: paths, logging, atomic file writes and screenshot housekeeping."""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CAPTURES_DIR = os.path.join(HERE, "captures")


def path(*parts):
    """Absolute path of a project file, whatever directory the script was started from."""
    return os.path.join(HERE, *parts)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def printable(text):
    """Drop control characters: text from websites could otherwise send escape sequences to the terminal."""
    return "".join(c for c in str(text) if c.isprintable())


def write_atomic(file, text, private=False):
    """Replace a file in one go, so a crash half-way never leaves it truncated. private = only this user can read it."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(file)), prefix=".tmp_")  # mkstemp creates it 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if not private and sys.platform != "win32":
            os.chmod(tmp, 0o644)
        os.replace(tmp, file)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def open_private(file, mode="w"):
    """Open a log only this user can read (it can hold the remote-control link or other players' chat)."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if "a" in mode else os.O_TRUNC)
    fd = os.open(file, flags, 0o600)
    if sys.platform != "win32":
        os.fchmod(fd, 0o600)
    return os.fdopen(fd, mode, encoding="utf-8")


def prune_captures(max_mb, max_days, root=CAPTURES_DIR):
    """Delete old screenshots, then the oldest ones until the folder fits in max_mb. Returns how many were deleted."""
    files = []
    for folder, _, names in os.walk(root):  # os.walk does not follow symlinks
        for name in names:
            if name.endswith((".png", ".jpg", ".csv")):
                p = os.path.join(folder, name)
                st = os.lstat(p)
                files.append((st.st_mtime, st.st_size, p))
    files.sort()
    total, removed, oldest = sum(f[1] for f in files), 0, time.time() - max_days * 86400
    for mtime, size, p in files:
        if mtime >= oldest and total <= max_mb * 1024 * 1024:
            break
        os.remove(p)
        total -= size
        removed += 1
    for folder, _, _ in os.walk(root, topdown=False):
        if folder != root and not os.listdir(folder):
            os.rmdir(folder)
    return removed
