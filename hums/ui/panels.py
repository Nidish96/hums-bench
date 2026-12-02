"""Dockable panels: events & alarms, simulator, offline playback bar."""
from __future__ import annotations

import csv
import math
import time
from typing import List

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                               QLabel, QMenu, QPushButton, QSlider, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from hums.core.acquisition import SimulatedBackend
from hums.core.config import ProjectState
from hums.core.datahub import DataHub
from hums.core.status import Severity
from hums.ui import theme
from hums.ui.widgets.common import fmt_value


def _btn(icon, text, tip=""):
    from hums.ui.widgets.panel_host import RButton
    b = RButton(theme.icon(icon), text)
    if tip:
        b.setToolTip(tip)
    return b


# =============================================================================== events
class EventsPanel(QWidget):
    COLS = ["Time", "Subcomponent", "Source", "Severity", "Value", "Message"]
    jump_requested = Signal(str)       # sub id
    unacked_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.events: List[dict] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        bar = QHBoxLayout()
        b = _btn("check", "Acknowledge all")
        b.clicked.connect(self.ack_all)
        bar.addWidget(b)
        b = _btn("download", "Export CSV")
        b.clicked.connect(self.export)
        bar.addWidget(b)
        b = _btn("trash", "Clear")
        b.clicked.connect(self.clear)
        bar.addWidget(b)
        self.only_bad = QCheckBox("Warnings && alarms only")
        self.only_bad.setChecked(True)
        bar.addWidget(self.only_bad)
        from hums.ui.widgets.panel_host import ElidedLabel
        self.summary = ElidedLabel()
        self.summary.setProperty("muted", True)
        self.summary.setAlignment(Qt.AlignRight)
        bar.addWidget(self.summary, 1)
        lay.addLayout(bar)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(26)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(self._jump)
        lay.addWidget(self.table)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # narrow panel (e.g. docked at the side): icon-only buttons, short labels – never squashed text
        w = self.width()
        from hums.ui.widgets.panel_host import RButton
        for b in self.findChildren(RButton):
            b.set_compact(w < 700)
        self.only_bad.setText("Warnings && alarms only" if w >= 560 else "Alarms only")
        self.only_bad.setToolTip("Show only warning and alarm events (and their clearing)")
        self.summary.setVisible(w >= 420)

    def add(self, ev: dict):
        """ev: t, sub_id, sub, source, severity(Severity), prev, value, unit, message"""
        if self.only_bad.isChecked() and ev["severity"] in (Severity.NORMAL, Severity.UNKNOWN) \
                and ev.get("prev") not in (Severity.WARNING, Severity.ALARM):
            return
        ev["acked"] = ev["severity"] not in (Severity.WARNING, Severity.ALARM)
        self.events.append(ev)
        self.table.insertRow(0)
        sev: Severity = ev["severity"]
        col = QColor(theme.sev_color(sev))
        txt = "cleared → Normal" if sev == Severity.NORMAL else sev.label
        vals = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ev["t"])), ev["sub"], ev["source"],
                txt, fmt_value(ev.get("value"), ev.get("unit", "")), ev.get("message", "")]
        for k, v in enumerate(vals):
            it = QTableWidgetItem(v)
            if k == 0:
                it.setData(Qt.UserRole, ev["sub_id"])
            if k == 3:
                it.setForeground(col)
                it.setIcon(theme.dot_icon(theme.sev_color(sev)))
            if not ev["acked"]:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            self.table.setItem(0, k, it)
        if self.table.rowCount() > 5000:
            self.table.removeRow(self.table.rowCount() - 1)
        self._update_summary()

    def _update_summary(self):
        n = sum(1 for e in self.events if not e["acked"])
        self.summary.setText(f"{len(self.events)} events · {n} unacknowledged")
        self.unacked_changed.emit(n)

    def ack_all(self):
        for e in self.events:
            e["acked"] = True
        for r in range(self.table.rowCount()):
            for c in range(self.table.columnCount()):
                it = self.table.item(r, c)
                f = it.font()
                f.setBold(False)
                it.setFont(f)
        self._update_summary()

    def clear(self):
        self.events.clear()
        self.table.setRowCount(0)
        self._update_summary()

    def export(self):
        f, _ = QFileDialog.getSaveFileName(self, "Export events", "events.csv", "CSV (*.csv)")
        if not f:
            return
        with open(f, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["time_iso", "epoch", "subcomponent", "source", "severity", "value", "unit", "message", "acked"])
            for e in self.events:
                w.writerow([time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(e["t"])), e["t"], e["sub"], e["source"],
                            e["severity"].label, e.get("value"), e.get("unit", ""), e.get("message", ""), e["acked"]])

    def _jump(self, row, col):
        it = self.table.item(row, 0)
        if it:
            self.jump_requested.emit(it.data(Qt.UserRole))


# =============================================================================== simulator
class SimulatorPanel(QWidget):
    FAULTS = [("imbalance", "Rotor unbalance"), ("bearing", "Bearing outer-race defect"),
              ("gear", "Gear tooth crack"), ("combustion", "Combustion instability"),
              ("overtemp", "Hot spot (over-temperature)"), ("surge", "Compressor surge"),
              ("degradation", "Overall degradation")]

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        info = QLabel("Inject faults into the simulated signals to see indicators, models, "
                      "overview markers and events react. Each channel responds to the faults chosen "
                      "in its Simulator settings.")
        info.setWordWrap(True)
        info.setProperty("muted", True)
        lay.addWidget(info)
        grid = QGridLayout()
        self.sliders = {}
        for r, (k, label) in enumerate(self.FAULTS):
            grid.addWidget(QLabel(label), 2 * r, 0, 1, 2)
            s = QSlider(Qt.Horizontal)
            s.setRange(0, 100)
            s.setValue(int(SimulatedBackend.faults.get(k, 0) * 100))
            v = QLabel("0%")
            v.setFixedWidth(40)
            s.valueChanged.connect(lambda val, key=k, lab=v: self._set(key, val, lab))
            grid.addWidget(s, 2 * r + 1, 0)
            grid.addWidget(v, 2 * r + 1, 1)
            self.sliders[k] = s
        lay.addLayout(grid)
        h = QHBoxLayout()
        self.ramp = QCheckBox("Auto-ramp bearing fault")
        lay.addWidget(self.ramp)
        self.ramp_min = QDoubleSpinBox()
        self.ramp_min.setRange(0.5, 600)
        self.ramp_min.setValue(5)
        self.ramp_min.setSuffix(" min")
        self.ramp_min.setMaximumWidth(140)
        h.setContentsMargins(24, 0, 0, 0)
        h.addWidget(QLabel("over"))
        h.addWidget(self.ramp_min)
        h.addStretch(1)
        lay.addLayout(h)
        tip = QLabel("Auto-ramp grows the bearing defect exponentially – watch the RUL estimate converge.")
        tip.setWordWrap(True)
        tip.setProperty("muted", True)
        lay.addWidget(tip)
        rpm = QHBoxLayout()
        rpm.addWidget(QLabel("Shaft speed"))
        self.rpm = QDoubleSpinBox()
        self.rpm.setMaximumWidth(150)
        self.rpm.setRange(0, 30000)
        self.rpm.setDecimals(0)
        self.rpm.setSuffix(" rpm")
        self.rpm.setValue(SimulatedBackend.nominal_rpm)
        self.rpm.valueChanged.connect(lambda v: setattr(SimulatedBackend, "nominal_rpm", v))
        self.rpm.setToolTip("Reference shaft speed of the simulated machine (saved in the project's hardware settings)")
        rpm.addWidget(self.rpm)
        lay.addLayout(rpm)
        b = _btn("refresh", "Reset all faults")
        b.clicked.connect(self.reset)
        lay.addWidget(b)
        lay.addStretch(1)
        self._t0 = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(500)
        self.ramp.toggled.connect(lambda on: setattr(self, "_t0", time.time() if on else None))

    def _set(self, key, val, lab):
        SimulatedBackend.set_fault(key, val / 100)
        lab.setText(f"{val}%")

    def _tick(self):
        if self._t0 is None:
            return
        frac = (time.time() - self._t0) / (self.ramp_min.value() * 60)
        sev = (math.exp(4 * min(frac, 1.0)) - 1) / (math.exp(4) - 1)
        self.sliders["bearing"].setValue(int(round(sev * 100)))
        if frac >= 1:
            self.ramp.setChecked(False)

    def reset(self):
        self.ramp.setChecked(False)
        for s in self.sliders.values():
            s.setValue(0)


# =============================================================================== playback
class PlaybackBar(QFrame):
    open_requested = Signal()
    analyse_requested = Signal()

    def __init__(self, player, parent=None):
        super().__init__(parent)
        self.player = player
        self.setObjectName("Header")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 6)
        b = _btn("folder", "Open log…", "Open an HDF5 log recorded by HUMS Bench, or a test-data file (TDMS, CSV, MAT, NPZ, WAV)")
        b.clicked.connect(self.open_requested)
        lay.addWidget(b)
        self.file = QLabel("No log loaded")
        self.file.setProperty("muted", True)
        self.file.setMinimumWidth(180)
        lay.addWidget(self.file)
        self.back = QToolButton()
        self.back.setIcon(theme.icon("skip_back"))
        self.back.setToolTip("Rewind")
        self.back.clicked.connect(lambda: player.seek(0))
        lay.addWidget(self.back)
        self.play = QToolButton()
        self.play.setIcon(theme.icon("play", theme.ACCENT_2, 20))
        self.play.setIconSize(QSize(20, 20))
        self.play.setToolTip("Play / pause")
        self.play.clicked.connect(self._toggle)
        lay.addWidget(self.play)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.sliderReleased.connect(self._seek)
        self.slider.sliderMoved.connect(self._preview)
        lay.addWidget(self.slider, 1)
        self.pos = QLabel("00:00 / 00:00")
        self.pos.setMinimumWidth(170)
        lay.addWidget(self.pos)
        self.speed = QComboBox()
        for s in (0.25, 0.5, 1, 2, 5, 10, 20, 50):
            self.speed.addItem(f"{s:g}×", s)
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(lambda: setattr(player, "speed", self.speed.currentData()))
        lay.addWidget(self.speed)
        b = _btn("activity", "Analyse whole file", "Run every indicator and model over the entire log to build full trends")
        b.clicked.connect(self.analyse_requested)
        lay.addWidget(b)
        player.position_changed.connect(self._pos)
        player.state_changed.connect(
            lambda on: self.play.setIcon(theme.icon("pause" if on else "play", theme.ACCENT_2, 20)))

    def set_file(self, name: str):
        self.file.setText(name)

    def _toggle(self):
        self.player.stop() if self.player.playing else self.player.play()

    def _fmt(self, s):
        s = max(s, 0)
        h, r = divmod(int(s), 3600)
        m, sec = divmod(r, 60)
        return f"{h:d}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"

    def _pos(self, pos):
        log = self.player.log
        if log is None:
            return
        d = max(log.duration, 1e-9)
        if not self.slider.isSliderDown():
            self.slider.setValue(int(1000 * pos / d))
        wall = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(log.t_start + pos))
        self.pos.setText(f"{self._fmt(pos)} / {self._fmt(d)}   ·   {wall}")

    def _preview(self, v):
        if self.player.log:
            self.pos.setText(f"→ {self._fmt(v / 1000 * self.player.log.duration)}")

    def _seek(self):
        if self.player.log:
            self.player.seek(self.slider.value() / 1000 * self.player.log.duration)
