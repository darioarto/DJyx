from PySide6.QtGui import QColor, QFont, QFontDatabase

BG, PANEL, WELL, RAISED = (QColor(c) for c in ("#090b0c", "#101315", "#0b0e0f", "#1a1f22"))
LINE, GRID = QColor("#272d31"), QColor("#1a1f22")
TEXT, DIM, FAINT = QColor("#cfd2ca"), QColor("#7b847f"), QColor("#454d4b")
HOT, TRACE, MOD, KILL = QColor("#ff6a2b"), QColor("#86adbf"), QColor("#dcb64c"), QColor("#e5383b")
_family = None


def font(px=11, bold=False):
    global _family
    if _family is None:
        have = set(QFontDatabase.families())
        _family = next((f for f in ("Adwaita Mono", "Iosevka", "JetBrains Mono", "DejaVu Sans Mono") if f in have), "monospace")
    f = QFont(_family)
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def alpha(c, a):
    c = QColor(c)
    c.setAlpha(a)
    return c


STYLE = """
QWidget { background: #090b0c; color: #cfd2ca; }
QMenu { background: #101315; border: 1px solid #272d31; padding: 4px; }
QMenu::item { padding: 4px 22px 4px 12px; }
QMenu::item:selected { background: #ff6a2b; color: #090b0c; }
QMenu::item:disabled { color: #454d4b; }
QMenu::separator { height: 1px; background: #272d31; margin: 4px 0; }
QLineEdit { background: #0b0e0f; border: 1px solid #272d31; padding: 5px 8px; selection-background-color: #ff6a2b; }
QLineEdit:focus { border-color: #ff6a2b; }
"""
