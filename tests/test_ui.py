"""Interface, command language and session tests. Runs offscreen, without PipeWire."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="djyx-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PySide6.QtCore import QBuffer, QByteArray, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtNetwork import QNetworkReply  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from djyx import hints  # noqa: E402
from djyx.cover import cover_url  # noqa: E402
from djyx.monitor import Song, camelot  # noqa: E402
from djyx.core import SLOTS  # noqa: E402
from djyx.rig import CONFIG, Rig  # noqa: E402
from djyx.window import Window  # noqa: E402

app = QApplication([])
rig = Rig()
win = Window(rig, live=False)
win.timer.stop()
win.resize(1840, 1000)
win.show()
win.activateWindow()
app.processEvents()
K, SHIFT = Qt.Key, Qt.KeyboardModifier.ShiftModifier
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name:<44} {detail}")


def error(line):
    try:
        rig.run(line)
    except ValueError as e:
        return str(e)
    return ""


def run(seconds):
    for _ in range(int(seconds * 40)):
        rig.e.process(np.zeros((1200, 2), np.float32))
        win.tick()


check("shortcuts own the focus at start", not win.console.hasFocus() and win.hasFocus())
QTest.keyPress(win, K.Key_Q)
held = rig.get("iso.klow")
QTest.keyRelease(win, K.Key_Q)
check("Q holds the low kill", held == 1 and rig.get("iso.klow") == 0)
QTest.keyClick(win, K.Key_W, SHIFT)
latched = rig.get("iso.kmid")
QTest.keyClick(win, K.Key_W)
check("Shift latches, a plain press frees", latched == 1 and rig.get("iso.kmid") == 0)
page = win.pages.currentIndex()
QTest.keyClick(win, K.Key_Tab)
check("Tab flips the page", win.pages.currentIndex() != page)
QTest.keyClicks(win, ":")
check("colon opens the console", win.console.hasFocus())
QTest.keyClicks(win.console, "eq3.gain 5.5")
QTest.keyClick(win.console, K.Key_Return)
check("console sets a value", abs(rig.get("eq3.gain") - 5.5) < 1e-3)
win.console.setText("verb.dec")
QTest.keyClick(win.console, K.Key_Tab)
check("Tab completes a parameter", win.console.text() == "verb.decay ", repr(win.console.text()))
QTest.keyClick(win.console, K.Key_Escape)
check("Esc returns to the shortcuts", not win.console.hasFocus())

rig.run("eq1.freq 2.4k")
rig.run("echo.div 1/8D")
rig.run("mst.width 50%")
check("units are understood", abs(rig.get("eq1.freq") - 2400) < 1 and rig.get("echo.div") == 5 and abs(rig.get("mst.width") - .5) < 1e-3)
check("bad input is reported", all(map(error, ("eq1.freq 99k", "eq1.freq nan", "eq1.freq x", "map lfo9 filt.pos", "map lfo1 nope",
                                                "map lfo1 mx1.amt", "chain iso iso", "chain foo", "scene 12", "save ../x", "load no",
                                                "bpm abc", "what", "map", 'store "1'))))
rig.run("chain verb echo")
check("chain repatches", [SLOTS[i] for i in rig.e.order][:2] == ["VERB", "ECHO"] and sorted(rig.e.order) == list(range(10)))

rig.run("map lfo2 filt.pos 0.4")
rig.run("store 1 AAA")
rig.run("mst.gain -20")
rig.run("init")
check("init keeps the output level", rig.get("mst.gain") == -20 and not rig.routes())
rig.run("store 2")
rig.run("scene 1 0")
check("scene restores values, routes and order", abs(rig.get("eq3.gain") - 5.5) < 1e-3 and rig.routes()[0][2] == "filt.pos"
      and SLOTS[rig.e.order[0]] == "VERB" and rig.get("mst.gain") == -20)
run(0.2)
rig.run("bpm 120")
rig.run("scene 2 2")
run(0.5)
half = rig.get("eq3.gain")
run(0.8)
check("morph glides and lands", 1 < half < 4.5 and abs(rig.get("eq3.gain")) < 1e-3, f"midpoint {half:.2f}")

rig.run("scene 1 0")
rig.run("save club")
rig.run("init")
rig.run("load club")
check("bank round trip", abs(rig.get("eq3.gain") - 5.5) < 1e-3 and rig.scenes[0]["name"] == "AAA")

for i in range(16):
    rig.map(1 + i % 11, rig.e.params[30 + i].name, 0.1) if len(rig.routes()) < 16 else None
check("a full matrix is refused", "full" in error("map lfo1 comp.mix 0.1"))
rig.run("unmap all")

g = win.eq
p = g._node(5).toPoint()
QTest.mousePress(g, Qt.MouseButton.LeftButton, pos=p)
QTest.mouseMove(g, p + QPoint(40, -50))
QTest.mouseRelease(g, Qt.MouseButton.LeftButton, pos=p + QPoint(40, -50))
check("dragging an EQ node", rig.get("eq5.freq") > 1300 and rig.get("eq5.gain") > 3 and g.sel == 5,
      f"{rig.get('eq5.freq'):.0f} Hz {rig.get('eq5.gain'):+.1f} dB")

missing = []
for q in rig.e.params:
    try:
        hints.entry(q.name)
    except KeyError:
        missing.append(q.name)
check("every parameter has an explanation", not missing, " ".join(missing))
silent = set()
for page in (0, 1):
    win.pages.setCurrentIndex(page)
    app.processEvents()
    for w in win.findChildren(QWidget):
        own = type(w).__module__.startswith("djyx") and not isinstance(w, hints.Balloon)
        if own and w.isVisible() and w is not win and not win.describe(w.mapTo(win, w.rect().center())):
            silent.add(type(w).__name__)
check("every visible control explains itself", not silent, " ".join(silent))
b, at = win.balloon, win.eq.mapTo(win, win.eq._node(2).toPoint())
b.rest(at, 100)
b.rest(at, 102.9)
early = b.isVisible()
b.rest(at, 103.1)
late = b.isVisible()
b.rest(at + QPoint(30, 0), 103.2)
check("balloon waits 3 s and leaves on movement", not early and late and not b.isVisible())
inside = True
for x in range(5, win.width(), 120):
    for y in range(5, win.height(), 60):
        if found := win.describe(QPoint(x, y)):
            b.popup(QPoint(x, y), *found)
            inside &= win.rect().contains(b.geometry()) and not b.geometry().contains(QPoint(x, y))
b.hide()
check("balloon stays inside and off the pointer", inside)

rig.run("init")
rig.run("bpm 120")
rig.forget()
clock = [1000.0]
rig.now = lambda: clock[0]
CTRL = Qt.KeyboardModifier.ControlModifier
win.setFocus()


def later(name, *values, gap=0.1):
    clock[0] += 5
    for v in values:
        clock[0] += gap
        rig.set(name, v)


later("filt.pos", -0.1, -0.2, -0.3)
later("verb.mix", 0.6)
QTest.keyClick(win, K.Key_Z, CTRL)
one = rig.get("verb.mix"), rig.get("filt.pos")
QTest.keyClick(win, K.Key_Z, CTRL)
two = rig.get("filt.pos")
QTest.keyClick(win, K.Key_Z, CTRL | SHIFT)
QTest.keyClick(win, K.Key_Y, CTRL)
check("undo and redo; a drag is one step", abs(one[0] - .25) < 1e-3 and abs(one[1] + .3) < 1e-3 and abs(two) < 1e-6
      and abs(rig.get("filt.pos") + .3) < 1e-3 and abs(rig.get("verb.mix") - .6) < 1e-3)
depth = len(rig.done)
for key in (K.Key_Q, K.Key_A, K.Key_V):
    clock[0] += 5
    QTest.keyClick(win, key)
check("momentary keys stay out of the history", len(rig.done) == depth)
rig.undo()
later("eq2.gain", 3)
check("a new change drops the redo list", rig.undo(redo=True) == "nothing to redo")

before = rig.snapshot(True)
rig.run("store 5 MINE")
rig.run("scene 1 0")
jumped = rig.snapshot(True) != before
rig.undo()
restored = rig.snapshot(True) == before
rig.run("store 5 OVER")
rig.undo()
check("scene recall and overwrite are undone", jumped and restored and rig.scenes[4]["name"] == "MINE")
rig.run("scene 1 4")
goal = {k: v for k, v in rig.scenes[0]["values"].items() if k == "eq3.gain"}
run(0.5)
rig.undo()
run(3)
back = rig.snapshot(True) == before
rig.undo(redo=True)
check("undo stops a morph, redo lands on its target", back and abs(rig.get("eq3.gain") - goal["eq3.gain"]) < 1e-3)
rig.undo()
for k in range(260):
    later("eq2.gain", k % 20)
count = 0
while not rig.undo().startswith("nothing"):
    count += 1
check("history is bounded", count == 200, str(count))

rig.run("init")
for q in rig.eq_names("dq"):
    rig.set(q, rig.param(q).default)
rig.set_device("headphones", "Corsair")
rig.run("dq3.gain 4")
rig.run("store 6 DEV")
rig.run("eq3.gain -2")
rig.set_device("speaker", "JBL")
fresh = rig.get("dq3.gain") == 0 and rig.get("eq3.gain") == -2
rig.run("dq3.gain -6")
rig.run("scene 6 0")
rig.run("init")
untouched = rig.get("dq3.gain") == -6
rig.set_device("headphones", "Corsair")
recalled = abs(rig.get("dq3.gain") - 4) < 1e-3
while not rig.undo().startswith("nothing"):
    pass
check("each output keeps its own EQ", fresh and untouched and recalled and abs(rig.get("dq3.gain") - 4) < 1e-3)
rig.keep_device()
again = Rig()
again.load_devices()
again.set_device("speaker", "JBL")
check("device EQs survive a restart", abs(again.get("dq3.gain") + 6) < 1e-3)

rig.run("init")
rig.forget()
win.setFocus()
rig.run("eq4.gain 5")
rig.swap_slot()
rig.run("eq4.gain -5")
QTest.keyClick(win, K.Key_C)
a = rig.get("eq4.gain"), rig.slots["eq"][0]
QTest.keyClick(win, K.Key_C)
b_ = rig.get("eq4.gain"), rig.slots["eq"][0]
rig.undo()
check("A/B keeps both versions, undo included", a == (5, 0) and b_ == (-5, 1) and rig.slots["eq"][0] == 0 and rig.get("eq4.gain") == 5)
QTest.keyClick(win, K.Key_M)
check("M edits the device EQ", rig.layer == "dq" and win.band["gain"].name == "dq5.gain" and not win.preamp.isHidden())
QTest.keyPress(win, K.Key_B)
heard = rig.get("dq.listen")
QTest.keyRelease(win, K.Key_B)
p = win.eq._node(2).toPoint()
QTest.mousePress(win.eq, Qt.MouseButton.MiddleButton, pos=p)
solo = rig.get("dq.listen")
win.tick()
win.grab()
QTest.mouseRelease(win.eq, Qt.MouseButton.MiddleButton, pos=p)
check("B and the middle button listen to a band", heard == 5 and solo == 2 and rig.get("dq.listen") == 0)
QTest.keyClick(win, K.Key_M)
rig.run("eq2.gain 3")
rig.run("todevice")
check("mix EQ moves to the device", rig.get("dq2.gain") == 3 and rig.get("eq2.gain") == 0)

urls = {"https://i.scdn.co/image/a": True, "https://open.spotify.com/image/a": True, "http://i.scdn.co/a": False,
        "https://evilscdn.co/a": False, "https://example.com/a": False, "file:///etc/passwd": False, "": False}
check("covers come only from Spotify", all(bool(cover_url(u)) == want for u, want in urls.items()))


class Reply:
    def __init__(self, color):
        image, self.data = QImage(64, 64, QImage.Format.Format_RGB32), QByteArray()
        image.fill(QColor(color))
        buffer = QBuffer(self.data)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")

    def error(self):
        return QNetworkReply.NetworkError.NoError

    def readAll(self):
        return self.data

    def deleteLater(self):
        pass


c = win.cover
c.wanted = "new"
c._done("new", Reply("#00ff00"))
c._done("old", Reply("#ff0000"))
shown = c.grab().toImage().pixelColor(19, 19).name()
win._track("Playing", "A", "<b>T</b>", "")
check("a late cover does not replace a newer one", shown == "#00ff00" and c.image is None and win.title.text() == "A — <b>T</b>", shown)

rig.run("hints off")
rig.save(CONFIG / "session.json")
other = Rig()
other.load(CONFIG / "session.json")
kept = other.hints
rig.run("hints")
other.hints = False
rig.run("save club")
other.load(CONFIG / "banks" / "club.json")
check("hints setting is remembered, banks ignore it", kept is False and rig.hints and other.hints is False
      and bool(error("hints maybe")))

check("camelot wheel", [camelot(9, True), camelot(0, False), camelot(7, False), camelot(4, True), camelot(5, False)] == ["8A", "8B", "9B", "9A", "7B"])


class FakeEngine:
    def __init__(self, freqs):
        t = np.arange(Song.KEY_FFT) / 48000
        x = sum(np.sin(2 * np.pi * f * t) for f in freqs) * 0.1
        self.x = np.stack([x, x], 1).astype(np.float32)

    def meter(self, k):
        return {"running": 1, "lufs_s": -12, "lufs_m": -11, "tp": -1.5}.get(k, -100)

    def history(self, _, n):
        return self.x[-n:]


found = []
for chord in ((220, 261.63, 329.63, 110), (196, 246.94, 293.66, 98)):  # A minor, G major
    song, fe = Song(), FakeEngine(chord)
    for i in range(20 * 16):
        song.follow(fe, now=i * 0.025)
    found.append(camelot(song.key[1], song.key[2]) if song.key else None)
song.short = list(np.r_[np.full(100, -20.0), np.full(100, -10.0), np.full(50, -60.0)])
check("key, loudness range and peaks of the song", found == ["8A", "9B"] and abs(song.lra() - 10) < 0.01 and song.tp == -1.5, (found, song.lra()))

before = rig.get("iso.klow"), rig.get("eq3.gain"), win.pages.currentIndex()
QTest.keyClick(win, K.Key_I)
viewing = win.viewing()
QTest.keyPress(win, K.Key_Q)
held = rig.get("iso.klow")
QTest.keyRelease(win, K.Key_Q)
QTest.keyClick(win, K.Key_Tab)
g = win.monitor.eq
g.resize(800, 400)
p = g._node(3).toPoint()
QTest.mousePress(g, Qt.MouseButton.LeftButton, pos=p)
QTest.mouseMove(g, p + QPoint(40, -50))
QTest.mouseRelease(g, Qt.MouseButton.LeftButton, pos=p + QPoint(40, -50))
after = held, rig.get("eq3.gain"), win.pages.currentIndex()
m = win.monitor
song_box = [win.describe(w.mapTo(win, w.rect().center())) for w in (m.now, m.cover)]
QTest.keyClick(win, K.Key_Escape)
check("no balloon over the song", song_box == [None, None], song_box)
check("the viewing mode only looks", viewing and after == before and not win.viewing(), (before, after))

win._track("Playing", "Artist", "Song", "", "Album", "225000000")
check("viewing mode gets album and length", win.monitor.album == "Album" and win.monitor.length == 225 and win.monitor.title == "Song")

QTest.keyPress(win, K.Key_S)
win.close()
check("closing releases punches and saves", rig.get("deck.rev") == 0 and (CONFIG / "session.json").exists())
print(f"\n{failed} failed")
sys.exit(1 if failed else 0)
