# SonicRunway

A small audio-reactive lighting controller inspired by the Sonic Runway installation. It reads live audio, converts amplitude into brightness, and updates an addressable LED strip through a Wi-Fi-connected WLED controller.

## Project status

Created for a **CS268 Sonic Runway project** and continued as post-class cleanup work. The repository contains the controller script and documentation only; it does not contain photos, videos, or quantitative measurements from the class demonstration.

## What it does

- Captures live microphone audio (or loopback audio with the optional soundcard backend).
- Computes mean audio amplitude for each small block of samples.
- Maps amplitude to LED brightness and applies a configurable decay.
- Sends brightness and color updates to WLED's JSON HTTP API.
- Lets the user configure the LED count, color, update delay, threshold, decay, sample rate, and input device.

## Hardware

- NodeMCU/ESP8266 or another controller supported by WLED
- WS2812B-compatible addressable LED strip
- 5V power supply sized for the strip
- Microphone, or virtual/loopback audio input

Wire and power the LED strip according to the [WLED documentation](https://kno.wled.ge/). LED strips can draw significant current; do not power a large strip only from the microcontroller's USB connection.

## Quick start

Requirements: Python 3.12 or newer. Audio is captured with [PyAudio](https://people.csail.mit.edu/hubert/pyaudio/), as in the original script; on Linux, installing it needs the PortAudio development package (for example `portaudio19-dev`).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and set `WLED_IP` to the address of your WLED controller. Then list available inputs:

```bash
python sonicrunway.py --list-devices
```

Run the controller:

```bash
python sonicrunway.py --wled-ip <wled-ip> --microphone "<device-index-or-name-substring>"
```

If `--microphone` is omitted, the system default input is used. Press `Ctrl+C` to stop.

### Optional soundcard backend

The [soundcard](https://github.com/bastibe/SoundCard) library can be used instead of PyAudio. It reads audio on a background thread and can record loopback (output) devices on some systems:

```bash
pip install -r requirements-soundcard.txt
python sonicrunway.py --audio-backend soundcard --list-devices --include-loopback
python sonicrunway.py --audio-backend soundcard --wled-ip <wled-ip> --microphone "<input-name-or-substring>"
```

## Configuration

Command-line flags override values in `.env`. See `.env.example` for the supported environment variable names.

| Flag | Default | Meaning |
|---|---:|---|
| `--wled-ip` | required | WLED controller host or IP address |
| `--total-leds` | 300 | number of LEDs to update |
| `--color` | `255,0,255` | base RGB color |
| `--audio-backend` | `pyaudio` | `pyaudio` (original) or `soundcard` |
| `--microphone` | system default | PyAudio device index or name substring (soundcard: id or name substring) |
| `--chunk` | 24 (`soundcard`: 1024) | audio frames per read |
| `--sample-rate` | device default (`soundcard`: 48000) | audio sample rate |
| `--threshold` | 0.0 | amplitude threshold as a fraction of full scale, 0 to 1 |
| `--delay` | 0.05 | seconds between updates |
| `--decay-mode` | `subtract` | `subtract`: brightness drops by `decay-rate × max-brightness` per update (original); `multiply`: keeps `decay-rate` of the current brightness per update |
| `--decay-rate` | 0.9 | decay amount used by `--decay-mode` |
| `--min-brightness` | 0 | minimum mapped brightness |
| `--max-brightness` | 255 | maximum mapped brightness |
| `--off-at-zero` | off | at brightness 0, send `{"on": false}` instead of the original `{"on": true, "bri": 0}` |
| `--include-loopback` | off | soundcard only: include virtual output-recording devices |

The defaults keep the original script's hardware-facing behavior: PyAudio reads of 24 mono 16-bit frames at the device's default rate, subtractive decay, and `{"on": true, "bri": N}` sent to WLED on every update.

## How it works

```text
audio input → amplitude analysis → brightness target → decay smoothing → WLED JSON API → LED strip
```

The controller is intentionally simple: it maps overall loudness to brightness. It does not perform frequency-bin analysis or beat detection.

## Alternative: LEDFx

For a fuller visualization system, the original project documentation also used [LEDFx](https://github.com/LedFx/LedFx):

1. Install LEDFx.
2. Route system or microphone audio to LEDFx (for example with Voicemeeter on Windows).
3. Add the WLED device in LEDFx using the controller's IP address.
4. Choose a visualization and adjust its brightness, speed, and intensity.

That path does not use `sonicrunway.py`.

## Tests

The automated tests run offline. They replay simulated 16-bit audio through a stand-in for PyAudio and capture the HTTP requests that would be sent to WLED, without opening a network connection. `tests/test_regression.py` runs the original script (kept unchanged in `tests/sonicrunway_original.py`) and the current one on the same input, and checks that the default WLED requests and audio-stream settings are identical. They do not require LED hardware or an audio device.

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Results and limitations

No quantitative latency, power, brightness, or synchronization measurements are recorded in this repository.

Current limitations:

- Requires physical WLED/LED hardware for an end-to-end run.
- Maps only overall amplitude to brightness; it is not a spectrum visualizer.
- Network and WLED update latency are not measured or compensated for.
- Audio device naming and loopback support depend on the operating system.
- The automated tests do not exercise real audio capture or real LED hardware, and the cleaned-up script has not yet been re-tested on the physical installation.

## References

- [WLED documentation](https://kno.wled.ge/)
- [LEDFx](https://github.com/LedFx/LedFx)
- [soundcard](https://github.com/bastibe/SoundCard)
- [Voicemeeter](https://vb-audio.com/Voicemeeter/)

## **Contributors**

1. **Aldridge Fonseca**
2. **Gitika Rath**
