"""Overview reports use the same saved rules and full samples as MCP."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QHeaderView, QLabel, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ticker.app.desktop_data import display_value


class Report(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        self.title = QLabel()
        self.detail = QLabel()
        for widget in (self.title, self.detail):
            widget.setWordWrap(True)
            widget.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(widget)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.grid = QTableWidget()
        self.grid.setAccessibleName("Overview report")
        self.grid.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.grid.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.grid.setAlternatingRowColors(True)
        self.grid.setShowGrid(False)
        self.grid.verticalHeader().hide()
        self.grid.setMinimumHeight(154)
        layout.addWidget(self.grid)

    def reset(self, text=""):
        self.title.setText(text)
        self.detail.clear()
        self.grid.clear()
        self.grid.setRowCount(0)
        self.grid.setColumnCount(0)

    def populate(self, columns, rows):
        self.grid.clear()
        self.grid.setColumnCount(len(columns))
        self.grid.setHorizontalHeaderLabels(columns)
        self.grid.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                self.grid.setItem(i, j, cell)
        head = self.grid.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.grid.scrollToTop()

    def daily(self, result):
        unit = result["unit"]
        notes = []
        rows = []
        for series in result.get("series", []):
            source = series["source"]
            summary = series["summary"]
            info = series["baseline"]
            details = f"{source} · {summary['days_with_data']} of 30 days with data"
            if "median" in info:
                delta = info["delta"]
                direction = "above" if delta > 0 else "below" if delta < 0 else "at"
                diff = display_value(abs(delta), unit) + " " if delta else ""
                details += (f" · {info['day']} was {diff}{direction} the median of "
                            f"{display_value(info['median'], unit)} across {info['days']} prior days.")
            else:
                details += f" · Baseline needs 7 earlier days ({info['days']} available)."
            notes.append(details)
            for row in series["rows"]:
                rows.append((source, row[0], display_value(row[1], unit), row[-1]))
        view = {"device": "By device", "unified": "Unified", "compare": "Compare"}.get(
            result.get("view"), "By source")
        self.title.setText(f"Last 30 days · {view} · Today excluded from baseline")
        self.detail.setText("\n".join(notes + result.get("notes", [])) or "No readings in the last 30 days")
        self.populate(("Source", "Local day", result["daily_value"].capitalize(), "Readings"),
                      sorted(rows, key=lambda r: r[1], reverse=True))

    def quality(self, result):
        rows, notes = [], []
        for key, name in result["streams"].items():
            c = result.get("coverage", {}).get(key, {})
            rows.append((name, result["counts"][key], result.get("selected_counts", {}).get(key, "—"),
                         c.get("same_second_extra", "—"), c.get("empty_seconds", "—"),
                         c.get("longest_gap_s", "—")))
        if "fallback_count" in result:
            notes.append(f"{result['fallback_count']} readings from fallback recorders")
        if "paired" in result:
            notes.append(f"{result['paired']} matched pairs")
            delta = result["mean_absolute_difference"]
            if delta is not None:
                notes.append("Mean absolute difference " + display_value(delta, result["unit"]))
            if result.get("estimated_lag_s") is not None:
                notes.append(f"Estimated delay {result['estimated_lag_s']:+d} s")
        if "excluded_overlaps" in result:
            notes.append(f"{result['excluded_overlaps']} overlaps and "
                         f"{result['excluded_boundary_intervals']} partial intervals excluded")
        if result.get("truncated"):
            notes.append("First eight recorders shown. Select By device to inspect others.")
        self.title.setText(" · ".join(notes) or "Recorder coverage in the selected range")
        hr = result["metric"] == "heart_rate_bpm"
        self.detail.setText(
            "Gaps count seconds without HR between the first and last readings, including time off. "
            "Extra readings share a second and may be legitimate. Recorders can share a sensor."
            if hr else "Counts are measurements in this range. A missing value differs from zero.")
        self.populate(("Recorder", "Read", "Used", "Extra", "Empty s", "Longest s") if hr
                      else ("Recorder", "Read", "Used"), rows if hr else [row[:3] for row in rows])


class Route(QWidget):
    """Local projection with a common scale for both axes. No map tile requests."""
    def __init__(self, points):
        super().__init__()
        self.points = points
        self.setMinimumSize(360, 270)
        self.setAccessibleName("Workout route, north up")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        xs, ys = zip(*self.points)
        cx, cy = (max(xs)+min(xs))/2, (max(ys)+min(ys))/2
        scale = min((self.width()-36)/max(1, max(xs)-min(xs)),
                    (self.height()-36)/max(1, max(ys)-min(ys)))
        path = QPainterPath()
        for i, (x, y) in enumerate(self.points):
            point = QPointF(self.width()/2 + (x-cx)*scale, self.height()/2 - (y-cy)*scale)
            if i == 0:
                start = point
                path.moveTo(point)
            else:
                path.lineTo(point)
        painter.setPen(QPen(self.palette().highlight().color(), 3))
        painter.drawPath(path)
        painter.drawEllipse(start, 6, 6)
        painter.setBrush(self.palette().text())
        painter.drawEllipse(path.currentPosition(), 4, 4)
