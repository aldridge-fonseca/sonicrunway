import argparse

import numpy as np
import pytest

import sonicrunway


def test_parse_color_valid():
    assert sonicrunway.parse_color("255, 0, 128") == (255, 0, 128)


@pytest.mark.parametrize("value", ["", "1,2", "256,0,0", "red,0,0"])
def test_parse_color_invalid(value):
    with pytest.raises(argparse.ArgumentTypeError):
        sonicrunway.parse_color(value)


def test_brightness_for_amplitude():
    assert sonicrunway.brightness_for_amplitude(0.0, 0.0, 0, 255) == 0
    assert sonicrunway.brightness_for_amplitude(0.5, 0.0, 0, 255) == 127
    assert sonicrunway.brightness_for_amplitude(0.1, 0.2, 0, 255) == 0


def test_apply_decay_preserves_target():
    assert sonicrunway.apply_decay(255, 100, 0.9) == 229
    assert sonicrunway.apply_decay(100, 150, 0.9) == 150
    assert sonicrunway.apply_decay(10, 0, 0.1) == 1


def test_parse_args_requires_wled_ip():
    with pytest.raises(SystemExit):
        sonicrunway.parse_args([])


def test_parse_args_accepts_cli_config():
    config = sonicrunway.parse_args(["--wled-ip", "192.0.2.10", "--color", "1,2,3"])
    assert config.wled_ip == "192.0.2.10"
    assert config.color == (1, 2, 3)


def test_set_led_brightness_posts_wled_payload(monkeypatch):
    calls = []

    class Response:
        status_code = 200

    def post(url, json, timeout):
        calls.append((url, json, timeout))
        return Response()

    monkeypatch.setattr(sonicrunway.requests, "post", post)
    config = sonicrunway.parse_args(["--wled-ip", "192.0.2.10", "--color", "1,2,3"])
    sonicrunway.set_led_brightness(config, 42)

    assert calls == [(
        "http://192.0.2.10/json/state",
        {"on": True, "bri": 42, "seg": [{"start": 0, "stop": 300, "col": [[1, 2, 3]]}]},
        1,
    )]


def test_zero_brightness_turns_wled_off(monkeypatch):
    calls = []

    class Response:
        status_code = 200

    def post(url, json, timeout):
        calls.append(json)
        return Response()

    monkeypatch.setattr(sonicrunway.requests, "post", post)
    config = sonicrunway.parse_args(["--wled-ip", "192.0.2.10"])
    sonicrunway.set_led_brightness(config, 0)

    assert calls[0]["on"] is False
    assert "bri" not in calls[0]


def test_numeric_microphone_id_matches_macos_backend_id(monkeypatch):
    class Microphone:
        id = 62

    microphone = Microphone()
    monkeypatch.setattr(sonicrunway.sys, "platform", "darwin")
    monkeypatch.setattr(sonicrunway.sc, "all_microphones", lambda include_loopback: [microphone])
    config = sonicrunway.parse_args(["--wled-ip", "192.0.2.10", "--microphone", "62"])

    assert sonicrunway.microphone_for(config) is microphone


def test_numeric_microphone_name_falls_back_to_name_search_on_macos(monkeypatch):
    class Microphone:
        id = 63

    calls = []

    def get_microphone(microphone_id, include_loopback):
        calls.append((microphone_id, include_loopback))
        return object()

    monkeypatch.setattr(sonicrunway.sys, "platform", "darwin")
    monkeypatch.setattr(sonicrunway.sc, "all_microphones", lambda include_loopback: [Microphone()])
    monkeypatch.setattr(sonicrunway.sc, "get_microphone", get_microphone)
    config = sonicrunway.parse_args(["--wled-ip", "192.0.2.10", "--microphone", "62"])
    sonicrunway.microphone_for(config)

    assert calls == [("62", False)]


def test_audio_sampler_weights_pending_chunks_by_size_and_reuses_latest():
    sampler = sonicrunway.AudioSampler(object(), 48000, 1024)
    sampler._pending.extend([(2.0, 10), (0.4, 1)])

    assert sampler.read_amplitude() == pytest.approx(2.4 / 11)
    assert sampler.read_amplitude() == pytest.approx(2.4 / 11)


def test_audio_sampler_close_waits_for_recorder_shutdown():
    class Recorder:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def record(self, numframes):
            import time

            time.sleep(0.005)
            return np.zeros((8, 1), dtype="float32")

    class Microphone:
        def recorder(self, samplerate, blocksize):
            return Recorder()

    sampler = sonicrunway.AudioSampler(Microphone(), 48000, 1024)
    sampler.start()
    sampler.close()

    assert not sampler._thread.is_alive()
