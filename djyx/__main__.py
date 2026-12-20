import argparse
import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import theme
from .rig import CONFIG, Rig
from .window import Window


def main():
    ap = argparse.ArgumentParser(prog="djyx", description="DJ panel for Spotify on PipeWire")
    ap.add_argument("--quantum", type=int, default=512, help="block size in samples at 48 kHz (64–2048)")
    ap.add_argument("--fps", type=int, default=120, help="most frames per second in the viewing mode (30–240)")
    ap.add_argument("--fresh", action="store_true", help="ignore the saved session")
    args, rest = ap.parse_known_args()
    app = QApplication(sys.argv[:1] + rest)
    app.setApplicationName("DJyx")
    app.setDesktopFileName("djyx")
    app.setWindowIcon(QIcon(str(theme.ASSETS / "djyx.svg")))
    app.setStyleSheet(theme.STYLE)
    rig = Rig()
    problem = None
    try:
        rig.load_devices()
    except (ValueError, AttributeError, OSError) as e:
        problem = f"damaged device file ignored: {e}"
    session = CONFIG / "session.json"
    if session.exists() and not args.fresh:
        try:
            rig.load(session)
            rig.forget()
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            problem = f"damaged session ignored: {e}"
    if not rig.e.start(min(max(args.quantum, 64), 2048)):
        sys.exit("djyx: could not connect to PipeWire")
    win = Window(rig, fps=min(max(args.fps, 30), 240))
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
