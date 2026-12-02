"""Channel, hardware (DAQ task groups) and project-settings dialogs."""
from __future__ import annotations

import copy
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget, QCheckBox)

from hums.core.config import (CHANNEL_KINDS, SENSOR_CLASSES, ChannelConfig, ProjectState,
                              TaskGroupConfig)
from hums.ui import theme

_DISCOVERED: list = []   # cache of physical channels from the last "Discover devices"


def _dspin(v, lo=-1e9, hi=1e9, dec=4, suffix=""):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setValue(v)
    if suffix:
        s.setSuffix(suffix)
    return s


class ChannelDialog(QDialog):
    SIM_PROFILES = ["vibration", "dynamic_pressure", "pressure", "temperature", "speed", "other"]
    SIM_FAULTS = ["", "imbalance", "bearing", "gear", "combustion", "overtemp", "surge", "degradation"]

    def __init__(self, project: ProjectState, ch: Optional[ChannelConfig], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit channel" if ch else "Add channel")
        self.resize(560, 640)
        self.project = project
        self.ch = copy.deepcopy(ch) if ch else ChannelConfig(
            name=f"CH_{len(project.channels) + 1}",
            group_id=project.hardware.groups[0].id if project.hardware.groups else "")
        self.old_name = ch.name if ch else None
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs, 1)

        # ---- general
        g = QWidget()
        f = QFormLayout(g)
        self.name = QLineEdit(self.ch.name)
        f.addRow("Name", self.name)
        self.group = QComboBox()
        for grp in project.hardware.groups:
            self.group.addItem(f"{grp.name}  ({grp.sample_rate:g} S/s)", grp.id)
        self.group.setCurrentIndex(max(self.group.findData(self.ch.group_id), 0))
        f.addRow("Task group / sample clock", self.group)
        self.phys = QComboBox()
        self.phys.setEditable(True)
        self.phys.addItems(_DISCOVERED)
        self.phys.setCurrentText(self.ch.physical_channel)
        f.addRow("Physical channel", self.phys)
        self.kind = QComboBox()
        for k, (t, _) in CHANNEL_KINDS.items():
            self.kind.addItem(t, k)
        self.kind.setCurrentIndex(max(self.kind.findData(self.ch.kind), 0))
        self.kind.currentIndexChanged.connect(self._kind_changed)
        f.addRow("Measurement type", self.kind)
        self.cls = QComboBox()
        self.cls.addItems(SENSOR_CLASSES)
        self.cls.setCurrentText(self.ch.sensor_class)
        f.addRow("Sensor class", self.cls)
        self.units = QLineEdit(self.ch.units)
        f.addRow("Engineering units", self.units)
        self.desc = QLineEdit(self.ch.description)
        f.addRow("Description", self.desc)
        self.enabled = QCheckBox("Enabled")
        self.enabled.setChecked(self.ch.enabled)
        f.addRow("", self.enabled)
        tabs.addTab(g, "General")

        # ---- DAQmx
        d = QWidget()
        f = QFormLayout(d)
        self.min_val = _dspin(self.ch.min_val)
        self.max_val = _dspin(self.ch.max_val)
        f.addRow("Min (DAQmx units)", self.min_val)
        f.addRow("Max (DAQmx units)", self.max_val)
        self.term = QComboBox()
        self.term.addItems(["DEFAULT", "DIFF", "RSE", "NRSE", "PSEUDO_DIFF"])
        self.term.setCurrentText(self.ch.terminal_config)
        f.addRow("Terminal config", self.term)
        self.sens = _dspin(self.ch.sensitivity, 0, 1e6, 3)
        f.addRow("Sensitivity [mV/unit]", self.sens)
        self.excit = _dspin(self.ch.excitation_current * 1000, 0, 100, 3, " mA")
        f.addRow("Excitation current", self.excit)
        self.tc = QComboBox()
        self.tc.addItems(list("JKNRSTBE"))
        self.tc.setCurrentText(self.ch.tc_type)
        f.addRow("Thermocouple type", self.tc)
        self.rtd = QComboBox()
        self.rtd.addItems(["PT_3851", "PT_3750", "PT_3911", "PT_3916", "PT_3920", "PT_3928"])
        self.rtd.setCurrentText(self.ch.rtd_type)
        f.addRow("RTD type", self.rtd)
        self.wires = QSpinBox()
        self.wires.setRange(2, 4)
        self.wires.setValue(self.ch.rtd_wires)
        f.addRow("RTD wires", self.wires)
        sc = QGroupBox("Software scaling: eng = raw × scale + offset")
        sf = QFormLayout(sc)
        self.scale = _dspin(self.ch.scale, -1e9, 1e9, 6)
        self.offset = _dspin(self.ch.offset, -1e9, 1e9, 6)
        sf.addRow("Scale", self.scale)
        sf.addRow("Offset", self.offset)
        h = QHBoxLayout()
        self.eng_lo = _dspin(0.0)
        self.eng_hi = _dspin(10.0)
        b = QPushButton("Set from 4–20 mA range")
        b.clicked.connect(self._from_4_20)
        h.addWidget(QLabel("4 mA ="))
        h.addWidget(self.eng_lo)
        h.addWidget(QLabel("20 mA ="))
        h.addWidget(self.eng_hi)
        sf.addRow(h)
        sf.addRow(b)
        f.addRow(sc)
        tabs.addTab(d, "NI-DAQmx")

        # ---- simulator
        s = QWidget()
        f = QFormLayout(s)
        sim = self.ch.sim or {}
        self.sim_prof = QComboBox()
        self.sim_prof.addItems(self.SIM_PROFILES)
        self.sim_prof.setCurrentText(sim.get("profile", self.ch.sensor_class))
        f.addRow("Profile", self.sim_prof)
        self.sim_level = _dspin(float(sim.get("level", 1.0)))
        f.addRow("Level (mean or 1X amplitude)", self.sim_level)
        self.sim_noise = _dspin(float(sim.get("noise", 0.05)))
        f.addRow("Noise σ", self.sim_noise)
        self.sim_fault = QComboBox()
        self.sim_fault.addItems(self.SIM_FAULTS)
        self.sim_fault.setCurrentText(sim.get("fault", ""))
        f.addRow("Responds to fault", self.sim_fault)
        info = QLabel("Only used by the Simulated backend. Fault severities are set live in the Simulator panel.")
        info.setWordWrap(True)
        info.setProperty("muted", True)
        f.addRow(info)
        tabs.addTab(s, "Simulator")

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._kind_changed(init=True)

    def _kind_changed(self, *_, init=False):
        k = self.kind.currentData()
        self.sens.setEnabled(k in ("accelerometer", "iepe"))
        self.excit.setEnabled(k in ("accelerometer", "iepe", "rtd"))
        self.tc.setEnabled(k == "thermocouple")
        self.rtd.setEnabled(k == "rtd")
        self.wires.setEnabled(k == "rtd")
        self.term.setEnabled(k not in ("thermocouple", "rtd"))
        if not init:
            self.units.setText(CHANNEL_KINDS[k][1])
            defaults = {"accelerometer": (-50, 50), "iepe": (-5, 5), "voltage": (-10, 10),
                        "current": (0.004, 0.02), "thermocouple": (0, 1000), "rtd": (0, 200)}
            lo, hi = defaults[k]
            self.min_val.setValue(lo)
            self.max_val.setValue(hi)
            self.cls.setCurrentText({"accelerometer": "vibration", "iepe": "pressure",
                                     "thermocouple": "temperature", "rtd": "temperature"}.get(k, self.cls.currentText()))

    def _from_4_20(self):
        lo, hi = self.eng_lo.value(), self.eng_hi.value()
        scale = (hi - lo) / 0.016
        self.scale.setValue(scale)
        self.offset.setValue(lo - 0.004 * scale)

    def _accept(self):
        name = self.name.text().strip()
        if not name:
            return
        if any(c.name == name and c.id != self.ch.id for c in self.project.channels):
            QMessageBox.warning(self, "Name", "Channel names must be unique.")
            return
        c = self.ch
        c.name = name
        c.group_id = self.group.currentData() or ""
        c.physical_channel = self.phys.currentText().strip()
        c.kind = self.kind.currentData()
        c.sensor_class = self.cls.currentText()
        c.units = self.units.text()
        c.description = self.desc.text()
        c.enabled = self.enabled.isChecked()
        c.min_val, c.max_val = self.min_val.value(), self.max_val.value()
        c.terminal_config = self.term.currentText()
        c.sensitivity = self.sens.value()
        c.excitation_current = self.excit.value() / 1000
        c.tc_type, c.rtd_type, c.rtd_wires = self.tc.currentText(), self.rtd.currentText(), self.wires.value()
        c.scale, c.offset = self.scale.value(), self.offset.value()
        c.sim = dict(c.sim or {}, profile=self.sim_prof.currentText(), level=self.sim_level.value(),
                     noise=self.sim_noise.value(), fault=self.sim_fault.currentText())
        self.result_cfg = c
        self.accept()


class HardwareDialog(QDialog):
    """Backend selection + task groups (sample clocks) + device discovery."""

    def __init__(self, project: ProjectState, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hardware & acquisition")
        self.resize(760, 560)
        self.project = project
        self.groups = copy.deepcopy(project.hardware.groups)
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.backend = QComboBox()
        self.backend.addItem("Simulated (no hardware)", "simulated")
        self.backend.addItem("NI-DAQmx (cDAQ / PXI)", "nidaqmx")
        self.backend.setCurrentIndex(max(self.backend.findData(project.hardware.backend), 0))
        f.addRow("Acquisition backend", self.backend)
        lay.addLayout(f)

        g = QGroupBox("Task groups – one hardware sample clock each")
        gl = QVBoxLayout(g)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Sample rate [S/s]", "Read block [s]", "RAM buffer [s]"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        gl.addWidget(self.table)
        h = QHBoxLayout()
        b = QPushButton(theme.icon("plus"), "Add group")
        b.clicked.connect(self._add)
        h.addWidget(b)
        b = QPushButton(theme.icon("trash"), "Remove group")
        b.clicked.connect(self._remove)
        h.addWidget(b)
        h.addStretch(1)
        gl.addLayout(h)
        tip = QLabel("Tip: put dynamic sensors (accelerometers, dynamic pressure) on a fast clock "
                     "(e.g. 25.6 kS/s on NI 9234) and slow sensors (thermocouples, 4–20 mA) on a slow one. "
                     "cDAQ chassis run several AI tasks concurrently.")
        tip.setWordWrap(True)
        tip.setProperty("muted", True)
        gl.addWidget(tip)
        lay.addWidget(g, 1)

        d = QGroupBox("NI devices")
        dl = QVBoxLayout(d)
        b = QPushButton(theme.icon("refresh"), "Discover devices")
        b.clicked.connect(self._discover)
        dl.addWidget(b, 0, Qt.AlignLeft)
        self.devlist = QListWidget()
        self.devlist.setMaximumHeight(140)
        dl.addWidget(self.devlist)
        lay.addWidget(d)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._fill()

    def _fill(self):
        self.table.setRowCount(len(self.groups))
        for r, g in enumerate(self.groups):
            for c, v in enumerate([g.name, g.sample_rate, g.read_block_s, g.buffer_s]):
                it = QTableWidgetItem(str(v))
                it.setData(Qt.UserRole, g.id)
                self.table.setItem(r, c, it)

    def _read(self):
        for r, g in enumerate(self.groups):
            try:
                g.name = self.table.item(r, 0).text()
                g.sample_rate = float(self.table.item(r, 1).text())
                g.read_block_s = float(self.table.item(r, 2).text())
                g.buffer_s = float(self.table.item(r, 3).text())
            except ValueError:
                raise ValueError(f"Invalid number in row {r + 1}")

    def _add(self):
        self._read()
        self.groups.append(TaskGroupConfig(name=f"Group {len(self.groups) + 1}", sample_rate=1000.0))
        self._fill()

    def _remove(self):
        r = self.table.currentRow()
        if r < 0:
            return
        gid = self.groups[r].id
        used = [c.name for c in self.project.channels if c.group_id == gid]
        if used and QMessageBox.question(self, "Remove group",
                                         f"{len(used)} channel(s) use this group and will be unassigned. Continue?") != QMessageBox.Yes:
            return
        self._read()
        self.groups.pop(r)
        self._fill()

    def _discover(self):
        global _DISCOVERED
        from hums.core.acquisition import discover_ni_devices
        self.devlist.clear()
        try:
            devs = discover_ni_devices()
        except Exception as exc:
            self.devlist.addItem(f"NI-DAQmx not available: {exc}")
            return
        if not devs:
            self.devlist.addItem("No devices found (check NI MAX).")
        _DISCOVERED = []
        for d in devs:
            self.devlist.addItem(f"{d['name']}  –  {d['product']}  ({len(d['ai'])} AI)")
            _DISCOVERED += d["ai"]

    def _accept(self):
        try:
            self._read()
        except ValueError as e:
            QMessageBox.warning(self, "Invalid", str(e))
            return
        self.result = (self.backend.currentData(), self.groups)
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, project: ProjectState, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Project settings")
        self.resize(620, 520)
        self.project = project
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.name = QLineEdit(project.name)
        f.addRow("Asset / project name", self.name)
        self.desc = QPlainTextEdit(project.description)
        self.desc.setMaximumHeight(70)
        f.addRow("Description", self.desc)
        self.eval = _dspin(project.eval_interval_s, 0.05, 60, 2, " s")
        f.addRow("Indicator evaluation interval", self.eval)
        lay.addLayout(f)
        g = QGroupBox("Logging (HDF5)")
        gf = QFormLayout(g)
        h = QHBoxLayout()
        self.dir = QLineEdit(project.logging.directory)
        b = QPushButton("…")
        b.setFixedWidth(32)
        b.clicked.connect(self._browse)
        h.addWidget(self.dir, 1)
        h.addWidget(b)
        gf.addRow("Directory", h)
        self.prefix = QLineEdit(project.logging.file_prefix)
        gf.addRow("File prefix", self.prefix)
        self.rotate = _dspin(project.logging.rotate_minutes, 0, 1e5, 1, " min")
        gf.addRow("New file every (0 = never)", self.rotate)
        self.log_ind = QCheckBox("Also log indicator values and events")
        self.log_ind.setChecked(project.logging.log_indicators)
        gf.addRow("", self.log_ind)
        lay.addWidget(g)
        g2 = QGroupBox("Plug-in directories (one per line, relative to the project file)")
        gl = QVBoxLayout(g2)
        self.plugins = QPlainTextEdit("\n".join(project.plugin_dirs))
        self.plugins.setMaximumHeight(80)
        gl.addWidget(self.plugins)
        lay.addWidget(g2)
        lay.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Log directory", self.dir.text())
        if d:
            self.dir.setText(d)

    def apply(self):
        p = self.project
        p.name = self.name.text().strip() or p.name
        p.description = self.desc.toPlainText()
        p.eval_interval_s = self.eval.value()
        p.logging.directory = self.dir.text()
        p.logging.file_prefix = self.prefix.text() or "hums"
        p.logging.rotate_minutes = self.rotate.value()
        p.logging.log_indicators = self.log_ind.isChecked()
        p.plugin_dirs = [l.strip() for l in self.plugins.toPlainText().splitlines() if l.strip()]
