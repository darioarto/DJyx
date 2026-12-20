"""Painted controls. Values are drawn twice: the base setting and where modulation has moved it."""
import ctypes
import math
import time

import numpy as np
import shiboken6

from PySide6.QtCore import QMimeData, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QPainter, QPen, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QMenu, QSizePolicy, QVBoxLayout, QWidget

from . import theme as T
from .core import DIV_BEATS, INT, SLOTS

SLOT_PARAM = ["iso.on", "eq.on", "filt.on", "deck.on", "crush.on", "mod.on", "gate.on", "echo.on", "verb.on", "comp.on"]


def elapsed(obj):
    """Seconds since this object last asked, at most 0.2: animations follow the clock, not the refresh rate."""
    now = time.monotonic()
    dt = min(max(now - getattr(obj, "_clock", now - 0.025), 0.0), 0.2)
    obj._clock = now
    return dt


class Line:
    """A polygon whose points numpy writes in place. Building one from Python points costs about 0.2 ms per
    curve, which adds up at high frame rates; this costs microseconds."""

    def __init__(self, n):
        self.poly = QPolygonF([QPointF()] * n)
        self.addr, self.xy = None, None

    def set(self, xs, ys):
        addr = shiboken6.getCppPointer(self.poly.data())[0]  # data() also unshares it, so writing is safe
        if addr != self.addr:
            n = self.poly.size()
            self.addr, self.xy = addr, np.ctypeslib.as_array((ctypes.c_double * (2 * n)).from_address(addr)).reshape(n, 2)
        self.xy[:, 0], self.xy[:, 1] = xs, ys
        return self.poly


class Lines(dict):
    """One reusable Line per name and length."""

    def __call__(self, name, xs, ys):
        key = name, len(xs)
        if key not in self:
            self[key] = Line(len(xs))
        return self[key].set(xs, ys)


def painter(w):
    p = QPainter(w)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return p


def mod_menu(parent, rig, name, pos):
    """Context menu shared by every control: modulation routes, exact entry and reset."""
    m = QMenu(parent)
    m.setFont(T.font(11))
    m.addAction(name).setEnabled(False)
    m.addSeparator()
    sub = m.addMenu("modulate with")
    for i, s in enumerate(rig.param("mx1.src").labels[1:], 1):
        sub.addAction(s, lambda i=i: _map(rig, i, name))
    for i, s, _, amt in rig.routes(name):
        label = rig.param("mx1.src").labels[s]
        m.addAction(f"remove {label} × {amt:+.2f}", lambda i=i: rig.clear_route(i))
    m.addSeparator()
    m.addAction("exact value…", lambda: rig.action.emit("prefill", f"{name} "))
    m.addAction("default value", lambda: rig.set(name, rig.param(name).default))
    m.exec(pos)


def _map(rig, src, name):
    try:
        i = rig.map(src, name, 0.25)
        rig.message.emit(f"route {i} created: set its amount with  mx{i}.amt", False)
    except ValueError as e:
        rig.message.emit(str(e), True)


class Control(QWidget):
    def __init__(self, rig, name, label=None):
        super().__init__()
        self.rig, self.p = rig, rig.param(name)
        self.name = name
        self.label = (label or name.split(".")[-1]).upper()
        rig.changed.connect(self._changed)
        self._drawn = None

    def _changed(self, name):
        if name == self.name:
            self.update()

    def rebind(self, name):
        self.name, self.p = name, self.rig.param(name)
        self.update()

    def live(self):
        return float(self.rig.e.live[self.p.index])

    def tick(self):
        v = round(self.live(), 3)
        if v != self._drawn:
            self._drawn = v
            self.update()

    def wheelEvent(self, e):
        d = 1 if e.angleDelta().y() > 0 else -1
        if self.p.curve >= INT:
            self.rig.nudge(self.name, d)
        else:
            fine = e.modifiers() & Qt.KeyboardModifier.ShiftModifier
            self.rig.set_norm(self.name, self.p.norm(self.rig.get(self.name)) + d * (0.002 if fine else 0.02))
        e.accept()

    def contextMenuEvent(self, e):
        mod_menu(self, self.rig, self.name, e.globalPos())


class Knob(Control):
    def __init__(self, rig, name, label=None, size=40, color=None):
        super().__init__(rig, name, label)
        self.size_, self.color = size, color or T.HOT
        self.setFixedSize(max(size + 16, 54), size + 29)
        self.drag = None

    def paintEvent(self, _):
        p = painter(self)
        s, cx = self.size_, self.width() / 2
        r = QRectF(cx - s / 2, 14, s, s)
        base, live = self.p.norm(self.rig.get(self.name)), self.live()
        a = lambda n: 225 - 270 * n
        zero = self.p.norm(0) if self.p.lo < 0 < self.p.hi else 0
        p.setFont(T.font(10))
        p.setPen(T.DIM)
        p.drawText(QRectF(0, 0, self.width(), 13), Qt.AlignmentFlag.AlignCenter, self.label)
        ring = r.adjusted(2, 2, -2, -2)
        p.setPen(QPen(T.LINE, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawArc(ring, int(-45 * 16), int(270 * 16))
        p.setPen(QPen(self.color, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawArc(ring, int(a(zero) * 16), int((a(base) - a(zero)) * 16))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.RAISED)
        p.drawEllipse(r.adjusted(7, 7, -7, -7))
        c, t = r.center(), math.radians(a(base))
        p.setPen(QPen(T.TEXT, 2))
        k = s / 2 - 8
        p.drawLine(c + QPointF(math.cos(t), -math.sin(t)) * k * 0.35, c + QPointF(math.cos(t), -math.sin(t)) * k)
        if abs(live - base) > 0.004:
            t = math.radians(a(live))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(T.MOD)
            p.drawEllipse(c + QPointF(math.cos(t), -math.sin(t)) * (s / 2 - 2), 3, 3)
        p.setPen(T.TEXT)
        p.setFont(T.font(11))
        p.drawText(QRectF(0, s + 14, self.width(), 14), Qt.AlignmentFlag.AlignCenter, self.p.text(self.rig.get(self.name)))

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.drag = (e.globalPosition().y(), self.p.norm(self.rig.get(self.name)))

    def mouseMoveEvent(self, e):
        if self.drag:
            y = e.globalPosition().y()
            k = 0.0006 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.005
            n = min(max(self.drag[1] + (self.drag[0] - y) * k, 0), 1)
            self.drag = (y, n)
            self.rig.set_norm(self.name, n)

    def mouseReleaseEvent(self, _):
        self.drag = None

    def mouseDoubleClickEvent(self, _):
        self.rig.set(self.name, self.p.default)


class Toggle(Control):
    def __init__(self, rig, name, label=None, color=None, hold=False, width=0, key=""):
        super().__init__(rig, name, label)
        self.color, self.hold, self.key = color or T.HOT, hold, key
        self.setMinimumSize(max(width, 8 * len(self.label) + 14 + (14 if key else 0)), 24)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, _):
        p = painter(self)
        on = self.live() > 0.5
        r = QRectF(self.rect()).adjusted(0.5, 1.5, -0.5, -1.5)
        p.setPen(self.color if on else T.LINE)
        p.setBrush(self.color if on else T.RAISED)
        p.drawRect(r)
        p.setPen(T.BG if on else T.TEXT)
        p.setFont(T.font(11, on))
        p.drawText(r.adjusted(0, 0, -12 if self.key else 0, 0), Qt.AlignmentFlag.AlignCenter, self.label)
        if self.key:
            p.setPen(T.BG if on else T.DIM)
            p.setFont(T.font(10))
            p.drawText(r.adjusted(0, 0, -5, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self.key)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.rig.set(self.name, 1 if self.hold else self.rig.get(self.name) < 0.5)

    def mouseReleaseEvent(self, e):
        if self.hold and e.button() == Qt.MouseButton.LeftButton:
            self.rig.set(self.name, 0)


class Pick(Control):
    def __init__(self, rig, name, label=None, width=58):
        super().__init__(rig, name, label)
        self.setMinimumSize(width, 38)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, _):
        p = painter(self)
        p.setFont(T.font(10))
        p.setPen(T.DIM)
        p.drawText(QRectF(0, 0, self.width(), 13), Qt.AlignmentFlag.AlignCenter, self.label)
        r = QRectF(0.5, 14.5, self.width() - 1, 22)
        p.setPen(T.LINE)
        p.setBrush(T.WELL)
        p.drawRect(r)
        p.setPen(T.TEXT)
        p.setFont(T.font(11))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.p.text(self.p.denorm(self.live())))

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        m = QMenu(self)
        m.setFont(T.font(11))
        for i, s in enumerate(self.p.labels):
            a = m.addAction(s, lambda i=i: self.rig.set(self.name, i))
            a.setCheckable(True)
            a.setChecked(i == int(self.rig.get(self.name)))
        m.exec(self.mapToGlobal(self.rect().bottomLeft()))


class Panel(QWidget):
    """Titled module. Clicking the title bar switches the module on or off."""

    def __init__(self, rig, title, on=None, hint=""):
        super().__init__()
        self.rig, self.title, self.on, self.hint = rig, title, on, hint
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(8, 28, 8, 8)
        self.body.setSpacing(5)
        self._last = None
        rig.changed.connect(lambda n: n == self.on and self.update())

    def row(self, *items, stretch=False):
        h = QHBoxLayout()
        h.setSpacing(4)
        for w in items:
            h.addWidget(w)
        if stretch:
            h.addStretch(1)
        self.body.addLayout(h)
        return h

    def grid(self, cols, *items):
        g = QGridLayout()
        g.setSpacing(3)
        for i, w in enumerate(items):
            if w:
                g.addWidget(w, i // cols, i % cols, Qt.AlignmentFlag.AlignCenter if isinstance(w, Knob) else Qt.AlignmentFlag(0))
        self.body.addLayout(g)
        return g

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), T.PANEL)
        p.setPen(T.LINE)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.drawLine(0, 21, self.width(), 21)
        on = self.on is None or self.rig.get(self.on) > 0.5
        x = 8
        if self.on:
            p.fillRect(8, 8, 7, 7, T.HOT if on else T.LINE)
            x = 22
        p.setPen(T.TEXT if on else T.DIM)
        p.setFont(T.font(12, True))
        p.drawText(x, 15, self.title)
        if self.hint:
            p.setPen(T.DIM)
            p.setFont(T.font(10))
            p.drawText(QRectF(0, 0, self.width() - 8, 21), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self.hint)

    def mousePressEvent(self, e):
        if self.on and e.position().y() < 22 and e.button() == Qt.MouseButton.LeftButton:
            self.rig.set(self.on, self.rig.get(self.on) < 0.5)

    def contextMenuEvent(self, e):
        if self.on and e.pos().y() < 22:
            mod_menu(self, self.rig, self.on, e.globalPos())


class Steps(QWidget):
    """Sixteen-step level pattern. Drag to draw; right drag clears."""

    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setMinimumSize(250, 70)
        rig.changed.connect(lambda n: n.startswith("gate.s") and self.update())

    def tick(self):
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width() / 16, self.height()
        cur = int(self.rig.e.beat / DIV_BEATS[int(self.rig.get("gate.rate"))]) % 16
        on = self.rig.get("gate.on") > 0.5
        for i in range(16):
            v = self.rig.get(f"gate.s{i + 1}")
            r = QRectF(i * w + 1, 0, w - 2, h)
            p.fillRect(r, T.WELL if i % 4 else T.RAISED)
            c = T.TEXT if i == cur else T.HOT if on else T.DIM
            p.fillRect(QRectF(r.x(), h - max(v * h, 1), r.width(), max(v * h, 1)), c)

    def _draw(self, e):
        i = int(min(max(e.position().x() / self.width() * 16, 0), 15))
        v = 1 - min(max(e.position().y() / self.height(), 0), 1)
        if e.buttons() & Qt.MouseButton.RightButton:
            v = 0
        self.rig.set(f"gate.s{i + 1}", 0 if v < 0.06 else 1 if v > 0.94 else v)

    mousePressEvent = mouseMoveEvent = _draw


class ChainStrip(QWidget):
    """Insert order. Click switches a module, drag repatches it."""

    def __init__(self, rig):
        super().__init__()
        self.rig = rig
        self.setFixedHeight(34)
        self.setAcceptDrops(True)
        self.press = self.drop = None
        rig.chain.connect(self.update)
        rig.changed.connect(lambda n: n in SLOT_PARAM and self.update())

    def _cell(self, i):
        x0, w = 34, (self.width() - 68) / len(SLOTS)
        return QRectF(x0 + i * w + 8, 4, w - 16, 25)

    def _at(self, x):
        return int(min(max((x - 34) / ((self.width() - 68) / len(SLOTS)), 0), len(SLOTS) - 1))

    def paintEvent(self, _):
        p = painter(self)
        y = 16.5
        p.setPen(T.FAINT)
        p.drawLine(QPointF(26, y), QPointF(self.width() - 30, y))
        p.setFont(T.font(10))
        p.setPen(T.DIM)
        p.drawText(QRectF(0, 4, 24, 25), Qt.AlignmentFlag.AlignVCenter, "IN")
        p.drawText(QRectF(self.width() - 26, 4, 26, 25), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "OUT")
        for i, m in enumerate(self.rig.e.order):
            r, on = self._cell(i), self.rig.get(SLOT_PARAM[m]) > 0.5
            p.setPen(T.HOT if on else T.LINE)
            p.setBrush(T.RAISED if on else T.PANEL)
            p.drawRect(r)
            p.setPen(T.TEXT if on else T.DIM)
            p.setFont(T.font(11, on))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, SLOTS[m])
            if i == self.drop:
                p.fillRect(QRectF(r.x() - 9, 2, 2, 29), T.MOD)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.press = e.position()

    def mouseMoveEvent(self, e):
        if self.press and (e.position() - self.press).manhattanLength() > 8:
            i, self.press = self._at(self.press.x()), None
            d, m = QDrag(self), QMimeData()
            m.setData("application/x-djyx-slot", str(i).encode())
            d.setMimeData(m)
            d.exec(Qt.DropAction.MoveAction)
            self.drop = None
            self.update()

    def mouseReleaseEvent(self, _):
        if self.press:
            n = SLOT_PARAM[self.rig.e.order[self._at(self.press.x())]]
            self.rig.set(n, self.rig.get(n) < 0.5)
            self.press = None

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat("application/x-djyx-slot"):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        self.drop = self._at(e.position().x())
        self.update()
        e.acceptProposedAction()

    def dropEvent(self, e):
        src = int(bytes(e.mimeData().data("application/x-djyx-slot")))
        order = list(self.rig.e.order)
        order.insert(self._at(e.position().x()), order.pop(src))
        self.rig.set_order(order)
        e.acceptProposedAction()


class Button(QWidget):
    clicked = Signal()

    def __init__(self, text, width=0, color=None):
        super().__init__()
        self.text, self.on, self.color = text, False, color or T.HOT
        self.setFixedSize(max(width, 8 * len(text) + 16), 24)

    def set(self, on=None, text=None):
        on, text = self.on if on is None else on, self.text if text is None else text
        if (on, text) != (self.on, self.text):
            self.on, self.text = on, text
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        r = self.rect().adjusted(0, 0, -1, -1)
        p.setPen(self.color if self.on else T.LINE)
        p.setBrush(self.color if self.on else T.RAISED)
        p.drawRect(r)
        p.setPen(T.BG if self.on else T.TEXT)
        p.setFont(T.font(11, self.on))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class Logo(QWidget):
    def __init__(self, height):
        super().__init__()
        self.svg = QSvgRenderer(str(T.ASSETS / "mark.svg"))
        box = self.svg.viewBoxF()
        self.setFixedSize(round(height * box.width() / box.height()), height)

    def paintEvent(self, _):
        self.svg.render(painter(self), QRectF(self.rect()))


def text(s="", px=11, color=None, bold=False):
    w = QLabel(s)
    w.setFont(T.font(px, bold))
    w.setStyleSheet(f"color: {(color or T.TEXT).name()}; background: transparent;")
    return w
