"""Audio-reactive brightness control for a WLED LED strip.

The defaults reproduce the hardware-facing behavior of the original class
project script: PyAudio capture of 24-frame mono int16 blocks at the input
device's default sample rate, a subtractive brightness decay, and a WLED
request of ``{"on": true, "bri": <brightness>}`` on every update, including
when the brightness is 0. The alternative behaviors are opt-in flags.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from dataclasses import dataclass

import numpy as np
import requests
from dotenv import load_dotenv

load_dotenv()

INT16_FULL_SCALE = 32767
DEFAULT_CHUNKS = {"pyaudio": 24, "soundcard": 1024}
SOUNDCARD_DEFAULT_SAMPLE_RATE = 48000
HTTP_TIMEOUT_SECONDS = 1


@dataclass(frozen=True)
class Config:
    wled_ip: str
    total_leds: int
    color: tuple[int, int, int]
    audio_backend: str
    chunk: int
    sample_rate: int | None
    decay_mode: str
    decay_rate: float
    threshold: float
    delay: float
    min_brightness: int
    max_brightness: int
    off_at_zero: bool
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


def _env_bool(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _env_optional_int(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    return int(value) if value else None


def brightness_for_amplitude(
    amplitude: float,
    threshold: float,
    min_brightness: int,
    max_brightness: int,
    full_scale: float = 1.0,
) -> int:
    """Map an amplitude in ``[threshold, full_scale]`` to a brightness."""
    if amplitude < threshold:
        return 0
    return int(np.interp(amplitude, [threshold, full_scale], [min_brightness, max_brightness]))


def apply_subtractive_decay(current: int, target: int, decay_rate: float, max_brightness: int) -> int:
    """Original decay: drop by ``decay_rate * max_brightness`` per update."""
    return max(0, max(current - int(decay_rate * max_brightness), target))


def apply_multiplicative_decay(current: int, target: int, decay_rate: float) -> int:
    """Opt-in decay: keep ``decay_rate`` of the current brightness per update."""
    if target >= current:
        return target
    return max(target, int(current * decay_rate))


def next_brightness(config: Config, current: int, target: int) -> int:
    if config.decay_mode == "multiply":
        return apply_multiplicative_decay(current, target, config.decay_rate)
    return apply_subtractive_decay(current, target, config.decay_rate, config.max_brightness)


def wled_payload(config: Config, brightness: int) -> dict:
    segment = [{"start": 0, "stop": config.total_leds, "col": [list(config.color)]}]
    if config.off_at_zero and brightness <= 0:
        # Omitting "bri" keeps WLED's stored brightness for the next power-on.
        return {"on": False, "seg": segment}
    return {"on": True, "bri": brightness, "seg": segment}


def set_led_brightness(config: Config, brightness: int) -> None:
    url = f"http://{config.wled_ip}/json/state"
    try:
        response = requests.post(url, json=wled_payload(config, brightness), timeout=HTTP_TIMEOUT_SECONDS)
        if response.status_code == 200 and config.debug:
            print(f"Set brightness to {brightness}")
    except requests.RequestException as exc:
        print(f"Error setting brightness: {exc}")


def parse_args(argv: list[str] | None = None) -> Config:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--wled-ip", default=os.getenv("WLED_IP", ""), help="WLED controller IP or host (or set WLED_IP)")
    parser.add_argument("--total-leds", type=int, default=int(os.getenv("TOTAL_LEDS", "300")))
    parser.add_argument("--color", type=parse_color, default=parse_color(os.getenv("LED_COLOR", "255,0,255")), help="R,G,B")
    parser.add_argument(
        "--audio-backend",
        choices=sorted(DEFAULT_CHUNKS),
        default=os.getenv("AUDIO_BACKEND", "pyaudio") or "pyaudio",
        help="audio capture library (default: pyaudio, as in the original script)",
    )
    parser.add_argument(
        "--chunk",
        type=int,
        default=_env_optional_int("AUDIO_CHUNK"),
        help="frames per audio read (default: 24 for pyaudio, 1024 for soundcard)",
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=_env_optional_int("AUDIO_SAMPLE_RATE"),
        help="audio sample rate (default: the device default for pyaudio, 48000 for soundcard)",
    )
    parser.add_argument(
        "--decay-mode",
        choices=["subtract", "multiply"],
        default=os.getenv("DECAY_MODE", "subtract") or "subtract",
        help="subtract: drop by decay-rate*max-brightness per update (original); "
        "multiply: keep decay-rate of the current brightness per update",
    )
    parser.add_argument("--decay-rate", type=float, default=float(os.getenv("DECAY_RATE", "0.9")))
    parser.add_argument(
        "--threshold",
        type=float,
        default=float(os.getenv("AUDIO_THRESHOLD", "0.0")),
        help="amplitude threshold as a fraction of full scale, 0..1",
    )
    parser.add_argument("--delay", type=float, default=float(os.getenv("UPDATE_DELAY", "0.05")), help="seconds between LED updates")
    parser.add_argument("--min-brightness", type=int, default=int(os.getenv("MIN_BRIGHTNESS", "0")))
    parser.add_argument("--max-brightness", type=int, default=int(os.getenv("MAX_BRIGHTNESS", "255")))
    parser.add_argument(
        "--off-at-zero",
        action="store_true",
        default=_env_bool("OFF_AT_ZERO"),
        help='send {"on": false} instead of {"on": true, "bri": 0} when brightness reaches 0',
    )
    parser.add_argument(
        "--microphone",
        default=os.getenv("MICROPHONE", ""),
        help="pyaudio: device index or name substring; soundcard: backend id or name substring",
    )
    parser.add_argument("--include-loopback", action="store_true", help="soundcard only: include output-recording devices")
    parser.add_argument("--list-devices", action="store_true", help="list audio inputs and exit")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)

    if args.audio_backend not in DEFAULT_CHUNKS:
        parser.error(f"--audio-backend must be one of {', '.join(sorted(DEFAULT_CHUNKS))}")
    if args.decay_mode not in {"subtract", "multiply"}:
        parser.error("--decay-mode must be subtract or multiply")

    config = Config(
        wled_ip=args.wled_ip,
        total_leds=args.total_leds,
        color=args.color,
        audio_backend=args.audio_backend,
        chunk=args.chunk if args.chunk is not None else DEFAULT_CHUNKS[args.audio_backend],
        sample_rate=args.sample_rate,
        decay_mode=args.decay_mode,
        decay_rate=args.decay_rate,
        threshold=args.threshold,
        delay=args.delay,
        min_brightness=args.min_brightness,
        max_brightness=args.max_brightness,
        off_at_zero=args.off_at_zero,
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
    if config.sample_rate is not None and config.sample_rate < 1:
        parser.error("--sample-rate must be positive")
    if not 0 <= config.min_brightness <= config.max_brightness <= 255:
        parser.error("brightness values must satisfy 0 <= min <= max <= 255")
    if not 0 <= config.decay_rate <= 1:
        parser.error("--decay-rate must be between 0 and 1")
    if not 0 <= config.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    if config.delay < 0:
        parser.error("--delay must be non-negative")
    return config


# --- PyAudio backend (default; matches the original script) -----------------


def _pyaudio():
    import pyaudio

    return pyaudio


def _pyaudio_input_devices(pa) -> list[dict]:
    devices = []
    for index in range(pa.get_device_count()):
        info = pa.get_device_info_by_index(index)
        if info.get("maxInputChannels", 1) > 0:
            devices.append(info)
    return devices


def _pyaudio_device_index(pa, microphone: str | None) -> int:
    if microphone is None:
        return int(pa.get_default_input_device_info()["index"])
    if microphone.strip().isdigit():
        return int(microphone)
    needle = microphone.lower()
    for info in _pyaudio_input_devices(pa):
        if needle in str(info["name"]).lower():
            return int(info["index"])
    raise ValueError(f"no PyAudio input device matches {microphone!r}")


class PyAudioSource:
    """Blocking reads of ``chunk`` mono int16 frames, as in the original script."""

    full_scale = INT16_FULL_SCALE

    def __init__(self, config: Config, pyaudio_module=None):
        self._config = config
        self._module = pyaudio_module
        self._pa = None
        self._stream = None
        self.sample_rate: int | None = None

    def start(self) -> None:
        module = self._module or _pyaudio()
        self._pa = module.PyAudio()
        try:
            index = _pyaudio_device_index(self._pa, self._config.microphone)
            info = self._pa.get_device_info_by_index(index)
            self.sample_rate = self._config.sample_rate or int(info["defaultSampleRate"])
            self._stream = self._pa.open(
                format=module.paInt16,
                channels=1,
                rate=self.sample_rate,
                input=True,
                frames_per_buffer=self._config.chunk,
                input_device_index=index,
            )
        except BaseException:
            self._pa.terminate()
            self._pa = None
            raise

    def read_amplitude(self) -> float:
        raw = self._stream.read(self._config.chunk, exception_on_overflow=False)
        data = np.frombuffer(raw, dtype=np.int16)
        return float(np.abs(data).mean())

    def close(self) -> None:
        if self._stream is not None:
            self._stream.stop_stream()
            self._stream.close()
            self._stream = None
        if self._pa is not None:
            self._pa.terminate()
            self._pa = None


# --- soundcard backend (opt-in) ----------------------------------------------


def _soundcard():
    import soundcard

    return soundcard


def microphone_for(config: Config, sc=None):
    sc = sc or _soundcard()
    if config.microphone:
        if sys.platform == "darwin" and config.microphone.isdigit():
            numeric_id = int(config.microphone)
            for microphone in sc.all_microphones(include_loopback=config.include_loopback):
                if microphone.id == numeric_id:
                    return microphone
        return sc.get_microphone(config.microphone, include_loopback=config.include_loopback)
    return sc.default_microphone()


class AudioSampler:
    """Background soundcard capture; reports mean |sample| since the last read."""

    full_scale = 1.0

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
        if threading.current_thread() is not self._thread and self._thread.is_alive():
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


# --- main loop ----------------------------------------------------------------


def open_audio_source(config: Config):
    if config.audio_backend == "soundcard":
        return AudioSampler(
            microphone_for(config),
            config.sample_rate or SOUNDCARD_DEFAULT_SAMPLE_RATE,
            config.chunk,
        )
    return PyAudioSource(config)


def list_input_devices(config: Config) -> None:
    print("Available audio input devices:")
    if config.audio_backend == "soundcard":
        devices = _soundcard().all_microphones(include_loopback=config.include_loopback)
        if not devices:
            print("  (none found)")
        for device in devices:
            print(f"  {device.name}  [id: {device.id}]")
        return
    pa = _pyaudio().PyAudio()
    try:
        devices = _pyaudio_input_devices(pa)
        if not devices:
            print("  (none found)")
        for info in devices:
            print(f"{info['index']}: {info['name']}")
    finally:
        pa.terminate()


def run(config: Config, source=None, max_updates: int | None = None) -> None:
    source = source if source is not None else open_audio_source(config)
    threshold = config.threshold * source.full_scale
    current_brightness = 0
    updates = 0

    source.start()
    try:
        while max_updates is None or updates < max_updates:
            amplitude = source.read_amplitude()
            target_brightness = brightness_for_amplitude(
                amplitude,
                threshold,
                config.min_brightness,
                config.max_brightness,
                source.full_scale,
            )
            current_brightness = next_brightness(config, current_brightness, target_brightness)
            set_led_brightness(config, current_brightness)
            if config.debug:
                print(f"Amplitude: {amplitude}, Brightness: {current_brightness}")
            updates += 1
            time.sleep(config.delay)
    except KeyboardInterrupt:
        print("\nExiting...")
    finally:
        source.close()


def main(argv: list[str] | None = None) -> int:
    config = parse_args(argv)
    if config.list_devices:
        list_input_devices(config)
        return 0
    run(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
