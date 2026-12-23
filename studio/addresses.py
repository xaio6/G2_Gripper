from PyQt5.QtCore import QThread, pyqtSignal
from pro_gripper import discover_ids, change_id
from .session import friendly


class AddressJob(QThread):
    progress = pyqtSignal(int)

    def __init__(self, port, profile, target, parent):
        super().__init__(parent)
        self.port, self.profile, self.target = port, profile, target
        self.rate = parent.can_rate.currentData()
        self.preferred = None
        self.error, self.ids = "", []

    def run(self):
        try:
            if self.target:
                self.ids = [change_id(self.port, self.profile.motor_id,
                                      self.target, self.profile.baudrate, can_kbps=self.rate)]
            else:
                self.ids = discover_ids(self.port, self.profile.baudrate,
                                        preferred=self.preferred, can_kbps=self.rate, cancelled=self.isInterruptionRequested,
                                        progress=self.progress.emit)
        except (RuntimeError, OSError, ValueError) as exc:
            self.error = friendly(exc)
