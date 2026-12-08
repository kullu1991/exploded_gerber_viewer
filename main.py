import multiprocessing
import os
import sys

# Must be set before any Qt imports so pyvistaqt picks up PyQt6
os.environ["QT_API"] = "pyqt6"

APP_NAME = "Gerber PCB Viewer"
APP_VERSION = "1.0.0"


def _resource(*parts: str) -> str:
    """Path to a bundled file, both from source and in the PyInstaller build."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def main():
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import QTimer
    from PyQt6.QtGui import QIcon

    if sys.platform == "win32":
        # Own taskbar group + icon (otherwise Windows shows python.exe's)
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "GerberPCBViewer.App")
        except Exception:
            pass

    from app.window import MainWindow
    from app import render_pool

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    icon_path = _resource("assets", "icon.ico")
    if os.path.isfile(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    win = MainWindow()
    win.show()
    # Deferred maximise — required in frozen exe where the window manager
    # hasn't processed the initial show event yet.
    QTimer.singleShot(100, win.showMaximized)

    # Start the parallel render workers in the background now, so their
    # start-up cost is paid before the user opens a file.
    QTimer.singleShot(0, render_pool.warm_up)
    app.aboutToQuit.connect(render_pool.shutdown)

    # Open an archive given on the command line ("Open with…" / drag onto the EXE).
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        path = sys.argv[1]
        QTimer.singleShot(300, lambda: win._load_archive(path))

    sys.exit(app.exec())


if __name__ == "__main__":
    # Needed for the render worker processes in the frozen (PyInstaller) exe.
    multiprocessing.freeze_support()
    main()
