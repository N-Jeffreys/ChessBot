import sys
import time
import threading
import AL5DController
from AL5DController import move

from PyQt6.QtCore import Qt, QTimer, QRectF, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QFrame,
)

TOTAL = 600.0  # seconds per side

QSS = """
QWidget { background:#141518; color:#e8e8ea; font-size:12px; }
QFrame#card { background:#1d1e23; border:1px solid #2a2c32; border-radius:8px; }
QLabel { background:transparent; }
QLabel#h { color:#7d808a; font-size:10px; font-weight:bold; }
QPushButton { background:#2a2c32; border:2px solid #3a3c44; border-radius:42px; font-weight:bold; }
QPushButton:hover { border-color:#e5383b; }
QPushButton:pressed { background:#1d1e23; }
QPushButton:checked { background:#e5383b; border-color:#ff6b6b; }
QListWidget { background:transparent; border:none; outline:none; }
QListWidget::item { padding:5px; border-radius:4px; }
QListWidget::item:hover { background:#2a2c32; }
QListWidget::item:selected { background:#4a1a1d; color:#e8e8ea; }
"""


class Dial(QWidget):
    """Circular countdown; click to emit clicked(who)."""
    clicked = pyqtSignal(str)

    def __init__(self, who):
        super().__init__()
        self.who, self.rem, self.hot, self.status = who, TOTAL, False, "STANDBY"
        self.setMinimumSize(170, 170)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_state(self, rem, hot, status):
        self.rem, self.hot, self.status = rem, hot, status
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.who)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = min(self.width(), self.height()) - 20
        r = QRectF((self.width() - s) / 2, (self.height() - s) / 2, s, s)

        pen = QPen(QColor("#2a2c32"), 12)  # track
        p.setPen(pen)
        p.drawEllipse(r)

        frac = max(0.0, min(1.0, self.rem / TOTAL))  # remaining arc
        pen = QPen(QColor("#e5383b" if self.hot else "#6b6e78"), 12)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, 90 * 16, int(-360 * 16 * frac))

        m, sec = divmod(int(self.rem + 0.999), 60)
        p.setPen(QColor("#e8e8ea"))
        f = p.font();
        f.setPixelSize(int(s * 0.22));
        f.setBold(True);
        p.setFont(f)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "%02d:%02d" % (m, sec))

        f.setPixelSize(11);
        p.setFont(f)
        p.setPen(QColor("#e5383b" if self.hot else "#7d808a"))
        p.drawText(QRectF(r.x(), r.y() + s * 0.22, s, 16), Qt.AlignmentFlag.AlignCenter, self.who.upper())
        p.drawText(QRectF(r.x(), r.y() + s * 0.68, s, 16), Qt.AlignmentFlag.AlignCenter, self.status)


def card(title):
    f = QFrame();
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    h = QLabel(title);
    h.setObjectName("h")
    lay.addWidget(h)
    return f, lay


class Window(QWidget):
    game_started = pyqtSignal()
    game_ended = pyqtSignal()
    estop_changed = pyqtSignal(bool)
    turn_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Chess Robot")
        self.setFixedWidth(420)
        self.rem = {"human": TOTAL, "robot": TOTAL}
        self.active, self.running, self.estop = "human", False, False
        self.last = time.monotonic()

        root = QVBoxLayout(self)

        # dials
        row = QHBoxLayout()
        self.dials = {"human": Dial("human"), "robot": Dial("robot")}
        for d in self.dials.values():
            d.clicked.connect(lambda _w: self.switch_turn())
            row.addWidget(d)
        root.addLayout(row)

        # buttons
        row = QHBoxLayout()
        self.btn_estop = QPushButton("E-STOP")
        self.btn_start = QPushButton("START")
        for b in (self.btn_estop, self.btn_start):
            b.setCheckable(True)
            b.setFixedSize(84, 84)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_estop.toggled.connect(self._on_estop)
        self.btn_start.toggled.connect(self._on_start)
        row.addStretch(1);
        row.addWidget(self.btn_estop)
        row.addStretch(1);
        row.addWidget(self.btn_start)
        row.addStretch(1)
        root.addLayout(row)

        # info row
        row = QHBoxLayout()
        c, lay = card("ROBOT")
        self.lbl_link, self.lbl_state = QLabel(), QLabel()
        lay.addWidget(self.lbl_link)
        lay.addWidget(self.lbl_state)
        lay.addStretch(1)
        row.addWidget(c, 2)

        c, lay = card("MOVES")
        self.list = QListWidget()
        lay.addWidget(self.list)
        row.addWidget(c, 3)
        c.setMinimumHeight(170)
        root.addLayout(row)

        self.set_link(False)
        self.set_state("IDLE")
        self._sync()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(100)

    # ---------------- incoming API
    def set_link(self, ok):
        self.lbl_link.setText("<span style='color:%s'>●</span>  %s" % (
            "#e8e8ea" if ok else "#e5383b", "SERIAL ONLINE" if ok else "SERIAL OFFLINE"))

    def set_state(self, text):
        busy = text != "IDLE"
        self.lbl_state.setText("<span style='color:%s'>●</span>  %s" % (
            "#e5383b" if busy else "#6b6e78", text))

    def add_move(self, who, text):
        n = self.list.count() + 1
        self.list.insertItem(0, "#%d   %s   %s" % (n, "H" if who == "human" else "R", text))

    def switch_turn(self, who=None):
        if not self.running or self.estop:
            return
        self.active = who or ("robot" if self.active == "human" else "human")
        self.last = time.monotonic()
        self.turn_changed.emit(self.active)
        self._sync()

    # ---------------- internals
    def _on_start(self, on):
        self.running = on
        self.btn_start.setText("END" if on else "START")
        if on:
            self.rem = {"human": TOTAL, "robot": TOTAL}
            self.active, self.last = "human", time.monotonic()
            self.list.clear()
            self.game_started.emit()
        else:
            self.game_ended.emit()
        self._sync()

    def _on_estop(self, on):
        self.estop = on
        self.btn_estop.setText("RELEASE" if on else "E-STOP")
        self.last = time.monotonic()
        self.set_state("HALTED" if on else "IDLE")
        self.estop_changed.emit(on)
        self._sync()

    def _tick(self):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        if self.running and not self.estop:
            self.rem[self.active] = max(0.0, self.rem[self.active] - dt)
            if self.rem[self.active] == 0.0:
                self.btn_start.setChecked(False)  # ends game
        self._sync()

    def _sync(self):
        for who, d in self.dials.items():
            hot = self.running and not self.estop and who == self.active
            if self.rem[who] <= 0:
                st = "TIME UP"
            elif self.estop:
                st = "HALTED"
            elif who == self.active:
                st = "RUNNING" if self.running else "READY"
            else:
                st = "STANDBY"
            d.set_state(self.rem[who], hot, st)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(QSS)
    w = Window()

    # --- example wiring: replace with real backend calls ---
    w.set_link(True)

    w.show()
    sys.exit(app.exec())