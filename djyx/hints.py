"""Explanations shown in a balloon when the pointer rests on a control."""
import re
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QCursor, QPainterPath, QPen, QPolygonF, QTextDocument
from PySide6.QtWidgets import QApplication, QWidget

from . import theme as T
from .core import BOOL, SLOTS
from .widgets import painter

DELAY = 3.0
_SYNC = "Locks the speed to the song's tempo. When off, FREE sets it in hertz."

# Numbered parameters share one entry: eq3.gain is looked up as eq#.gain.
PARAMS = {
    "in.gain": "Level going into the panel. Lower it if a boosted EQ drives the limiter too hard.",
    "in.inv": "Inverts the polarity of both channels.",
    "in.swap": "Swaps the left and right channels.",
    "iso.on": "Three-band isolator: splits the song into lows, mids and highs to mix or remove each one.",
    "iso.low": "Level of the lows: kick and bass. Fully left removes them.",
    "iso.mid": "Level of the mids: vocals and most instruments. Fully left removes them.",
    "iso.high": "Level of the highs: hats, cymbals and air. Fully left removes them.",
    "iso.klow": "Silences the lows at once. Classic use: cut the bass before a drop and bring it back on the beat.",
    "iso.kmid": "Silences the mids at once, which removes most of the vocal.",
    "iso.khigh": "Silences the highs at once.",
    "iso.f1": "Frequency where the lows end and the mids begin.",
    "iso.f2": "Frequency where the mids end and the highs begin.",
    "eq.on": "Eight-band equaliser for the mix. It is part of the chain and of every scene.",
    "dq.on": "Eight-band equaliser for the current output. Each pair of headphones or speaker keeps its own.",
    "dq.gain": "Level before the device EQ. Lower it by about as much as your highest boost, so the limiter does not have to work.",
    "eq.listen": "Plays only the region of the chosen band, to find what you want to change.",
    "eq#.on": "Switches this band on or off.",
    "eq#.type": "Shape of the band: bell, low or high shelf, low-pass, high-pass, notch or band-pass.",
    "eq#.ch": "Where the band acts: stereo, only the centre (MID), only the sides (SIDE), or one channel.",
    "eq#.freq": "Frequency the band acts on.",
    "eq#.gain": "How much the band boosts or cuts. Only bells and shelves use it.",
    "eq#.q": "Width of the band. High values are narrow and surgical, low values are wide and gentle.",
    "eq#.thr": "Level above which the dynamic range of this band starts to act.",
    "eq#.range": "Dynamic EQ: how far the gain moves when the band gets loud. Negative tames it, positive pushes it. Zero is off.",
    "filt.on": "Sweep filter: a single knob for build-ups and transitions.",
    "filt.pos": "Left closes a low-pass and leaves the bass. Right closes a high-pass and leaves the treble. The centre does nothing.",
    "filt.res": "Emphasis at the cutoff point. High values whistle.",
    "filt.slope": "How steeply the filter cuts, in decibels per octave.",
    "filt.drive": "Saturates the signal before the filter for a dirtier sound.",
    "deck.on": "Deck effects that work on the last seconds of the song: roll, reverse and brake.",
    "deck.roll": "Repeats a short slice while active. On release the song continues where it would have been.",
    "deck.rev": "Plays the song backwards while active, then returns to the live position.",
    "deck.brake": "Slows the song to a stop, like switching off a turntable. Releasing it returns to the live position.",
    "deck.div": "Length of the repeated slice, as a fraction of a bar.",
    "deck.quant": "Starts the roll on the nearest previous division of the beat instead of the instant you press.",
    "deck.stop": "Time the brake takes to stop the song.",
    "crush.on": "Digital degradation: fewer bits and a lower sample rate.",
    "crush.bits": "Bit depth. Fewer bits add a grainy noise.",
    "crush.down": "Divides the sample rate. Higher values sound more metallic.",
    "crush.drive": "Distortion before the bit reduction.",
    "crush.mix": "Balance between the clean and the crushed signal.",
    "mod.on": "Movement effects: flanger, phaser or chorus.",
    "mod.type": "FLANGE is a jet-like sweep, PHASE is softer and swirling, CHORUS thickens the sound.",
    "mod.sync": _SYNC,
    "mod.rate": "Length of one full sweep when SYNC is on.",
    "mod.hz": "Speed of the sweep when SYNC is off.",
    "mod.depth": "How far the sweep travels.",
    "mod.fb": "Feeds the effect back into itself for a sharper sound. Negative values change its character.",
    "mod.center": "Frequency the flanger and phaser sweep around. The chorus ignores it.",
    "mod.mix": "Balance between the clean signal and the effect.",
    "gate.on": "Rhythmic gate: chops the volume following a 16-step pattern.",
    "gate.rate": "Length of each step.",
    "gate.depth": "How much the low steps reduce the volume. At 100% an empty step is silent.",
    "gate.smooth": "Softens the edges of each step. Low values are hard and percussive.",
    "gate.s#": "Volume of this step.",
    "echo.on": "Opens the send to the echo. When you close it, the repeats fade out naturally.",
    "echo.div": "Time between repeats, locked to the tempo.",
    "echo.fb": "How much each repeat feeds the next. Above 100% the echo builds up on its own.",
    "echo.hp": "Removes lows from the repeats so they do not muddy the bass.",
    "echo.lp": "Removes highs from the repeats so they sound darker and further away.",
    "echo.ping": "Bounces the repeats between left and right.",
    "echo.duck": "Lowers the echo while the song is loud and lets it through in the gaps.",
    "echo.mix": "Volume of the repeats.",
    "echo.freeze": "Holds the current repeats forever and lets nothing new in.",
    "verb.on": "Opens the send to the reverb. When you close it, the tail fades out naturally.",
    "verb.pre": "Gap before the reverb starts. Longer values keep the song clear.",
    "verb.size": "Size of the simulated room.",
    "verb.decay": "Time the tail takes to disappear.",
    "verb.damp": "Absorbs the highs in the tail. Low values sound darker.",
    "verb.lowcut": "Removes lows from the reverb to keep the bass clean.",
    "verb.mix": "Volume of the reverb.",
    "verb.freeze": "Holds the current tail forever and lets nothing new in.",
    "comp.on": "Bus compressor: evens out the level and glues the mix together.",
    "comp.thr": "Level above which compression begins.",
    "comp.ratio": "Strength of the compression. At 4:1, going 4 dB over comes out as 1 dB over.",
    "comp.att": "Time it takes to react. Slow values let the hits through.",
    "comp.rel": "Time it takes to let go once the level drops.",
    "comp.knee": "Softens the start of the compression around the threshold.",
    "comp.hpf": "Makes the detector ignore the lows, so the kick does not pump the whole mix.",
    "comp.makeup": "Level added after compressing, to recover the lost volume.",
    "comp.mix": "Parallel compression: blends the compressed and original signals.",
    "mst.width": "Stereo width. 0 is mono, 1 leaves it untouched, 2 exaggerates the sides.",
    "mst.mono": "Makes everything below this frequency mono, for a solid bass. At minimum it is off.",
    "mst.gain": "Output volume of the panel, before the limiter.",
    "mst.lim": "Stops peaks from going over the ceiling. Leave it on to protect your ears and speakers.",
    "mst.ceil": "Highest level the limiter allows.",
    "mst.rel": "Time the limiter takes to recover after a peak. Very short values can distort.",
    "mst.dry": "Plays the original signal, to compare it with your processing.",
    "lfo#.sync": _SYNC,
    "lfo#.rate": "Length of one cycle when SYNC is on.",
    "lfo#.hz": "Speed when SYNC is off.",
    "lfo#.shape": "Waveform of the movement. S+H jumps to a random value on each cycle.",
    "lfo#.phase": "Point of the cycle where the wave starts.",
    "env.att": "How fast the follower rises when the song gets louder.",
    "env.rel": "How fast the follower falls when the song gets quieter.",
    "macro#": "Free knob: assign it to several parameters in the matrix and move them all at once.",
    "mx#.src": "What creates the movement on this route.",
    "mx#.dst": "Parameter this route moves.",
    "mx#.amt": "Amount and direction of the movement.",
}
SLOT = dict(zip(SLOTS, ("iso.on", "eq.on", "filt.on", "deck.on", "crush.on", "mod.on", "gate.on", "echo.on", "verb.on", "comp.on")))
PANELS = {
    "METERING": "Level, stereo image and loudness of the signal.",
    "MASTER": "Final stage, always last: stereo width, output volume and limiter.",
    "MACROS": "Four free knobs. Each one can move several parameters through the matrix.",
    "MATRIX": "Connects a source of movement to any parameter. Click to choose, drag for the amount, right-click to clear.",
    "ENVELOPE": "Turns the loudness of the song into a control signal, available as ENV and ENVLO in the matrix.",
}


def entry(name):
    for n in (name, re.sub("^dq", "eq", name)):  # both equalisers share their band texts
        for key in (n, re.sub(r"\d+", "#", n, count=1)):
            if key in PARAMS:
                return PARAMS[key]
    raise KeyError(name)


class Balloon(QWidget):
    """Speech balloon drawn inside the window, so it never takes the focus or the pointer."""
    TIP, PAD, WIDTH = 9, 12, 290

    def __init__(self, window, describe):
        super().__init__(window)
        self.win, self.describe = window, describe
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.doc = QTextDocument(self)
        self.doc.setDocumentMargin(0)
        self.pos_, self.since, self.spent = None, 0.0, False
        self.below, self.tip = True, 0.0
        self.hide()

    def rest(self, pos, now):
        """Called on every frame with the pointer position, or None when there is nothing to explain."""
        if pos is None or self.pos_ is None or (pos - self.pos_).manhattanLength() > 3:
            self.pos_, self.since, self.spent = pos, now, False
            self.hide()
        elif not self.spent and now - self.since >= DELAY:
            self.spent = True  # one attempt per rest
            found = self.describe(pos)
            if found:
                self.popup(pos, *found)

    def poll(self):
        busy = (not self.win.rig.hints or not self.win.underMouse() or not self.win.isActiveWindow() or self.win.help.isVisible()
                or QApplication.activePopupWidget() or QApplication.mouseButtons() != Qt.MouseButton.NoButton)
        self.rest(None if busy else self.win.mapFromGlobal(QCursor.pos()), time.monotonic())

    def popup(self, pos, title, body, facts=""):
        self.doc.setDefaultFont(T.font(12))
        html = f'<p style="margin:0;color:{T.HOT.name()};font-weight:700">{title}</p><p style="margin:4px 0 0 0;color:{T.TEXT.name()}">{body}</p>'
        if facts:
            html += f'<p style="margin:6px 0 0 0;color:{T.DIM.name()}">{facts}</p>'
        self.doc.setHtml(html)
        self.doc.setTextWidth(self.WIDTH)
        w, h = self.WIDTH + 2 * self.PAD, int(self.doc.size().height()) + 2 * self.PAD + self.TIP
        self.below = pos.y() + 20 + h < self.win.height()
        x = min(max(pos.x() - 30, 6), self.win.width() - w - 6)
        self.setGeometry(x, pos.y() + 20 if self.below else pos.y() - h - 6, w, h)
        self.tip = min(max(pos.x() - x, 16), w - 16)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        w, h, t = self.width(), self.height(), self.TIP
        top = t if self.below else 0.5
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0.5, top, w - 1, h - t - 1), 5, 5)
        edge, peak = (top + 1, 1) if self.below else (h - t - 1.5, h - 1)
        arrow = QPainterPath()
        arrow.addPolygon(QPolygonF([QPointF(self.tip - 8, edge), QPointF(self.tip, peak), QPointF(self.tip + 8, edge)]))
        arrow.closeSubpath()
        p.setPen(QPen(T.HOT, 1))
        p.setBrush(T.RAISED)
        p.drawPath(shape.united(arrow))
        p.translate(self.PAD, top + self.PAD - 1)
        self.doc.drawContents(p)


def facts(rig, name, key=""):
    p = rig.param(name)
    out = [f"Now {p.text(rig.get(name))}"]
    if p.curve != BOOL:
        if not p.labels:
            out.append(f"range {p.text(p.lo)} to {p.text(p.hi)}")
        out.append(f"default {p.text(p.default)}")
    if key:
        out.append(f"key {key}")
    return " · ".join(out) + f"<br>{name}"
