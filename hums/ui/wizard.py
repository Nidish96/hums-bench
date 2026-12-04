"""Setup wizard: guides a new user from an empty project to a working monitoring
configuration (hardware → channels → subcomponents → bearings & gears → indicators →
picture & logging → summary)."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget, QWizard,
                               QWizardPage)

from hums.core import registry
from hums.core.config import (SUBCOMPONENT_KINDS, ChannelConfig, HardwareConfig, ProjectState,
                              SubcomponentConfig, TaskGroupConfig, new_id)
from hums.core.defaults import TEMPLATES
from hums.core.machinery import gear_info
from hums.core.recommend import (SENSOR_PRESETS, apply_preset, module_prefix, next_physical,
                                 preferred_group, suggest_indicators)
from hums.ui import theme
from hums.ui.dialogs.forms import CheckList
from hums.ui.dialogs.machinery import KinematicsEditor, SuggestionTree
from hums.ui.widgets.common import LogoWidget

STEPS = ["Start", "Hardware", "Sensors & channels", "Subcomponents", "Bearings & gears",
         "Indicators", "Picture & logging", "Finish"]

from hums.ui.dialogs.hardware import GROUP_PRESETS  # noqa: E402  (shared with the hardware dialog)


def _hint(text: str) -> QLabel:
    l = QLabel(text)
    l.setWordWrap(True)
    l.setTextFormat(Qt.RichText)
    l.setObjectName("Hint")
    return l


class _Page(QWizardPage):
    def __init__(self, wiz: "SetupWizard", title: str, subtitle: str):
        super().__init__()
        self.wiz = wiz
        self.setTitle(title)
        self.setSubTitle(subtitle)

    @property
    def project(self) -> ProjectState:
        return self.wiz.project


# =============================================================================== 1. start
class StartPage(_Page):
    def __init__(self, wiz, current: Optional[ProjectState]):
        super().__init__(wiz, "Welcome to the HUMS Bench setup",
                         "Choose a starting point. Every later step can be changed again – here or in the main window.")
        self.current = current
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(LogoWidget(height=56))
        intro = QLabel("<b>This wizard walks you through:</b><br>"
                       "① the acquisition hardware &nbsp; ② your sensors &nbsp; ③ the machine's subcomponents &nbsp; "
                       "④ bearings and gears &nbsp; ⑤ recommended fault indicators &nbsp; ⑥ the asset picture and logging.")
        intro.setWordWrap(True)
        top.addWidget(intro, 1)
        lay.addLayout(top)
        g = QGroupBox("Starting point")
        gl = QVBoxLayout(g)
        self.bg = QButtonGroup(self)
        self.opts = []
        for i, name in enumerate(TEMPLATES):
            rb = QRadioButton({"Blank project": "Blank project – start from scratch"}.get(name, f"Template: {name}"))
            self.bg.addButton(rb, i)
            gl.addWidget(rb)
            self.opts.append(("template", name))
        if current is not None:
            rb = QRadioButton(f"Edit the current project (“{current.name}”)")
            self.bg.addButton(rb, len(self.opts))
            gl.addWidget(rb)
            self.opts.append(("current", None))
        self.bg.button(0).setChecked(True)
        lay.addWidget(g)
        f = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. GT-2 test bed, Compressor train B")
        self.desc = QLineEdit()
        f.addRow("Asset name", self.name)
        f.addRow("Description", self.desc)
        lay.addLayout(f)
        lay.addWidget(_hint("<b>Tip:</b> templates are a quick way to see a complete configuration – "
                            "pick one, then adapt each step to your machine. The demo templates use the "
                            "<i>simulator</i>, so they run without hardware."))
        lay.addStretch(1)
        self._built_key = None
        self.bg.idToggled.connect(self._fill_name)
        self._fill_name()

    def _fill_name(self, *_):
        kind, name = self.opts[self.bg.checkedId()]
        if kind == "current":
            self.name.setText(self.current.name)
            self.desc.setText(self.current.description)
        elif name != "Blank project":
            self.name.setText(name.replace(" (demo)", ""))

    def validatePage(self):
        key = self.bg.checkedId()
        if key != self._built_key:
            kind, name = self.opts[key]
            if kind == "current":
                p = self.current.clone()
            elif TEMPLATES[name] is None:
                p = ProjectState(name="New asset", hardware=HardwareConfig(backend="simulated", groups=[]))
            else:
                p = TEMPLATES[name]()
            self.wiz.project = p
            self._built_key = key
        self.project.name = self.name.text().strip() or self.project.name
        self.project.description = self.desc.text().strip() or self.project.description
        return True


# =============================================================================== 2. hardware
class HardwarePage(_Page):
    def __init__(self, wiz):
        super().__init__(wiz, "Acquisition hardware",
                         "Select the backend and define task groups – one hardware sample clock each.")
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        g = QGroupBox("Backend")
        gl = QVBoxLayout(g)
        self.sim = QRadioButton("Simulator – no hardware, generates realistic signals with fault injection")
        self.ni = QRadioButton("NI-DAQmx – CompactDAQ (cDAQ) or PXI")
        gl.addWidget(self.sim)
        gl.addWidget(self.ni)
        self.sim_row = QWidget()
        h = QHBoxLayout(self.sim_row)
        h.setContentsMargins(24, 0, 0, 0)
        h.addWidget(QLabel("Simulated shaft speed"))
        self.sim_rpm = QDoubleSpinBox()
        self.sim_rpm.setRange(1, 1e6)
        self.sim_rpm.setDecimals(0)
        self.sim_rpm.setSuffix(" rpm")
        self.sim_rpm.setToolTip("Speed of the simulated machine – only used by the simulator")
        h.addWidget(self.sim_rpm)
        h.addStretch(1)
        gl.addWidget(self.sim_row)
        self.sim.toggled.connect(self.sim_row.setVisible)
        dh = QHBoxLayout()
        self.disc_btn = QPushButton(theme.icon("refresh"), "Discover NI devices")
        self.disc_btn.clicked.connect(self._discover)
        dh.addWidget(self.disc_btn)
        self.disc_lbl = QLabel("")
        self.disc_lbl.setProperty("muted", True)
        dh.addWidget(self.disc_lbl, 1)
        gl.addLayout(dh)
        self.devlist = QListWidget()
        self.devlist.setMaximumHeight(90)
        gl.addWidget(self.devlist)
        left.addWidget(g)
        g2 = QGroupBox("Task groups (sample clocks) – presets are starting points; edit any value in the table")
        g2l = QVBoxLayout(g2)
        self.table_host = QVBoxLayout()
        g2l.addLayout(self.table_host)
        self.table = None
        bl = QHBoxLayout()
        bl.addWidget(QLabel("Add:"))
        for label, *_ in GROUP_PRESETS:
            b = QPushButton(theme.icon("plus"), label)
            b.clicked.connect(lambda _=False, lab=label: self._add_preset(lab))
            bl.addWidget(b)
        b = QPushButton(theme.icon("plus"), "Custom")
        b.clicked.connect(lambda: self._add("Group", 1000.0, 0.1, 30.0))
        bl.addWidget(b)
        g2l.addLayout(bl)
        bl2 = QHBoxLayout()
        b = QPushButton(theme.icon("trash"), "Remove selected")
        b.clicked.connect(self._remove)
        bl2.addWidget(b)
        bl2.addStretch(1)
        g2l.addLayout(bl2)
        left.addWidget(g2, 1)
        lay.addLayout(left, 3)
        lay.addWidget(_hint(
            "<b>Choosing sample rates</b><br><br>"
            "• <b>Vibration</b>: sample rate ≥ 2.56 × the highest frequency of interest. Gear-mesh frequency "
            "(GMF = teeth × shaft Hz) and its 2nd–3rd harmonics, and the bearing resonance band used for "
            "envelope analysis (typically 2–10 kHz), must fit below fs/2.<br><br>"
            "• <b>Static pressure / speed</b>: 100–1000 S/s is plenty; use ≥ 100 S/s if you want surge detection.<br><br>"
            "• <b>Temperature</b>: 1–10 S/s.<br><br>"
            "• A cDAQ chassis runs up to three AI timing engines concurrently, so three groups (dynamic, process, "
            "thermal) is a common layout. On PXI each device has its own clock.<br><br>"
            "• <b>RAM buffer</b>: how many seconds are kept for plotting/analysis; must exceed the longest "
            "indicator window."), 2)

    def initializePage(self):
        hw = self.project.hardware
        self.sim.setChecked(hw.backend == "simulated")
        self.ni.setChecked(hw.backend == "nidaqmx")
        self.sim_rpm.setValue(hw.sim_rpm)
        self.sim_row.setVisible(hw.backend == "simulated")
        from hums.ui.widgets.editors import TaskGroupTable
        if self.table is not None:
            self.table.setParent(None)
        self.table = TaskGroupTable(self.project.hardware.groups, self.project)
        self.table_host.addWidget(self.table)

    def _add_preset(self, label):
        _, name, fs, blk, buf, _ = next(p for p in GROUP_PRESETS if p[0] == label)
        self._add(name, fs, blk, buf)

    def _add(self, name, fs, blk, buf):
        names = {g.name for g in self.project.hardware.groups}
        base, k = name, 2
        while name in names:
            name = f"{base} {k}"
            k += 1
        self.table.add_group(TaskGroupConfig(name=name, sample_rate=fs, read_block_s=blk, buffer_s=buf))

    def _remove(self):
        g = self.table.remove_selected()
        if g is not None:
            for c in self.project.channels:
                if c.group_id == g.id:
                    c.group_id = ""

    def _discover(self):
        from hums.core.acquisition import discover_ni_devices
        self.devlist.clear()
        try:
            devs = discover_ni_devices()
        except Exception as exc:
            self.disc_lbl.setText(f"NI-DAQmx not available ({type(exc).__name__}). Install the driver from ni.com.")
            return
        self.wiz.discovered = [a for d in devs for a in d["ai"]]
        for d in devs:
            self.devlist.addItem(f"{d['name']} – {d['product']} ({len(d['ai'])} AI)")
        self.disc_lbl.setText(f"{len(devs)} device(s), {len(self.wiz.discovered)} analog inputs found")
        if devs:
            self.ni.setChecked(True)

    def validatePage(self):
        if not self.project.hardware.groups:
            QMessageBox.warning(self, "Task groups", "Add at least one task group (e.g. click “Dynamic – 25.6 kS/s”).")
            return False
        self.project.hardware.backend = "simulated" if self.sim.isChecked() else "nidaqmx"
        self.project.hardware.sim_rpm = self.sim_rpm.value()
        return True


# =============================================================================== 3. channels
class ChannelsPage(_Page):
    COLS = ["Name", "Sensor type", "Task group", "Physical channel", "Units", "Sensitivity / calibration"]

    def __init__(self, wiz):
        super().__init__(wiz, "Sensors & channels",
                         "Add every sensor you have wired. Pick a sensor type – sensible DAQmx settings are filled in.")
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Add"))
        self.count = QSpinBox()
        self.count.setRange(1, 64)
        bar.addWidget(self.count)
        bar.addWidget(QLabel("×"))
        self.preset = QComboBox()
        self.preset.addItems(list(SENSOR_PRESETS))
        bar.addWidget(self.preset, 1)
        bar.addWidget(QLabel("named"))
        self.prefix = QLineEdit("ACC")
        self.prefix.setMaximumWidth(140)
        bar.addWidget(self.prefix)
        b = QPushButton(theme.icon("plus"), "Add")
        b.setObjectName("Primary")
        b.clicked.connect(self._add)
        bar.addWidget(b)
        lay.addLayout(bar)
        self.preset.currentTextChanged.connect(self._prefix_for)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        for col, wdt in enumerate((130, 230, 175, 170, 50)):
            self.table.setColumnWidth(col, wdt)
        hh.setStretchLastSection(True)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        lay.addWidget(self.table, 1)
        h = QHBoxLayout()
        b = QPushButton(theme.icon("trash"), "Remove selected")
        b.clicked.connect(self._remove)
        h.addWidget(b)
        b = QPushButton(theme.icon("settings"), "Advanced settings…")
        b.setToolTip("Full channel dialog: ranges, sensitivity, excitation, scaling, simulator profile")
        b.clicked.connect(self._advanced)
        h.addWidget(b)
        h.addStretch(1)
        lay.addLayout(h)
        lay.addWidget(_hint(
            "<b>Naming:</b> use names that say <i>where</i> and <i>what</i>, e.g. <code>GBX_IN_ACC_X</code>, "
            "<code>EGT_3</code>, <code>LUBE_P</code> – they appear everywhere. "
            "<b>Physical channel</b> is the NI name from NI MAX (<code>cDAQ1Mod1/ai0</code>, "
            "<code>PXI1Slot3/ai2</code>); it auto-increments as you add sensors. "
            "<i>Advanced settings</i> holds the remaining DAQmx details (input range, terminal configuration, "
            "excitation)."
            "<br><b>Calibration</b> is editable right in the table: sensitivity (mV/g or mV/unit) for IEPE sensors, "
            "the 4 mA / 20 mA values for transmitters, scale / offset for voltages, and the type for "
            "thermocouples / RTDs. Presets only provide typical starting values."))

    def _prefix_for(self, preset):
        self.prefix.setText({"Accel": "ACC", "Dynam": "DYN_P", "Press": "P", "Therm": "TC", "RTD P": "RTD",
                             "Speed": "SPEED", "Volta": "V"}.get(preset[:5], "CH"))

    def initializePage(self):
        self._fill()

    def _preset_of(self, c: ChannelConfig) -> str:
        for name, p in SENSOR_PRESETS.items():
            if p["kind"] == c.kind and p["units"] == c.units and abs(p.get("sensitivity", c.sensitivity) - c.sensitivity) < 1e-9:
                return name
        return "(custom)"

    def _fill(self):
        p = self.project
        self.table.blockSignals(True)
        self.table.setRowCount(len(p.channels))
        for r, c in enumerate(p.channels):
            it = QTableWidgetItem(c.name)
            self.table.setItem(r, 0, it)
            pc = QComboBox()
            pc.addItems(["(custom)"] + list(SENSOR_PRESETS))
            pc.setCurrentText(self._preset_of(c))
            pc.currentTextChanged.connect(lambda t, ch=c: self._set_preset(ch, t))
            self.table.setCellWidget(r, 1, pc)
            gc = QComboBox()
            for g in p.hardware.groups:
                gc.addItem(f"{g.name} ({g.sample_rate:g} S/s)", g.id)
            gc.setCurrentIndex(max(gc.findData(c.group_id), 0))
            c.group_id = gc.currentData() or ""
            gc.currentIndexChanged.connect(lambda _, ch=c, w=gc: setattr(ch, "group_id", w.currentData()))
            self.table.setCellWidget(r, 2, gc)
            ph = QComboBox()
            ph.setEditable(True)
            ph.addItems(self.wiz.discovered)
            ph.setCurrentText(c.physical_channel)
            ph.currentTextChanged.connect(lambda t, ch=c: setattr(ch, "physical_channel", t.strip()))
            self.table.setCellWidget(r, 3, ph)
            self.table.setItem(r, 4, QTableWidgetItem(c.units))
            from hums.ui.widgets.editors import CalibrationEditor
            self.table.setCellWidget(r, 5, CalibrationEditor(c, spin_width=118))
        self.table.blockSignals(False)
        if not getattr(self, "_connected", False):
            self.table.itemChanged.connect(self._edited)
            self._connected = True

    def _edited(self, item):
        c = self.project.channels[item.row()]
        if item.column() == 4:
            c.units = item.text()
            self._fill()               # calibration editor shows the units
            return
        if item.column() == 0:
            new = item.text().strip()
            if new and new != c.name:
                if self.project.channel(new):
                    QMessageBox.warning(self, "Name", f"“{new}” already exists.")
                    item.setText(c.name)
                    return
                self.project.rename_channel(c.name, new)
                c.name = new
        elif item.column() == 4:
            c.units = item.text()

    def _set_preset(self, ch, preset):
        if preset in SENSOR_PRESETS:
            apply_preset(ch, preset)
            ch.group_id = preferred_group(self.project, preset)
            self._fill()

    def _add(self):
        p = self.project
        preset = self.preset.currentText()
        existing_phys = [c.physical_channel for c in p.channels]
        n0 = sum(1 for c in p.channels if c.name.startswith(self.prefix.text())) + 1
        for k in range(self.count.value()):
            name = f"{self.prefix.text()}_{n0 + k}"
            while p.channel(name):
                n0 += 1
                name = f"{self.prefix.text()}_{n0 + k}"
            ch = ChannelConfig(name=name)
            apply_preset(ch, preset)
            ch.group_id = preferred_group(p, preset)
            ch.physical_channel = next_physical(existing_phys, self.wiz.discovered, module_prefix(p, ch.group_id))
            existing_phys.append(ch.physical_channel)
            p.channels.append(ch)
        self._fill()
        self.table.scrollToBottom()

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            name = self.project.channels.pop(r).name
            for s in self.project.subcomponents:
                s.channels = [c for c in s.channels if c != name]
        self._fill()

    def _advanced(self):
        from hums.ui.dialogs.hardware import ChannelDialog
        r = self.table.currentRow()
        if r < 0:
            return
        ch = self.project.channels[r]
        d = ChannelDialog(self.project, ch, self)
        if d.exec() == QDialog.Accepted:
            if d.result_cfg.name != ch.name:
                self.project.rename_channel(ch.name, d.result_cfg.name)
            self.project.channels[r] = d.result_cfg
            self._fill()

    def validatePage(self):
        if not self.project.channels:
            QMessageBox.warning(self, "Channels", "Add at least one sensor.")
            return False
        if any(not c.group_id for c in self.project.channels):
            QMessageBox.warning(self, "Channels", "Every channel needs a task group.")
            return False
        return True


# =============================================================================== 4. subcomponents
class SubcomponentsPage(_Page):
    def __init__(self, wiz):
        super().__init__(wiz, "Subcomponents",
                         "Split the asset into the parts you want to monitor. Each becomes a tab and a card on the overview.")
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select)
        left.addWidget(self.list, 1)
        h = QHBoxLayout()
        self.kind_add = QComboBox()
        for k, t in SUBCOMPONENT_KINDS.items():
            self.kind_add.addItem(t, k)
        h.addWidget(self.kind_add, 1)
        b = QPushButton(theme.icon("plus"), "Add")
        b.setObjectName("Primary")
        b.clicked.connect(self._add)
        h.addWidget(b)
        b = QPushButton(theme.icon("trash"), "")
        b.setToolTip("Remove selected")
        b.clicked.connect(self._remove)
        h.addWidget(b)
        left.addLayout(h)
        lay.addLayout(left, 2)

        self.detail = QGroupBox("Details")
        f = QFormLayout(self.detail)
        self.name = QLineEdit()
        self.name.editingFinished.connect(self._store)
        f.addRow("Name", self.name)
        self.kind = QComboBox()
        for k, t in SUBCOMPONENT_KINDS.items():
            self.kind.addItem(t, k)
        self.kind.currentIndexChanged.connect(self._store)
        f.addRow("Type", self.kind)
        self.speed = QComboBox()
        self.speed.currentIndexChanged.connect(self._store)
        f.addRow("Speed channel", self.speed)
        self.rpm = QDoubleSpinBox()
        self.rpm.setRange(0, 1e6)
        self.rpm.setDecimals(0)
        self.rpm.setSuffix(" rpm")
        self.rpm.setSpecialValueText("not set")
        self.rpm.setToolTip("Rated / typical running speed of the reference shaft. Used when there is no speed "
                            "channel, and as the reference for indicator suggestions and the kinematics preview.")
        self.rpm.valueChanged.connect(self._store)
        f.addRow("Nominal speed", self.rpm)
        self.ch_host = QVBoxLayout()
        f.addRow("Channels", self.ch_host)
        self.checklist = None
        lay.addWidget(self.detail, 3)
        lay.addWidget(_hint(
            "<b>Typical breakdown</b><br><br>Gas turbine: compressor · combustor · turbine · gearbox · "
            "lube &amp; usage.<br>Test rig: motor · gearbox · load bearing.<br><br>"
            "A channel may belong to several subcomponents (e.g. the speed sensor).<br><br>"
            "<b>Speed</b> is needed for shaft orders, bearing defect frequencies and gear mesh "
            "frequencies. Choose a tacho channel (rpm) or type the nominal speed; for gearboxes use the "
            "<i>input</i> shaft speed."), 2)
        self._busy = False

    def initializePage(self):
        self._refresh_list()

    def _refresh_list(self, select=0):
        self.list.blockSignals(True)
        self.list.clear()
        for s in self.project.subcomponents:
            it = QListWidgetItem(theme.dot_icon(s.color), f"{s.name}   ·   {SUBCOMPONENT_KINDS.get(s.kind, s.kind)}")
            self.list.addItem(it)
        self.list.blockSignals(False)
        if self.project.subcomponents:
            self.list.setCurrentRow(min(select, len(self.project.subcomponents) - 1))
            self._select(self.list.currentRow())
        self.detail.setEnabled(bool(self.project.subcomponents))

    def _cur(self) -> Optional[SubcomponentConfig]:
        r = self.list.currentRow()
        return self.project.subcomponents[r] if 0 <= r < len(self.project.subcomponents) else None

    def _select(self, row):
        s = self._cur()
        if s is None:
            return
        self._busy = True
        self.name.setText(s.name)
        self.kind.setCurrentIndex(max(self.kind.findData(s.kind), 0))
        self.speed.clear()
        self.speed.addItem("(none – use nominal speed)", "")
        for c in self.project.channels:
            if c.sensor_class == "speed" or c.name == s.speed_channel:
                self.speed.addItem(c.name, c.name)
        self.speed.setCurrentIndex(max(self.speed.findData(s.speed_channel), 0))
        self.rpm.setValue(s.nominal_rpm)
        if self.checklist:
            self.checklist.setParent(None)
        self.checklist = CheckList([c.name for c in self.project.channels], s.channels)
        self.checklist.setMinimumHeight(220)
        self.checklist.itemChanged.connect(lambda _: self._store())
        self.ch_host.addWidget(self.checklist)
        self._busy = False

    def _store(self, *_):
        s = self._cur()
        if s is None or self._busy:
            return
        s.name = self.name.text().strip() or s.name
        s.kind = self.kind.currentData()
        s.speed_channel = self.speed.currentData() or ""
        s.nominal_rpm = self.rpm.value()
        if self.checklist:
            s.channels = self.checklist.checked()
            if s.speed_channel and s.speed_channel not in s.channels:
                s.channels.append(s.speed_channel)
            s.plot.channels = [c for c in s.plot.channels if c in s.channels] or \
                [c for c in s.channels if self.project.channel(c) and self.project.channel(c).sensor_class in ("vibration", "pressure")][:2] or s.channels[:1]
        it = self.list.currentItem()
        if it:
            it.setText(f"{s.name}   ·   {SUBCOMPONENT_KINDS.get(s.kind, s.kind)}")

    def _add(self):
        kind = self.kind_add.currentData()
        n = len(self.project.subcomponents)
        name = SUBCOMPONENT_KINDS[kind]
        if any(s.name == name for s in self.project.subcomponents):
            name = f"{name} {n + 1}"
        spd = next((c.name for c in self.project.channels if c.sensor_class == "speed"), "")
        hw = self.project.hardware
        s = SubcomponentConfig(name=name, kind=kind, color=theme.PLOT_COLORS[n % len(theme.PLOT_COLORS)],
                               nominal_rpm=hw.sim_rpm if hw.backend == "simulated" else 0.0,
                               speed_channel=spd, marker_pos=[0.12 + 0.19 * (n % 5), 0.5 + 0.25 * (n // 5)])
        self.project.subcomponents.append(s)
        self._refresh_list(select=len(self.project.subcomponents) - 1)

    def _remove(self):
        r = self.list.currentRow()
        if r >= 0:
            self.project.subcomponents.pop(r)
            self._refresh_list(select=r)

    def validatePage(self):
        self._store()
        if not self.project.subcomponents:
            QMessageBox.warning(self, "Subcomponents", "Add at least one subcomponent.")
            return False
        empty = [s.name for s in self.project.subcomponents if not s.channels]
        if empty:
            return QMessageBox.question(self, "No channels", f"{', '.join(empty)} has no channels. Continue anyway?") \
                == QMessageBox.Yes
        return True


# =============================================================================== 5. kinematics
class KinematicsPage(_Page):
    def __init__(self, wiz):
        super().__init__(wiz, "Bearings & gears",
                         "Describe the rolling-element bearings and gear stages – the tool then knows their "
                         "defect and mesh frequencies. Skip subcomponents that have none.")
        lay = QVBoxLayout(self)
        h = QHBoxLayout()
        h.addWidget(QLabel("Subcomponent"))
        self.combo = QComboBox()
        self.combo.currentIndexChanged.connect(self._show)
        h.addWidget(self.combo, 1)
        self.summary = QLabel()
        self.summary.setProperty("muted", True)
        h.addWidget(self.summary, 2)
        lay.addLayout(h)
        self.host = QVBoxLayout()
        lay.addLayout(self.host, 1)
        lay.addWidget(_hint(
            "<b>Bearings:</b> enter n (number of balls/rollers), ball diameter d, pitch diameter D and contact "
            "angle from the manufacturer's data sheet – or type the defect-frequency multipliers (BPFO×, BPFI×…) "
            "if the catalogue lists those. <b>Shaft ratio</b> is 1 for bearings on the reference shaft; for a "
            "gearbox output shaft it is z_in/z_out. <b>Gears:</b> z_in is the driving gear on the input shaft. "
            "Prefer tooth counts without a common factor (hunting-tooth design); a common factor is flagged. "
            "Check that GMF (and ideally 2×GMF) is below half the sample rate."))
        self.editor = None

    def initializePage(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        for s in self.project.subcomponents:
            self.combo.addItem(f"{s.name} ({SUBCOMPONENT_KINDS.get(s.kind, s.kind)})", s.id)
        idx = next((i for i, s in enumerate(self.project.subcomponents) if s.kind in ("gearbox", "bearing", "motor", "pump")), 0)
        self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)
        self._show()

    def _show(self, *_):
        s = self.project.subcomponent(self.combo.currentData())
        if s is None:
            return
        if self.editor:
            self.editor.setParent(None)
        self.editor = KinematicsEditor(s, self.project.reference_rpm(s, 3000.0))
        self.editor.changed.connect(self._summary)
        self.host.addWidget(self.editor)
        self._summary()

    def _summary(self):
        nb = sum(len(s.bearings) for s in self.project.subcomponents)
        ng = sum(len(s.gears) for s in self.project.subcomponents)
        self.summary.setText(f"Whole asset: {nb} bearing(s), {ng} gear stage(s)")


# =============================================================================== 6. indicators
class IndicatorsPage(_Page):
    def __init__(self, wiz):
        super().__init__(wiz, "Recommended indicators",
                         "Suggested from each subcomponent's type, sensors and bearings / gears. Untick what you don't "
                         "want; hover for the reasoning. You can add or edit indicators any time later.")
        lay = QVBoxLayout(self)
        self.keep = QCheckBox("Keep indicators that already exist (from the template / current project)")
        self.keep.setChecked(True)
        lay.addWidget(self.keep)
        self.tree = SuggestionTree()
        lay.addWidget(self.tree, 1)
        lay.addWidget(_hint(
            "Thresholds shown are generic starting points (e.g. ISO 20816 velocity zones, kurtosis 4/6). "
            f"Items marked <b style='color:{theme.ACCENT_2}'>baseline</b> have no universal limit – after running the machine "
            "in a known-good state, open the tab and click <b>Baseline</b> to derive limits from its own "
            "statistics. <b>Models</b> (your LSTM/CNN) are added from each tab with <b>＋ Model</b>."))

    def initializePage(self):
        groups = []
        usage = any(i.type_id == "operating_hours" for s in self.project.subcomponents for i in s.indicators)
        for s in self.project.subcomponents:
            existing = {(i.type_id, tuple(i.channels), repr(sorted((k, v) for k, v in i.params.items() if k != "__state__")))
                        for i in s.indicators}
            sugg = [(c, w) for c, w in suggest_indicators(self.project, s, skip_usage=usage)
                    if (c.type_id, tuple(c.channels), repr(sorted(c.params.items()))) not in existing]
            usage = usage or any(c.type_id == "operating_hours" for c, _ in sugg)
            groups.append((s, sugg))
        self.tree.populate(groups)

    def validatePage(self):
        chosen = self.tree.selected()
        for s in self.project.subcomponents:
            if not self.keep.isChecked():
                s.indicators = []
                for m in s.models:
                    m.features = []
            labels = {i.label for i in s.indicators}
            for cfg in chosen.get(s.id, []):
                c = copy.deepcopy(cfg)
                c.id = new_id("ind_")
                base, k = c.label, 2
                while c.label in labels:
                    c.label = f"{base} ({k})"
                    k += 1
                labels.add(c.label)
                s.indicators.append(c)
        return True


# =============================================================================== 7. picture & logging
class PicturePage(_Page):
    def __init__(self, wiz):
        super().__init__(wiz, "Asset picture & logging",
                         "The overview shows your asset with one status marker per subcomponent.")
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        g = QGroupBox("Asset picture")
        gl = QVBoxLayout(g)
        h = QHBoxLayout()
        self.img = QLineEdit()
        self.img.setPlaceholderText("(built-in schematic placeholder)")
        h.addWidget(self.img, 1)
        b = QPushButton(theme.icon("image"), "Browse…")
        b.clicked.connect(self._browse)
        h.addWidget(b)
        gl.addLayout(h)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(220)
        self.preview.setObjectName("Desc")
        gl.addWidget(self.preview, 1)
        n = QLabel("After finishing, click <b>Arrange markers</b> on the Overview and drag each marker onto its part.")
        n.setWordWrap(True)
        n.setProperty("muted", True)
        gl.addWidget(n)
        left.addWidget(g, 1)
        gs = QGroupBox("Subcomponent pictures (optional – e.g. a close-up of the gearbox with sensor positions)")
        gsl = QVBoxLayout(gs)
        self.sub_table = QTableWidget(0, 3)
        self.sub_table.setHorizontalHeaderLabels(["Subcomponent", "Picture", ""])
        self.sub_table.verticalHeader().setVisible(False)
        self.sub_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.sub_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.sub_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.sub_table.setMaximumHeight(150)
        gsl.addWidget(self.sub_table)
        left.addWidget(gs)
        g2 = QGroupBox("Logging (HDF5)")
        f = QFormLayout(g2)
        h2 = QHBoxLayout()
        self.logdir = QLineEdit()
        h2.addWidget(self.logdir, 1)
        b = QPushButton("…")
        b.setFixedWidth(32)
        b.clicked.connect(self._browse_dir)
        h2.addWidget(b)
        f.addRow("Log directory", h2)
        self.prefix = QLineEdit()
        f.addRow("File prefix", self.prefix)
        self.rotate = QDoubleSpinBox()
        self.rotate.setRange(0, 1e5)
        self.rotate.setSuffix(" min")
        f.addRow("New file every", self.rotate)
        self.size = QLabel()
        self.size.setProperty("muted", True)
        f.addRow("Data rate", self.size)
        left.addWidget(g2)
        lay.addLayout(left, 3)
        lay.addWidget(_hint(
            "<b>Picture:</b> a side view or P&amp;ID-style drawing works best (PNG, JPG or SVG, ~1600 px wide).<br><br>"
            "<b>Subcomponent pictures</b> are shown in each tab with one marker per sensor, coloured by the worst "
            "indicator on that sensor. Place the markers with <i>Picture ▸ Arrange sensor markers</i>.<br><br>"
            "<b>Logging:</b> raw data is written as float32, so disk use ≈ 4 bytes × total sample rate. "
            "Recording is started from the header's <b>Record</b> button; indicator values and events are logged "
            "alongside the raw data, and the full configuration is embedded in each file for offline review."), 2)

    def initializePage(self):
        p = self.project
        self.img.setText(p.asset_image)
        self.logdir.setText(p.logging.directory)
        self.prefix.setText(p.logging.file_prefix)
        self.rotate.setValue(p.logging.rotate_minutes)
        rate = sum(g.sample_rate * len(p.channels_in_group(g.id)) for g in p.hardware.groups)
        self.size.setText(f"{rate / 1000:.1f} kS/s → {rate * 4 * 3600 / 1e9:.2f} GB per hour")
        self._preview()
        self.sub_table.setRowCount(len(p.subcomponents))
        for r, s in enumerate(p.subcomponents):
            it = QTableWidgetItem(s.name)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.sub_table.setItem(r, 0, it)
            self.sub_table.setItem(r, 1, QTableWidgetItem(s.image))
            b = QPushButton("Browse…")
            b.clicked.connect(lambda _=False, row=r: self._browse_sub(row))
            self.sub_table.setCellWidget(r, 2, b)

    def _browse_sub(self, row):
        f, _ = QFileDialog.getOpenFileName(self, "Subcomponent picture", "", "Images (*.png *.jpg *.jpeg *.svg *.bmp)")
        if f:
            self.sub_table.item(row, 1).setText(f)

    def _browse(self):
        f, _ = QFileDialog.getOpenFileName(self, "Asset picture", "", "Images (*.png *.jpg *.jpeg *.svg *.bmp)")
        if f:
            self.img.setText(f)
            self._preview()

    def _browse_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Log directory", self.logdir.text())
        if d:
            self.logdir.setText(d)

    def _preview(self):
        from hums.ui.widgets.common import ASSETS
        path = self.img.text() or str(ASSETS / "asset_stub.svg")
        pm = QPixmap(path)
        if not pm.isNull():
            self.preview.setPixmap(pm.scaled(QSize(520, 240), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.preview.setText(os.path.basename(path))

    def validatePage(self):
        p = self.project
        p.asset_image = self.img.text().strip()
        for r, s in enumerate(p.subcomponents):
            it = self.sub_table.item(r, 1)
            if it is not None:
                s.image = it.text().strip()
        p.logging.directory = self.logdir.text().strip() or "logs"
        p.logging.file_prefix = self.prefix.text().strip() or "hums"
        p.logging.rotate_minutes = self.rotate.value()
        return True


# =============================================================================== 8. finish
class FinishPage(_Page):
    def __init__(self, wiz):
        super().__init__(wiz, "Ready", "Review the configuration. Click Finish to load it into the main window.")
        lay = QVBoxLayout(self)
        self.text = QTextBrowser()
        lay.addWidget(self.text, 1)
        h = QHBoxLayout()
        self.save = QCheckBox("Save the project file now:")
        self.save.setChecked(True)
        h.addWidget(self.save)
        self.path = QLineEdit()
        h.addWidget(self.path, 1)
        b = QPushButton("…")
        b.setFixedWidth(32)
        b.clicked.connect(self._browse)
        h.addWidget(b)
        lay.addLayout(h)
        self.start = QCheckBox("Start acquisition when finished")
        self.start.setChecked(True)
        lay.addWidget(self.start)

    def initializePage(self):
        p = self.project
        if not self.path.text():
            safe = "".join(ch if ch.isalnum() else "_" for ch in p.name.lower()).strip("_") or "asset"
            self.path.setText(str(self.wiz.default_dir / f"{safe}.hums.json"))
        rate = sum(g.sample_rate * len(p.channels_in_group(g.id)) for g in p.hardware.groups)
        backend = "Simulator" if p.hardware.backend == "simulated" else "NI-DAQmx"
        h = [f"<h2>{p.name}</h2><p style='color:{theme.MUTED}'>{p.description}</p>",
             f"<p><b>Acquisition:</b> {backend} · {len(p.hardware.groups)} task group(s) · {len(p.channels)} channels · "
             f"{rate / 1000:.1f} kS/s aggregate</p><ul>"]
        for g in p.hardware.groups:
            chs = ", ".join(c.name for c in p.channels_in_group(g.id)) or "<i>no channels</i>"
            h.append(f"<li><b>{g.name}</b> – {g.sample_rate:g} S/s: {chs}</li>")
        h.append("</ul><p><b>Subcomponents</b></p><ul>")
        for s in p.subcomponents:
            kin = []
            if s.bearings:
                kin.append(f"{len(s.bearings)} bearing(s)")
            if s.gears:
                kin.append(", ".join(f"{g.name} {g.z_in}/{g.z_out}" for g in s.gears))
            base = sum(1 for i in s.indicators if i.warn is None and i.alarm is None and i.direction != "none")
            h.append(f"<li><b>{s.name}</b> ({SUBCOMPONENT_KINDS.get(s.kind, s.kind)}) – {len(s.channels)} channels, "
                     f"{len(s.indicators)} indicators{f' ({base} need a baseline)' if base else ''}, "
                     f"{len(s.models)} models{(' · ' + '; '.join(kin)) if kin else ''}</li>")
        h.append("</ul><p><b>Next steps</b></p><ol>"
                 "<li>Click <b>Arrange markers</b> on the Overview and place each marker.</li>"
                 "<li>Start acquisition, check each tab's waveform/spectrum (markers show bearing and gear frequencies).</li>"
                 "<li>With the machine healthy, use <b>Baseline</b> in each tab to set the remaining thresholds.</li>"
                 "<li>Attach your own models with <b>＋ Model</b> (see Help ▸ Model integration guide).</li></ol>")
        self.text.setHtml("".join(h))

    def _browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save project", self.path.text(), "HUMS project (*.hums.json)")
        if f:
            self.path.setText(f if f.endswith(".json") else f + ".hums.json")


# =============================================================================== wizard
class SetupWizard(QWizard):
    def __init__(self, current: Optional[ProjectState] = None, default_dir: Optional[Path] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("HUMS Bench – setup wizard")
        self.resize(1460, 880)
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage, True)
        self.setOption(QWizard.HaveHelpButton, False)
        self.project: ProjectState = ProjectState()
        self.discovered: List[str] = []
        self.default_dir = default_dir or Path.cwd()
        self.setStyleSheet(f"QWizard, QWizardPage {{ background: {theme.SURFACE}; }}"
                           f"QWizard QLabel#qt_wizard_title {{ font-size: 15pt; }}")
        pages = [StartPage(self, current), HardwarePage(self), ChannelsPage(self), SubcomponentsPage(self),
                 KinematicsPage(self), IndicatorsPage(self), PicturePage(self), FinishPage(self)]
        for p in pages:
            self.addPage(p)
        self.finish_page = pages[-1]
        side = self._side = QFrame()      # keep a reference: setSideWidget does not take ownership
        side.setFixedWidth(210)
        side.setObjectName("WizSide")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 20, 12, 20)
        t = QLabel("SETUP")
        t.setStyleSheet(f"color:{theme.MUTED}; font-weight:700; letter-spacing:1px; border:none;")
        sl.addWidget(t)
        self.step_labels = []
        for i, s in enumerate(STEPS):
            l = QLabel(f"{i + 1}.  {s}")
            l.setStyleSheet("border:none; padding:6px 4px;")
            sl.addWidget(l)
            self.step_labels.append(l)
        sl.addStretch(1)
        self.setSideWidget(side)
        self.currentIdChanged.connect(self._step)
        self._step(0)

    def _step(self, idx):
        for i, l in enumerate(self.step_labels):
            if i == idx:
                l.setStyleSheet(f"border:none; padding:6px 8px; color:white; background:{theme.ACCENT}; border-radius:6px; font-weight:600;")
            elif i < idx:
                l.setStyleSheet(f"border:none; padding:6px 4px; color:{theme.sev_color(1)};")
            else:
                l.setStyleSheet(f"border:none; padding:6px 4px; color:{theme.MUTED};")

    # results
    @property
    def save_path(self) -> Optional[str]:
        return self.finish_page.path.text() if self.finish_page.save.isChecked() else None

    @property
    def start_now(self) -> bool:
        return self.finish_page.start.isChecked()


class WelcomeDialog(QDialog):
    """First-launch screen."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Welcome to HUMS Bench")
        self.setFixedSize(760, 470)
        self.choice = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 20)
        top = QHBoxLayout()
        top.addWidget(LogoWidget(height=60))
        col = QVBoxLayout()
        t = QLabel("Welcome to HUMS Bench")
        t.setStyleSheet("font-size: 18pt; font-weight: 600;")
        s = QLabel("Health & Usage Monitoring for compressors, combustors, turbines, gearboxes and bearings.")
        s.setProperty("muted", True)
        s.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(s)
        top.addLayout(col, 1)
        lay.addLayout(top)
        lay.addSpacing(14)
        for key, icon, title, desc in (
                ("wizard", "bolt", "Set up my asset (guided)", "Step-by-step: hardware, sensors, subcomponents, bearings & gears, indicators."),
                ("demo", "play", "Explore the demo", "A simulated gas turbine with gearbox – press Start and inject faults."),
                ("open", "folder", "Open an existing project…", "Load a saved *.hums.json configuration."),
                ("tutorial", "layers", "Read the setup tutorial", "A walk-through of the wizard and the bearing/gear theory.")):
            b = QPushButton(theme.icon(icon, theme.ACCENT_2, 22), f"  {title}\n  {desc}")
            b.setIconSize(QSize(22, 22))
            b.setStyleSheet("QPushButton { text-align: left; padding: 10px 14px; font-size: 10pt; }")
            b.setMinimumHeight(58)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            lay.addWidget(b)
        lay.addStretch(1)
        h = QHBoxLayout()
        self.show_again = QCheckBox("Show this screen at startup")
        self.show_again.setChecked(True)
        h.addWidget(self.show_again)
        h.addStretch(1)
        c = QPushButton("Close")
        c.clicked.connect(self.reject)
        h.addWidget(c)
        lay.addLayout(h)

    def _pick(self, k):
        self.choice = k
        self.accept()
