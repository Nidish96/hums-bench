"""Main application window."""
from __future__ import annotations

import copy
import os
import time
from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import QByteArray, QSettings, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QDockWidget, QFileDialog,
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressDialog, QPushButton, QTabWidget,
                               QTableWidget, QTableWidgetItem, QTextBrowser, QToolButton,
                               QVBoxLayout, QWidget)

import hums
from hums.core import registry
from hums.core.acquisition import BACKENDS
from hums.core.config import (ChannelConfig, HardwareConfig, ProjectState, SubcomponentConfig,
                              TaskGroupConfig, new_id)
from hums.core.datahub import DataHub
from hums.core.defaults import demo_project
from hums.core.engine import EngineWorker, SubResult, batch_process
from hums.core.logger import DataLogger, LogFile
from hums.core.playback import Player
from hums.core import testdata
from hums.core.status import Severity
from hums.core.trends import TrendStore
from hums.ui import theme
from hums.ui.dialogs.analysis import IndicatorDialog, ModelDialog, SubcomponentDialog
from hums.ui.dialogs.hardware import ChannelDialog, HardwareDialog, SettingsDialog
from hums.ui.dialogs.machinery import BaselineDialog, KinematicsDialog, SuggestDialog
from hums.ui.overview_tab import OverviewTab
from hums.ui.channels_tab import BatchAddDialog, ChannelSetupTab
from hums.ui.panels import EventsPanel, PlaybackBar, SimulatorPanel
from hums.ui.subcomponent_tab import SubcomponentTab
from hums.ui.test_data_tab import TestDataTab
from hums.ui.widgets.common import LogoWidget, StatusPill
from hums.ui.widgets.panel_host import DOCK_OPTIONS, DockDropController, Panel, RButton

ROOT = Path(__file__).resolve().parents[2]
PROJECT_FILTER = "HUMS project (*.hums.json *.json);;All files (*)"


class MainWindow(QMainWindow):
    sig_project = Signal(object)
    sig_rebuild = Signal(object)
    sig_reset = Signal()
    sig_acq_error = Signal(str)
    sig_acq_info = Signal(str)
    sig_engine_stop = Signal()

    def __init__(self, project_path: Optional[str] = None):
        super().__init__()
        self.setWindowTitle(hums.APP_NAME)
        self.resize(1600, 980)
        self.settings = QSettings(hums.ORG_NAME, hums.APP_NAME)
        self._layout_locked = str(self.settings.value("layout_locked", "false")).lower() == "true"
        self.hub = DataHub()
        self.trends = TrendStore()
        self.backend = None
        self.logger: Optional[DataLogger] = None
        self.player = Player(self.hub, self)
        self.log: Optional[LogFile] = None
        self.mode = "online"
        self.project_path: Optional[Path] = None
        self.dirty = False
        self.sub_tabs: Dict[str, SubcomponentTab] = {}
        self._prev_sev: Dict[tuple, Severity] = {}
        self._batch_trends = False
        self._last_results: Dict[str, SubResult] = {}
        self._plugin_errors = []
        self._eval_ms = 0.0
        self._session_t0: Optional[float] = None
        self._recorded_files = []

        # analysis engine thread
        self.engine_thread = QThread(self)
        self.engine = EngineWorker(self.hub)
        self.engine.moveToThread(self.engine_thread)
        self.engine_thread.started.connect(self.engine.start)
        self.engine.results.connect(self.on_results)
        self.engine.timing.connect(lambda ms: setattr(self, "_eval_ms", ms))
        self.sig_project.connect(self.engine.set_project)
        self.sig_rebuild.connect(self.engine.rebuild)
        self.sig_reset.connect(self.engine.reset)
        self.sig_acq_error.connect(self._acq_error)
        self.sig_acq_info.connect(self._acq_info)
        self.sig_engine_stop.connect(self.engine.stop, Qt.BlockingQueuedConnection)
        self.player.seeked.connect(self._on_seek)

        registry.load_builtins()
        self.project = ProjectState()
        self._build_ui()
        if project_path:
            self.open_project(project_path)
        else:
            self.set_project(demo_project(), None)
        self.engine_thread.start()
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._update_status)
        self._status_timer.start(1000)

    # ====================================================================== UI construction
    def _build_ui(self):
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        # header lives in a fixed top toolbar so it spans the full width above any docked panels
        from PySide6.QtWidgets import QToolBar
        self.header_bar = QToolBar("Header")
        self.header_bar.setObjectName("HeaderBar")
        self.header_bar.setMovable(False)
        self.header_bar.setFloatable(False)
        self.header_bar.toggleViewAction().setVisible(False)
        self.header_bar.setContextMenuPolicy(Qt.PreventContextMenu)
        self.header_bar.addWidget(self._build_header())
        self.addToolBar(Qt.TopToolBarArea, self.header_bar)
        self.playback = PlaybackBar(self.player)
        self.playback.open_requested.connect(self.open_log_dialog)
        self.playback.analyse_requested.connect(self.analyse_log)
        self.playback.hide()
        v.addWidget(self.playback)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tabs.setIconSize(QSize(10, 10))
        self.tabs.tabBar().tabMoved.connect(self._tab_moved)
        self.tabs.tabBar().setElideMode(Qt.ElideRight)
        self.tabs.tabBar().setUsesScrollButtons(True)
        self.tabs.tabBar().setDrawBase(False)   # the document-mode base line is misaligned with the corner widget
        corner = QWidget()
        corner.setObjectName("TabCorner")
        cl = QHBoxLayout(corner)
        cl.setContentsMargins(6, 4, 10, 4)
        self.tab_add = QToolButton()
        self.tab_add.setObjectName("TabAdd")
        self.tab_add.setText("Subcomponent")
        self.tab_add.setIcon(theme.icon("plus", theme.ACCENT_2, 14))
        self.tab_add.setIconSize(QSize(14, 14))
        self.tab_add.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.tab_add.setCursor(Qt.PointingHandCursor)
        self.tab_add.setToolTip("Add a subcomponent tab (Ctrl+T)")
        self.tab_add.clicked.connect(self.add_subcomponent)
        cl.addWidget(self.tab_add)
        self.tabs.setCornerWidget(corner, Qt.TopRightCorner)
        v.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self.overview = OverviewTab(self.project, self.trends)
        self.overview.setMinimumSize(360, 300)
        self.overview.open_sub.connect(self.open_sub_tab)
        self.overview.marker_moved.connect(self._marker_moved)
        self.overview.image_changed.connect(self._set_image)
        self.overview.add_sub_requested.connect(self.add_subcomponent)
        self.tabs.addTab(self.overview, theme.icon("layers", None, 14), "Overview")

        # docks
        self.channels_panel = ChannelSetupTab(self.project, self.hub)
        self.channels_panel.setMinimumSize(360, 300)
        self.channels_panel.add_requested.connect(self.add_channel)
        self.channels_panel.batch_requested.connect(self.add_channels_batch)
        self.channels_panel.enabled_toggled.connect(self._channel_enabled)
        self.channels_panel.group_edit_requested.connect(self.edit_group)
        self.channels_panel.channel_edited.connect(self._channel_edited)
        self.channels_panel.edit_requested.connect(self.edit_channel)
        self.channels_panel.delete_requested.connect(self.delete_channel)
        self.channels_panel.duplicate_requested.connect(self.duplicate_channel)
        self.channels_panel.hardware_requested.connect(self.edit_hardware)
        self.events_panel = EventsPanel()
        self.events_panel.jump_requested.connect(self.open_sub_tab)
        self.events_panel.unacked_changed.connect(self._unacked)
        self.sim_panel = SimulatorPanel()
        self.sim_panel.rpm.valueChanged.connect(self._sim_rpm_changed)
        self.tabs.addTab(self.channels_panel, theme.icon("wave", None, 14), "Channels")
        self.test_tab = TestDataTab(self.project, self.hub)
        self.test_tab.replay_requested.connect(self.replay_test_data)
        self.test_tab.analyse_requested.connect(lambda td: self.replay_test_data(td) and self.analyse_log())
        self.test_tab.status.connect(lambda m: self.statusBar().showMessage(m, 8000))
        from PySide6.QtWidgets import QScrollArea
        self.test_page = QScrollArea()          # wide toolbar → scroll instead of widening the window
        self.test_page.setWidgetResizable(True)
        self.test_page.setFrameShape(QFrame.NoFrame)
        self.test_page.setWidget(self.test_tab)
        self.test_page.setMinimumSize(360, 300)
        self.tabs.addTab(self.test_page, theme.icon("upload", None, 14), "Test data")
        self.setDockOptions(DOCK_OPTIONS)
        self.dock_events = self._dock("Events / alarms", self.events_panel, Qt.BottomDockWidgetArea)
        self.dock_sim = self._dock("Simulator – fault injection", self.sim_panel, Qt.RightDockWidgetArea)
        self.dock_sim.setMinimumWidth(260)
        self.dnd = DockDropController(self)        # drag panels by their header (no window moving)
        self.resizeDocks([self.dock_events], [190], Qt.Vertical)
        self._default_state = self.saveState()

        self._build_menus()
        sb = self.statusBar()
        self.st_backend = QLabel()
        self.st_rate = QLabel()
        self.st_log = QLabel()
        self.st_eval = QLabel()
        for w in (self.st_backend, self.st_rate, self.st_log):
            sb.addWidget(w)
        sb.addPermanentWidget(self.st_eval)

    def _dock(self, title, widget, area):
        # same draggable header as the panels inside tabs; object name kept for saved layouts
        d = Panel(title, title, widget, None, self)
        self.addDockWidget(area, d)
        return d

    # ------------------------------------------------------------------ layout
    def _hosts(self):
        hosts = [self.overview.host, self.channels_panel.host]
        hosts += [t.host for t in self.sub_tabs.values()]
        return hosts

    def set_layout_locked(self, locked: bool):
        self._layout_locked = locked
        for h in self._hosts():
            h.set_locked(locked)
        for d in (self.dock_events, self.dock_sim):
            d.set_locked(locked)
        self.settings.setValue("layout_locked", "true" if locked else "false")
        if hasattr(self, "lock_act") and self.lock_act.isChecked() != locked:
            self.lock_act.setChecked(locked)

    def dock_all_floating(self):
        """Bring every floating panel (main docks and panels inside tabs) back into the window."""
        n = 0
        for p in self.findChildren(Panel):
            if p.isFloating():
                p.dock_back()
                n += 1
        for d in (self.dock_events, self.dock_sim):
            if d.isHidden() and d is self.dock_events:
                d.show()
        self.statusBar().showMessage(f"Docked {n} floating panel(s)" if n else "No floating panels", 5000)

    def move_dock(self, dock, area):
        dock._native_timer.stop()
        dock.setFloating(False)
        self.removeDockWidget(dock)
        self.addDockWidget(area, dock)
        dock.show()
        def size_it():
            if area in (Qt.LeftDockWidgetArea, Qt.RightDockWidgetArea):
                self.resizeDocks([dock], [max(320, min(460, self.width() // 3))], Qt.Horizontal)
            else:
                self.resizeDocks([dock], [max(150, min(230, self.height() // 4))], Qt.Vertical)
        size_it()
        QTimer.singleShot(0, self.fit_to_screen)
        QTimer.singleShot(60, size_it)              # again once the window has settled

    def fit_to_screen(self):
        """Keep the whole window on the screen it is on (never larger than the available area)."""
        if self.isFullScreen() or self.isMaximized():
            return
        scr = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        fg = self.frameGeometry()
        dw, dh = fg.width() - self.width(), fg.height() - self.height()
        w = min(self.width(), scr.width() - dw)
        h = min(self.height(), scr.height() - dh)
        if (w, h) != (self.width(), self.height()):
            self.resize(w, h)
        fg = self.frameGeometry()
        x = min(max(fg.left(), scr.left()), scr.right() - fg.width() + 1)
        y = min(max(fg.top(), scr.top()), scr.bottom() - fg.height() + 1)
        if (x, y) != (fg.left(), fg.top()):
            self.move(x, y)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        for b in self.header.findChildren(RButton):
            b.set_compact(w < 1600)
        self.clock.setVisible(w >= 1480)
        self.subtitle.setVisible(w >= 1150)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.fit_to_screen)

    def reset_tab_layout(self):
        w = self.tabs.currentWidget()
        host = getattr(w, "host", None)
        if host is not None:
            host.reset_layout()

    def reset_all_layouts(self):
        self.dock_all_floating()
        for h in self._hosts():
            h.reset_layout()
        self.restoreState(self._default_state)

    def _collect_layouts(self):
        """Store every tab's panel arrangement in the project (called before save / tab rebuild)."""
        for sid, t in self.sub_tabs.items():
            s = self.project.subcomponent(sid)
            if s is not None:
                s.layout = t.host.layout_state()
        ui = dict(self.project.ui or {})
        ui["overview_layout"] = self.overview.host.layout_state()
        ui["channels_layout"] = self.channels_panel.host.layout_state()
        self.project.ui = ui

    def _build_header(self):
        h = QFrame()
        h.setObjectName("Header")
        h.setFixedHeight(68)
        h.setMinimumWidth(420)               # explicit: header collapses instead of widening the window
        self.header = h
        lay = QHBoxLayout(h)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(12)
        logo = LogoWidget(height=54)
        logo.setToolTip("Indian Institute of Technology Madras")
        lay.addWidget(logo)
        sep = QFrame()
        sep.setFixedWidth(1)
        sep.setObjectName("VSep")
        lay.addWidget(sep)
        col = QVBoxLayout()
        col.setSpacing(0)
        t = QLabel(hums.APP_NAME)
        t.setObjectName("AppTitle")
        from hums.ui.widgets.panel_host import ElidedLabel
        self.subtitle = ElidedLabel("Health & Usage Monitoring System")
        self.subtitle.setMinimumWidth(120)
        self.subtitle.setObjectName("AppSubtitle")
        col.addWidget(t)
        col.addWidget(self.subtitle)
        lay.addLayout(col, 1)

        wiz = RButton(theme.icon("bolt", theme.ACCENT_2), "Setup wizard")
        wiz.setToolTip("Guided setup: hardware, sensors, subcomponents, bearings & gears, indicators (Ctrl+Shift+N)")
        wiz.clicked.connect(self.run_wizard)
        lay.addWidget(wiz)
        lay.addSpacing(8)
        self.btn_online = RButton(theme.icon("activity"), "Online")
        self.btn_online.setObjectName("SegmentLeft")
        self.btn_offline = RButton(theme.icon("folder"), "Offline")
        self.btn_offline.setObjectName("SegmentRight")
        for b in (self.btn_online, self.btn_offline):
            b.setCheckable(True)
        self.btn_online.setChecked(True)
        self.btn_online.clicked.connect(lambda: self.set_mode("online"))
        self.btn_offline.clicked.connect(lambda: self.set_mode("offline"))
        seg = QHBoxLayout()
        seg.setSpacing(0)
        seg.addWidget(self.btn_online)
        seg.addWidget(self.btn_offline)
        lay.addLayout(seg)
        lay.addSpacing(8)
        self.btn_run = RButton(theme.icon("play", "#ffffff"), "Start")
        self.btn_run.setObjectName("Primary")
        self.btn_run.setMinimumWidth(110)
        self.btn_run.setToolTip("Start / stop acquisition (F5)")
        self.btn_run.clicked.connect(self.toggle_acquisition)
        lay.addWidget(self.btn_run)
        self.btn_rec = RButton(theme.icon("record", "#ff4d4f"), "Record")
        self.btn_rec.setObjectName("Record")
        self.btn_rec.setCheckable(True)
        self.btn_rec.setToolTip("Log raw data, indicators and events to HDF5 (F6)")
        self.btn_rec.toggled.connect(self.toggle_record)
        lay.addWidget(self.btn_rec)
        lay.addSpacing(8)
        rep = RButton(theme.icon("report"), "Report")
        rep.setToolTip("Generate a summary report of the test (PDF / HTML) – Ctrl+Shift+R")
        rep.clicked.connect(self.generate_report)
        lay.addWidget(rep)
        lay.addSpacing(8)
        self.asset_pill = StatusPill()
        self.asset_pill.setMinimumWidth(150)
        self.asset_pill.setFixedHeight(32)
        self.asset_pill.setToolTip("Overall asset status")
        lay.addWidget(self.asset_pill)
        self.clock = QLabel()
        self.clock.setObjectName("Clock")
        lay.addWidget(self.clock)
        self.theme_btn = QToolButton()
        self.theme_btn.setToolTip("Switch light / dark mode")
        self.theme_btn.setIconSize(QSize(18, 18))
        self.theme_btn.clicked.connect(lambda: self.set_theme("light" if theme.MODE == "dark" else "dark"))
        self._theme_btn_icon()
        lay.addWidget(self.theme_btn)
        return h

    def _build_menus(self):
        mb = self.menuBar()

        def act(menu, text, slot, shortcut=None, icon=None):
            a = QAction(theme.icon(icon) if icon else QAction().icon(), text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(slot)
            menu.addAction(a)
            return a

        m = mb.addMenu("&File")
        act(m, "Setup wizard…", self.run_wizard, "Ctrl+Shift+N", "bolt")
        act(m, "New project", self.new_project, "Ctrl+N")
        act(m, "Open project…", self.open_project_dialog, "Ctrl+O", "folder")
        self.recent_menu = m.addMenu("Open recent")
        self._fill_recent()
        act(m, "Load demo project", lambda: self._confirm_discard() and self.set_project(demo_project(), None))
        m.addSeparator()
        act(m, "Save project", self.save_project, "Ctrl+S", "save")
        act(m, "Save project as…", self.save_project_as, "Ctrl+Shift+S")
        m.addSeparator()
        act(m, "Open log (offline)…", self.open_log_dialog, "Ctrl+L", "download")
        act(m, "Import test data (TDMS / CSV / MAT…)…", self.import_test_data, "Ctrl+I", "upload")
        act(m, "Generate test report…", self.generate_report, "Ctrl+Shift+R", "report")
        m.addSeparator()
        act(m, "Quit", self.close, "Ctrl+Q")

        m = mb.addMenu("&Edit")
        act(m, "Add subcomponent…", self.add_subcomponent, "Ctrl+T", "plus")
        act(m, "Add channel…", self.add_channel, None, "wave")
        m.addSeparator()
        act(m, "Hardware & acquisition…", self.edit_hardware, None, "cpu")
        act(m, "Project settings…", self.edit_settings, "Ctrl+,", "settings")

        m = mb.addMenu("&Acquisition")
        act(m, "Start / stop", self.toggle_acquisition, "F5", "play")
        act(m, "Record on / off", lambda: self.btn_rec.toggle(), "F6", "record")

        m = mb.addMenu("&View")
        for d in (self.dock_events, self.dock_sim):
            m.addAction(d.toggleViewAction())
        pos = m.addMenu("Events panel position")
        for txt, area in (("Bottom", Qt.BottomDockWidgetArea), ("Right", Qt.RightDockWidgetArea),
                          ("Left", Qt.LeftDockWidgetArea), ("Top", Qt.TopDockWidgetArea)):
            pos.addAction(txt, lambda a=area: self.move_dock(self.dock_events, a))
        pos.addAction("Floating window", lambda: (self.dock_events.show(), self.dock_events.setFloating(True)))
        m.addSeparator()
        act(m, "Dock all floating panels", self.dock_all_floating, "Ctrl+Shift+D", "dock")
        self.lock_act = act(m, "Lock layout", lambda: self.set_layout_locked(self.lock_act.isChecked()), None, "lock")
        self.lock_act.setCheckable(True)
        act(m, "Reset layout of this tab", self.reset_tab_layout, None, "panels")
        act(m, "Reset all layouts", self.reset_all_layouts, None, "refresh")
        m.addSeparator()
        act(m, "Toggle light / dark mode", lambda: self.set_theme("light" if theme.MODE == "dark" else "dark"),
            "Ctrl+Shift+L", "sun")
        act(m, "Full screen", lambda: self.showNormal() if self.isFullScreen() else self.showFullScreen(), "F11")

        m = mb.addMenu("&Tools")
        act(m, "Plug-in browser…", self.show_plugins, None, "layers")
        act(m, "Reload plug-ins", self.reload_plugins, "Ctrl+R", "refresh")
        act(m, "New model plug-in from template…", lambda: self.new_plugin("model"), None, "brain")
        act(m, "New indicator plug-in from template…", lambda: self.new_plugin("indicator"), None, "activity")
        act(m, "Open plug-ins folder", self.open_plugins_folder, None, "folder")

        m = mb.addMenu("&Help")
        act(m, "Setup tutorial", lambda: self.show_doc("SETUP_TUTORIAL.md"), "F1", "bolt")
        act(m, "Model integration guide", lambda: self.show_doc("MODEL_INTEGRATION.md"), None, "brain")
        act(m, "Welcome screen", lambda: self.show_welcome(force=True))
        act(m, "User guide", lambda: self.show_doc("USER_GUIDE.md"))
        act(m, "About", self.about)

    # ====================================================================== project handling
    def set_project(self, project: ProjectState, path: Optional[Path]):
        self.stop_acquisition()
        self.project = project
        self.project_path = Path(path) if path else None
        self._load_plugins()
        self.overview.project = project
        self.channels_panel.project = project
        self._prev_sev.clear()
        self.trends.clear()
        self._last_results = {}
        self.overview.rebuild()
        self.channels_panel.rebuild()
        self.test_tab.set_project(project)
        self._rebuild_tabs()
        self._configure_hub_online()
        self.sig_rebuild.emit(project.clone())
        self.sig_reset.emit()
        self.dirty = False
        self._update_title()
        self.dock_sim.setVisible(project.hardware.backend == "simulated")
        self.sim_panel.rpm.blockSignals(True)
        self.sim_panel.rpm.setValue(project.hardware.sim_rpm)
        self.sim_panel.rpm.blockSignals(False)
        from hums.core.acquisition import SimulatedBackend
        SimulatedBackend.nominal_rpm = project.hardware.sim_rpm
        ui = project.ui or {}
        if ui.get("state"):
            self.restoreState(QByteArray.fromBase64(ui["state"].encode()))
            QTimer.singleShot(0, self.fit_to_screen)
        self.overview.host.restore_layout(ui.get("overview_layout", ""))
        self.channels_panel.host.restore_layout(ui.get("channels_layout", ""))
        self.set_layout_locked(getattr(self, "_layout_locked", False))
        self.overview.set_source(self._source_text())

    def changed(self, structural: bool = True):
        """Call after any edit of self.project."""
        self.dirty = True
        self._update_title()
        self.sig_project.emit(self.project.clone())

    def _update_title(self):
        name = self.project_path.name if self.project_path else "unsaved project"
        self.setWindowTitle(f"{hums.APP_NAME} — {self.project.name} [{name}]{' •' if self.dirty else ''}")
        self.subtitle.setText(f"IIT Madras  ·  Health & Usage Monitoring System  ·  {self.project.name}")

    def _confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save changes to the current project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_project()
        return r == QMessageBox.Discard

    def new_project(self):
        if not self._confirm_discard():
            return
        g = TaskGroupConfig(name="Dynamic", sample_rate=10240.0)
        p = ProjectState(name="New asset", hardware=HardwareConfig(backend="simulated", groups=[g]))
        self.set_project(p, None)

    def open_project_dialog(self):
        if not self._confirm_discard():
            return
        f, _ = QFileDialog.getOpenFileName(self, "Open project", str(ROOT / "examples"), PROJECT_FILTER)
        if f:
            self.open_project(f)

    def open_project(self, path):
        try:
            p = ProjectState.load(path)
        except Exception as exc:
            QMessageBox.critical(self, "Open project", f"Could not load {path}:\n{exc}")
            return
        self.set_project(p, Path(path))
        self._add_recent(str(path))

    def save_project(self) -> bool:
        if self.project_path is None:
            return self.save_project_as()
        self._collect_layouts()
        self.project.ui = dict(self.project.ui or {}, state=bytes(self.saveState().toBase64()).decode())
        try:
            self.project.save(self.project_path)
        except Exception as exc:
            QMessageBox.critical(self, "Save", str(exc))
            return False
        self.dirty = False
        self._update_title()
        self.statusBar().showMessage(f"Saved {self.project_path}", 4000)
        return True

    def save_project_as(self) -> bool:
        start = str(self.project_path or (ROOT / "examples" / "my_asset.hums.json"))
        f, _ = QFileDialog.getSaveFileName(self, "Save project as", start, PROJECT_FILTER)
        if not f:
            return False
        if not f.endswith(".json"):
            f += ".hums.json"
        self.project_path = Path(f)
        self._add_recent(f)
        return self.save_project()

    def _fill_recent(self):
        self.recent_menu.clear()
        files = self.settings.value("recent", []) or []
        if isinstance(files, str):
            files = [files]
        for f in files:
            self.recent_menu.addAction(f, lambda f=f: self._confirm_discard() and self.open_project(f))
        if not files:
            self.recent_menu.addAction("(empty)").setEnabled(False)

    def _add_recent(self, f):
        files = self.settings.value("recent", []) or []
        if isinstance(files, str):
            files = [files]
        files = [f] + [x for x in files if x != f]
        self.settings.setValue("recent", files[:10])
        self._fill_recent()

    # ====================================================================== plug-ins
    def _plugin_base(self):
        return self.project_path.parent if self.project_path else ROOT

    def _load_plugins(self):
        base = self._plugin_base()
        dirs = []
        for d in list(self.project.plugin_dirs) + [str(ROOT / "plugins")]:
            pth = Path(d) if Path(d).is_absolute() else base / d
            if pth.resolve() not in [x.resolve() for x in dirs]:
                dirs.append(pth)
        self._plugin_errors = registry.load_plugins([str(d) for d in dirs])
        if self._plugin_errors:
            self.statusBar().showMessage(f"{len(self._plugin_errors)} plug-in(s) failed to load – "
                                         "see Tools ▸ Plug-in browser", 8000)

    def reload_plugins(self):
        self._load_plugins()
        self.sig_rebuild.emit(self.project.clone())
        self.overview.rebuild()
        self._rebuild_tabs()
        n_i, n_m = len(registry.INDICATORS), len(registry.MODELS)
        self.statusBar().showMessage(f"Plug-ins reloaded: {n_i} indicator types, {n_m} model types"
                                     + (f", {len(self._plugin_errors)} error(s)" if self._plugin_errors else ""), 6000)

    def open_plugins_folder(self):
        d = self._plugin_base() / (self.project.plugin_dirs[0] if self.project.plugin_dirs else "plugins")
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def new_plugin(self, kind):
        tpl = ROOT / "plugins" / "templates" / f"{kind}_template.py"
        d = self._plugin_base() / (self.project.plugin_dirs[0] if self.project.plugin_dirs else "plugins")
        d.mkdir(parents=True, exist_ok=True)
        f, _ = QFileDialog.getSaveFileName(self, f"New {kind} plug-in", str(d / f"my_{kind}.py"), "Python (*.py)")
        if not f:
            return
        Path(f).write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")
        QDesktopServices.openUrl(QUrl.fromLocalFile(f))
        QMessageBox.information(self, "Plug-in created",
                                f"Created {f}.\n\nEdit it (change type_id and name!), save, then use "
                                "Tools ▸ Reload plug-ins (Ctrl+R). It will then appear in the Add model / "
                                "Add indicator dialogs.")

    def show_plugins(self):
        d = QDialog(self)
        d.setWindowTitle("Plug-in browser")
        d.resize(900, 620)
        lay = QVBoxLayout(d)
        for title, table, attr in (("Indicator types", registry.INDICATORS, "category"),
                                   ("Model types", registry.MODELS, "kind")):
            l = QLabel(title)
            l.setObjectName("SectionTitle")
            lay.addWidget(l)
            t = QTableWidget(len(table), 4)
            t.setHorizontalHeaderLabels(["Name", "type_id", attr.capitalize(), "Source"])
            t.verticalHeader().setVisible(False)
            t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            t.horizontalHeader().setStretchLastSection(True)
            for r, (tid, cls) in enumerate(sorted(table.items(), key=lambda kv: kv[1].name)):
                for c, v in enumerate([cls.name, tid, str(getattr(cls, attr, "")),
                                       registry.PLUGIN_SOURCES.get(tid, "")]):
                    it = QTableWidgetItem(v)
                    it.setToolTip(cls.description)
                    t.setItem(r, c, it)
            lay.addWidget(t, 1)
        if self._plugin_errors:
            l = QLabel(f"⚠ {len(self._plugin_errors)} plug-in file(s) failed to import")
            l.setStyleSheet(f"color:{theme.sev_color(Severity.ALARM)}; font-weight:600;")
            lay.addWidget(l)
            e = QPlainTextEdit("\n\n".join(f"{f}\n{msg}" for f, msg in self._plugin_errors))
            e.setReadOnly(True)
            lay.addWidget(e, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        rb = bb.addButton("Reload plug-ins", QDialogButtonBox.ActionRole)
        rb.clicked.connect(lambda: (self.reload_plugins(), d.accept(), self.show_plugins()))
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        d.exec()

    # ====================================================================== tabs
    def _rebuild_tabs(self):
        self._collect_layouts()
        cur = self.tabs.currentWidget()
        cur_id = cur.sub.id if isinstance(cur, SubcomponentTab) else None
        for t in self.sub_tabs.values():
            i = self.tabs.indexOf(t)
            if i >= 0:
                self.tabs.removeTab(i)
            t._timer.stop()
            t.deleteLater()
        self.sub_tabs.clear()
        for s in self.project.subcomponents:
            self._add_tab(s)
        if cur_id in self.sub_tabs:
            self.tabs.setCurrentWidget(self.sub_tabs[cur_id])

    def _add_tab(self, s: SubcomponentConfig):
        t = SubcomponentTab(self.project, s, self.hub, self.trends)
        t.request_edit.connect(self.edit_subcomponent)
        t.request_add_indicator.connect(lambda sid: self.edit_indicator(sid, None))
        t.request_edit_indicator.connect(self.edit_indicator)
        t.request_delete_indicator.connect(self.delete_indicator)
        t.request_duplicate_indicator.connect(self.duplicate_indicator)
        t.request_add_model.connect(lambda sid: self.edit_model(sid, None))
        t.request_edit_model.connect(self.edit_model)
        t.request_delete_model.connect(self.delete_model)
        t.plot_config_changed.connect(lambda: self.changed(False))
        t.request_kinematics.connect(self.edit_kinematics)
        t.request_suggest.connect(self.suggest_indicators)
        t.request_baseline.connect(self.baseline_thresholds)
        self.tabs.addTab(t, theme.dot_icon(theme.sev_color(Severity.UNKNOWN), 8), s.name.replace("&", "&&"))
        self.sub_tabs[s.id] = t
        t.host.restore_layout(s.layout)
        if not s.image:
            t.pic_dock.hide()
        t.host.set_locked(getattr(self, "_layout_locked", False))
        tb = self.tabs.tabBar()
        btn = QToolButton()
        btn.setIcon(theme.icon("settings", theme.MUTED, 12))
        btn.setIconSize(QSize(12, 12))
        btn.setToolTip(f"Configure / remove {s.name}")
        btn.setStyleSheet("QToolButton { border: none; padding: 0 2px; }")
        btn.clicked.connect(lambda _=False, sid=s.id: self._tab_menu(sid, btn))
        tb.setTabButton(self.tabs.indexOf(t), tb.ButtonPosition.RightSide, btn)

    def _tab_menu(self, sid, btn):
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addAction(theme.icon("edit"), "Configure…", lambda: self.edit_subcomponent(sid))
        m.addAction(theme.icon("layers"), "Duplicate", lambda: self.duplicate_subcomponent(sid))
        m.addAction(theme.icon("trash"), "Remove", lambda: self.delete_subcomponent(sid))
        m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _tab_moved(self, *_):
        order = [self.tabs.widget(i).sub.id for i in range(self.tabs.count())
                 if isinstance(self.tabs.widget(i), SubcomponentTab)]
        self.project.subcomponents.sort(key=lambda s: order.index(s.id) if s.id in order else 0)
        self.overview.rebuild()
        self.changed(False)

    def open_sub_tab(self, sid):
        if sid in self.sub_tabs:
            self.tabs.setCurrentWidget(self.sub_tabs[sid])

    def _refresh_sub(self, sid):
        if sid in self.sub_tabs:
            self.sub_tabs[sid].rebuild()
        self.overview.rebuild()
        if self._last_results:
            self.overview.update_results(self._last_results)

    # ====================================================================== editing: subcomponents
    def add_subcomponent(self):
        d = SubcomponentDialog(self.project, None, self)
        if d.exec() != QDialog.Accepted:
            return
        s = d.result_cfg
        from hums.ui.theme import PLOT_COLORS
        if s.color == "#2f9e8f":
            s.color = PLOT_COLORS[len(self.project.subcomponents) % len(PLOT_COLORS)]
        n = len(self.project.subcomponents)
        s.marker_pos = [0.15 + 0.17 * (n % 5), 0.8 if n >= 5 else 0.85]
        self.project.subcomponents.append(s)
        self._add_tab(s)
        self.overview.rebuild()
        self.changed()
        self.open_sub_tab(s.id)

    def edit_subcomponent(self, sid):
        s = self.project.subcomponent(sid)
        d = SubcomponentDialog(self.project, s, self)
        if d.exec() != QDialog.Accepted:
            return
        i = self.project.subcomponents.index(s)
        self.project.subcomponents[i] = d.result_cfg
        t = self.sub_tabs[sid]
        t.sub = d.result_cfg
        self.tabs.setTabText(self.tabs.indexOf(t), d.result_cfg.name.replace("&", "&&"))
        self._refresh_sub(sid)
        self.changed()

    def duplicate_subcomponent(self, sid):
        s = copy.deepcopy(self.project.subcomponent(sid))
        s.id = new_id("sub_")
        s.name += " (copy)"
        for i in s.indicators:
            i.id = new_id("ind_")
            i.params.pop("__state__", None)
        for m in s.models:
            m.id = new_id("mdl_")
        s.marker_pos = [min(s.marker_pos[0] + 0.05, 1), min(s.marker_pos[1] + 0.05, 1)]
        self.project.subcomponents.append(s)
        self._add_tab(s)
        self.overview.rebuild()
        self.changed()

    def delete_subcomponent(self, sid):
        s = self.project.subcomponent(sid)
        if QMessageBox.question(self, "Remove", f"Remove subcomponent “{s.name}” and all its indicators/models?") != QMessageBox.Yes:
            return
        self.project.subcomponents.remove(s)
        t = self.sub_tabs.pop(sid)
        self.tabs.removeTab(self.tabs.indexOf(t))
        t._timer.stop()
        t.deleteLater()
        self.overview.rebuild()
        self.changed()

    # ====================================================================== wizard / kinematics / suggestions
    def run_wizard(self):
        from hums.ui.wizard import SetupWizard
        if not self._confirm_discard():
            return
        d = self.project_path.parent if self.project_path else ROOT / "examples"
        w = SetupWizard(self.project, d, self)
        if w.exec() != QDialog.Accepted:
            return
        path = w.save_path
        self.set_project(w.project, None)
        if path:
            self.project_path = Path(path)
            self.save_project()
            self._add_recent(path)
        else:
            self.dirty = True
            self._update_title()
        self.tabs.setCurrentWidget(self.overview)
        if w.start_now and self.mode == "online":
            self.start_acquisition()

    def show_welcome(self, force=False):
        from hums.ui.wizard import WelcomeDialog
        if not force and str(self.settings.value("show_welcome", "true")).lower() != "true":
            return
        d = WelcomeDialog(self)
        d.exec()
        self.settings.setValue("show_welcome", "true" if d.show_again.isChecked() else "false")
        if d.choice == "wizard":
            self.run_wizard()
        elif d.choice == "demo":
            self.start_acquisition()
        elif d.choice == "open":
            self.open_project_dialog()
        elif d.choice == "tutorial":
            self.show_doc("SETUP_TUTORIAL.md")

    def _speed_now(self, sub):
        if sub.speed_channel and self.hub.has(sub.speed_channel):
            v = self.hub.last_value(sub.speed_channel)
            if v == v and v > 0:
                return v
        return self.project.reference_rpm(sub, 3000.0)

    def edit_kinematics(self, sid):
        s = self.project.subcomponent(sid)
        d = KinematicsDialog(s, self._speed_now(s), self)
        if d.exec() != QDialog.Accepted:
            return
        s.bearings, s.gears = d.sub.bearings, d.sub.gears
        self._refresh_sub(sid)
        self.changed()
        if (s.bearings or s.gears) and not any(i.type_id in ("bearing_defect", "gear_ser", "gear_mesh_amplitude")
                                               for i in s.indicators):
            if QMessageBox.question(self, "Indicators", "Add suggested bearing / gear indicators for these components now?") \
                    == QMessageBox.Yes:
                self.suggest_indicators(sid)

    def suggest_indicators(self, sid):
        s = self.project.subcomponent(sid)
        d = SuggestDialog(self.project, s, self)
        if d.exec() != QDialog.Accepted:
            return
        labels = {i.label for i in s.indicators}
        for c in d.chosen():
            c = copy.deepcopy(c)
            c.id = new_id("ind_")
            base, k = c.label, 2
            while c.label in labels:
                c.label = f"{base} ({k})"
                k += 1
            labels.add(c.label)
            s.indicators.append(c)
        self._refresh_sub(sid)
        self.changed()

    def baseline_thresholds(self, sid):
        s = self.project.subcomponent(sid)
        d = BaselineDialog(s, self.trends, self)
        if d.exec() != QDialog.Accepted:
            return
        n = d.apply()
        self._refresh_sub(sid)
        self.changed()
        self.statusBar().showMessage(f"Thresholds set for {n} indicator(s) of {s.name}", 6000)

    # ====================================================================== theme / report
    def _theme_btn_icon(self):
        dark = theme.MODE == "dark"
        self.theme_btn.setIcon(theme.icon("sun" if dark else "moon"))
        self.theme_btn.setToolTip("Switch to light mode" if dark else "Switch to dark mode")

    def set_theme(self, mode: str):
        if mode == theme.MODE:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.setUpdatesEnabled(False)           # one repaint at the end, never a half-drawn frame
        try:
            old = dict(theme.PALETTES[theme.MODE])
            theme.set_mode(mode)
            theme.apply_runtime(self)           # window-scoped stylesheet: ~5x faster than app-wide
            theme.refresh_icons(self, old)
            theme.restyle_plots(self)
            self.overview.restyle()
            self.channels_panel.rebuild()
            self.test_tab.restyle()
            for t in self.sub_tabs.values():    # restyle tabs in place instead of rebuilding them
                t.restyle()
            self._theme_btn_icon()
            if self.backend is not None:
                self.btn_run.setIcon(theme.icon("stop", theme.DANGER_TEXT))
            if self._last_results:
                self._display(self._last_results)
            self.settings.setValue("theme", mode)
        finally:
            self.setUpdatesEnabled(True)
            QApplication.restoreOverrideCursor()
            self.update()

    def report_source_text(self) -> str:
        if self.mode == "offline" and self.log:
            kind = "Imported test data" if isinstance(self.log, testdata.ImportedLog) else "Log file"
            return f"{kind} {self.log.path.name}" + (" (whole-file analysis)" if self._batch_trends else " (playback)")
        src = {"simulated": "Simulator", "nidaqmx": "NI-DAQmx"}.get(self.project.hardware.backend, "?")
        rec = f"; recorded to {', '.join(self._recorded_files[-3:])}" if self._recorded_files else ""
        return f"{src} live acquisition{rec}"

    def generate_report(self):
        from hums.ui.report_dialog import ReportDialog
        tr = self.trends.time_range()
        if tr is None:
            QMessageBox.information(self, "Report", "There is no test data yet. Run acquisition (online) or open a "
                                    "log and analyse it (offline) first.")
            return
        t0 = max(self._session_t0 or tr[0], tr[0]) if self.mode == "online" else tr[0]
        d = self.project_path.parent if self.project_path else ROOT
        rep_dir = d / "reports"
        offline = self.mode == "offline" and self.log is not None
        dlg = ReportDialog(self, t0, tr[1], rep_dir, analyse_cb=self.analyse_log if offline else None,
                           offline_unanalysed=offline and not self._batch_trends)
        if dlg.exec() == QDialog.Accepted and dlg.outputs:
            self.statusBar().showMessage("Report written: " + ", ".join(str(o) for o in dlg.outputs), 10000)

    def _sim_rpm_changed(self, v):
        self.project.hardware.sim_rpm = v
        self.dirty = True
        self._update_title()

    def _marker_moved(self, sid, x, y):
        s = self.project.subcomponent(sid)
        if s:
            s.marker_pos = [round(x, 4), round(y, 4)]
            self.dirty = True
            self._update_title()

    def _set_image(self, path):
        try:
            rel = os.path.relpath(path, self._plugin_base())
            path = rel if not rel.startswith("..") else path
        except ValueError:
            pass
        self.project.asset_image = path
        self.overview.view.set_image(str(self._plugin_base() / path) if not os.path.isabs(path) else path)
        self.changed(False)

    # ====================================================================== editing: indicators / models
    def edit_indicator(self, sid, iid):
        s = self.project.subcomponent(sid)
        cfg = next((i for i in s.indicators if i.id == iid), None) if iid else None
        d = IndicatorDialog(self.project, s, cfg, self.hub, self)
        if d.exec() != QDialog.Accepted:
            return
        new = d.result_cfg
        if cfg:
            old_label = cfg.label
            s.indicators[s.indicators.index(cfg)] = new
            if old_label != new.label:
                for m in s.models:
                    m.features = [new.label if f == old_label else f for f in m.features]
        else:
            s.indicators.append(new)
        self._refresh_sub(sid)
        self.changed()

    def duplicate_indicator(self, sid, iid):
        s = self.project.subcomponent(sid)
        ic = copy.deepcopy(next(i for i in s.indicators if i.id == iid))
        ic.id = new_id("ind_")
        ic.params.pop("__state__", None)
        base, k = ic.label, 2
        while any(i.label == ic.label for i in s.indicators):
            ic.label = f"{base} ({k})"
            k += 1
        s.indicators.append(ic)
        self._refresh_sub(sid)
        self.changed()

    def delete_indicator(self, sid, iid):
        s = self.project.subcomponent(sid)
        ic = next(i for i in s.indicators if i.id == iid)
        if QMessageBox.question(self, "Remove indicator", f"Remove “{ic.label}”?") != QMessageBox.Yes:
            return
        s.indicators.remove(ic)
        self._refresh_sub(sid)
        self.changed()

    def edit_model(self, sid, mid):
        s = self.project.subcomponent(sid)
        if not registry.MODELS:
            QMessageBox.information(self, "Models", "No model plug-ins are registered.")
            return
        cfg = next((m for m in s.models if m.id == mid), None) if mid else None
        d = ModelDialog(self.project, s, cfg, self)
        if d.exec() != QDialog.Accepted:
            return
        if cfg:
            s.models[s.models.index(cfg)] = d.result_cfg
        else:
            s.models.append(d.result_cfg)
        self._refresh_sub(sid)
        self.changed()

    def delete_model(self, sid, mid):
        s = self.project.subcomponent(sid)
        m = next(x for x in s.models if x.id == mid)
        if QMessageBox.question(self, "Remove model", f"Remove “{m.label}”?") != QMessageBox.Yes:
            return
        s.models.remove(m)
        self._refresh_sub(sid)
        self.changed()

    # ====================================================================== editing: channels / hardware
    def _hardware_changed(self):
        was_running = self.backend is not None
        if was_running:
            self.stop_acquisition()
        self.channels_panel.rebuild()
        for t in self.sub_tabs.values():
            t.rebuild()
        if self.mode == "online":
            self._configure_hub_online()
        self.changed()
        if was_running:
            self.start_acquisition()

    def add_channels_batch(self):
        from hums.core.config import ChannelConfig
        from hums.core.recommend import apply_preset, module_prefix, next_physical, preferred_group
        p = self.project
        if not p.hardware.groups:
            QMessageBox.information(self, "Channels", "Create a task group first (Hardware & task groups).")
            self.edit_hardware()
            if not p.hardware.groups:
                return
        d = BatchAddDialog(p, self)
        if d.exec() != QDialog.Accepted:
            return
        preset, prefix = d.preset.currentText(), d.prefix.text().strip() or "CH"
        existing = [c.physical_channel for c in p.channels]
        k = 1
        for _ in range(d.count.value()):
            while p.channel(f"{prefix}_{k}"):
                k += 1
            ch = ChannelConfig(name=f"{prefix}_{k}")
            apply_preset(ch, preset)
            t = d.template                  # calibration entered in the dialog applies to the whole batch
            for attr in ("units", "sensitivity", "scale", "offset", "tc_type", "rtd_type", "rtd_wires"):
                setattr(ch, attr, getattr(t, attr))
            ch.group_id = d.group.currentData() or preferred_group(p, preset)
            ch.physical_channel = next_physical(existing, [], module_prefix(p, ch.group_id))
            existing.append(ch.physical_channel)
            p.channels.append(ch)
        self._hardware_changed()

    def _channel_enabled(self, cid, on):
        ch = next((c for c in self.project.channels if c.id == cid), None)
        if ch is not None and ch.enabled != on:
            ch.enabled = on
            QTimer.singleShot(0, self._hardware_changed)   # not inside the table's own signal

    def add_channel(self):
        if not self.project.hardware.groups:
            QMessageBox.information(self, "Channels", "Create a task group first (Hardware…).")
            self.edit_hardware()
            if not self.project.hardware.groups:
                return
        d = ChannelDialog(self.project, None, self)
        if d.exec() == QDialog.Accepted:
            self.project.channels.append(d.result_cfg)
            self._hardware_changed()

    def edit_channel(self, cid):
        ch = next((c for c in self.project.channels if c.id == cid), None)
        if ch is None:
            return
        d = ChannelDialog(self.project, ch, self)
        if d.exec() == QDialog.Accepted:
            new = d.result_cfg
            if new.name != ch.name:
                self.project.rename_channel(ch.name, new.name)
            self.project.channels[self.project.channels.index(ch)] = new
            self._hardware_changed()

    def duplicate_channel(self, cid):
        ch = copy.deepcopy(next(c for c in self.project.channels if c.id == cid))
        ch.id = new_id("ch_")
        base, k = ch.name, 2
        while self.project.channel(ch.name):
            ch.name = f"{base}_{k}"
            k += 1
        self.project.channels.append(ch)
        self._hardware_changed()

    def delete_channel(self, cid):
        ch = next(c for c in self.project.channels if c.id == cid)
        used = [f"{s.name}/{i.label}" for s in self.project.subcomponents for i in s.indicators if ch.name in i.channels]
        msg = f"Delete channel “{ch.name}”?"
        if used:
            msg += f"\n\nIt is used by {len(used)} indicator(s): " + ", ".join(used[:5])
        if QMessageBox.question(self, "Delete channel", msg) != QMessageBox.Yes:
            return
        self.project.channels.remove(ch)
        for s in self.project.subcomponents:
            s.channels = [c for c in s.channels if c != ch.name]
            s.plot.channels = [c for c in s.plot.channels if c != ch.name]
        self._hardware_changed()

    def edit_hardware(self):
        d = HardwareDialog(self.project, self)
        if d.exec() != QDialog.Accepted:
            return
        backend, groups, sim_rpm = d.result
        self.project.hardware.backend = backend
        self.project.hardware.groups = groups
        if sim_rpm != self.project.hardware.sim_rpm:
            self.sim_panel.rpm.setValue(sim_rpm)        # updates project + simulator
        ids = {g.id for g in groups}
        for c in self.project.channels:
            if c.group_id not in ids:
                c.group_id = ""
        self.dock_sim.setVisible(backend == "simulated")
        self.overview.set_source(self._source_text())
        self._hardware_changed()

    def edit_group(self, gid):
        from hums.ui.dialogs.hardware import TaskGroupDialog
        g = self.project.group(gid) if gid else None
        d = TaskGroupDialog(self.project, g, self)
        if d.exec() != QDialog.Accepted:
            return
        groups = self.project.hardware.groups
        if d.delete_requested and g is not None:
            groups.remove(g)
            for c in self.project.channels:
                if c.group_id == g.id:
                    c.group_id = ""
        elif g is not None:
            groups[groups.index(g)] = d.result_cfg
        else:
            groups.append(d.result_cfg)
        self._hardware_changed()

    def _channel_edited(self, cid):
        # inline edit in the Channels tab: apply after the editor has finished (not inside its signal)
        QTimer.singleShot(0, self._hardware_changed)

    def _acq_info(self, msg):
        self.statusBar().showMessage(msg, 15000)
        self.events_panel.add(dict(t=time.time(), sub_id="", sub="Acquisition", source="DAQmx",
                                   severity=Severity.WARNING, prev=None, value=None, unit="", message=msg))

    def edit_settings(self):
        d = SettingsDialog(self.project, self)
        if d.exec() == QDialog.Accepted:
            d.apply()
            self.overview.asset_title.setText(self.project.name)
            self.changed()

    # ====================================================================== acquisition (online)
    def _configure_hub_online(self):
        p = self.project
        self.hub.configure([(g.id, g.name, g.sample_rate, [c.name for c in p.channels_in_group(g.id)], g.buffer_s)
                            for g in p.hardware.groups])

    def _source_text(self):
        if self.mode == "offline":
            if isinstance(self.log, testdata.ImportedLog):
                return f"Test data · {self.log.path.name}"
            return f"Log · {self.log.path.name}" if self.log else "Offline"
        return {"simulated": "Simulator", "nidaqmx": "NI-DAQmx"}.get(self.project.hardware.backend, "?")

    def toggle_acquisition(self):
        if self.mode == "offline":
            if self.player.log:
                self.player.stop() if self.player.playing else self.player.play()
            return
        self.stop_acquisition() if self.backend else self.start_acquisition()

    def start_acquisition(self):
        if self.mode != "online" or self.backend is not None:
            return
        if not any(self.project.channels_in_group(g.id) for g in self.project.hardware.groups):
            QMessageBox.information(self, "Acquisition", "No enabled channels assigned to a task group.")
            return
        self._configure_hub_online()
        cls = BACKENDS[self.project.hardware.backend]
        self.backend = cls(self.project.clone(), self.hub, on_error=self.sig_acq_error.emit,
                           on_info=self.sig_acq_info.emit)
        self.sig_reset.emit()
        self._session_t0 = time.time()
        self.backend.start()
        self.btn_run.setText("Stop")
        self.btn_run.setIcon(theme.icon("stop", theme.DANGER_TEXT))
        self.btn_run.setObjectName("Danger")
        self.btn_run.style().unpolish(self.btn_run); self.btn_run.style().polish(self.btn_run)
        self.overview.set_source(self._source_text() + " ● live", theme.sev_color(Severity.NORMAL))

    def stop_acquisition(self):
        if self.btn_rec.isChecked():
            self.btn_rec.setChecked(False)
        if self.backend is not None:
            self.backend.stop()
            self.backend = None
        self.btn_run.setText("Start" if self.mode == "online" else "Play")
        self.btn_run.setIcon(theme.icon("play", "#ffffff"))
        self.btn_run.setObjectName("Primary")
        self.btn_run.style().unpolish(self.btn_run); self.btn_run.style().polish(self.btn_run)
        if hasattr(self, "overview"):
            self.overview.set_source(self._source_text())

    def _acq_error(self, msg):
        self.stop_acquisition()
        QMessageBox.critical(self, "Acquisition error", msg)

    def toggle_record(self, on):
        if on:
            if self.backend is None:
                self.start_acquisition()
                if self.backend is None:
                    self.btn_rec.setChecked(False)
                    return
            log_dir = Path(self.project.logging.directory)
            if not log_dir.is_absolute():
                log_dir = self._plugin_base() / log_dir
            p = self.project.clone()
            p.logging.directory = str(log_dir)
            self.logger = DataLogger(p, self.hub)
            path = self.logger.start()
            if self.logger.error:
                QMessageBox.critical(self, "Logging", self.logger.error)
                self.logger = None
                self.btn_rec.setChecked(False)
                return
            self.statusBar().showMessage(f"Recording to {path}", 5000)
            if path:
                self._recorded_files.append(Path(path).name)
        else:
            if self.logger:
                self.logger.stop()
                self.statusBar().showMessage(f"Saved {self.logger.current_path}", 6000)
            self.logger = None

    # ====================================================================== offline mode
    def set_mode(self, mode, prompt: bool = True):
        self.btn_online.setChecked(mode == "online")
        self.btn_offline.setChecked(mode == "offline")
        if mode == self.mode:
            return
        self.stop_acquisition()
        self.player.stop()
        self.mode = mode
        self.playback.setVisible(mode == "offline")
        self.btn_rec.setVisible(mode == "online")
        self.trends.clear()
        self._prev_sev.clear()
        self.sig_reset.emit()
        if mode == "online":
            if self.log:
                self.log.close()
                self.log = None
            self._batch_trends = False
            self._configure_hub_online()
            self.btn_run.setText("Start")
        else:
            self.hub.configure([])
            self.btn_run.setText("Play")
            if self.log is None and prompt:
                QTimer.singleShot(50, self.open_log_dialog)
        self.overview.set_source(self._source_text())

    def open_log_dialog(self):
        d = self._plugin_base() / self.project.logging.directory
        f, _ = QFileDialog.getOpenFileName(
            self, "Open log or test data", str(d),
            "HUMS logs and test data (*.h5 *.hdf5 *.tdms *.csv *.txt *.tsv *.dat *.mat *.npz *.wav);;"
            "HUMS logs (*.h5 *.hdf5);;" + testdata.FILE_FILTER)
        if f:
            self.open_log(f)

    def import_test_data(self):
        """File ▸ Import test data: load into the Test data tab (time / frequency views)."""
        self.tabs.setCurrentWidget(self.test_page)
        self.test_tab.load_dialog()

    def replay_test_data(self, td) -> bool:
        """Play imported test data through offline mode – same path as a recorded log."""
        try:
            speed = sorted({s.speed_channel for s in self.project.subcomponents if s.speed_channel})
            log = testdata.ImportedLog(td, speed)
        except Exception as exc:
            QMessageBox.critical(self, "Replay test data", str(exc))
            return False
        if not log.groups:
            QMessageBox.information(self, "Replay test data", "No channels selected for replay.")
            return False
        if self.mode != "offline":
            self.set_mode("offline", prompt=False)
        self._use_log(log)
        needed = {ch for s in self.project.subcomponents for ch in s.channels}
        missing = sorted(needed - set(log.channels()))
        msg = f"Replaying {Path(td.path).name}: {len(log.channels())} channels"
        if missing:
            msg += f" · {len(missing)} project channel(s) not in the file: {', '.join(missing[:4])}" + ("…" if len(missing) > 4 else "")
        self.statusBar().showMessage(msg, 12000)
        self.player.play()
        return True

    def open_log(self, path):
        if Path(path).suffix.lower() not in (".h5", ".hdf5") or not self._is_hums_log(path):
            # any other measurement file: import it, auto-map it to the project channels and replay
            self.tabs.setCurrentWidget(self.test_page)
            td = self.test_tab.load(path)
            if td is not None:
                self.replay_test_data(td)
            return
        if self.mode != "offline":
            self.set_mode("offline", prompt=False)
        try:
            log = LogFile(path)
        except Exception as exc:
            QMessageBox.critical(self, "Open log", f"Not a HUMS log: {exc}")
            return
        emb = log.project()
        if emb is not None:
            missing = [c for c in {ch for s in self.project.subcomponents for ch in s.channels} if c not in log.channels()]
            if missing or not self.project.subcomponents:
                r = QMessageBox.question(
                    self, "Log configuration",
                    f"This log was recorded with project “{emb.name}”. "
                    + (f"{len(missing)} channel(s) of the current project are not in the log. " if missing else "")
                    + "\n\nLoad the project configuration stored in the log?")
                if r == QMessageBox.Yes and self._confirm_discard():
                    self.set_project(emb, None)
                    self.mode = "online"     # set_project resets; switch back
                    self.set_mode("offline", prompt=False)
        self._use_log(log)

    @staticmethod
    def _is_hums_log(path) -> bool:
        try:
            import h5py
            with h5py.File(path, "r") as f:
                return "groups" in f
        except Exception:
            return False

    def _use_log(self, log):
        """Make ``log`` (a LogFile or an ImportedLog) the offline data source."""
        self.player.stop()
        if self.log and self.log is not log:
            self.log.close()
        self.log = log
        self._batch_trends = False
        self.trends.clear()
        self._prev_sev.clear()
        buf = max([g.buffer_s for g in self.project.hardware.groups] + [20.0])
        self.player.open(log, buffer_s=buf)
        self._session_t0 = log.t_start
        self.sig_reset.emit()
        self.playback.set_file(f"{log.path.name}  ·  {log.duration:.1f} s  ·  {len(log.channels())} ch")
        self.overview.set_source(self._source_text())

    def _on_seek(self):
        self.sig_reset.emit()
        if not self._batch_trends:
            self.trends.clear()

    def analyse_log(self):
        if not self.log:
            self.open_log_dialog()
            if not self.log:
                return
        step = max(self.project.eval_interval_s, self.log.duration / 4000.0)
        dlg = QProgressDialog("Analysing log…", "Cancel", 0, 1000, self)
        dlg.setWindowTitle("Batch analysis")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        self.player.stop()

        class Worker(QThread):
            progress = Signal(int)

            def __init__(s, project, log):
                super().__init__()
                s.project, s.log, s.out, s.err, s.cancel = project, log, [], None, False

            def run(s):
                try:
                    lf = s.log.reopen()          # own h5 handle for thread safety
                    s.out = batch_process(s.project, lf, step, lambda f: s.progress.emit(int(f * 1000)),
                                          lambda: s.cancel)
                    if lf is not s.log:
                        lf.close()
                except Exception as exc:
                    s.err = exc

        w = Worker(self.project.clone(), self.log)
        w.progress.connect(dlg.setValue)
        dlg.canceled.connect(lambda: setattr(w, "cancel", True))
        w.start()
        while w.isRunning():
            QApplication.processEvents()
            w.wait(30)
        dlg.close()
        if w.err:
            QMessageBox.critical(self, "Batch analysis", str(w.err))
            return
        self.trends.clear()
        self._prev_sev.clear()
        self._batch_trends = True
        for res in w.out:
            self._ingest(res, from_batch=True)
        if w.out:
            self._display(w.out[-1])
        self.statusBar().showMessage(f"Analysed {len(w.out)} windows over {self.log.duration:.1f} s", 6000)

    # ====================================================================== results
    def on_results(self, results: Dict[str, SubResult]):
        if self.mode == "offline" and self._batch_trends:
            self._display(results)       # keep full-file trends; don't append
            return
        self._ingest(results)
        self._display(results)

    def _ingest(self, results, from_batch=False):
        for sid, r in results.items():
            s = self.project.subcomponent(sid)
            for ir in r.indicators:
                self.trends.add(sid, ir.id, r.t, ir.value)
                if ir.state and s and not from_batch and self.mode == "online":
                    cfg = next((i for i in s.indicators if i.id == ir.id), None)
                    if cfg is not None:
                        cfg.params["__state__"] = ir.state
                if self.logger:
                    self.logger.log_indicator(r.name, ir.label, r.t, ir.value)
                self._check_event(r, ir.id, ir.label, ir.severity, ir.value, ir.unit, ir.message)
            for mr in r.models:
                if mr.fresh:
                    self.trends.add(sid, "model:" + mr.id, r.t, mr.value)
                    if self.logger:
                        self.logger.log_indicator(r.name, "model:" + mr.label, r.t, mr.value)
                self._check_event(r, "model:" + mr.id, mr.label, mr.severity, mr.value, mr.unit, mr.message)

    def _check_event(self, r, key, label, sev, value, unit, message):
        k = (r.id, key)
        prev = self._prev_sev.get(k)
        if sev == Severity.UNKNOWN or sev == prev:
            return
        self._prev_sev[k] = sev
        if prev is None and sev == Severity.NORMAL:
            return
        ev = dict(t=r.t, sub_id=r.id, sub=r.name, source=label, severity=sev, prev=prev,
                  value=value, unit=unit, message=message)
        self.events_panel.add(dict(ev))
        if self.logger:
            ev2 = dict(ev, severity=sev.label, prev=prev.label if prev else None)
            self.logger.log_event(ev2)

    def _display(self, results):
        self._last_results = results
        self.overview.update_results(results)
        sevs = [r.severity for r in results.values() if r.severity != Severity.UNKNOWN]
        worst = Severity.worst(sevs) if sevs else Severity.UNKNOWN
        self.asset_pill.set(worst, "Asset " + worst.label)
        for sid, r in results.items():
            t = self.sub_tabs.get(sid)
            if t:
                t.update_results(r)
                self.tabs.setTabIcon(self.tabs.indexOf(t), theme.dot_icon(theme.sev_color(r.severity), 8))

    def _unacked(self, n):
        self.dock_events.setWindowTitle(f"Events / alarms ({n} new)" if n else "Events / alarms")

    # ====================================================================== status / misc
    def _update_status(self):
        self.clock.setText(time.strftime("%Y-%m-%d  %H:%M:%S"))
        if self.mode == "online":
            state = "● running" if self.backend else "○ stopped"
            self.st_backend.setText(f"{self._source_text()}  {state}")
        else:
            self.st_backend.setText(f"Offline  ·  {'▶ playing' if self.player.playing else '❚❚ paused'}")
        groups = self.hub.groups()
        rate = sum(g.fs * len(g.channels) for g in groups.values())
        self.st_rate.setText(f"{len(self.hub.channels())} channels · {rate / 1000:.1f} kS/s aggregate")
        if self.logger and self.logger.active:
            mb = self.logger.bytes_written / 1e6
            extra = f" · ⚠ {self.logger.dropped_blocks} dropped" if self.logger.dropped_blocks else ""
            self.st_log.setText(f"● REC  {self.logger.current_path.name if self.logger.current_path else ''}  {mb:.1f} MB{extra}")
            self.st_log.setStyleSheet(f"color:{theme.sev_color(Severity.ALARM)};")
        else:
            self.st_log.setText("not recording")
            self.st_log.setStyleSheet("")
        self.st_eval.setText(f"analysis {self._eval_ms:.0f} ms / cycle")

    def show_doc(self, name):
        f = ROOT / "docs" / name
        d = QDialog(self)
        d.setWindowTitle(name)
        d.resize(920, 760)
        lay = QVBoxLayout(d)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setSearchPaths([str(ROOT / "docs")])
        tb.setMarkdown(f.read_text(encoding="utf-8") if f.exists() else f"{f} not found")
        tb.document().setDefaultStyleSheet(f"code, pre {{ background: {theme.SURFACE_2}; }}")
        lay.addWidget(tb)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        d.exec()

    def about(self):
        d = QDialog(self)
        d.setWindowTitle("About")
        lay = QVBoxLayout(d)
        lay.addWidget(LogoWidget(height=72), 0, Qt.AlignHCenter)
        t = QLabel(f"<h2>{hums.APP_NAME} {hums.__version__}</h2>"
                   "<p>Modular Health &amp; Usage Monitoring platform for rotating machinery.<br>"
                   "Indian Institute of Technology Madras</p>"
                   f"<p style='color:{theme.MUTED}'>PySide6 · pyqtgraph · NI-DAQmx · HDF5</p>")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(d.accept)
        lay.addWidget(bb)
        d.exec()

    def closeEvent(self, e):
        if not self._confirm_discard():
            e.ignore()
            return
        self.stop_acquisition()
        self.player.stop()
        if self.log:
            self.log.close()
        self.sig_engine_stop.emit()
        self.engine_thread.quit()
        self.engine_thread.wait(2000)
        e.accept()
