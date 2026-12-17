"""ctypes binding to the audio engine."""
import ctypes as C
import math
import os
from pathlib import Path

import numpy as np

RATE = 48000
SLOTS = ["ISO", "PEQ", "FILT", "DECK", "CRUSH", "MOD", "GATE", "ECHO", "VERB", "COMP"]
DIV_BEATS = [1 / 8, 1 / 6, 1 / 4, 1 / 3, 1 / 2, 3 / 4, 1, 1.5, 2, 4, 8, 16, 32]
LIN, LOG, INT, BOOL = range(4)
METERS = ["in_l", "in_r", "out_l", "out_r", "in_rms", "out_rms", "gr_comp", "gr_lim", "lufs_m", "lufs_s",
          "lufs_i", "tp", "corr", "load", "quantum", "running", "deck", "filter_side"]
DYN, SRC, DEV_DYN, COUNT = 18, 26, 38, 46


class _Param(C.Structure):
    _fields_ = [("name", C.c_char_p), ("unit", C.c_char_p), ("labels", C.c_char_p),
                ("lo", C.c_float), ("hi", C.c_float), ("default", C.c_float), ("curve", C.c_int)]


class Param:
    def __init__(self, index, raw):
        self.index = index
        self.name = raw.name.decode()
        self.unit = raw.unit.decode()
        self.labels = raw.labels.decode().split(",") if raw.labels else []
        self.lo, self.hi, self.default, self.curve = raw.lo, raw.hi, raw.default, raw.curve

    def norm(self, v):
        v = min(max(v, self.lo), self.hi)
        if self.curve == LOG:
            return math.log(v / self.lo) / math.log(self.hi / self.lo)
        return (v - self.lo) / (self.hi - self.lo)

    def denorm(self, n):
        n = min(max(n, 0.0), 1.0)
        if self.curve == LOG:
            return self.lo * (self.hi / self.lo) ** n
        v = self.lo + n * (self.hi - self.lo)
        return float(math.floor(v + 0.5)) if self.curve >= INT else v

    def text(self, v):
        if self.curve == BOOL:
            return "ON" if v >= 0.5 else "OFF"
        if self.labels:
            return self.labels[int(v)]
        u = self.unit
        if u == "dB":
            return "-INF" if self.lo == -60 and self.hi == 12 and v <= -59.5 else f"{v:+.1f}"
        if u == "Hz":
            return f"{v / 1000:.2f}k" if v >= 1000 else f"{v:.0f}" if v >= 100 else f"{v:.2f}"
        if u == "%":
            return f"{v * 100:.0f}%"
        if u == "ms":
            return f"{v:.0f}ms" if v >= 100 else f"{v:.1f}ms"
        if self.curve == INT:
            return f"{int(v)}"
        return f"{v:.2f}{u if u in ('s', 'x', ':1') else ''}"

    def parse(self, s):
        """Reads console input: 240, 2.4k, 35%, +3, on, 1/8D."""
        s = s.strip()
        low = s.lower()
        if self.labels:
            for i, name in enumerate(self.labels):
                if name.lower() == low:
                    return float(i)
        if self.curve == BOOL and low in ("on", "off", "1", "0"):
            return float(low in ("on", "1"))
        if low in ("-inf", "kill") and self.unit == "dB":
            return self.lo
        scale = 1.0
        for suffix, k in (("khz", 1000), ("hz", 1), ("db", 1), ("ms", 1), ("%", 0.01), ("k", 1000), ("s", 1), ("x", 1)):
            if low.endswith(suffix):
                low, scale = low[: -len(suffix)], k
                break
        v = float(low) * scale
        if not math.isfinite(v):
            raise ValueError(s)
        return v


class Engine:
    def __init__(self):
        path = os.environ.get("DJYX_LIB") or Path(__file__).resolve().parent.parent / "build" / "libdjyx.so"
        lib = self.lib = C.CDLL(str(path))
        ptr, fp = C.c_void_p, C.POINTER(C.c_float)
        sig = {
            "new": (ptr, []), "free": (None, [ptr]), "start": (C.c_int, [ptr, C.c_int]), "stop": (None, [ptr]),
            "count": (C.c_int, [ptr]), "param": (None, [ptr, C.c_int, C.POINTER(_Param)]),
            "set": (None, [ptr, C.c_int, C.c_float]), "order": (C.c_int, [ptr, C.c_uint64]),
            "clock": (None, [ptr, C.c_double, C.c_double, C.c_double]), "reset": (None, [ptr, C.c_int]),
            "meters": (C.c_int, [ptr, fp, C.POINTER(C.c_double), C.POINTER(C.c_uint64)]),
            "live": (None, [ptr, fp]), "history": (None, [ptr, C.c_int, C.c_uint64, fp, C.c_int]),
            "process": (None, [ptr, fp, fp, fp, fp, C.c_int]),
        }
        for name, (res, args) in sig.items():
            fn = getattr(lib, "djyx_" + name)
            fn.restype, fn.argtypes = res, args
        self._fp = fp
        self.h = lib.djyx_new()
        self.params = []
        for i in range(lib.djyx_count(self.h)):
            raw = _Param()
            lib.djyx_param(self.h, i, raw)
            self.params.append(Param(i, raw))
        self.by_name = {p.name: p for p in self.params}
        self.values = {p.name: p.default for p in self.params}
        self.order = list(range(len(SLOTS)))
        self.live = np.array([p.norm(p.default) for p in self.params], np.float32)
        self.meters = np.full(COUNT, -100, np.float32)
        self.meters[6:8] = self.meters[12:] = 0
        self.beat, self.frame = 0.0, 0
        self.bpm = 120.0

    def _ptr(self, a):
        return a.ctypes.data_as(self._fp)

    def start(self, quantum=512):
        return bool(self.lib.djyx_start(self.h, quantum))

    def stop(self):
        self.lib.djyx_stop(self.h)

    def close(self):
        if self.h:
            self.lib.djyx_free(self.h)
            self.h = None

    def set(self, name, value):
        p = self.by_name[name]
        n = p.norm(float(value))
        self.values[name] = p.denorm(n)
        self.lib.djyx_set(self.h, p.index, n)

    def get(self, name):
        return self.values[name]

    def live_value(self, name):
        p = self.by_name[name]
        return p.denorm(float(self.live[p.index]))

    def set_order(self, order):
        code = sum(m << (4 * i) for i, m in enumerate(order))
        if self.lib.djyx_order(self.h, code):
            self.order = list(order)

    def set_clock(self, bpm, anchor, base):
        self.bpm = bpm
        self.lib.djyx_clock(self.h, bpm, anchor, base)

    def reset(self, state=False):
        self.lib.djyx_reset(self.h, int(state))

    def poll(self):
        beat, frame = C.c_double(), C.c_uint64()
        self.lib.djyx_meters(self.h, self._ptr(self.meters), beat, frame)
        self.lib.djyx_live(self.h, self._ptr(self.live))
        self.beat, self.frame = beat.value, frame.value

    def meter(self, name):
        return float(self.meters[METERS.index(name)])

    def history(self, output, n, end=None):
        a = np.empty((n, 2), np.float32)
        self.lib.djyx_history(self.h, int(output), self.frame if end is None else end, self._ptr(a), n)
        return a

    def process(self, x, chunk=512):
        """Offline render of an (n, 2) float array."""
        x = np.ascontiguousarray(x, np.float32)
        out = np.empty_like(x)
        for i in range(0, len(x), chunk):
            l, r = x[i:i + chunk, 0].copy(), x[i:i + chunk, 1].copy()
            a, b = np.empty_like(l), np.empty_like(r)
            self.lib.djyx_process(self.h, *map(self._ptr, (l, r, a, b)), len(l))
            out[i:i + chunk, 0], out[i:i + chunk, 1] = a, b
        return out


# Response of the engine's filters, evaluated exactly on the digital frequency axis.
def svf_response(kind, f, q, db, freqs):
    g = math.tan(math.pi * min(max(f, 5), RATE * 0.49) / RATE)
    k, a = 1 / q, 10 ** (db / 40)
    if kind == 0:
        k = 1 / (q * a)
        m = (1, k * (a * a - 1), 0)
    elif kind == 1:
        g /= math.sqrt(a)
        m = (1, k * (a - 1), a * a - 1)
    elif kind == 2:
        g *= math.sqrt(a)
        m = (a * a, k * (1 - a) * a, 1 - a * a)
    else:
        m = {3: (0, 0, 1), 4: (1, -k, -1), 5: (1, -k, 0), 6: (0, k, 0)}[kind]
    s = 1j * np.tan(np.pi * np.minimum(freqs, RATE * 0.499) / RATE) / g
    return m[0] + (m[1] * s + m[2]) / (s * s + k * s + 1)
