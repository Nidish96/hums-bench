"""Editors for acquisition settings: task groups (sample clocks) and per-sensor calibration."""
from __future__ import annotations

from typing import Callable, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QSpinBox, QTableWidget,
                               QTableWidgetItem, QWidget)

from hums.core.config import ChannelConfig, ProjectState, TaskGroupConfig
from hums.ui import theme

# Rates offered in the drop-down. NI DSA modules (9234/9232/9231, PXIe-4497) run at
# 51.2 kS/s / n (n = 1…31) or a similar ladder; DAQmx coerces anything else to the nearest
# supported rate and the NI-DAQmx backend reports the actual rate it uses.
COMMON_RATES = [102400, 51200, 25600, 12800, 10240, 8533.33, 6400, 5120, 2560, 2048, 1706.67, 1000,
                500, 200, 100, 50, 20, 10, 5, 1]


class RateCombo(QComboBox):
    """Editable combo for a sample rate in S/s – pick a common rate or type any value."""
    valueChanged = Signal(float)

    def __init__(self, value: float, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        for r in COMMON_RATES:
            self.addItem(f"{r:g}", float(r))
        self.lineEdit().setValidator(QDoubleValidator(0.001, 1e7, 3, self))
        self.setValue(value)
        self.setToolTip("Sample rate in S/s. Pick a common rate or type any value; NI hardware may round it "
                        "to the nearest rate the module supports.")
        self.lineEdit().editingFinished.connect(lambda: self.valueChanged.emit(self.value()))
        self.activated.connect(lambda _: self.valueChanged.emit(self.value()))

    def setValue(self, v: float):
        self.setEditText(f"{v:g}")

    def value(self) -> float:
        try:
            return max(float(self.currentText()), 0.001)
        except ValueError:
            return 1000.0


def _dspin(v, lo, hi, dec, suffix="", step=None, tip=""):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setValue(v)
    if suffix:
        s.setSuffix(suffix)
    if step:
        s.setSingleStep(step)
    s.setKeyboardTracking(False)
    s.setToolTip(tip)
    return s


class TaskGroupTable(QTableWidget):
    """Live editor for a list of task groups. Edits are written into the configs immediately."""
    changed = Signal()
    COLS = ["Name", "Sample rate [S/s]", "Read block [s]", "RAM buffer [s]", "Clock source", "Notes"]

    def __init__(self, groups: List[TaskGroupConfig], project: Optional[ProjectState] = None, parent=None):
        super().__init__(0, len(self.COLS), parent)
        self.groups = groups
        self.project = project
        self.setHorizontalHeaderLabels(self.COLS)
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.verticalHeader().setDefaultSectionSize(34)
        hh = self.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setStretchLastSection(True)
        self.headerItem = None
        self.reload()

    def reload(self):
        self.setRowCount(len(self.groups))
        for r, g in enumerate(self.groups):
            name = QLineEdit(g.name)
            name.editingFinished.connect(lambda g=g, w=name: self._set(g, "name", w.text().strip() or g.name))
            self.setCellWidget(r, 0, name)
            rate = RateCombo(g.sample_rate)
            rate.valueChanged.connect(lambda v, g=g: self._set(g, "sample_rate", v))
            self.setCellWidget(r, 1, rate)
            blk = _dspin(g.read_block_s, 0.01, 10, 2, " s", 0.05,
                         "Seconds of data per DAQmx read (latency vs. overhead). 0.1 s is a good default.")
            blk.valueChanged.connect(lambda v, g=g: self._set(g, "read_block_s", v))
            self.setCellWidget(r, 2, blk)
            buf = _dspin(g.buffer_s, 1, 7200, 0, " s", 10,
                         "Seconds kept in RAM for plots and analysis. Must exceed the longest indicator / model "
                         "window using this group's channels.")
            buf.valueChanged.connect(lambda v, g=g: self._set(g, "buffer_s", v))
            self.setCellWidget(r, 3, buf)
            clk = QLineEdit(g.clock_source)
            clk.setPlaceholderText("onboard")
            clk.setToolTip("Optional DAQmx sample clock terminal, e.g. /cDAQ1/ai/SampleClock to share a clock. "
                           "Leave empty for the onboard clock.")
            clk.editingFinished.connect(lambda g=g, w=clk: self._set(g, "clock_source", w.text().strip()))
            self.setCellWidget(r, 4, clk)
            it = QTableWidgetItem()
            it.setFlags(Qt.ItemIsEnabled)
            self.setItem(r, 5, it)
        self._notes()

    def _set(self, g, attr, v):
        if getattr(g, attr) != v:
            setattr(g, attr, v)
            self._notes()
            self.changed.emit()

    def _notes(self):
        for r, g in enumerate(self.groups):
            it = self.item(r, 5)
            if it is None:
                continue
            n_ch, longest = 0, 0.0
            if self.project is not None:
                chans = [c.name for c in self.project.channels if c.group_id == g.id and c.enabled]
                n_ch = len(chans)
                for s in self.project.subcomponents:
                    for i in s.indicators:
                        if i.enabled and set(i.channels) & set(chans):
                            longest = max(longest, i.window_s)
                    for m in s.models:
                        if m.enabled and set(m.channels) & set(chans):
                            longest = max(longest, m.window_s)
            per_read = int(g.sample_rate * g.read_block_s)
            ram = 8 * g.sample_rate * g.buffer_s * max(n_ch, 1) / 1e6
            txt = f"{per_read:,} samples/read · {ram:,.1f} MB RAM" + (f" for {n_ch} ch" if n_ch else " per channel")
            warn = longest and g.buffer_s < longest
            if warn:
                txt = f"⚠ buffer shorter than a {longest:g} s analysis window · " + txt
            it.setText(txt)
            from PySide6.QtGui import QColor
            it.setForeground(QColor(theme.sev_color(2) if warn else theme.MUTED))

    def add_group(self, g: TaskGroupConfig):
        self.groups.append(g)
        self.reload()
        self.changed.emit()

    def remove_selected(self) -> Optional[TaskGroupConfig]:
        r = self.currentRow()
        if 0 <= r < len(self.groups):
            g = self.groups.pop(r)
            self.reload()
            self.changed.emit()
            return g
        return None


class CalibrationEditor(QWidget):
    """Compact per-sensor calibration editor; the fields depend on the measurement type:

    * accelerometer – sensitivity [mV/g]
    * IEPE (generic) – sensitivity [mV/unit]
    * current 4–20 mA – engineering value at 4 mA and at 20 mA (→ scale / offset)
    * voltage – scale [unit/V] and offset
    * thermocouple – type;  RTD – type and wiring
    Emits ``changed`` after an edit is finished (not on every keystroke).
    """
    changed = Signal()

    def __init__(self, ch: ChannelConfig, parent=None, compact: bool = True, spin_width: int = 138):
        super().__init__(parent)
        self.ch = ch
        self.setObjectName("CellEditor")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 2, 0)
        lay.setSpacing(8)
        k = ch.kind
        u = ch.units or "unit"
        if k in ("accelerometer", "iepe"):
            unit = "g" if k == "accelerometer" else u
            self.sens = _dspin(ch.sensitivity, 0.001, 1e6, 2, f" mV/{unit}", 1.0,
                               "Sensitivity from the sensor's calibration certificate")
            self.sens.editingFinished.connect(self._sens)
            lay.addWidget(self.sens)
        elif k == "current":
            lo = 0.004 * ch.scale + ch.offset
            hi = 0.020 * ch.scale + ch.offset
            lay.addWidget(QLabel("4 mA ="))
            self.lo = _dspin(lo, -1e9, 1e9, 3, f" {u}", tip="Engineering value at 4 mA (transmitter range low)")
            lay.addWidget(self.lo)
            lay.addWidget(QLabel("20 mA ="))
            self.hi = _dspin(hi, -1e9, 1e9, 3, f" {u}", tip="Engineering value at 20 mA (transmitter range high)")
            lay.addWidget(self.hi)
            self.lo.editingFinished.connect(self._range)
            self.hi.editingFinished.connect(self._range)
        elif k == "voltage":
            lay.addWidget(QLabel("×"))
            self.sc = _dspin(ch.scale, -1e9, 1e9, 3, f" {u}/V", tip="Engineering units per volt")
            lay.addWidget(self.sc)
            lay.addWidget(QLabel("+"))
            self.of = _dspin(ch.offset, -1e9, 1e9, 3, f" {u}", tip="Offset added after scaling")
            lay.addWidget(self.of)
            self.sc.editingFinished.connect(self._lin)
            self.of.editingFinished.connect(self._lin)
        elif k == "thermocouple":
            lay.addWidget(QLabel("Type"))
            self.tc = QComboBox()
            self.tc.addItems(list("JKNRSTBE"))
            self.tc.setCurrentText(ch.tc_type)
            self.tc.activated.connect(lambda _: self._attr("tc_type", self.tc.currentText()))
            lay.addWidget(self.tc)
        elif k == "rtd":
            self.rtd = QComboBox()
            self.rtd.addItems(["PT_3851", "PT_3750", "PT_3911", "PT_3916", "PT_3920", "PT_3928"])
            self.rtd.setCurrentText(ch.rtd_type)
            self.rtd.activated.connect(lambda _: self._attr("rtd_type", self.rtd.currentText()))
            lay.addWidget(self.rtd)
            self.wires = QSpinBox()
            self.wires.setRange(2, 4)
            self.wires.setSuffix("-wire")
            self.wires.setValue(ch.rtd_wires)
            self.wires.setKeyboardTracking(False)
            self.wires.valueChanged.connect(lambda v: self._attr("rtd_wires", v))
            lay.addWidget(self.wires)
        else:
            lay.addWidget(QLabel("–"))
        lay.addStretch(1)
        for sp in self.findChildren(QDoubleSpinBox):
            sp.setFixedWidth(spin_width)

    def _attr(self, attr, v):
        if getattr(self.ch, attr) != v:
            setattr(self.ch, attr, v)
            self.changed.emit()

    def _sens(self):
        self._attr("sensitivity", self.sens.value())

    def _range(self):
        lo, hi = self.lo.value(), self.hi.value()
        scale = (hi - lo) / 0.016
        offset = lo - 0.004 * scale
        if (abs(scale - self.ch.scale) > 1e-12) or (abs(offset - self.ch.offset) > 1e-12):
            self.ch.scale, self.ch.offset = scale, offset
            self.changed.emit()

    def _lin(self):
        if self.sc.value() != self.ch.scale or self.of.value() != self.ch.offset:
            self.ch.scale, self.ch.offset = self.sc.value(), self.of.value()
            self.changed.emit()
