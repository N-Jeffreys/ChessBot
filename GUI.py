"""
Chess robot control panel - neumorphic dark UI (PyQt6).  pip install PyQt6

Layout:  [ human dial ][ robot dial ]   <- click either to switch the running clock
         [ E-STOP ][ START/END GAME ]
         [ robot info ][ move history ]

Backend hooks (all thread-unsafe: call from the Qt thread / via signals):
    win.info.set_link(bool)                     win.info.set_health("ok"|"error"|"estop")
    win.info.set_gripper("E4")                  win.info.set_activity("IDLE"|"PROCESSING"|"MOVING"|"HALTED")
    win.moves.add("human"|"robot", "e2-e4")     win.moves.clear()
Set DEMO = False to disable the simulated robot cycle and prefilled moves.
"""
import sys
import math
import time
import ctypes
from ctypes import wintypes

from PyQt6.QtCore import Qt, QTimer, QRectF, QPointF, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QBrush, QFont, QLinearGradient, QRadialGradient,
    QConicalGradient, QPolygonF, QPainterPath, QTextOption,
)
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout, QHBoxLayout, QAbstractButton

DEMO = True
TOTAL_SECONDS = 600.0

# ------------------------------------------------------------------ palette
BG_TOP, BG_BOT = QColor("#1f2025"), QColor("#16171a")
FACE_A, FACE_B = QColor("#292a30"), QColor("#1a1b1f")
RED, RED_L, RED_D = QColor("#e5383b"), QColor("#ff6b6b"), QColor("#8f1620")
TXT, DIM = QColor("#e8e8ea"), QColor("#7d808a")
GOOD, OFF = QColor("#e8e8ea"), QColor("#55575f")


# ------------------------------------------------------------------ paint helpers
def font(px, bold=False, spacing=0.0):
    f = QFont("Segoe UI")
    f.setPixelSize(int(px))
    f.setBold(bold)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def txt(p, rect, s, align=Qt.AlignmentFlag.AlignCenter):
    o = QTextOption(align)
    o.setWrapMode(QTextOption.WrapMode.NoWrap)
    p.drawText(rect, s, o)


def shadow(p, rect, r, color, dx, dy, blur, alpha):
    p.setPen(Qt.PenStyle.NoPen)
    base = rect.translated(dx, dy)
    n = max(2, int(blur))
    for i in range(n, 0, -1):
        c = QColor(color)
        c.setAlpha(max(1, int(alpha / n * 1.6)))
        p.setBrush(c)
        p.drawRoundedRect(base.adjusted(-i, -i, i, i), r + i, r + i)


def raised(p, rect, r, d=6):
    shadow(p, rect, r, QColor(0, 0, 0), d, d, d * 1.6, 200)
    shadow(p, rect, r, QColor(78, 80, 92), -d * 0.8, -d * 0.8, d * 1.4, 70)
    g = QLinearGradient(rect.topLeft(), rect.bottomRight())
    g.setColorAt(0, FACE_A)
    g.setColorAt(1, FACE_B)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(rect, r, r)


def inset(p, rect, r, d=4):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#131417"))
    p.drawRoundedRect(rect, r, r)
    p.save()
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    p.setClipPath(path)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for w, a in ((2.0, 30), (1.4, 40), (0.9, 55), (0.4, 70)):
        p.setPen(QPen(QColor(0, 0, 0, a), d * w))
        p.drawRoundedRect(rect.translated(d, d), r, r)
        p.setPen(QPen(QColor(90, 92, 104, a // 2), d * w))
        p.drawRoundedRect(rect.translated(-d, -d), r, r)
    p.restore()


def dot(p, c, col, r=4.0):
    g = QRadialGradient(c, r * 2.8)
    glow = QColor(col)
    glow.setAlpha(100)
    g.setColorAt(0.2, glow)
    g.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawEllipse(c, r * 2.8, r * 2.8)
    p.setBrush(col)
    p.drawEllipse(c, r, r)


class Hover:
    """Mixin: animated 0..1 hover value in self.h."""
    def _hover_init(self):
        self.h = 0.0
        self._ha = QVariantAnimation(self)
        self._ha.setDuration(160)
        self._ha.valueChanged.connect(self._hv)

    def _hv(self, v):
        self.h = float(v)
        self.update()

    def _hover_to(self, t):
        self._ha.stop()
        self._ha.setStartValue(self.h)
        self._ha.setEndValue(t)
        self._ha.start()

    def enterEvent(self, e):
        self._hover_to(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover_to(0.0)
        super().leaveEvent(e)


# ------------------------------------------------------------------ round buttons
class RoundButton(Hover, QAbstractButton):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind            # "estop" | "start"
        self.on = False
        self.phase = 0.0
        self._hover_init()
        self.setFixedSize(124, 126)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pt = QTimer(self)
        self._pt.setInterval(40)
        self._pt.timeout.connect(self._pulse)

    def set_on(self, on):
        self.on = on
        if on and self.kind == "estop":
            self._pt.start()
        else:
            self._pt.stop()
        self.update()

    def _pulse(self):
        self.phase += 0.22
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        d = 82.0
        rect = QRectF((self.width() - d) / 2, 12, d, d)
        if self.isDown():
            inset(p, rect, d / 2, 4)
        else:
            raised(p, rect, d / 2, 5)
        if self.h > 0:
            p.setPen(QPen(QColor(229, 56, 59, int(120 * self.h)), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(rect.adjusted(1, 1, -1, -1))

        k = rect.adjusted(15, 15, -15, -15)
        c = k.center()
        if self.kind == "estop":
            pulse = 0.5 + 0.5 * math.sin(self.phase) if self.on else 0.0
            if self.on:
                p.setPen(QPen(QColor(229, 56, 59, int(50 + 110 * pulse)), 5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(k.adjusted(-5, -5, 5, 5))
            g = QLinearGradient(k.topLeft(), k.bottomLeft())
            g.setColorAt(0, RED_L if self.h > 0.5 or self.on else RED)
            g.setColorAt(1, RED_D)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(k)
            p.setPen(QColor(255, 255, 255, 235))
            p.setFont(font(12, True, 0.8))
            txt(p, k, "STOP")
        else:
            raised(p, k, k.width() / 2, 3)
            col = RED_L if self.h > 0.5 else RED
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            if self.on:
                p.drawRoundedRect(QRectF(c.x() - 8, c.y() - 8, 16, 16), 3, 3)
            else:
                p.drawPolygon(QPolygonF([QPointF(c.x() - 6, c.y() - 10),
                                         QPointF(c.x() - 6, c.y() + 10),
                                         QPointF(c.x() + 10, c.y())]))
        label = {"estop": "RELEASE" if self.on else "EMERGENCY STOP",
                 "start": "END GAME" if self.on else "START GAME"}[self.kind]
        p.setPen(TXT if self.h > 0.3 else DIM)
        p.setFont(font(9, True, 1.4))
        txt(p, QRectF(0, d + 20, self.width(), 16), label)


# ------------------------------------------------------------------ timer dial
class TimerDial(Hover, QWidget):
    clicked = pyqtSignal(str)

    def __init__(self, who, title):
        super().__init__()
        self.who, self.title = who, title
        self.rem, self.hot, self.status = TOTAL_SECONDS, False, "STANDBY"
        self._down = False
        self._hover_init()
        self.setFixedHeight(196)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_state(self, rem, hot, status):
        key = (round(rem, 1), hot, status)
        if key == (round(self.rem, 1), self.hot, self.status):
            return
        self.rem, self.hot, self.status = rem, hot, status
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.update()

    def mouseReleaseEvent(self, e):
        if self._down and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.who)
        self._down = False
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = min(self.width(), self.height()) - 24.0
        c = QPointF(self.width() / 2, self.height() / 2)
        outer = QRectF(c.x() - s / 2, c.y() - s / 2, s, s)
        if self._down:
            inset(p, outer, s / 2, 5)
        else:
            raised(p, outer, s / 2, 7)
        if self.h > 0:
            p.setPen(QPen(QColor(229, 56, 59, int(90 * self.h)), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(outer.adjusted(1, 1, -1, -1))

        rw = max(8.0, s * 0.065)
        m = s * 0.1
        ring = outer.adjusted(m, m, -m, -m)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#0c0d0f"), rw + 5))
        p.drawEllipse(ring)

        frac = max(0.0, min(1.0, self.rem / TOTAL_SECONDS))
        if frac > 0:
            if self.hot:
                gp = QPen(QColor(229, 56, 59, 45), rw + 10)
                gp.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(gp)
                p.drawArc(ring, 90 * 16, int(-360 * frac * 16))
            g = QConicalGradient(c, 90 - 360 * frac)
            a, b = (RED_L, RED_D) if self.hot else (QColor("#8b8e97"), QColor("#41434a"))
            fr = min(max(frac, 0.02), 0.999)
            g.setColorAt(0, a)
            g.setColorAt(fr, b)
            g.setColorAt(1, b)
            pen = QPen(QBrush(g), rw)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(ring, 90 * 16, int(-360 * frac * 16))

        m2 = s * 0.22
        inner = outer.adjusted(m2, m2, -m2, -m2)
        raised(p, inner, inner.width() / 2, 4)
        ih, iw = inner.height(), inner.width()

        p.setPen(RED if self.hot else DIM)
        p.setFont(font(10, True, 1.6))
        txt(p, QRectF(inner.x(), inner.y() + ih * 0.17, iw, 14), self.title)

        mins, secs = divmod(int(math.ceil(self.rem)), 60)
        low = self.hot and self.rem < 30
        p.setPen(RED_L if low else TXT)
        p.setFont(font(iw * 0.27, True))
        txt(p, QRectF(inner.x(), inner.y() + ih * 0.3, iw, ih * 0.36), "%02d:%02d" % (mins, secs))

        p.setPen(RED if self.hot else DIM)
        p.setFont(font(9, True, 1.2))
        txt(p, QRectF(inner.x(), inner.y() + ih * 0.68, iw, 14), self.status)


# ------------------------------------------------------------------ cards
class Card(Hover, QWidget):
    TITLE = ""

    def __init__(self):
        super().__init__()
        self._hover_init()
        self.setMouseTracking(True)
        self.setFixedHeight(204)

    def card_rect(self):
        return QRectF(self.rect()).adjusted(10, 10, -10, -10)

    def body_rect(self):
        r = self.card_rect()
        return QRectF(r.x() + 12, r.y() + 34, r.width() - 24, r.height() - 44)

    def header_right(self):
        return ""

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.card_rect()
        raised(p, r, 16, 6)
        if self.h > 0:
            p.setPen(QPen(QColor(229, 56, 59, int(70 * self.h)), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 16, 16)
        hr = QRectF(r.x() + 16, r.y() + 10, r.width() - 32, 14)
        p.setPen(DIM)
        p.setFont(font(9, True, 1.8))
        txt(p, hr, self.TITLE, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        p.setPen(RED)
        txt(p, hr, self.header_right(), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.paint_body(p, self.body_rect())


class RobotInfo(Card):
    TITLE = "ROBOT"
    RH = 30

    def __init__(self):
        super().__init__()
        self.link, self.health, self.grip, self.act = True, "ok", "E1", "IDLE"
        self.hrow, self.ph = -1, 0.0
        self._t = QTimer(self)
        self._t.setInterval(30)
        self._t.timeout.connect(self._anim)

    def _anim(self):
        self.ph += 0.07 if self.act == "PROCESSING" else 0.12
        self.update()

    def set_link(self, ok):
        self.link = ok
        self.update()

    def set_health(self, h):
        self.health = h
        self.update()

    def set_gripper(self, sq):
        self.grip = sq.upper()
        self.update()

    def set_activity(self, a):
        self.act = a
        if a in ("PROCESSING", "MOVING"):
            self._t.start()
        else:
            self._t.stop()
        self.update()

    def mouseMoveEvent(self, e):
        b = self.body_rect()
        pos = e.position()
        i = int((pos.y() - b.y()) // self.RH) if b.contains(pos) else -1
        i = i if 0 <= i <= 3 else -1
        if i != self.hrow:
            self.hrow = i
            self.update()

    def leaveEvent(self, e):
        self.hrow = -1
        super().leaveEvent(e)

    def paint_body(self, p, b):
        ok = self.health == "ok"
        rows = [
            ("LINK", "ONLINE" if self.link else "OFFLINE", GOOD if self.link else RED),
            ("HEALTH", {"ok": "HEALTHY", "error": "ERROR", "estop": "E-STOP"}[self.health],
             GOOD if ok else RED),
            ("GRIPPER", self.grip, None),
            ("STATE", self.act, None),
        ]
        for i, (lab, val, col) in enumerate(rows):
            y = b.y() + i * self.RH
            rr = QRectF(b.x(), y, b.width(), 26)
            if i == self.hrow:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 12))
                p.drawRoundedRect(rr.adjusted(-5, 0, 5, 0), 8, 8)
            p.setPen(DIM)
            p.setFont(font(9, True, 1.2))
            txt(p, rr, lab, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            if col is not None:
                dot(p, QPointF(rr.right() - 5, rr.center().y()), col)
                p.setPen(TXT)
                p.setFont(font(10, True, 0.6))
                txt(p, QRectF(rr.x(), rr.y(), rr.width() - 16, rr.height()), val, right)
            elif lab == "GRIPPER":
                chip = QRectF(rr.right() - 42, rr.center().y() - 10, 42, 20)
                inset(p, chip, 6, 2)
                p.setPen(RED_L)
                p.setFont(font(11, True, 0.6))
                txt(p, chip, val)
            else:
                busy = val in ("PROCESSING", "MOVING", "HALTED")
                p.setPen(RED_L if busy else TXT)
                p.setFont(font(10, True, 0.6))
                txt(p, rr, val, right)
                bar = QRectF(b.x(), y + 27, b.width(), 4)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#0e0f11"))
                p.drawRoundedRect(bar, 2, 2)
                if val in ("PROCESSING", "MOVING"):
                    sw = bar.width() * (0.3 if val == "PROCESSING" else 0.45)
                    x = bar.x() + (math.sin(self.ph) + 1) / 2 * (bar.width() - sw)
                    g = QLinearGradient(x, 0, x + sw, 0)
                    g.setColorAt(0, RED_D)
                    g.setColorAt(1, RED_L)
                    p.setBrush(g)
                    p.drawRoundedRect(QRectF(x, bar.y(), sw, bar.height()), 2, 2)


class MoveList(Card):
    TITLE = "MOVES"
    RH = 34

    def __init__(self):
        super().__init__()
        self.moves = []             # chronological (who, text)
        self.off, self.hrow, self.sel = 0.0, -1, -1

    def add(self, who, mv):
        self.moves.append((who, mv))
        self.off, self.sel = 0.0, -1
        self.update()

    def clear(self):
        self.moves, self.off, self.sel, self.hrow = [], 0.0, -1, -1
        self.update()

    def header_right(self):
        return str(len(self.moves)) if self.moves else ""

    def row_at(self, pos):
        b = self.body_rect()
        if not b.contains(pos):
            return -1
        i = int((pos.y() - b.y() + self.off) // self.RH)
        return i if 0 <= i < len(self.moves) else -1

    def mouseMoveEvent(self, e):
        i = self.row_at(e.position())
        if i != self.hrow:
            self.hrow = i
            self.update()

    def mousePressEvent(self, e):
        i = self.row_at(e.position())
        if i >= 0:
            self.sel = -1 if self.sel == i else i
            self.update()

    def leaveEvent(self, e):
        self.hrow = -1
        super().leaveEvent(e)

    def wheelEvent(self, e):
        mx = max(0.0, len(self.moves) * self.RH - self.body_rect().height())
        self.off = min(mx, max(0.0, self.off - e.angleDelta().y() * 0.4))
        self.update()

    def paint_body(self, p, b):
        if not self.moves:
            p.setPen(DIM)
            p.setFont(font(9, True, 1.4))
            txt(p, b, "NO MOVES YET")
            return
        n = len(self.moves)
        p.save()
        p.setClipRect(b)
        for i in range(n):
            y = b.y() - self.off + i * self.RH
            if y > b.bottom() or y + self.RH < b.top():
                continue
            who, mv = self.moves[n - 1 - i]
            rr = QRectF(b.x(), y, b.width() - 6, self.RH - 4)
            if i == self.sel:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(229, 56, 59, 28))
                p.drawRoundedRect(rr, 8, 8)
                p.setBrush(RED)
                p.drawRoundedRect(QRectF(rr.x(), rr.y() + 6, 3, rr.height() - 12), 1.5, 1.5)
            elif i == self.hrow:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 12))
                p.drawRoundedRect(rr, 8, 8)
            av = QRectF(rr.x() + 7, rr.center().y() - 10, 20, 20)
            g = QLinearGradient(av.topLeft(), av.bottomRight())
            if who == "robot":
                g.setColorAt(0, RED_L)
                g.setColorAt(1, RED_D)
            else:
                g.setColorAt(0, QColor("#7b7e88"))
                g.setColorAt(1, QColor("#3a3c42"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(av)
            p.setPen(QColor(255, 255, 255, 235))
            p.setFont(font(9, True))
            txt(p, av, "R" if who == "robot" else "H")
            p.setPen(TXT)
            p.setFont(font(11, True, 0.4))
            txt(p, QRectF(av.right() + 9, rr.y(), rr.width() - 60, rr.height()), mv,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            p.setPen(DIM)
            p.setFont(font(9, True))
            txt(p, QRectF(rr.x(), rr.y(), rr.width() - 8, rr.height()), "#%d" % (n - i),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        p.restore()
        content = n * self.RH
        if content > b.height():
            th = max(18.0, b.height() * b.height() / content)
            ty = b.y() + self.off / (content - b.height()) * (b.height() - th)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(229, 56, 59, 150))
            p.drawRoundedRect(QRectF(b.right() - 2, ty, 3, th), 1.5, 1.5)


# ------------------------------------------------------------------ main window
DEMO_MOVES = ["e2-e4", "e7-e5", "g1-f3", "b8-c6", "f1-c4", "g8-f6", "d2-d3", "f8-c5",
              "c2-c3", "d7-d6", "b1-d2", "e8-g8"]


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Chess Robot")
        self.setFixedWidth(420)

        self.rem = {"human": TOTAL_SECONDS, "robot": TOTAL_SECONDS}
        self.active, self.running, self.estop = "human", False, False
        self.last = time.monotonic()
        self._cid, self._mi = 0, 0

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(0)
        self.d_h, self.d_r = TimerDial("human", "HUMAN"), TimerDial("robot", "ROBOT")
        for d in (self.d_h, self.d_r):
            d.clicked.connect(self._dial_clicked)
            row.addWidget(d, 1)
        root.addLayout(row)

        row = QHBoxLayout()
        self.b_estop, self.b_start = RoundButton("estop"), RoundButton("start")
        self.b_estop.clicked.connect(self._estop_clicked)
        self.b_start.clicked.connect(self._start_clicked)
        row.addStretch(1)
        row.addWidget(self.b_estop)
        row.addStretch(1)
        row.addWidget(self.b_start)
        row.addStretch(1)
        root.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(0)
        self.info, self.moves = RobotInfo(), MoveList()
        row.addWidget(self.info, 19)
        row.addWidget(self.moves, 20)
        root.addLayout(row)

        if DEMO:
            for i in range(6):
                self.moves.add("human" if i % 2 == 0 else "robot", DEMO_MOVES[i])
            self._mi = 6
            self.info.set_gripper("F6")

        self._sync()
        self.ticker = QTimer(self)
        self.ticker.timeout.connect(self._tick)
        self.ticker.start(50)

    def paintEvent(self, _):
        p = QPainter(self)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, BG_TOP)
        g.setColorAt(1, BG_BOT)
        p.fillRect(self.rect(), g)

    # ---- clock
    def _tick(self):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        if self.running and not self.estop:
            self.rem[self.active] = max(0.0, self.rem[self.active] - dt)
            if self.rem[self.active] == 0.0:
                self._end_game()
        self._sync()

    def _sync(self):
        for who, dial in (("human", self.d_h), ("robot", self.d_r)):
            hot = self.running and not self.estop and self.active == who
            if self.rem[who] <= 0:
                status = "TIME UP"
            elif self.estop:
                status = "HALTED"
            elif self.active == who:
                status = "RUNNING" if self.running else "READY"
            else:
                status = "STANDBY"
            dial.set_state(self.rem[who], hot, status)

    def _dial_clicked(self, _who):
        if self.estop:
            return
        self._switch("robot" if self.active == "human" else "human")

    def _switch(self, to):
        prev, self.active = self.active, to
        if self.running and DEMO:
            if prev == "human" and to == "robot":
                self.moves.add("human", DEMO_MOVES[self._mi % len(DEMO_MOVES)])
                self._mi += 1
                self._robot_cycle()
            elif prev == "robot":
                self._cid += 1
                self.info.set_activity("IDLE")
        self._sync()

    # ---- simulated robot (DEMO only)
    def _robot_cycle(self):
        self._cid += 1
        cid = self._cid
        self.info.set_activity("PROCESSING")
        QTimer.singleShot(1800, lambda: self._cyc(cid, "MOVING"))
        QTimer.singleShot(3800, lambda: self._cyc(cid, "DONE"))

    def _cyc(self, cid, stage):
        if cid != self._cid or not self.running or self.estop:
            return
        mv = DEMO_MOVES[self._mi % len(DEMO_MOVES)]
        if stage == "MOVING":
            self.info.set_activity("MOVING")
            self.info.set_gripper(mv.split("-")[1])
        else:
            self.moves.add("robot", mv)
            self._mi += 1
            self._switch("human")

    # ---- buttons
    def _start_clicked(self):
        if self.estop:
            return
        if self.running:
            self._end_game()
        else:
            self.rem = {"human": TOTAL_SECONDS, "robot": TOTAL_SECONDS}
            self.active, self.running, self.last = "human", True, time.monotonic()
            self._cid += 1
            self._mi = 0
            self.moves.clear()
            self.b_start.set_on(True)
            self.info.set_activity("IDLE")
        self._sync()

    def _end_game(self):
        self.running = False
        self._cid += 1
        self.b_start.set_on(False)
        if not self.estop:
            self.info.set_activity("IDLE")
        self._sync()

    def _estop_clicked(self):
        self.estop = not self.estop
        self.b_estop.set_on(self.estop)
        self._cid += 1
        self.last = time.monotonic()
        if self.estop:
            self.info.set_health("estop")
            self.info.set_activity("HALTED")
        else:
            self.info.set_health("ok")
            self.info.set_activity("IDLE")
            if self.running and self.active == "robot" and DEMO:
                self._robot_cycle()
        self._sync()

    def closeEvent(self, e):
        self._cid += 1
        super().closeEvent(e)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Window()
    w.show()
    sys.exit(app.exec())