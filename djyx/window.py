import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLineEdit, QMenu, QStackedWidget, QVBoxLayout, QWidget

from . import theme as T
from . import hints
from .cover import Cover
from .monitor import Monitor
from .core import RATE, SLOTS, SRC
from .rig import CONFIG, LAYERS, PUNCH, SCENES
from .router import Player, Router
from .scopes import EqGraph, Gonio, Levels, LoudnessLog, Wave
from .widgets import Button, ChainStrip, Control, Knob, Logo, Panel, Pick, Steps, Toggle, text

K = Qt.Key
HINTS = {
    Wave: ("Waveform", "The last seconds of the input. Orange is bass, blue is mids, white is highs. Lines mark the beats and numbers the bars."),
    EqGraph: ("EQ display", "Drag a point to set frequency and gain, use the wheel for Q and double-click to switch a band. "
              "The filled area is the input, the blue line the output and the grey line the other EQ."),
    Gonio: ("Goniometer", "Stereo image. A vertical line is mono and a wide cloud is stereo. CORR below zero means "
            "the sound will lose body when played in mono."),
    Levels: ("Levels", "Input on the left, output on the right: solid is average, pale is peak. The yellow bars show how much "
             "the compressor (C) and the limiter (L) are reducing."),
    LoudnessLog: ("Loudness", "Perceived loudness in LUFS: M is the last 0.4 s, S the last 3 s, I the whole song. TP is the highest true peak, in dB."),
    Logo: ("DJyx", "Press ? for every shortcut and : for the console."),
}


HOLD = {K.Key_Q: "iso.klow", K.Key_W: "iso.kmid", K.Key_E: "iso.khigh", K.Key_A: "deck.roll", K.Key_S: "deck.rev",
        K.Key_D: "deck.brake", K.Key_F: "echo.on", K.Key_V: "mst.dry"}
LATCH = {K.Key_G: "echo.freeze", K.Key_H: "verb.freeze", K.Key_R: "verb.on", K.Key_J: "gate.on", K.Key_K: "mod.on",
         K.Key_L: "crush.on"}

HELP = (
    ("HOLD  (Shift = latch)", (("Q W E", "kill low / mid / high"), ("A S D", "roll / reverse / brake"), ("F", "echo send"),
                              ("V", "original signal (A/B)"))),
    ("LATCH", (("G H", "freeze echo / reverb"), ("R J", "reverb / gate"), ("K L", "modulation / crusher"))),
    ("CLOCK", (("T", "tap, 4 or more"), ("Enter", "set beat 1 of the bar"), ("← →", "phase ∓5 ms"), ("Z X", "deck division ÷ ×"))),
    ("SCENES", (("F1–F8", "recall"), ("Shift+F1–F8", "store"), ("Tab", "switch page"), ("Ctrl+Z", "undo"), ("Ctrl+Shift+Z", "redo"), ("Esc", "panic"))),
    ("MOUSE", (("drag", "value"), ("Shift+drag", "fine; on the EQ, dynamic range"), ("wheel", "steps; on the EQ, Q"), ("middle drag", "on the EQ, hear only that band"),
               ("double-click", "default value"), ("right-click", "modulation and exact value"), ("rest 3 s", "explain the control"))),
    ("VIEW", (("I", "viewing mode: EQ, stereo field, measurements"), ("F11", "full screen"))),
    ("CONSOLE", ((":", "open"), ("Tab", "complete"), ("↑ ↓", "history"))),
    ("EQUALISER", (("M", "mix EQ / device EQ"), ("C", "compare A / B"), ("B", "hold to hear the selected band"),
                   ("flat", "command: reset this EQ"), ("todevice", "command: mix EQ to this output"))),
    ("VALUES", (("filt.pos -0.4", "set"), ("eq3.gain += 3", "relative"), ("echo.div 1/8D", "by name"), ("comp.thr ?", "query"))),
    ("COMMANDS", (("map lfo1 filt.pos 0.35", "add a route"), ("unmap filt.pos", "or unmap all"), ("chain deck filt echo", "reorder"),
                  ("store 2 DROP", "scene 2 8 = recall over 8 beats"), ("save club", "load club, banks"),
                  ("bpm 128", "nudge -6, auto, morph 4"), ("hints off", "no balloons; hints on brings them back"), ("out", "route, lufs, undo, redo, init, panic"))),
)


def help_html():
    cells = []
    for title, rows in HELP:
        body = "".join(f'<tr><td style="padding-right:18px">{k}</td><td style="color:{T.DIM.name()}">{v}</td></tr>' for k, v in rows)
        cells.append(f'<td style="padding:8px 26px 10px 0"><p style="color:{T.HOT.name()};font-weight:600">{title}</p><table>{body}</table></td>')
    return "<table>" + "".join(f"<tr>{''.join(cells[i:i + 2])}</tr>" for i in range(0, len(cells), 2)) + "</table>"



class BeatLamps(QWidget):
    HINT = ("Beat", "Position within four bars. Press ONE or Enter on the first beat to line it up.")

    def __init__(self, rig):
        super().__init__()
        self.rig, self.cur = rig, -1
        self.setFixedSize(16 * 11, 24)

    def tick(self):
        b = int(self.rig.e.beat) % 16
        if b != self.cur:
            self.cur = b
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        for i in range(16):
            c = T.HOT if i == self.cur else T.FAINT if i % 4 == 0 else T.LINE
            p.fillRect(i * 11, 6, 8, 12, c)


class Lfo(QWidget):
    """Recent history of one modulation source."""

    HINT = ("Modulation signal", "Recent movement of this source. It does nothing until a matrix route uses it.")

    def __init__(self, rig, i):
        super().__init__()
        self.rig, self.i, self.trace = rig, i, [0.0] * 160
        self.setMinimumHeight(44)

    def tick(self):
        self.trace = self.trace[1:] + [float(self.rig.e.meters[SRC + self.i])]
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), T.WELL)
        h, w = self.height(), self.width()
        p.setPen(T.GRID)
        p.drawLine(0, h // 2, w, h // 2)
        p.setPen(QPen(T.MOD, 1.3))
        n = len(self.trace) - 1
        p.drawPolyline(QPolygonF([QPointF(k / n * w, h / 2 - v * (h / 2 - 4)) for k, v in enumerate(self.trace)]))


class Route(QWidget):
    """One row of the modulation matrix."""

    HINT = ("Matrix route", "Click the left side to choose the source and the name to choose the destination. Drag the bar for the amount. Right-click clears it.")

    def __init__(self, rig, i):
        super().__init__()
        self.rig, self.i = rig, i
        self.setFixedHeight(25)
        rig.changed.connect(lambda n: n.startswith(f"mx{i}.") and self.update())

    def tick(self):
        if self.rig.get(f"mx{self.i}.src"):
            self.update()

    def _vals(self):
        g = lambda k: self.rig.get(f"mx{self.i}.{k}")
        return int(g("src")), int(g("dst")), g("amt")

    def _cols(self):
        w = self.width()
        return 24, 24 + 54, 24 + 54 + 110, w - 46

    def paintEvent(self, _):
        p = QPainter(self)
        s, d, a = self._vals()
        c0, c1, c2, c3 = self._cols()
        live, h = s and d, self.height()
        p.setPen(T.GRID)
        p.drawLine(0, h - 1, self.width(), h - 1)
        p.setFont(T.font(11))
        left = Qt.AlignmentFlag.AlignVCenter
        p.setPen(T.DIM)
        p.drawText(QRectF(4, 0, 20, h), left, f"{self.i:02d}")
        p.setPen(T.MOD if live else T.DIM)
        p.drawText(QRectF(c0, 0, 54, h), left, self.rig.param("mx1.src").labels[s])
        p.setPen(T.TEXT if live else T.DIM)
        p.drawText(QRectF(c1, 0, 108, h), left, self.rig.e.params[d - 1].name if d else "---")
        r = QRectF(c2, 9, c3 - c2 - 6, 6)
        p.fillRect(r, T.WELL)
        mid = r.center().x()
        for v, c, t in ((a, T.FAINT, 6), (a * float(self.rig.e.meters[SRC + s]) if live else 0, T.MOD, 6)):
            x = mid + v * r.width() / 2
            p.fillRect(QRectF(min(mid, x), 9, abs(x - mid), t), c)
        p.fillRect(QRectF(mid, 6, 1, 12), T.DIM)
        p.setPen(T.TEXT if live else T.DIM)
        p.drawText(QRectF(c3, 0, 44, h), left | Qt.AlignmentFlag.AlignRight, f"{a:+.2f}")

    def _amount(self, x):
        _, _, c2, c3 = self._cols()
        v = ((x - c2) / (c3 - c2 - 6) - 0.5) * 2
        self.rig.set(f"mx{self.i}.amt", 0 if abs(v) < 0.02 else v)

    def mousePressEvent(self, e):
        c0, c1, c2, c3 = self._cols()
        x = e.position().x()
        self.drag = False
        if e.button() == Qt.MouseButton.RightButton:
            self.rig.clear_route(self.i)
        elif x >= c2:
            self.drag = True
            self._amount(x)
        else:
            m = QMenu(self)
            m.setFont(T.font(11))
            if x < c1:
                for k, s in enumerate(self.rig.param("mx1.src").labels):
                    m.addAction(s, lambda k=k: self.rig.set(f"mx{self.i}.src", k))
            else:
                groups = {}
                for q in self.rig.e.params:
                    if not q.name.startswith("mx"):
                        g = q.name.split(".")[0]
                        groups.setdefault("macro" if g.startswith("macro") else g, []).append(q)
                for g, ps in groups.items():
                    sub = m.addMenu(g)
                    for q in ps:
                        sub.addAction(q.name, lambda q=q: self.rig.set(f"mx{self.i}.dst", q.index + 1))
            m.exec(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if getattr(self, "drag", False):
            self._amount(e.position().x())


class SceneKey(QWidget):
    HINT = ("Scene", "Click to recall this snapshot of the whole panel. Shift+click or right-click stores the current one. Volume and limiter are not included.")

    def __init__(self, rig, i):
        super().__init__()
        self.rig, self.i = rig, i
        self.setFixedHeight(30)
        self.setMinimumWidth(92)
        rig.scenes_changed.connect(self.update)

    def paintEvent(self, _):
        p = QPainter(self)
        s, on = self.rig.scenes[self.i], self.rig.scene == self.i
        r = self.rect().adjusted(0, 0, -1, -1)
        p.setPen(T.HOT if on else T.LINE)
        p.setBrush(T.RAISED if s else T.PANEL)
        p.drawRect(r)
        p.setFont(T.font(10))
        p.setPen(T.HOT if on else T.DIM)
        p.drawText(r.adjusted(7, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, f"F{self.i + 1}")
        p.setPen(T.TEXT if s else T.FAINT)
        p.setFont(T.font(11))
        p.drawText(r.adjusted(28, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, s["name"] if s else "empty")

    def mousePressEvent(self, e):
        store = e.modifiers() & Qt.KeyboardModifier.ShiftModifier or e.button() == Qt.MouseButton.RightButton
        self.rig.store(self.i) if store else self.rig.recall(self.i)


class Console(QLineEdit):
    HINT = ("Console", "Type commands here for exact control. Tab completes names; type help for examples.")

    def __init__(self, rig):
        super().__init__()
        self.rig, self.past, self.at = rig, [], 0
        self.setFont(T.font(12))
        self.setFixedHeight(30)
        self.setPlaceholderText(":  console — help")
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.returnPressed.connect(self.submit)

    def submit(self):
        line = self.text().strip()
        self.clear()
        if not line:
            self.clearFocus()
            return
        self.past.append(line)
        self.at = len(self.past)
        try:
            out = self.rig.run(line)
            if out:
                self.rig.message.emit(out, False)
        except ValueError as e:
            self.rig.message.emit(str(e), True)

    def event(self, e):
        if e.type() == QEvent.Type.KeyPress and e.key() == K.Key_Tab:
            full, hits = self.rig.complete(self.text())
            self.setText(full + (" " if len(hits) == 1 else ""))
            if len(hits) > 1:
                self.rig.message.emit("  ".join(hits[:14]) + (" …" if len(hits) > 14 else ""), False)
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() == K.Key_Escape:
            self.clear()
            self.clearFocus()
        elif e.key() in (K.Key_Up, K.Key_Down) and self.past:
            self.at = min(max(self.at + (1 if e.key() == K.Key_Down else -1), 0), len(self.past))
            self.setText(self.past[self.at] if self.at < len(self.past) else "")
        else:
            super().keyPressEvent(e)


class Window(QWidget):
    def __init__(self, rig, live=True, fps=120):
        super().__init__()
        self.rig = rig
        self.fps = fps  # most the viewing mode draws; it also stays under the screen's refresh rate
        self.setWindowTitle("DJyx")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.held, self.n, self.track = {}, 0, None
        self.msg_until = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        self.modes = QStackedWidget()
        outer.addWidget(self.modes)
        desk = QWidget()
        root = QVBoxLayout(desk)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        root.addLayout(self._top())
        self.wave = Wave(rig)
        root.addWidget(self.wave)
        mid = QHBoxLayout()
        mid.setSpacing(6)
        mid.addWidget(self._left())
        mid.addWidget(self._centre(), 1)
        mid.addWidget(self._right())
        root.addLayout(mid, 1)
        root.addWidget(ChainStrip(rig))
        self.pages = QStackedWidget()
        self.pages.addWidget(self._fx())
        self.pages.addWidget(self._matrix())
        root.addWidget(self.pages)
        root.addLayout(self._bottom())
        self.modes.addWidget(desk)
        self.monitor = Monitor(rig, live)
        self.monitor.back.clicked.connect(self.toggle_view)
        self.monitor.full.clicked.connect(self._fullscreen)
        self.monitor.output = rig.device_label if rig.device else ""
        self.modes.addWidget(self.monitor)

        self.help = text(help_html(), 13)
        self.help.setParent(self)
        self.help.setStyleSheet(f"background: {T.PANEL.name()}; border: 1px solid {T.HOT.name()}; padding: 22px;")
        self.help.hide()

        rig.message.connect(self.say)
        rig.action.connect(self._action)
        self.router = self.player = None
        self.outs = []
        if live:
            self.router, self.player = Router(self), Player(self)
            self.router.state.connect(self._routed)
            self.router.device.connect(self._device)
            self.router.sinks.connect(lambda s: setattr(self, "outs", s))
            self.player.track.connect(self._track)
        self.balloon = hints.Balloon(self, self.describe)
        self.ticking = [w for w in self.findChildren(QWidget) if hasattr(w, "tick") and callable(w.tick)]
        self.timer = QTimer(self, interval=25)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.due = {}
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.setFocus()

    # Layout
    def _top(self):
        rig, h = self.rig, QHBoxLayout()
        h.setSpacing(6)
        h.addWidget(Logo(28))
        h.addWidget(text("DJyx", 23, T.TEXT, True))
        h.addSpacing(10)
        self.cover = Cover(38)
        h.addWidget(self.cover)
        h.addSpacing(4)
        self.title = text("no Spotify signal", 14)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setMinimumWidth(200)
        h.addWidget(self.title, 1)
        self.title.hint = "Track", "Song playing in Spotify."
        for s, c, t in (("|<", "previous", "Previous song"), ("> ||", "play-pause", "Play or pause"), (">|", "next", "Next song")):
            b = Button(s, 40)
            b.hint = t, "Controls Spotify directly." + (" Key: Space." if c == "play-pause" else "")
            b.clicked.connect(lambda c=c: self.player and self.player.send(c))
            h.addWidget(b)
        h.addSpacing(14)
        h.addWidget(BeatLamps(rig))
        self.bpm = text("120.00", 22, T.TEXT, True)
        self.bpm.setFixedWidth(84)
        self.bpm.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(self.bpm)
        self.auto = Button("AUTO", 48)
        self.bpm.hint = "Tempo", "Beats per minute. Synced effects follow this value."
        about = (("Automatic tempo", "Follows the tempo and beat of the song. When off, the current tempo stays locked."),
                 ("Half tempo", "Use it when the detector reads twice the real tempo. Locks the tempo."),
                 ("Double tempo", "Use it when the detector reads half the real tempo. Locks the tempo."),
                 ("Tap tempo", "Press it on the beat, four times or more, to set the tempo by hand. Key: T."),
                 ("Beat one", "Press it on the first beat of a bar to line up the grid. Key: Enter."))
        for (b, f), b_hint in zip(((self.auto, lambda: rig.run("auto")), (Button("÷2", 32), lambda: rig.set_bpm(rig.e.bpm / 2)),
                     (Button("×2", 32), lambda: rig.set_bpm(rig.e.bpm * 2)), (Button("TAP"), lambda: rig.tap(time.monotonic())),
                     (Button("ONE"), rig.downbeat)), about):
            b.hint = b_hint
            b.clicked.connect(f)
            h.addWidget(b)
        h.addSpacing(14)
        self.stat = text("", 11, T.DIM)
        self.stat.setFixedWidth(172)
        h.addWidget(self.stat)
        self.out = Button("OUTPUT", 64)
        self.out.clicked.connect(self._outputs)
        self.route = Button("CAPTURE SPOTIFY", 168)
        self.route.clicked.connect(self._toggle_route)
        self.stat.hint = "Engine", "DSP is the share of available time the audio engine uses. LAT is the delay the panel adds."
        self.out.hint = "Output", "Chooses the speakers or headphones that play the result."
        self.route.hint = "Capture Spotify", "Sends Spotify's sound through the panel. Other apps are not affected. Press again to release it."
        self.view = Button("VIEW  I", 70)
        self.view.hint = "Viewing mode", "A separate screen to watch the EQ, the stereo field and every measurement of the song. Key: I."
        self.view.clicked.connect(self.toggle_view)
        h.addWidget(self.view)
        h.addWidget(self.out)
        h.addWidget(self.route)
        return h

    def _left(self):
        rig, w = self.rig, QWidget()
        w.setFixedWidth(292)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        iso = Panel(rig, "ISOLATOR", "iso.on", "LR4")
        iso.row(*[Knob(rig, f"iso.{b}", b, 56) for b in ("low", "mid", "high")])
        iso.row(*[Toggle(rig, f"iso.k{b}", "KILL", T.KILL, key=k) for b, k in (("low", "Q"), ("mid", "W"), ("high", "E"))])
        iso.row(Knob(rig, "iso.f1", "XOVER 1", 30), Knob(rig, "iso.f2", "XOVER 2", 30), Knob(rig, "in.gain", "TRIM", 30),
                Toggle(rig, "in.inv", "Ø"))
        filt = Panel(rig, "SWEEP", "filt.on", "LP — HP")
        side = QVBoxLayout()
        row = QHBoxLayout()
        side.addWidget(Pick(rig, "filt.slope", "dB/OCT"))
        row.addWidget(Knob(rig, "filt.res", "RESO", 34))
        row.addWidget(Knob(rig, "filt.drive", "DRIVE", 34))
        side.addLayout(row)
        h = QHBoxLayout()
        h.addWidget(Knob(rig, "filt.pos", "CUTOFF", 82, T.MOD))
        h.addLayout(side)
        filt.body.addLayout(h)
        v.addWidget(iso)
        v.addWidget(filt)
        mac = Panel(rig, "MACROS", hint="MAC1–4 in the matrix")
        mac.row(*[Knob(rig, f"macro{i}", f"MAC {i}", 36, T.MOD) for i in range(1, 5)])
        mac.body.addStretch(1)
        v.addWidget(mac, 1)
        return w

    def _centre(self):
        rig = self.rig
        p = self.eqpanel = Panel(rig, "MIX EQ", "eq.on")
        self.eq = EqGraph(rig)
        p.body.addWidget(self.eq, 1)
        h = QHBoxLayout()
        h.setSpacing(5)
        self.bandname = text("", 22, T.HOT, True)
        self.bandname.setFixedWidth(26)
        self.bandname.hint = "Selected band", "The controls on this row edit this band. Click a point in the graph to choose another."
        h.addWidget(self.bandname)
        self.band = {"on": Toggle(rig, "eq4.on", "ON", width=40), "type": Pick(rig, "eq4.type", "TYPE"), "ch": Pick(rig, "eq4.ch", "CHANNEL")}
        for k, n in (("freq", "FREQ"), ("gain", "GAIN"), ("q", "Q"), ("thr", "DYN THR"), ("range", "DYN RNG")):
            self.band[k] = Knob(rig, f"eq4.{k}", n, 38, T.MOD if k in ("thr", "range") else None)
        for k, w in self.band.items():
            if k == "freq":
                h.addStretch(1)
                for b in self._eq_buttons():
                    h.addWidget(b)
                h.addStretch(1)
                self.preamp = Knob(rig, "dq.gain", "PREAMP", 38, T.TRACE)
                h.addWidget(self.preamp)
            if not isinstance(w, Knob):
                w.setMaximumWidth(110)
            h.addWidget(w)
        p.body.addLayout(h)
        self.eq.selected.connect(self._band)
        rig.eq_changed.connect(self._layer)
        self.eq.sel = 4
        self._layer()
        return p

    def _eq_buttons(self):
        rig = self.rig
        self.mix, self.dev, self.ab = Button("MIX"), Button("DEVICE"), Button("A", 34)
        self.move_eq, flat = Button("TO DEVICE", 84), Button("FLAT")
        self.mix.hint = "Mix EQ", "Your creative EQ. It sits in the chain and is stored in scenes. Key M switches layer."
        self.dev.hint = "Device EQ", ("Correction for the headphones or speaker in use. DJyx keeps one for each output and loads it by itself "
                                      "when you change. Key M switches layer.")
        self.ab.hint = "Compare A/B", "Switches between two versions of this EQ. B starts as a copy of A: change it and compare. Key: C."
        flat.hint = "Flat", "Resets every band of the EQ you are editing. Ctrl+Z brings it back."
        self.move_eq.hint = "To device", "Moves the mix EQ to the current output, replacing its correction, and leaves the mix EQ flat."
        for b, f in ((self.mix, lambda: rig.set_layer("eq")), (self.dev, lambda: rig.set_layer("dq")), (self.ab, rig.swap_slot),
                     (flat, rig.flat), (self.move_eq, lambda: self.say(rig.run("todevice")))):
            b.clicked.connect(f)
        return self.mix, self.dev, self.ab, flat, self.move_eq

    def _layer(self):
        k, rig = self.rig.layer, self.rig
        self.eqpanel.on = f"{k}.on"
        self.eqpanel.title = "MIX EQ" if k == "eq" else "DEVICE EQ"
        self.eqpanel.hint = f"output: {rig.device_label}"[:90] if rig.device else ""
        self.eqpanel.update()
        self.mix.set(k == "eq")
        self.dev.set(k == "dq")
        self.ab.set(rig.slots[k][0] == 1, "AB"[rig.slots[k][0]])
        self.move_eq.setVisible(k == "eq")
        self.preamp.setVisible(k == "dq")
        self._band(self.eq.sel)

    def _device(self, name, label):
        self.monitor.output = label
        if name != self.rig.device:
            known = self.rig.set_device(name, label)
            self.say(f"{'loaded' if known else 'new'} device EQ: {label}")

    def _keep(self):
        try:
            self.rig.keep_device()
        except OSError as err:
            self.say(f"could not save the device EQ: {err}", True)

    def _band(self, i):
        self.bandname.setText(str(i))
        for k, w in self.band.items():
            w.rebind(f"{self.rig.layer}{i}.{k}")

    def _right(self):
        rig = self.rig
        p = Panel(rig, "METERING", hint="BS.1770")
        p.setFixedWidth(322)
        p.row(Levels(rig), Gonio(rig))
        p.body.addWidget(LoudnessLog(rig))
        return p

    def _fx(self):
        rig, w = self.rig, QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        S = 36
        kn = lambda n, l=None: Knob(rig, n, l, S)
        deck = Panel(rig, "DECK", "deck.on")
        deck.row(Toggle(rig, "deck.roll", "ROLL", key="A"))
        deck.row(Toggle(rig, "deck.rev", "REVERSE", key="S"))
        deck.row(Toggle(rig, "deck.brake", "BRAKE", key="D"))
        deck.row(Pick(rig, "deck.div", "DIV  Z X", 62), kn("deck.stop", "STOP"))
        deck.row(Toggle(rig, "deck.quant", "QUANTIZE"))
        crush = Panel(rig, "CRUSH", "crush.on", "L")
        crush.grid(2, kn("crush.bits"), kn("crush.down", "RATE"), kn("crush.drive"), kn("crush.mix"))
        mod = Panel(rig, "MOD", "mod.on", "K")
        mod.row(Pick(rig, "mod.type", "TYPE", 66), Pick(rig, "mod.rate", "RATE", 54), Toggle(rig, "mod.sync", "SYNC"))
        mod.grid(3, kn("mod.hz", "FREE"), kn("mod.center", "CENTER"), kn("mod.depth"), kn("mod.fb", "FDBK"), kn("mod.mix"))
        gate = Panel(rig, "GATE", "gate.on", "J")
        gate.body.addWidget(Steps(rig), 1)
        gate.row(Pick(rig, "gate.rate", "STEP"), kn("gate.depth"), kn("gate.smooth"))
        echo = Panel(rig, "ECHO", "echo.on", "F")
        echo.row(Pick(rig, "echo.div", "TIME"), Toggle(rig, "echo.freeze", "FREEZE", T.TRACE, key="G"))
        echo.grid(3, kn("echo.fb", "FDBK"), kn("echo.hp"), kn("echo.lp"), kn("echo.ping"), kn("echo.duck"), kn("echo.mix"))
        verb = Panel(rig, "REVERB", "verb.on", "R")
        verb.row(Toggle(rig, "verb.freeze", "FREEZE", T.TRACE, key="H"))
        verb.grid(3, kn("verb.pre"), kn("verb.size"), kn("verb.decay"), kn("verb.damp"), kn("verb.lowcut", "LOCUT"), kn("verb.mix"))
        comp = Panel(rig, "BUS COMP", "comp.on")
        comp.grid(4, kn("comp.thr"), kn("comp.ratio"), kn("comp.att"), kn("comp.rel"), kn("comp.knee"), kn("comp.hpf", "SC HPF"),
                  kn("comp.makeup", "GAIN"), kn("comp.mix"))
        mst = Panel(rig, "MASTER")
        mst.grid(3, kn("mst.width"), kn("mst.mono", "MONO <"), kn("mst.gain", "OUT"), kn("mst.ceil", "CEILING"), kn("mst.rel", "RELEASE"))
        mst.row(Toggle(rig, "mst.lim", "LIMIT"), Toggle(rig, "mst.dry", "A/B", T.TRACE, key="V"))
        for p, s in ((deck, 3), (crush, 2), (mod, 3), (gate, 5), (echo, 3), (verb, 3), (comp, 4), (mst, 3)):
            if p is not gate:
                p.body.addStretch(1)
            h.addWidget(p, s)
        w.setFixedHeight(246)
        return w

    def _matrix(self):
        rig, w = self.rig, QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        for i in range(1, 5):
            p = Panel(rig, f"LFO {i}")
            p.body.addWidget(Lfo(rig, i), 1)
            p.row(Pick(rig, f"lfo{i}.shape", "SHAPE"), Pick(rig, f"lfo{i}.rate", "RATE"))
            p.row(Toggle(rig, f"lfo{i}.sync", "SYNC"), Knob(rig, f"lfo{i}.hz", "FREE", 34, T.MOD), Knob(rig, f"lfo{i}.phase", "PHASE", 34, T.MOD))
            h.addWidget(p, 3)
        m = Panel(rig, "ENVELOPE")
        m.body.addWidget(Lfo(rig, 5), 1)
        m.row(Knob(rig, "env.att", "ATTACK", 36, T.MOD), Knob(rig, "env.rel", "RELEASE", 36, T.MOD))
        h.addWidget(m, 2)
        t = Panel(rig, "MATRIX", hint="click = source / destination · drag = amount · right-click = clear")
        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(0)
        for i in range(16):
            g.addWidget(Route(rig, i + 1), i % 8, i // 8)
        t.body.addLayout(g)
        t.body.addStretch(1)
        h.addWidget(t, 11)
        w.setFixedHeight(246)
        return w

    def _bottom(self):
        v, h = QVBoxLayout(), QHBoxLayout()
        h.setSpacing(4)
        for i in range(SCENES):
            h.addWidget(SceneKey(self.rig, i), 1)
        self.morph = Button("MORPH 0", 92)
        self.morph.clicked.connect(self._morph)
        self.page = Button("MATRIX  Tab", 104)
        self.page.clicked.connect(self._flip)
        b = Button("PANIC", 62, T.KILL)
        b.clicked.connect(self.rig.panic)
        self.morph.hint = "Morph", "Beats a scene takes to blend in when recalled. At 0 the change is immediate."
        self.page.hint = "Page", "Switches between the effects and the modulation matrix. Key: Tab."
        b.hint = "Panic", "Releases every held effect, centres the filter and clears echo and reverb tails. Key: Esc."
        for w in (self.morph, self.page, b):
            w.setFixedHeight(30)
            h.addWidget(w)
        self.console = Console(self.rig)
        h.addWidget(self.console, 5)
        self.status = text("", 12, T.DIM)
        self.status.setFixedHeight(18)
        self.rig.scenes_changed.connect(lambda: self.morph.set(self.rig.morph_beats > 0, f"MORPH {self.rig.morph_beats:g}"))
        v.setSpacing(4)
        v.addLayout(h)
        v.addWidget(self.status)
        return v

    # Behaviour
    def say(self, s, bad=False):
        self.status.setStyleSheet(f"color: {(T.KILL if bad else T.TEXT).name()};")
        self.status.setText(s)
        self.msg_until = time.monotonic() + 8

    def _action(self, what, arg):
        if what == "prefill":
            self.console.setText(arg)
            self.console.setFocus()
        elif what == "help":
            self._help()
        elif what == "route":
            self._toggle_route()
        elif what == "out":
            if not arg:
                self.say("   ".join(f"{i + 1} {d}" for i, (_, d) in enumerate(self.outs)) or "no outputs")
            elif arg.isdigit() and 0 < int(arg) <= len(self.outs):
                self._set_output(*self.outs[int(arg) - 1])
            else:
                self.say("out: pick a number from the list", True)

    def _help(self):
        self.help.adjustSize()
        self.help.move((self.width() - self.help.width()) // 2, (self.height() - self.help.height()) // 2)
        self.help.setVisible(not self.help.isVisible())
        self.help.raise_()

    def _outputs(self):
        m = QMenu(self)
        m.setFont(T.font(11))
        m.addAction("system default", lambda: self._set_output(None, "system default"))
        for n, d in self.outs:
            m.addAction(d, lambda n=n, d=d: self._set_output(n, d))
        m.exec(self.out.mapToGlobal(self.out.rect().bottomLeft()))

    def _set_output(self, name, label):
        if self.router:
            self.router.set_output(name)
            self.say(f"output: {label}")

    def _toggle_route(self):
        if self.router:
            self.router.set_wanted(not self.router.wanted)

    def _routed(self, s):
        self.monitor.captured = s
        self.route.set(s != "off", {"off": "CAPTURE SPOTIFY", "waiting": "WAITING…", "on": "SPOTIFY IN DJyx"}[s])

    def _track(self, status, artist, title, cover="", album="", length=""):
        self.monitor.track(status, artist, title, cover, album, length)
        new = (artist, title)
        self.title.setText(f"{artist} — {title}" if title else "no Spotify signal")
        self.cover.load(cover)
        if new != self.track:
            self.track = new
            self.rig.new_track()

    def _morph(self):
        steps = [0, 1, 2, 4, 8, 16, 32]
        self.rig.morph_beats = next((s for s in steps if s > self.rig.morph_beats), 0)
        self.rig.scenes_changed.emit()

    def _flip(self):
        self.pages.setCurrentIndex(1 - self.pages.currentIndex())
        self.page.set(text="MATRIX  Tab" if self.pages.currentIndex() == 0 else "FX  Tab")

    def toggle_view(self):
        self._release()
        self.help.hide()
        self.modes.setCurrentIndex(1 - self.modes.currentIndex())
        self.setFocus()

    def viewing(self):
        return self.modes.currentIndex() == 1

    def _fullscreen(self):
        self.setWindowState(self.windowState() ^ Qt.WindowState.WindowFullScreen)

    def every(self, name, seconds):
        now = time.monotonic()
        if now < self.due.get(name, 0):
            return False
        self.due[name] = now + seconds
        return True

    def _pace(self, cost):
        """The desk refreshes 40 times a second; the viewing mode as often as the screen can show, up to self.fps."""
        if not self.viewing():
            self.timer.setInterval(25)
            return
        screen = self.screen()
        hz = min(max(screen.refreshRate() if screen else 60, 30), self.fps)
        self.timer.setInterval(max(1, round(1000 / hz - cost * 1000)))  # what the frame took comes off the wait

    def tick(self):
        start = time.perf_counter()
        rig = self.rig
        rig.tick()
        self.monitor.follow()
        for w in self.ticking:
            if w.isVisible():
                w.tick()
        self.balloon.poll()
        if self.every("keep", 10) and self.n:
            self._keep()
        self.n += 1
        if self.every("tempo", 1):
            rig.track_tempo()
        self._pace(time.perf_counter() - start)
        if self.every("status", 0.25):
            e = rig.e
            self.bpm.setText(f"{e.bpm:.2f}")
            self.auto.set(rig.auto)
            q = e.meter("quantum")
            self.stat.setText(f"DSP {e.meter('load') * 100:4.1f}%  LAT {(q + 107) / RATE * 1000:4.1f}ms" if e.meter("running") else "NO SIGNAL")
            if self.msg_until and time.monotonic() > self.msg_until:
                self.msg_until = 0
                self.status.setText("")

    def event(self, e):
        # Tab reaches us here, before Qt uses it to move the focus.
        if e.type() == QEvent.Type.KeyPress and e.key() == K.Key_Tab:
            if not self.viewing():
                self._flip()
            return True
        if e.type() == QEvent.Type.WindowDeactivate:
            self._release()
        return super().event(e)

    def describe(self, pos):
        """Finds what lies under a point: (title, explanation, facts) or None."""
        w = self.childAt(pos)
        while w and w is not self:
            at = w.mapFrom(self, pos)
            if isinstance(w, EqGraph) and not w.view and (i := w._hit(QPointF(at))):
                return (f"Band {i}", "Drag to move it. Wheel changes Q, Shift+drag sets the dynamic range, double-click switches it "
                        "and right-click changes its type. Drag with the middle button to hear only this band.",
                        hints.facts(self.rig, f"{self.rig.layer}{i}.freq"))
            if isinstance(w, Control):
                key = next((k.name.removeprefix("Key_") for k, n in {**HOLD, **LATCH}.items() if n == w.name), "")
                return w.label, hints.entry(w.name), hints.facts(self.rig, w.name, key)
            if isinstance(w, Steps):
                return "Step pattern", "Draw the volume of each of the 16 steps. Right-drag clears them."
            if isinstance(w, ChainStrip):
                m = SLOTS[self.rig.e.order[w._at(at.x())]]
                return m, hints.PARAMS[hints.SLOT[m]], "Click to switch it on or off. Drag to change its place in the signal path."
            if isinstance(w, Panel):
                if w.on:
                    return w.title, hints.entry(w.on), "Click the title to switch it on or off."
                t = "Wave generator: moves any parameter by itself through the matrix." if w.title.startswith("LFO") else hints.PANELS[w.title]
                return w.title, t
            found = getattr(w, "hint", None) or getattr(w, "HINT", None) or HINTS.get(type(w))
            if found and isinstance(found, tuple):
                return found
            w = w.parentWidget()
        return None

    def _release(self):
        for name in self.held.values():
            self.rig.set(name, 0, record=False)
        self.held.clear()

    def keyPressEvent(self, e):
        ctrl = e.modifiers() & Qt.KeyboardModifier.ControlModifier
        if e.isAutoRepeat() and not ctrl and e.key() not in (K.Key_Left, K.Key_Right):
            return
        k, rig = e.key(), self.rig
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if k == K.Key_F11:
            self._fullscreen()
            return
        if k == K.Key_I and not ctrl:
            self.toggle_view()
            return
        if self.viewing():
            # The viewing mode only looks: playback is the one thing it controls.
            if k == K.Key_Escape:
                self.toggle_view()
            elif k == K.Key_Space and self.player:
                self.player.send("play-pause")
            return
        if ctrl:
            if k in (K.Key_Z, K.Key_Y):
                self.say(rig.undo(redo=shift or k == K.Key_Y))
            return
        if e.text() == ":":
            self.console.setFocus()
        elif k == K.Key_B:
            name = f"{rig.layer}.listen"
            self.held[k] = name
            rig.set(name, self.eq.sel)
        elif k == K.Key_M:
            rig.set_layer("dq" if rig.layer == "eq" else "eq")
        elif k == K.Key_C:
            self.say(f"{LAYERS[rig.layer].lower()} EQ: {rig.swap_slot()}")
        elif k in HOLD:
            name = HOLD[k]
            if shift:
                rig.set(name, rig.get(name) < 0.5)
            elif rig.get(name) > 0.5:
                rig.set(name, 0)  # a plain press frees a latched control
            else:
                self.held[k] = name
                rig.set(name, 1, record=False)
        elif k in LATCH:
            rig.set(LATCH[k], rig.get(LATCH[k]) < 0.5)
        elif K.Key_F1 <= k <= K.Key_F8:
            i = k - K.Key_F1
            if shift:
                rig.store(i)
                self.say(f"stored in F{i + 1}")
            else:
                rig.recall(i)
        elif k in (K.Key_Z, K.Key_X):
            rig.nudge("deck.div", -1 if k == K.Key_Z else 1)
        elif k in (K.Key_Left, K.Key_Right):
            rig.shift((-5 if k == K.Key_Left else 5) / 1000 * rig.e.bpm / 60)
        elif k == K.Key_T:
            rig.tap(time.monotonic())
        elif k in (K.Key_Return, K.Key_Enter):
            rig.downbeat()
        elif k == K.Key_Space and self.player:
            self.player.send("play-pause")
        elif k == K.Key_Escape:
            if self.help.isVisible():
                self.help.hide()
            else:
                self.held.clear()
                rig.panic()
        elif e.text() == "?":
            self._help()

    def keyReleaseEvent(self, e):
        if not e.isAutoRepeat() and e.key() in self.held:
            self.rig.set(self.held.pop(e.key()), 0, record=False)

    def mousePressEvent(self, _):
        self.help.hide()
        self.setFocus()

    def closeEvent(self, e):
        self.timer.stop()
        self._release()
        for k in PUNCH + ("mst.dry",):
            self.rig.set(k, 0)
        self._keep()
        try:
            self.rig.save(CONFIG / "session.json")
        except OSError as err:
            print(f"djyx: could not save the session: {err}")
        if self.router:
            self.router.shutdown()
            self.player.stop()
        self.rig.e.stop()
        e.accept()
        QApplication.quit()
