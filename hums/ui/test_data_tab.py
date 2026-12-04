"""Test data tab: load measured data files (TDMS, CSV, MAT, HDF5, NPZ, WAV) or capture the
simulator / DAQ buffers, and look at them in the time and frequency domain.

The same data can be replayed through offline mode (every subcomponent tab, indicator, model
and the report then work on it exactly as on simulator data) or exported as a HUMS log / CSV.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QMenu, QMessageBox, QPushButton, QSplitter, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from hums.core import testdata as tdm
from hums.core.config import ProjectState
from hums.core.datahub import DataHub
from hums.core.status import Severity
from hums.ui import theme
from hums.ui.widgets.common import fmt_value

MAX_TIME_PLOTS = 6
MAX_TIME_POINTS = 40000          # per curve (min/max decimated above this)
MAX_SPEC_SAMPLES = 1 << 23


class TestDataTab(QWidget):
    replay_requested = Signal(object)          # TestData
    analyse_requested = Signal(object)         # TestData
    status = Signal(str)

    COLS = ["Plot", "Channel", "Role", "Units", "Sample rate", "Duration", "Use", "→ Project channel"]

    def __init__(self, project: ProjectState, hub: DataHub, parent=None):
        super().__init__(parent)
        self.project, self.hub = project, hub
        self.td: Optional[tdm.TestData] = None
        self._filling = False
        self._time_plots: List[pg.PlotWidget] = []
        self._spec_cache: Dict[str, tuple] = {}
        self.last_dir = ""
        self.setAcceptDrops(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        root.addLayout(self._build_header())

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)
        split.addWidget(self._build_left())
        split.addWidget(self._build_right())
        split.setSizes([560, 1100])

        self._upd = QTimer(self)
        self._upd.setSingleShot(True)
        self._upd.setInterval(120)
        self._upd.timeout.connect(self._update_views)
        self._show_empty()

    # ================================================================== construction
    def _build_header(self):
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel("Test data")
        t.setStyleSheet("font-size: 17pt; font-weight: 600;")
        self.summary = QLabel()
        self.summary.setProperty("muted", True)
        self.summary.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(self.summary)
        head.addLayout(col, 1)
        b = QPushButton(theme.icon("upload", "#ffffff"), "Load data file…")
        b.setObjectName("Primary")
        b.setToolTip("TDMS, CSV/TXT, MAT, HDF5, NPZ or WAV – or drag a file onto this tab (Ctrl+I)")
        b.clicked.connect(self.load_dialog)
        head.addWidget(b)
        self.btn_capture = QPushButton(theme.icon("bolt", theme.ACCENT_2), "Capture from simulator")
        self.btn_capture.setToolTip("Take a snapshot of the signals currently in the buffers (simulator, DAQ or playback)")
        self.btn_capture.clicked.connect(self.capture)
        head.addWidget(self.btn_capture)
        self.btn_replay = QPushButton(theme.icon("play"), "Replay in HUMS")
        self.btn_replay.setToolTip("Feed the mapped channels through offline playback: subcomponent tabs, indicators, "
                                   "models, alarms and the report run on this data like on simulator data")
        self.btn_replay.clicked.connect(lambda: self._emit_data(self.replay_requested))
        head.addWidget(self.btn_replay)
        self.btn_analyse = QPushButton(theme.icon("activity"), "Analyse whole file")
        self.btn_analyse.setToolTip("Replay and run every indicator and model over the whole file (full trends)")
        self.btn_analyse.clicked.connect(lambda: self._emit_data(self.analyse_requested))
        head.addWidget(self.btn_analyse)
        self.btn_export = QPushButton(theme.icon("save"), "Export")
        m = QMenu(self.btn_export)
        m.addAction("As HUMS log (.h5) – open later in offline mode…", self.export_h5)
        m.addAction("As CSV (time + channels)…", self.export_csv)
        m.addAction("Spectra of plotted channels as CSV…", self.export_spectra)
        self.btn_export.setMenu(m)
        head.addWidget(self.btn_export)
        return head

    def _build_left(self):
        left = QSplitter(Qt.Vertical)
        left.setChildrenCollapsible(False)
        top = QFrame()
        top.setObjectName("Panel")
        ll = QVBoxLayout(top)
        ll.setContentsMargins(10, 8, 10, 10)
        bar = QHBoxLayout()
        lab = QLabel("Channels in file")
        lab.setObjectName("SectionTitle")
        bar.addWidget(lab)
        bar.addStretch(1)
        b = QPushButton(theme.icon("refresh"), "Auto-map")
        b.setToolTip("Match the file's columns to the project's channels (by name, then by sensor type)")
        b.clicked.connect(self.auto_map)
        bar.addWidget(b)
        ll.addLayout(bar)
        hint = QLabel("Set each column's role. “→ Project channel” is the channel it feeds on replay, so the "
                      "project's subcomponents and indicators use it.")
        hint.setWordWrap(True)
        hint.setProperty("muted", True)
        ll.addWidget(hint)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed |
                                   QAbstractItemView.SelectedClicked)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setStretchLastSection(True)
        self.table.itemChanged.connect(self._item_changed)
        ll.addWidget(self.table, 1)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.addWidget(QLabel("Sample rate"), 0, 0)
        self.fs = QDoubleSpinBox()
        self.fs.setRange(0.001, 10_000_000)
        self.fs.setDecimals(3)
        self.fs.setSuffix(" S/s")
        self.fs.setValue(1000.0)
        self.fs.setToolTip("Used when the file has no time column / sample-rate information")
        g.addWidget(self.fs, 0, 1)
        b = QPushButton("Apply to all")
        b.clicked.connect(self._apply_fs)
        g.addWidget(b, 0, 2)
        g.addWidget(QLabel("Tacho pulses / rev"), 1, 0)
        self.ppr = QDoubleSpinBox()
        self.ppr.setRange(0.01, 10000)
        self.ppr.setDecimals(2)
        self.ppr.setValue(1.0)
        self.ppr.setToolTip("Pulses per shaft revolution of a pulse-train tacho / keyphasor (1 for a once-per-rev mark)")
        self.ppr.valueChanged.connect(self._ppr_changed)
        g.addWidget(self.ppr, 1, 1)
        g.addWidget(QLabel("Speed if no tacho"), 2, 0)
        self.const_rpm = QDoubleSpinBox()
        self.const_rpm.setRange(0, 1_000_000)
        self.const_rpm.setDecimals(1)
        self.const_rpm.setSuffix(" rpm")
        self.const_rpm.setSpecialValueText("none")
        self.const_rpm.setToolTip("Constant shaft speed assumed when the file has no tacho column: used for the 1X "
                                  "markers / order axis and fed to the project's speed channel on replay")
        self.const_rpm.valueChanged.connect(self._const_rpm_changed)
        g.addWidget(self.const_rpm, 2, 1)
        g.setColumnStretch(3, 1)
        ll.addLayout(g)
        self.fs_warn = QLabel()
        self.fs_warn.setWordWrap(True)
        self.fs_warn.setStyleSheet(f"color: {theme.sev_color(Severity.WARNING)};")
        ll.addWidget(self.fs_warn)
        left.addWidget(top)

        bottom = QFrame()
        bottom.setObjectName("Panel")
        ll = QVBoxLayout(bottom)
        ll.setContentsMargins(10, 8, 10, 10)
        st = QLabel("Statistics of the selected window")
        st.setObjectName("SectionTitle")
        ll.addWidget(st)
        self.stats = QTableWidget(0, 8)
        self.stats.setHorizontalHeaderLabels(["Channel", "Mean", "RMS (AC)", "Peak-peak", "Crest", "Kurtosis",
                                              "Dominant", "Units"])
        self.stats.verticalHeader().setVisible(False)
        self.stats.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.stats.setShowGrid(False)
        self.stats.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.stats.horizontalHeader().setStretchLastSection(True)
        ll.addWidget(self.stats, 1)
        self.speed_lab = QLabel()
        self.speed_lab.setProperty("muted", True)
        self.speed_lab.setWordWrap(True)
        ll.addWidget(self.speed_lab)
        left.addWidget(bottom)
        left.setSizes([560, 220])
        left.setMinimumWidth(420)
        return left

    def _build_right(self):
        right = QFrame()
        right.setObjectName("Panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 8, 10, 10)
        rl.setSpacing(6)

        # overview strip with the analysis window
        top = QHBoxLayout()
        lab = QLabel("Whole record – drag the shaded window to choose what is analysed")
        lab.setObjectName("SectionTitle")
        top.addWidget(lab, 1)
        self.win_lab = QLabel()
        self.win_lab.setProperty("muted", True)
        top.addWidget(self.win_lab)
        b = QPushButton("Whole record")
        b.setToolTip("Analyse the entire record")
        b.clicked.connect(lambda: self._set_region(0, self._dur()))
        top.addWidget(b)
        rl.addLayout(top)
        self.overview = pg.PlotWidget()
        theme.style_plot(self.overview, "", "")
        self.overview.setFixedHeight(110)
        self.overview.setMouseEnabled(x=True, y=False)
        self.ov_fill = None
        self.ov_curves: List = []
        _rc = QColor(theme.ACCENT)
        self.region = pg.LinearRegionItem([0, 1], brush=pg.mkBrush(_rc.red(), _rc.green(), _rc.blue(), 55),
                                          pen=pg.mkPen(theme.ACCENT, width=1.5))
        self.region.setZValue(10)
        self.region.sigRegionChanged.connect(lambda: self._upd.start())
        self.overview.addItem(self.region)
        rl.addWidget(self.overview)

        vs = QSplitter(Qt.Vertical)
        vs.setChildrenCollapsible(False)
        # time domain
        tw = QWidget()
        tl = QVBoxLayout(tw)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(4)
        th = QHBoxLayout()
        lab = QLabel("Time domain")
        lab.setObjectName("SectionTitle")
        th.addWidget(lab)
        th.addStretch(1)
        self.overlay = QCheckBox("Overlay in one plot")
        self.overlay.toggled.connect(lambda: self._rebuild_time_plots() or self._upd.start())
        th.addWidget(self.overlay)
        self.show_rpm = QCheckBox("Tacho as rpm")
        self.show_rpm.setChecked(True)
        self.show_rpm.setToolTip("Show pulse-train tacho channels as the derived shaft speed")
        self.show_rpm.toggled.connect(lambda: self._upd.start())
        th.addWidget(self.show_rpm)
        tl.addLayout(th)
        self.time_host = QWidget()
        self.time_lay = QVBoxLayout(self.time_host)
        self.time_lay.setContentsMargins(0, 0, 0, 0)
        self.time_lay.setSpacing(2)
        tl.addWidget(self.time_host, 1)
        vs.addWidget(tw)

        # frequency domain
        fw = QWidget()
        fl = QVBoxLayout(fw)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(4)
        fh = QHBoxLayout()
        lab = QLabel("Frequency domain")
        lab.setObjectName("SectionTitle")
        fh.addWidget(lab)
        fh.addStretch(1)

        def combo(items, tip, idx=0):
            c = QComboBox()
            for it in items:
                c.addItem(*it) if isinstance(it, tuple) else c.addItem(it)
            c.setCurrentIndex(idx)
            c.setToolTip(tip)
            c.currentIndexChanged.connect(lambda: self._upd.start())
            fh.addWidget(c)
            return c

        self.view = combo([("Spectrum", "spectrum"), ("Spectrogram", "spectrogram")], "Spectrum of the window, or "
                          "spectrogram (time–frequency map) of the first plotted channel")
        self.kind = combo([("Amplitude (peak)", "amplitude"), ("Amplitude (RMS)", "rms"), ("PSD [unit²/Hz]", "psd"),
                           ("Amplitude [dB]", "db")], "Spectrum scaling")
        self.window = combo([(k, v) for k, v in tdm.WINDOWS.items()], "Window function (flat-top: accurate amplitudes)")
        self.nfft = combo([("Lines: auto", 0)] + [(f"{n} pts", n) for n in (1024, 2048, 4096, 8192, 16384, 32768, 65536,
                                                                            131072)],
                          "FFT length per segment (Welch averaging with 50 % overlap over the window)")
        self.xaxis = combo([("Hz", "hz"), ("Orders", "order")], "Frequency axis: Hz, or orders of shaft speed (needs a tacho)")
        self.logy = QCheckBox("Log Y")
        self.logy.setChecked(True)
        self.logy.toggled.connect(lambda: self._upd.start())
        fh.addWidget(self.logy)
        self.harm = QCheckBox("1X…10X")
        self.harm.setChecked(True)
        self.harm.setToolTip("Mark shaft-speed harmonics (from the tacho, or the project/simulator speed)")
        self.harm.toggled.connect(lambda: self._upd.start())
        fh.addWidget(self.harm)
        fl.addLayout(fh)
        self.fstack = QStackedWidget()
        self.spec = pg.PlotWidget()
        theme.style_plot(self.spec, "frequency [Hz]", "")
        self.spec.addLegend(offset=(-10, 10))
        self.spec.getPlotItem().legend.setBrush(theme.legend_brush())
        self.spec.setClipToView(True)
        self.spec.scene().sigMouseMoved.connect(self._spec_hover)
        self.fstack.addWidget(self.spec)
        self.sgram = pg.PlotWidget()
        theme.style_plot(self.sgram, "time [s]", "frequency [Hz]")
        self.sg_img = pg.ImageItem()
        self.sgram.addItem(self.sg_img)
        try:
            self.sg_img.setColorMap(pg.colormap.get("viridis"))
        except Exception:
            pass
        self.fstack.addWidget(self.sgram)
        fl.addWidget(self.fstack, 1)
        self.cursor_lab = QLabel(" ")
        self.cursor_lab.setProperty("muted", True)
        fl.addWidget(self.cursor_lab)
        vs.addWidget(fw)
        vs.setSizes([420, 420])
        rl.addWidget(vs, 1)
        return right

    # ================================================================== public API
    def set_project(self, project: ProjectState):
        self.project = project
        self._fill_table()
        self._sync_capture_label()

    def _sync_capture_label(self):
        sim = self.project.hardware.backend == "simulated"
        self.btn_capture.setText("Capture from simulator" if sim else "Capture live buffers")

    def restyle(self):
        for pw in [self.overview, self.spec, self.sgram] + self._time_plots:
            theme.style_plot(pw)
            if pw.getPlotItem().legend is not None:
                pw.getPlotItem().legend.setBrush(theme.legend_brush())
        self._fill_table()
        self._show_overview()
        self._upd.start()

    def load_dialog(self):
        f, _ = QFileDialog.getOpenFileName(self, "Load test data", self.last_dir, tdm.FILE_FILTER)
        if f:
            self.load(f)

    def load(self, path) -> Optional[tdm.TestData]:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            td = tdm.load_test_data(path)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Load test data", f"Could not read {Path(path).name}:\n\n{exc}")
            return None
        QApplication.restoreOverrideCursor()
        self.last_dir = str(Path(path).parent)
        if td.fmt != "hums-h5":
            tdm.auto_map(td, self.project)
        self.set_data(td)
        if td.fs_guessed:
            self.fs_warn.setText("⚠ The file has no time column or sample-rate information. Enter the sample rate "
                                 "above and press “Apply to all”.")
        return td

    def capture(self):
        if not self.hub.channels() or self.hub.latest_time() <= 0:
            QMessageBox.information(self, "Capture", "There is no data in the buffers yet. Press Start (F5) to run "
                                    "the simulator or the DAQ, wait a few seconds, then capture.")
            return
        try:
            td = tdm.capture_hub(self.hub, self.project)
        except Exception as exc:
            QMessageBox.warning(self, "Capture", str(exc))
            return
        self.set_data(td)
        self.status.emit(f"Captured {len(td.channels)} channels, {td.duration:.1f} s")

    def set_data(self, td: tdm.TestData):
        self.td = td
        self._spec_cache.clear()
        self.fs_warn.setText("")
        if not td.const_rpm and td.speed_channel() is None:
            td.const_rpm = float(td.meta.get("rpm", 0) or self._project_rpm())
        for w, v in ((self.ppr, td.ppr), (self.const_rpm, td.const_rpm)):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        fss = sorted({c.fs for c in td.channels})
        self.fs.setValue(fss[-1] if fss else 1000.0)
        # default plot selection: the first channel of each role (accelerometer, tacho, mic…)
        seen, self._plot = set(), set()
        for c in td.channels:
            if c.role not in seen and len(self._plot) < 4:
                self._plot.add(c.name)
                seen.add(c.role)
        self._fill_table()
        self._show_overview()
        self._set_region(0, min(self._dur(), 10.0))
        self._update_summary()

    # ================================================================== table
    def _fill_table(self):
        self._filling = True
        td = self.td
        self.table.setRowCount(0)
        if td is None:
            self._filling = False
            return
        pchans = [c for c in self.project.channels]
        for r, c in enumerate(td.channels):
            self.table.insertRow(r)
            it = QTableWidgetItem()
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            it.setCheckState(Qt.Checked if c.name in self._plot else Qt.Unchecked)
            col = theme.PLOT_COLORS[r % len(theme.PLOT_COLORS)]
            it.setIcon(theme.dot_icon(col, 10))
            self.table.setItem(r, 0, it)
            it = QTableWidgetItem(c.name)
            it.setToolTip(f"Source: {c.source}")
            it.setData(Qt.UserRole, c.name)
            self.table.setItem(r, 1, it)
            cb = QComboBox()
            for rid, (lab, _, _) in tdm.ROLES.items():
                cb.addItem(lab, rid)
            cb.setCurrentIndex(max(cb.findData(c.role), 0))
            cb.currentIndexChanged.connect(lambda _, cb=cb, ch=c: self._role_changed(ch, cb.currentData()))
            self.table.setCellWidget(r, 2, cb)
            self.table.setItem(r, 3, QTableWidgetItem(c.units))
            for k, txt in ((4, f"{c.fs:g} S/s"), (5, f"{c.duration:.2f} s")):
                it = QTableWidgetItem(txt)
                it.setFlags(Qt.ItemIsEnabled)
                self.table.setItem(r, k, it)
            it = QTableWidgetItem()
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            it.setCheckState(Qt.Checked if c.enabled else Qt.Unchecked)
            it.setToolTip("Include in replay / export")
            self.table.setItem(r, 6, it)
            mc = QComboBox()
            mc.addItem("(keep own name)", "")
            for p in pchans:
                mc.addItem(f"{p.name}  · {p.sensor_class}", p.name)
            mc.setCurrentIndex(max(mc.findData(c.map_to), 0))
            mc.setToolTip("Project channel this column is replayed as")
            mc.currentIndexChanged.connect(lambda _, mc=mc, ch=c: self._map_changed(ch, mc.currentData()))
            self.table.setCellWidget(r, 7, mc)
        self._filling = False

    def _row_channel(self, r) -> Optional[tdm.ImportedChannel]:
        it = self.table.item(r, 1)
        return self.td.channel(it.data(Qt.UserRole)) if (it and self.td) else None

    def _item_changed(self, item):
        if self._filling or self.td is None:
            return
        c = self._row_channel(item.row())
        if c is None:
            return
        col = item.column()
        if col == 0:
            (self._plot.add if item.checkState() == Qt.Checked else self._plot.discard)(c.name)
            self._rebuild_time_plots()
            self._show_overview()
            self._upd.start()
        elif col == 1:
            new = item.text().strip()
            if new and new != c.name and self.td.channel(new) is None:
                if c.name in self._plot:
                    self._plot.discard(c.name)
                    self._plot.add(new)
                c.name = new
                item.setData(Qt.UserRole, new)
                self._rebuild_time_plots()
                self._upd.start()
            else:
                self._filling = True
                item.setText(c.name)
                self._filling = False
        elif col == 3:
            c.units = item.text().strip()
            self._upd.start()
        elif col == 6:
            c.enabled = item.checkState() == Qt.Checked
            self._update_summary()

    def _role_changed(self, c, role):
        old_default = tdm.default_units(c.role)
        c.role = role
        if not c.units or c.units == old_default:
            c.units = tdm.default_units(role)
            self._fill_table()
        if role.startswith("tacho"):
            self.td.const_rpm = 0.0
            self.const_rpm.setValue(0.0)
        self._spec_cache.clear()
        self._rebuild_time_plots()
        self._upd.start()
        self._update_summary()

    def _map_changed(self, c, target):
        if target:
            for o in self.td.channels:
                if o is not c and o.map_to == target:
                    o.map_to = ""          # one column per project channel
            c.map_to = target
            self._fill_table()
        else:
            c.map_to = ""
        self._update_summary()

    def auto_map(self):
        if self.td is None:
            return
        n = tdm.auto_map(self.td, self.project)
        self._fill_table()
        self._update_summary()
        self.status.emit(f"Mapped {n} of {len(self.td.channels)} columns to project channels")

    def _apply_fs(self):
        if self.td is None:
            return
        self.td.set_fs(self.fs.value())
        self.fs_warn.setText("")
        self._spec_cache.clear()
        self._fill_table()
        self._show_overview()
        self._set_region(0, min(self._dur(), 10.0))
        self._update_summary()

    def _const_rpm_changed(self, v):
        if self.td:
            self.td.const_rpm = float(v)
            self._upd.start()

    def _project_rpm(self) -> float:
        subs = [s.nominal_rpm for s in self.project.subcomponents if s.nominal_rpm]
        if subs:
            return float(subs[0])
        if self.project.hardware.backend == "simulated":
            return float(self.project.hardware.sim_rpm)
        return 0.0

    def _ppr_changed(self, v):
        if self.td:
            self.td.ppr = float(v)
            self._upd.start()

    def _update_summary(self):
        td = self.td
        if td is None:
            self.summary.setText("Load a measurement file (TDMS, CSV, MAT, HDF5, NPZ, WAV) or capture the simulator "
                                 "buffers, then inspect it in the time and frequency domain.")
            for b in (self.btn_replay, self.btn_analyse, self.btn_export):
                b.setEnabled(False)
            return
        roles = {}
        for c in td.channels:
            roles[tdm.ROLES[c.role][0].split(" –")[0].split(" (")[0]] = roles.get(
                tdm.ROLES[c.role][0].split(" –")[0].split(" (")[0], 0) + 1
        mapped = sum(1 for c in td.channels if c.map_to and c.enabled)
        src = td.meta.get("source") or td.fmt.upper()
        self.summary.setText(
            f"{Path(td.path).name}  ·  {src}  ·  {len(td.channels)} channels  ·  {td.duration:.2f} s  ·  "
            + ", ".join(f"{n} {k.lower()}" for k, n in roles.items())
            + f"  ·  {mapped} mapped to project channels")
        for b in (self.btn_replay, self.btn_analyse, self.btn_export):
            b.setEnabled(True)

    def _show_empty(self):
        self._update_summary()
        self._rebuild_time_plots()

    # ================================================================== plotting
    def _dur(self) -> float:
        return self.td.duration if self.td else 1.0

    def _set_region(self, a, b):
        b = max(b, a + 1e-6)
        self.region.setRegion([a, b])
        self.overview.setXRange(0, max(self._dur(), 1e-6), padding=0.01)
        self._upd.start()

    def _plotted(self) -> List[tdm.ImportedChannel]:
        if not self.td:
            return []
        return [c for c in self.td.channels if c.name in self._plot]

    def _color(self, c) -> str:
        i = self.td.channels.index(c) if self.td and c in self.td.channels else 0
        return theme.PLOT_COLORS[i % len(theme.PLOT_COLORS)]

    def _show_overview(self):
        for it in self.ov_curves:
            self.overview.removeItem(it)
        self.ov_curves = []
        chans = self._plotted() or (self.td.channels[:1] if self.td else [])
        if not chans:
            return
        c = chans[0]
        idx, lo, hi = tdm.envelope(c.data, 3000)
        t = c.t0 + idx / c.fs
        col = QColor(self._color(c))
        a = self.overview.plot(t, hi, pen=pg.mkPen(col, width=1))
        b = self.overview.plot(t, lo, pen=pg.mkPen(col, width=1))
        col.setAlpha(90)
        fill = pg.FillBetweenItem(a, b, brush=pg.mkBrush(col))
        self.overview.addItem(fill)
        self.ov_curves = [a, b, fill]
        self.overview.getPlotItem().setTitle(f"<span style='color:{theme.MUTED}; font-size:8pt'>{c.name}</span>")
        self.overview.setXRange(0, max(self._dur(), 1e-6), padding=0.01)

    def _rebuild_time_plots(self):
        for pw in self._time_plots:
            pw.setParent(None)
            pw.deleteLater()
        self._time_plots = []
        chans = self._plotted()
        n = 1 if (self.overlay.isChecked() or not chans) else min(len(chans), MAX_TIME_PLOTS)
        for i in range(n):
            pw = pg.PlotWidget()
            theme.style_plot(pw, "time [s]" if i == n - 1 else "", "")
            pw.setDownsampling(auto=True, mode="peak")
            pw.setClipToView(True)
            pw.setMinimumHeight(60)
            if i < n - 1:
                pw.getPlotItem().getAxis("bottom").setStyle(showValues=False)
            if self._time_plots:
                pw.setXLink(self._time_plots[0])
            pw.addLegend(offset=(-10, 4))           # channel name in the corner (overlay: all channels)
            pw.getPlotItem().legend.setBrush(theme.legend_brush())
            self.time_lay.addWidget(pw, 1)
            self._time_plots.append(pw)

    def _window_slice(self, c: tdm.ImportedChannel, a: float, b: float):
        i0 = int(np.clip(np.floor((a - c.t0) * c.fs), 0, c.n))
        i1 = int(np.clip(np.ceil((b - c.t0) * c.fs), i0, c.n))
        return i0, i1

    def _series(self, c: tdm.ImportedChannel, i0: int, i1: int):
        """Values (eng. units) of samples i0..i1; pulse tachos optionally as rpm."""
        if c.role == "tacho_pulse" and self.show_rpm.isChecked():
            key = ("rpm", c.name, c.fs, self.td.ppr)
            if key not in self._spec_cache:
                self._spec_cache.clear() if len(self._spec_cache) > 16 else None
                self._spec_cache[key] = tdm.tacho_to_rpm(c.values(), c.fs, self.td.ppr)
            return self._spec_cache[key][i0:i1], "rpm"
        x = np.asarray(c.data[i0:i1], dtype=np.float64)
        return (x * c.scale if c.scale != 1.0 else x), c.units

    def _update_views(self):
        if self.td is None:
            for pw in self._time_plots:
                pw.clear()
            self.spec.clear()
            self.stats.setRowCount(0)
            return
        a, b = self.region.getRegion()
        a, b = max(a, 0.0), min(b, self._dur())
        self.win_lab.setText(f"window {a:.3f} – {b:.3f} s  ({b - a:.3f} s)")
        chans = self._plotted()
        rpm = self._mean_rpm(a, b)
        self._draw_time(chans, a, b)
        if self.view.currentData() == "spectrogram":
            self.fstack.setCurrentIndex(1)
            self._draw_spectrogram(chans[:1], a, b)
            self._fill_stats(chans, a, b, {})
        else:
            self.fstack.setCurrentIndex(0)
            peaks = self._draw_spectrum(chans, a, b, rpm)
            self._fill_stats(chans, a, b, peaks)
        if rpm:
            self.speed_lab.setText(f"Mean shaft speed in window: {rpm:,.1f} rpm  →  1X = {rpm / 60:.2f} Hz")
        else:
            self.speed_lab.setText(f"No tacho in the file: assuming {self._fallback_rpm():,.0f} rpm (“Speed if no "
                                   f"tacho”)" if self._fallback_rpm() else "No tacho channel: set a column's role to "
                                   "“Tacho”, or enter “Speed if no tacho”, for orders and 1X markers.")

    def _fallback_rpm(self) -> float:
        return float(self.td.const_rpm) if self.td else 0.0

    def _mean_rpm(self, a, b) -> float:
        sp = self.td.speed_channel() if self.td else None
        if sp is None:
            return 0.0
        i0, i1 = self._window_slice(sp, a, b)
        if i1 - i0 < 2:
            return 0.0
        if sp.role == "tacho_pulse":
            key = ("rpm", sp.name, sp.fs, self.td.ppr)
            if key not in self._spec_cache:
                self._spec_cache[key] = tdm.tacho_to_rpm(sp.values(), sp.fs, self.td.ppr)
            r = self._spec_cache[key][i0:i1]
        else:
            r = sp.values()[i0:i1]
        r = r[np.isfinite(r) & (r > 0)]
        return float(np.mean(r)) if len(r) else 0.0

    def _draw_time(self, chans, a, b):
        if len(self._time_plots) != (1 if (self.overlay.isChecked() or not chans) else min(len(chans), MAX_TIME_PLOTS)):
            self._rebuild_time_plots()
        for pw in self._time_plots:
            pw.clear()
            if pw.getPlotItem().legend is not None:
                pw.getPlotItem().legend.clear()
            pw.getPlotItem().setTitle(None)
        if not chans:
            pw = self._time_plots[0]
            pw.getPlotItem().setTitle(f"<span style='color:{theme.MUTED}'>Tick “Plot” for the channels to show</span>")
            return
        overlay = self.overlay.isChecked()
        for k, c in enumerate(chans[:MAX_TIME_PLOTS] if not overlay else chans):
            pw = self._time_plots[0 if overlay else k]
            i0, i1 = self._window_slice(c, a, b)
            if i1 - i0 < 2:
                continue
            x, units = self._series(c, i0, i1)
            n = len(x)
            if n > MAX_TIME_POINTS:                     # min/max decimation keeps the peaks
                idx, lo, hi = tdm.envelope(x, MAX_TIME_POINTS // 2)
                t = c.t0 + (i0 + np.repeat(idx, 2)) / c.fs
                y = np.empty(2 * len(idx))
                y[0::2], y[1::2] = lo, hi
            else:
                t, y = c.t0 + (i0 + np.arange(n)) / c.fs, x
            pw.plot(t, y, pen=pg.mkPen(self._color(c), width=1.1), name=f"{c.name} [{units}]" if units else c.name)
            if not overlay:
                theme.set_axis_label(pw.getPlotItem(), "left", units)
        if not overlay and len(chans) > MAX_TIME_PLOTS:
            self._time_plots[-1].getPlotItem().setTitle(
                f"<span style='color:{theme.MUTED}; font-size:8pt'>+{len(chans) - MAX_TIME_PLOTS} more "
                f"(use overlay)</span>")
        for pw in self._time_plots:
            pw.setXRange(a, b, padding=0)
            pw.enableAutoRange(axis="y")

    def _spectrum_of(self, c, a, b):
        i0, i1 = self._window_slice(c, a, b)
        if i1 - i0 > MAX_SPEC_SAMPLES:
            i0 = i1 - MAX_SPEC_SAMPLES
        if i1 - i0 < 16:
            return None
        key = (c.name, c.fs, i0, i1, self.kind.currentData(), self.window.currentData(), self.nfft.currentData(),
               c.scale, c.role, self.td.ppr if c.role == "tacho_pulse" else 0)
        hit = self._spec_cache.get(key)
        if hit is None:
            # pulse tachos: spectrum of the raw pulse train (its lines sit at the 1X harmonics)
            x = np.asarray(c.data[i0:i1], np.float64) * c.scale if c.role == "tacho_pulse" else self._series(c, i0, i1)[0]
            hit = tdm.spectrum(x, c.fs, self.nfft.currentData(), self.window.currentData(), 0.5, self.kind.currentData())
            if len(self._spec_cache) > 32:
                self._spec_cache.clear()
            self._spec_cache[key] = hit
        return hit

    def _draw_spectrum(self, chans, a, b, rpm) -> Dict[str, float]:
        self.spec.clear()
        pi = self.spec.getPlotItem()
        if pi.legend is not None:
            pi.legend.clear()
        kind = self.kind.currentData()
        order_axis = self.xaxis.currentData() == "order"
        rpm_ax = rpm or self._fallback_rpm()
        f1 = rpm_ax / 60.0 if rpm_ax else 0.0
        if order_axis and not f1:
            order_axis = False
            self.cursor_lab.setText("Orders need a tacho channel (or a nominal speed in the project) – showing Hz.")
        logy = self.logy.isChecked() and kind != "db"
        pi.setLogMode(x=False, y=logy)
        units = {c.units for c in chans if c.role in ("accelerometer", "microphone", "other")} or {c.units for c in chans}
        u = units.pop() if len(units) == 1 else "unit"
        ylab = {"amplitude": f"amplitude [{u}]", "rms": f"RMS [{u}]", "psd": f"PSD [{u}²/Hz]",
                "db": f"dB re 1 {u}"}[kind]
        theme.set_axis_label(pi, "left", ylab)
        theme.set_axis_label(pi, "bottom", "order [×1X]" if order_axis else "frequency [Hz]")
        peaks = {}
        fmax = 0.0
        dynamic = [c for c in chans if c.role in ("accelerometer", "microphone", "other")]
        skipped = []
        for c in chans:
            if dynamic and c not in dynamic:
                skipped.append(c.name)                  # speed / temperature / static pressure: not useful here
                continue
            r = self._spectrum_of(c, a, b)
            if r is None:
                continue
            f, v = r
            if len(f) < 3:
                continue
            k = 1 + int(np.argmax(v[1:]))
            peaks[c.name] = float(f[k])
            fmax = max(fmax, f[-1])
            x = f / f1 if order_axis else f
            y = np.maximum(v, 1e-12) if logy else v
            self.spec.plot(x, y, pen=pg.mkPen(self._color(c), width=1.1), name=c.name)
        if self.harm.isChecked() and f1 > 0:
            pen = pg.mkPen(QColor(*theme.GRID_LINE), width=1, style=Qt.DashLine)
            for h in range(1, 11):
                if h * f1 > fmax:
                    break
                ln = pg.InfiniteLine(pos=h if order_axis else h * f1, angle=90, movable=False, pen=pen,
                                     label=f"{h}X", labelOpts=dict(position=0.95, color=theme.MUTED))
                self.spec.addItem(ln)
        if fmax:
            self.spec.setXRange(0, fmax / f1 if order_axis else fmax, padding=0.01)
        self.spec.enableAutoRange(axis="y")
        pi.setTitle(f"<span style='color:{theme.MUTED}; font-size:8pt'>not shown (slow / speed channels): "
                    f"{', '.join(skipped)}</span>" if skipped else None)
        self._f1 = f1
        return peaks

    def _draw_spectrogram(self, chans, a, b):
        self.sg_img.clear()
        if not chans:
            return
        c = chans[0]
        i0, i1 = self._window_slice(c, a, b)
        if i1 - i0 > MAX_SPEC_SAMPLES:
            i0 = i1 - MAX_SPEC_SAMPLES
        if i1 - i0 < 64:
            return
        x, units = self._series(c, i0, i1)
        n = self.nfft.currentData() or 1024
        n = min(n, max(64, (i1 - i0) // 8))
        f, t, s = tdm.spectrogram(x, c.fs, n, self.window.currentData())
        if s.size == 0:
            return
        hi = float(np.nanmax(s))
        lo = max(float(np.nanpercentile(s, 50)), hi - 100.0)    # noise floor dark, tones bright
        self.sg_img.setImage(s.T, autoLevels=False, levels=(lo, hi))
        from PySide6.QtCore import QRectF
        t0 = c.t0 + i0 / c.fs + (t[0] if len(t) else 0)
        dt = (t[-1] - t[0]) if len(t) > 1 else (i1 - i0) / c.fs
        self.sg_img.setRect(QRectF(t0, 0, max(dt, 1e-9), f[-1]))
        self.sgram.getPlotItem().setTitle(f"<span style='color:{theme.MUTED}; font-size:8pt'>{c.name} · dB re 1 "
                                          f"{units} · {hi - lo:.0f} dB range</span>")
        self.sgram.setXRange(t0, t0 + dt, padding=0)
        self.sgram.setYRange(0, f[-1], padding=0)

    def _fill_stats(self, chans, a, b, peaks):
        self.stats.setRowCount(0)
        for r, c in enumerate(chans):
            i0, i1 = self._window_slice(c, a, b)
            x, units = self._series(c, i0, i1)
            st = tdm.signal_stats(x)
            self.stats.insertRow(r)
            vals = [c.name, fmt_value(st["mean"]), fmt_value(st["rms_ac"]), fmt_value(st["pp"]),
                    fmt_value(st["crest"]), fmt_value(st["kurtosis"]),
                    f"{peaks[c.name]:.2f} Hz" if c.name in peaks else "—", units]
            for k, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if k == 0:
                    it.setIcon(theme.dot_icon(self._color(c), 10))
                self.stats.setItem(r, k, it)

    def _spec_hover(self, pos):
        if self.fstack.currentIndex() != 0 or self.td is None:
            return
        vb = self.spec.getPlotItem().vb
        if not self.spec.sceneBoundingRect().contains(pos):
            return
        p = vb.mapSceneToView(pos)
        f1 = getattr(self, "_f1", 0.0)
        order = self.xaxis.currentData() == "order" and f1 > 0
        f = p.x() * f1 if order else p.x()
        txt = f"cursor: {f:.2f} Hz"
        if f1 > 0:
            txt += f"  ·  {f / f1:.3f} × 1X"
        self.cursor_lab.setText(txt)

    # ================================================================== export / replay
    def _emit_data(self, sig):
        if self.td is None:
            return
        if not any(c.enabled for c in self.td.channels):
            QMessageBox.information(self, "Replay", "Tick “Use” for at least one channel.")
            return
        if self.td.fs_guessed:
            r = QMessageBox.question(self, "Sample rate", f"The file has no sample-rate information; "
                                     f"{self.td.channels[0].fs:g} S/s is assumed. Continue?")
            if r != QMessageBox.Yes:
                return
        sig.emit(self.td)

    def export_h5(self):
        if self.td is None:
            return
        start = str(Path(self.last_dir or ".") / (Path(self.td.path).stem + ".h5"))
        f, _ = QFileDialog.getSaveFileName(self, "Export as HUMS log", start, "HUMS log (*.h5)")
        if not f:
            return
        try:
            p = tdm.save_hums_log(self.td, f, self.project)
        except Exception as exc:
            QMessageBox.critical(self, "Export", str(exc))
            return
        self.status.emit(f"Saved {p}")

    def export_csv(self):
        if self.td is None:
            return
        start = str(Path(self.last_dir or ".") / (Path(self.td.path).stem + ".csv"))
        f, _ = QFileDialog.getSaveFileName(self, "Export as CSV", start, "CSV (*.csv)")
        if not f:
            return
        try:
            ps = tdm.save_csv(self.td, f)
        except Exception as exc:
            QMessageBox.critical(self, "Export", str(exc))
            return
        self.status.emit("Saved " + ", ".join(p.name for p in ps))

    def export_spectra(self):
        if self.td is None or not self._plotted():
            return
        f, _ = QFileDialog.getSaveFileName(self, "Export spectra", str(Path(self.last_dir or ".") / "spectra.csv"),
                                           "CSV (*.csv)")
        if not f:
            return
        a, b = self.region.getRegion()
        lines = []
        for c in self._plotted():
            r = self._spectrum_of(c, max(a, 0), min(b, self._dur()))
            if r is None:
                continue
            lines.append((c, r))
        if not lines:
            return
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(f"# {self.kind.currentText()}, window {self.window.currentText()}, {a:.3f}-{b:.3f} s\n")
            for c, (fr, v) in lines:
                fh.write(f"# {c.name} [{c.units}]\nfrequency [Hz],{c.name}\n")
                for x, y in zip(fr, v):
                    fh.write(f"{x:.6g},{y:.6g}\n")
        self.status.emit(f"Saved {f}")

    # ================================================================== drag & drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(tdm.EXTENSIONS) for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(tdm.EXTENSIONS):
                self.load(p)
                break
