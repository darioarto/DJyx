"""Application state: parameters, scenes, morphing, beat clock and the command language."""
import json
import os
import shlex
import time
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .core import BOOL, INT, RATE, SLOTS, Engine
from .tempo import Tempo

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "djyx"
PUNCH = ("deck.roll", "deck.rev", "deck.brake", "eq.listen", "dq.listen")
# Scenes never touch gain staging, so recalling one cannot change the listening level.
LOCAL = PUNCH + ("in.gain", "in.inv", "in.swap", "mst.gain", "mst.lim", "mst.ceil", "mst.rel", "mst.dry")
ROUTES, SCENES = 16, 8
LAYERS = {"eq": "MIX", "dq": "DEVICE"}
UNDO_LIMIT = 200
MOMENTARY = PUNCH + ("mst.dry",)  # performance gestures: undoing one would retrigger it


def is_device(name):
    """The device EQ belongs to the headphones or speaker, never to a scene or bank."""
    return name.startswith("dq")


class Rig(QObject):
    changed = Signal(str)
    chain = Signal()
    scenes_changed = Signal()
    message = Signal(str, bool)
    action = Signal(str, str)
    eq_changed = Signal()

    def __init__(self):
        super().__init__()
        self.e = Engine()
        self.tempo = Tempo()
        self.auto = True
        self.anchor, self.base = 0.0, 0.0
        self.taps = []
        self.scenes = [None] * SCENES
        self.scene = -1
        self.morph = None
        self.morph_beats = 0
        self.history = []
        self.hints = True
        self.now = time.monotonic
        self.done, self.undone = [], []
        self.depth, self.last = 0, None
        self.layer = "eq"
        self.slots = {k: (0, None) for k in LAYERS}  # active slot (0 A, 1 B) and the values of the other one
        self.device, self.device_label = None, ""
        self.devices = {}

    # Parameters
    def set(self, name, value, record=True):
        old = self.e.values[name]
        self.e.set(name, value)
        if record and name not in MOMENTARY:
            self._record(name, old, self.e.values[name])
        self.changed.emit(name)

    def get(self, name):
        return self.e.values[name]

    def param(self, name):
        return self.e.by_name[name]

    def set_norm(self, name, n):
        self.set(name, self.param(name).denorm(n))

    def nudge(self, name, steps):
        p = self.param(name)
        self.set(name, min(max(self.get(name) + steps, p.lo), p.hi))

    def set_order(self, order, record=True):
        old = self.e.order
        self.e.set_order(order)
        if record:
            self._record("@order", old, self.e.order)
        self.chain.emit()

    # Undo: each entry maps what changed to its old and new value
    def _record(self, key, old, new):
        now = self.now()
        if not self.depth:
            # One drag or wheel spin is one step; an EQ drag moves two values at practically the same time.
            gap = now - self.last if self.last is not None else 1e9
            if not (self.done and (gap < 0.02 or gap < 0.8 and key in self.done[-1])):
                if old == new:
                    return
                self.done.append({})
            self.last = now
        self.done[-1].setdefault(key, [old, new])[1] = new
        self.undone.clear()
        del self.done[:-UNDO_LIMIT]

    @contextmanager
    def step(self):
        """Everything changed inside is undone as a single step."""
        if not self.depth:
            self.done.append({})
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1
            if not self.depth:
                self.last = None
                if not any(a != b for a, b in self.done[-1].values()):
                    self.done.pop()

    def forget(self):
        self.done.clear()
        self.undone.clear()

    def undo(self, redo=False):
        source, target = (self.undone, self.done) if redo else (self.done, self.undone)
        word, side = ("redo", 1) if redo else ("undo", 0)
        while source:
            entry = source.pop()
            if any(a != b for a, b in entry.values()):
                break
        else:
            return f"nothing to {word}"
        self.morph = None
        self.last = None
        for key, pair in entry.items():
            if key == "@order":
                self.set_order(pair[side], record=False)
            elif key.startswith("@slot"):
                self.slots[key[5:]] = pair[side]
                self.eq_changed.emit()
            elif key == "@scenes":
                self.scenes = list(pair[side])
                self.scene = -1
                self.scenes_changed.emit()
            else:
                self.set(key, pair[side], record=False)
        target.append(entry)
        if len(entry) > 1:
            return f"{word}: {len(entry)} changes"
        (key, pair), = entry.items()
        if key[0] == "@":
            return f"{word}: {'module order' if key == '@order' else 'scenes'}"
        p = self.param(key)
        return f"{word}: {key} {p.text(pair[1 - side])} → {p.text(pair[side])}"

    # Modulation matrix
    def routes(self, dst=None):
        out = []
        for i in range(1, ROUTES + 1):
            s, d = int(self.get(f"mx{i}.src")), int(self.get(f"mx{i}.dst"))
            if s and d and (dst is None or self.e.params[d - 1].name == dst):
                out.append((i, s, self.e.params[d - 1].name, self.get(f"mx{i}.amt")))
        return out

    def map(self, src, dst, amt):
        if dst.startswith("mx"):
            raise ValueError("the matrix cannot modulate itself")
        used = self.routes()
        i = next((r[0] for r in used if r[1] == src and r[2] == dst), None)
        if i is None:
            busy = {r[0] for r in used}
            i = next((k for k in range(1, ROUTES + 1) if k not in busy), None)
        if i is None:
            raise ValueError("matrix full: all 16 routes in use")
        with self.step():
            self.set(f"mx{i}.amt", amt)
            self.set(f"mx{i}.src", src)
            self.set(f"mx{i}.dst", self.param(dst).index + 1)
        return i

    def unmap(self, dst):
        hits = self.routes(None if dst == "all" else dst)
        with self.step():
            for r in hits:
                self.clear_route(r[0])
        return len(hits)

    def clear_route(self, i):
        with self.step():
            for k in ("src", "dst", "amt"):
                self.set(f"mx{i}.{k}", 0)

    # Snapshots
    def snapshot(self, everything=False):
        v = {k: round(x, 6) for k, x in self.e.values.items() if (everything or k not in LOCAL) and not is_device(k)}
        for i in range(1, ROUTES + 1):
            d = int(self.get(f"mx{i}.dst"))
            v[f"mx{i}.dst"] = self.e.params[d - 1].name if d else ""  # by name: survives new parameters
        return {"values": v, "order": [SLOTS[i] for i in self.e.order]}

    def _resolve(self, snap):
        out = {}
        for k, v in snap.get("values", {}).items():
            if k not in self.e.by_name or k in PUNCH or is_device(k):
                continue
            if k.endswith(".dst"):
                v = self.e.by_name[v].index + 1 if v in self.e.by_name else 0
            out[k] = float(v)
        order = [SLOTS.index(s) for s in snap.get("order", []) if s in SLOTS]
        return out, order if sorted(order) == list(range(len(SLOTS))) else self.e.order

    def apply(self, snap, beats=0):
        with self.step():
            self._apply(snap, beats)

    def _apply(self, snap, beats):
        values, order = self._resolve(snap)
        self.morph = None
        if list(order) != self.e.order:
            self.set_order(order)
        if beats <= 0:
            for k, v in values.items():
                self.set(k, v)
            return
        glide, late = [], []
        for k, v in values.items():
            p = self.param(k)
            if p.curve == BOOL and not v and self.get(k):
                late.append((k, v))  # switch off only once the morph is done
                self._record(k, self.get(k), v)
            elif p.curve >= INT:
                self.set(k, v)
            elif abs(p.norm(v) - p.norm(self.get(k))) > 1e-4:
                glide.append((k, p.norm(self.get(k)), p.norm(v)))
                self._record(k, self.get(k), p.denorm(p.norm(v)))
        self.morph = (self.e.beat, beats, glide, late)

    def store(self, i, name=None):
        old = self.scenes[i]
        snap = self.snapshot()
        snap["name"] = name or (old or {}).get("name") or f"SCENE {i + 1}"
        old = list(self.scenes)
        self.scenes[i] = snap
        with self.step():
            self._record("@scenes", old, list(self.scenes))
        self.scene = i
        self.scenes_changed.emit()

    def recall(self, i, beats=None):
        if not self.scenes[i]:
            self.message.emit(f"scene {i + 1} is empty", True)
            return
        self.apply(self.scenes[i], self.morph_beats if beats is None else beats)
        self.scene = i
        self.scenes_changed.emit()

    def init(self):
        self.morph = None
        with self.step():
            self.set_order(list(range(len(SLOTS))))
            for p in self.e.params:
                if p.name not in LOCAL and not is_device(p.name):
                    self.set(p.name, p.default)

    def panic(self):
        self.morph = None
        with self.step():
            for k in PUNCH + ("iso.klow", "iso.kmid", "iso.khigh", "echo.freeze", "verb.freeze", "mst.dry", "filt.pos"):
                self.set(k, 0)
        self.e.reset(True)

    # Equaliser layers
    def eq_names(self, layer):
        return [n for n in self.e.by_name if n.startswith(layer) and n not in PUNCH]

    def eq_values(self, layer):
        return {n: self.get(n) for n in self.eq_names(layer)}

    def set_layer(self, layer):
        self.set(f"{self.layer}.listen", 0)
        self.layer = layer
        self.eq_changed.emit()

    def flat(self):
        with self.step():
            for n in self.eq_names(self.layer):
                self.set(n, self.param(n).default)

    def swap_slot(self):
        """Switches the current layer between A and B. B starts as a copy of A."""
        k = self.layer
        active, other = self.slots[k]
        now = self.eq_values(k)
        with self.step():
            for n, v in (other or now).items():
                self.set(n, v)
            old, self.slots[k] = self.slots[k], (1 - active, now)
            self._record("@slot" + k, old, self.slots[k])
        self.eq_changed.emit()
        return "AB"[1 - active]

    def to_device(self):
        """Moves the mix EQ into the device EQ, so it stays with these headphones or speaker."""
        with self.step():
            self.set("dq.gain", 0)
            for n, v in self.eq_values("eq").items():
                self.set("dq" + n[2:], v)
                self.set(n, self.param(n).default)

    def set_device(self, name, label):
        """Loads the correction of an output. Returns whether it already had one."""
        if not name or name == self.device:
            return False
        self.keep_device()
        self.device, self.device_label = name, label
        known = self.devices.get(name)
        values = (known or {}).get("values", {})
        for n in self.eq_names("dq"):
            v = values.get(n, self.param(n).default)
            self.set(n, v if isinstance(v, (int, float)) else self.param(n).default, record=False)
        self.slots["dq"] = (0, None)
        # Undoing across devices would put one device's correction on another.
        for stack in (self.done, self.undone):
            for entry in stack:
                for k in [k for k in entry if is_device(k) or k == "@slotdq"]:
                    del entry[k]
            stack[:] = [e for e in stack if e]
        self.last = None
        self.eq_changed.emit()
        return known is not None

    def keep_device(self):
        """Saves the correction of the current device if it has changed."""
        if not self.device:
            return
        entry = {"label": self.device_label, "values": {k: round(v, 6) for k, v in self.eq_values("dq").items()}}
        if self.devices.get(self.device) != entry:
            self.devices[self.device] = entry
            self._write(CONFIG / "devices.json", self.devices)

    def load_devices(self):
        path = CONFIG / "devices.json"
        if path.exists():
            d = json.loads(path.read_text())
            self.devices = {k: v for k, v in d.items() if isinstance(v, dict) and isinstance(v.get("values"), dict)}

    # Beat clock
    def _beat_at(self, frame):
        return self.base + (frame - self.anchor) * self.e.bpm / 60 / RATE

    def _clock(self, bpm, anchor, base):
        while base < 64:
            base += 64  # keeps every position positive without moving the bar
        self.anchor, self.base = anchor, base
        self.e.set_clock(bpm, anchor, base)

    def track_tempo(self):
        got = self.tempo.estimate() if self.auto else None
        if not got or got[2] < 0.3:
            return
        bpm, frame, _ = got
        self.history = (self.history + [bpm])[-3:]
        if len(self.history) == 3 and max(self.history) - min(self.history) > 2:
            return
        at = self._beat_at(frame)
        if abs(bpm - self.e.bpm) < 1.5:
            err = round(at) - at
            self._clock(self.e.bpm + 0.3 * (bpm - self.e.bpm), frame, at + err * (0.5 if abs(err) < 0.25 else 1))
        elif len(self.history) >= 2 and abs(self.history[-2] - bpm) < 1:
            self._clock(bpm, frame, round(at))

    def set_bpm(self, bpm):
        self.auto = False
        self._clock(min(max(bpm, 30), 300), self.e.frame, self._beat_at(self.e.frame))

    def tap(self, now):
        self.taps = [t for t in self.taps if now - t < 12 and self.taps[-1] > now - 2.5][-15:] + [now]
        if len(self.taps) >= 4:
            self.auto = False
            bpm = 60 * (len(self.taps) - 1) / (self.taps[-1] - self.taps[0])
            self._clock(min(max(bpm, 30), 300), self.e.frame, round(self._beat_at(self.e.frame)))

    def downbeat(self):
        b = self._beat_at(self.e.frame)
        self._clock(self.e.bpm, self.e.frame, b - round(b) % 16 + (0 if self.auto else round(b) - b))

    def shift(self, beats):
        self._clock(self.e.bpm, self.e.frame, self._beat_at(self.e.frame) + beats)

    def new_track(self):
        self.tempo = Tempo()
        self.history = []
        self.e.reset()

    def tick(self):
        self.e.poll()
        self.tempo.feed(self.e)
        if self.morph:
            start, beats, glide, late = self.morph
            t = min(max((self.e.beat - start) / beats, 0), 1)
            if self.e.beat < start - 1:
                t = 1
            if t >= 1:
                self.morph = None
                for k, v in late:
                    self.set(k, v, record=False)
            s = t * t * (3 - 2 * t)
            for k, a, b in glide:
                self.set(k, self.param(k).denorm(a + (b - a) * s), record=False)

    # Files
    def bank(self):
        return {"version": 1, "rig": self.snapshot(True), "scenes": self.scenes, "morph": self.morph_beats, "hints": self.hints}

    def save(self, path):
        self._write(path, self.bank())

    @staticmethod
    def _write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
        tmp.replace(path)

    def load(self, path):
        d = json.loads(path.read_text())
        with self.step():
            self.apply(d["rig"])
            old = self.scenes
            self.scenes = (list(d.get("scenes", [])) + [None] * SCENES)[:SCENES]
            self._record("@scenes", list(old), list(self.scenes))
        if path == CONFIG / "session.json":
            self.hints = bool(d.get("hints", True))  # a preference: loading a bank leaves it alone
        self.morph_beats = d.get("morph", 0)
        self.scene = -1
        self.scenes_changed.emit()

    @staticmethod
    def _file(name):
        if not name.replace("-", "").replace("_", "").isalnum():
            raise ValueError("name: letters, digits, - and _ only")
        return CONFIG / "banks" / f"{name}.json"

    # Command line
    COMMANDS = ("map", "unmap", "chain", "scene", "store", "morph", "bpm", "one", "nudge", "auto", "save", "load",
                "banks", "route", "out", "init", "panic", "lufs", "undo", "redo", "hints", "mix", "device", "ab", "flat", "todevice", "help")

    def complete(self, text):
        head, _, last = text.rpartition(" ")
        cmd = text.split(" ")[0]
        if not head:
            pool = list(self.COMMANDS) + list(self.e.by_name)
        elif cmd == "map" and text.count(" ") == 1:
            pool = [s.lower() for s in self.param("mx1.src").labels[1:]]
        elif cmd in ("map", "unmap"):
            pool = [n for n in self.e.by_name if not n.startswith("mx")]
        elif cmd == "chain":
            pool = [s.lower() for s in SLOTS]
        elif cmd == "hints":
            pool = ["on", "off"]
        else:
            pool = [x.lower() for x in (self.e.by_name[cmd].labels if cmd in self.e.by_name else [])]
        hits = [p for p in pool if p.startswith(last)]
        if not hits:
            return text, []
        return (head + " " if head else "") + os.path.commonprefix(hits), hits

    def run(self, line):
        """Executes one command and returns the reply. Raises ValueError on bad input."""
        a = shlex.split(line)
        if not a:
            return ""
        cmd, args = a[0].lower(), a[1:]
        if cmd in self.e.by_name:
            p = self.param(cmd)
            if args and args != ["?"]:
                op = args.pop(0) if args[0] in ("+=", "-=", "*=", "=") else "="
                if not args:
                    raise ValueError("missing value")
                v, now = p.parse(args[0]), self.get(cmd)
                v = {"=": v, "+=": now + v, "-=": now - v, "*=": now * v}[op]
                if not p.lo - 1e-6 <= v <= p.hi + 1e-6:
                    raise ValueError(f"{cmd}: range {p.text(p.lo)} … {p.text(p.hi)}")
                self.set(cmd, v)
            return f"{cmd} = {p.text(self.get(cmd))}   [{p.text(p.lo)} … {p.text(p.hi)}]"
        try:
            if cmd == "map":
                src = [s.lower() for s in self.param("mx1.src").labels].index(args[0].lower())
                if args[1] not in self.e.by_name:
                    raise ValueError(f"unknown destination: {args[1]}")
                amt = float(args[2]) if len(args) > 2 else 0.25
                return f"route {self.map(src, args[1], amt)}: {args[0]} → {args[1]} × {amt:+.2f}"
            if cmd == "unmap":
                n = self.unmap(args[0])
                return f"{n} route{'' if n == 1 else 's'} removed"
            if cmd == "chain":
                head = [SLOTS.index(s.upper()) for s in args]
                if len(set(head)) != len(head):
                    raise ValueError("module listed twice")
                self.set_order(head + [i for i in self.e.order if i not in head])
                return " → ".join(SLOTS[i] for i in self.e.order)
            if cmd in ("scene", "store"):
                i = int(args[0]) - 1
                if not 0 <= i < SCENES:
                    raise ValueError("scene must be 1–8")
                if cmd == "store":
                    self.store(i, " ".join(args[1:]).upper()[:14] or None)
                    return f"stored in {i + 1}"
                self.recall(i, float(args[1]) if len(args) > 1 else None)
                return f"scene {i + 1}" if self.scenes[i] else f"scene {i + 1} is empty"
            if cmd == "morph":
                self.morph_beats = max(0, min(64, float(args[0])))
                self.scenes_changed.emit()
                return f"morph {self.morph_beats:g} beats"
            if cmd == "bpm":
                if args:
                    self.set_bpm(float(args[0]))
                return f"{self.e.bpm:.2f} BPM"
            if cmd == "nudge":
                self.shift(float(args[0]) / 1000 * self.e.bpm / 60)
                return f"phase {float(args[0]):+g} ms"
            if cmd == "save":
                self.save(self._file(args[0]))
                return f"bank {args[0]} saved"
            if cmd == "load":
                self.load(self._file(args[0]))
                return f"bank {args[0]} loaded"
        except IndexError:
            raise ValueError(f"{cmd}: missing arguments") from None
        except FileNotFoundError:
            raise ValueError(f"no bank named {args[0]}") from None
        if cmd == "banks":
            return "  ".join(sorted(p.stem for p in (CONFIG / "banks").glob("*.json"))) or "no banks"
        if cmd == "one":
            self.downbeat()
            return "bar set to 1"
        if cmd == "auto":
            self.auto = not self.auto
            return f"tempo tracking {'on' if self.auto else 'locked'}"
        if cmd in ("undo", "redo"):
            return self.undo(cmd == "redo")
        if cmd in ("mix", "device"):
            self.set_layer("eq" if cmd == "mix" else "dq")
            return f"editing the {cmd} EQ" + (f": {self.device_label}" if cmd == "device" and self.device else "")
        if cmd == "ab":
            return f"{LAYERS[self.layer].lower()} EQ: {self.swap_slot()}"
        if cmd == "flat":
            self.flat()
            return f"{LAYERS[self.layer].lower()} EQ is flat"
        if cmd == "todevice":
            self.to_device()
            return f"mix EQ moved to {self.device_label or 'the device EQ'}"
        if cmd == "hints":
            want = args[0].lower() if args else "off" if self.hints else "on"
            if want not in ("on", "off"):
                raise ValueError("hints: on or off")
            self.hints = want == "on"
            return f"hints {want}"
        if cmd == "init":
            self.init()
            return "rig reset to defaults"
        if cmd == "panic":
            self.panic()
            return "panic"
        if cmd == "lufs":
            self.e.reset()
            return "loudness meter reset"
        if cmd in ("route", "out", "help"):
            self.action.emit(cmd, " ".join(args))
            return ""
        raise ValueError(f"unknown command: {cmd}")
