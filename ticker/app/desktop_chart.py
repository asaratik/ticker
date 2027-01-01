"""A native-painted, palette-aware chart. No web engine or Qt add-ons."""

import math
from datetime import datetime
from statistics import median

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from ticker import config as tconfig


class Chart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.points = []
        self.comparison = []
        self.unit = "bpm"
        self.empty = "No readings in this range"
        self.setMinimumHeight(205)
        self.setMouseTracking(True)
        self.setAccessibleName("Health data chart")
        self.setAccessibleDescription(self.empty)

    def set_points(self, points, unit="bpm", empty="No readings in this range", comparison=()):
        self.points = sorted((float(x), float(y)) for x, y in points
                             if math.isfinite(x) and math.isfinite(y))
        self.comparison = sorted((x, y) for x, y in comparison
                                 if math.isfinite(x) and math.isfinite(y))
        self.unit, self.empty = unit or "", empty
        values = [y for _, y in self.points + self.comparison]
        self.setAccessibleDescription(
            f"{len(self.points)} primary and {len(self.comparison)} comparison readings, "
            f"from {min(values):g} to {max(values):g} {self.unit}" if values else empty)
        self.update()

    def bounds(self):
        area = QRectF(55, 30, max(1, self.width() - 73), max(1, self.height() - 67))
        points = self.points + self.comparison
        x0, x1 = min(x for x, _ in points), max(x for x, _ in points)
        if x0 == x1:
            x0, x1 = x0 - 30, x1 + 30
        low, high = min(y for _, y in points), max(y for _, y in points)
        pad = max(1, (high - low) * .15)
        return area, x0, x1, low - pad, high + pad

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        painter.setPen(palette.text().color())
        if not self.points and not self.comparison:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty)
            return
        area, x0, x1, y0, y1 = self.bounds()
        painter.drawText(4, 14, self.unit)
        for i in range(4):
            y = area.top() + area.height() * i / 3
            painter.setPen(QPen(palette.mid().color(), 1))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(palette.text().color())
            label = "{:g}".format(round(y1 - (y1 - y0) * i / 3, 1))
            painter.drawText(QRectF(0, y - 9, 46, 18), Qt.AlignmentFlag.AlignRight, label)
        for i in range(3):
            instant = x0 + (x1 - x0) * i / 2
            stamp = datetime.fromtimestamp(instant, tconfig.local_zone())
            label = stamp.strftime("%b %d" if x1 - x0 > 86400 else "%H:%M")
            x = area.left() + area.width() * i / 2
            label_width = painter.fontMetrics().horizontalAdvance(label) + 4
            left = min(max(area.left(), x - label_width / 2), area.right() - label_width)
            painter.drawText(QRectF(left, area.bottom() + 10, label_width, 20),
                             Qt.AlignmentFlag.AlignLeft, label)
        for readings, color, style in (
                (self.points, palette.highlight().color(), Qt.PenStyle.SolidLine),
                (self.comparison, palette.text().color(), Qt.PenStyle.DashLine)):
            if not readings:
                continue
            painter.setPen(QPen(color, 2, style))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            gaps = [b[0] - a[0] for a, b in zip(readings, readings[1:])]
            threshold = 3 * median(gaps) if len(gaps) >= 3 else math.inf
            for i, (x, y) in enumerate(readings):
                point = QPointF(area.left() + (x - x0) / (x1 - x0) * area.width(),
                                area.bottom() - (y - y0) / (y1 - y0) * area.height())
                if i == 0 or gaps[i - 1] > threshold:
                    path.moveTo(point)
                    if i == len(gaps) or gaps[i] > threshold:
                        painter.drawPoint(point)
                else:
                    path.lineTo(point)
            painter.drawPath(path)
            if len(readings) == 1:
                painter.setBrush(color)
                painter.drawEllipse(path.currentPosition(), 3, 3)

    def mouseMoveEvent(self, event):
        if not self.points and not self.comparison:
            return
        area, x0, x1, _, _ = self.bounds()
        instant = x0 + (event.position().x() - area.left()) / area.width() * (x1 - x0)
        labels = []
        for title, points in (("Solid", self.points), ("Dashed", self.comparison)):
            if points:
                x, y = min(points, key=lambda point: abs(point[0] - instant))
                stamp = datetime.fromtimestamp(x, tconfig.local_zone()).strftime("%b %d, %H:%M:%S")
                labels.append(f"{title} · {stamp} · {y:g} {self.unit}")
        QToolTip.showText(event.globalPosition().toPoint(), "\n".join(labels), self)
