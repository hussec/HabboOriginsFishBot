"""Remote control in the browser (phone): see and click the game, type, start/stop the bot, open/close the game.

    python remote.py               # serves on remote_bind:remote_port (config.json) and shows the link
    python remote.py --new-token   # make every link given out so far stop working

Whoever has the link controls the game, so by default it only answers this computer. To use it from a phone set
"remote_bind" to this computer's VPN address (Tailscale, WireGuard...). Do not expose it to the internet.
The token travels in the part of the link after "#", which browsers do not send, and then in a header of each request.
"""
import hmac
import http.server
import ipaddress
import json
import os
import re
import secrets
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse

import cv2

import botproc
from config import CONFIG
from util import log, path, write_atomic
from window_utils import GameWindow

TOKEN_FILE = path("remote_token.txt")
CATCH_STAMP = path("last_catch.stamp")
STEAM_APP = "steam://rungameid/3809900"
GAME_PROCESS = "habbo-origins-windows-x86_64"  # part of the game's path in Proton's processes
WINDOWS = sys.platform == "win32"

MAX_BODY = 4096
MAX_FAILURES = 10        # wrong tokens from one address...
FAILURE_WINDOW = 300     # ...in this many seconds = refused until they expire
MAX_RESTARTS = 3         # restarts in a row by the watchdog without a single catch in between


def load_token(new=False):
    if new or not os.path.exists(TOKEN_FILE):
        write_atomic(TOKEN_FILE, secrets.token_urlsafe(24), private=True)
    if not WINDOWS:
        os.chmod(TOKEN_FILE, 0o600)
    with open(TOKEN_FILE, encoding="utf-8") as f:
        token = f.read().strip()
    if len(token) < 20:
        sys.exit("remote_token.txt is too short to be safe. Run: python remote.py --new-token")
    return token


# ---------------- game ----------------

lock = threading.Lock()  # Xlib is not thread-safe, and two clicks must not mix
_game = None


def with_game(fn):
    """Run fn(game), reconnecting once if the game was reopened."""
    global _game
    with lock:
        for attempt in range(2):
            try:
                if _game is None:
                    _game = GameWindow()
                return fn(_game)
            except ValueError:
                raise
            except Exception:
                _game = None
                if attempt:
                    raise


def game_open():
    try:
        with_game(lambda g: g.size())
        return True
    except Exception:
        return False


def open_game():
    if game_open():
        return "the game is already open"
    if WINDOWS:
        os.startfile(STEAM_APP)
        return "opening the game through Steam"
    from window_utils import display_open
    if not display_open(":99"):
        subprocess.Popen(["sh", path("game_display.sh")], cwd=path(), start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)
    subprocess.Popen(["steam", STEAM_APP], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "opening the game through Steam"


def close_game():
    botproc.stop_bot()
    if WINDOWS:
        with_game(lambda g: g.close())
    else:
        subprocess.run(["pkill", "-U", str(os.getuid()), "-f", GAME_PROCESS])
    return "game closed"


def log_tail(n=150):
    if not os.path.exists(botproc.BOT_LOG):
        return ""
    with open(botproc.BOT_LOG, "rb") as f:
        f.seek(max(0, os.path.getsize(botproc.BOT_LOG) - 20000))
        return b"\n".join(f.read().splitlines()[-n:]).decode(errors="replace")


def click(body):
    x, y = body.get("x"), body.get("y")
    if type(x) is not int or type(y) is not int:
        raise ValueError("invalid position")

    def run(g):
        w, h = g.size()
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError("position outside the game")
        g.click(x, y)
    with_game(run)
    return f"clicked {x},{y}"


def type_text(body):
    text = str(body.get("text", ""))[:200]
    with_game(lambda g: (g.type_text(text), body.get("enter") and g.press_special("Return")))
    return "text sent"


def key(body):
    name = body.get("key")
    if name in ("q", "e"):
        with_game(lambda g: g.press(name))
    elif name in ("Escape", "Return", "BackSpace"):
        with_game(lambda g: g.press_special(name))
    else:
        raise ValueError("this key is not allowed")
    return f"key {name}"


ACTIONS = {
    "click": click,
    "type": type_text,
    "key": key,
    "bot_start": lambda body: botproc.start_bot(bool(body.get("auto"))),
    "bot_stop": lambda body: botproc.stop_bot(),
    "bot_pause": lambda body: botproc.set_paused(not botproc.paused()),
    "game_open": lambda body: open_game(),
    "game_close": lambda body: close_game(),
}

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FishBot</title><style nonce="NONCE">
body{font-family:sans-serif;margin:0;background:#111;color:#ddd}
#scr{width:100%;display:block;touch-action:manipulation}
[hidden]{display:none!important}
.bar{display:flex;flex-wrap:wrap;gap:6px;padding:6px;align-items:center}
button,input{font-size:16px;padding:8px;border-radius:6px;border:0}
button{background:#2a6;color:#fff}button.r{background:#a33}button.g{background:#555}
input[type=text]{flex:1;min-width:120px}
pre{font-size:13px;white-space:pre-wrap;padding:6px;margin:0;height:55vh;overflow:auto;background:#000}
#st,#msg{padding:0 6px;font-size:14px}
</style></head><body>
<img id="scr" alt="game" hidden>
<div id="st">Connecting...</div><div id="msg"></div>
<div class="bar">
<button class="g" id="view">Show game</button>
<button id="start">▶ Bot</button>
<label><input type="checkbox" id="auto" checked> change room</label>
<button class="g" id="pause">Pause</button>
<button class="r" id="stop">■ Bot</button>
<button class="g" id="open">Open game</button>
<button class="r" id="close">Close game</button>
</div>
<div class="bar">
<input type="text" id="txt" placeholder="text for the game" maxlength="200" autocomplete="off">
<button class="g" id="send">Send</button>
<button class="g" data-key="q">Q</button>
<button class="g" data-key="e">E</button>
<button class="g" data-key="Escape">Esc</button>
</div>
<pre id="log"></pre>
<script nonce="NONCE">
const $=id=>document.getElementById(id);
// the token comes after the # of the link; it is taken out of the address bar and kept for this tab only
if(location.hash.length>1){sessionStorage.token=location.hash.slice(1);history.replaceState(null,'','/')}
if(!sessionStorage.token)sessionStorage.token=(prompt('Token (the part of the link after #):')||'').trim();
const call=(url,opt={})=>fetch(url,{...opt,headers:{Authorization:'Bearer '+sessionStorage.token}});
function post(action,body){$('msg').textContent='...';
 return call('/api/'+action,{method:'POST',body:JSON.stringify(body||{})}).then(r=>r.text())
 .catch(()=>'no answer').then(m=>{$('msg').textContent=m})}
const scr=$('scr');
scr.onclick=e=>{const r=scr.getBoundingClientRect();
 post('click',{x:Math.floor((e.clientX-r.left)*scr.naturalWidth/r.width),
               y:Math.floor((e.clientY-r.top)*scr.naturalHeight/r.height)})};
$('start').onclick=()=>post('bot_start',{auto:$('auto').checked});
$('stop').onclick=()=>post('bot_stop');
$('pause').onclick=()=>post('bot_pause');
$('open').onclick=()=>post('game_open');
$('close').onclick=()=>confirm('Close the game?')&&post('game_close');
$('send').onclick=()=>{post('type',{text:$('txt').value,enter:true});$('txt').value=''};
$('txt').onkeydown=e=>{if(e.key==='Enter')$('send').click()};
document.querySelectorAll('[data-key]').forEach(b=>{b.onclick=()=>post('key',{key:b.dataset.key})});
let showing=false,looping=false;
$('view').onclick=()=>{showing=!showing;scr.hidden=!showing;
 $('view').textContent=showing?'Hide game':'Show game';if(showing&&!looping)frame()};
// images are only downloaded while the game is showing (saves mobile data); one loop at a time
async function frame(){looping=true;
 while(showing){let wait=2000;
  try{const r=await call('/frame.jpg');
   if(r.ok){const old=scr.src;scr.src=URL.createObjectURL(await r.blob());
    if(old)URL.revokeObjectURL(old);wait=400}}catch(e){}
  await new Promise(ok=>setTimeout(ok,wait))}
 looping=false}
async function status(){
 try{const r=await call('/api/status');
  if(r.status===403||r.status===429){delete sessionStorage.token;
   $('st').textContent=(await r.text())+'. Open the link again.';return}
  const s=await r.json(),L=$('log');
  // scroll to the end, unless you have gone up to read
  const atEnd=L.scrollTop+L.clientHeight>=L.scrollHeight-20;
  if(L.textContent!==s.log){L.textContent=s.log;if(atEnd)L.scrollTop=L.scrollHeight}
  $('st').textContent='Bot '+(s.bot?(s.paused?'paused':'running'):'stopped');
  $('pause').textContent=s.paused?'Resume':'Pause';
  document.title=(s.bot?'▶ ':'■ ')+'FishBot'}
 catch(e){$('st').textContent='No connection to the computer'}
 setTimeout(status,2000)}
status();
</script></body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version = "FishBot", ""
    timeout = 20  # s: a client that stops half way does not hold a thread forever
    token = ""
    failures = {}  # address -> times of its wrong tokens
    failures_lock = threading.Lock()

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/plain; charset=utf-8", csp="default-src 'none'"):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     ("Content-Security-Policy", csp + "; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self):
        """Check the token, answering the request itself if it is wrong."""
        ip, now = self.client_address[0], time.time()
        given = self.headers.get("Authorization", "").removeprefix("Bearer ")
        with self.failures_lock:
            recent = [t for t in self.failures.get(ip, ()) if now - t < FAILURE_WINDOW]
            if len(recent) >= MAX_FAILURES:
                code, why = 429, "too many wrong tokens, wait a few minutes"
            elif hmac.compare_digest(given.encode("utf-8", "replace"), self.token.encode()):
                self.failures.pop(ip, None)
                return True
            else:
                if len(self.failures) > 1000:
                    self.failures.clear()
                self.failures[ip] = recent + [now]
                code, why = 403, "invalid token"
        self.close_connection = True
        self._send(code, why)
        return False

    def do_GET(self):
        route = urllib.parse.urlparse(self.path).path
        if route == "/":  # nothing secret in the page itself
            nonce = secrets.token_urlsafe(16)
            return self._send(200, PAGE.replace("NONCE", nonce), "text/html; charset=utf-8",
                              f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                              "img-src blob:; connect-src 'self'")
        if route == "/favicon.ico":
            return self._send(404, "not found")
        if not self._authorised():
            return None
        if route == "/frame.jpg":
            try:
                img = with_game(lambda g: g.screenshot())
            except Exception:
                return self._send(503, "the game is closed")
            return self._send(200, cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes(), "image/jpeg")
        if route == "/api/status":
            return self._send(200, json.dumps({"bot": botproc.running("fishing_bot"), "paused": botproc.paused(),
                                               "log": log_tail()}), "application/json")
        return self._send(404, "not found")

    def do_POST(self):
        if not self._authorised():
            return None
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,9}", length) or int(length) > MAX_BODY:
            self.close_connection = True
            return self._send(413, "invalid request size")
        try:
            body = json.loads(self.rfile.read(int(length)) or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self._send(400, "invalid request")
        action = ACTIONS.get(urllib.parse.urlparse(self.path).path.removeprefix("/api/"))
        if not action:
            return self._send(404, "unknown action")
        try:
            return self._send(200, action(body))
        except ValueError as e:
            return self._send(400, str(e))
        except Exception as e:
            log("Remote action failed:", e)
            return self._send(500, "it failed; see remote.log on the computer")


# ---------------- watchdog ----------------

class Watchdog:
    """Restarts the game and the bot when the bot is running but has not caught anything for a long time."""

    def __init__(self, minutes):
        self.limit = minutes * 60
        self.last_fix = 0
        self.restarts = 0

    def stuck(self, now=None):
        now = now or time.time()
        info = botproc.info("fishing_bot")
        if not self.limit or not info or botproc.paused():
            return False
        caught = os.path.getmtime(CATCH_STAMP) if os.path.exists(CATCH_STAMP) else 0
        if caught > self.last_fix:
            self.restarts = 0
        # counted from when the bot started: one that has just been opened is not stuck
        return now - max(caught, self.last_fix, info.get("started", now)) >= self.limit and self.restarts < MAX_RESTARTS

    def fix(self):
        args = (botproc.info("fishing_bot") or {}).get("args", [])
        self.last_fix = time.time()
        self.restarts += 1
        log(f"Watchdog: {self.limit / 60:g} min without a catch, restarting the game and the bot "
            f"({self.restarts} of {MAX_RESTARTS})")
        close_game()
        time.sleep(5)
        open_game()
        for _ in range(36):  # up to 3 min for the window to appear
            time.sleep(5)
            if game_open():
                break
        time.sleep(15)
        botproc.start_bot("--auto-room" in args)

    def run(self):
        while True:
            time.sleep(60)
            try:
                if self.stuck():
                    self.fix()
            except Exception as e:
                log("Watchdog:", e)


# ---------------- server ----------------

def is_loopback(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def make_server(bind, port, token, cert="", key_file=""):
    handler = type("BoundHandler", (Handler,), {"token": token, "failures": {}})
    server = http.server.ThreadingHTTPServer((bind, port), handler)
    server.daemon_threads = True
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key_file or None)
        # handshake in the request's own thread: otherwise one silent client would stop everybody
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    return server


def main():
    if sys.argv[1:] not in ([], ["--new-token"]):
        sys.exit(__doc__)
    token = load_token(new=bool(sys.argv[1:]))
    if sys.argv[1:]:
        print("New token saved. Restart the remote control if it was running.")
        return
    if not botproc.hold("remote"):
        sys.exit("The remote control is already running")
    bind, port, cert = CONFIG["remote_bind"], CONFIG["remote_port"], CONFIG["remote_cert"]
    try:
        server = make_server(bind, port, token, cert, CONFIG["remote_key"])
    except OSError as e:
        sys.exit(f"Could not serve on {bind}:{port}: {e}")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    host = "<this computer's address>" if bind in ("0.0.0.0", "") else bind
    log(f"Remote control ready. Keep this link private: http{'s' if cert else ''}://{host}:{port}/#{token}")
    if is_loopback(bind):
        log('It only answers this computer. For a phone, set "remote_bind" in config.json to your VPN address')
    elif not cert:
        log("Warning: without HTTPS, anyone on the same network can read the link's token. Use it over a VPN only")
    threading.Thread(target=Watchdog(CONFIG["watchdog_minutes"]).run, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
