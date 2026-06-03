# ICOM IC-7300 Web Remote

A lightweight web interface for remotely controlling and listening to an ICOM IC-7300 transceiver from a Raspberry Pi.

The application is intentionally simple and low overhead because it is designed to run on older Raspberry Pi hardware. It provides browser-based frequency/mode control, RX audio streaming, receiver level controls, and guarded TX/PTT controls.

![ICOM IC-7300 Web Remote screenshot](docs/screenshot.jpg)

## Features

- Live frequency and mode display
- Operator-entered frequency in MHz
- Operator-selected mode:
  - LSB
  - USB
  - CW
  - AM
  - FM
  - DATA
- RX audio streaming to the browser
- Low-bandwidth 8 kHz mono PCM audio for radio voice
- Browser-side listening volume control
- RX spectrum and waterfall display
- S-meter style audio level display
- Radio controls through ICOM CI-V:
  - AF gain
  - RF gain
  - Squelch
  - RF/TX power setting
- PTT control with browser confirmation
- Optional browser microphone TX audio path
- Small stdlib-based UI contract tests

## Safety notes

**Do not transmit without a suitable antenna or dummy load.**

The web UI contains a PTT button and optional browser microphone TX audio. Pressing PTT can key the transmitter. The TX power slider only changes the radio RF power setting and does not key PTT by itself, but the operator is responsible for safe radio operation.

This project does not bypass normal amateur radio requirements. Use only frequencies, modes, and power levels permitted by your license and local regulations.

## Hardware used

Current deployment target:

- Raspberry Pi Model B Plus Rev 1.2
- ICOM IC-7300
- CI-V serial connection on `/dev/ttyUSB0`
- USB audio device `plughw:1,0`
- Web UI served on port `5000`

The application may also work on newer Raspberry Pi models with minimal changes.

## Audio format

RX/TX audio is currently configured as:

```text
8000 Hz
mono
S16_LE raw PCM
ALSA device: plughw:1,0
```

This is intentionally not hi-fi audio. It is optimized for radio voice and for reducing CPU/network load on older Raspberry Pi hardware.

Approximate raw audio bandwidth:

```text
8000 samples/s × 16 bit × mono = 128 kbit/s ≈ 16 kB/s
```

The audio is not Opus/MP3/AAC compressed; it is raw PCM over Socket.IO.

## Installation

Install Python dependencies and system tools appropriate for your Raspberry Pi. At minimum the application expects:

- Python 3
- Flask
- Flask-SocketIO
- pyserial
- ALSA tools: `arecord`, `aplay`, `amixer`

Example package installation may vary by OS image:

```bash
sudo apt update
sudo apt install -y python3 python3-pip alsa-utils
python3 -m pip install flask flask-socketio pyserial python-socketio
```

If the system Python is externally managed, use a virtual environment instead:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install flask flask-socketio pyserial python-socketio
```

## Configuration

Main configuration constants are in `app.py`:

```python
SERIAL_PORT = '/dev/ttyUSB0'
SERIAL_BAUD = 4800
AUDIO_DEV = 'plughw:1,0'
AUDIO_RATE = 8000
AUDIO_CH = 1
```

Adjust these if your CI-V serial device or USB audio device uses a different path.

## Running

From the project directory:

```bash
python3 app.py
```

Open the UI in a browser:

```text
http://<raspberry-pi-ip>:5000
```

Current deployment example:

```text
http://192.168.1.113:5000
```

## Tests

The project includes lightweight tests that do not require pytest:

```bash
python3 -m unittest tests.test_ui_contract -v
```

The tests verify the main UI contract:

- English control labels exist
- custom frequency and mode controls exist
- fixed quick preset buttons are not present
- TX power control exists
- backend TX power handlers exist

## Git workflow

This directory is a git repository. Useful commands:

```bash
git status
git log --oneline --decorate -5
```

Commit changes after testing:

```bash
git add app.py templates/index.html tests/test_ui_contract.py README.md
git commit -m "feat: describe change"
```

## Current limitations

- Audio is raw PCM, not a compressed codec.
- Socket.IO may fall back to HTTP polling depending on the Flask/Werkzeug runtime.
- TX audio should only be tested with a proper antenna or dummy load.
- The web UI is intended for trusted local network use, not direct exposure to the public internet.

## Security

Do not expose this service directly to the internet without adding authentication, TLS, and network restrictions. A public unauthenticated PTT-capable radio control interface is unsafe.

Recommended deployment is on a trusted LAN or behind a VPN.

## License

No license file is currently included. Add a license before publishing publicly on GitHub.
