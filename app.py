#!/usr/bin/env python3
"""
ICOM 7300 Web-etäkäyttö — backend
- Hamlib-protokolla suoraan /dev/ttyUSB0 (ei tarvitse rigctld-prosessia)
- Flask + Socket.IO
- Audio: PCM2901 USB-audio arecord → kevyt 8 kHz mono PCM → WebSocket
"""
import socket
import serial
import time
import threading
import subprocess
import os
import struct
from flask import Flask, render_template, Response, request
from flask_socketio import SocketIO
from queue import Queue, Empty
import json
import base64

# --- Asetukset ---
SERIAL_PORT = "/dev/ttyUSB0"
SERIAL_BAUD = 4800
AUDIO_DEV = "plughw:1,0"
AUDIO_RATE = 8000
AUDIO_CH = 1

RIG_ADDR = 0x94
CTRL_ADDR = 0xE0

# --- Hamlib direct CI-V ---
class IC7300:
    def __init__(self, port=SERIAL_PORT, baud=SERIAL_BAUD):
        self.ser = serial.Serial(port, baud, 8, 'N', 1, timeout=0.6)
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()
        self.lock = threading.Lock()

    def _send_recv(self, cmd_bytes, expect_response=True):
        with self.lock:
            self.ser.reset_input_buffer()
            self.ser.reset_output_buffer()
            self.ser.write(cmd_bytes)
            if not expect_response:
                return b''
            time.sleep(0.15)
            return self.ser.read(64)

    def _bcd_encode(self, hz):
        out = []
        n = hz
        for _ in range(5):
            b = (n % 100) // 10 << 4 | (n % 10)
            out.append(b)
            n //= 100
        return bytes(out)

    def _bcd_decode(self, bcd):
        hz = 0
        for k, b in enumerate(bcd):
            hz += ((b >> 4) * 10 + (b & 0xF)) * (10 ** (2*k))
        return hz

    def _level_encode(self, level):
        """Encode IC-7300 0-255 level values as two BCD bytes: 0 -> 00 00, 255 -> 02 55."""
        level = max(0, min(255, int(level)))
        return bytes([
            ((level // 100) << 4) | ((level // 10) % 10),
            (((level % 100) // 10) << 4) | (level % 10),
        ])

    def _level_decode(self, data):
        """Decode IC-7300 two-byte BCD level values returned by command 0x14."""
        if len(data) < 2:
            return None
        return ((data[0] >> 4) * 1000 + (data[0] & 0xF) * 100 +
                (data[1] >> 4) * 10 + (data[1] & 0xF))

    def _get_level(self, subcmd):
        d = self._send_recv(bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x14, subcmd, 0xFD]))
        target = bytes([0xFE, 0xFE, CTRL_ADDR, RIG_ADDR, 0x14, subcmd])
        i = d.find(target)
        if i < 0:
            return None
        return self._level_decode(d[i+6:i+8])

    def _set_level(self, subcmd, level):
        encoded = self._level_encode(level)
        cmd = bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x14, subcmd]) + encoded + bytes([0xFD])
        self._send_recv(cmd, expect_response=False)
        return self._get_level(subcmd)

    def get_freq(self):
        d = self._send_recv(bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x03, 0xFD]))
        target = bytes([0xFE, 0xFE, CTRL_ADDR, RIG_ADDR, 0x03])
        i = d.find(target)
        if i < 0:
            return None
        bcd = d[i+5:i+10]
        return self._bcd_decode(bcd)

    def get_mode(self):
        """Palauttaa (mode_str, passband_hz)"""
        d = self._send_recv(bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x04, 0xFD]))
        target = bytes([0xFE, 0xFE, CTRL_ADDR, RIG_ADDR, 0x04])
        i = d.find(target)
        if i < 0:
            return None, None
        # IC-7300 CI-V response for command 0x04 is:
        #   FE FE E0 94 04 <mode> <filter> FD
        # The old code read these bytes in reverse order, so LSB (0x00) + FIL1 (0x01)
        # was displayed as USB because the filter byte 0x01 was treated as the mode.
        mode = d[i+5]
        filt = d[i+6] if len(d) > i+6 else None
        modes = {0:'LSB', 1:'USB', 2:'AM', 3:'CW', 4:'RTTY',
                 5:'FM', 6:'WFM', 7:'CW-R', 8:'RTTY-R', 0x0A:'DATA', 0x0B:'DATA-R'}
        # ICOM 7300 filters: 1=FIL1, 2=FIL2, 3=FIL3. These are not direct Hz values,
        # so return the selected filter number instead of pretending it is bandwidth Hz.
        passbands = {0x01: 'FIL1', 0x02: 'FIL2', 0x03: 'FIL3'}
        return modes.get(mode, f'0x{mode:02X}'), passbands.get(filt, None)

    def set_freq(self, hz):
        bcd = self._bcd_encode(hz)
        cmd = bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x05]) + bcd + bytes([0xFD])
        self._send_recv(cmd, expect_response=False)

    def set_mode(self, mode_str, passband=2400):
        mode_codes = {'LSB': 0x00, 'USB': 0x01, 'AM': 0x02, 'CW': 0x03,
                      'RTTY': 0x04, 'FM': 0x05, 'CW-R': 0x07,
                      'DATA': 0x0A, 'DATA-R': 0x0B}
        mode = mode_codes.get(mode_str)
        if mode is None:
            return False
        # ICOM 7300 CI-V "set mode" -komento:
        # FE FE 94 E0 06 <mode> <filtteri> FD
        # TÄRKEÄÄ: filtteri 0x00 SEKOITTAA radion CI-V-tilan ja nollaa taajuuden!
        # Käytä aina filtteri 0x01 (FIL1, leveä) - vahvistettu toimivaksi.
        # Filttterit: 0x01=FIL1 (leveä), 0x02=FIL2 (keski), 0x03=FIL3 (kapea)
        filtteri = 0x01
        cmd = bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x06, mode, filtteri, 0xFD])
        self._send_recv(cmd, expect_response=False)
        return True

    def set_ptt(self, on):
        """PTT päälle/pois (TX/RX). CI-V cmd 0x1C, data 0x00=RX, 0x01=TX"""
        state = 0x01 if on else 0x00
        cmd = bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x1C, 0x00, state, 0xFD])
        self._send_recv(cmd, expect_response=False)
        # Vahvista lukemalla PTT-tila
        return self.get_ptt() == on

    def get_ptt(self):
        """Palauttaa PTT-tilan: True=TX, False=RX"""
        d = self._send_recv(bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x1C, 0x00, 0xFD]))
        target = bytes([0xFE, 0xFE, CTRL_ADDR, RIG_ADDR, 0x1C, 0x00])
        i = d.find(target)
        if i < 0:
            return None
        return d[i+6] == 0x01

    def get_smeter(self):
        """ICOM 7300 S-meter: cmd 0x15 0x02 (read S-meter). Palauttaa 0-255"""
        d = self._send_recv(bytes([0xFE, 0xFE, RIG_ADDR, CTRL_ADDR, 0x15, 0x02, 0xFD]))
        target = bytes([0xFE, 0xFE, CTRL_ADDR, RIG_ADDR, 0x15, 0x02])
        i = d.find(target)
        if i < 0:
            return None
        # Vastaus: FE FE E0 94 15 02 <level> FD
        # level 0-255: 0=S0, ~80=S9, 120=S9+20, 200=S9+40 jne.
        return d[i+6]

    def get_rf_power(self):
        """Read RF/TX power setting 0-255. This does not transmit."""
        return self._get_level(0x0A)

    def set_rf_power(self, level):
        """Set RF/TX power setting 0-255. Safe setting change only; does not key PTT."""
        return self._set_level(0x0A, level)

    def get_af_gain(self):
        """Read radio AF gain (volume) 0-255."""
        return self._get_level(0x01)

    def set_af_gain(self, level):
        """Set radio AF gain 0-255."""
        return self._set_level(0x01, level)

    def get_rf_gain(self):
        """Read RF gain 0-255."""
        return self._get_level(0x02)

    def set_rf_gain(self, level):
        """Set RF gain 0-255."""
        return self._set_level(0x02, level)

    def get_sql(self):
        """Read squelch level 0-255."""
        return self._get_level(0x03)

    def set_sql(self, level):
        """Set squelch level 0-255."""
        return self._set_level(0x03, level)

# --- Audio stream ---
# Käytetään raakaa PCM S16_LE 8kHz mono -streamia, selaimessa muunnetaan Float32Arrayksi.
# arecord stdout:iin → putki → jaetaan paloiksi → websocketille.
# Radioamatööripuheelle 8 kHz mono riittää hyvin ja vähentää Pi B+:n kuormaa.

def audio_chunks(chunk_size=8192):
    """Generator: arecord PCM stdout, chunk_size tavua kerrallaan"""
    cmd = [
        'arecord', '-D', AUDIO_DEV, '-f', 'S16_LE',
        '-r', str(AUDIO_RATE), '-c', str(AUDIO_CH),
        '-t', 'raw',
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0)
    try:
        while True:
            data = proc.stdout.read(chunk_size)
            if not data:
                break
            yield data
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

# --- Flask-sovellus ---
app = Flask(__name__, template_folder='templates', static_folder='static')
app.config['SECRET_KEY'] = 'icom7300-webui'
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

rig = IC7300()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/status')
def api_status():
    freq = rig.get_freq()
    mode, pb = rig.get_mode()
    return {'freq': freq, 'mode': mode, 'passband': pb, 'rig': 'IC-7300'}

@socketio.on('set_freq')
def on_set_freq(json):
    hz = int(json['hz'])
    rig.set_freq(hz)
    freq = rig.get_freq()
    return {'ok': True, 'freq': freq}

@socketio.on('set_mode')
def on_set_mode(json):
    mode = json['mode']
    pb = int(json.get('passband', 2400))
    ok = rig.set_mode(mode, pb)
    mode_r, pb_r = rig.get_mode()
    return {'ok': ok, 'mode': mode_r, 'passband': pb_r}

@socketio.on('set_ptt')
def on_set_ptt(json):
    """PTT päälle/pois. VAIN LÄHETYSKÄYTTÖÖN — tarkista dummy load!"""
    on = bool(json.get('on', False))
    ok = rig.set_ptt(on)
    return {'ok': ok, 'ptt': rig.get_ptt()}

@socketio.on('get_ptt')
def on_get_ptt(json=None):
    return {'ptt': rig.get_ptt()}

@socketio.on('get_smeter')
def on_get_smeter(json=None):
    level = rig.get_smeter()
    return {'level': level}

# --- Audio gain (USB PCM2901 + radio AF) ---
def _alsa_get(card=1):
    """Lue USB-äänikortin PCM-taso"""
    try:
        out = subprocess.run(['amixer', '-c', str(card), 'get', 'PCM'],
                            capture_output=True, text=True, timeout=3)
        # Etsi "Front Left: Playback 108 [84%]" tms
        import re
        m = re.search(r'\[(\d+)%\]', out.stdout)
        return int(m.group(1)) if m else None
    except Exception as e:
        print(f"ALSA get error: {e}")
        return None

def _alsa_set(percent, card=1):
    """Aseta USB-äänikortin PCM-taso"""
    try:
        subprocess.run(['amixer', '-c', str(card), 'set', 'PCM', f'{percent}%'],
                      capture_output=True, text=True, timeout=3)
        return percent
    except Exception as e:
        print(f"ALSA set error: {e}")
        return None

@socketio.on('get_volume')
def on_get_volume(json=None):
    return {
        'alsa': _alsa_get(),
        'af': rig.get_af_gain(),
        'rf': rig.get_rf_gain(),
        'sql': rig.get_sql(),
    }

@socketio.on('set_volume')
def on_set_volume(json):
    """Set receiver/audio levels. 'target' selects: alsa, af, rf, sql."""
    target = json.get('target', 'alsa')
    value = int(json.get('value', 0))
    if target == 'alsa':
        new = _alsa_set(value)
        return {'ok': new is not None, 'alsa': _alsa_get()}
    elif target == 'af':
        new = rig.set_af_gain(value)
        return {'ok': new is not None, 'af': new}
    elif target == 'rf':
        new = rig.set_rf_gain(value)
        return {'ok': new is not None, 'rf': new}
    elif target == 'sql':
        new = rig.set_sql(value)
        return {'ok': new is not None, 'sql': new}
    return {'ok': False, 'msg': f'unknown target: {target}'}

@socketio.on('get_tx_power')
def on_get_tx_power(json=None):
    return {'power': rig.get_rf_power()}

@socketio.on('set_tx_power')
def on_set_tx_power(json):
    # This only changes the radio power setting; it does not enable PTT/transmit.
    value = int(json.get('value', 0))
    new = rig.set_rf_power(value)
    return {'ok': new is not None, 'power': new}

@socketio.on('connect')
def on_connect():
    print('Web client connected')

@socketio.on('disconnect')
def on_disconnect():
    print('Web client disconnected')
    # Vapauta audio-lista
    audio_listeners.discard(getattr(request, 'sid', None))

# WebSocket audio endpoint
# Toteutetaan audio Socket.IO:n kautta 'audio_chunk' eventtinä.

audio_listeners = set()

def _get_sid():
    return getattr(request, 'sid', None)

@socketio.on('start_audio')
def on_start_audio():
    """Käynnistä PCM-audio-stream tälle clientille"""
    sid = _get_sid()
    if sid is None or sid in audio_listeners:
        return
    audio_listeners.add(sid)

    def stream():
        try:
            for chunk in audio_chunks(8192):
                if sid not in audio_listeners:
                    break
                socketio.emit('audio_chunk', chunk, to=sid)
        except Exception as e:
            print(f"Audio stream error: {e}")
        finally:
            audio_listeners.discard(sid)
            socketio.emit('audio_stop', to=sid)

    socketio.start_background_task(stream)

@socketio.on('stop_audio')
def on_stop_audio():
    audio_listeners.discard(_get_sid())

# --- TX-audio ---
# Selaimen mikrofoni → Socket.IO → Python → aplay → PCM2901
# TÄRKEÄÄ: vaatii dummy loadin tai oikean antennin, ja luvan PTT:lle.

tx_audio_proc = None
tx_audio_lock = threading.Lock()

@socketio.on('start_tx_audio')
def on_start_tx_audio():
    """Käynnistä TX-audio: aplay → PCM2901. Vaatii PTT päällä!"""
    global tx_audio_proc
    with tx_audio_lock:
        if tx_audio_proc and tx_audio_proc.poll() is None:
            return {'ok': True, 'msg': 'already running'}
        # aplay odottaa S16_LE 8kHz mono stdin:stä
        tx_audio_proc = subprocess.Popen(
            ['aplay', '-D', AUDIO_DEV, '-f', 'S16_LE', '-r', str(AUDIO_RATE), '-c', str(AUDIO_CH), '-t', 'raw'],
            stdin=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0
        )
        return {'ok': True, 'msg': 'aplay started'}

@socketio.on('tx_audio_chunk')
def on_tx_audio_chunk(data):
    """Vastaanota PCM S16_LE mono -chunk selaimesta, välitä aplay:lle"""
    global tx_audio_proc
    with tx_audio_lock:
        if not tx_audio_proc or tx_audio_proc.poll() is not None or not tx_audio_proc.stdin:
            return
        try:
            tx_audio_proc.stdin.write(data)
            tx_audio_proc.stdin.flush()
        except (BrokenPipeError, OSError):
            tx_audio_proc = None
        except Exception as e:
            print(f"TX-audio virhe: {e}")
            tx_audio_proc = None

@socketio.on('stop_tx_audio')
def on_stop_tx_audio():
    """Pysäytä TX-audio"""
    global tx_audio_proc
    with tx_audio_lock:
        if tx_audio_proc and tx_audio_proc.poll() is None:
            try:
                tx_audio_proc.stdin.close()
                tx_audio_proc.terminate()
                tx_audio_proc.wait(timeout=2)
            except Exception:
                tx_audio_proc.kill()
            tx_audio_proc = None
        return {'ok': True}

if __name__ == '__main__':
    print(f"ICOM 7300 Web-UI")
    print(f"  Radio: {SERIAL_PORT} @ {SERIAL_BAUD}")
    print(f"  Audio: {AUDIO_DEV} @ {AUDIO_RATE}Hz x{AUDIO_CH}")
    print(f"  Open:  http://0.0.0.0:5000")
    socketio.run(app, host='0.0.0.0', port=5000, debug=False, allow_unsafe_werkzeug=True)
