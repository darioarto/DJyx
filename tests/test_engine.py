"""Offline measurements of the engine. Run with: make test"""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from djyx.core import RATE, Engine, svf_response  # noqa: E402
from djyx.tempo import Tempo  # noqa: E402

LAT = 106
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name:<44} {detail}")


def db(x):
    return 20 * np.log10(np.maximum(np.abs(x), 1e-9))


def stereo(x):
    return np.stack([x, x], 1).astype(np.float32)


def engine(**kw):
    e = Engine()
    for k, v in kw.items():
        e.set(k.replace("__", "."), v)
    e.process(np.zeros((RATE // 2, 2), np.float32))
    return e


def response(e, n=1 << 16, ch=0):
    x = np.zeros((n, 2), np.float32)
    x[0] = 0.25
    return np.fft.rfft(e.process(x)[:, ch]) / 0.25, np.fft.rfftfreq(n, 1 / RATE)


def tone(f, sec, amp=0.5):
    return amp * np.sin(2 * np.pi * f * np.arange(int(sec * RATE)) / RATE)


rng = np.random.default_rng(1)

h, f = response(engine(iso__on=0))
band = (f > 60) & (f < 20000)
check("flat path is transparent", np.abs(db(h[band])).max() < 0.05, f"{np.abs(db(h[band])).max():.4f} dB")
h, f = response(engine())
check("isolator sums flat", np.abs(db(h[band])).max() < 0.05, f"{np.abs(db(h[band])).max():.4f} dB")
h, f = response(engine(iso__klow=1))
check("low kill, 50 Hz", db(h[np.argmin(abs(f - 50))]) < -45, f"{db(h[np.argmin(abs(f - 50))]):.1f} dB")

worst = 0
for kind in range(7):
    e = engine(iso__on=0, eq4__type=kind, eq4__freq=900, eq4__q=1.4, eq4__gain=9)
    h, f = response(e)
    want = svf_response(kind, 900, 1.4, 9, f)
    m = band & (db(want) > -50)
    worst = max(worst, np.abs(db(h[m]) - db(want[m])).max())
check("drawn EQ curve matches the audio", worst < 0.1, f"{worst:.4f} dB")

e = engine(iso__on=0, dq4__freq=900, dq4__q=1.4, dq4__gain=6, eq6__freq=4000, eq6__gain=-8, dq__gain=-5)
h, f = response(e)
want = svf_response(0, 900, 1.4, 6, f) * svf_response(0, 4000, 0.71, -8, f) * 10 ** (-5 / 20)
err = np.abs(db(h[band]) - db(want[band])).max()
check("mix and device EQ add up, with preamp", err < 0.1, f"{err:.4f} dB")
e = engine(iso__on=0, dq5__freq=1000, dq5__q=4, dq__listen=5)
h, f = response(e)
at = lambda hz: db(h[np.argmin(abs(f - hz))])
check("listening to a band isolates it", abs(at(1000)) < 0.2 and at(100) < -28 and at(10000) < -28, f"{at(100):.0f} / {at(1000):.1f} / {at(10000):.0f} dB")

e = engine(iso__on=0, eq5__freq=1000, eq5__range=-12, eq5__thr=-40)
y = e.process(stereo(tone(1000, 2)))
cut = db(np.abs(y[-RATE // 2:]).max()) - db(0.5)
check("dynamic EQ cuts above threshold", -13 < cut < -10, f"{cut:.1f} dB")

spec = np.fft.rfft(rng.normal(0, 0.8, RATE * 4))
spec[int(len(spec) * 18 / 24):] = 0  # music-like bandwidth
x = stereo(np.fft.irfft(spec))
e = engine(in__gain=12)
y = e.process(x)
n = 1 << 16
over = np.abs(np.fft.irfft(np.fft.rfft(y[RATE:RATE + n, 0]), n * 8) * 8)[8000:-8000].max()
check("limiter holds the ceiling", np.abs(y).max() <= 10 ** (-1 / 20) and db(over) < -0.7,
      f"sample {db(np.abs(y).max()):.2f}, true {db(over):.2f} dB")

e = engine(iso__on=0)
y = e.process(stereo(tone(997, 8, 10 ** (-23 / 20))))
e.poll()
check("LUFS calibration (-23 expected)", abs(e.meter("lufs_s") + 23) < 0.1 and abs(e.meter("lufs_i") + 23) < 0.2,
      f"short {e.meter('lufs_s'):.2f}, integrated {e.meter('lufs_i'):.2f}")

e = engine(iso__on=0, mst__lim=0)
e.set_clock(120, 0, 0)
x = stereo(rng.normal(0, 0.1, RATE * 3))
dry = engine(iso__on=0, mst__lim=0).process(x)[:, 0]
e.process(x[:RATE])
e.set("deck.roll", 1)
y = e.process(x[RATE:2 * RATE])[:, 0]
a, b = y[12200:17800], y[24200:29800]
check("1/8 roll repeats every 12000 samples", np.corrcoef(a, b)[0, 1] > 0.999, f"r={np.corrcoef(a, b)[0, 1]:.5f}")
e.set("deck.roll", 0)
y = e.process(x[2 * RATE:])[:, 0]
check("roll release returns in sync", np.allclose(y[1000:], dry[2 * RATE + 1000:], atol=1e-5),
      f"err {np.abs(y[1000:] - dry[2 * RATE + 1000:]).max():.6f}")

e = engine(iso__on=0, mst__lim=0)
e.process(x[:RATE])
e.set("deck.rev", 1)
y = e.process(x[RATE:RATE + 24000])[:, 0]
rev = x[:RATE, 0][::-1]
r = max(np.corrcoef(y[1000:20000], rev[1000 - LAT + k:20000 - LAT + k])[0, 1] for k in range(-4, 5))
check("reverse plays backwards", r > 0.999, f"r={r:.5f}")
e.set("deck.rev", 0)
e.set("deck.brake", 1)
y = e.process(stereo(tone(200, 3)))
check("brake stops", np.abs(y[-RATE:]).max() < 1e-4)

e = engine(iso__on=0, mst__lim=0, echo__on=1, echo__mix=1, echo__ping=0, echo__hp=20, echo__lp=20000)
e.set_clock(120, 0, 0)
e.process(np.zeros((RATE * 2, 2), np.float32))
x = np.zeros((RATE, 2), np.float32)
x[0] = 0.5
y = np.abs(e.process(x)[:, 0])
at = 2000 + int(np.argmax(y[2000:]))
check("1/8D echo at 120 BPM lands on 18000", abs(at - 18000 - LAT) <= 3, f"{at - LAT}")

e = engine(iso__on=0, mst__lim=0, verb__on=1, verb__mix=1, verb__decay=2, verb__damp=20000, verb__size=1)
x = np.zeros((RATE * 4, 2), np.float32)
x[0] = 0.8
y = e.process(x)[:, 0]
en = np.cumsum((y[::-1].astype(np.float64)) ** 2)[::-1]
d = 10 * np.log10(en / en[2000])
t30 = (np.argmax(d < -35) - np.argmax(d < -5)) / RATE * 2
check("reverb RT60 (2 s requested)", 1.5 < t30 < 2.3, f"{t30:.2f} s")

e = engine(iso__on=0, mx1__src=1, mx1__amt=0.5, lfo1__sync=0, lfo1__hz=4)
e.set("mx1.dst", e.by_name["mst.gain"].index + 1)
e.set("mst.gain", -24)
y = e.process(stereo(tone(1000, 2)))[:, 0]
env = np.abs(y[RATE:RATE * 2]).reshape(-1, 480).max(1)
peak = np.argmax(np.abs(np.fft.rfft(env - env.mean())))
check("LFO modulates a parameter at 4 Hz", peak == 4, f"{peak} Hz")

e = engine()
x = stereo(tone(220, 2, 0.3))
a = e.process(x)
e.set_order([9, 8, 7, 6, 5, 4, 3, 2, 1, 0])
b = e.process(x)[:, 0]
jump = np.abs(np.diff(b)).max()
check("repatching the chain does not click", jump < 0.02, f"max step {jump:.4f}")

e = Engine()
bad = 0
for k in range(60):
    for p in e.params:
        if rng.random() < 0.3:
            e.set(p.name, p.denorm(rng.random()))
    e.set_order(list(rng.permutation(10)))
    e.set_clock(float(rng.uniform(40, 220)), 0, 0)
    e.set("mst.lim", 1)
    for i in range(1, 17):
        e.set(f"mx{i}.dst", rng.integers(0, e.by_name["mst.lim"].index + 1))
    y = e.process(stereo(rng.normal(0, 0.3, RATE // 2)), int(rng.integers(1, 2000)))
    bad += (not np.isfinite(y).all()) or np.abs(y).max() > 1.0
check("random patches stay finite and limited", bad == 0, f"{bad}/60 bad")

e = engine()
x = np.full((4800, 2), np.nan, np.float32)
e.process(x)
y = e.process(stereo(tone(500, 1)))
check("recovers from NaN input", np.isfinite(y).all() and np.abs(y[-9600:]).max() > 0.4)

e = engine(**{k + "__on": 1 for k in ("crush", "mod", "gate", "echo", "verb", "comp")})
x = stereo(rng.normal(0, 0.2, RATE * 10))
t = time.perf_counter()
e.process(x)
t = (time.perf_counter() - t) / 10
check("CPU with every module on", t < 0.15, f"{t * 100:.1f}% of one core")

for bpm in (86, 124.5, 174):
    e, tr = Engine(), Tempo()
    n = RATE * 12
    x = rng.normal(0, 0.004, n)
    off = 7000
    for k in range(200):
        s = int(off + k * RATE * 60 / bpm)
        if s + 6000 > n:
            break
        d = np.exp(-np.arange(6000) / 900)
        x[s:s + 6000] += 0.6 * d * np.sin(2 * np.pi * 55 * np.arange(6000) / RATE)
        x[s:s + 600] += 0.2 * rng.normal(0, 1, 600) * np.exp(-np.arange(600) / 90)
        h = int(s + RATE * 30 / bpm)
        if h + 800 < n:
            x[h:h + 800] += 0.12 * rng.normal(0, 1, 800) * np.exp(-np.arange(800) / 150)
    for i in range(0, n, 1600):
        e.process(stereo(x[i:i + 1600]))
        e.poll()
        tr.feed(e)
    got, frame, conf = tr.estimate()
    per = RATE * 60 / bpm
    err = ((frame - off + per / 2) % per - per / 2) / RATE * 1000
    check(f"tempo {bpm} BPM", abs(got - bpm) < 0.3 and abs(err) < 15, f"{got:.2f} BPM, phase {err:+.1f} ms, conf {conf:.2f}")

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
