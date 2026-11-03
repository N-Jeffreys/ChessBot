import sys
import time

import AL5DController
from PyQt6.QtCore import QRunnable, QThreadPool, QTimer, pyqtSlot
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class Worker(QRunnable):
    """Worker thread."""

    @pyqtSlot()
    def run(self):
        """Your long-running job goes in this method."""
        print("Robot running")
        AL5DController.move()
        print("Move completed")


class MainWindow(QMainWindow):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.counter = 0

        layout = QVBoxLayout()

        self.label = QLabel("Idle")
        button = QPushButton("Run")
        button.pressed.connect(self.oh_no)

        layout.addWidget(self.label)
        layout.addWidget(button)

        w = QWidget()
        w.setLayout(layout)
        self.setCentralWidget(w)

        self.show()

        self.threadpool = QThreadPool()
        # thread_count = self.threadpool.maxThreadCount()
        # print(f"Multithreading with maximum {thread_count} threads")


    def oh_no(self):
        self.message = "OH NO"
        worker = Worker()
        self.threadpool.start(worker)


if __name__ == "__main__":
    app = QApplication([])
    window = MainWindow()
    #window.show()
    sys.exit(app.exec())