"""Interface, command language and session tests. Runs offscreen, without PipeWire."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="djyx-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from djyx import hints  # noqa: E402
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

QTest.keyPress(win, K.Key_S)
win.close()
check("closing releases punches and saves", rig.get("deck.rev") == 0 and (CONFIG / "session.json").exists())
print(f"\n{failed} failed")
sys.exit(1 if failed else 0)
