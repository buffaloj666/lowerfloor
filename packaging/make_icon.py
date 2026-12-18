"""Render the app icon (src/lowerfloor/resources/lowerfloor.svg) to a PNG.

Usage: make_icon.py OUT.png [SIZE]
"""

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

SVG = Path(__file__).resolve().parent.parent / "src/lowerfloor/resources/lowerfloor.svg"

app = QGuiApplication([])
size = int(sys.argv[2]) if len(sys.argv) > 2 else 256
img = QImage(size, size, QImage.Format_ARGB32)
img.fill(Qt.transparent)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
QSvgRenderer(str(SVG)).render(p, QRectF(0, 0, size, size))
p.end()
img.save(sys.argv[1])
