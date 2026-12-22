import os
import sys
import time

import cv2
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def picture(*parts):
    return cv2.imread(os.path.join(ROOT, *parts))


@pytest.fixture
def clock(monkeypatch):
    """Time that only goes by when somebody sleeps, so that minutes of fishing take a moment."""
    now = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    return now


@pytest.fixture
def portuguese(monkeypatch):
    import templates
    monkeypatch.setattr(templates, "LANGUAGE", "pt")
    monkeypatch.setattr(templates, "_images", {})
    monkeypatch.setattr(templates, "_offsets", None)
