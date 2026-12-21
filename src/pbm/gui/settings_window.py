"""App-wide Settings, opened by the native Preferences shortcut."""
from PySide6.QtWidgets import QDialog, QVBoxLayout

from pbm.gui.app_settings import AppSettings


class SettingsWindow(QDialog):
    def __init__(self, parent, offer, uninstall):
        super().__init__(parent)
        self.setWindowTitle('Photos Backup Settings')
        self.resize(700, 700)
        self.view = AppSettings(offer, uninstall)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)

    def present(self) -> None:
        if self.view.cfg is not None:
            self.view.removed.load(self.view.cfg)
        self.show()
        self.raise_()
        self.activateWindow()

    @property
    def workers(self) -> tuple:
        return (self.view.removed.worker,)

    def stop(self) -> None:
        self.view.removed.stop()   # a delete in progress finishes before quit
