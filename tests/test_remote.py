"""The remote control's defences, against the real server, and the process lock."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time

import pytest

import botproc
import remote
from util import path

TOKEN = "t" * 32


class Game:
    def __init__(self):
        self.clicks = []

    def size(self):
        return 960, 540

    def click(self, x, y):
        self.clicks.append((x, y))


@pytest.fixture
def server(monkeypatch):
    game = Game()
    monkeypatch.setattr(remote, "_game", game)
    monkeypatch.setattr(remote.botproc, "start_bot", lambda auto: f"start {auto}")
    s = remote.make_server("127.0.0.1", 0, TOKEN)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    s.game = game
    yield s
    s.shutdown()
    s.server_close()


def ask(server, method, url, body=None, token=TOKEN, headers=None):
    c = http.client.HTTPConnection(*server.server_address, timeout=5)
    h = dict(headers or {})
    if token is not None:
        h["Authorization"] = "Bearer " + token
    c.request(method, url, body, h)
    r = c.getresponse()
    return r.status, r.read().decode(errors="replace"), r.headers


def test_page_has_no_secret_and_strict_headers(server):
    code, page, h = ask(server, "GET", "/", token=None)
    assert code == 200 and TOKEN not in page and "NONCE" not in page
    assert "script-src 'nonce-" in h["Content-Security-Policy"] and h["Referrer-Policy"] == "no-referrer"
    assert "onclick=" not in page.split("<script")[0]


@pytest.mark.parametrize("method,url", [("GET", "/api/status"), ("GET", "/frame.jpg"), ("POST", "/api/bot_start"),
                                        ("GET", "/api/status?t=" + TOKEN)])
@pytest.mark.parametrize("token", [None, "wrong", "\xe9\xff"])
def test_needs_the_token(server, method, url, token):
    assert ask(server, method, url, b"{}", token=token)[0] == 403


def test_guessing_is_blocked(server):
    codes = [ask(server, "GET", "/api/status", token="bad")[0] for _ in range(remote.MAX_FAILURES + 2)]
    assert codes.count(403) == remote.MAX_FAILURES and codes[-1] == 429
    assert ask(server, "GET", "/api/status")[0] == 429


def test_click_only_inside_the_game(server):
    assert ask(server, "POST", "/api/click", json.dumps({"x": 5, "y": 6}))[0] == 200
    for bad in ({"x": -1, "y": 0}, {"x": 960, "y": 0}, {"x": "1", "y": 1}, {"x": True, "y": 1}, {}):
        assert ask(server, "POST", "/api/click", json.dumps(bad))[0] == 400
    assert server.game.clicks == [(5, 6)]


def test_bad_requests(server):
    assert ask(server, "POST", "/api/click", b"not json")[0] == 400
    assert ask(server, "POST", "/api/click", b"[]")[0] == 400
    assert ask(server, "POST", "/api/click", b"x" * 5000)[0] == 413
    assert ask(server, "POST", "/api/click", None, headers={"Content-Length": "-1"})[0] == 413
    assert ask(server, "POST", "/api/nope", b"{}")[0] == 404
    assert ask(server, "POST", "/api/key", b'{"key": "F4"}')[0] == 400
    assert ask(server, "POST", "/api/bot_start", b'{"auto": true}')[1] == "start True"


def test_token_file_is_private(tmp_path, monkeypatch):
    monkeypatch.setattr(remote, "TOKEN_FILE", str(tmp_path / "token"))
    first = remote.load_token()
    assert remote.load_token() == first and remote.load_token(new=True) != first
    if sys.platform != "win32":
        assert os.stat(tmp_path / "token").st_mode & 0o777 == 0o600


def test_watchdog(monkeypatch, tmp_path):
    stamp, now = tmp_path / "stamp", time.time()
    monkeypatch.setattr(remote, "CATCH_STAMP", str(stamp))
    info = {"pid": 2, "started": now - 60, "args": []}
    monkeypatch.setattr(remote.botproc, "info", lambda n: info)
    monkeypatch.setattr(remote.botproc, "paused", lambda: False)
    w = remote.Watchdog(20)
    assert not w.stuck(now)                    # it has just been opened
    info["started"] = now - 3600
    assert w.stuck(now)
    w.restarts = remote.MAX_RESTARTS
    assert not w.stuck(now)                    # does not restart the game forever
    w.last_fix = now - 5000
    stamp.touch()
    os.utime(stamp, (now - 4000, now - 4000))  # it caught something after the restart: count again
    assert w.stuck(now)
    assert not remote.Watchdog(0).stuck(now)


def test_lock_finds_and_stops_only_the_real_process(tmp_path):
    name = f"test_{os.getpid()}"
    code = f"import botproc,time; assert botproc.hold({name!r}); print('ok', flush=True); time.sleep(60)"
    p = subprocess.Popen([sys.executable, "-c", code], cwd=path(), stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline() == b"ok\n"
        assert botproc.info(name)["pid"] == p.pid
        assert not botproc.hold(name)          # only one at a time
        assert botproc.stop(name) and p.wait(5) is not None
        assert not botproc.running(name) and not botproc.stop(name)
    finally:
        p.kill()
        os.remove(path(f"{name}.lock"))
