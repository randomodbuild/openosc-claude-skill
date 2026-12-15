#!/usr/bin/env python3
"""openosc - command-line control of a ZOYI ZT703S/ZT706S running OpenOSC firmware.

Talks SCPI over Wi-Fi (ESP32 Wireless Module, raw TCP port 5025) or USB CDC serial.
Standard library only (Python 3.8+). Run `openosc.py -h` or `openosc.py <command> -h`.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import glob
import gzip
import json
import math
import os
import socket
import struct
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.expanduser(os.environ.get("OPENOSC_CONFIG", "~/.config/openosc/config.json"))
DEFAULT_HOST = "openosc.local"
PORT = 5025
OUT_DIR = os.path.expanduser(os.environ.get("OPENOSC_OUT", "~/openosc-captures"))


# --------------------------------------------------------------------------- config
def load_config() -> dict:
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg: dict) -> None:
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(CONFIG, "w") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


# --------------------------------------------------------------------------- transports
class ScpiError(Exception):
    pass


class Transport:
    def write(self, data: bytes) -> None: ...
    def read(self, n: int) -> bytes: ...
    def settimeout(self, t: float) -> None: ...
    def close(self) -> None: ...


class TcpTransport(Transport):
    def __init__(self, host: str, timeout: float = 5.0):
        self.host = host
        self.s = socket.create_connection((host, PORT), timeout=timeout)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def write(self, data):
        self.s.sendall(data)

    def read(self, n):
        d = self.s.recv(n)
        if not d:
            raise ScpiError("connection closed by instrument")
        return d

    def settimeout(self, t):
        self.s.settimeout(t)

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


class SerialTransport(Transport):
    """USB CDC virtual serial port via termios (no pyserial needed)."""

    def __init__(self, port: str | None):
        import termios, tty  # noqa: F401 (POSIX only)
        if not port:
            cands = sorted(glob.glob("/dev/cu.usbmodem*")) + sorted(glob.glob("/dev/ttyACM*"))
            if not cands:
                raise ScpiError("no USB serial port found (is the meter in the 200/100 profile and USB connected?)")
            port = cands[0]
        self.port = port
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        attrs = termios.tcgetattr(self.fd)
        tty.setraw(self.fd)
        attrs = termios.tcgetattr(self.fd)
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        self.timeout = 5.0

    def write(self, data):
        os.write(self.fd, data)

    def read(self, n):
        import select
        r, _, _ = select.select([self.fd], [], [], self.timeout)
        if not r:
            raise socket.timeout("serial read timed out")
        d = os.read(self.fd, n)
        if not d:
            raise ScpiError("serial port closed")
        return d

    def settimeout(self, t):
        self.timeout = t

    def close(self):
        try:
            os.close(self.fd)
        except Exception:
            pass


class Instrument:
    def __init__(self, transport: Transport, label: str):
        self.t = transport
        self.label = label
        self.buf = b""

    # ---- low level
    def _readexact(self, n: int) -> bytes:
        while len(self.buf) < n:
            self.buf += self.t.read(max(65536, n - len(self.buf)))
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _readline(self) -> bytes:
        while b"\n" not in self.buf:
            self.buf += self.t.read(65536)
        i = self.buf.index(b"\n")
        out, self.buf = self.buf[:i + 1], self.buf[i + 1:]
        return out

    def write(self, cmd: str) -> None:
        self.t.write(cmd.encode() + b"\n")

    def write_raw(self, data: bytes) -> None:
        self.t.write(data)

    def _reply(self, timeout: float):
        self.t.settimeout(timeout)
        first = self._readexact(1)
        if first == b"#":
            n = int(self._readexact(1))
            if n == 0:  # indefinite: read to newline
                return self._readline().rstrip(b"\r\n")
            length = int(self._readexact(n))
            data = self._readexact(length)
            # swallow the trailing LF if present
            self.t.settimeout(0.3)
            try:
                if not self.buf:
                    self.buf += self.t.read(1)
                if self.buf[:1] == b"\n":
                    self.buf = self.buf[1:]
            except Exception:
                pass
            return data
        line = (first + self._readline()).decode(errors="replace").strip()
        return line

    def query(self, cmd: str, timeout: float = 10.0) -> str:
        self.write(cmd)
        r = self._reply(timeout)
        if isinstance(r, bytes):
            return r.decode(errors="replace")
        return r

    def query_block(self, cmd: str, timeout: float = 30.0) -> bytes:
        self.write(cmd)
        r = self._reply(timeout)
        if isinstance(r, str):
            raise ScpiError(f"{cmd}: expected binary block, got {r!r} ({self.errors_str()})")
        return r

    def errors(self) -> list:
        errs = []
        for _ in range(20):
            e = self.query("SYST:ERR?", 5)
            if e.startswith("0,") or e.startswith("+0,"):
                break
            errs.append(e)
        return errs

    def errors_str(self) -> str:
        e = self.errors()
        return "; ".join(e) if e else "no error"

    def opc(self, timeout: float = 15.0) -> None:
        self.query("*OPC?", timeout)

    def cmd(self, cmd: str, check: bool = True, opc: bool = False, timeout: float = 15.0) -> None:
        """Send a setting command, optionally wait for completion, and raise on SCPI errors."""
        self.write(cmd)
        if opc:
            self.opc(timeout)
        if check:
            e = self.errors()
            if e:
                raise ScpiError(f"{cmd}: {'; '.join(e)}")

    def close(self):
        self.t.close()

    # ---- profile / screen handling
    def profile(self) -> str:
        idn = self.query("*IDN?")
        parts = idn.split(",")
        return parts[1] if len(parts) > 1 else idn

    def ensure(self, want: str) -> None:
        """want: 'scope' | 'dmm'. Switch the active screen/profile if needed."""
        prof = self.profile()
        is_dmm = prof.upper().startswith("XDM")
        if want == "dmm" and not is_dmm:
            self.cmd("SYST:MODE DMM", check=False)
        elif want == "scope" and is_dmm:
            self.cmd("SYST:MODE SCOP", check=False)
        else:
            return
        if isinstance(self.t, SerialTransport):
            # USB re-enumerates; caller must reconnect.
            raise ScpiError("profile switched over USB; the port re-enumerates - run the command again")
        try:
            self.opc(10)
        except Exception:
            pass
        time.sleep(0.4)
        self.errors()


def connect(args) -> Instrument:
    if getattr(args, "usb", None) is not None:
        port = args.usb or None
        t = SerialTransport(port)
        return Instrument(t, f"USB {t.port}")
    cfg = load_config()
    candidates = []
    for h in (getattr(args, "host", None), os.environ.get("OPENOSC_HOST"), cfg.get("host"), cfg.get("last_ip"), DEFAULT_HOST):
        if h and h not in candidates:
            candidates.append(h)
    last = None
    for h in candidates:
        try:
            t = TcpTransport(h, timeout=4)
            ip = t.s.getpeername()[0]
            if cfg.get("last_ip") != ip:
                cfg["last_ip"] = ip
                save_config(cfg)
            return Instrument(t, f"Wi-Fi {h} ({ip})")
        except OSError as e:
            last = (h, e)
    tried = ", ".join(candidates)
    raise ScpiError(
        f"could not reach the meter on TCP {PORT} (tried {tried}; last error: {last[1] if last else '?'}).\n"
        "Check: meter on, Wireless Module powered (hold MENU > Wireless Module > Power), same Wi-Fi network,\n"
        "and Wi-Fi SCPI enabled in the module's web admin (Services tab). Connection refused = SCPI disabled\n"
        "or a USB serial session is open (it takes priority).")


# --------------------------------------------------------------------------- helpers
SI = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")]


def si(v, unit="", digits=4) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    if math.isnan(v):
        return "n/a"
    if math.isinf(v):
        return "OL"
    if v == 0:
        return f"0 {unit}".strip()
    a = abs(v)
    for scale, p in SI:
        if a >= scale * 0.9999:
            return f"{v / scale:.{digits}g} {p}{unit}".strip()
    return f"{v:.{digits}g} {unit}".strip()


def fnum(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return float("nan")


def stamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def out_path(arg: str | None, stem: str, ext: str) -> str:
    if arg:
        p = os.path.expanduser(arg)
        d = os.path.dirname(p)
        if d:
            os.makedirs(d, exist_ok=True)
        return p
    os.makedirs(OUT_DIR, exist_ok=True)
    return os.path.join(OUT_DIR, f"{stem}-{stamp()}.{ext}")


# --------------------------------------------------------------------------- PNG / drawing
def write_png(path: str, w: int, h: int, rgb: bytearray) -> None:
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def bmp_to_png(bmp: bytes, path: str) -> tuple:
    if bmp[:2] != b"BM":
        raise ScpiError("screen data is not a BMP")
    off = struct.unpack_from("<I", bmp, 10)[0]
    hdr = struct.unpack_from("<I", bmp, 14)[0]
    w, h = struct.unpack_from("<ii", bmp, 18)
    bpp = struct.unpack_from("<H", bmp, 28)[0]
    comp = struct.unpack_from("<I", bmp, 30)[0]
    flip = h > 0
    h = abs(h)
    rgb = bytearray(w * h * 3)
    rowsize = ((bpp * w + 31) // 32) * 4
    if bpp == 16:
        if comp == 3:
            rm, gm, bm = struct.unpack_from("<III", bmp, 14 + hdr if hdr == 40 else 54)
        else:
            rm, gm, bm = 0x7C00, 0x03E0, 0x001F

        def sh(m):
            s = 0
            while m and not (m & 1):
                m >>= 1
                s += 1
            return s, m

        (rs, rmx), (gs, gmx), (bs, bmx) = sh(rm), sh(gm), sh(bm)
    for y in range(h):
        sy = (h - 1 - y) if flip else y
        row = off + sy * rowsize
        for x in range(w):
            i = (y * w + x) * 3
            if bpp == 24:
                b, g, r = bmp[row + x * 3: row + x * 3 + 3]
            elif bpp == 32:
                b, g, r = bmp[row + x * 4: row + x * 4 + 3]
            elif bpp == 16:
                p = bmp[row + x * 2] | (bmp[row + x * 2 + 1] << 8)
                r = ((p & rm) >> rs) * 255 // rmx
                g = ((p & gm) >> gs) * 255 // gmx
                b = ((p & bm) >> bs) * 255 // bmx
            else:
                raise ScpiError(f"unsupported BMP depth {bpp}")
            rgb[i], rgb[i + 1], rgb[i + 2] = r, g, b
    write_png(path, w, h, rgb)
    return w, h


# 5x7 bitmap font for plot labels
_FONT = {
    "0": "01110100011001110101110011000101110", "1": "00100011000010000100001000010001110",
    "2": "01110100010000100010001000100011111", "3": "11111000100010000010000011000101110",
    "4": "00010001100101010010111110001000010", "5": "11111100001111000001000011000101110",
    "6": "00110010001000011110100011000101110", "7": "11111000010001000100010000100001000",
    "8": "01110100011000101110100011000101110", "9": "01110100011000101111000010001001100",
    ".": "00000000000000000000000000110001100", "-": "00000000000000011111000000000000000",
    "+": "00000001000010011111001000010000000", "/": "00001000010001000100010001000010000",
    ":": "00000011000110000000011000110000000", " ": "0" * 35,
    "%": "11000110010001000100010001001100011", "=": "00000000001111100000111110000000000",
    "(": "00010001000100001000010000010000010", ")": "01000001000001000010000100010001000",
    "A": "01110100011000111111100011000110001", "B": "11110100011000111110100011000111110",
    "C": "01110100011000010000100001000101110", "D": "11100100101000110001100011001011100",
    "E": "11111100001000011110100001000011111", "F": "11111100001000011110100001000010000",
    "G": "01110100011000010111100011000101111", "H": "10001100011000111111100011000110001",
    "I": "01110001000010000100001000010001110", "K": "10001100101010011000101001001010001",
    "L": "10000100001000010000100001000011111", "M": "10001110111010110101100011000110001",
    "N": "10001100011100110101100111000110001", "O": "01110100011000110001100011000101110",
    "P": "11110100011000111110100001000010000", "R": "11110100011000111110101001001010001",
    "S": "01111100001000001110000010000111110", "T": "11111001000010000100001000010000100",
    "U": "10001100011000110001100011000101110", "V": "10001100011000110001100010101000100",
    "W": "10001100011000110101101011010101010", "X": "10001100010101000100010101000110001",
    "Y": "10001100011000101010001000010000100", "Z": "11111000010001000100010001000011111",
    "m": "00000000001101010101101011010110101", "u": "00000000001000110001100011001101101",
    "n": "00000000001011011001100011000110001", "k": "10000100001001010100110001010010010",
    "s": "00000000000111010000011100000111110", "z": "00000000001111100010001000100011111",
    "d": "00001000010110110011100011000101111", "i": "00100000000110000100001000010001110",
    "v": "00000000001000110001100010101000100", "e": "00000000000111010001111111000001110",
    "c": "00000000000111010000100001000101110", "o": "00000000000111010001100011000101110",
    "a": "00000000000111000001011111000101111", "t": "01000010001110001000010000100100110",
    "r": "00000000001011011001100001000010000", "g": "00000011111000110001011110000101110",
    "l": "01100001000010000100001000010001110", "h": "10000100001011011001100011000110001",
    "f": "00110010010100011100010000100001000", "y": "00000100011000101111000010001001100",
    "x": "00000000001000101010001000101010001", "p": "00000111101000111110100001000010000",
    "b": "10000100001011011001100011000111110",
}


class Canvas:
    def __init__(self, w, h, bg=(16, 16, 20)):
        self.w, self.h = w, h
        self.px = bytearray(bytes(bg) * (w * h))

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(c)

    def line(self, x0, y0, x1, y1, c):
        x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            self.set(x0, y0, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def vline(self, x, y0, y1, c):
        if y0 > y1:
            y0, y1 = y1, y0
        for y in range(int(y0), int(y1) + 1):
            self.set(int(x), y, c)

    def text(self, x, y, s, c, scale=1):
        for ch in s:
            g = _FONT.get(ch) or _FONT.get(ch.upper()) or _FONT[" "]
            for r in range(7):
                for col in range(5):
                    if g[r * 5 + col] == "1":
                        for a in range(scale):
                            for b in range(scale):
                                self.set(x + col * scale + a, y + r * scale + b, c)
            x += 6 * scale

    def save(self, path):
        write_png(path, self.w, self.h, self.px)


COLORS = {1: (255, 214, 10), 2: (0, 200, 255), "math": (255, 80, 200), "grid": (55, 55, 65),
          "axis": (95, 95, 110), "text": (220, 220, 230), "phase": (255, 140, 0)}


def plot_xy(path, series, title, xlab_fn, ylab_fn, xlim, ylim, xlog=False, divs=(10, 8), extra_text=None, y2=None):
    """series: list of (xs, ys, color) or (xs, mins, maxs, color) for envelopes."""
    W, H, L, R, T, B = 1000, 520, 70, 70 if y2 else 20, 30, 50
    cv = Canvas(W, H)
    pw, ph = W - L - R, H - T - B
    x0, x1 = xlim
    y0, y1 = ylim
    if xlog:
        x0, x1 = math.log10(x0), math.log10(x1)

    def X(x):
        if xlog:
            x = math.log10(max(x, 1e-30))
        return L + (x - x0) / ((x1 - x0) or 1) * pw

    def Y(y, lo=y0, hi=y1):
        return T + ph - (y - lo) / ((hi - lo) or 1) * ph

    nx, ny = divs
    for i in range(nx + 1):
        x = L + i * pw / nx
        cv.vline(x, T, T + ph, COLORS["axis"] if i in (0, nx) else COLORS["grid"])
        lab = xlab_fn(x0 + (x1 - x0) * i / nx)
        cv.text(int(x - len(lab) * 3), T + ph + 8, lab, COLORS["text"])
    for j in range(ny + 1):
        y = T + j * ph / ny
        cv.line(L, y, L + pw, y, COLORS["axis"] if j in (0, ny) else COLORS["grid"])
        lab = ylab_fn(y1 - (y1 - y0) * j / ny)
        cv.text(L - 6 - len(lab) * 6, int(y - 3), lab, COLORS["text"])
        if y2:
            lab2 = y2["lab"](y2["lim"][1] - (y2["lim"][1] - y2["lim"][0]) * j / ny)
            cv.text(L + pw + 6, int(y - 3), lab2, COLORS["phase"])
    for s in series:
        if len(s) == 4:  # envelope
            xs, mins, maxs, c = s
            for x, a, b in zip(xs, mins, maxs):
                cv.vline(X(x), Y(a), Y(b), c)
            continue
        xs, ys, c = s[:3]
        lo, hi = (y2["lim"] if (len(s) > 3 or c == COLORS["phase"]) and y2 else (y0, y1))
        prev = None
        for x, y in zip(xs, ys):
            if y is None or (isinstance(y, float) and math.isnan(y)):
                prev = None
                continue
            px, py = X(x), Y(max(min(y, hi + (hi - lo)), lo - (hi - lo)), lo, hi)
            py = max(T - 1, min(T + ph + 1, py))
            if prev:
                cv.line(prev[0], prev[1], px, py, c)
            else:
                cv.set(int(px), int(py), c)
            prev = (px, py)
    cv.text(L, 8, title, COLORS["text"], 1)
    if extra_text:
        cv.text(L, H - 18, extra_text, COLORS["text"])
    cv.save(path)


# --------------------------------------------------------------------------- waveform parsing
PRE_FIELDS = ["format", "type", "points", "count", "xinc", "xorigin", "xref", "yinc", "yorigin", "yref"]


def parse_pre(s: str) -> dict:
    v = s.split(",")
    d = {k: fnum(x) for k, x in zip(PRE_FIELDS, v)}
    for k in ("format", "type", "points", "count"):
        d[k] = int(d[k]) if not math.isnan(d[k]) else 0
    return d


def code_to_v(b, p):
    return (b - p["yref"] - p["yorigin"]) * p["yinc"]


def parse_frame(block: bytes) -> tuple:
    """Parse WAV:FRAM?/VIEW?/ENV? payload -> (sequence, {ch: (preamble, values)})."""
    pos = block.index(b"\n")
    seq, nch = [int(x) for x in block[:pos].split(b",")[:2]]
    pos += 1
    pres = []
    for _ in range(nch):
        e = block.index(b"\n", pos)
        line = block[pos:e].decode()
        pos = e + 1
        name, rest = line.split(",", 1)
        pres.append((int(name.replace("CHAN", "")), parse_pre(rest)))
    out = {}
    for ch, p in pres:
        n = p["points"] * (2 if p["type"] == 1 else 1)
        data = block[pos:pos + n]
        pos += n
        out[ch] = (p, data)
    return seq, out


def stats(vals):
    vals = [v for v in vals if not math.isnan(v)]
    if not vals:
        return {}
    n = len(vals)
    mean = sum(vals) / n
    rms = math.sqrt(sum(v * v for v in vals) / n)
    acrms = math.sqrt(max(0.0, rms * rms - mean * mean))
    return {"n": n, "min": min(vals), "max": max(vals), "pp": max(vals) - min(vals), "mean": mean, "rms": rms, "acrms": acrms}


MEAS_FIELDS = ["frequency_Hz", "peak_to_peak_V", "rms_V", "period_s", "mean_V", "min_V", "max_V", "ac_rms_V", "duty_pct",
               "rising_edges", "reserved", "counter_Hz", "amplitude_V", "top_V", "bottom_V", "clipped", "frequency_source"]
MEAS_UNITS = {"frequency_Hz": "Hz", "peak_to_peak_V": "V", "rms_V": "V", "period_s": "s", "mean_V": "V", "min_V": "V",
              "max_V": "V", "ac_rms_V": "V", "duty_pct": "%", "counter_Hz": "Hz", "amplitude_V": "V", "top_V": "V",
              "bottom_V": "V"}


def parse_meas(s: str) -> dict:
    v = s.split(",")
    return {k: (x if k == "frequency_source" else fnum(x)) for k, x in zip(MEAS_FIELDS, v)}


def fmt_meas(m: dict) -> str:
    keys = ["frequency_Hz", "period_s", "peak_to_peak_V", "amplitude_V", "rms_V", "ac_rms_V", "mean_V", "min_V", "max_V",
            "top_V", "bottom_V", "duty_pct", "rising_edges", "counter_Hz"]
    parts = []
    for k in keys:
        v = m.get(k)
        if v is None or (isinstance(v, float) and math.isnan(v)):
            continue
        name = k.rsplit("_", 1)[0] if k in MEAS_UNITS else k
        parts.append(f"{name}={si(v, MEAS_UNITS.get(k, ''))}" if k in MEAS_UNITS else f"{name}={v:g}")
    if m.get("clipped") == 1:
        parts.append("CLIPPED(signal exceeds screen - increase V/div)")
    src = m.get("frequency_source")
    if src and src != "NONE":
        parts.append(f"f_source={src}")
    return "  ".join(parts) if parts else "(no measurements available)"


# --------------------------------------------------------------------------- commands: general
def c_info(inst, a):
    idn = inst.query("*IDN?")
    print(f"connection : {inst.label}")
    print(f"*IDN?      : {idn}")
    prof = idn.split(",")[1] if "," in idn else "?"
    screen = "multimeter (XDM1041 profile)" if prof.startswith("XDM") else "oscilloscope (DS1052 profile)"
    print(f"profile    : {screen}")
    cap = inst.query("SYST:CAP?")
    print(f"SYST:CAP?  : {cap}")
    for label, q in [("parallel", "SYST:PAR?"), ("remote", "SYST:REM?"), ("Wi-Fi RSSI dBm,BLE,clients", "SYST:WIRE:RSSI?"),
                     ("auto power-off min", "SYST:POW:TIM?"), ("backlight timeout s", "SYST:DISP:TIM?"),
                     ("generator out", "OUTP?"), ("gen function", "SOUR:FUNC?"), ("gen freq Hz", "SOUR:FREQ?"),
                     ("gen amplitude V", "SOUR:VOLT?"),
                     ("decoder", "DEC:PROT?"), ("bode", "BODE:STAT?")]:
        try:
            print(f"{label:<11}: {inst.query(q, 5)}")
        except Exception as e:
            print(f"{label:<11}: ({e})")
    inst.errors()


def c_mode(inst, a):
    target = {"scope": "SCOP", "dmm": "DMM", "gen": "GEN", "generator": "GEN", "meter": "DMM", "osc": "SCOP"}[a.target]
    inst.cmd(f"SYST:MODE {target}", check=False)
    try:
        inst.opc(10)
    except Exception:
        pass
    time.sleep(0.3)
    e = inst.errors()
    print(f"screen -> {a.target}; profile now {inst.profile()}" + (f"  errors: {e}" if e else ""))


def c_raw(inst, a):
    for cmd in a.commands:
        if cmd.strip().split()[0].endswith("?") or "?" in cmd.split(";")[-1].split()[0]:
            inst.write(cmd)
            r = inst._reply(a.timeout)
            if isinstance(r, bytes):
                if a.out:
                    p = os.path.expanduser(a.out)
                    with open(p, "wb") as f:
                        f.write(r)
                    print(f"{cmd} -> binary block {len(r)} bytes saved to {p}")
                else:
                    head = r[:200]
                    print(f"{cmd} -> binary block {len(r)} bytes; head={head!r}")
            else:
                print(f"{cmd} -> {r}")
        else:
            inst.write(cmd)
            if a.opc:
                inst.opc(a.timeout)
            print(f"{cmd} -> sent")
    e = inst.errors()
    print("errors:", "; ".join(e) if e else "none")


def c_errors(inst, a):
    e = inst.errors()
    print("\n".join(e) if e else "no errors queued")


def c_screenshot(inst, a):
    bmp = inst.query_block("DISP:DATA?", 30)
    path = out_path(a.out, "screen", "png")
    if path.lower().endswith(".bmp"):
        with open(path, "wb") as f:
            f.write(bmp)
    else:
        bmp_to_png(bmp, path)
    print(f"screenshot saved: {path}")


def c_key(inst, a):
    cmd = f"SYST:KEY {a.key.upper()}" + (f",{a.ms}" if a.ms else "")
    inst.cmd(cmd, opc=True, timeout=10 + (a.ms or 0) / 1000)
    print(f"pressed {a.key.upper()}" + (f" for {a.ms} ms" if a.ms else ""))


def c_remote(inst, a):
    inst.cmd(f"SYST:REM {a.state.upper()}")
    print(f"remote mode {a.state.upper()} (keys {'locked' if a.state.lower() == 'on' else 'unlocked'})")


def c_settings(inst, a):
    if a.action == "list":
        path = a.path or ""
        start, total = 0, None
        while total is None or start < total:
            r = inst.query(f'SYST:SET:KEYS? "{path}",{start}')
            parts = next(csv.reader([r]))
            total, count = int(parts[0]), int(parts[1])
            for k in parts[2:]:
                if a.values and not path:
                    try:
                        v = inst.query(f'SYST:SET? "{k}"', 5)
                    except Exception as e:
                        v = f"({e})"
                    print(f"{k} = {v}")
                else:
                    print(k)
            if count == 0:
                break
            start += count
    elif a.action == "get":
        q = 'SYST:SET? "%s"' % a.path
        print(f"{a.path} = {inst.query(q)}")
    elif a.action == "set":
        val = a.value
        if not (val.lstrip("-").replace(".", "", 1).isdigit() or val.upper() in ("ON", "OFF", "TRUE", "FALSE")) and not val.startswith('"'):
            val = f'"{val}"'
        inst.cmd(f'SYST:SET "{a.path}",{val}')
        q = 'SYST:SET? "%s"' % a.path
        print(f"{a.path} = {inst.query(q)}")
    inst.errors()


MENUS = {"display": "DISP", "chan1": "CHAN1", "chan2": "CHAN2", "acq": "ACQ", "meas": "MEAS", "dmm": "SYST:DMM",
         "bode": "BODE", "scope-layout": "ANAL:LAY", "gen-layout": "SOUR:LAY", "dmm-layout": "SYST:DMM:LAY", "colors": "ANAL:COL"}
MENU_ROWS = {
    "display": "VIEW TRACESTYLE GRID GRIDBRIGHTNESS SQUAREGRID PERSISTENCE AVERAGE PEAKHOLD GLOW ZOOM PAN CENTERTRIGGER CLEAR "
               "CURSORCHANNEL TIMECURSORS VOLTAGECURSORS CURSORAX CURSORBX CURSORAY CURSORBY MATH MATHCOUPLING REDUCTION "
               "INTERPOLATION FFTSOURCE FFTWINDOW FFTSCALE FFTDC FFTFULLRATE FFTAVERAGE FFTTHD COUNTERSOURCE COUNTERAVERAGE "
               "COUNTERPPM COUNTERESTIMATE COUNTERTIMED COUNTERDECIMALS VISIBLE1 VISIBLE2 INVERT1 INVERT2 GAIN1 GAIN2 "
               "POSITION1 POSITION2 REFERENCE1 REFERENCE2",
    "chan1": "ENABLED COUPLING PROBE SCALE INVERT BRIGHTNESS DENSITY DENSITYCOLOR",
    "chan2": "ENABLED COUPLING PROBE SCALE INVERT BRIGHTNESS DENSITY DENSITYCOLOR",
    "acq": "TIMEBASE MEMORY CAPTURED RATE ROLLING DEEPMEMORY",
    "meas": "BASIS SHORTWINDOW",
    "dmm": "RANGE DISPLAY COLORS DIGITS STATISTICS BARGRAPH BARUNIT RELATIVE RESETSTATISTICS LOGGING THERMOCOUPLE JUNCTION "
           "COLDJUNCTION TEMPUNIT SERIAL LOGSTART LOGMODE LOGINTERVAL LOGDURATION LOGTHRESHOLD LOGESTIMATE WARNING WARNDC "
           "WARNAC WARNCOLOR",
    "bode": "START STOP DENSITY SETTLE AVERAGES DRIVE LOWCODE HIGHCODE",
}


def menu_options(inst, prefix, row):
    names, start = [], 0
    while True:
        r = inst.query(f"{prefix}:CONT:OPT? {row},{start}", 5)
        if r.upper() == "NAN":
            inst.errors()
            return None
        parts = next(csv.reader([r]))
        total, count = int(parts[0]), int(parts[1])
        names += parts[2:]
        start += count
        if count == 0 or start >= total:
            return names


def c_menu(inst, a):
    prefix = MENUS.get(a.menu.lower(), a.menu.upper())
    if prefix.startswith("SYST:DMM"):
        inst.ensure("dmm")
    elif prefix not in ("SOUR:LAY",):
        inst.ensure("scope")
    if a.action == "rows":
        rows = MENU_ROWS.get(a.menu.lower(), "").split()
        if not rows:
            print("no known row list for this menu; try rows from the skill reference")
            return
        for row in rows:
            r = inst.query(f"{prefix}:CONT? {row}", 5)
            if r.upper() == "NAN":
                e = inst.errors()
                r = f"unavailable ({'; '.join(e)})"
            print(f"{row:<16} {r}")
    elif a.action == "get":
        r = inst.query(f"{prefix}:CONT? {a.row}")
        print(f"{prefix} {a.row} = {r}")
    elif a.action == "options":
        o = menu_options(inst, prefix, a.row)
        if o is None:
            print("row is numeric or unavailable")
        else:
            for i, n in enumerate(o):
                print(f"{i}: {n}")
    elif a.action == "set":
        val = a.value
        if not val.lstrip("-").isdigit():  # choice by name
            o = menu_options(inst, prefix, a.row) or []
            lower = [x.lower() for x in o]
            if val.lower() in lower:
                val = str(lower.index(val.lower()))
            else:
                raise ScpiError(f"'{a.value}' is not an option for {a.row}: {o}")
        inst.cmd(f"{prefix}:CONT {a.row},{val}")
        print(f"{prefix} {a.row} = {inst.query(f'{prefix}:CONT? {a.row}')}")
    inst.errors()


def c_action(inst, a):
    inst.ensure("scope")
    inst.cmd(f"ANAL:ACT {a.action.upper()}")
    print(f"ran {a.action.upper()}")


# --------------------------------------------------------------------------- commands: multimeter
DMM_FUNCS = {
    "vdc": "CONF:VOLT:DC", "vac": "CONF:VOLT:AC", "mvdc": "CONF:MVOL:DC", "mvac": "CONF:MVOL:AC",
    "adc": "CONF:CURR:DC", "aac": "CONF:CURR:AC", "madc": "CONF:MCUR:DC", "maac": "CONF:MCUR:AC",
    "res": "CONF:RES", "ohm": "CONF:RES", "cont": "CONF:CONT", "diode": "CONF:DIOD", "cap": "CONF:CAP", "temp": "CONF:TEMP",
}
FUNC_UNITS = {"VOLT": "V DC", "VOLT:AC": "V AC", "MVOL": "V DC", "MVOL:AC": "V AC", "CURR": "A DC", "CURR:AC": "A AC",
              "MCUR": "A DC", "MCUR:AC": "A AC", "RES": "Ohm", "CONT": "Ohm", "DIOD": "V", "CAP": "F", "TEMP": "degC",
              "FREQ": "Hz"}
FUNC_NAMES = {"VOLT": "DC voltage", "VOLT:AC": "AC voltage", "MVOL": "DC millivolts", "MVOL:AC": "AC millivolts",
              "CURR": "DC current", "CURR:AC": "AC current", "MCUR": "DC milliamps (mA jack)",
              "MCUR:AC": "AC milliamps (mA jack)", "RES": "resistance", "CONT": "continuity", "DIOD": "diode",
              "CAP": "capacitance", "TEMP": "thermocouple temperature"}


def dmm_func(inst):
    return inst.query("FUNC?").strip().strip('"').upper().replace(" ", ":")


def unit_for(func):
    u = FUNC_UNITS.get(func)
    if u:
        return u
    for k, v in FUNC_UNITS.items():
        if func.startswith(k):
            return v
    return ""


def is_ol(v):
    """The XDM1041-compatible profile reports overload/open as 1E+9."""
    return math.isinf(v) or abs(v) >= 1e9


def dmm_reading(inst, fresh=True):
    r = inst.query("READ?" if fresh else "MEAS?", 6)
    return fnum(r), r


def c_dmm(inst, a):
    inst.ensure("dmm")
    if a.hold == "off" or (a.function and a.hold is None and inst.query("SYST:DMM:HOLD?").strip() == "1"):
        # the meter refuses function/range changes while HOLD is on
        if a.function and a.hold is None:
            print("note    : HOLD was on; released it to change function")
        inst.cmd("SYST:DMM:HOLD OFF")
    if a.function:
        f = a.function.lower()
        if f not in DMM_FUNCS:
            raise ScpiError(f"unknown function {a.function}; choose from {', '.join(DMM_FUNCS)}")
        for attempt in range(4):  # the meter chip can refuse a switch while it is still settling (-200)
            try:
                inst.cmd(DMM_FUNCS[f], opc=True, timeout=12)
                break
            except ScpiError:
                if attempt == 3:
                    raise
                time.sleep(1.0)
        time.sleep(a.settle)
    if a.range is not None:
        if str(a.range).lower() == "auto":
            inst.cmd("AUTO", opc=True, timeout=12)
        else:
            inst.cmd(f"RANGE {int(a.range)}", opc=True, timeout=12)
    if a.rel is not None:
        inst.cmd(f"SYST:DMM:REL {a.rel.upper()}")
    if a.hold == "on":
        inst.cmd("SYST:DMM:HOLD ON")
        a.latest = True  # READ? waits for a new reading, which HOLD blocks
    func = dmm_func(inst)
    unit = unit_for(func)
    print(f"function: {FUNC_NAMES.get(func, func)} [{func}]")
    if a.function and a.hold != "on":  # discard the first reading after a function change
        try:
            inst.query("READ?", 6)
        except Exception:
            pass
    vals = []
    writer = None
    fh = None
    if a.csv:
        p = out_path(a.csv if a.csv != "auto" else None, "dmm", "csv")
        fh = open(p, "w", newline="")
        writer = csv.writer(fh)
        writer.writerow(["time_iso", "t_s", "value", "unit", "function"])
    t0 = time.time()
    try:
        for i in range(a.count):
            v, rawv = dmm_reading(inst, fresh=not a.latest)
            t = time.time() - t0
            vals.append(v)
            shown = "OL (overload / open circuit)" if is_ol(v) else (si(v, unit.split()[0], 6) + (" " + unit.split()[1] if " " in unit else ""))
            if math.isnan(v):
                shown = f"no reading ({rawv})"
            if a.count > 1:
                print(f"{t:8.2f}s  {shown}")
            else:
                print(f"reading : {shown}")
            if writer:
                writer.writerow([_dt.datetime.now().isoformat(timespec="milliseconds"), f"{t:.3f}", rawv, unit, func])
            if i < a.count - 1 and a.interval:
                time.sleep(max(0, a.interval - (time.time() - t0 - t)))
    except KeyboardInterrupt:
        pass
    finally:
        if fh:
            fh.close()
            print(f"csv saved: {fh.name}")
    good = [v for v in vals if not math.isnan(v) and not is_ol(v)]
    if len(good) > 1:
        st = stats(good)
        u = unit.split()[0]
        print(f"stats   : n={st['n']} min={si(st['min'], u, 6)} max={si(st['max'], u, 6)} mean={si(st['mean'], u, 6)} "
              f"spread={si(st['pp'], u, 4)}")
    if a.verbose:
        res = inst.query("SYST:DMM:RES?").split(",")
        names = ["function_code", "value", "status", "secondary", "secondary_qty", "range_index", "range_mode(1=auto)",
                 "hold", "rel", "sequence", "timestamp_us"]
        print("detail  : " + "  ".join(f"{n}={v}" for n, v in zip(names, res)))
        rl = inst.query("SYST:DMM:RANG:LIST?")
        print(f"ranges  : {rl}   (count, then full-scale per RANGE index 1..n)")
        print(f"stats   : {inst.query('SYST:DMM:STAT?')}   (count,min,max,avg,quantity,sequence)")
    e = inst.errors()
    if e:
        print("errors  :", "; ".join(e))


def c_dmm_sweep(inst, a):
    """Hands-free probing: wait for the leads to be open, then record each probe contact as a segment.

    Built from a real session that mapped a webcam module's test pads: one command, the user touches pad after
    pad, and each contact is summarised (median/min/max) instead of a reply per pad."""
    import statistics
    inst.ensure("dmm")
    if inst.query("SYST:DMM:HOLD?").strip() == "1":
        inst.cmd("SYST:DMM:HOLD OFF")
    f = (a.function or "diode").lower()
    if f not in DMM_FUNCS:
        raise ScpiError(f"unknown function {f}")
    for attempt in range(4):
        try:
            inst.cmd(DMM_FUNCS[f], opc=True, timeout=12)
            break
        except ScpiError:
            if attempt == 3:
                raise
            time.sleep(1.0)
    time.sleep(0.8)
    func = dmm_func(inst)
    unit = unit_for(func).split()[0] if unit_for(func) else ""
    thr = a.threshold if a.threshold is not None else (0.05 if func.startswith(("VOLT", "MVOL", "CURR", "MCUR")) else None)
    labels = [x.strip() for x in a.labels.split(",")] if a.labels else []
    want = a.contacts or len(labels) or 0

    def contact(v):
        if math.isnan(v) or is_ol(v):
            return False
        return abs(v) >= thr if thr is not None else True

    def rd():
        try:
            return fnum(inst.query("READ?", 4))
        except socket.timeout:
            return float("nan")

    print(f"sweep: {FUNC_NAMES.get(func, func)}; " + (f"expecting {want} contacts " if want else "") +
          (f"in order {', '.join(labels)}; " if labels else "") +
          f"hold each ~{a.hold_s:g}s, lift ~2s between. Waiting for the leads to be open...", flush=True)
    t_start = time.time()
    open_since = None
    while True:  # arm: leads must be open for 1.5 s so a contact already in place is not mistaken for the first
        v = rd()
        if not contact(v):
            open_since = open_since or time.time()
            if time.time() - open_since >= 1.5:
                break
        else:
            open_since = None
        if time.time() - t_start > a.timeout:
            raise ScpiError("leads never read open - lift them off and run again")
    print("armed - start touching.", flush=True)
    rows, segs, cur, last = [], [], [], None
    t0 = time.time()
    while True:
        now = time.time()
        v = rd()
        rows.append((now - t0, v))
        if contact(v):
            cur.append((now - t0, v))
            last = now
        elif cur:
            if len(cur) >= a.min_samples:
                segs.append(cur)
                n = len(segs)
                lab = f" ({labels[n - 1]})" if n <= len(labels) else ""
                print(f"  contact {n}{lab}: {si(statistics.median(x for _, x in cur), unit, 5)}", flush=True)
            cur = []
        if want and len(segs) >= want and not cur:
            break
        if last and not cur and now - last > a.idle:
            break
        if now - t_start > a.timeout:
            print("sweep timeout")
            break
    if cur and len(cur) >= a.min_samples:
        segs.append(cur)
    print(f"\nreadings={len(rows)} contacts={len(segs)}")
    for i, c in enumerate(segs, 1):
        vs = [x for _, x in c]
        lab = labels[i - 1] if i <= len(labels) else str(i)
        print(f"  {lab:>8}: median {si(statistics.median(vs), unit, 5)}  min {si(min(vs), unit, 5)}  max {si(max(vs), unit, 5)}  "
              f"n={len(vs)}  t={c[0][0]:.1f}-{c[-1][0]:.1f}s")
    if labels and len(segs) != len(labels):
        print(f"  WARNING: expected {len(labels)} contacts but saw {len(segs)} - labels may be shifted; re-run if unsure")
    if a.csv:
        p = out_path(a.csv if a.csv != "auto" else None, "sweep", "csv")
        with open(p, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["t_s", "value", "unit", "function"])
            for t, v in rows:
                w.writerow([f"{t:.3f}", "OL" if is_ol(v) else f"{v:.6g}", unit, func])
        print(f"csv saved: {p}")


def c_dmm_status(inst, a):
    inst.ensure("dmm")
    func = dmm_func(inst)
    print(f"function : {FUNC_NAMES.get(func, func)} [{func}]")
    res = inst.query("SYST:DMM:RES?").split(",")
    names = ["function_code", "value", "status", "secondary", "secondary_qty", "range_index", "range_mode", "hold", "rel",
             "sequence", "timestamp_us"]
    d = dict(zip(names, res))
    print(f"value    : {si(fnum(d.get('value')), unit_for(func).split()[0] if unit_for(func) else '', 6)}  (status {d.get('status')}; 14 = meter shows no number)")
    rl = inst.query("SYST:DMM:RANG:LIST?").split(",")
    mode = {"1": "auto", "0": "manual", "-1": "unknown"}.get(d.get("range_mode", ""), "?")
    print(f"range    : index {d.get('range_index')} ({mode}); available: " +
          ", ".join(f"{i + 1}={si(fnum(x), unit_for(func).split()[0] if unit_for(func) else '')}" for i, x in enumerate(rl[1:])))
    print(f"hold/rel : hold={d.get('hold')} rel={d.get('rel')}  hold mode={inst.query('SYST:DMM:HOLD:MODE?', 5)}")
    st = inst.query("SYST:DMM:STAT?").split(",")
    print(f"stats    : count={st[0]} min={st[1]} max={st[2]} avg={st[3]}")
    for row in ("WARNING", "WARNDC", "WARNAC"):
        try:
            print(f"{row.lower():<9}: {inst.query(f'SYST:DMM:CONT? {row}', 5)}")
        except Exception:
            pass
    try:
        print(f"thermo   : type={inst.query('SYST:DMM:TEMP:TYPE?', 5)} unit={inst.query('SYST:DMM:TEMP:UNIT?', 5)}")
    except Exception:
        pass
    inst.errors()


def c_dmm_stats(inst, a):
    inst.ensure("dmm")
    if a.reset:
        inst.cmd("SYST:DMM:STAT:RES")
        print("statistics reset")
        return
    st = inst.query("SYST:DMM:STAT?").split(",")
    u = unit_for(dmm_func(inst)).split()[0] if unit_for(dmm_func(inst)) else ""
    print(f"count={st[0]} min={si(fnum(st[1]), u, 6)} max={si(fnum(st[2]), u, 6)} avg={si(fnum(st[3]), u, 6)}")


# --------------------------------------------------------------------------- commands: oscilloscope
def scope_apply(inst, a):
    """Apply channel/timebase/trigger options common to setup & capture."""
    cmds = []
    for ch in (1, 2):
        en = getattr(a, f"ch{ch}", None)
        if en is not None:
            cmds.append(f"CHAN{ch}:DISP {'ON' if en.lower() in ('on', '1', 'true') else 'OFF'}")
        for opt, scpi in (("scale", "SCAL"), ("offset", "OFFS"), ("coupling", "COUP"), ("probe", "PROB")):
            v = getattr(a, f"ch{ch}_{opt}", None)
            if v is not None:
                cmds.append(f"CHAN{ch}:{scpi} {v}")
    if getattr(a, "timebase", None):
        cmds.append(f"TIM:SCAL {a.timebase}")
    if getattr(a, "hpos", None) is not None:
        cmds.append(f"TIM:OFFS {a.hpos}")
    if getattr(a, "depth", None):
        cmds.append(f"ACQ:MDEP {a.depth}")
    if getattr(a, "trig_mode", None):
        cmds.append(f"TRIG:MODE {a.trig_mode}")
    if getattr(a, "trig_source", None):
        cmds.append(f"TRIG:EDGE:SOUR {a.trig_source}")
    if getattr(a, "trig_level", None) is not None:
        cmds.append(f"TRIG:EDGE:LEV {a.trig_level}")
    if getattr(a, "trig_slope", None):
        cmds.append(f"TRIG:EDGE:SLOP {a.trig_slope}")
    if getattr(a, "trig_sweep", None):
        cmds.append(f"TRIG:SWE {a.trig_sweep}")
    if getattr(a, "trig_pos", None) is not None:
        cmds.append(f"TRIG:POS {a.trig_pos}")
    if getattr(a, "noise_reject", None):
        cmds.append(f"TRIG:EDGE:NREJ {a.noise_reject}")
    for c in cmds:
        inst.cmd(c)
    return cmds


SETT_FIELDS = ["timebase_s_div", "h_offset_s", "trig_source", "trig_slope", "trig_level_V", "noise_reject", "trig_pos",
               "mem_depth", "roll", "interleave",
               "ch1_on", "ch1_coupling", "ch1_probe", "ch1_V_div", "ch1_offset_V",
               "ch2_on", "ch2_coupling", "ch2_probe", "ch2_V_div", "ch2_offset_V",
               "trig_mode", "trig_when", "trig_time_low", "trig_time_upp", "trig_lev_low", "trig_lev_high"]
STAT_FIELDS = ["trig_status", "sweep", "sample_rate", "interleave_state", "acq_progress", "ch1_counter_Hz", "ch2_counter_Hz",
               "counter_quality", "remote"]


def scope_settings(inst) -> dict:
    v = inst.query("ACQ:SETT?").split("|")
    return dict(zip(SETT_FIELDS, v))


def scope_state(inst) -> dict:
    v = inst.query("ACQ:STAT?").split("|")
    return dict(zip(STAT_FIELDS, v))


def describe_scope(s: dict, st: dict) -> str:
    lines = [f"timebase {si(fnum(s['timebase_s_div']), 's')}/div, h-offset {si(fnum(s['h_offset_s']), 's')}, "
             f"depth {int(fnum(s['mem_depth']))} pts/ch, roll={s['roll']}, interleave={s['interleave']}"]
    for ch in (1, 2):
        on = s[f"ch{ch}_on"] in ("1", "ON")
        lines.append(f"CH{ch}: {'ON ' if on else 'off'} {si(fnum(s[f'ch{ch}_V_div']), 'V')}/div  offset {si(fnum(s[f'ch{ch}_offset_V']), 'V')}  "
                     f"{s[f'ch{ch}_coupling']} coupling  probe x{fnum(s[f'ch{ch}_probe']):g}")
    lines.append(f"trigger: {s['trig_mode']} on {s['trig_source']} {s['trig_slope']} @ {si(fnum(s['trig_level_V']), 'V')}, "
                 f"sweep {st.get('sweep')}, noise reject {s['noise_reject']}, position {s['trig_pos']}")
    if s["trig_mode"] not in ("EDGE",):
        lines.append(f"  qualifier: when={s['trig_when']} t_low={s['trig_time_low']} t_upp={s['trig_time_upp']} "
                     f"lev_low={s['trig_lev_low']} lev_high={s['trig_lev_high']}")
    lines.append(f"state: {st.get('trig_status')} (TD=triggered, AUTO=free-running, WAIT=armed, STOP=held), "
                 f"sample rate {si(fnum(st.get('sample_rate')), 'Sa/s')}, counters CH1 {si(fnum(st.get('ch1_counter_Hz')), 'Hz')} "
                 f"CH2 {si(fnum(st.get('ch2_counter_Hz')), 'Hz')}")
    return "\n".join(lines)


def c_scope_status(inst, a):
    inst.ensure("scope")
    print(describe_scope(scope_settings(inst), scope_state(inst)))
    inst.errors()


def c_scope_setup(inst, a):
    inst.ensure("scope")
    cmds = scope_apply(inst, a)
    if a.auto:
        inst.cmd("AUToscale")
        time.sleep(0.5)
        for _ in range(30):
            if inst.query("TRIG:STAT?", 5) != "WAIT":
                break
            time.sleep(0.3)
        time.sleep(2.0)
        cmds.append("AUToscale")
    if a.run_state:
        inst.cmd({"run": "RUN", "stop": "STOP", "single": "SING", "force": "TFORce"}[a.run_state])
        cmds.append(a.run_state)
    print("applied: " + ("; ".join(cmds) if cmds else "(nothing)"))
    print(describe_scope(scope_settings(inst), scope_state(inst)))


def set_window(inst, window="screen") -> tuple:
    """Select the WAV:STAR/STOP sample window: 'screen' (what the meter displays) or 'record' (whole memory).

    At fast timebases the record is much longer than the 10 on-screen divisions, so 'screen' maps the visible
    time span [-TIM:OFFS, -TIM:OFFS + 10*TIM:SCAL] onto record indices. Returns (start, stop) (1-based)."""
    depth = int(fnum(inst.query("ACQ:MDEP?")) or 524288)
    s = scope_settings(inst)
    src = "CHAN1" if s.get("ch1_on") in ("1", "ON") else "CHAN2"
    for c in ("WAV:MODE RAW", "WAV:FORM BYTE", f"WAV:SOUR {src}", "WAV:STAR 1", f"WAV:STOP {depth}", "WAV:POIN 0"):
        inst.write(c)
    inst.errors()
    start, stop = 1, depth
    if window == "screen":
        p = parse_pre(inst.query("WAV:PRE?", 15))
        tb, hoff = fnum(s["timebase_s_div"]), fnum(s["h_offset_s"])
        if p["points"] and p["xinc"] > 0 and not math.isnan(tb) and not math.isnan(hoff):
            t0, t1 = -hoff, -hoff + 10 * tb
            i0 = int(math.floor((t0 - p["xorigin"]) / p["xinc"] + p["xref"])) + 1
            i1 = int(math.ceil((t1 - p["xorigin"]) / p["xinc"] + p["xref"])) + 1
            start, stop = max(1, i0), min(p["points"], i1)
            if stop - start < 10:  # geometry did not make sense; fall back to the whole record
                start, stop = 1, p["points"]
        else:
            stop = p["points"] or depth
    inst.write(f"WAV:STAR {start}")
    inst.write(f"WAV:STOP {stop}")
    e = inst.errors()
    if e:
        raise ScpiError("waveform window: " + "; ".join(e))
    return start, stop


def fetch_frame(inst, points: int, timeout: float, mode="STR", window="screen"):
    set_window(inst, window)
    for c in (f"WAV:POIN {points}", f"WAV:POIN:MODE {mode}"):
        inst.write(c)
    e = inst.errors()
    if e:
        raise ScpiError("waveform setup: " + "; ".join(e))
    blk = inst.query_block("WAV:FRAM?", timeout)
    return parse_frame(blk)


def c_scope_capture(inst, a):
    inst.ensure("scope")
    scope_apply(inst, a)
    s = scope_settings(inst)
    tb = fnum(s["timebase_s_div"])
    record = tb * 10 * 1.2
    timeout = max(15.0, record * 1.5 + 6)
    prev_sweep = None
    if a.single:
        prev_sweep = inst.query("TRIG:SWE?")
        inst.cmd("SING")
        t0 = time.time()
        while True:
            st = inst.query("TRIG:STAT?", 5)
            if st in ("STOP", "TD") and time.time() - t0 > 0.2:
                if st == "STOP":
                    break
            if time.time() - t0 > a.wait:
                print(f"no trigger within {a.wait}s (state {st}); forcing a capture")
                inst.cmd("TFORce", check=False)
                time.sleep(max(0.3, record))
                break
            time.sleep(0.1)
    st = scope_state(inst)
    window = "record" if a.record else "screen"
    seq, chans = fetch_frame(inst, a.points, timeout, "PEAK" if a.peak else "STR", window)
    if not chans:
        raise ScpiError("no enabled, calibrated channels in the frame")
    # measurements per channel (screen window)
    meas = {}
    for ch in chans:
        try:
            inst.cmd(f"WAV:SOUR CHAN{ch}", check=False)
            meas[ch] = parse_meas(inst.query(f"WAV:MEAS? {'REC' if a.record else 'SCR'}", 15))
        except Exception:
            pass
    inst.errors()
    if prev_sweep and not a.hold:
        inst.cmd(f"TRIG:SWE {prev_sweep if prev_sweep != 'SING' else 'AUTO'}", check=False)
        inst.cmd("RUN", check=False)
        inst.errors()
    print(f"frame #{seq}: {describe_scope(s, st)}")
    series, rows_by_ch, all_v = [], {}, []
    for ch, (p, data) in sorted(chans.items()):
        if p["type"] == 1:
            mins = [code_to_v(data[2 * i], p) for i in range(p["points"])]
            maxs = [code_to_v(data[2 * i + 1], p) for i in range(p["points"])]
            vals = [(x + y) / 2 for x, y in zip(mins, maxs)]
            ts = [(i - p["xref"]) * p["xinc"] + p["xorigin"] for i in range(p["points"])]
            rows_by_ch[ch] = (ts, mins, maxs)
            all_v += mins + maxs
            series.append((ts, mins, maxs, COLORS[ch]))
        else:
            vals = [code_to_v(b, p) for b in data]
            ts = [(i - p["xref"]) * p["xinc"] + p["xorigin"] for i in range(len(vals))]
            rows_by_ch[ch] = (ts, vals)
            all_v += vals
            series.append((ts, vals, COLORS[ch]))
        clipped = sum(1 for b in data if b in (0, 255))
        st_ = stats(vals)
        if p["type"] == 1:  # peak-detect: extremes come from the min/max pairs
            st_["min"], st_["max"] = min(mins), max(maxs)
            st_["pp"] = st_["max"] - st_["min"]
        print(f"CH{ch}: {len(vals)} pts, dt={si(p['xinc'], 's')}, span={si(p['xinc'] * len(vals), 's')} | "
              f"min={si(st_['min'], 'V')} max={si(st_['max'], 'V')} pp={si(st_['pp'], 'V')} mean={si(st_['mean'], 'V')} "
              f"rms={si(st_['rms'], 'V')} acrms={si(st_['acrms'], 'V')}"
              + (f"  [{clipped} samples at ADC rail: clipped - increase V/div]" if clipped > 2 else ""))
        if ch in meas:
            print(f"  scope meas ({'full record' if a.record else 'screen window'}): {fmt_meas(meas[ch])}")
    # save CSV
    stem = a.name or "scope"
    if not a.no_save:
        cpath = out_path(a.out and os.path.splitext(a.out)[0] + ".csv", stem, "csv")
        with open(cpath, "w", newline="") as f:
            w = csv.writer(f)
            chs = sorted(rows_by_ch)
            hdr = ["t_s"]
            for ch in chs:
                hdr += [f"ch{ch}_min_V", f"ch{ch}_max_V"] if len(rows_by_ch[ch]) == 3 else [f"ch{ch}_V"]
            w.writerow(hdr)
            n = max(len(rows_by_ch[ch][0]) for ch in chs)
            for i in range(n):
                row = [f"{rows_by_ch[chs[0]][0][min(i, len(rows_by_ch[chs[0]][0]) - 1)]:.9g}"]
                for ch in chs:
                    cols = rows_by_ch[ch][1:]
                    for col in cols:
                        row.append(f"{col[i]:.5g}" if i < len(col) else "")
                w.writerow(row)
        print(f"csv saved : {cpath}")
        ppath = os.path.splitext(cpath)[0] + ".png"
        # plot: use the screen V/div of each channel to frame
        vmin, vmax = min(all_v), max(all_v)
        pad = (vmax - vmin) * 0.1 or 0.05
        lo, hi = vmin - pad, vmax + pad
        tmin = min(r[0][0] for r in rows_by_ch.values())
        tmax = max(r[0][-1] for r in rows_by_ch.values())
        title = f"OpenOSC frame {seq}  " + "  ".join(
            f"CH{ch} {si(fnum(s[f'ch{ch}_V_div']), 'V')}/div" for ch in sorted(chans)) + f"  {si(tb, 's')}/div  trig {s['trig_source']} {si(fnum(s['trig_level_V']), 'V')}"
        legend = "CH1 yellow  CH2 cyan  " + "  ".join(
            f"CH{ch} f={si(meas[ch]['frequency_Hz'], 'Hz')} pp={si(meas[ch]['peak_to_peak_V'], 'V')}" for ch in sorted(meas))
        plot_xy(ppath, series, title, lambda x: si(x, "s", 3), lambda y: si(y, "V", 3), (tmin, tmax), (lo, hi),
                extra_text=legend)
        print(f"plot saved: {ppath}")


def c_scope_meas(inst, a):
    inst.ensure("scope")
    if not a.record:
        set_window(inst, "screen")
    if a.snap:
        inst.cmd("WAV:SNAP", check=False)
    for ch in (a.channel or [1, 2]):
        inst.cmd(f"WAV:SOUR CHAN{ch}", check=False)
        r = inst.query(f"WAV:MEAS? {'REC' if a.record else 'SCR'}", 20)
        if r.upper() == "NAN":
            print(f"CH{ch}: unavailable ({inst.errors_str()})")
            continue
        print(f"CH{ch}: {fmt_meas(parse_meas(r))}")
        try:
            fc = inst.query(f"CHAN{ch}:FCNT?", 5)
            print(f"      hardware counter: {si(fnum(fc), 'Hz', 7)}")
        except Exception:
            pass
    try:
        print(f"counter quality: {inst.query('MEAS:FCNT:QUAL?', 5)}")
    except Exception:
        pass
    inst.errors()


def c_scope_fft(inst, a):
    inst.ensure("scope")
    if a.source:
        opts = menu_options(inst, "DISP", "FFTSOURCE") or []
        idx = next((i for i, n in enumerate(opts) if n.strip().upper() in (f"CH{a.source}", f"CHAN{a.source}")), None)
        if idx is None:
            print(f"(could not find CH{a.source} in FFT source options {opts})")
        else:
            inst.cmd(f"DISP:CONT FFTSOURCE,{idx}")
    if a.show:
        opts = menu_options(inst, "DISP", "VIEW") or []
        want = [i for i, n in enumerate(opts) if n.strip().upper() == a.show.upper()]
        if not want:
            raise ScpiError(f"view '{a.show}' not found; options: {opts}")
        inst.cmd(f"DISP:CONT VIEW,{want[0]}")
        time.sleep(1.5)
    blk = None
    for _ in range(10):
        inst.write("WAV:SPEC?")
        r = inst._reply(15)
        if isinstance(r, bytes):
            blk = r
            break
        inst.errors()
        time.sleep(0.5)
    if blk is None:
        opts = menu_options(inst, "DISP", "VIEW") or []
        raise ScpiError("no FFT on screen. Re-run with --show FFT (or 'Y-T+FFT'). View options: " + ", ".join(opts))
    e = blk.index(b"\n")
    hdr = blk[:e].decode().split(",")
    rev, chn, bins, binhz, peakhz, vpc, window, averaged = hdr[:8]
    bins, binhz, vpc = int(bins), fnum(binhz), fnum(vpc)
    mags = struct.unpack_from(f"<{bins}f", blk, e + 1)
    volts = [m * vpc if vpc else m for m in mags]
    unit = "V" if vpc else "codes"
    db = [20 * math.log10(max(v, 1e-12)) for v in volts]
    print(f"FFT {chn}: {bins} bins, {si(binhz, 'Hz')}/bin, span 0..{si(binhz * bins, 'Hz')}, window {window}, averaged {averaged}, "
          f"peak {si(fnum(peakhz), 'Hz')}")
    # top peaks (local maxima, skip DC)
    peaks = [(volts[i], i) for i in range(2, bins - 1) if volts[i] >= volts[i - 1] and volts[i] >= volts[i + 1]]
    peaks.sort(reverse=True)
    print("top peaks:")
    for v, i in peaks[:a.peaks]:
        print(f"  {si(i * binhz, 'Hz', 5):>12}  {si(v, unit, 4):>10}  ({20 * math.log10(max(v, 1e-12)):.1f} dB{unit})")
    if not a.no_save:
        cpath = out_path(a.out and os.path.splitext(a.out)[0] + ".csv", "fft", "csv")
        with open(cpath, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["freq_Hz", f"mag_{unit}", f"mag_dB{unit}"])
            for i, (v, d) in enumerate(zip(volts, db)):
                w.writerow([f"{i * binhz:.6g}", f"{v:.6g}", f"{d:.2f}"])
        ppath = os.path.splitext(cpath)[0] + ".png"
        lo = max(min(db), max(db) - 100)
        plot_xy(ppath, [(list(range(bins)), db, COLORS[int(chn[-1]) if chn[-1].isdigit() else 1])],
                f"FFT {chn} {window} avg {averaged}", lambda x: si(x * binhz, "Hz", 3), lambda y: f"{y:.0f}dB",
                (0, bins - 1), (lo, max(db) + 5))
        print(f"csv saved : {cpath}\nplot saved: {ppath}")


def c_scope_decode(inst, a):
    inst.ensure("scope")
    if a.protocol:
        inst.cmd(f"DEC:PROT {a.protocol.upper()}")
    for kv in a.set or []:
        k, v = kv.split("=", 1)
        inst.cmd(f"DEC:{k.upper()} {v}")
    if a.off:
        inst.cmd("DEC:PROT OFF")
        print("decoder off")
        return
    print(f"decoder: {inst.query('DEC:PROT?')}")
    if a.protocol or a.set:
        time.sleep(a.wait)
    res = inst.query("DEC:RES?", 10)
    if res.upper() == "NAN":
        print(f"result : not ready ({inst.errors_str()}) - make sure the signal is on the right channel and the scope is running")
        return
    print(f"result : {res}")
    blk = None
    inst.write("DEC:DATA?")
    r = inst._reply(30)
    text = r.decode(errors="replace") if isinstance(r, bytes) else r
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    print(f"events : {max(0, len(lines) - 1)} rows")
    for ln in lines[: a.show + 1]:
        print("  " + ln)
    if len(lines) > a.show + 1:
        print(f"  ... ({len(lines) - a.show - 1} more)")
    if not a.no_save and lines:
        p = out_path(a.out, "decode", "csv")
        with open(p, "w") as f:
            f.write(text if text.endswith("\n") else text + "\n")
        print(f"csv saved: {p}")
    inst.errors()


# --------------------------------------------------------------------------- commands: generator
def c_gen(inst, a):
    cmds = []
    if a.off:
        cmds.append("OUTP OFF")
    # duty is only accepted while the square wave is selected
    duty_first = a.duty is not None and a.func and a.func.upper() != "SQU" and inst.query("SOUR:FUNC?").upper().startswith("SQU")
    if duty_first:
        cmds.append(f"SOUR:PULS:DCYC {a.duty}")
    if a.func:
        cmds.append(f"SOUR:FUNC {a.func.upper()}")
    if a.freq:
        cmds.append(f"SOUR:FREQ {a.freq}")
    if a.amp:
        cmds.append(f"SOUR:VOLT {a.amp}")
    if a.duty is not None and not duty_first:
        cmds.append(f"SOUR:PULS:DCYC {a.duty}")
    if a.on:
        cmds.append("OUTP ON")
    for c in cmds:
        try:
            inst.cmd(c, opc=True, timeout=10)
        except ScpiError as e:
            if "DCYC" in c:
                raise ScpiError(f"{e} - duty can only be set while the square wave (SQU) is selected")
            raise
    state = inst.query("OUTP?")
    f = inst.query("SOUR:FUNC?")
    fr = fnum(inst.query("SOUR:FREQ?"))
    amp = inst.query("SOUR:VOLT?")
    duty = inst.query("SOUR:PULS:DCYC?")
    print(("applied: " + "; ".join(cmds) + "\n") if cmds else "", end="")
    print(f"generator: {f} {si(fr, 'Hz', 6)}, amplitude {si(fnum(amp), 'V')}, duty {fnum(duty):g}%, output {'ON' if state.strip() in ('1', 'ON') else 'OFF'}")
    inst.errors()


def c_gen_arb(inst, a):
    import random  # noqa: F401  (available to expressions)
    if a.file:
        with open(os.path.expanduser(a.file)) as f:
            vals = [float(x.split(",")[0]) for x in f if x.strip() and not x.strip().startswith("#")]
    else:
        ns = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
        ns["random"] = __import__("random").random
        vals = []
        for i in range(a.points):
            ns["x"] = i / a.points
            ns["i"] = i
            vals.append(float(eval(a.expr, {"__builtins__": {}}, ns)))  # noqa: S307 (local, agent-authored)
    if not a.codes:  # normalise -1..1 -> 0..4095
        lo, hi = (-1.0, 1.0) if not a.autoscale else (min(vals), max(vals))
        vals = [(v - lo) / ((hi - lo) or 1) * 4095 for v in vals]
    codes = [max(0, min(4095, int(round(v)))) for v in vals]
    payload = struct.pack(f"<{len(codes)}h", *codes)
    ln = str(len(payload))
    inst.write_raw(f"OUTP OFF;:SOUR:ARB:DATA #{len(ln)}{ln}".encode() + payload + b"\n")
    inst.opc(15)
    e = inst.errors()
    if e:
        raise ScpiError("SOUR:ARB:DATA: " + "; ".join(e))
    inst.cmd("SOUR:FUNC ARB", opc=True)
    if a.rate:
        inst.cmd(f"SOUR:ARB:SRAT {a.rate}", opc=True)
    if a.freq:
        inst.cmd(f"SOUR:FREQ {a.freq}", opc=True)
    if a.on:
        inst.cmd("OUTP ON", opc=True)
    print(f"loaded {inst.query('SOUR:ARB:POIN?')} points (codes {min(codes)}..{max(codes)}), source {inst.query('SOUR:ARB:SOUR?')}, "
          f"rate {si(fnum(inst.query('SOUR:ARB:SRAT?')), 'Sa/s')}, repetition {si(fnum(inst.query('SOUR:FREQ?')), 'Hz')}, "
          f"output {'ON' if inst.query('OUTP?') in ('1', 'ON') else 'OFF'}")


# --------------------------------------------------------------------------- commands: bode
def parse_si(text):
    """'100kHz' -> 1e5, '50 ms' -> 50 (unit-less magnitude in the option's own unit), '2.5M' -> 2.5e6."""
    import re
    m = re.match(r"\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*([GMkmunp]?)", str(text))
    if not m:
        return None
    v = float(m.group(1))
    mult = {"G": 1e9, "M": 1e6, "k": 1e3, "": 1, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12}[m.group(2)]
    unit = str(text)[m.end():].strip().lower()
    if unit.startswith("s") and m.group(2) == "m":  # '50 ms' rows are in ms already
        return v
    return v * mult


def nearest_option(opts, want):
    w = parse_si(want)
    if w is None:
        return None
    best, bi = None, None
    for i, o in enumerate(opts):
        v = parse_si(o)
        if v is None:
            continue
        d = abs(math.log10(max(v, 1e-12)) - math.log10(max(w, 1e-12))) if v > 0 and w > 0 else abs(v - w)
        if best is None or d < best:
            best, bi = d, i
    return bi


def c_bode(inst, a):
    inst.ensure("scope")
    st = inst.query("BODE:STAT?").split(",")
    if a.action == "status":
        print(f"bode: state={st[0]} points={st[1]} measured={st[2]} sweep={st[3]}")
        return
    if a.action == "stop":
        inst.cmd("BODE:ACT STOP")
        print("sweep stopped")
        return
    if a.action == "exit":
        inst.cmd("BODE:ACT EXIT")
        print("Bode panel closed")
        return
    if a.action in ("run", "setup"):
        inst.cmd("BODE:ACT OPEN", check=False)
        time.sleep(0.5)
        inst.cmd("BODE:ACT SETUP", check=False)
        time.sleep(0.3)
        inst.errors()
        for row, val in (("START", a.start), ("STOP", a.stop), ("SETTLE", a.settle), ("DENSITY", a.density),
                         ("AVERAGES", a.averages)):
            if val is None:
                continue
            opts = menu_options(inst, "BODE", row) or []
            idx = nearest_option(opts, val)
            if idx is None:
                raise ScpiError(f"{row}: cannot match {val} to options {opts}")
            inst.cmd(f"BODE:CONT {row},{idx}")
        print("setup: " + "  ".join(f"{r}={inst.query(f'BODE:CONT? {r}', 5)}" for r in ("START", "STOP", "DENSITY", "SETTLE", "AVERAGES", "DRIVE")))
        inst.errors()
        if a.action == "setup":
            return
        before = int(st[3]) if len(st) > 3 and st[3].isdigit() else -1
        inst.cmd("BODE:ACT RUN")
        t0 = time.time()
        last = None
        while True:
            time.sleep(1.0)
            st = inst.query("BODE:STAT?", 10).split(",")
            if st != last:
                print(f"  {time.time() - t0:5.0f}s state={st[0]} measured {st[2]}/{st[1]}")
                last = st
            if st[0] in ("DONE", "STOPPED", "FAILED") and (int(st[3]) != before or time.time() - t0 > 3):
                break
            if time.time() - t0 > a.timeout:
                print("timeout waiting for sweep; reading partial data")
                break
    # fetch data
    blk = inst.query_block("BODE:DATA?", 30)
    e = blk.index(b"\n")
    hdr = blk[:e].decode().split(",")
    n = int(hdr[2])
    rows = [struct.unpack_from("<fffI", blk, e + 1 + 16 * i) for i in range(n)]
    print(f"bode data: state={hdr[0]} points={hdr[1]} measured={n} sweep={hdr[3]}")
    if not rows:
        print("no points measured")
        return
    good = [(f, g, p, fl) for f, g, p, fl in rows if not (fl & 0x3F7)]
    if good:
        gmax = max(good, key=lambda r: r[1])
        print(f"peak gain {gmax[1]:.2f} dB at {si(gmax[0], 'Hz')}; gain range {min(r[1] for r in good):.2f}..{gmax[1]:.2f} dB")
        ref = good[0][1]
        for i in range(1, len(good)):
            g0, g1 = good[i - 1][1] - ref, good[i][1] - ref
            if (g0 > -3 >= g1) or (g0 < -3 <= g1):
                f0, f1 = good[i - 1][0], good[i][0]
                fx = f0 * (f1 / f0) ** ((-3 - g0) / ((g1 - g0) or 1))
                print(f"-3 dB (vs first point) crossing near {si(fx, 'Hz')}")
    for f, g, p, fl in rows[:: max(1, len(rows) // 25)]:
        ok = "" if not (fl & 0x3F7) else f"  flags=0x{fl:x} (invalid)"
        print(f"  {si(f, 'Hz', 5):>12} {g:8.2f} dB {p:8.1f} deg{ok}")
    p = out_path(a.out, "bode", "csv")
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["freq_Hz", "gain_dB", "phase_deg", "flags", "gain_valid", "phase_valid"])
        for fr, g, ph, fl in rows:
            w.writerow([f"{fr:.6g}", f"{g:.3f}", f"{ph:.2f}", fl, int(not (fl & 0x3F7)), int(not (fl & 0x3FF))])
    print(f"csv saved : {p}")
    if good:
        fs = [r[0] for r in good]
        gs = [r[1] for r in good]
        ps = [r[2] for r in good]
        glo, ghi = min(gs) - 3, max(gs) + 3
        ppath = os.path.splitext(p)[0] + ".png"
        plot_xy(ppath, [(fs, gs, COLORS[1]), (fs, ps, COLORS["phase"], "y2")], "Bode: gain dB (yellow), phase deg (orange)",
                lambda x: si(10 ** x, "Hz", 3), lambda y: f"{y:.0f}dB", (min(fs), max(fs)), (glo, ghi), xlog=True,
                y2={"lim": (-180, 180), "lab": lambda y: f"{y:.0f}"})
        print(f"plot saved: {ppath}")


# --------------------------------------------------------------------------- commands: files
def c_files(inst, a):
    if a.action == "list":
        folders = [a.folder.upper()] if a.folder else ["SCREENSHOTS", "LOGS", "CAPTURES", "DECODE", "FRA"]
        for fol in folders:
            start, total, entries = 0, None, []
            while total is None or start < total:
                r = inst.query(f'MMEM:CAT? "{fol}",{start}', 10)
                parts = next(csv.reader([r]))
                total, count = int(parts[0]), int(parts[1])
                vals = parts[2:]
                entries += [(vals[i], int(vals[i + 1])) for i in range(0, len(vals) - 1, 2)]
                if count == 0:
                    start += 1
                    inst.errors()
                else:
                    start += count
            print(f"{fol}: {len(entries)} file(s)")
            for n, sz in entries:
                print(f"  {fol}/{n}  {sz} bytes")
    elif a.action == "get":
        data = inst.query_block(f'MMEM:DATA? "{a.path}"', 120)
        name = os.path.basename(a.path)
        if a.gunzip and name.lower().endswith(".gz"):
            data = gzip.decompress(data)
            name = name[:-3]
        p = os.path.expanduser(a.out) if a.out else os.path.join(OUT_DIR, name)
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        print(f"saved {len(data)} bytes to {p}")
    elif a.action == "delete":
        inst.write(f'MMEM:DEL "{a.path}"')
        e = inst.errors()
        print("deleted" if not e else f"delete failed: {'; '.join(e)}")


# --------------------------------------------------------------------------- CLI
def build_parser():
    P = argparse.ArgumentParser(prog="openosc", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    P.add_argument("--host", help=f"IP or hostname (default: config/env OPENOSC_HOST, then {DEFAULT_HOST})")
    P.add_argument("--usb", nargs="?", const="", metavar="PORT", help="use USB CDC serial instead of Wi-Fi (auto-detect port)")
    sub = P.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("info", help="identity, capabilities, mode, wireless signal, generator/decoder/bode state")
    s.set_defaults(fn=c_info)
    s = sub.add_parser("mode", help="switch the screen: scope | dmm | gen")
    s.add_argument("target", choices=["scope", "dmm", "gen", "generator", "meter", "osc"])
    s.set_defaults(fn=c_mode)
    s = sub.add_parser("screenshot", help="save the live screen as PNG (320x240)")
    s.add_argument("-o", "--out")
    s.set_defaults(fn=c_screenshot)
    s = sub.add_parser("raw", help="send raw SCPI; queries print replies, blocks can be saved with -o")
    s.add_argument("commands", nargs="+")
    s.add_argument("-o", "--out")
    s.add_argument("--opc", action="store_true", help="wait *OPC? after each non-query command")
    s.add_argument("--timeout", type=float, default=15)
    s.set_defaults(fn=c_raw)
    s = sub.add_parser("errors", help="drain and print the SCPI error queue")
    s.set_defaults(fn=c_errors)
    s = sub.add_parser("key", help="press a panel key, e.g. key F1  or  key MENU 1200")
    s.add_argument("key")
    s.add_argument("ms", nargs="?", type=int)
    s.set_defaults(fn=c_key)
    s = sub.add_parser("remote", help="lock (on) / unlock (off) the front panel")
    s.add_argument("state", choices=["on", "off", "ON", "OFF"])
    s.set_defaults(fn=c_remote)
    s = sub.add_parser("settings", help="list/get/set device settings by path (SYST:SET)")
    s.add_argument("action", choices=["list", "get", "set"])
    s.add_argument("path", nargs="?", default="")
    s.add_argument("value", nargs="?")
    s.add_argument("--values", action="store_true", help="with list: also show current values")
    s.set_defaults(fn=c_settings)
    s = sub.add_parser("menu", help="read/write instrument menu rows (display, chan1, chan2, acq, meas, dmm, bode, ...)")
    s.add_argument("action", choices=["rows", "get", "set", "options"])
    s.add_argument("menu")
    s.add_argument("row", nargs="?")
    s.add_argument("value", nargs="?")
    s.set_defaults(fn=c_menu)
    s = sub.add_parser("action", help="scope actions: centerchannels resetpan triggermidpoint armsingle savecsv saveraw")
    s.add_argument("action", choices=["centerchannels", "resetpan", "triggermidpoint", "armsingle", "savecsv", "saveraw"])
    s.set_defaults(fn=c_action)

    # multimeter
    s = sub.add_parser("dmm", help="multimeter reading(s); optionally select function/range first")
    s.add_argument("function", nargs="?", help="vdc vac mvdc mvac adc aac madc maac res cont diode cap temp")
    s.add_argument("-n", "--count", type=int, default=1, help="number of readings")
    s.add_argument("-i", "--interval", type=float, default=0, help="seconds between readings")
    s.add_argument("-r", "--range", help="'auto' or a range index (see dmm-status)")
    s.add_argument("--latest", action="store_true", help="use MEAS? (latest, respects HOLD/REL) instead of waiting for a new reading")
    s.add_argument("--rel", choices=["on", "off"])
    s.add_argument("--hold", choices=["on", "off"])
    s.add_argument("--csv", nargs="?", const="auto", help="log to CSV (optional path)")
    s.add_argument("--settle", type=float, default=0.6, help="seconds to wait after a function change")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=c_dmm)
    s = sub.add_parser("dmm-sweep", help="hands-free probing: user touches points one after another; each contact is summarised")
    s.add_argument("function", nargs="?", default="diode", help="diode (default), res, cont, vdc, cap ...")
    s.add_argument("--labels", help="comma-separated names in touch order, e.g. 'pad2,pad4,pad5'")
    s.add_argument("--contacts", type=int, help="stop after this many contacts (default: number of labels)")
    s.add_argument("--threshold", type=float, help="|value| counted as contact (default: any non-OL; 0.05 for V/A)")
    s.add_argument("--min-samples", type=int, default=3, help="readings needed for a contact to count")
    s.add_argument("--hold-s", type=float, default=4, help="seconds to tell the user to hold each point")
    s.add_argument("--idle", type=float, default=8, help="stop this many seconds after the last contact")
    s.add_argument("--timeout", type=float, default=300)
    s.add_argument("--csv", nargs="?", const="auto")
    s.set_defaults(fn=c_dmm_sweep)
    s = sub.add_parser("dmm-status", help="function, range, hold/rel, stats, voltage warning, thermocouple")
    s.set_defaults(fn=c_dmm_status)
    s = sub.add_parser("dmm-stats", help="multimeter MIN/MAX/AVG statistics (or --reset)")
    s.add_argument("--reset", action="store_true")
    s.set_defaults(fn=c_dmm_stats)

    # scope shared options
    def scope_opts(p):
        for ch in (1, 2):
            p.add_argument(f"--ch{ch}", choices=["on", "off"], help=f"enable/disable CH{ch}")
            p.add_argument(f"--ch{ch}-scale", help="V/div at the probe tip, e.g. 0.5 or 200mV")
            p.add_argument(f"--ch{ch}-offset", help="vertical offset in V")
            p.add_argument(f"--ch{ch}-coupling", choices=["DC", "AC", "GND", "dc", "ac", "gnd"])
            p.add_argument(f"--ch{ch}-probe", help="probe ratio 1 10 50 100 500 1000 10000")
        p.add_argument("-t", "--timebase", help="s/div, e.g. 1ms, 20us")
        p.add_argument("--hpos", help="horizontal position / offset in s")
        p.add_argument("--depth", help="requested memory depth per channel (ACQ:MDEP)")
        p.add_argument("--trig-mode", choices=["EDGE", "PULS", "RUNT", "SLOP", "VID"])
        p.add_argument("--trig-source", choices=["CHAN1", "CHAN2"])
        p.add_argument("--trig-level", help="trigger level in V")
        p.add_argument("--trig-slope", choices=["POS", "NEG", "RFAL"])
        p.add_argument("--trig-sweep", choices=["AUTO", "NORM", "SING"])
        p.add_argument("--trig-pos", help="trigger position (TRIG:POS)")
        p.add_argument("--noise-reject", choices=["ON", "OFF"])

    s = sub.add_parser("scope-status", help="all scope settings and acquisition state in plain words")
    s.set_defaults(fn=c_scope_status)
    s = sub.add_parser("scope-setup", help="configure channels/timebase/trigger; --auto runs Auto Setup")
    scope_opts(s)
    s.add_argument("--auto", action="store_true", help="run AUToscale (Auto Setup) after applying options")
    s.add_argument("--run-state", choices=["run", "stop", "single", "force"])
    s.set_defaults(fn=c_scope_setup)
    s = sub.add_parser("scope-capture", help="capture waveforms -> stats, scope measurements, CSV and PNG plot")
    scope_opts(s)
    s.add_argument("--single", action="store_true", help="arm a single-shot capture and wait for the trigger")
    s.add_argument("--wait", type=float, default=10, help="seconds to wait for a single trigger before forcing")
    s.add_argument("--hold", action="store_true", help="with --single: leave the captured frame frozen on screen (default: resume)")
    s.add_argument("-p", "--points", type=int, default=4000, help="points per channel to transfer (0 = full record, slow over Wi-Fi)")
    s.add_argument("--peak", action="store_true", help="min/max (peak-detect) reduction instead of stride - catches narrow glitches")
    s.add_argument("--record", action="store_true", help="whole acquisition memory instead of the on-screen window "
                   "(at fast timebases the record is far longer than the screen)")
    s.add_argument("--name", help="file name stem")
    s.add_argument("-o", "--out", help="output path (CSV; PNG alongside)")
    s.add_argument("--no-save", action="store_true")
    s.set_defaults(fn=c_scope_capture)
    s = sub.add_parser("scope-meas", help="automatic measurements (freq, Vpp, rms, duty...) + hardware counter")
    s.add_argument("-c", "--channel", type=int, action="append", choices=[1, 2])
    s.add_argument("--record", action="store_true", help="full record instead of screen window")
    s.add_argument("--snap", action="store_true", help="request a fresh acquisition first")
    s.set_defaults(fn=c_scope_meas)
    s = sub.add_parser("scope-fft", help="read the FFT spectrum shown on screen (use --show FFT to switch view)")
    s.add_argument("--show", help="switch Display VIEW, e.g. FFT or 'Y-T+FFT' (see: menu options display VIEW)")
    s.add_argument("--source", type=int, choices=[1, 2])
    s.add_argument("--peaks", type=int, default=8)
    s.add_argument("-o", "--out")
    s.add_argument("--no-save", action="store_true")
    s.set_defaults(fn=c_scope_fft)
    s = sub.add_parser("decode", help="protocol decoder: --protocol UART --set UART:BAUD=9600 ... then read events")
    s.add_argument("--protocol", help="UART I2C SPI LIN CAN CANFD RS232 RS485 DMX512 ONEWIRE MODBUS WS2812 IR MDIO")
    s.add_argument("--set", action="append", metavar="KEY=VALUE", help="DEC:<KEY> <VALUE>, e.g. UART:BAUD=9600, THR:CHAN1=1.65")
    s.add_argument("--off", action="store_true")
    s.add_argument("--wait", type=float, default=1.5)
    s.add_argument("--show", type=int, default=20, help="rows to print")
    s.add_argument("-o", "--out")
    s.add_argument("--no-save", action="store_true")
    s.set_defaults(fn=c_scope_decode)

    # generator
    s = sub.add_parser("gen", help="signal generator: --func SIN --freq 1kHz --amp 2 --on / --off")
    s.add_argument("--func", choices=["SIN", "SQU", "TRI", "HALF", "POS", "RAMP", "ARB", "sin", "squ", "tri", "half", "pos", "ramp", "arb"])
    s.add_argument("--freq", help="e.g. 1000, 1kHz, 2.5MHz")
    s.add_argument("--amp", help="ZT706S amplitude, e.g. 2, 500mV (0.1 V steps)")
    s.add_argument("--duty", help="square-wave duty in %%")
    s.add_argument("--on", action="store_true")
    s.add_argument("--off", action="store_true")
    s.set_defaults(fn=c_gen)
    s = sub.add_parser("gen-arb", help="load an arbitrary waveform from an expression of x in [0,1) or a CSV")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--expr", help="python math expression returning -1..1, e.g. 'sin(2*pi*x)+0.3*sin(6*pi*x)'")
    g.add_argument("--file", help="CSV with one value per line")
    s.add_argument("--points", type=int, default=200, help="table length (ZT706S 20-255, ZT703S 2-1024)")
    s.add_argument("--codes", action="store_true", help="values are already DAC codes 0-4095")
    s.add_argument("--autoscale", action="store_true", help="scale min..max of the values to full range")
    s.add_argument("--rate", help="sample rate in Sa/s")
    s.add_argument("--freq", help="repetition frequency")
    s.add_argument("--on", action="store_true")
    s.set_defaults(fn=c_gen_arb)

    # bode
    s = sub.add_parser("bode", help="frequency-response sweep: gen->circuit in+CH1, circuit out->CH2")
    s.add_argument("action", choices=["run", "setup", "status", "data", "stop", "exit"])
    s.add_argument("--start", help="start frequency Hz")
    s.add_argument("--stop", help="stop frequency Hz")
    s.add_argument("--density", help="points per decade: 5 10 20 50")
    s.add_argument("--settle", help="settle time ms (0-2000)")
    s.add_argument("--averages", help="1 3 10")
    s.add_argument("--timeout", type=float, default=900)
    s.add_argument("-o", "--out")
    s.set_defaults(fn=c_bode)

    # files
    s = sub.add_parser("files", help="list/get/delete files saved on the meter (SCREENSHOTS LOGS CAPTURES DECODE FRA)")
    s.add_argument("action", choices=["list", "get", "delete"])
    s.add_argument("path", nargs="?", help="FOLDER/FILENAME for get/delete")
    s.add_argument("--folder")
    s.add_argument("--gunzip", action="store_true")
    s.add_argument("-o", "--out")
    s.set_defaults(fn=c_files)
    return P


def main(argv=None):
    P = build_parser()
    a = P.parse_args(argv)
    try:
        inst = connect(a)
    except ScpiError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    try:
        a.fn(inst, a)
        return 0
    except ScpiError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except socket.timeout:
        print("ERROR: timed out waiting for the instrument (slow capture, wrong mode, or link dropped). "
              "Try `openosc.py errors` and `openosc.py info`.", file=sys.stderr)
        return 1
    finally:
        inst.close()


if __name__ == "__main__":
    sys.exit(main())
