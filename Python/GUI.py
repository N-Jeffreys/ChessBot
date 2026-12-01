import sys
import time
import AL5DController
import ChessBotFinal
from queue import Queue, Empty

from PyQt6.QtCore import (
    Qt,
    QTimer,
    QRectF,
    pyqtSignal,
    QObject,
    QRunnable,
    QThreadPool,
    pyqtSlot, QThread,
)

from PyQt6.QtGui import (
    QPainter,
    QColor,
    QPen
)
from PyQt6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFrame,
)

TOTAL = 600.0  # seconds per side

#style sheet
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

#define move worker thread signals
class MoveWorkerSignals(QObject):
    finished = pyqtSignal(str)  # finish status/return value
    progress = pyqtSignal(str)  # progress info

#define the thread class
class MoveWorker(QRunnable):
    def __init__(self, uci, move_type):
        super().__init__()
        self.uci = uci
        self.move_type = move_type
        self.signals = MoveWorkerSignals() # attach thread signals

    #runs when Worker thread setup
    @pyqtSlot()
    def run(self):
        status = AL5DController.main(uci=self.uci, move_type=self.move_type, progress_callback = self.signals.progress)
        #print(self.move_type)
        self.signals.finished.emit(status)

#define chess worker thread signals
class ChessWorkerSignals(QObject):
    progress = pyqtSignal(str) #progress information port
    move = pyqtSignal(str, str) #move command

class ChessWorker(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = ChessWorkerSignals() # attach thread signals
        self.commands = Queue()

    #runs when Worker thread setup
    @pyqtSlot()
    def run(self):
        ChessBotFinal.main(progress_cb = self.signals.progress, move_cb=self.signals.move, command_queue=self.commands)
        print("chess engine terminated")

    #allows commands to be added to the command queue to control chessbotfinal
    @pyqtSlot(str)
    def add_command(self, command):
        self.commands.put(command)

class Dial(QWidget):

    def __init__(self, who):
        super().__init__()
        #who: robot/human. rem: remaining time. hot: time remaining ring highlight status
        self.who, self.rem, self.hot, self.status = who, TOTAL, False, "STANDBY"
        self.setMinimumSize(170, 170)

    def set_state(self, rem, hot, status):
        self.rem, self.hot, self.status = rem, hot, status
        self.update()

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
        f = p.font()
        f.setPixelSize(int(s * 0.22))
        f.setBold(True)
        p.setFont(f)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "%02d:%02d" % (m, sec))

        f.setPixelSize(11)
        p.setFont(f)
        p.setPen(QColor("#e5383b" if self.hot else "#7d808a"))
        p.drawText(QRectF(r.x(), r.y() + s * 0.22, s, 16), Qt.AlignmentFlag.AlignCenter, self.who.upper())
        p.drawText(QRectF(r.x(), r.y() + s * 0.68, s, 16), Qt.AlignmentFlag.AlignCenter, self.status)


def card(title):
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    h = QLabel(title)
    h.setObjectName("h")
    lay.addWidget(h)
    return f, lay


class Window(QWidget):

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Chess Robot")
        self.setFixedWidth(420)
        self.rem = {"human": TOTAL, "robot": TOTAL}
        self.active, self.running = "robot", False
        self.last = time.monotonic()
        self.arm_moving = False


        root = QVBoxLayout(self)

        # dials
        row = QHBoxLayout()
        self.dials = {"human": Dial("human"), "robot": Dial("robot")}
        for d in self.dials.values():
            row.addWidget(d)
        root.addLayout(row)

        # buttons
        row = QHBoxLayout()
        self.btn_start, self.btn_switch = QPushButton("START"), QPushButton("Switch")
        self.btn_start.setCheckable(True)
        for btn in (self.btn_start, self.btn_switch):
            btn.setFixedSize(84, 84)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        #attach buttons to functions
        self.btn_start.toggled.connect(self._on_start)
        self.btn_switch.pressed.connect(self.switch_turn)

        row.addStretch(1)
        row.addWidget(self.btn_start)
        row.addStretch(1)
        row.addWidget(self.btn_switch)
        row.addStretch(1)
        root.addLayout(row)

        # info row
        row = QHBoxLayout()
        c, lay = card("ROBOT STATUS")
        self.lbl_state = QLabel()
        lay.addWidget(self.lbl_state)
        lay.addStretch(1)
        row.addWidget(c, 2)

        root.addLayout(row)

        self.set_state("IDLE")
        self._sync()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(100)

        self.threadpool = QThreadPool()

        #move tho arm to the home position
        self.arm_moving = True
        # Pass the function to execute
        setup = MoveWorker("home", "move")  # Any other args, kwargs are passed to the run function
        setup.signals.progress.connect(self.progress)
        # Execute
        self.threadpool.start(setup)

    # ---------------- incoming API
    #reports thread state (requires emit built in to thread function)
    def progress(self, data):
        self.set_state(data)

    def capture_progress(self, data):
        #if game over shutdown and output to GUI
        if data == "game over":
            self._on_start(False)
            self.btn_start.setChecked(False)
        self.set_state(data)

    def move_arm(self, uci, move_type):
        self.arm_moving = True
        self.set_state(uci)
        # Pass the function to execute
        move_worker = MoveWorker(uci, move_type)  # Any other args, kwargs are passed to the run function
        #connect incoming data
        move_worker.signals.progress.connect(self.progress)
        move_worker.signals.finished.connect(self.move_complete)
        # Execute
        self.threadpool.start(move_worker)

    def move_complete(self, status):
        self.arm_moving = False
        self.set_state(status)
        if status == "IDLE":
            self.switch_turn()
            #capture updated board state
            #self.chess_worker.add_command("capture")
        else:
            #on error shutdown game
            self._on_start(False)
            self.btn_start.setChecked(False)

    #set robot status message
    def set_state(self, text):
        busy = text != "IDLE"
        self.lbl_state.setText("<span style='color:%s'>●</span>  %s" % (
            "#e5383b" if busy else "#6b6e78", text))

    def switch_turn(self, who=None):
        #dont do anything if the arms moving or start not clicked
        if not self.running or self.arm_moving:
            return

        self.active = who or ("robot" if self.active == "human" else "human")
        self.last = time.monotonic()
        self._sync()

        #set up the worker thread and signal caller functions
        if self.active == "robot":
            self.chess_worker.add_command("capture")


    # ---------------- internals
    def _on_start(self, on):
        self.running = on
        self.btn_start.setText("END" if on else "START")
        if on:
            self.rem = {"human": TOTAL, "robot": TOTAL}
            self.active, self.last = "robot", time.monotonic()

            # Execute chessBot Final thread
            #must be booted from scratch rather than recalling worker or code breaks
            self.chess_worker = ChessWorker()
            self.chess_worker.signals.progress.connect(self.capture_progress)
            self.chess_worker.signals.move.connect(self.move_arm)
            self.threadpool.start(self.chess_worker)

            #send capture command to the command queue for the ChessBotFinal code - same as clicking capture button in web interface
            self.chess_worker.add_command("capture")
        else:
            #sutdown chess engine and output info to GUI
            self.chess_worker.add_command("quit")
            self.set_state("game stopped")

        self._sync()


    def _tick(self):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        if self.running:
            self.rem[self.active] = max(0.0, self.rem[self.active] - dt)
            if self.rem[self.active] == 0.0:
                self.btn_start.setChecked(False)  # ends game
        self._sync()

    def _sync(self):
        for who, d in self.dials.items():
            hot = self.running and who == self.active
            if self.rem[who] <= 0:
                st = "TIME UP"
            elif who == self.active:
                st = "RUNNING" if self.running else "READY"
            else:
                st = "STANDBY"
            d.set_state(self.rem[who], hot, st)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(QSS)
    w = Window()
    w.show()
    sys.exit(app.exec())