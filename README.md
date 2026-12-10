# SonicRunway

A small audio-reactive lighting controller inspired by the Sonic Runway installation. It reads live audio, converts amplitude into brightness, and updates an addressable LED strip through a Wi-Fi-connected WLED controller.

## Project status

Created for a **CS268 Sonic Runway project** and continued as post-class cleanup work. The repository contains the controller script and documentation only; it does not contain photos, videos, or quantitative measurements from the class demonstration.

## What it does

- Captures live microphone or loopback audio.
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

Requirements: Python 3.12 or newer. Linux audio capture uses the operating system's PulseAudio/PipeWire audio backend.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and set `WLED_IP` to the address of your WLED controller. Then list available inputs:

```bash
python sonicrunway.py --list-devices --include-loopback
```

Run the controller:

```bash
python sonicrunway.py --wled-ip <wled-ip> --microphone "<input-name-or-substring>"
```

If `--microphone` is omitted, the system default input is used. Press `Ctrl+C` to stop.

## Configuration

Command-line flags override values in `.env`. See `.env.example` for the supported environment variable names.

| Flag | Default | Meaning |
|---|---:|---|
| `--wled-ip` | required | WLED controller host or IP address |
| `--total-leds` | 300 | number of LEDs to update |
| `--color` | `255,0,255` | base RGB color |
| `--chunk` | 24 | audio backend block size in frames |
| `--sample-rate` | 48000 | requested audio sample rate |
| `--threshold` | 0.0 | float amplitude threshold from 0 to 1 |
| `--delay` | 0.05 | seconds between updates |
| `--decay-rate` | 0.9 | fraction of current brightness retained while decaying |
| `--min-brightness` | 0 | minimum mapped brightness |
| `--max-brightness` | 255 | maximum mapped brightness |
| `--include-loopback` | off | include virtual output-recording devices |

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

The automated tests cover configuration parsing, brightness mapping, decay behavior, and the WLED request payload. They do not require LED hardware or an audio device.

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
- The automated tests do not exercise real audio capture or real LED hardware.

## References

- [WLED documentation](https://kno.wled.ge/)
- [LEDFx](https://github.com/LedFx/LedFx)
- [soundcard](https://github.com/bastibe/SoundCard)
- [Voicemeeter](https://vb-audio.com/Voicemeeter/)

## License

[MIT](LICENSE)

## Contributors

Aldridge Fonseca and Gitika Rath
