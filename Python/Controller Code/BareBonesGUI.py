import AL5DController

from PyQt6.QtCore import (
    QObject,
    QRunnable,
    QThreadPool,
    pyqtSignal,
    pyqtSlot,
    QTimer,
)
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

class WorkerSignals(QObject):
    finished = pyqtSignal(str)
    progress = pyqtSignal(str)  # progress info

class Worker(QRunnable):

    def __init__(self):
        super().__init__()
        self.signals = WorkerSignals()

    @pyqtSlot()
    def run(self):
        status = AL5DController.execute("h1e5", self.signals.progress)
        self.signals.finished.emit(status)

class MainWindow(QMainWindow):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.moving = False
        self.counter = 0

        layout = QVBoxLayout()

        self.info_label = QLabel("Start")
        self.timer_label = QLabel("Timer")
        button = QPushButton("START")
        button.pressed.connect(self.button_handler)

        layout.addWidget(self.info_label)
        layout.addWidget(self.timer_label)
        layout.addWidget(button)
        #self.info_label.setText("label")

        self.timer = QTimer()
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.recurring_timer)
        self.timer.start()

        w = QWidget()
        w.setLayout(layout)
        self.setCentralWidget(w)

        self.show()

        self.threadpool = QThreadPool()
        # thread_count = self.threadpool.maxThreadCount()
        # print(f"Multithreading with maximum {thread_count} threads")

    def progress_fn(self, data):
            self.info_label.setText(data)

    def thread_complete(self, status):
        self.moving = False
        self.info_label.setText(status)

    def button_handler(self):
        if not self.moving:
            self.moving = True
            # Pass the function to execute
            worker = Worker()  # Any other args, kwargs are passed to the run function
            worker.signals.finished.connect(self.thread_complete)
            worker.signals.progress.connect(self.progress_fn)
            # Execute
            self.threadpool.start(worker)

    def recurring_timer(self):
        self.counter += 1
        self.timer_label.setText(f"Counter: {self.counter}")



app = QApplication([])
window = MainWindow()
app.exec()