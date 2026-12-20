"""Differential regression tests against the original (pre-cleanup) script.

The original ``sonicrunway.py`` from main is kept verbatim in
``tests/sonicrunway_original.py``. Both versions are fed the same simulated
PyAudio input, and the WLED requests they would send are captured below the
``requests`` library, so no audio device or network is touched.
"""

from __future__ import annotations

import builtins
import importlib.util
import pathlib
import sys

import pytest

import sonicrunway
from conftest import make_fake_pyaudio, simulated_audio

ORIGINAL = pathlib.Path(__file__).with_name("sonicrunway_original.py")


def run_original(monkeypatch, fake_pyaudio, answers):
    monkeypatch.setitem(sys.modules, "pyaudio", fake_pyaudio)
    spec = importlib.util.spec_from_file_location("sonicrunway_original", ORIGINAL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    replies = iter(answers)
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(replies))
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    module.main()
    return module


def run_current(monkeypatch, fake_pyaudio, argv):
    monkeypatch.setattr(sonicrunway, "_pyaudio", lambda: fake_pyaudio)
    monkeypatch.setattr(sonicrunway.time, "sleep", lambda seconds: None)
    assert sonicrunway.main(argv) == 0


def sent(wled):
    return [(r["method"], r["url"], r["json"]) for r in wled.requests]


def test_simulated_audio_exercises_rise_and_decay():
    blocks = simulated_audio()
    assert len(blocks) > 300
    assert all(len(block) == 24 for block in blocks)


@pytest.mark.parametrize("delay", ["0.05", "0"])
def test_default_run_matches_original_wled_requests(monkeypatch, wled, delay):
    blocks = simulated_audio()

    original_audio = make_fake_pyaudio(blocks)
    run_original(monkeypatch, original_audio, answers=["1", delay])
    expected = sent(wled)
    wled.requests.clear()

    current_audio = make_fake_pyaudio(blocks)
    run_current(monkeypatch, current_audio, ["--wled-ip", "10.0.0.192", "--microphone", "1", "--delay", delay])
    actual = sent(wled)

    assert len(expected) == len(blocks)
    assert actual == expected
    brightness = [payload["bri"] for _, _, payload in actual]
    assert 0 in brightness and 255 in brightness and len(set(brightness)) > 20
    assert all(payload["on"] is True for _, _, payload in actual)


def test_default_audio_capture_matches_original(monkeypatch, wled):
    blocks = simulated_audio()[:20]

    original_audio = make_fake_pyaudio(blocks)
    run_original(monkeypatch, original_audio, answers=["1", "0"])
    current_audio = make_fake_pyaudio(blocks)
    run_current(monkeypatch, current_audio, ["--wled-ip", "10.0.0.192", "--microphone", "1", "--delay", "0"])

    def capture(module):
        instance = [pa for pa in module.instances if pa.opened][0]
        stream = instance.streams[0]
        return instance.opened, stream.reads, stream.stopped, stream.closed, instance.terminated

    assert capture(current_audio) == capture(original_audio)
    opened = current_audio.instances[0].opened[0]
    assert opened == {
        "format": 8,
        "channels": 1,
        "rate": 44100,
        "input": True,
        "frames_per_buffer": 24,
        "input_device_index": 1,
    }


def test_zero_brightness_request_matches_original(monkeypatch, wled):
    silence = [[0] * 24] * 3
    run_original(monkeypatch, make_fake_pyaudio(silence), answers=["1", "0"])
    expected = wled.requests[:]
    wled.requests.clear()
    run_current(monkeypatch, make_fake_pyaudio(silence), ["--wled-ip", "10.0.0.192", "--microphone", "1", "--delay", "0"])

    assert [r["json"] for r in wled.requests] == [r["json"] for r in expected]
    assert wled.requests[0]["json"] == {
        "on": True,
        "bri": 0,
        "seg": [{"start": 0, "stop": 300, "col": [[255, 0, 255]]}],
    }
    assert wled.requests[0]["headers"]["Content-Type"] == "application/json"
    assert wled.requests[0]["timeout"] == sonicrunway.HTTP_TIMEOUT_SECONDS


def test_opt_in_modes_change_only_what_they_claim(monkeypatch, wled):
    blocks = simulated_audio()
    run_current(monkeypatch, make_fake_pyaudio(blocks), ["--wled-ip", "10.0.0.192", "--delay", "0"])
    default = [r["json"] for r in wled.requests]
    wled.requests.clear()
    run_current(
        monkeypatch,
        make_fake_pyaudio(blocks),
        ["--wled-ip", "10.0.0.192", "--delay", "0", "--decay-mode", "multiply", "--off-at-zero"],
    )
    opted = [r["json"] for r in wled.requests]

    assert len(opted) == len(default)
    off = [payload for payload in opted if payload["on"] is False]
    assert off and all("bri" not in payload for payload in off)
    # Multiplicative decay fades more slowly than the original subtractive decay.
    assert sum(p.get("bri", 0) for p in opted) > sum(p["bri"] for p in default)
