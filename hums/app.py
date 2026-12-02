"""Application entry point: ``python -m hums [project.hums.json]``."""
from __future__ import annotations

import argparse
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hums", description="HUMS Bench – health & usage monitoring")
    ap.add_argument("project", nargs="?", help="project file (*.hums.json) to open")
    ap.add_argument("--log", help="open an HDF5 log in offline mode")
    ap.add_argument("--data", help="load a test-data file (TDMS, CSV, MAT, HDF5, NPZ, WAV) into the Test data tab")
    ap.add_argument("--start", action="store_true", help="start acquisition immediately")
    args, qt_args = ap.parse_known_args(argv)

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    import hums
    from hums.ui import theme
    from hums.ui.main_window import MainWindow

    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName(hums.APP_NAME)
    app.setOrganizationName(hums.ORG_NAME)
    from PySide6.QtCore import QSettings
    theme.set_mode(str(QSettings(hums.ORG_NAME, hums.APP_NAME).value("theme", "dark")))
    theme.apply(app)
    from pathlib import Path
    from PySide6.QtGui import QIcon
    logo = Path(__file__).resolve().parent / "assets" / "iitm_logo.svg"
    app.setWindowIcon(QIcon(str(logo)) if logo.exists() else theme.icon("activity", theme.ACCENT, 64))
    w = MainWindow(args.project)
    w.show()
    if args.log:
        QTimer.singleShot(100, lambda: w.open_log(args.log))
    elif args.data:
        QTimer.singleShot(100, lambda: (w.tabs.setCurrentWidget(w.test_tab), w.test_tab.load(args.data)))
    elif args.start:
        QTimer.singleShot(100, w.start_acquisition)
    elif not args.project:
        QTimer.singleShot(300, w.show_welcome)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
