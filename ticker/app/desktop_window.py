"""Native Qt Widgets screens over the shared runtime command bridge."""

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget,
    QSystemTrayIcon, QTabBar, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtGui import QDesktopServices

from ticker.app.desktop_chart import Chart
from ticker.app.desktop_data import chart_points, display_value, metric_label
from ticker.model import parse_iso
from ticker.devices import candidates, distinct_labels
from ticker.app.desktop_reports import Report, Route

ICON_PATH = Path(__file__).parent / "static" / "ticker.png"


def label(text="", size=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if size:
        font = widget.font()
        font.setPointSize(size)
        widget.setFont(font)
    return widget


def button(text, callback, parent_layout=None):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    if parent_layout is not None:
        parent_layout.addWidget(widget)
    return widget


def stamp(value):
    if not value:
        return "Not yet"
    try:
        return parse_iso(value).astimezone().strftime("%b %d, %H:%M")
    except (ValueError, TypeError):
        return value


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    widget.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    widget.verticalHeader().hide()
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return widget


class Window(QMainWindow):
    PAGES = ("Overview", "Live recording", "History", "Connections", "Ask", "Settings")

    def __init__(self, controller, demo=False):
        super().__init__()
        self.demo = demo
        self.controller = controller
        self.state = {}
        self.live_state = {}
        self.last_live = 0
        self.pending = set()
        self._closing = False
        self._ready = False
        self._metric_names = []
        self._selected_session = None
        self._db_key = ""
        self._source_signature = None
        self._preferences = {}
        self._recordings = []
        self._recorder_keys = {}
        self._suggestions = {}
        self._report_request = None
        self._groups = []
        self._loaded_metric = None
        self._ask_id = None
        self._ask_history = []
        self._ask_config = {}
        self._device_dialog = None
        self._device_combo = None
        self.setWindowTitle("Ticker · Offline demo" if demo else "Ticker")
        self.resize(1060, 820)
        self.setStyleSheet("""
            QGroupBox { border: 1px solid palette(midlight); border-radius: 8px;
                        padding: 9px 5px 3px; margin-top: 7px; font-weight: 600; }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
            QTabBar::tab { border-bottom: 2px solid transparent; padding: 6px 11px; }
            QTabBar::tab:selected { color: palette(text); border-color: palette(highlight);
                                    font-weight: 600; background: palette(base); }
            QTabBar::tab:hover { background: palette(alternate-base); }
            QComboBox, QLineEdit, QPushButton { min-height: 23px; padding: 2px 5px; }
            QPushButton#primary:enabled { color: palette(highlighted-text);
                background: palette(highlight); border-radius: 5px; padding: 3px 11px; }
            QHeaderView::section { padding: 4px; border: 0; font-weight: 600; }
            QTableWidget { border: 1px solid palette(midlight); border-radius: 5px; }
        """)
        self.setMinimumSize(720, 520)
        self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        tray_menu = QMenu(self)
        tray_menu.addAction("Open Ticker", self.activate)
        tray_menu.addAction("Quit Ticker", self.request_quit)
        self.tray.setContextMenu(tray_menu)
        self.tray.setToolTip("Ticker")
        self.tray.activated.connect(self.tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        self.nav = QTabBar()
        self.nav.setAccessibleName("Ticker navigation")
        self.nav.setExpanding(True)
        for name in self.PAGES:
            self.nav.addTab(name)
        layout.addWidget(self.nav)
        if demo:
            for index in (3, 4, 5):
                self.nav.setTabVisible(index, False)
            layout.addWidget(label("Offline demo · Virtual sensor and sample data. Closing this window clears the demo."))
        self.notice = label("Starting Ticker…")
        self.notice.setAccessibleName("Application status")
        layout.addWidget(self.notice)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        for build in (self.overview_page, self.live_page, self.history_page,
                      self.connections_page, self.ask_page, self.settings_page):
            page = QWidget()
            body = QVBoxLayout(page)
            body.setContentsMargins(6, 6, 6, 6)
            body.setSpacing(10)
            build(body)
            body.addStretch()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        self.setCentralWidget(central)
        self.nav.currentChanged.connect(self.navigate)
        self.pages.setEnabled(False)
        self.footer = label("Local data · starting")
        self.recording_indicator = label("")
        self.statusBar().addWidget(self.footer, 1)
        self.statusBar().addPermanentWidget(self.recording_indicator)
        self.menus()
        controller.ready.connect(self.on_ready)
        controller.snapshot.connect(self.on_snapshot)
        controller.live.connect(self.on_live)
        controller.result.connect(self.on_result)
        controller.error.connect(self.on_error)
        controller.stopped.connect(self.on_stopped)
        self.poll = QTimer(self)
        self.poll.setInterval(1000)
        self.poll.timeout.connect(self.poll_tasks)
        self.poll.start()

    def menus(self):
        file_menu = self.menuBar().addMenu("&File")
        import_action = QAction("Import health data…", self)
        import_action.setShortcut(QKeySequence.StandardKey.Open)
        import_action.triggered.connect(self.import_file)
        if not self.demo:
            file_menu.addAction(import_action)
            file_menu.addAction("Explore sample workout", self.open_demo)
            file_menu.addAction("Back up data…", self.backup)
        file_menu.addSeparator()
        quit_action = QAction("Quit Ticker", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.setMenuRole(QAction.MenuRole.QuitRole)
        quit_action.triggered.connect(self.request_quit)
        file_menu.addAction(quit_action)
        view_menu = self.menuBar().addMenu("&View")
        for i, name in enumerate(self.PAGES):
            if self.demo and i > 2:
                continue
            action = QAction(name, self)
            action.setShortcut(QKeySequence("Ctrl+{}".format(i + 1)))
            action.triggered.connect(lambda checked=False, index=i: self.nav.setCurrentIndex(index))
            if name == "Settings":
                action.setMenuRole(QAction.MenuRole.PreferencesRole)
            view_menu.addAction(action)
        help_menu = self.menuBar().addMenu("&Help")
        if not self.demo:
            help_menu.addAction("Check for updates", lambda: self.submit("update"))
        about = QAction("About Ticker", self)
        about.setMenuRole(QAction.MenuRole.AboutRole)
        about.triggered.connect(lambda: QMessageBox.about(
            self, "Ticker", "Your health data in one local app.\n"
            "Native interface built with Qt for Python (PySide6), licensed under LGPLv3.\n"
            "https://www.qt.io/licensing/open-source-lgpl-obligations"))
        help_menu.addAction(about)

    def open_demo(self):
        import sys
        from PySide6.QtCore import QProcess
        argv = [] if getattr(sys, "frozen", False) else ["-m", "ticker.app.main"]
        started, _ = QProcess.startDetached(sys.executable, [*argv, "--demo"])
        if not started:
            self.notice.setText("Could not launch the demo. Try ticker --demo from a terminal.")

    def title(self, body, title, subtitle):
        body.addWidget(label(title, 21))
        body.addWidget(label(subtitle))

    def overview_page(self, body):
        self.title(body, "Overview", "Latest measurements from each source. Explore saved device choices below.")
        self.welcome = QGroupBox("Welcome to Ticker")
        empty = QVBoxLayout(self.welcome)
        empty.addWidget(label("Try the sample workout or add your first recording. You can change which device takes priority later."))
        actions = QHBoxLayout()
        button("Connect a source", lambda: self.nav.setCurrentIndex(3), actions)
        button("Import health data…", self.import_file, actions)
        if not self.demo:
            button("Explore sample workout", self.open_demo, actions).setObjectName("primary")
        empty.addLayout(actions)
        body.addWidget(self.welcome)
        self.summaries = QWidget()
        cards = QHBoxLayout(self.summaries)
        cards.setContentsMargins(0, 0, 0, 0)
        self.summary_labels = []
        for name in ("Resting heart rate", "Heart-rate variability", "Sleep duration"):
            card = QGroupBox(name)
            card_layout = QVBoxLayout(card)
            value, source = label("—", 24), label("No data yet")
            card_layout.addWidget(value)
            card_layout.addWidget(source)
            cards.addWidget(card)
            self.summary_labels.append((value, source))
        body.addWidget(self.summaries)
        self.report_tabs = QTabBar()
        self.report_tabs.setAccessibleName("Overview sections")
        for title in ("Trends", "Daily insights", "Data quality"):
            self.report_tabs.addTab(title)
        body.addWidget(self.report_tabs)
        chart_group = QWidget()
        chart_layout = QVBoxLayout(chart_group)
        chart_layout.setContentsMargins(0, 0, 0, 0)
        selectors = QHBoxLayout()
        self.metric_combo = QComboBox()
        self.metric_combo.setAccessibleName("Trend metric")
        self.source = QComboBox()
        self.source.setAccessibleName("Trend source")
        self.range = QComboBox()
        self.range.setAccessibleName("Trend range")
        for name, days in (("Today", 1), ("7 days", 7), ("30 days", 30), ("90 days", 90), ("1 year", 365)):
            self.range.addItem(name, days)
        selectors.addWidget(self.metric_combo, 2)
        selectors.addWidget(self.source, 2)
        selectors.addWidget(self.range, 1)
        chart_layout.addLayout(selectors)
        devices = QHBoxLayout()
        self.context = QComboBox()
        self.context.setAccessibleName("Recording context")
        for title, key in (("All readings", "all"), ("Workouts", "workout"), ("Outside workouts", "daily")):
            self.context.addItem(title, key)
        self.context.currentIndexChanged.connect(self.context_changed)
        selectors.addWidget(self.context)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Trend view")
        self.mode.addItem("By source", "source")
        self.mode.addItem("By device", "device")
        self.mode.addItem("Unified", "unified")
        self.mode.addItem("Compare", "compare")
        self.primary, self.secondary = QComboBox(), QComboBox()
        for combo, title in ((self.mode, "Trend view"), (self.primary, "Primary recorder"),
                             (self.secondary, "Second recorder")):
            combo.setAccessibleName(title)
            combo.currentIndexChanged.connect(self.change_view)
            devices.addWidget(combo)
        options = QHBoxLayout()
        self.extra = QComboBox()
        self.extra.setAccessibleName("Third recorder")
        self.extra.setToolTip("Used when neither of the first two recorders has a reading.")
        self.extra.currentIndexChanged.connect(self.request_series)
        options.addWidget(self.extra)
        self.alias_button = button("Name physical device…", self.name_device, options)
        self.save_view = button("Remember view", self.remember_view, options)
        self.save_view.setEnabled(False)
        chart_layout.addLayout(devices)
        chart_layout.addLayout(options)
        self.explanation = label()
        chart_layout.addWidget(self.explanation)
        self.trend = Chart()
        chart_layout.addWidget(self.trend)
        self.save_chart_button = button("Save chart as PNG…", self.save_chart, chart_layout)
        self.report = Report()
        chart_layout.addWidget(self.report)
        self.report.hide()
        self.change_view()
        self.report_tabs.currentChanged.connect(self.change_view)
        body.addWidget(chart_group)
        self.metric_combo.currentIndexChanged.connect(self.metric_changed)
        self.source.currentIndexChanged.connect(self.request_series)
        self.range.currentIndexChanged.connect(self.request_series)
        actions = QHBoxLayout()
        button("Start a recording", lambda: self.nav.setCurrentIndex(1), actions)
        button("Browse history", lambda: self.nav.setCurrentIndex(2), actions)
        body.addLayout(actions)

    def save_chart(self):
        image = self.trend.grab()
        path, _ = QFileDialog.getSaveFileName(self, "Save chart", "trend.png", "PNG (*.png)")
        if path and not image.save(path, "PNG"):
            self.notice.setText("Could not save chart")

    def live_page(self, body):
        self.title(body, "Live recording",
                   "Start a practice recording, try Pause or Lap, then stop to see it in History."
                   if self.demo else "Pair a sensor and record without leaving Ticker.")
        self.live_status = label("No sensor connected")
        body.addWidget(self.live_status)
        source_row = QHBoxLayout()
        self.live_source = QComboBox()
        self.live_source.setAccessibleName("Live heart-rate source")
        for title, value in (("Off", "off"), ("Bluetooth sensor", "ble"), ("Watch / HTTP", "http")):
            self.live_source.addItem(title, value)
        self.live_source.addItem("Strap + watch", "both")
        self.live_source.activated.connect(lambda index: self.submit(
            "live_source", source=self.live_source.itemData(index)))
        source_row.addWidget(self.live_source)
        if self.demo:
            self.live_source.clear()
            self.live_source.addItem("Virtual strap", "ble")
            self.live_source.addItem("Virtual strap + watch", "both")
            source_row.addWidget(label("Simulated readings every second"))
        else:
            button("Choose Bluetooth device…", self.choose_device, source_row)
        body.addLayout(source_row)
        self.watch_status = label()
        self.watch_status.hide()
        body.addWidget(self.watch_status)
        self.bpm = label("— bpm", 38)
        body.addWidget(self.bpm)
        self.live_chart = Chart()
        body.addWidget(self.live_chart)
        recording = QHBoxLayout()
        self.recording_name = QLineEdit()
        self.recording_name.setAccessibleName("Recording name")
        self.recording_name.setPlaceholderText("Recording name (optional)")
        recording.addWidget(self.recording_name, 1)
        self.record_button = button("Start recording", self.record, recording)
        self.record_button.setObjectName("primary")
        self.record_button.setEnabled(False)
        self.pause = button("Pause", self.toggle_pause, recording)
        self.lap = button("Lap", lambda: self.submit("marker", kind="lap"), recording)
        self.pause.setEnabled(False)
        self.lap.setEnabled(False)
        body.addLayout(recording)
        self.session_status = label("Not recording")
        body.addWidget(self.session_status)

    def history_page(self, body):
        self.title(body, "History", "Newest 50 saved sessions. Select one to inspect its data.")
        self.history_count = label()
        body.addWidget(self.history_count)
        self.history = table(("Recording", "Device / source", "Started", "Minutes"))
        self.history.setAccessibleName("Saved recordings")
        self.history.setMinimumHeight(175)
        self.history.itemSelectionChanged.connect(self.session_selected)
        body.addWidget(self.history)
        self.group_action = button("Review overlapping recordings…", self.review_group, body)
        self.group_action.hide()
        self.restore_suggestions = button("Show dismissed matches", self.reconsider, body)
        self.restore_suggestions.hide()
        self.group_note = label()
        body.addWidget(self.group_note)
        self.history_detail = label("No saved sessions yet. Start a recording or import health data.")
        body.addWidget(self.history_detail)
        self.route_button = button("Preview GPS route…", self.preview_route, body)
        self.route_button.hide()
        self.session_chart = Chart()
        body.addWidget(self.session_chart)
        self.raw_export = QCheckBox("Raw samples attached to this recording only")
        body.addWidget(self.raw_export)
        self.export_button = button("Export heart-rate trace…", self.export_session)
        self.export_button.setEnabled(False)
        body.addWidget(self.export_button)

    def connections_page(self, body):
        self.title(body, "Connections", "Accounts, sensors, and imports in one place.")
        providers = QHBoxLayout()
        self.provider_buttons = {}
        for vendor in ("oura", "fitbit", "garmin"):
            self.provider_buttons[vendor] = button("Connect " + vendor.capitalize() + "…",
                lambda checked=False, vendor=vendor: self.connect_provider(vendor), providers)
        body.addLayout(providers)
        self.accounts = table(("Source", "Provider", "Status", "Last sync", "Actions"))
        self.accounts.setAccessibleName("Connected health sources")
        self.accounts.setMinimumHeight(190)
        body.addWidget(self.accounts)
        local = QHBoxLayout()
        button("Pair Bluetooth device…", self.choose_device, local)
        button("Import Apple Health / FIT…", self.import_file, local)
        body.addLayout(local)
        body.addWidget(label("Activity · activate a waiting sign-in to enter its verification code."))
        self.verify = button("Enter Garmin verification code…", self.verify_garmin, body)
        self.verify.hide()
        self.jobs = QListWidget()
        self.jobs.setAccessibleName("Sync and import activity")
        self.jobs.setMinimumHeight(100)
        self.jobs.itemActivated.connect(self.job_activated)
        body.addWidget(self.jobs)

    def ask_page(self, body):
        self.title(body, "Ask your data", "Answers use your saved data and your configured model.")
        self.model_status = label("Set up a local model to ask questions.")
        body.addWidget(self.model_status)
        button("Model settings…", self.model_settings, body)
        self.answer = QPlainTextEdit()
        self.answer.setReadOnly(True)
        self.answer.setAccessibleName("Answer and progress")
        self.answer.setPlaceholderText("Answers and their progress appear here.")
        self.answer.setMinimumHeight(190)
        body.addWidget(self.answer)
        self.question = QPlainTextEdit()
        self.question.setAccessibleName("Question about your data")
        self.question.setPlaceholderText("What would you like to know?")
        self.question.setMaximumHeight(100)
        body.addWidget(self.question)
        prompts = QHBoxLayout()
        for title, prompt in (
                ("Compare recorders", "List my heart rate recorders and compare two for the last day. "
                 "Use get_timeseries view devices then compare. Report paired count and limitations."),
                ("Review this week", "Summarize the last seven days by source and identify missing days. "
                 "Keep overlapping totals separate.")):
            button(title, lambda checked=False, q=prompt: self.question.setPlainText(q), prompts)
        body.addLayout(prompts)
        self.ask_button = button("Ask", self.ask, body)

    def settings_page(self, body):
        self.title(body, "Settings", "App behavior, privacy, and local data.")
        form = QFormLayout()
        self.appearance = QComboBox()
        self.appearance.addItems(("System", "Light", "Dark"))
        self.appearance.activated.connect(self.change_appearance)
        form.addRow("Appearance", self.appearance)
        self.keep_running = QCheckBox("Keep syncing when the window is closed")
        self.keep_running.setToolTip("Requires a usable system tray / menu-bar indicator.")
        self.keep_running.toggled.connect(lambda value: self.submit(
            "settings", desktop_keep_running=value))
        form.addRow(self.keep_running)
        body.addLayout(form)
        body.addWidget(label("Data stays in one file on this device. Account credentials use the OS keyring."))
        actions = QHBoxLayout()
        button("Back up data…", self.backup, actions)
        button("Check for updates", lambda: self.submit("update"), actions)
        body.addLayout(actions)
        agents = QGroupBox("Optional AI application access")
        group = QVBoxLayout(agents)
        group.addWidget(label("Other assistants can read this app's data through its existing MCP service."))
        self.agent_url = QLineEdit()
        self.agent_url.setReadOnly(True)
        self.agent_url.setAccessibleName("Local MCP endpoint")
        group.addWidget(self.agent_url)
        button("Copy MCP endpoint", lambda: QApplication.clipboard().setText(
            self.agent_url.text()), group)
        body.addWidget(agents)

    @Slot()
    def on_ready(self):
        self._ready = True
        self.pages.setEnabled(not self._closing)
        self.notice.setText("Ready · local database")

    @Slot(int)
    def navigate(self, index):
        self.pages.setCurrentIndex(index)
        if not self._ready:
            return
        if index == 0 and self.metric_combo.currentData():
            self.controller.submit("sources", metric=self.metric_combo.currentData())
        if index == 2:
            self.controller.submit("sessions")
        elif index == 4:
            self.submit("ask_config")

    def submit(self, name, **args):
        if not self._ready or self._closing or (name in self.pending and name != "settings"):
            return
        self.pending.add(name)
        self.notice.setText("Working… " + name.replace("_", " "))
        self.controller.submit(name, **args)

    @Slot(dict)
    def on_snapshot(self, state):
        self.state = state
        metrics = [item for item in state.get("metrics", []) if item.get("kind") != "categorical"]
        empty = not state.get("metrics")
        self.welcome.setVisible(empty)
        self._db_key = state.get("app", {}).get("db", "")
        self._preferences = state.get("device_views", {}).get(self._db_key, {})
        if not isinstance(self._preferences, dict):
            self._preferences = {}
        self._groups = self._preferences.get("groups", [])
        if not isinstance(self._groups, list):
            self._groups = []
        self.summaries.setVisible(bool(state.get("latest")))
        for index, (value, _) in enumerate(self.summary_labels):
            value.parentWidget().setVisible(index < len(state.get("latest", [])))
        for (value, source), item in zip(self.summary_labels, state.get("latest", [])):
            title = "Steps · latest interval" if item.get("metric") == "steps" else item.get("label")
            value.parentWidget().setTitle(title or "Measurement")
            value.setText(display_value(item["value"], item["unit"]))
            source.setText("{} · {}".format(item["source"], stamp(item["timestamp"]))
                           if item["source"] else "No data yet")
        names = [item["metric"] for item in metrics]
        signature = [(s["id"], s.get("last_data"), s.get("last_sync")) for s in state.get("sources", [])]
        changed = signature != self._source_signature
        self._source_signature = signature
        if names != self._metric_names:
            selected = self.metric_combo.currentData()
            self._metric_names = names
            self.metric_combo.blockSignals(True)
            self.metric_combo.clear()
            for name in names:
                self.metric_combo.addItem(metric_label(name), name)
            preferred = selected if selected in names else "heart_rate_bpm"
            self.metric_combo.setCurrentIndex(max(0, self.metric_combo.findData(preferred)))
            self.metric_combo.blockSignals(False)
            self.metric_changed()
        elif self.metric_combo.currentData() and changed:
            self.controller.submit("sources", metric=self.metric_combo.currentData())
        desktop = state.get("desktop", {})
        self.keep_running.blockSignals(True)
        self.keep_running.setChecked(desktop.get("keep_running", False))
        self.keep_running.blockSignals(False)
        self.keep_running.setEnabled(QSystemTrayIcon.isSystemTrayAvailable())
        self.appearance.setCurrentText(desktop.get("appearance", "System"))
        self.apply_appearance(desktop.get("appearance", "System"))
        self.agent_url.setText(state.get("app", {}).get("url", "") + "/mcp")
        self.render_accounts(state)
        self.jobs.clear()
        self.verify.hide()
        for job in state.get("jobs", []):
            item = QListWidgetItem("{} · {}{}".format(job["title"], job["status"],
                " · " + str(job["detail"]) if job.get("detail") else ""))
            item.setData(Qt.ItemDataRole.UserRole, job)
            self.jobs.addItem(item)
            if job["kind"] == "garmin" and job["status"] == "needs_code":
                self.verify.show()
        connect = state.get("connect", {})
        running = {job["kind"] for job in state.get("jobs", [])
                   if job["status"] in ("running", "needs_code")}
        for vendor, widget in self.provider_buttons.items():
            widget.setEnabled(bool(connect.get(vendor)) and vendor not in running)
            widget.setToolTip("A secure OS keyring and the provider's configured integration are required."
                              if not widget.isEnabled() else "")
        recovered = state.get("app", {}).get("recovered")
        suffix = f" · {recovered} interrupted recording(s) recovered" if recovered else ""
        self.footer.setText("Local data · {} source(s)".format(len(state.get("sources", []))) + suffix)
        if state.get("app", {}).get("problem"):
            self.notice.setText("Data unavailable: " + state["app"]["problem"])
        if self.nav.currentIndex() == 2:
            self.controller.submit("sessions")


    def render_accounts(self, state):
        sources = state.get("sources", [])
        self.accounts.setRowCount(len(sources))
        for row, source in enumerate(sources):
            problem = source.get("problem") or next(iter(source.get("sync_errors", {}).values()), None)
            status = "Syncing" if source.get("syncing") else "Needs attention" if problem else (
                "Enabled" if source.get("enabled") else "Disconnected")
            values = (source["name"], source["vendor"], status,
                      stamp(source.get("last_sync") or source.get("last_data")))
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if problem:
                    item.setToolTip(str(problem))
                self.accounts.setItem(row, column, item)
            actions = QWidget()
            row_layout = QHBoxLayout(actions)
            row_layout.setContentsMargins(2, 2, 2, 2)
            if source["type"] == "cloud sync" and source["enabled"]:
                sync = button("Sync", lambda checked=False, sid=source["id"]: self.submit(
                    "sync", source_id=sid), row_layout)
                sync.setEnabled(not source.get("syncing"))
                button("Disconnect", lambda checked=False, sid=source["id"], name=source["name"]:
                       self.disconnect(sid, name), row_layout)
            self.accounts.setCellWidget(row, 4, actions)
        self.accounts.resizeRowsToContents()

    @Slot(dict)
    def on_live(self, data):
        self.live_state = data
        self.last_live = time.monotonic()
        status = data.get("error") or data.get("message") or data.get("status", "off")
        self.live_status.setText("{} · {}".format(data.get("device") or "Heart-rate source", status))
        self.bpm.setText(display_value(data.get("bpm"), "bpm"))
        channels = data.get("channels")
        self.watch_status.setVisible(bool(channels))
        secondary = []
        if channels:
            strap, watch = channels["ble"], channels["http"]
            self.live_status.setText("Solid · Strap · " + (strap.get("error") or strap.get("message")
                                                           or strap["status"]))
            readings = (watch.get("session") or {}).get("n")
            count = f" · {readings} readings" if readings is not None else ""
            self.watch_status.setText("Dashed · Watch · " + (watch.get("error") or watch.get("message")
                                        or watch["status"]) + " · " + display_value(watch["bpm"], "bpm") + count)
            secondary = [(t / 1000, hr) for t, hr in watch["points"]]
        self.live_chart.set_points([(point[0] / 1000, point[1]) for point in data.get("points", [])],
                                   comparison=secondary)
        index = self.live_source.findData(data.get("source"))
        if index >= 0:
            self.live_source.setCurrentIndex(index)
        self.live_source.setEnabled(not data.get("pinned") and not data.get("session"))
        session = data.get("session")
        paused = bool(session and session.get("paused"))
        self.pause.setEnabled(bool(session) and "marker" not in self.pending)
        self.pause.setText("Resume" if paused else "Pause")
        self.lap.setEnabled(self.pause.isEnabled() and not paused)
        self.record_button.setText("Stop and save" if session else "Start recording")
        self.record_button.setEnabled(bool(session or (data.get("status") == "connected"
                                                     and data.get("logging"))) and not self._closing)
        self.recording_name.setEnabled(not session)
        if session:
            seconds = session["elapsed_s"]
            message = "Recording · {:02d}:{:02d} · {} readings · average {}".format(
                seconds // 60, seconds % 60, session["n"], display_value(session["avg"], "bpm"))
            if paused:
                message = message.replace("Recording", "Paused")
            self.session_status.setText(message + f" · {session.get('laps', 0)} laps")
            status = "Paused" if paused else "Recording"
            self.recording_indicator.setText(f"● {status} {seconds // 60:02d}:{seconds % 60:02d}")
            self.tray.setToolTip("Ticker · recording")
        else:
            self.session_status.setText("Not recording")
            self.recording_indicator.setText("")
            self.tray.setToolTip("Ticker")

    def toggle_pause(self):
        session = self.live_state.get("session") or {}
        self.submit("marker", kind="resume" if session.get("paused") else "pause")

    def name_device(self):
        did = self.primary.currentData(Qt.ItemDataRole.UserRole + 1)
        if not did:
            return
        name, ok = QInputDialog.getText(
            self, "Physical recorder",
            "Use the same name for routes from one recorder. Leave blank to remove the link.",
            text=self.primary.currentData(Qt.ItemDataRole.UserRole + 2) or "")
        if ok:
            self.submit("device_change", action="alias", device_id=did, name=name)

    def preference_key(self):
        metric = self.metric_combo.currentData()
        context = self.context.currentData()
        return metric if context == "all" else f"{metric}/{context}"

    def context_changed(self, *_):
        if self.report_tabs.currentIndex() == 1:
            # Keep the hidden trend controls in sync with the chosen context.
            if self._loaded_metric:
                self._loaded_metric = None
                self.populate_views(self._view_payload)
            else:
                self.request_series()
            return
        if self._loaded_metric and self.mode.currentData() != "source":
            saved = self._preferences.get(self.preference_key())
            if isinstance(saved, dict) and saved.get("view"):
                self._loaded_metric = None
                self.populate_views(self._view_payload)
            else:
                self.request_series()

    def metric_changed(self, *_):
        self._loaded_metric = None
        self._report_request = None
        self.report.reset("Loading readings…")
        self.explanation.clear()
        self.save_view.setEnabled(False)
        self.source.clear()
        self.trend.set_points([], empty="Loading available sources…")
        metric = self.metric_combo.currentData()
        if metric and self._ready:
            self.controller.submit("sources", metric=metric)
        elif not metric:
            self.trend.set_points([], empty="Connect a source or import data to see trends")

    def change_view(self, *_):
        mode = self.mode.currentData()
        index = self.report_tabs.currentIndex()
        daily = index == 1
        source = mode == "source"
        self.trend.setVisible(index == 0)
        self.save_chart_button.setVisible(index == 0)
        self.explanation.setVisible(index == 0)
        self.report.setVisible(index != 0)
        self.mode.setVisible(not daily)
        self.range.setVisible(not daily)
        self.source.setVisible(not daily and source)
        self.context.setVisible(daily or not source)
        self.alias_button.setVisible(not daily and not source)
        self.alias_button.setEnabled(bool(self.primary.currentData(Qt.ItemDataRole.UserRole + 1)))
        self.extra.setVisible(not daily and mode == "unified")
        self.save_view.setVisible(not daily)
        self.primary.setVisible(not daily and not source)
        self.secondary.setVisible(not daily and mode in ("unified", "compare"))
        self.request_series()

    def remember_view(self):
        metric = self.metric_combo.currentData()
        if metric and self.save_view.isEnabled():
            selection = self.series_selection()
            key = self.preference_key() if "view" in selection else metric
            self._preferences = {**self._preferences, key: selection}
            self.submit("device_change", action="preference", selection=selection)

    def series_selection(self):
        mode = self.mode.currentData()
        selection = {"metric": self.metric_combo.currentData(), "days": self.range.currentData(),
                     "source_id": self.source.currentData() if mode == "source" else None}
        if mode != "source":
            selection.update(view=mode, primary=self.primary.currentData(), context=self.context.currentData())
            if mode == "unified" and self.extra.currentData():
                selection["fallbacks"] = [self.extra.currentData()]
            if mode != "device":
                selection["secondary"] = self.secondary.currentData()
        return selection

    def request_series(self, *_):
        selection = self.series_selection()
        metric = selection["metric"]
        if not self._ready or not metric or self._loaded_metric != metric:
            return
        self._report_request = None
        if self.report_tabs.currentIndex() == 1:
            self.request_report("daily", dict(metric=metric, context=self.context.currentData()))
            return
        pair = "secondary" in selection
        valid = bool(selection["source_id"] or selection.get("primary"))
        if pair:
            valid = (metric in ("heart_rate_bpm", "steps") and selection["secondary"]
                     and selection["primary"] != selection["secondary"])
        if valid and selection.get("fallbacks"):
            valid = selection["fallbacks"][0] not in (selection["primary"], selection["secondary"])
        self.save_view.setEnabled(bool(valid))
        self.explanation.setText("")
        if not valid:
            self.report.reset("Choose distinct recorders for heart rate or steps"
                              if pair else "No readings available")
            self.trend.set_points([], empty="Choose distinct recorders for heart rate or steps"
                                  if pair else "No readings available")
            return
        if self.report_tabs.currentIndex() == 2:
            self.request_report("quality", selection)
            return
        if selection != getattr(self, "_last_selection", None):
            self.trend.set_points([], empty="Loading readings…")
        self._last_selection = selection
        self.controller.submit("series", **selection)

    def request_report(self, name, selection):
        self._report_request = (name, selection)
        self.report.reset("Loading readings…")
        self.controller.submit(name, **selection)

    def populate_views(self, payload):
        first = self._loaded_metric != payload["metric"]
        self._view_payload = payload
        saved = self._preferences.get(self.preference_key(), {}) if first else {}
        if not isinstance(saved, dict):
            saved = {}
        for combo, field, entries, key in (
                (self.source, "source_id", payload["sources"], "id"),
                (self.primary, "primary", payload.get("devices", []), "key"),
                (self.secondary, "secondary", payload.get("devices", []), "key"),
                (self.extra, "fallbacks", payload.get("devices", []), "key")):
            choice = saved.get(field) if first else combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            if combo == self.extra:
                combo.addItem("No third recorder", None)
                if isinstance(choice, list):
                    choice = next(iter(choice), None)
            for item in entries:
                combo.addItem(item["name"], item[key])
                combo.setItemData(combo.count()-1, item.get("device_id"), Qt.ItemDataRole.UserRole + 1)
                combo.setItemData(combo.count()-1, item.get("alias"), Qt.ItemDataRole.UserRole + 2)
                if item.get("last"):
                    combo.setItemData(combo.count()-1, "Last reading · " + stamp(item["last"]),
                                      Qt.ItemDataRole.ToolTipRole)
            index = combo.findData(choice)
            if index < 0 and choice is None:
                index = 1 if combo == self.secondary and combo.count() > 1 else 0
            combo.setCurrentIndex(index)
            combo.blockSignals(False)
        if first:
            default_mode = "source" if self.context.currentData() == "all" else "device"
            self.mode.setCurrentIndex(max(0, self.mode.findData(saved.get("view", default_mode))))
            if "days" in saved:
                self.range.setCurrentIndex(max(0, self.range.findData(saved["days"])))
        self._loaded_metric = payload["metric"]
        self.change_view()

    def record(self):
        self.record_button.setEnabled(False)
        if self.live_state.get("session"):
            self.submit("stop")
        else:
            self.submit("start", label=self.recording_name.text())

    def session_selected(self):
        selected = self.history.selectedItems()
        if selected:
            self._selected_session = self.history.item(selected[0].row(), 0).data(Qt.ItemDataRole.UserRole)
            self.export_button.setEnabled(False)
            self.route_button.hide()
            self.session_chart.set_points([], empty="Loading recording…")
            self.history_detail.setText("Loading recording…")
            self.update_group()
            self.controller.submit("session", session_id=self._selected_session)

    def active_group(self):
        return next((group for group in self._groups
                     if isinstance(group, list) and self._selected_session in group), None)

    def preview_route(self):
        path = None
        if not self.demo:
            path, _ = QFileDialog.getOpenFileName(self, "Choose the original FIT file", "", "FIT (*.fit *.FIT)")
            if not path:
                return
        self.submit("route", session_id=self._selected_session, path=path)

    def show_route(self, points):
        dialog = QDialog(self)
        dialog.setWindowTitle("Workout route")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        layout.addWidget(Route(points))
        layout.addWidget(label("North up · The ring marks the start and the dot marks the end."))
        layout.addWidget(label("Drawn from the FIT file on this device. Ticker does not save the coordinates."))
        dialog.resize(530, 420)
        dialog.show()

    def matches_for_selection(self, dismissed=False):
        return [m for m in self._suggestions.get(str(self._selected_session), [])
                if m["dismissed"] == dismissed]

    def update_group(self):
        group = self.active_group()
        matches = self.matches_for_selection()
        self.group_action.setVisible(bool(matches or group))
        self.restore_suggestions.setVisible(not group and bool(self.matches_for_selection(True)))
        self.group_action.setText("Ungroup recordings" if group else "Review possible matches…")
        text = ("One activity · recordings " + ", ".join(map(str, group)) if group else
                "Recordings overlap. Review them before linking." if matches else "")
        self.group_note.setText(text)
        self.group_note.setVisible(bool(text))

    def reconsider(self):
        other = [m["id"] for m in self.matches_for_selection(True)]
        if other:
            self.submit("device_change", action="reconsider", members=[self._selected_session, *other[:49]])

    def review_group(self):
        group = self.active_group()
        if group:
            self.submit("device_change", action="ungroup", leader=group[0])
            return
        current = self._selected_session
        matches = self.matches_for_selection()
        if not matches:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Review nearby recordings")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Link one matching recording or keep it separate. Both originals stay available."))
        choices = QComboBox()
        for m in matches:
            prefix = "Activity" if m["existing_activity"] else "Recording"
            detail = (f" · {m['overlap_pct']:g}% overlap · Start {m['start_offset_s']:+d} s"
                      if "overlap_pct" in m else "")
            choices.addItem(f"{prefix} #{m['id']} · {m['name']}{detail}", m)
        layout.addWidget(choices)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        link = actions.addButton("Link recordings", QDialogButtonBox.ButtonRole.AcceptRole)
        separate = actions.addButton("Keep separate", QDialogButtonBox.ButtonRole.ActionRole)
        separate.clicked.connect(lambda: dialog.done(2))
        link.clicked.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        accepted = dialog.exec()
        match = choices.currentData()
        dialog.deleteLater()
        if not accepted or current != self._selected_session or not match:
            return
        members = [current, match["id"]]
        if match["existing_activity"]:
            members.reverse()
        self.submit("device_change", action="separate" if accepted == 2 else "group", members=members)

    def render_sessions(self, payload):
        rows = [list(row) for row in payload.get("rows", [])]
        self._recorder_keys = payload.get("recorder_keys", {})
        if self._recorder_keys:
            labels = distinct_labels({self._recorder_keys[str(row[0])]: row[4] or row[3]
                                      for row in rows})
            for row in rows:
                row[4] = labels[self._recorder_keys[str(row[0])]]
        self._recordings = rows
        self._suggestions = payload.get("suggestions", {})
        if "suggestions" not in payload:
            # Readers without review metadata can still match the visible page.
            self._suggestions = {str(r[0]): [dict(id=m[0], name=m[4] or m[3],
                dismissed=False, existing_activity=False)
                for m in candidates(rows, r[0], self._recorder_keys)] for r in rows}
        potential = {tuple(sorted((int(sid), other["id"]))) for sid, entries in self._suggestions.items()
                     for other in entries if not other["dismissed"]}
        recorded = payload.get("total", len(rows))
        activities = payload.get("activity_total", recorded)
        entries = "entry" if activities == 1 else "entries"
        matches = "match" if len(potential) == 1 else "matches"
        self.history_count.setText(f"{recorded} recording{'s' if recorded != 1 else ''} · "
                                   f"{activities} {entries} after grouping · "
                                   f"{len(potential)} possible {matches} on this page")
        current = self._selected_session
        if current not in {entry[0] for entry in rows}:
            current = self._selected_session = None
            self.export_button.setEnabled(False)
            self.history.clearSelection()
        self.history.blockSignals(True)
        self.history.setRowCount(len(rows))
        for row, entry in enumerate(rows):
            group = next((g for g in self._groups if isinstance(g, list) and entry[0] in g), None)
            prefix = f"Activity #{group[0]} · " if group else ""
            if any(not m["dismissed"] for m in self._suggestions.get(str(entry[0]), [])):
                prefix = "Review · "
            values = (prefix + (entry[2] or entry[1].capitalize()), entry[4] or entry[3], stamp(entry[5]),
                      "{:g}".format(round(entry[7] or 0, 1)))
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, entry[0])
                self.history.setItem(row, column, item)
            if entry[0] == current:
                self.history.selectRow(row)
        self.history.blockSignals(False)
        self.update_group()
        if rows and current is None:
            self.history.selectRow(0)
        elif not rows:
            self.route_button.hide()
            self.history_detail.setText("No saved sessions yet. Start a recording or import health data.")
            self.session_chart.set_points([])

    def connect_provider(self, vendor):
        fields = {"oura": (("client_id", "Application client ID", False),
                           ("client_secret", "Application client secret", True)),
                  "fitbit": (), "garmin": (("email", "Email", False), ("password", "Password", True))}
        dialog = QDialog(self)
        dialog.setWindowTitle("Connect " + vendor.capitalize())
        dialog.setMinimumWidth(480)
        body = QVBoxLayout(dialog)
        descriptions = {
            "oura": "Oura sign-in and approval happen in your browser. Enter credentials from your own Oura API application below, not your Oura account password. Ticker keeps the application secret and access tokens in your OS keyring.",
            "fitbit": "Fitbit sign-in and approval happen in your browser. Ticker keeps the resulting access tokens in your OS keyring.",
            "garmin": "This is an unofficial connection, not Garmin's browser-based partner OAuth. Ticker sends your email, password and any verification code to Garmin through the community garminconnect library. It does not store your password; it keeps the resulting session in your OS keyring. If you prefer, import a Garmin data export instead.",
        }
        body.addWidget(label(descriptions[vendor]))
        if vendor == "oura":
            button("Create an Oura API application…", lambda: QDesktopServices.openUrl(
                QUrl("https://cloud.ouraring.com/user/applications")), body)
        elif vendor == "garmin":
            def import_instead():
                dialog.reject()
                QTimer.singleShot(0, self.import_file)

            button("Import a Garmin export instead…", import_instead, body)
        form = QFormLayout()
        inputs = {}
        for key, title, secret in (*fields[vendor], ("name", "Connection name", False)):
            entry = QLineEdit()
            entry.setAccessibleName(title)
            if key == "name":
                entry.setText(vendor.capitalize())
            if secret:
                entry.setEchoMode(QLineEdit.EchoMode.Password)
            form.addRow(title, entry)
            inputs[key] = entry
        body.addLayout(form)
        if vendor == "oura":
            body.addWidget(label("Registered redirect: " + self.state.get("connect", {}).get("oura_redirect", "")))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText({
            "oura": "Open Oura sign-in", "fitbit": "Open Fitbit sign-in",
            "garmin": "Use unofficial sign-in"}[vendor])
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        body.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.submit(vendor, **{key: entry.text() for key, entry in inputs.items()})
        for entry in inputs.values():
            entry.clear()
        dialog.deleteLater()

    def disconnect(self, source_id, name):
        answer = QMessageBox.question(self, "Disconnect " + name,
            "Stop syncing this account? Previously saved data will stay on this device.")
        if answer == QMessageBox.StandardButton.Yes:
            self.submit("disconnect", source_id=source_id)

    def choose_device(self):
        if self.live_state.get("session"):
            self.notice.setText("Stop and save the current recording before changing devices.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Choose Bluetooth heart-rate device")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Turn on your sensor. Only devices advertising the heart-rate service are listed."))
        combo = QComboBox()
        combo.setAccessibleName("Available heart-rate devices")
        layout.addWidget(combo)
        self._device_dialog, self._device_combo = dialog, combo
        button("Scan for devices", lambda: self.submit("scan"), layout)
        address = QLineEdit()
        address.setAccessibleName("Device address (optional)")
        address.setPlaceholderText("Or enter a known device address")
        layout.addWidget(address)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        self.submit("scan")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            chosen = address.text().strip() or combo.currentData()
            if chosen:
                self.submit("live_source", source="ble", address=chosen)
            else:
                self.notice.setText("No device selected. Scan again or enter its address.")
        self._device_dialog, self._device_combo = None, None
        dialog.deleteLater()

    def verify_garmin(self):
        for index in range(self.jobs.count()):
            item = self.jobs.item(index)
            job = item.data(Qt.ItemDataRole.UserRole)
            if job["kind"] == "garmin" and job["status"] == "needs_code":
                self.job_activated(item)
                return

    def job_activated(self, item):
        job = item.data(Qt.ItemDataRole.UserRole)
        if job.get("status") == "needs_code" and job.get("kind") == "garmin":
            code, accepted = QInputDialog.getText(self, "Garmin verification", "Enter the code Garmin sent you:")
            if accepted:
                self.submit("garmin_code", job_id=job["id"], code=code)

    def import_file(self):
        if not self._ready:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose a health export", "",
            "Health exports (*.zip *.xml *.fit);;All files (*)")
        if path:
            self.nav.setCurrentIndex(3)
            self.submit("import", path=path)

    def backup(self):
        if not self._ready:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Back up Ticker data", "ticker-backup.sqlite3",
                                             "SQLite backup (*.sqlite3)")
        if path:
            if Path(path).exists():
                self.notice.setText("Choose a new backup filename; existing files are never overwritten.")
            else:
                self.submit("backup", path=path)

    def export_session(self):
        if self._selected_session is None or not self.export_button.isEnabled():
            return
        session_id = self._selected_session
        path, _ = QFileDialog.getSaveFileName(self, "Export heart-rate trace", "recording.csv", "CSV (*.csv)")
        if path:
            self.submit("export", path=path, session_id=session_id, raw=self.raw_export.isChecked())

    def model_settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Model settings")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Use Ollama locally, or a compatible model server. Remote servers receive health-data context."))
        form = QFormLayout()
        url = QLineEdit(self._ask_config.get("url", "http://127.0.0.1:11434"))
        models = QComboBox()
        models.setEditable(True)
        models.addItems(self._ask_config.get("models", []))
        models.setCurrentText(self._ask_config.get("model", ""))
        form.addRow("Server URL", url)
        form.addRow("Model", models)
        layout.addLayout(form)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.submit("set_ask_config", url=url.text(), model=models.currentText())
        dialog.deleteLater()

    def ask(self):
        question = self.question.toPlainText().strip()
        if question:
            self.ask_button.setEnabled(False)
            self.answer.setPlainText("Answering…")
            self.submit("ask", question=question, history=self._ask_history[-3:])

    @Slot()
    def poll_tasks(self):
        if self._ask_id and "ask_status" not in self.pending:
            self.submit("ask_status", ask_id=self._ask_id)
        if self.last_live and time.monotonic() - self.last_live > 3:
            self.bpm.setText("— bpm")
            self.live_status.setText("Waiting for a fresh status update…")
            self.record_button.setEnabled(bool(self.live_state.get("session")) and not self._closing)

    @Slot(str, object)
    def on_result(self, name, payload):
        self.pending.discard(name)
        if name in ("daily", "quality"):
            if self._report_request == (name, payload["selection"]):
                if payload.get("problem"):
                    self.report.reset(payload["problem"])
                elif name == "daily":
                    self.report.daily(payload["data"])
                else:
                    self.report.quality(payload["data"])
            return
        if name not in {"sources", "series", "sessions", "session", "ask_status", "ask_config"}:
            self.notice.setText("Ready · " + name.replace("_", " ") + " completed")
        if name == "device_change" and payload.get("action") == "alias":
            self.controller.submit("sources", metric=self.metric_combo.currentData())
        if name == "route" and payload["session_id"] == self._selected_session:
            self.show_route(payload["points"])
        if name == "sources" and payload["metric"] == self.metric_combo.currentData():
            self.populate_views(payload)
        elif name == "series" and payload.get("selection") == self.series_selection():
            other = chart_points({"rows": payload.get("comparison", [])})
            self.trend.set_points(chart_points(payload), payload.get("unit"), comparison=other)
            if payload.get("mode") == "compare":
                delta = payload["mean_absolute_difference"]
                lag = payload.get("estimated_lag_s")
                detail = f" · Estimated lag {lag:+d} s" if lag is not None else ""
                if payload.get("correlation") is not None:
                    detail += f" · Correlation {payload['correlation']:.3f}"
                self.explanation.setText(
                    f"Solid · {self.primary.currentText()}   /   Dashed · {self.secondary.currentText()}"
                    f"   ·   {payload['paired']} paired   ·   Mean absolute difference "
                    f"{display_value(delta, payload['unit'])}   ·   {payload['alignment']}{detail}. "
                    "Recorders may share a sensor.")
            elif payload.get("mode") == "unified":
                total = f"   ·   {payload['total']:g} steps" if payload.get("total") is not None else ""
                if payload.get("excluded_overlaps"):
                    total += f" · Skipped {payload['excluded_overlaps']} overlapping intervals"
                if payload.get("excluded_boundary_intervals"):
                    total += " · Excluded intervals ending after this range"
                if not payload["n"]:
                    self.explanation.setText("No readings in this view" + total)
                    return
                if payload.get("mean") is not None and payload["metric"] == "heart_rate_bpm":
                    total += (f" · Mean {payload['mean']:g} bpm"
                              f" · Range {payload['minimum']:g}–{payload['maximum']:g} bpm")
                self.explanation.setText(
                    f"Primary first · {payload['alignment']}   ·   "
                    f"{payload['fallback_count']} of {payload['n']} from fallback{total}")
        elif name == "sessions":
            self.render_sessions(payload)
        elif name == "session" and payload["session"]["id"] == self._selected_session:
            session = payload["session"]
            self.route_button.setVisible(bool(payload.get("fit")))
            scope = "Recording" if payload.get("scope") == "recording" else "Source window"
            self.history_detail.setText(scope + " · {} · {} · {} → {} · {:g} min\n{}".format(
                session["label"] or session["kind"], session["source"], stamp(session["start"]),
                stamp(session["end"]) if session["end"] else "In progress", session["duration_min"],
                " · ".join("{}: {}".format(metric_label(m["metric"]), display_value(m.get("total", m["mean"]), m["unit"]))
                            for m in payload.get("metrics", []))))
            events = payload.get("events", [])
            if events:
                summary = " · ".join(f"{e['kind']} {e['elapsed_s']}s" for e in events[-8:])
                self.history_detail.setText(self.history_detail.text() + "\n" + summary)
            self.session_chart.set_points(chart_points(payload.get("heart_rate", {})))
            self.export_button.setEnabled(bool(payload.get("heart_rate")))
        elif name == "scan" and self._device_combo is not None:
            self._device_combo.clear()
            for device in payload:
                self._device_combo.addItem(device["name"], device["address"])
            if not payload:
                self.notice.setText("No compatible sensors found. Check Bluetooth permission and turn on your sensor.")
        elif name in ("oura", "fitbit") and payload.get("url"):
            if not QDesktopServices.openUrl(QUrl(payload["url"])):
                self.notice.setText("Could not open the sign-in browser. Check your default browser configuration.")
            else:
                self.notice.setText("Finish provider sign-in, then return here. Progress appears in Connections.")
        elif name in ("ask_config", "set_ask_config"):
            self._ask_config = payload
            self.model_status.setText("{} · {}".format(payload.get("model") or "Choose a model",
                "Ready" if payload.get("reachable") else payload.get("error") or "Not connected"))
        elif name == "ask":
            self._ask_id = payload["id"]
        elif name == "ask_status":
            if payload["status"] == "done":
                self.answer.setPlainText(payload["answer"])
                self._ask_history.append((payload["question"], payload["answer"]))
                self._ask_id = None
                self.ask_button.setEnabled(True)
            elif payload["status"] == "failed":
                self.answer.setPlainText(payload.get("error") or "Answering failed.")
                self._ask_id = None
                self.ask_button.setEnabled(True)
            else:
                self.answer.setPlainText("Answering…\n" + "\n".join(str(step.get("message") or step.get("kind", "Working")) for step in payload.get("steps", [])))
        elif name == "update":
            self.notice.setText(str(payload.get("message") or payload))
        elif name == "export":
            self.notice.setText("Trace exported · {} resolution".format(payload["bucket"]))
        elif name == "backup":
            self.notice.setText("Verified backup created: " + str(payload))

    @Slot(str, str)
    def on_error(self, name, message):
        self.pending.discard(name)
        self.notice.setText("{}: {}".format(name.replace("_", " ").capitalize(), message))
        if name == "device_change":
            self._preferences = self.state.get("device_views", {}).get(self._db_key, {})
        if name == "sources":
            self.trend.set_points([], empty="Could not load sources")
        if name == "session":
            self.history_detail.setText(message)
            self.session_chart.set_points([])
            self.export_button.setEnabled(False)
        if name in ("quality", "daily"):
            self.report.reset(message)
        if name == "series":
            self.save_view.setEnabled(False)
            self.trend.set_points([], empty="Could not load readings")
            self.explanation.setText(message)
        if name in ("start", "stop", "live_source") and self.live_state:
            self.on_live(self.live_state)
        if name in ("ask", "ask_status"):
            self.ask_button.setEnabled(True)
            self._ask_id = None
            self.answer.setPlainText(message)

    def change_appearance(self, _):
        appearance = self.appearance.currentText()
        self.apply_appearance(appearance)
        self.submit("settings", desktop_appearance=appearance)

    @staticmethod
    def apply_appearance(value):
        scheme = {"System": Qt.ColorScheme.Unknown, "Light": Qt.ColorScheme.Light,
                  "Dark": Qt.ColorScheme.Dark}[value]
        QApplication.styleHints().setColorScheme(scheme)

    @Slot()
    def activate(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    @Slot(QSystemTrayIcon.ActivationReason)
    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.activate()

    def closeEvent(self, event):
        if self._closing:
            if self.controller.thread.isRunning():
                event.ignore()
            else:
                event.accept()
            return
        event.ignore()
        if self.demo:
            self.request_quit(confirm=False)
            return
        can_hide = self.tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable()
        if self.keep_running.isChecked() and can_hide and not self.live_state.get("session"):
            self.hide()
            return
        box = QMessageBox(self)
        box.setWindowTitle("Close Ticker")
        box.setText("Keep recording in the background?" if self.live_state.get("session") else "Keep Ticker syncing in the background?")
        box.setInformativeText("Quit saves the recording and stops syncing. Saved data stays on this device.")
        background = box.addButton("Keep running", QMessageBox.ButtonRole.AcceptRole)
        background.setEnabled(can_hide)
        quit_button = box.addButton("Save and quit" if self.live_state.get("session") else "Quit Ticker", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is background:
            self.hide()
        elif box.clickedButton() is quit_button:
            self.request_quit(confirm=False)

    def request_quit(self, _checked=False, *, confirm=True):
        if self._closing:
            return
        if confirm and not self.demo and self.live_state.get("session"):
            answer = QMessageBox.question(self, "Stop recording and quit?", "The active recording will be saved and background syncing will stop.")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._closing = True
        self.pages.setEnabled(False)
        self.nav.setEnabled(False)
        self.notice.setText("Saving pending data and stopping Ticker…")
        self.activate()
        if self.controller.thread.isRunning():
            self.controller.shutdown()
        else:
            self.on_stopped()

    @Slot()
    def on_stopped(self):
        if self._closing:
            self.tray.hide()
            self.hide()
            QApplication.instance().quit()
        else:
            self._ready = False
            self.pages.setEnabled(False)
            self.record_button.setEnabled(False)
            self.poll.stop()
            if not self.notice.text().startswith(("Startup:", "Shutdown:")):
                self.notice.setText("Ticker has stopped. Quit and reopen the app to resume.")
