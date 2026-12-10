"""Audio-reactive brightness control for a WLED LED strip."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from dataclasses import dataclass

import numpy as np
import requests
import soundcard as sc
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    wled_ip: str
    total_leds: int
    color: tuple[int, int, int]
    chunk: int
    sample_rate: int
    decay_rate: float
    threshold: float
    delay: float
    min_brightness: int
    max_brightness: int
    microphone: str | None
    include_loopback: bool
    list_devices: bool
    debug: bool


def parse_color(value: str) -> tuple[int, int, int]:
    try:
        parts = tuple(int(part.strip()) for part in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("color must be R,G,B") from exc
    if len(parts) != 3 or any(part < 0 or part > 255 for part in parts):
        raise argparse.ArgumentTypeError("color must be three integers from 0 to 255")
    return (parts[0], parts[1], parts[2])


def brightness_for_amplitude(
    amplitude: float,
    threshold: float,
    min_brightness: int,
    max_brightness: int,
) -> int:
    if amplitude < threshold:
        return 0
    return int(np.interp(amplitude, [threshold, 1.0], [min_brightness, max_brightness]))


def apply_decay(current: int, target: int, decay_rate: float) -> int:
    if target >= current:
        return target
    return max(target, int(current * decay_rate))


def list_input_devices(include_loopback: bool) -> None:
    print("Available audio input devices:")
    devices = sc.all_microphones(include_loopback=include_loopback)
    if not devices:
        print("  (none found)")
    for device in devices:
        print(f"  {device.name}  [id: {device.id}]")


def parse_args(argv: list[str] | None = None) -> Config:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wled-ip", default=os.getenv("WLED_IP", ""), help="WLED controller IP or host (or set WLED_IP)")
    parser.add_argument("--total-leds", type=int, default=int(os.getenv("TOTAL_LEDS", "300")))
    parser.add_argument("--color", type=parse_color, default=parse_color(os.getenv("LED_COLOR", "255,0,255")), help="R,G,B")
    parser.add_argument("--chunk", type=int, default=int(os.getenv("AUDIO_CHUNK", "1024")), help="audio backend block size in frames")
    parser.add_argument("--sample-rate", type=int, default=int(os.getenv("AUDIO_SAMPLE_RATE", "48000")))
    parser.add_argument("--decay-rate", type=float, default=float(os.getenv("DECAY_RATE", "0.9")))
    parser.add_argument("--threshold", type=float, default=float(os.getenv("AUDIO_THRESHOLD", "0.0")), help="float amplitude threshold, 0..1")
    parser.add_argument("--delay", type=float, default=float(os.getenv("UPDATE_DELAY", "0.05")), help="seconds between LED updates")
    parser.add_argument("--min-brightness", type=int, default=int(os.getenv("MIN_BRIGHTNESS", "0")))
    parser.add_argument("--max-brightness", type=int, default=int(os.getenv("MAX_BRIGHTNESS", "255")))
    parser.add_argument("--microphone", default=os.getenv("MICROPHONE", ""), help="exact backend id, or microphone name substring")
    parser.add_argument("--include-loopback", action="store_true", help="include virtual output-recording devices")
    parser.add_argument("--list-devices", action="store_true", help="list audio inputs and exit")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)
    config = Config(
        wled_ip=args.wled_ip,
        total_leds=args.total_leds,
        color=args.color,
        chunk=args.chunk,
        sample_rate=args.sample_rate,
        decay_rate=args.decay_rate,
        threshold=args.threshold,
        delay=args.delay,
        min_brightness=args.min_brightness,
        max_brightness=args.max_brightness,
        microphone=args.microphone or None,
        include_loopback=args.include_loopback,
        list_devices=args.list_devices,
        debug=args.debug,
    )

    if config.list_devices:
        return config
    if not config.wled_ip:
        parser.error("--wled-ip or WLED_IP is required")
    if config.total_leds < 1:
        parser.error("--total-leds must be positive")
    if config.chunk < 1:
        parser.error("--chunk must be positive")
    if not 0 <= config.min_brightness <= config.max_brightness <= 255:
        parser.error("brightness values must satisfy 0 <= min <= max <= 255")
    if not 0 <= config.decay_rate <= 1:
        parser.error("--decay-rate must be between 0 and 1")
    if config.delay < 0:
        parser.error("--delay must be non-negative")
    return config


def set_led_brightness(config: Config, brightness: int) -> None:
    url = f"http://{config.wled_ip}/json/state"
    payload = {
        "on": brightness > 0,
        "seg": [{"start": 0, "stop": config.total_leds, "col": [list(config.color)]}],
    }
    if brightness > 0:
        payload["bri"] = brightness
    try:
        response = requests.post(url, json=payload, timeout=1)
        if response.status_code == 200 and config.debug:
            print(f"Set brightness to {brightness}")
    except requests.RequestException as exc:
        print(f"Error setting brightness: {exc}")


def microphone_for(config: Config):
    if config.microphone:
        if sys.platform == "darwin" and config.microphone.isdigit():
            numeric_id = int(config.microphone)
            for microphone in sc.all_microphones(include_loopback=config.include_loopback):
                if microphone.id == numeric_id:
                    return microphone
        return sc.get_microphone(config.microphone, include_loopback=config.include_loopback)
    return sc.default_microphone()


class AudioSampler:
    def __init__(self, microphone, sample_rate: int, blocksize: int):
        self._microphone = microphone
        self._sample_rate = sample_rate
        self._blocksize = blocksize
        self._pending: list[tuple[float, int]] = []
        self._last_amplitude = 0.0
        self._error: Exception | None = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._capture, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._stop_event.set()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=2)

    def read_amplitude(self) -> float:
        with self._lock:
            if self._error is not None:
                raise RuntimeError("audio capture failed") from self._error
            if self._pending:
                total = sum(abs_sum for abs_sum, _ in self._pending)
                count = sum(count for _, count in self._pending)
                self._last_amplitude = total / count
                self._pending.clear()
            return self._last_amplitude

    def _capture(self) -> None:
        try:
            with self._microphone.recorder(samplerate=self._sample_rate, blocksize=self._blocksize) as recorder:
                while not self._stop_event.is_set():
                    data = recorder.record(None)
                    if data.size:
                        sample = (float(np.abs(data).sum()), int(data.size))
                        with self._lock:
                            self._pending.append(sample)
        except Exception as exc:
            with self._lock:
                self._error = exc


def run(config: Config) -> None:
    sampler = AudioSampler(microphone_for(config), config.sample_rate, config.chunk)
    sampler.start()
    current_brightness = 0

    try:
        while True:
            amplitude = sampler.read_amplitude()
            target_brightness = brightness_for_amplitude(
                amplitude,
                config.threshold,
                config.min_brightness,
                config.max_brightness,
            )
            current_brightness = apply_decay(
                current_brightness,
                target_brightness,
                config.decay_rate,
            )
            set_led_brightness(config, current_brightness)
            if config.debug:
                print(f"Amplitude: {amplitude:.4f}, Brightness: {current_brightness}")
            time.sleep(config.delay)
    except KeyboardInterrupt:
        print("\nExiting...")
    finally:
        sampler.close()


def main(argv: list[str] | None = None) -> int:
    config = parse_args(argv)
    if config.list_devices:
        list_input_devices(config.include_loopback)
        return 0
    run(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
