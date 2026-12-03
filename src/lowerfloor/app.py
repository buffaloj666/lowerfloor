from __future__ import annotations

import argparse
import sys

from PySide6.QtWidgets import QApplication

from . import sites  # noqa: F401  (registers adapters)
from .core.site import available_sites, get_site
from .ui.main_window import MainWindow


def main() -> int:
    parser = argparse.ArgumentParser(prog="lowerfloor")
    parser.add_argument("--site", default="kink", choices=available_sites(),
                        help="site adapter to use ('demo' works offline)")
    args, qt_args = parser.parse_known_args()

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("LowerFloor")
    win = MainWindow(get_site(args.site)())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
