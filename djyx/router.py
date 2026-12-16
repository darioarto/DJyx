"""Moves Spotify's stream in and out of the DJyx sink, and follows the player over MPRIS."""
import json

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


class Router(QObject):
    state = Signal(str)  # off, waiting, on
    sinks = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.wanted = False
        self.moved = set()
        self.output = None
        self.last = None
        self.outs = []
        self.proc = None
        self.timer = QTimer(self, interval=1500)
        self.timer.timeout.connect(self.scan)
        self.timer.start()
        self.scan()

    def set_wanted(self, on):
        self.wanted = on
        if not on:
            self.release()
        self.scan()

    def release(self, wait=False):
        for node in self.moved:
            args = ["-d", str(node), "target.object"]
            QProcess.execute("pw-metadata", args) if wait else QProcess.startDetached("pw-metadata", args)
        self.moved.clear()

    def shutdown(self):
        self.timer.stop()
        self.wanted = False  # a scan still in flight must not capture the stream again
        if self.proc:
            self.proc.finished.disconnect()
            self.proc.kill()
            self.proc.waitForFinished(500)
        self.release(wait=True)

    def set_output(self, name):
        self.output = name
        self.last = None
        self.scan()

    def scan(self):
        if self.proc:
            return
        self.proc = QProcess(self)
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(self._failed)
        self.proc.start("pw-dump", ["Node"])

    def _failed(self, err):
        if err == QProcess.ProcessError.FailedToStart:
            self.proc = None
            self.state.emit("off")

    def _done(self, *_):
        raw, self.proc = bytes(self.proc.readAllStandardOutput()), None
        try:
            nodes = [(o["id"], (o.get("info") or {}).get("props") or {}) for o in json.loads(raw)]
        except (ValueError, KeyError, TypeError):
            return
        named = {p.get("node.name"): (i, p) for i, p in nodes}
        outs = [(p["node.name"], p.get("node.description") or p["node.name"]) for _, p in nodes
                if p.get("media.class") == "Audio/Sink" and p.get("node.name") not in ("djyx", None)]
        if outs != self.outs:
            self.outs = outs
            self.sinks.emit(outs)
        streams = {i for i, p in nodes if p.get("media.class") == "Stream/Output/Audio"
                   and "spotify" in f"{p.get('node.name', '')} {p.get('application.name', '')}".lower()}
        self.moved &= streams
        sink, out = named.get("djyx"), named.get("djyx.out")
        if out and self.last != (out[0], self.output):
            if self.output and self.output in named:
                self._target(out[0], named[self.output][1])
            elif self.last:
                QProcess.startDetached("pw-metadata", ["-d", str(out[0]), "target.object"])
            self.last = (out[0], self.output)
        if self.wanted and sink:
            for i in streams - self.moved:
                self._target(i, sink[1])
                self.moved.add(i)
        self.state.emit("off" if not self.wanted else "on" if self.moved else "waiting")

    @staticmethod
    def _target(node, props):
        QProcess.startDetached("pw-metadata", [str(node), "target.object", str(props["object.serial"]), "Spa:Id"])


class Player(QObject):
    track = Signal(str, str, str)  # status, artist, title

    def __init__(self, parent=None):
        super().__init__(parent)
        self.p = QProcess(self)
        self.p.readyReadStandardOutput.connect(self._read)
        self.p.start("playerctl", ["-p", "spotify", "-F", "metadata", "--format", "{{status}}\t{{artist}}\t{{title}}"])

    def _read(self):
        for line in bytes(self.p.readAllStandardOutput()).decode(errors="replace").splitlines():
            f = (line.split("\t") + ["", "", ""])[:3]
            self.track.emit(*f)

    def send(self, cmd):
        QProcess.startDetached("playerctl", ["-p", "spotify", cmd])

    def stop(self):
        self.p.kill()
        self.p.waitForFinished(500)
