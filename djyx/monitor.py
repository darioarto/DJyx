"""Viewing mode: a read-only screen with the EQ, the stereo field and everything measured about the song."""
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QProcess, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from . import theme as T
from .core import RATE
from .cover import Cover
from .scopes import EqGraph, Levels, LoudnessLog
from .widgets import Button, Logo, Panel, painter, text

NOTES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
# Krumhansl–Kessler key profiles.
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
THIRDS = 1000 * 2.0 ** (np.arange(-17, 14) / 3)  # 31 one-third-octave centres, 20 Hz to 20 kHz
SPOTIFY = -14.0  # loudness Spotify plays at with normalisation on


def camelot(pitch, minor):
    """Wheel position used by DJs: 8A is A minor, 8B is C major."""
    major = (pitch + 3) % 12 if minor else pitch
    return f"{(major * 7 % 12 + 7) % 12 + 1}{'A' if minor else 'B'}"


def clock(s):
    return f"{int(s // 60)}:{int(s % 60):02d}" if s >= 0 else "-:--"


class Song:
    """Statistics for the song playing, gathered all the time and reset when it changes."""
    KEY_FFT = 16384

    def __init__(self):
        f = np.fft.rfftfreq(self.KEY_FFT, 1 / RATE)
        use = (f > 60) & (f < 2000)
        self.key_bins = np.flatnonzero(use)
        self.key_pc = (np.round(12 * np.log2(f[use] / 440)).astype(int) + 9) % 12
        self.key_win = np.hanning(self.KEY_FFT).astype(np.float32)
        self.reset()

    def reset(self):
        self.chroma = np.zeros(12)
        self.frames = 0
        self.short = []  # short-term loudness every 0.1 s, for the loudness range
        self.top_m = self.top_s = self.tp = -100.0
        self.n = 0
        self.key = None

    def follow(self, e):
        """Called on every display tick, whether or not the viewing mode is open."""
        self.n += 1
        if not e.meter("running"):
            return
        if self.n % 4 == 0:
            s, m = e.meter("lufs_s"), e.meter("lufs_m")
            if s > -70:
                self.short.append(s)
            self.top_m, self.top_s = max(self.top_m, m), max(self.top_s, s)
            self.tp = max(self.tp, e.meter("tp"))
        if self.n % 20 == 0:
            x = e.history(False, self.KEY_FFT).mean(axis=1)
            if float(np.sqrt(np.mean(x * x))) > 0.003:
                mag = np.abs(np.fft.rfft(x * self.key_win))[self.key_bins]
                c = np.bincount(self.key_pc, weights=mag, minlength=12)
                self.chroma += c / (c.sum() + 1e-9)
                self.frames += 1
                if self.frames >= 12 and self.frames % 4 == 0:
                    self._key()

    def _key(self):
        c = self.chroma - self.chroma.mean()
        best = (-2.0, 0, False)
        for minor, prof in ((False, MAJOR), (True, MINOR)):
            prof = prof - prof.mean()
            for k in range(12):
                r = float(np.corrcoef(c, np.roll(prof, k))[0, 1])
                best = max(best, (r, k, minor))
        self.key = best

    def lra(self):
        """Loudness range (EBU Tech 3342): spread of the short-term loudness, quiet passages gated out."""
        s = np.array(self.short)
        if len(s) < 30:
            return None
        s = s[s > 10 * np.log10(np.mean(10 ** (s / 10))) - 20]
        return float(np.percentile(s, 95) - np.percentile(s, 10)) if len(s) > 10 else None


class EqView(EqGraph):
    """The EQ display without editing: adds the sum of both EQs and a peak hold of the output."""
    view = True
    HINT = ("Equaliser", "Orange is the EQ you edit, grey the other one and white what you hear: both together. "
            "The filled area is the input, the blue line the output and the dotted line its recent peaks. Editing stays on the desk.")

    def __init__(self, rig):
        super().__init__(rig)
        self.hold = np.full(len(self.freqs), -100.0)

    def tick(self):
        super().tick()
        self.hold = np.maximum(self.hold - 0.35, self.spec[1])

    def layer(self, layer):
        rig = self.rig
        total = np.ones(len(self.freqs), complex)
        if rig.get(f"{layer}.on") < 0.5:
            return total
        for i in range(1, 9):
            if rig.get(f"{layer}{i}.on") > 0.5 and rig.get(f"{layer}{i}.ch") == 0:
                total = total * self.curve(i, layer=layer)
        return total * (10 ** (rig.get("dq.gain") / 20) if layer == "dq" else 1)

    def paintEvent(self, e):
        super().paintEvent(e)
        p = painter(self)
        h = self.height()
        level = (-self.hold - 6) / 78 * h
        p.setPen(QPen(T.alpha(T.TRACE, 120), 1, Qt.PenStyle.DotLine))
        p.drawPolyline(self._path(level))
        both = self.layer("eq") * self.layer("dq")
        p.setPen(QPen(T.alpha(T.TEXT, 210), 1.6))
        p.drawPolyline(self._path(self.y(0) - 20 * np.log10(np.abs(both) + 1e-6) / self.SPAN * h / 2))
        p.setFont(T.font(11, True))
        x = 44
        edit = "MIX EQ" if self.rig.layer == "eq" else "DEVICE EQ"
        for c, s in ((T.HOT, edit), (T.DIM, "DEVICE EQ" if edit == "MIX EQ" else "MIX EQ"), (T.TEXT, "TOTAL"), (T.TRACE, "OUTPUT")):
            p.fillRect(QRectF(x, 13, 14, 3), c)
            p.setPen(c)
            p.drawText(QPointF(x + 20, 19), s)
            x += 34 + p.fontMetrics().horizontalAdvance(s)

    def mousePressEvent(self, e):
        e.ignore()

    def mouseMoveEvent(self, e):
        e.ignore()

    def mouseReleaseEvent(self, e):
        e.ignore()

    def mouseDoubleClickEvent(self, e):
        e.ignore()

    def wheelEvent(self, e):
        e.ignore()

    def contextMenuEvent(self, e):
        e.ignore()


class Field(QWidget):
    """Large goniometer with phosphor persistence, balance and stereo width."""
    HINT = ("Stereo field", "Each dot is a moment of sound. Straight up is mono, the diagonals are left and right only and a wide "
            "cloud is spacious stereo. The trace fades slowly so you can see the shape of the mix. CORR below zero means it "
            "loses body in mono; BAL shows whether one side is louder.")

    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setMinimumSize(300, 300)
        self.img = None
        self.k = 1.0
        self.width_pct, self.balance = 0.0, 0.0

    def _square(self):
        side = min(self.width(), self.height() - 44)
        return QRectF((self.width() - side) / 2, 0, side, side)

    def tick(self):
        e, sq = self.rig.e, self._square()
        side = max(int(sq.width()), 1)
        if self.img is None or self.img.width() != side:
            self.img = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
            self.img.fill(0)
        x = e.history(True, 2400)[::2]
        l, r = x[:, 0], x[:, 1]
        s, m = (r - l) * 0.707, (l + r) * 0.707
        es, em = float(np.mean(s * s)), float(np.mean(m * m))
        if em + es > 1e-9:
            self.width_pct += 0.08 * (100 * es / (em + es) * 2 - self.width_pct)
            el, er = float(np.mean(l * l)), float(np.mean(r * r))
            self.balance += 0.08 * (10 * math.log10((er + 1e-12) / (el + 1e-12)) - self.balance)
        rad = side / 2 - 8
        want = rad / max(0.12, float(np.abs(x).max()) * 1.42)
        self.k += (0.5 if want < self.k else 0.03) * (want - self.k)
        p = QPainter(self.img)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        p.fillRect(self.img.rect(), QColor(0, 0, 0, 34))  # older dots fade out
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        c = side / 2
        xs, ys = (c + s * self.k).tolist(), (c - m * self.k).tolist()
        p.setPen(QPen(T.alpha(T.TRACE, 70), 1.6))
        p.drawPoints(QPolygonF([QPointF(a, b) for a, b in zip(xs, ys)]))
        hot = np.flatnonzero(np.abs(x).max(axis=1) > 0.89)
        if len(hot):
            p.setPen(QPen(T.alpha(T.HOT, 160), 2))
            p.drawPoints(QPolygonF([QPointF(xs[i], ys[i]) for i in hot]))
        p.end()
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        p.fillRect(self.rect(), T.WELL)
        sq = self._square()
        c, r = sq.center(), sq.width() / 2 - 8
        p.setPen(T.GRID)
        p.drawEllipse(c, r, r)
        p.drawEllipse(c, r / 2, r / 2)
        for a in (0, 45, 90, 135):
            d = QPointF(math.cos(math.radians(a)), math.sin(math.radians(a))) * r
            p.setPen(T.LINE if a in (45, 135) else T.GRID)
            p.drawLine(c - d, c + d)
        if self.img is not None:
            p.drawImage(sq.topLeft(), self.img)
        p.setFont(T.font(13, True))
        p.setPen(T.TEXT)
        d = r * 0.74
        p.drawText(QRectF(c.x() - d - 26, c.y() - d - 24, 20, 20), Qt.AlignmentFlag.AlignCenter, "L")
        p.drawText(QRectF(c.x() + d + 6, c.y() - d - 24, 20, 20), Qt.AlignmentFlag.AlignCenter, "R")
        p.setFont(T.font(10))
        p.setPen(T.DIM)
        p.drawText(QRectF(c.x() - 20, sq.top() - 2, 40, 14), Qt.AlignmentFlag.AlignCenter, "M")
        p.drawText(QRectF(sq.left() + 2, c.y() - 16, 24, 14), Qt.AlignmentFlag.AlignLeft, "+S")
        p.drawText(QRectF(sq.right() - 26, c.y() - 16, 24, 14), Qt.AlignmentFlag.AlignRight, "−S")

        e, w = self.rig.e, self.width()
        corr = e.meter("corr")
        for row, (name, v, lo, hi, val, bad) in enumerate((
                ("CORR", corr, -1, 1, f"{corr:+.2f}", corr < 0),
                ("BAL", self.balance, -6, 6, f"{'R' if self.balance > 0.05 else 'L' if self.balance < -0.05 else ''} {abs(self.balance):.1f} dB", abs(self.balance) > 1.5))):
            y = sq.bottom() + 10 + row * 18
            p.setPen(T.DIM)
            p.drawText(QRectF(8, y - 5, 40, 14), Qt.AlignmentFlag.AlignVCenter, name)
            bar = QRectF(48, y, w - 140, 4)
            p.fillRect(bar, T.LINE)
            mid = bar.left() + bar.width() / 2
            x1 = mid + min(max(v / hi, -1), 1) * bar.width() / 2
            p.fillRect(QRectF(min(mid, x1), y, abs(x1 - mid), 4), T.KILL if bad else T.TRACE)
            p.fillRect(QRectF(mid - 0.5, y - 3, 1, 10), T.FAINT)
            p.setPen(T.KILL if bad else T.TEXT)
            p.drawText(QRectF(w - 88, y - 5, 80, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val)
        p.setFont(T.font(10))
        p.setPen(T.DIM)
        p.drawText(QRectF(0, 4, w - 8, 14), Qt.AlignmentFlag.AlignRight, f"WIDTH {min(self.width_pct, 200):.0f}%")


def _lut():
    stops = [(0.0, T.WELL), (0.25, QColor("#123040")), (0.5, T.TRACE), (0.75, T.MOD), (0.9, T.HOT), (1.0, QColor("#fff2e0"))]
    lut = np.empty(256, np.uint32)
    for i in range(256):
        v = i / 255
        (a, ca), (b, cb) = next((s, t) for s, t in zip(stops, stops[1:]) if s[0] <= v <= t[0])
        k = (v - a) / (b - a)
        mix = [round(x + (y - x) * k) for x, y in zip(ca.getRgb()[:3], cb.getRgb()[:3])]
        lut[i] = 0xFF000000 | mix[0] << 16 | mix[1] << 8 | mix[2]
    return lut


class Spectrogram(QWidget):
    """Output spectrum over the last seconds: time runs left to right, low notes at the bottom."""
    HINT = ("Spectrogram", "The output over the last 15 seconds. Height is pitch, from deep bass at the bottom to air at the top, "
            "and brighter means louder. Kicks show as columns at the bottom, vocals in the middle.")
    N, COLS, ROWS = 4096, 600, 180

    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setMinimumSize(200, 120)
        self.img = np.full((self.ROWS, self.COLS), 0xFF0B0E0F, np.uint32)
        self.win = np.hanning(self.N).astype(np.float32)
        bins = np.fft.rfftfreq(self.N, 1 / RATE)
        f = np.geomspace(30, 18000, self.ROWS + 1)
        self.edges = np.searchsorted(bins, f)
        self.lut = _lut()
        self.last = 0
        self.centroid = 0.0
        self.bins = bins

    def tick(self):
        e = self.rig.e
        if e.frame == self.last:
            return
        self.last = e.frame
        x = e.history(True, self.N).mean(axis=1) * self.win
        pw = (np.abs(np.fft.rfft(x)) / (self.N / 4)) ** 2  # a full-scale sine reads 0 dB
        tot = pw[1:].sum()
        if tot > 1e-9:
            self.centroid += 0.1 * (float((pw * self.bins).sum() / pw.sum()) - self.centroid)
        e2 = np.minimum(self.edges, len(pw) - 2)
        band = np.maximum.reduceat(pw, e2)[:-1]
        db = 10 * np.log10(band + 1e-12) + 3 * np.log2(np.geomspace(30, 18000, self.ROWS) / 1000)
        v = np.clip((db + 84) / 76, 0, 1) ** 1.3
        self.img[:, :-1] = self.img[:, 1:]
        self.img[:, -1] = self.lut[(v[::-1] * 255).astype(int)]
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        img = QImage(self.img.tobytes(), self.COLS, self.ROWS, self.COLS * 4, QImage.Format.Format_RGB32)
        p.drawImage(QRectF(self.rect()), img)
        p.setFont(T.font(10))
        h = self.height()
        for f, s in ((50, "50"), (200, "200"), (1000, "1k"), (5000, "5k")):
            y = h - math.log(f / 30) / math.log(18000 / 30) * h
            p.setPen(T.alpha(T.TEXT, 40))
            p.drawLine(0, int(y), 26, int(y))
            p.setPen(T.alpha(T.TEXT, 150))
            p.drawText(QPointF(4, y - 3), s)
        p.setPen(T.LINE)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Thirds(QWidget):
    """Real-time analyser in one-third-octave bands, pink-weighted so a balanced mix reads flat."""
    HINT = ("Analyser", "Output level in 31 bands, a third of an octave each. Weighted so that a balanced mix looks roughly flat; "
            "the white marks hold the recent peaks.")

    def __init__(self, rig, eq):
        super().__init__()
        self.rig, self.eq = rig, eq
        self.setMinimumSize(200, 120)
        self.v = np.full(31, -100.0)
        self.hold = np.full(31, -100.0)
        self.age = np.zeros(31)

    def tick(self):
        lf = np.log(self.eq.freqs)
        self.v = np.interp(np.log(THIRDS), lf, self.eq.spec[1])
        up = self.v > self.hold
        self.age = np.where(up, 0, self.age + 1)
        self.hold = np.where(up, self.v, np.where(self.age > 40, self.hold - 0.5, self.hold))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), T.WELL)
        w, h = self.width(), self.height() - 14
        y = lambda db: h - np.clip((db + 78) / 72, 0, 1) * (h - 4)
        p.setPen(T.GRID)
        for d in (-66, -54, -42, -30, -18):
            p.drawLine(0, int(y(d)), w, int(y(d)))
        bw = w / 31
        for i in range(31):
            top = float(y(self.v[i]))
            x = i * bw + 1
            p.fillRect(QRectF(x, top, bw - 2, h - top), T.HOT if i < 8 else T.TRACE if i < 22 else T.alpha(T.TEXT, 200))
            hy = float(y(self.hold[i]))
            p.fillRect(QRectF(x, hy - 1, bw - 2, 2), T.TEXT)
        p.setFont(T.font(10))
        p.setPen(T.DIM)
        for i, s in ((0, "20"), (7, "100"), (17, "1k"), (27, "10k")):
            p.drawText(QPointF(i * bw + 1, h + 12), s)


class Trend(QWidget):
    """A few values over the last minute and a half, sampled every 0.1 s."""
    N = 900

    def __init__(self, rig, lines, lo, hi, marks=(), invert=False, fill=()):
        super().__init__()
        self.rig, self.lines, self.lo, self.hi = rig, lines, lo, hi
        self.marks, self.invert, self.fill = marks, invert, fill
        self.data = {k: np.full(self.N, np.nan) for k, *_ in lines}
        self.n = 0
        self.setMinimumSize(200, 100)

    def tick(self):
        self.n += 1
        if self.n % 4:
            return
        for k, read, *_ in self.lines:
            d = self.data[k]
            d[:-1] = d[1:]
            v = read()
            d[-1] = v if v is not None and v > -99 and not (k in self.fill and v < 0.05) else np.nan
        self.update()

    def y(self, v):
        k = (np.clip(v, self.lo, self.hi) - self.lo) / (self.hi - self.lo)
        return 4 + (k if self.invert else 1 - k) * (self.height() - 8)

    def paintEvent(self, _):
        p = painter(self)
        p.fillRect(self.rect(), T.WELL)
        w = self.width()
        p.setFont(T.font(10))
        for v, s, c in self.marks:
            yy = float(self.y(v))
            p.setPen(QPen(c, 1, Qt.PenStyle.DashLine if s else Qt.PenStyle.SolidLine))
            p.drawLine(QPointF(0, yy), QPointF(w, yy))
            if s:
                p.setPen(c)
                p.drawText(QPointF(4, yy - 3), s)
        xs = np.linspace(0, w, self.N)
        for k, _, color, width in self.lines:
            d = self.data[k]
            ok = ~np.isnan(d)
            if not ok.any():
                continue
            ys = self.y(np.where(ok, d, self.lo))
            if k in self.fill:
                path = QPainterPath(QPointF(0, float(self.y(self.lo))))
                for a, b in zip(xs.tolist(), ys.tolist()):
                    path.lineTo(a, b)
                path.lineTo(w, float(self.y(self.lo)))
                p.fillPath(path, T.alpha(color, 70))
            p.setPen(QPen(color, width))
            run = []
            for a, b, good in zip(xs.tolist(), ys.tolist(), ok.tolist()):
                if good:
                    run.append(QPointF(a, b))
                elif run:
                    p.drawPolyline(QPolygonF(run))
                    run = []
            if run:
                p.drawPolyline(QPolygonF(run))
        p.setPen(T.LINE)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Readout(QWidget):
    """Grid of labelled values painted large."""

    def __init__(self, cells, cols):
        super().__init__()
        self.cells, self.cols = cells, cols  # (label, function returning (value, unit, warn))
        self.setMinimumHeight(48 * math.ceil(len(cells) / cols))

    def tick(self):
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        cw = self.width() / self.cols
        rh = self.height() / math.ceil(len(self.cells) / self.cols)
        for i, (label, read) in enumerate(self.cells):
            x, y = (i % self.cols) * cw, (i // self.cols) * rh
            value, unit, warn = read()
            p.setFont(T.font(10))
            p.setPen(T.DIM)
            p.drawText(QPointF(x + 10, y + 16), label)
            p.setFont(T.font(22, True))
            p.setPen(T.KILL if warn else T.TEXT)
            p.drawText(QPointF(x + 10, y + 42), value)
            adv = p.fontMetrics().horizontalAdvance(value)
            p.setFont(T.font(11))
            p.setPen(T.DIM)
            p.drawText(QPointF(x + 16 + adv, y + 42), unit)
            if i % self.cols:
                p.setPen(T.GRID)
                p.drawLine(QPointF(x, y + 6), QPointF(x, y + rh - 6))


class NowPlaying(QWidget):
    """Status, title, artist, album, progress and the beat."""
    HINT = ("Song", "What Spotify is playing. The bar shows the time played and the squares the beat within the bar.")

    def __init__(self, mon):
        super().__init__()
        self.mon = mon
        self.setMinimumWidth(300)

    def tick(self):
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        m, w = self.mon, self.width()
        fit = lambda s, f: p.fontMetrics().elidedText(s, Qt.TextElideMode.ElideRight, int(w - 8)) if s else ""
        p.setFont(T.font(11, True))
        p.setPen(T.HOT if m.status == "Playing" else T.DIM)
        p.drawText(QPointF(2, 16), (m.status or "NO SPOTIFY SIGNAL").upper())
        p.setFont(T.font(30, True))
        p.setPen(T.TEXT)
        p.drawText(QPointF(0, 52), fit(m.title, None))
        p.setFont(T.font(18))
        p.drawText(QPointF(1, 80), fit(m.artist, None))
        p.setFont(T.font(12))
        p.setPen(T.DIM)
        p.drawText(QPointF(2, 100), fit(m.album, None))
        pos, length = m.position(), m.length
        y = 116
        p.setFont(T.font(11))
        p.drawText(QPointF(2, y + 14), clock(pos))
        p.drawText(QRectF(0, y + 2, w - 4, 16), Qt.AlignmentFlag.AlignRight, clock(length) if length else "")
        bar = QRectF(44, y + 8, w - 96 - 120, 3)
        p.fillRect(bar, T.LINE)
        if length > 0 and pos >= 0:
            p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * min(pos / length, 1), 3), T.HOT)
        beat = int(m.rig.e.beat) % 4
        for i in range(4):
            p.fillRect(QRectF(bar.right() + 16 + i * 22, y + 3, 16, 12), T.HOT if i == beat else T.LINE)


class Monitor(QWidget):
    """The viewing mode. Nothing here changes the sound."""

    def __init__(self, rig, live=True):
        super().__init__()
        self.rig, self.live = rig, live
        self.song = Song()
        self.status = self.artist = self.title = self.album = ""
        self.length, self.pos, self.pos_at = 0.0, -1.0, 0.0
        self.output, self.captured = "", "off"
        self.ask = QProcess(self)
        self.ask.finished.connect(self._got_position)
        self.asked = 0.0

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addLayout(self._bar())
        v.addLayout(self._head())
        main = QHBoxLayout()
        main.setSpacing(6)
        eqp = Panel(rig, "EQUALISER", hint="read only")
        self.eq = EqView(rig)
        eqp.body.addWidget(self.eq, 1)
        main.addWidget(eqp, 1)
        field = Panel(rig, "STEREO FIELD", hint="L / R")
        field.setFixedWidth(500)
        self.field = Field(rig)
        field.body.addWidget(self.field, 1)
        main.addWidget(field)
        lev = Panel(rig, "LEVELS", hint="BS.1770")
        lev.setFixedWidth(252)
        lev.body.addWidget(Levels(rig), 1)
        lev.body.addWidget(LoudnessLog(rig))
        main.addWidget(lev)
        v.addLayout(main, 1)
        v.addLayout(self._graphs())

    def _bar(self):
        h = QHBoxLayout()
        h.setSpacing(6)
        h.addWidget(Logo(22))
        h.addWidget(text("DJyx", 18, T.TEXT, True))
        h.addSpacing(8)
        h.addWidget(text("VIEW", 12, T.HOT, True))
        h.addWidget(text("   nothing on this screen changes the sound", 11, T.DIM), 1)
        self.full = Button("FULL SCREEN  F11", 140)
        self.full.hint = "Full screen", "Fills the whole screen with the viewing mode. Key: F11."
        self.back = Button("DESK  I", 80)
        self.back.hint = "Back to the desk", "Returns to the controls. Key: I or Esc."
        h.addWidget(self.full)
        h.addWidget(self.back)
        return h

    def _head(self):
        rig, s = self.rig, self.song
        h = QHBoxLayout()
        h.setSpacing(14)
        self.cover = Cover(140)
        h.addWidget(self.cover)
        self.now = NowPlaying(self)
        h.addWidget(self.now, 1)
        e = rig.e

        def key():
            if not s.key or s.key[0] < 0.5:
                return "—", "listening" if s.frames else "", False
            r, k, minor = s.key
            return camelot(k, minor), f"{NOTES[k]} {'minor' if minor else 'major'}", False

        def lufs(v, unit="LUFS", warn=False):
            return (f"{v:.1f}", unit, warn) if v > -99 else ("—", "", False)

        def plr():
            i = e.meter("lufs_i")
            return (f"{s.tp - i:.1f}", "dB", s.tp - i < 6) if i > -99 and s.tp > -99 else ("—", "", False)

        def lra():
            r = s.lra()
            return (f"{r:.1f}", "LU", False) if r is not None else ("—", "", False)

        cells = [
            ("TEMPO", lambda: (f"{e.bpm:.2f}", "BPM", False)),
            ("KEY", key),
            ("INTEGRATED", lambda: lufs(e.meter("lufs_i"))),
            ("LOUDNESS RANGE", lra),
            ("PEAK TO LOUDNESS", plr),
            ("TRUE PEAK MAX", lambda: lufs(s.tp, "dBTP", s.tp > -1)),
            ("VS SPOTIFY −14", lambda: lufs(e.meter("lufs_i") - SPOTIFY, "LU") if e.meter("lufs_i") > -99 else ("—", "", False)),
            ("WIDTH", lambda: (f"{min(self.field.width_pct, 200):.0f}", "%", False)),
            ("BRIGHTNESS", lambda: (f"{self.spectro.centroid / 1000:.2f}" if self.spectro.centroid >= 1000 else f"{self.spectro.centroid:.0f}",
                                    "kHz" if self.spectro.centroid >= 1000 else "Hz", False)),
            ("MAX MOMENTARY", lambda: lufs(s.top_m)),
            ("MAX SHORT-TERM", lambda: lufs(s.top_s)),
            ("DSP", lambda: (f"{e.meter('load') * 100:.1f}", "%", e.meter("load") > 0.7)),
        ]
        self.facts = Readout(cells, 6)
        self.facts.setFixedWidth(900)
        self.facts.hint = ("Measurements", "TEMPO and KEY (as on the DJ key wheel) come from the input. The loudness values follow "
                           "EBU R128 for the whole song: PEAK TO LOUDNESS under 6 dB means heavily compressed; VS SPOTIFY is how far "
                           "it is from the level Spotify normalises to: above zero, Spotify turns it down. BRIGHTNESS is the centre of gravity of the spectrum.")
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(self.facts)
        self.format = text("", 11, T.DIM)
        self.format.setTextFormat(Qt.TextFormat.PlainText)
        col.addWidget(self.format)
        h.addLayout(col)
        return h

    def _graphs(self):
        rig, e, s = self.rig, self.rig.e, self.song
        h = QHBoxLayout()
        h.setSpacing(6)
        sp = Panel(rig, "SPECTROGRAM", hint="15 s")
        self.spectro = Spectrogram(rig)
        sp.body.addWidget(self.spectro)
        rta = Panel(rig, "ANALYSER", hint="1/3 octave")
        rta.body.addWidget(Thirds(rig, self.eq))
        loud = Panel(rig, "LOUDNESS", hint="90 s · LUFS")
        lt = Trend(rig, [("m", lambda: e.meter("lufs_m"), T.alpha(T.TRACE, 110), 1.0),
                         ("s", lambda: e.meter("lufs_s"), T.TRACE, 1.8), ("i", lambda: e.meter("lufs_i"), T.HOT, 1.4)],
                   -40, -4, marks=((SPOTIFY, "SPOTIFY −14", T.alpha(T.MOD, 150)), (-23, "−23", T.GRID), (-9, "−9", T.GRID)))
        lt.hint = ("Loudness history", "Thin blue is momentary, thick blue short-term and orange the integrated loudness of the song. "
                   "The yellow line is the level Spotify normalises to.")
        loud.body.addWidget(lt)
        dyn = Panel(rig, "DYNAMICS", hint="gain reduction · dB")
        dt = Trend(rig, [("c", lambda: e.meter("gr_comp"), T.MOD, 1.2), ("l", lambda: e.meter("gr_lim"), T.KILL, 1.2)],
                   0, 12, marks=((3, "3", T.GRID), (6, "6", T.GRID)), invert=True, fill=("c", "l"))
        dt.hint = ("Gain reduction", "How much the bus compressor (yellow) and the limiter (red) turn the sound down, hanging from the top. "
                   "Nothing showing means they are not touching the sound.")
        dyn.body.addWidget(dt)
        st = Panel(rig, "STEREO", hint="correlation · width")
        stt = Trend(rig, [("w", lambda: min(self.field.width_pct, 200) / 100 - 1, T.alpha(T.TEXT, 150), 1.0),
                          ("c", lambda: e.meter("corr"), T.TRACE, 1.6)],
                    -1, 1, marks=((0, "0", T.LINE), (0.5, "", T.GRID)))
        stt.hint = ("Stereo history", "Blue is the phase correlation: near +1 is close to mono, below 0 loses body in mono. "
                    "White is the width: the middle line is as wide as it is deep.")
        st.body.addWidget(stt)
        for p, k in ((sp, 3), (rta, 2), (loud, 2), (dyn, 2), (st, 2)):
            p.setFixedHeight(232)
            h.addWidget(p, k)
        return h

    # Feeds from the window
    def track(self, status, artist, title, cover, album, length):
        new = (artist, title) != (self.artist, self.title)
        self.status, self.artist, self.title, self.album = status, artist, title, album
        try:
            self.length = int(length) / 1e6
        except ValueError:
            self.length = 0.0
        self.cover.load(cover)
        if new:
            self.song.reset()
            self.pos, self.pos_at = 0.0, time.monotonic()
        self.asked = 0  # ask again: play, pause and seeking change the position

    def position(self):
        if self.pos < 0:
            return -1
        run = time.monotonic() - self.pos_at if self.status == "Playing" else 0
        return min(self.pos + run, self.length or 1e9)

    def _got_position(self):
        try:
            self.pos = float(bytes(self.ask.readAllStandardOutput()).decode().strip())
            self.pos_at = time.monotonic()
        except ValueError:
            pass

    def follow(self):
        self.song.follow(self.rig.e)
        if not self.isVisible():
            return
        now = time.monotonic()
        if self.live and now - self.asked > 5 and self.ask.state() == QProcess.ProcessState.NotRunning:
            self.asked = now
            self.ask.start("playerctl", ["-p", "spotify", "position"])
        if self.song.n % 10 == 0:
            e = self.rig.e
            q = e.meter("quantum")
            src = {"on": "Spotify captured", "waiting": "waiting for Spotify", "off": "Spotify not captured"}[self.captured]
            self.format.setText(f"48 kHz · 32-bit float · stereo   ·   {src}   ·   latency {(q + 107) / RATE * 1000:.1f} ms"
                                + (f"   ·   {self.output}" if self.output else ""))
