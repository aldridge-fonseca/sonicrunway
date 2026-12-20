"""Offline test doubles: simulated audio input and a mocked WLED HTTP endpoint.

Nothing here opens an audio device or a network connection.
"""

from __future__ import annotations

import json
import socket
import types

import numpy as np
import pytest
import requests

ENV_VARS = (
    "WLED_IP", "TOTAL_LEDS", "LED_COLOR", "AUDIO_BACKEND", "AUDIO_CHUNK", "AUDIO_SAMPLE_RATE",
    "DECAY_MODE", "DECAY_RATE", "AUDIO_THRESHOLD", "UPDATE_DELAY", "MIN_BRIGHTNESS",
    "MAX_BRIGHTNESS", "OFF_AT_ZERO", "MICROPHONE",
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Isolate tests from the caller's environment and forbid real sockets."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


class FakeStream:
    def __init__(self, blocks):
        self._blocks = list(blocks)
        self.reads = []
        self.stopped = False
        self.closed = False

    def read(self, num_frames, exception_on_overflow=True):
        self.reads.append((num_frames, exception_on_overflow))
        if not self._blocks:
            # Stands in for the user pressing Ctrl+C once the simulated input ends.
            raise KeyboardInterrupt
        block = self._blocks.pop(0)
        assert len(block) == num_frames
        return np.asarray(block, dtype="<i2").tobytes()

    def stop_stream(self):
        self.stopped = True

    def close(self):
        self.closed = True


DEVICES = [
    {"index": 0, "name": "Built-in Speakers", "maxInputChannels": 0, "defaultSampleRate": 48000.0},
    {"index": 1, "name": "USB Microphone", "maxInputChannels": 1, "defaultSampleRate": 44100.0},
    {"index": 2, "name": "Stereo Mix (Loopback)", "maxInputChannels": 2, "defaultSampleRate": 48000.0},
]


def make_fake_pyaudio(blocks, devices=DEVICES, default_index=1):
    """Build a stand-in for the ``pyaudio`` module that replays ``blocks``."""
    module = types.ModuleType("pyaudio")
    module.paInt16 = 8
    module.instances = []

    class PyAudio:
        def __init__(self):
            self.opened = []
            self.streams = []
            self.terminated = False
            module.instances.append(self)

        def get_device_count(self):
            return len(devices)

        def get_device_info_by_index(self, index):
            return dict(devices[index])

        def get_default_input_device_info(self):
            return dict(devices[default_index])

        def open(self, **kwargs):
            self.opened.append(kwargs)
            stream = FakeStream(blocks)
            self.streams.append(stream)
            return stream

        def terminate(self):
            self.terminated = True

    module.PyAudio = PyAudio
    return module


def simulated_audio(sample_rate=44100, chunk=24, seed=268):
    """Deterministic int16 test signal split into ``chunk``-frame blocks.

    Covers silence, quiet/loud tones, clipping (including -32768), noise,
    short percussive bursts and a fade-out, so brightness rises, saturates
    and decays several times.
    """
    rng = np.random.default_rng(seed)
    t = np.arange(int(sample_rate * 0.05)) / sample_rate
    tone = np.sin(2 * np.pi * 440 * t)
    parts = [
        np.zeros(chunk * 10),
        0.05 * tone,
        np.zeros(chunk * 6),
        0.5 * tone,
        1.0 * tone,
        np.clip(2.0 * tone, -1.0, 1.0),
        np.full(chunk * 2, -1.0),
        np.zeros(chunk * 4),
        0.3 * rng.standard_normal(chunk * 20),
    ]
    for _ in range(4):  # percussive hits with silence between them
        parts.append(0.9 * rng.standard_normal(chunk) * np.exp(-np.arange(chunk) / 6))
        parts.append(np.zeros(chunk * 3))
    parts.append(np.linspace(0.8, 0.0, chunk * 30) * np.sin(np.arange(chunk * 30) * 0.3))
    signal = np.concatenate(parts)
    pcm = np.where(signal <= -1.0, -32768, np.round(np.clip(signal, -1.0, 1.0) * 32767)).astype(np.int16)
    usable = len(pcm) - len(pcm) % chunk
    return [pcm[i:i + chunk] for i in range(0, usable, chunk)]


class WledRecorder:
    """Mocks the HTTP layer below ``requests`` and records what WLED would receive."""

    def __init__(self, status_code=200):
        self.requests = []
        self.status_code = status_code

    def send(self, adapter, request, **kwargs):
        self.requests.append({
            "method": request.method,
            "url": request.url,
            "headers": dict(request.headers),
            "json": json.loads(request.body),
            "timeout": kwargs.get("timeout"),
        })
        response = requests.Response()
        response.status_code = self.status_code
        response._content = b'{"success":true}'
        response.url = request.url
        response.request = request
        return response


@pytest.fixture
def wled(monkeypatch):
    recorder = WledRecorder()

    def send(adapter, request, **kwargs):
        return recorder.send(adapter, request, **kwargs)

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    return recorder
