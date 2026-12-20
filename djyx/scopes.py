"""Displays fed by the engine history: waveform, EQ analyser, goniometer and level meters."""
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QWidget

from . import theme as T
from .core import DEV_DYN, DYN, RATE, svf_response
from .widgets import elapsed, mod_menu, painter

FFT = 8192


class Wave(QWidget):
    """Scrolling input waveform coloured by band, with the beat grid on top."""
    HOP, COLS = 256, 1900

    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setFixedHeight(72)
        self.data = np.zeros((self.COLS, 3), np.float32)
        self.next = 0
        f = np.fft.rfftfreq(512, 1 / RATE)
        self.bands = [(f > 0) & (f < 200), (f >= 200) & (f < 2500), f >= 2500]
        self.win = np.hanning(512).astype(np.float32)

    def tick(self):
        e = self.rig.e
        if self.next == 0 or e.frame - self.next > 60000 or e.frame < self.next:
            self.next = e.frame
        hops = (e.frame - self.next) // self.HOP
        if hops > 0:
            self.next += hops * self.HOP
            x = e.history(False, hops * self.HOP + 256, self.next).mean(axis=1)
            fr = np.lib.stride_tricks.sliding_window_view(x, 512)[::self.HOP] * self.win
            mag = np.abs(np.fft.rfft(fr, axis=1)) ** 2
            v = np.stack([np.sqrt(mag[:, b].sum(axis=1)) for b in self.bands], 1) / 110 * [1.0, 1.4, 2.4]
            hops = min(hops, self.COLS)
            self.data = np.roll(self.data, -hops, axis=0)
            self.data[-hops:] = np.minimum(v[-hops:], 1)
        self.update()

    def paintEvent(self, _):
        w, h = self.width(), self.height()
        n = min(w, self.COLS)
        d = self.data[-n:] ** 0.8
        mid = h / 2
        y = np.abs(np.arange(h)[:, None] - mid + 0.5) / (mid - 4)
        img = np.empty((h, n), np.uint32)
        img[:] = 0xFF0B0E0F
        for band, c in ((0, 0xFF8C3A1E), (1, 0xFF86ADBF), (2, 0xFFE9E6DA)):
            img[y < d[None, :, band] * (1, 0.78, 0.5)[band]] = c
        p = QPainter(self)
        p.fillRect(self.rect(), T.WELL)
        p.drawImage(w - n, 0, QImage(img.tobytes(), n, h, n * 4, QImage.Format.Format_RGB32))
        e = self.rig.e
        if e.bpm > 0:
            per = RATE * 60 / e.bpm / self.HOP
            now = self.rig._beat_at(self.next)
            b = math.floor(now)
            p.setFont(T.font(10))
            while (x := w - (now - b) * per) > 0:
                bar = b % 4 == 0
                p.setPen(T.alpha(T.TEXT, 150 if bar else 45))
                p.drawLine(int(x), 0, int(x), h if bar else 8)
                if bar:
                    p.setPen(T.DIM)
                    p.drawText(int(x) + 4, 11, str((b // 4) % 4 + 1))
                b -= 1
        p.setPen(T.LINE)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class EqGraph(QWidget):
    """Analyser and EQ editor. Wheel sets Q; Shift-drag sets the dynamic range.
    Dragging with the middle button plays only what the band touches."""
    selected = Signal(int)
    view = False
    LO, HI, SPAN = 20.0, 20000.0, 27.0

    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setMinimumSize(500, 250)
        self.sel, self.drag = 3, None
        self.freqs = np.geomspace(self.LO, self.HI, 420)
        self.win = np.hanning(FFT).astype(np.float32)
        self.bins = np.fft.rfftfreq(FFT, 1 / RATE)
        self.edges = np.searchsorted(self.bins, self.freqs)
        self.spec = [np.full(420, -100.0), np.full(420, -100.0)]
        self.target = [np.full(420, -100.0), np.full(420, -100.0)]
        self.seen, self.dt = -1, 0.025
        self.tilt = 3 * np.log2(self.freqs / 1000)  # pink material reads flat

    def x(self, f):
        return math.log(f / self.LO) / math.log(self.HI / self.LO) * self.width()

    def y(self, db):
        return self.height() / 2 - db / self.SPAN * self.height() / 2

    def tick(self):
        e = self.rig.e
        self.dt = elapsed(self)
        if e.frame != self.seen:  # new sound: the screen may refresh faster than it arrives
            self.seen = e.frame
            for k in (0, 1):
                x = e.history(k, FFT).mean(axis=1) * self.win
                m = np.abs(np.fft.rfft(x)) / (FFT / 4)
                v = np.interp(self.freqs, self.bins, m)
                top = np.maximum.reduceat(m, np.minimum(self.edges, len(m) - 1))
                wide = np.r_[np.diff(self.edges) > 1, True]
                self.target[k] = 20 * np.log10(np.where(wide, np.maximum(v, top), v) + 1e-7) + self.tilt
        f = self.dt / 0.025  # rates below were tuned at 40 refreshes a second
        up, down = 1 - 0.4 ** f, 1 - 0.87 ** f
        for k in (0, 1):
            s, t = self.spec[k], self.target[k]
            self.spec[k] = np.where(t > s, s + up * (t - s), s + down * (t - s))
        self.update()

    def _path(self, ys):
        xs = np.linspace(0, self.width(), len(ys))
        return QPolygonF([QPointF(a, b) for a, b in zip(xs.tolist(), np.clip(ys, -10, self.height() + 10).tolist())])

    def curve(self, i, dyn=0.0, layer=None):
        g = lambda k: self.rig.e.live_value(f"{layer or self.rig.layer}{i}.{k}")
        return svf_response(int(g("type")), g("freq"), g("q"), g("gain") + dyn, self.freqs)

    def paintEvent(self, _):
        p = painter(self)
        w, h, rig = self.width(), self.height(), self.rig
        p.fillRect(self.rect(), T.WELL)
        p.setFont(T.font(10))
        for f in (30, 40, 50, 60, 80, 100, 200, 300, 400, 600, 800, 1000, 2000, 3000, 4000, 6000, 8000, 10000):
            major = f in (50, 100, 200, 1000, 2000, 10000)
            x = int(self.x(f))
            p.setPen(T.LINE if major else T.GRID)
            p.drawLine(x, 0, x, h)
            if major:
                p.setPen(T.DIM)
                p.drawText(x + 4, h - 5, f"{f // 1000}k" if f >= 1000 else str(f))
        for d in (-18, -12, -6, 0, 6, 12, 18):
            p.setPen(T.LINE if d == 0 else T.GRID)
            p.drawLine(0, int(self.y(d)), w, int(self.y(d)))
            p.setPen(T.DIM)
            p.drawText(4, int(self.y(d)) - 3, f"{d:+d}")

        level = lambda s: (-s - 6) / 78 * h
        inp = QPainterPath()
        inp.addPolygon(self._path(level(self.spec[0])))
        inp.lineTo(w, h)
        inp.lineTo(0, h)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)  # a soft edge is invisible here and costs several ms
        p.fillPath(inp, T.alpha(T.TRACE, 34))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(T.alpha(T.TRACE, 190), 1))
        p.drawPolyline(self._path(level(self.spec[1])))

        if rig.get("iso.on") > 0.5:
            f1, f2 = rig.e.live_value("iso.f1"), rig.e.live_value("iso.f2")
            edges = (0, self.x(f1), self.x(f2), w)
            for i, b in enumerate(("low", "mid", "high")):
                dead = rig.e.live_value("iso.k" + b) > 0.5 or rig.e.live_value("iso." + b) <= -59
                if dead:
                    p.fillRect(QRectF(edges[i], 0, edges[i + 1] - edges[i], h), T.alpha(T.KILL, 38))
            p.setPen(QPen(T.FAINT, 1, Qt.PenStyle.DashLine))
            for x in edges[1:3]:
                p.drawLine(int(x), 0, int(x), h)

        pos = rig.e.live_value("filt.pos")
        if rig.get("filt.on") > 0.5 and abs(pos) > 0.002:
            f = 20 * 450 ** pos if pos > 0 else 20000 * 0.003 ** -pos
            r = svf_response(4 if pos > 0 else 3, f, rig.e.live_value("filt.res"), 0, self.freqs)
            if rig.get("filt.slope") > 0.5:
                r = r * svf_response(4 if pos > 0 else 3, f, 0.6, 0, self.freqs)
            a = min(1, abs(pos) / 0.04)
            p.setPen(QPen(T.MOD, 1.5))
            p.drawPolyline(self._path(self.y(0) - 20 * np.log10(np.abs(1 - a + a * r) + 1e-6) / self.SPAN * h / 2))

        # The other layer stays visible as a thin grey line.
        other = "dq" if rig.layer == "eq" else "eq"
        dyn = DYN if rig.layer == "eq" else DEV_DYN
        if rig.get(f"{other}.on") > 0.5:
            back = np.ones(len(self.freqs), complex)
            for i in range(1, 9):
                if rig.get(f"{other}{i}.on") > 0.5 and rig.get(f"{other}{i}.ch") == 0:
                    back = back * self.curve(i, layer=other)
            p.setPen(QPen(T.DIM, 1))
            p.drawPolyline(self._path(self.y(0) - 20 * np.log10(np.abs(back) + 1e-6) / self.SPAN * h / 2))

        on = rig.get(f"{rig.layer}.on") > 0.5
        total = np.ones(len(self.freqs), complex)
        for i in range(1, 9):
            if rig.get(f"{self.rig.layer}{i}.on") < 0.5:
                continue
            r = self.curve(i, float(rig.e.meters[dyn + i - 1]))
            if rig.get(f"{self.rig.layer}{i}.ch") == 0:
                total = total * r
            if i == self.sel or rig.get(f"{self.rig.layer}{i}.ch") != 0:
                ys = self.y(0) - 20 * np.log10(np.abs(r) + 1e-6) / self.SPAN * h / 2
                p.setPen(QPen(T.alpha(T.HOT, 110), 1, Qt.PenStyle.DashLine if rig.get(f"{self.rig.layer}{i}.ch") else Qt.PenStyle.SolidLine))
                p.drawPolyline(self._path(ys))
        p.setPen(QPen(T.HOT if on else T.FAINT, 2))
        p.drawPolyline(self._path(self.y(0) - 20 * np.log10(np.abs(total) + 1e-6) / self.SPAN * h / 2))

        heard = int(rig.get(f"{rig.layer}.listen"))
        if heard:
            f, q = rig.get(f"{rig.layer}{heard}.freq"), min(max(rig.get(f"{rig.layer}{heard}.q"), 1.2), 10)
            half = math.asinh(0.5 / q) / math.log(2)
            x0, x1 = self.x(f * 2 ** -half), self.x(f * 2 ** half)
            p.fillRect(QRectF(0, 0, max(x0, 0), h), T.alpha(T.BG, 170))
            p.fillRect(QRectF(x1, 0, max(w - x1, 0), h), T.alpha(T.BG, 170))
        if self.drag or heard:
            i = self.drag[0] if self.drag else heard
            t = lambda k: rig.param(f"{rig.layer}{i}.{k}").text(rig.get(f"{rig.layer}{i}.{k}"))
            p.setPen(T.TEXT)
            p.setFont(T.font(14, True))
            p.drawText(QRectF(0, 8, w - 12, 20), Qt.AlignmentFlag.AlignRight, f"{i}    {t('freq')} Hz    {t('gain')} dB    Q {t('q')}")
        for i in range(1, 9):
            c, act = self._node(i), rig.get(f"{self.rig.layer}{i}.on") > 0.5
            rng = rig.get(f"{self.rig.layer}{i}.range")
            if act and abs(rng) > 0.05 and rig.get(f"{self.rig.layer}{i}.type") < 3:
                p.setPen(QPen(T.MOD, 1))
                p.drawLine(c, QPointF(c.x(), self.y(rig.get(f"{self.rig.layer}{i}.gain") + rng)))
                p.setBrush(T.MOD)
                p.drawEllipse(QPointF(c.x(), self.y(rig.get(f"{self.rig.layer}{i}.gain") + float(rig.e.meters[dyn + i - 1]))), 3, 3)
            p.setPen(QPen(T.HOT if act else T.FAINT, 1.5))
            p.setBrush(T.HOT if act and i == self.sel else T.PANEL)
            p.drawEllipse(c, 9, 9)
            p.setPen(T.BG if act and i == self.sel else T.TEXT if act else T.DIM)
            p.setFont(T.font(11, True))
            p.drawText(QRectF(c.x() - 9, c.y() - 9, 18, 18), Qt.AlignmentFlag.AlignCenter, str(i))
        p.setPen(T.LINE)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def _node(self, i):
        g = self.rig.get(f"{self.rig.layer}{i}.gain") if self.rig.get(f"{self.rig.layer}{i}.type") < 3 else 0
        return QPointF(self.x(self.rig.get(f"{self.rig.layer}{i}.freq")), self.y(g))

    def _hit(self, pos):
        d = [(abs(self._node(i).x() - pos.x()) + abs(self._node(i).y() - pos.y()), i) for i in range(1, 9)]
        return min(d)[1] if min(d)[0] < 22 else None

    def select(self, i):
        self.sel = i
        self.selected.emit(i)

    def mousePressEvent(self, e):
        i = self._hit(e.position())
        if i and e.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self.select(i)
            if e.button() == Qt.MouseButton.MiddleButton:
                self.rig.set(f"{self.rig.layer}.listen", i)
            self.drag = (i, e.position(), self.rig.get(f"{self.rig.layer}{i}.range"), self._node(i) - e.position())

    def mouseMoveEvent(self, e):
        if not self.drag:
            return
        i, start, rng, off = self.drag
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.rig.set(f"{self.rig.layer}{i}.range", rng + (start.y() - e.position().y()) / self.height() * 2 * self.SPAN)
            return
        q = e.position() + off
        self.rig.set(f"{self.rig.layer}{i}.freq", self.LO * (self.HI / self.LO) ** (q.x() / self.width()))
        if self.rig.get(f"{self.rig.layer}{i}.type") < 3:
            self.rig.set(f"{self.rig.layer}{i}.gain", (0.5 - q.y() / self.height()) * 2 * self.SPAN)

    def mouseReleaseEvent(self, _):
        self.drag = None
        self.rig.set(f"{self.rig.layer}.listen", 0)

    def mouseDoubleClickEvent(self, e):
        i = self._hit(e.position())
        if i:
            self.rig.set(f"{self.rig.layer}{i}.on", self.rig.get(f"{self.rig.layer}{i}.on") < 0.5)

    def wheelEvent(self, e):
        n = f"{self.rig.layer}{self._hit(e.position()) or self.sel}.q"
        self.rig.set(n, self.rig.get(n) * (1.12 if e.angleDelta().y() > 0 else 1 / 1.12))

    def contextMenuEvent(self, e):
        i = self._hit(QPointF(e.pos()))
        if not i:
            return
        self.select(i)
        m = QMenu(self)
        m.setFont(T.font(11))
        for key in ("type", "ch"):
            for k, s in enumerate(self.rig.param(f"{self.rig.layer}{i}.{key}").labels):
                a = m.addAction(s, lambda key=key, k=k: self.rig.set(f"{self.rig.layer}{i}.{key}", k))
                a.setCheckable(True)
                a.setChecked(int(self.rig.get(f"{self.rig.layer}{i}.{key}")) == k)
            m.addSeparator()
        for key in ("freq", "gain", "q"):
            m.addAction(f"modulate {key}…", lambda key=key: mod_menu(self, self.rig, f"{self.rig.layer}{i}.{key}", e.globalPos()))
        m.exec(e.globalPos())


class Gonio(QWidget):
    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setMinimumSize(150, 150)

    def tick(self):
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        p.fillRect(self.rect(), T.WELL)
        w, h = self.width(), self.height() - 16
        c, r = QPointF(w / 2, h / 2), min(w, h) / 2 - 6
        p.setPen(T.GRID)
        for a in (45, 90, 135, 180):
            d = QPointF(math.cos(math.radians(a)), math.sin(math.radians(a))) * r
            p.drawLine(c - d, c + d)
        p.setFont(T.font(10))
        p.setPen(T.DIM)
        p.drawText(QPointF(c.x() - r * 0.78 - 12, c.y() - r * 0.74), "L")
        p.drawText(QPointF(c.x() + r * 0.78 + 5, c.y() - r * 0.74), "R")
        x = self.rig.e.history(True, 2400)[::2]
        s, m = (x[:, 1] - x[:, 0]) * 0.707, (x[:, 0] + x[:, 1]) * 0.707
        k = r / max(0.15, float(np.abs(x).max()) * 1.42)
        p.setPen(QPen(T.alpha(T.TRACE, 120), 1.4))
        p.drawPoints(QPolygonF([QPointF(a, b) for a, b in zip((c.x() + s * k).tolist(), (c.y() - m * k).tolist())]))
        v, y = self.rig.e.meter("corr"), h + 6
        p.fillRect(QRectF(8, y, w - 16, 3), T.LINE)
        x0, x1 = w / 2, w / 2 + v * (w / 2 - 8)
        p.fillRect(QRectF(min(x0, x1), y, abs(x1 - x0), 3), T.KILL if v < 0 else T.TRACE)
        p.setPen(T.DIM)
        p.drawText(QRectF(0, y - 16, w - 8, 14), Qt.AlignmentFlag.AlignRight, f"CORR {v:+.2f}")


class Levels(QWidget):
    """Input and output peak with RMS, plus compressor and limiter gain reduction."""

    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setMinimumSize(150, 150)
        self.hold = [[-100.0, 0] for _ in range(4)]

    def tick(self):
        for i, k in enumerate(("in_l", "in_r", "out_l", "out_r")):
            v = self.rig.e.meter(k)
            h = self.hold[i]
            if v > h[0] or time.monotonic() - h[1] > 1.1:
                h[:] = [v, time.monotonic()]
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), T.WELL)
        h = self.height() - 20
        y = lambda db: 4 + (3 - min(max(db, -54), 3)) / 57 * (h - 4)
        e = self.rig.e
        p.setFont(T.font(10))
        for d in (0, -6, -12, -18, -24, -36, -48):
            p.setPen(T.GRID)
            p.drawLine(0, int(y(d)), self.width(), int(y(d)))
            p.setPen(T.DIM)
            p.drawText(QRectF(self.width() / 2 - 14, y(d) - 7, 28, 14), Qt.AlignmentFlag.AlignCenter, str(-d))
        w = self.width()
        bar = 11
        for x, peak, rms, i in ((6, "in_l", "in_rms", 0), (6 + bar + 2, "in_r", "in_rms", 1),
                                (w / 2 + 20, "out_l", "out_rms", 2), (w / 2 + 22 + bar, "out_r", "out_rms", 3)):
            v = e.meter(peak)
            p.fillRect(QRectF(x, y(3), bar, h - y(3)), T.PANEL)
            p.fillRect(QRectF(x, y(v), bar, h - y(v)), T.alpha(T.TRACE, 110))
            r = e.meter(rms)
            p.fillRect(QRectF(x, y(r), bar, h - y(r)), T.TRACE)
            top = self.hold[i][0]
            if top > -54:
                p.fillRect(QRectF(x, y(top), bar, 2), T.KILL if top > -0.3 else T.TEXT)
        for x, k in ((6 + 2 * bar + 8, "gr_comp"), (w - 12, "gr_lim")):
            g = min(max(e.meter(k), 0), 24)
            p.fillRect(QRectF(x, y(3), 6, h - y(3)), T.PANEL)
            p.fillRect(QRectF(x, y(3), 6, g / 24 * (h - y(3))), T.MOD)
        p.setPen(T.DIM)
        p.drawText(QRectF(4, h + 3, 60, 14), 0, "IN   C")
        p.drawText(QRectF(w / 2 + 18, h + 3, w / 2 - 20, 14), 0, "OUT  L")


class LoudnessLog(QWidget):
    def __init__(self, rig):
        super().__init__()
        self.rig, self.log, self.due = rig, np.full(300, -100.0), 0.0
        self.setFixedHeight(98)

    def tick(self):
        now = time.monotonic()
        if now >= self.due:
            self.due = max(self.due + 0.2, now - 0.2)
            self.log = np.r_[self.log[1:], self.rig.e.meter("lufs_s")]
            self.update()

    def paintEvent(self, _):
        p = painter(self)
        p.fillRect(self.rect(), T.WELL)
        e, w, h = self.rig.e, self.width(), self.height()
        show = lambda v: f"{v:.1f}" if v > -99 else "--.-"
        for i, (k, n) in enumerate((("M", "lufs_m"), ("S", "lufs_s"), ("I", "lufs_i"), ("TP", "tp"))):
            x = 8 + i * (w - 12) / 4
            p.setFont(T.font(10))
            p.setPen(T.DIM)
            p.drawText(QPointF(x, 15), k)
            p.setFont(T.font(16, True))
            p.setPen(T.KILL if n == "tp" and e.meter(n) > -0.1 else T.TEXT)
            p.drawText(QPointF(x, 34), show(e.meter(n)))
        y = lambda v: 44 + (-4 - np.clip(v, -34, -4)) / 30 * (h - 50)
        p.setPen(T.GRID)
        for d in (-9, -14, -23):
            p.drawLine(0, int(y(d)), w, int(y(d)))
        p.setPen(QPen(T.TRACE, 1.2))
        p.drawPolyline(QPolygonF([QPointF(a, b) for a, b in zip(np.linspace(0, w, 300).tolist(), y(self.log).tolist())]))
