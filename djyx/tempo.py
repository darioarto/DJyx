"""Tempo and beat-phase tracking from the engine's input history."""
import numpy as np

from .core import RATE

HOP, WIN = 512, 1024
FPS = RATE / HOP
SECONDS = 10


class Tempo:
    def __init__(self):
        self.env = np.zeros(int(FPS * SECONDS), np.float32)
        self.low = np.zeros_like(self.env)
        self.prev = None
        self.next = 0
        self.win = np.hanning(WIN).astype(np.float32)
        self.bpm, self.conf = 0.0, 0.0
        self.filled = 0

    def feed(self, engine):
        """Consumes every complete hop since the last call."""
        end = engine.frame
        if self.next == 0 or end < self.next - HOP or end - self.next > 60000:
            self.next, self.prev = end, None
            self.filled = 0
            return
        hops = (end - self.next) // HOP
        if hops <= 0:
            return
        stop = self.next + hops * HOP
        x = engine.history(False, hops * HOP + WIN - HOP, stop).mean(axis=1)
        frames = np.lib.stride_tricks.sliding_window_view(x, WIN)[::HOP] * self.win
        mag = np.log1p(200 * np.abs(np.fft.rfft(frames, axis=1))[:, 1:340])
        for m in mag:
            rise = np.zeros(1) if self.prev is None else np.maximum(m - self.prev, 0)
            flux = float(0.4 * rise.mean() + rise[:5].mean())  # kicks outweigh hats
            self.prev = m
            self.env[:-1] = self.env[1:]
            self.env[-1] = flux
            self.low[:-1] = self.low[1:]
            self.low[-1] = rise[:4].mean()
        self.filled = min(self.filled + hops, len(self.env))
        self.next = stop

    def estimate(self):
        """Returns (bpm, frame of a recent beat, confidence) or None."""
        if self.filled < FPS * 4:
            return None
        k = np.ones(17) / 17
        e, low = (np.maximum(a - np.convolve(a, k, "same"), 0)
                  for a in (x[-self.filled:].astype(np.float64) for x in (self.env, self.low)))
        if e.sum() < 1e-3:
            return None
        n = len(e)
        ac = np.fft.irfft(np.abs(np.fft.rfft(e, 4 * n)) ** 2)[:n]
        ac /= np.maximum(n - np.arange(n), n * 0.2)
        bpms = np.arange(70, 180, 0.1)
        lag = 60 * FPS / bpms
        at = np.arange(n)
        ac = np.convolve(ac, [0.25, 0.5, 0.25], "same")
        one, two, four = (np.interp(np.minimum(lag * m, n - 2), at, ac) for m in (1, 2, 4))
        # A true beat period repeats at one, two and four beats; 3:2 candidates fail at least one.
        score = np.minimum(np.minimum(one, two), four) + 0.25 * one
        score *= np.exp(-0.5 * (np.log2(bpms / 126) / 0.8) ** 2)
        coarse = bpms[int(np.argmax(score))]

        # Refine tempo and phase together by folding the envelope onto a beat comb.
        t = np.arange(n)
        best = (0, coarse)
        for bpm in np.arange(coarse - 1.2, coarse + 1.2, 0.05):
            z = np.sum(e * np.exp(-2j * np.pi * t * bpm / (60 * FPS)))
            z2 = np.sum(e * np.exp(-4j * np.pi * t * bpm / (60 * FPS)))
            v = abs(z) + 0.5 * abs(z2)
            if v > best[0]:
                best = (v, bpm)
        bpm = best[1]
        period = 60 * FPS / bpm
        slot = ((t % period) / period * 64).astype(int) % 64

        def fold(v):
            b = np.bincount(slot, v, 64)
            return np.convolve(np.r_[b[-3:], b, b[:3]], [1, 2, 3, 4, 3, 2, 1], "same")[3:-3]

        # The kick says which half of the beat it is; the full band then gives the exact moment.
        kick, full = fold(low + 0.05 * e), fold(e)
        near = (int(np.argmax(kick)) + np.arange(-10, 5)) % 64
        at = int(near[np.argmax(full[near])])
        phase = (at + 0.5) / 64 * period
        peak = float(kick.max() / max(kick.mean(), 1e-9))
        self.bpm, self.conf = float(bpm), float(np.clip((peak - 1.2) / 3, 0, 1))
        # Flux peaks when the onset enters the window; that is half a hop before the frame's end.
        last = phase + np.floor((n - 1 - phase) / period) * period
        frame = self.next - (n - 1 - last) * HOP - HOP * 0.75
        return self.bpm, frame, self.conf
