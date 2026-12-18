from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import sites  # noqa: F401  (registers adapters)
from .core.site import available_sites, get_site
from .ui.main_window import MainWindow


def app_icon() -> QIcon:
    """Purple handcuffs over a download arrow (resources/lowerfloor.svg)."""
    icon = QIcon()
    res = Path(__file__).parent / "resources"
    icon.addFile(str(res / "lowerfloor-256.png"))  # works without the SVG plugin
    icon.addFile(str(res / "lowerfloor.svg"))
    return icon


def main() -> int:
    parser = argparse.ArgumentParser(prog="lowerfloor")
    parser.add_argument("--site", default="kink", choices=available_sites(),
                        help="site adapter to use ('demo' works offline)")
    args, qt_args = parser.parse_known_args()

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("LowerFloor")
    app.setDesktopFileName("lowerfloor")  # lets Wayland taskbars match the .desktop icon
    app.setWindowIcon(app_icon())
    win = MainWindow(get_site(args.site)())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
