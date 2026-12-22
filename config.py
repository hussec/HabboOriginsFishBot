"""Settings, read from config.json (copy config.example.json). Anything missing uses the default below.

    python config.py    # show the settings in use
"""
import json
import os

from util import path, printable

CONFIG_FILE = path("config.json")

DEFAULTS = {
    "hotel": "com",              # com | com.br | es: picks the language of the image templates and the level API
    "player": "",                # your Habbo name, to read the official fishing level ("" = estimate from catches)
    "auto_room": False,          # go to the room with the most missing fish without asking
    "xp_room": "SNOUTHILL_PIER", # with auto_room, where to go when no missing fish is around ("" = stay)
    "debug": True,               # debug window
    "derby": True,               # sign up for the Frenzy Derby when registration opens
    "snow_event": False,         # play the snow event (it often fails to pick up the ball; fishing pays more)
    "max_hours": 0,              # stop the bot after this many hours (0 = no limit)
    "start_delay": 10,           # seconds before the bot starts clicking
    "motion_interval": 0.25,     # seconds between the frames compared to find moving fish
    "save_screenshots": False,   # keep screenshots of catches and minigames in captures/ (they show other players' chat)
    "captures_max_mb": 300,      # captures/ is trimmed to this size...
    "captures_max_days": 7,      # ...and to this age
    "remote_bind": "127.0.0.1",  # address the remote control listens on; use your VPN address to reach it by phone
    "remote_port": 8765,
    "remote_cert": "",           # TLS certificate and key (PEM) to serve the remote control over HTTPS
    "remote_key": "",
    "watchdog_minutes": 20,      # remote control restarts game and bot after this long without a catch (0 = never)
}
LANGUAGES = {"com": "en", "com.br": "pt", "es": "es"}


class ConfigError(Exception):
    pass


def _check(key, value):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, (int, float)):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
    else:
        ok = isinstance(value, str)
    if not ok:
        raise ConfigError(f"config.json: {key} has an invalid value: {value!r}")
    if key == "hotel" and value not in LANGUAGES:
        raise ConfigError(f"config.json: hotel must be one of {', '.join(LANGUAGES)}")
    if key == "remote_port" and not (isinstance(value, int) and 1 <= value <= 65535):
        raise ConfigError("config.json: remote_port must be a whole number from 1 to 65535")
    if key == "motion_interval" and not 0.05 <= value <= 2:
        raise ConfigError("config.json: motion_interval must be between 0.05 and 2")


def load(file=CONFIG_FILE):
    settings = dict(DEFAULTS)
    if os.path.exists(file):
        with open(file, encoding="utf-8") as f:
            try:
                given = json.load(f)
            except ValueError as e:
                raise ConfigError(f"config.json is not valid JSON: {e}") from None
        if not isinstance(given, dict):
            raise ConfigError("config.json must be a JSON object")
        for key, value in given.items():
            if key not in DEFAULTS:
                raise ConfigError(f"config.json: unknown setting {printable(key)!r}")
            _check(key, value)
            settings[key] = value
    return settings


try:
    CONFIG = load()
except ConfigError as error:
    raise SystemExit(str(error)) from None
LANGUAGE = LANGUAGES[CONFIG["hotel"]]

if __name__ == "__main__":
    print(json.dumps(CONFIG, indent=2))
