import argparse
import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from . import theme
from .rig import CONFIG, Rig
from .window import Window


def main():
    ap = argparse.ArgumentParser(prog="djyx", description="Panel de DJ para Spotify sobre PipeWire")
    ap.add_argument("--quantum", type=int, default=512, help="tamaño de bloque en muestras a 48 kHz (64–2048)")
    ap.add_argument("--fresh", action="store_true", help="ignora la sesión guardada")
    args, rest = ap.parse_known_args()
    app = QApplication(sys.argv[:1] + rest)
    app.setApplicationName("DJyx")
    app.setDesktopFileName("djyx")
    app.setStyleSheet(theme.STYLE)
    rig = Rig()
    session = CONFIG / "session.json"
    problem = None
    if session.exists() and not args.fresh:
        try:
            rig.load(session)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            problem = f"sesión dañada, se ignora: {e}"
    if not rig.e.start(min(max(args.quantum, 64), 2048)):
        sys.exit("djyx: no se pudo conectar con PipeWire")
    win = Window(rig)
    win.resize(1840, 1000)
    win.show()
    if problem:
        win.say(problem, True)
    signal.signal(signal.SIGINT, lambda *_: win.close())
    signal.signal(signal.SIGTERM, lambda *_: win.close())
    keep = QTimer(interval=200)  # lets Python handle signals while Qt is idle
    keep.timeout.connect(lambda: None)
    keep.start()
    code = app.exec()
    rig.e.close()
    sys.exit(code)


if __name__ == "__main__":
    main()
