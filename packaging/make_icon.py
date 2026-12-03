"""Draw the app icon (a down arrow on a red rounded square) to a PNG."""

import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPolygonF

app = QGuiApplication([])
size = 256
img = QImage(size, size, QImage.Format_ARGB32)
img.fill(Qt.transparent)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setBrush(QColor("#B3202A"))
p.setPen(Qt.NoPen)
p.drawRoundedRect(QRectF(8, 8, 240, 240), 48, 48)
p.setBrush(QColor("white"))
p.drawRect(QRectF(104, 48, 48, 92))
p.drawPolygon(QPolygonF([QPointF(64, 132), QPointF(192, 132), QPointF(128, 196)]))
p.drawRect(QRectF(64, 204, 128, 16))
p.end()
img.save(sys.argv[1])
