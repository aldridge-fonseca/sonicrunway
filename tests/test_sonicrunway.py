import argparse
import types

import numpy as np
import pytest
import requests

import sonicrunway
from conftest import make_fake_pyaudio


def config(*extra):
    return sonicrunway.parse_args(["--wled-ip", "192.0.2.10", *extra])


def test_parse_color_valid():
    assert sonicrunway.parse_color("255, 0, 128") == (255, 0, 128)


@pytest.mark.parametrize("value", ["", "1,2", "256,0,0", "red,0,0"])
def test_parse_color_invalid(value):
    with pytest.raises(argparse.ArgumentTypeError):
        sonicrunway.parse_color(value)


def test_defaults_match_original_hardware_behavior():
    cfg = config()
    assert cfg.audio_backend == "pyaudio"
    assert cfg.chunk == 24
    assert cfg.sample_rate is None  # use the device's default rate
    assert cfg.decay_mode == "subtract"
    assert cfg.decay_rate == 0.9
    assert cfg.off_at_zero is False
    assert (cfg.total_leds, cfg.color, cfg.min_brightness, cfg.max_brightness) == (300, (255, 0, 255), 0, 255)


def test_soundcard_backend_keeps_its_own_defaults():
    cfg = config("--audio-backend", "soundcard")
    assert cfg.chunk == 1024
    assert cfg.sample_rate is None


def test_environment_configuration(monkeypatch):
    monkeypatch.setenv("WLED_IP", "192.0.2.20")
    monkeypatch.setenv("AUDIO_CHUNK", "48")
    monkeypatch.setenv("OFF_AT_ZERO", "true")
    monkeypatch.setenv("DECAY_MODE", "multiply")
    cfg = sonicrunway.parse_args([])
    assert (cfg.wled_ip, cfg.chunk, cfg.off_at_zero, cfg.decay_mode) == ("192.0.2.20", 48, True, "multiply")


def test_invalid_environment_backend_is_rejected(monkeypatch):
    monkeypatch.setenv("AUDIO_BACKEND", "alsa")
    with pytest.raises(SystemExit):
        config()


def test_parse_args_requires_wled_ip():
    with pytest.raises(SystemExit):
        sonicrunway.parse_args([])


@pytest.mark.parametrize("flags", [["--threshold", "1.5"], ["--decay-rate", "2"], ["--chunk", "0"], ["--sample-rate", "0"]])
def test_parse_args_rejects_out_of_range(flags):
    with pytest.raises(SystemExit):
        config(*flags)


def test_brightness_for_amplitude():
    assert sonicrunway.brightness_for_amplitude(0.0, 0.0, 0, 255) == 0
    assert sonicrunway.brightness_for_amplitude(0.5, 0.0, 0, 255) == 127
    assert sonicrunway.brightness_for_amplitude(0.1, 0.2, 0, 255) == 0
    assert sonicrunway.brightness_for_amplitude(16384, 0, 0, 255, full_scale=32767) == 127


def test_subtractive_decay_matches_original_formula():
    # Original: max(0, max(current - int(DECAY_RATE * MAX_BRIGHTNESS), target))
    assert sonicrunway.apply_subtractive_decay(255, 0, 0.9, 255) == 26
    assert sonicrunway.apply_subtractive_decay(26, 0, 0.9, 255) == 0
    assert sonicrunway.apply_subtractive_decay(255, 100, 0.9, 255) == 100
    assert sonicrunway.apply_subtractive_decay(100, 150, 0.9, 255) == 150
    assert sonicrunway.apply_subtractive_decay(200, 0, 0.1, 255) == 175


def test_multiplicative_decay_is_opt_in():
    assert sonicrunway.apply_multiplicative_decay(255, 100, 0.9) == 229
    assert sonicrunway.apply_multiplicative_decay(100, 150, 0.9) == 150
    assert sonicrunway.apply_multiplicative_decay(10, 0, 0.1) == 1
    assert sonicrunway.next_brightness(config(), 255, 0) == 26
    assert sonicrunway.next_brightness(config("--decay-mode", "multiply"), 255, 0) == 229


def test_payload_at_zero_keeps_original_command_by_default():
    assert sonicrunway.wled_payload(config("--color", "1,2,3"), 0) == {
        "on": True,
        "bri": 0,
        "seg": [{"start": 0, "stop": 300, "col": [[1, 2, 3]]}],
    }


def test_off_at_zero_is_opt_in():
    cfg = config("--off-at-zero")
    assert sonicrunway.wled_payload(cfg, 0) == {"on": False, "seg": [{"start": 0, "stop": 300, "col": [[255, 0, 255]]}]}
    assert sonicrunway.wled_payload(cfg, 5)["bri"] == 5


def test_set_led_brightness_posts_wled_payload(wled):
    sonicrunway.set_led_brightness(config("--color", "1,2,3", "--total-leds", "60"), 42)

    assert len(wled.requests) == 1
    request = wled.requests[0]
    assert (request["method"], request["url"], request["timeout"]) == ("POST", "http://192.0.2.10/json/state", 1)
    assert request["json"] == {"on": True, "bri": 42, "seg": [{"start": 0, "stop": 60, "col": [[1, 2, 3]]}]}


def test_wled_errors_are_reported_and_do_not_stop_the_loop(monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise requests.ConnectionError("unreachable")

    monkeypatch.setattr(sonicrunway.requests, "post", fail)
    sonicrunway.set_led_brightness(config(), 10)
    assert "Error setting brightness: unreachable" in capsys.readouterr().out


def test_pyaudio_device_selection_by_index_name_and_default():
    pa = make_fake_pyaudio([]).PyAudio()
    assert sonicrunway._pyaudio_device_index(pa, None) == 1
    assert sonicrunway._pyaudio_device_index(pa, "2") == 2
    assert sonicrunway._pyaudio_device_index(pa, "loopback") == 2
    with pytest.raises(ValueError):
        sonicrunway._pyaudio_device_index(pa, "speakers")  # output-only device


def test_pyaudio_source_respects_sample_rate_override_and_cleans_up():
    fake = make_fake_pyaudio([[1000] * 24])
    source = sonicrunway.PyAudioSource(config("--sample-rate", "16000", "--microphone", "2"), fake)
    source.start()
    assert source.read_amplitude() == 1000.0
    source.close()
    instance = fake.instances[0]
    assert instance.opened[0]["rate"] == 16000
    assert instance.opened[0]["input_device_index"] == 2
    assert instance.streams[0].closed and instance.terminated


def test_pyaudio_source_terminates_when_device_is_missing():
    fake = make_fake_pyaudio([])
    source = sonicrunway.PyAudioSource(config("--microphone", "nonexistent"), fake)
    with pytest.raises(ValueError):
        source.start()
    assert fake.instances[0].terminated


def test_run_with_soundcard_style_source_uses_float_scale(monkeypatch, wled):
    class Source:
        full_scale = 1.0

        def __init__(self, amplitudes):
            self.amplitudes = list(amplitudes)
            self.closed = False

        def start(self):
            pass

        def read_amplitude(self):
            return self.amplitudes.pop(0)

        def close(self):
            self.closed = True

    monkeypatch.setattr(sonicrunway.time, "sleep", lambda seconds: None)
    source = Source([0.5, 0.1, 0.0])
    sonicrunway.run(config("--threshold", "0.2", "--delay", "0"), source, max_updates=3)

    assert [r["json"]["bri"] for r in wled.requests] == [95, 0, 0]
    assert source.closed


def test_numeric_microphone_id_matches_macos_backend_id(monkeypatch):
    class Microphone:
        id = 62

    microphone = Microphone()
    sc = types.SimpleNamespace(all_microphones=lambda include_loopback: [microphone])
    monkeypatch.setattr(sonicrunway.sys, "platform", "darwin")

    assert sonicrunway.microphone_for(config("--microphone", "62"), sc) is microphone


def test_numeric_microphone_name_falls_back_to_name_search_on_macos(monkeypatch):
    class Microphone:
        id = 63

    calls = []

    def get_microphone(microphone_id, include_loopback):
        calls.append((microphone_id, include_loopback))
        return object()

    sc = types.SimpleNamespace(all_microphones=lambda include_loopback: [Microphone()], get_microphone=get_microphone)
    monkeypatch.setattr(sonicrunway.sys, "platform", "darwin")
    sonicrunway.microphone_for(config("--microphone", "62"), sc)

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


def test_audio_sampler_surfaces_capture_errors():
    class Microphone:
        def recorder(self, samplerate, blocksize):
            raise OSError("device unplugged")

    sampler = sonicrunway.AudioSampler(Microphone(), 48000, 1024)
    sampler.start()
    sampler._thread.join(timeout=2)
    with pytest.raises(RuntimeError):
        sampler.read_amplitude()
