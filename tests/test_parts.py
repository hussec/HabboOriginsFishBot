"""Reading bubbles, fish data, settings, files, web addresses."""
import json
import os
import time
from datetime import datetime, timezone

import pytest
from conftest import picture

import chat_ocr
import config
import derby
import fish_map
import minigame
import stats
import templates
import util
import web

FISH = [f["name"] for f in fish_map.load_fish()]


def test_reads_the_golden_bubble():
    (_, band), = chat_ocr.find_catch_bubbles(picture("prints", "minigame_golden.png")[::2, ::2])  # saved at 2x
    text = chat_ocr.read(band)
    assert chat_ocr.parse_catch(text, FISH) == {"name": "Mahi Mahi", "raw": "Mahi Mahi", "golden": True, "xp": 1825}


@pytest.mark.parametrize("text,name,xp", [
    ("Você pegou um Tuna! (+305 EXP)", "Tuna", 305),
    ("You caught a Mud Carp! (+12 EXP)", "Mud Carp", 12),
    ("Whatever the hotel says Golden Orfe! (+7 XP)", "Golden Orfe", 7),
    ("You caught a ?una! (+?5 EXP)", "Tuna", None),
    ("You caught a Brand New Fish! (+5 EXP)", "Brand New Fish", 5),
])
def test_catch_text_in_any_language(text, name, xp):
    c = chat_ocr.parse_catch(text, FISH + ["Tuna"])
    assert (c["name"], c["xp"], c["golden"]) == (name, xp, False)


@pytest.mark.parametrize("text", ["hello!", "nice Tuna!", "I have 5 XP", "", "????"])
def test_ordinary_chat_is_not_a_catch(text):
    assert chat_ocr.parse_catch(text, FISH + ["Tuna"]) is None


def test_unreadable_name_is_not_guessed():
    c = chat_ocr.parse_catch("You caught a ????! (+5 EXP)", ["Tuna", "Pike"])
    assert c["name"] is None


def test_minigame_reading_and_key():
    st = minigame.find_minigame(picture("prints", "minigame.png"))
    assert 0.5 < st["progress"] < 0.7
    minigame._history.clear()
    assert minigame.key_for({"offset": 30}, now=1) == "q"
    assert minigame.key_for({"offset": -30}, now=100) == "e"  # the old reading is too old to count as speed


def test_window_past_midnight_belongs_to_the_day_it_starts():
    fish = {"location": "x", "active_hours": {"from": 22, "to": 4}, "active_days": ["sun"]}
    at = lambda d, h: datetime(2026, 12, d, h, tzinfo=timezone.utc)  # noqa: E731  (the 20th is a Sunday)
    assert fish_map.active(fish, at(20, 23)) and fish_map.active(fish, at(21, 3))
    assert not fish_map.active(fish, at(20, 3)) and not fish_map.active(fish, at(21, 23))


def test_derby_page():
    page = """<p>Status</p><p>Ativo agora</p><p>Inscrição</p><p>13 Dec 12:30</p><p>–</p><p>12:40 UTC</p>
    <p>Ativo</p><p>13 Dec 12:40</p><p>–</p><p>12:55 UTC</p><a href="https://br.habbofishing.com/d/1">Ver derby ao vivo</a>
    <p>Derby</p><p>13 Dec 2026 12:30</p><p>Derby</p>"""
    live, starts = derby.schedule(page)
    assert live["url"] == "https://br.habbofishing.com/d/1" and live["active"][1].minute == 55
    nxt = derby.next_derbies(starts, now=datetime(2026, 12, 13, 16, 30, tzinfo=timezone.utc))
    assert nxt[0].hour == 20
    assert derby.schedule("<p>nothing</p>") == (None, [])


@pytest.mark.parametrize("url", [
    "http://br.habbofishing.com/", "file:///etc/passwd", "-o/tmp/x", "https://evil.example/", "https://origins.habbo.com@evil.example/",
    "https://br.habbofishing.com.evil.example/", "https://br.habbofishing.com:8080/", "https://br.habbofishing.com/\nx", "",
    "https://[bad/"])
def test_web_refuses_other_addresses(url):
    with pytest.raises(web.WebError):
        web.check_url(url)


def test_web_checks_redirects(monkeypatch):
    seen = []
    monkeypatch.setattr(web, "_curl", lambda url, *a: seen.append(web.check_url(url)) or ("302", "file:///etc/passwd", ""))
    with pytest.raises(web.WebError):
        web.fetch("https://br.habbofishing.com/")
    assert len(seen) == 1


def test_site_data_is_validated():
    ok = {"name": "Tuna", "location": None}
    assert fish_map._valid(ok)
    for bad in ({**ok, "name": "a\nb"}, {**ok, "name": "\x1b[2J"}, {**ok, "active_hours": {"from": "x", "to": 1}}, [], {}):
        assert not fish_map._valid(bad)
    assert all(map(fish_map._valid, fish_map.load_fish()))


def test_config(tmp_path):
    f = tmp_path / "config.json"
    assert config.load(str(f)) == config.DEFAULTS
    f.write_text('{"hotel": "es", "max_hours": 2.5}')
    assert config.load(str(f))["hotel"] == "es"
    for bad in ('{"hotel": "xx"}', '{"debug": 1}', '{"nope": 1}', "[", "[]", '{"remote_port": 0}', '{"max_hours": -1}'):
        f.write_text(bad)
        with pytest.raises(config.ConfigError):
            config.load(str(f))
    with open(util.path("config.example.json")) as fh:
        assert json.load(fh) == config.DEFAULTS


def test_prune_captures(tmp_path):
    for i in range(5):
        p = tmp_path / "sub" / f"{i}.png"
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(b"x" * 1_000_000)
        os.utime(p, (time.time() - (10 - i) * 86400,) * 2)
    (tmp_path / "keep.txt").write_text("not ours")
    assert util.prune_captures(max_mb=2, max_days=8.5, root=str(tmp_path)) == 3
    assert sorted(os.listdir(tmp_path / "sub")) == ["3.png", "4.png"] and (tmp_path / "keep.txt").exists()


def test_templates_missing_for_a_language_are_reported(monkeypatch):
    monkeypatch.setattr(templates, "LANGUAGE", "xx")
    monkeypatch.setattr(templates, "_images", {})
    assert set(templates.missing()) == set(templates.LANGUAGE_TEMPLATES)
    assert templates.find(picture("rooms", "GARDEN.png"), "close") is None


def test_portuguese_templates_are_complete(portuguese):
    assert templates.missing() == []


def test_stats(tmp_path):
    (tmp_path / "xp.csv").write_text("2026-12-01 10:00:00,Tuna,100\n2026-12-01 10:30:00,Pike,50\n2026-12-01 11:00:00,Pike,\n")
    out = stats.summary(folder=str(tmp_path))
    assert "3 catches, 150 XP" in out and "over 2 h" in out
