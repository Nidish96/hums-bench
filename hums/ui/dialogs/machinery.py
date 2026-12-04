"""Kinematics (bearings & gears) editor, indicator-suggestion picker and baseline dialog."""
from __future__ import annotations

import copy
import math
from typing import Dict, List, Tuple

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from hums.core import registry
from hums.core.config import BearingConfig, GearStageConfig, IndicatorConfig, SubcomponentConfig
from hums.core.machinery import (BEARING_CATALOG, bearing_orders, characteristic_frequencies,
                                 gear_info)
from hums.core.recommend import suggest_indicators
from hums.ui import theme
from hums.ui.widgets.common import fmt_value


def _item(v, editable=True, fmt="{}"):
    it = QTableWidgetItem(fmt.format(v) if not isinstance(v, str) else v)
    if not editable:
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
        it.setForeground(QColor(theme.MUTED))
    return it


def _num(table, r, c, typ=float, default=0.0):
    it = table.item(r, c)
    try:
        return typ(float(it.text())) if it and it.text().strip() else default
    except ValueError:
        return default


class KinematicsEditor(QWidget):
    """Edit the bearings and gear stages of one subcomponent; shows defect / mesh
    frequencies live at a preview speed."""
    changed = Signal()

    B_COLS = ["Name", "Designation", "Catalogue", "Elements n", "Ball d [mm]", "Pitch D [mm]", "Contact φ [°]",
              "Shaft ratio", "Sensor hint", "BPFO ×", "BPFI ×", "BSF ×", "FTF ×"]
    G_COLS = ["Name", "Teeth in (driving)", "Teeth out", "Input shaft ratio", "Ratio", "f_out [Hz]", "GMF [Hz]",
              "Hunting tooth [Hz]"]

    def __init__(self, sub: SubcomponentConfig, rpm: float = 0.0, parent=None):
        super().__init__(parent)
        self.sub = sub
        self._busy = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        info = QLabel("Shaft ratio = speed of the shaft carrying the bearing / driving gear divided by the "
                      "subcomponent's reference speed (speed channel or nominal rpm). Defect orders are computed "
                      "from geometry; type values into the × columns to use catalogue orders instead.")
        info.setWordWrap(True)
        info.setProperty("muted", True)
        top.addWidget(info, 1)
        top.addWidget(QLabel("Preview speed"))
        self.rpm = QDoubleSpinBox()
        self.rpm.setRange(0, 1e6)
        self.rpm.setDecimals(0)
        self.rpm.setSuffix(" rpm")
        self.rpm.setValue(rpm or sub.nominal_rpm or 3000)
        self.rpm.valueChanged.connect(self._refresh_freqs)
        top.addWidget(self.rpm)
        lay.addLayout(top)

        split = QSplitter(Qt.Vertical)
        lay.addWidget(split, 1)
        gb = QGroupBox("Rolling-element bearings")
        gl = QVBoxLayout(gb)
        self.bt = QTableWidget(0, len(self.B_COLS))
        self.bt.setHorizontalHeaderLabels(self.B_COLS)
        self.bt.verticalHeader().setVisible(False)
        self.bt.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.bt.itemChanged.connect(self._bearing_edited)
        gl.addWidget(self.bt)
        h = QHBoxLayout()
        b = QPushButton(theme.icon("plus"), "Add bearing")
        b.clicked.connect(self._add_bearing)
        h.addWidget(b)
        b = QPushButton(theme.icon("trash"), "Remove")
        b.clicked.connect(lambda: self._remove(self.bt, self.sub.bearings))
        h.addWidget(b)
        h.addStretch(1)
        gl.addLayout(h)
        split.addWidget(gb)

        gg = QGroupBox("Gear stages")
        g2 = QVBoxLayout(gg)
        self.gt = QTableWidget(0, len(self.G_COLS))
        self.gt.setHorizontalHeaderLabels(self.G_COLS)
        self.gt.verticalHeader().setVisible(False)
        self.gt.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.gt.itemChanged.connect(self._gear_edited)
        g2.addWidget(self.gt)
        h = QHBoxLayout()
        b = QPushButton(theme.icon("plus"), "Add gear stage")
        b.clicked.connect(self._add_gear)
        h.addWidget(b)
        b = QPushButton(theme.icon("trash"), "Remove")
        b.clicked.connect(lambda: self._remove(self.gt, self.sub.gears))
        h.addWidget(b)
        h.addStretch(1)
        tip = QLabel("For a 2-stage gearbox add Stage 2 with input-shaft ratio = z_in₁ / z_out₁.")
        tip.setProperty("muted", True)
        h.addWidget(tip)
        g2.addLayout(h)
        split.addWidget(gg)

        fg = QGroupBox("Characteristic frequencies at preview speed")
        fl = QVBoxLayout(fg)
        self.ft = QTableWidget(0, 4)
        self.ft.setHorizontalHeaderLabels(["Component", "Frequency", "Hz", "× ref. speed"])
        self.ft.verticalHeader().setVisible(False)
        self.ft.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ft.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.ft.verticalHeader().setDefaultSectionSize(22)
        fl.addWidget(self.ft)
        split.addWidget(fg)
        split.setSizes([200, 150, 220])
        self.reload()

    # ------------------------------------------------------------------ fill
    def reload(self):
        self._busy = True
        self.bt.setRowCount(0)          # drop old cell widgets (rows may have shifted)
        self.bt.setRowCount(len(self.sub.bearings))
        for r, b in enumerate(self.sub.bearings):
            self._fill_bearing_row(r, b)
        self.gt.setRowCount(len(self.sub.gears))
        for r, g in enumerate(self.sub.gears):
            self._fill_gear_row(r, g)
        self._busy = False
        self._refresh_freqs()

    def _fill_bearing_row(self, r, b: BearingConfig):
        vals = [b.name, b.designation, None, b.n_balls, b.ball_d, b.pitch_d, b.contact_deg, b.shaft_ratio, b.location]
        for c, v in enumerate(vals):
            if c == 2:
                cb = self.bt.cellWidget(r, 2)
                if cb is None:
                    cb = QComboBox()
                    cb.addItems(["(custom)"] + list(BEARING_CATALOG))
                    cb.currentTextChanged.connect(lambda t, row=r: self._catalog(row, t))
                    self.bt.setCellWidget(r, 2, cb)
                match = next((k for k, g in BEARING_CATALOG.items()
                              if all(abs(getattr(b, kk) - vv) < 1e-6 for kk, vv in g.items())), "(custom)")
                cb.blockSignals(True)
                cb.setCurrentText(match)
                cb.blockSignals(False)
                continue
            self.bt.setItem(r, c, _item(v, fmt="{:g}" if isinstance(v, (int, float)) else "{}"))
        o = bearing_orders(b)
        for c, k in zip(range(9, 13), ("BPFO", "BPFI", "BSF", "FTF")):
            it = _item(o.get(k, 0.0), fmt="{:.3f}")
            override = getattr(b, k.lower()) > 0
            it.setForeground(QColor(theme.ACCENT_2 if override else theme.MUTED))
            it.setToolTip("catalogue override" if override else "computed from geometry – edit to override")
            self.bt.setItem(r, c, it)

    def _fill_gear_row(self, r, g: GearStageConfig):
        for c, v in enumerate([g.name, g.z_in, g.z_out, g.shaft_ratio]):
            self.gt.setItem(r, c, _item(v, fmt="{:g}" if not isinstance(v, str) else "{}"))
        self._gear_derived(r, g)

    def _gear_derived(self, r, g):
        gi = gear_info(g, self.rpm.value() / 60.0)
        for c, v in zip(range(4, 8), (gi["ratio"], gi["f_out"], gi["GMF"], gi["f_HT"])):
            self.gt.setItem(r, c, _item(v, editable=False, fmt="{:.3f}" if c == 4 else "{:.2f}"))
        if gi["assembly_phases"] > 1:
            self.gt.item(r, 7).setToolTip(f"z_in and z_out share a factor ({gi['assembly_phases']}) – "
                                          "a defect on one tooth meets only some teeth (non-hunting design)")

    # ------------------------------------------------------------------ edits
    def _catalog(self, row, text):
        if text not in BEARING_CATALOG or row >= len(self.sub.bearings):
            return
        b = self.sub.bearings[row]
        for k, v in BEARING_CATALOG[text].items():
            setattr(b, k, v)
        b.designation = b.designation or text.split(" ")[0]
        b.bpfo = b.bpfi = b.bsf = b.ftf = 0.0
        self._busy = True
        self._fill_bearing_row(row, b)
        self._busy = False
        self._refresh_freqs()

    def _bearing_edited(self, item):
        if self._busy:
            return
        r, c = item.row(), item.column()
        b = self.sub.bearings[r]
        t = self.bt
        if c >= 9:
            key = ("bpfo", "bpfi", "bsf", "ftf")[c - 9]
            setattr(b, key, 0.0)
            computed = bearing_orders(b).get(key.upper(), 0.0)
            v = _num(t, r, c)
            setattr(b, key, v if abs(v - computed) > 1e-4 else 0.0)
        else:
            b.name = t.item(r, 0).text().strip() or b.name
            b.designation = t.item(r, 1).text().strip()
            b.n_balls = _num(t, r, 3, int, b.n_balls)
            b.ball_d = _num(t, r, 4, float, b.ball_d)
            b.pitch_d = _num(t, r, 5, float, b.pitch_d)
            b.contact_deg = _num(t, r, 6, float, b.contact_deg)
            b.shaft_ratio = _num(t, r, 7, float, b.shaft_ratio)
            b.location = t.item(r, 8).text().strip() if t.item(r, 8) else ""
        self._busy = True
        self._fill_bearing_row(r, b)
        self._busy = False
        self._refresh_freqs()

    def _gear_edited(self, item):
        if self._busy or item.column() >= 4:
            return
        r = item.row()
        g = self.sub.gears[r]
        t = self.gt
        g.name = t.item(r, 0).text().strip() or g.name
        g.z_in = max(_num(t, r, 1, int, g.z_in), 1)
        g.z_out = max(_num(t, r, 2, int, g.z_out), 1)
        g.shaft_ratio = _num(t, r, 3, float, g.shaft_ratio)
        self._busy = True
        self._gear_derived(r, g)
        self._busy = False
        self._refresh_freqs()

    def _add_bearing(self):
        n = len(self.sub.bearings) + 1
        self.sub.bearings.append(BearingConfig(name=f"Brg{n}", designation="", n_balls=8, ball_d=10.0, pitch_d=50.0))
        self.reload()

    def _add_gear(self):
        n = len(self.sub.gears) + 1
        ratio = 1.0
        if self.sub.gears:
            p = self.sub.gears[-1]
            ratio = p.shaft_ratio * p.z_in / max(p.z_out, 1)
        self.sub.gears.append(GearStageConfig(name=f"Stage {n}", z_in=23, z_out=67, shaft_ratio=round(ratio, 6)))
        self.reload()

    def _remove(self, table, lst):
        r = table.currentRow()
        if 0 <= r < len(lst):
            lst.pop(r)
            self.reload()

    def _refresh_freqs(self):
        rpm = self.rpm.value()
        for r, g in enumerate(self.sub.gears):
            self._busy = True
            self._gear_derived(r, g)
            self._busy = False
        cf = [c for c in characteristic_frequencies(self.sub, rpm) if c.kind != "sideband"]
        self.ft.setRowCount(len(cf))
        ref = rpm / 60.0 if rpm else 1.0
        for r, c in enumerate(cf):
            col = {"shaft": theme.MUTED, "bearing": theme.PLOT_COLORS[1], "gear": theme.PLOT_COLORS[6]}.get(c.kind, theme.TEXT)
            for k, v in enumerate([c.component, c.label, f"{c.hz:.2f}", f"{c.hz / ref:.3f}"]):
                it = QTableWidgetItem(v)
                if k == 1:
                    it.setForeground(QColor(col))
                self.ft.setItem(r, k, it)
        self.changed.emit()


class KinematicsDialog(QDialog):
    def __init__(self, sub: SubcomponentConfig, rpm: float = 0.0, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Kinematics – {sub.name}")
        self.resize(1180, 760)
        self.sub = copy.deepcopy(sub)
        lay = QVBoxLayout(self)
        self.editor = KinematicsEditor(self.sub, rpm)
        lay.addWidget(self.editor, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


# =============================================================================== suggestions
class SuggestionTree(QTreeWidget):
    """Checkable tree: subcomponent → suggested indicators (with the reason as tooltip)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(4)
        self.setHeaderLabels(["Indicator", "Type", "Channels", "Warn / Alarm"])
        self.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.setAlternatingRowColors(True)
        self.itemChanged.connect(self._propagate)

    def populate(self, groups: List[Tuple[SubcomponentConfig, List]]):
        self.blockSignals(True)
        self.clear()
        for sub, sugg in groups:
            top = QTreeWidgetItem([f"{sub.name}  ({len(sugg)} suggested)"])
            top.setFlags(top.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            top.setCheckState(0, Qt.Checked)
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            top.setData(0, Qt.UserRole, sub.id)
            self.addTopLevelItem(top)
            for cfg, why in sugg:
                cls = registry.INDICATORS.get(cfg.type_id)
                th = "baseline" if cfg.warn is None and cfg.alarm is None and cfg.direction != "none" else \
                    ("–" if cfg.direction == "none" else f"{fmt_value(cfg.warn)} / {fmt_value(cfg.alarm)}")
                it = QTreeWidgetItem([cfg.label, cls.name if cls else cfg.type_id, ", ".join(cfg.channels), th])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked)
                it.setToolTip(0, why)
                it.setToolTip(1, why)
                it.setData(0, Qt.UserRole, cfg)
                if th == "baseline":
                    it.setForeground(3, QColor(theme.ACCENT_2))
                top.addChild(it)
        self.expandAll()
        self.blockSignals(False)

    def _propagate(self, item, col):
        pass  # tristate handled by Qt

    def selected(self) -> Dict[str, List[IndicatorConfig]]:
        out = {}
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            out[top.data(0, Qt.UserRole)] = [top.child(k).data(0, Qt.UserRole) for k in range(top.childCount())
                                            if top.child(k).checkState(0) == Qt.Checked]
        return out


class SuggestDialog(QDialog):
    def __init__(self, project, sub: SubcomponentConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Suggested indicators – {sub.name}")
        self.resize(1000, 620)
        lay = QVBoxLayout(self)
        l = QLabel("Based on the subcomponent type, its sensors and its bearings / gears. Hover an item for the "
                   f"reasoning. Items marked <b style='color:{theme.ACCENT_2}'>baseline</b> have no universal limit – run the "
                   "machine healthy and use <i>Baseline thresholds</i> afterwards.")
        l.setWordWrap(True)
        lay.addWidget(l)
        self.tree = SuggestionTree()
        existing = {(i.type_id, tuple(i.channels), repr(sorted(i.params.items()))) for i in sub.indicators}
        sugg = [(c, w) for c, w in suggest_indicators(project, sub)
                if (c.type_id, tuple(c.channels), repr(sorted(c.params.items()))) not in existing]
        self.tree.populate([(sub, sugg)])
        lay.addWidget(self.tree, 1)
        if not sugg:
            lay.addWidget(QLabel("Nothing new to suggest – add channels, a speed reference or bearings/gears first."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Add selected")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.sub_id = sub.id

    def chosen(self) -> List[IndicatorConfig]:
        return self.tree.selected().get(self.sub_id, [])


# =============================================================================== baseline
class BaselineDialog(QDialog):
    """Derive warning/alarm thresholds from recent healthy-state statistics."""

    def __init__(self, sub: SubcomponentConfig, trends, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Baseline thresholds – {sub.name}")
        self.resize(980, 600)
        self.sub, self.trends = sub, trends
        lay = QVBoxLayout(self)
        l = QLabel("Run the machine in a <b>known-good</b> condition for a while, then derive limits from the recent "
                   "trend: <i>higher-is-worse</i> → warn = mean × factor (or mean + k·σ, whichever is larger); "
                   "<i>lower-is-worse</i> → warn = mean × low factor.")
        l.setWordWrap(True)
        lay.addWidget(l)
        h = QHBoxLayout()
        self.n = QSpinBox()
        self.n.setRange(5, 100000)
        self.n.setValue(120)
        self.n.setSuffix(" points")
        self.kw = QDoubleSpinBox()
        self.kw.setValue(2.0)
        self.ka = QDoubleSpinBox()
        self.ka.setValue(4.0)
        self.ksig = QDoubleSpinBox()
        self.ksig.setValue(6.0)
        self.lw = QDoubleSpinBox()
        self.lw.setValue(0.9)
        self.la = QDoubleSpinBox()
        self.la.setValue(0.8)
        for w in (self.kw, self.ka, self.lw, self.la):
            w.setDecimals(2)
            w.setSingleStep(0.1)
        for lab, w in (("Use last", self.n), ("High: warn ×", self.kw), ("alarm ×", self.ka), ("min k·σ", self.ksig),
                       ("Low: warn ×", self.lw), ("alarm ×", self.la)):
            h.addWidget(QLabel(lab))
            h.addWidget(w)
            w.valueChanged.connect(self._compute)
        h.addStretch(1)
        lay.addLayout(h)
        self.only_missing = QCheckBox("Pre-select only indicators without thresholds")
        self.only_missing.setChecked(True)
        self.only_missing.toggled.connect(self._compute)
        lay.addWidget(self.only_missing)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Apply", "Indicator", "Direction", "Baseline mean ± σ", "Current warn / alarm",
                                              "New warn", "New alarm"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Apply thresholds")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._compute()

    def _compute(self):
        inds = [i for i in self.sub.indicators if i.direction != "none"]
        self.table.setRowCount(len(inds))
        self._rows = []
        for r, ic in enumerate(inds):
            _, v = self.trends.get(self.sub.id, ic.id, last=self.n.value())
            v = v[np.isfinite(v)]
            if len(v) >= 5:
                m, s = float(np.mean(v)), float(np.std(v))
                if ic.direction == "high":
                    w = max(m * self.kw.value(), m + self.ksig.value() * s * 0.5)
                    a = max(m * self.ka.value(), m + self.ksig.value() * s)
                else:
                    w, a = m * self.lw.value(), m * self.la.value()
            else:
                m = s = w = a = float("nan")
            cb = QTableWidgetItem()
            ok = math.isfinite(w)
            cb.setFlags(cb.flags() | Qt.ItemIsUserCheckable)
            pre = ok and (not self.only_missing.isChecked() or (ic.warn is None and ic.alarm is None))
            cb.setCheckState(Qt.Checked if pre else Qt.Unchecked)
            if not ok:
                cb.setFlags(Qt.NoItemFlags)
            self.table.setItem(r, 0, cb)
            vals = [ic.label, "▲ high" if ic.direction == "high" else "▼ low",
                    f"{fmt_value(m)} ± {fmt_value(s)}  (n={len(v)})" if ok else "not enough data – run longer",
                    f"{fmt_value(ic.warn)} / {fmt_value(ic.alarm)}", fmt_value(w, digits=4), fmt_value(a, digits=4)]
            for c, t in enumerate(vals, start=1):
                it = QTableWidgetItem(t)
                if c in (5, 6) and ok:
                    it.setForeground(QColor(theme.sev_color(2 if c == 5 else 3)))
                self.table.setItem(r, c, it)
            self._rows.append((ic, w, a))

    def apply(self) -> int:
        n = 0
        for r, (ic, w, a) in enumerate(self._rows):
            if self.table.item(r, 0).checkState() == Qt.Checked and math.isfinite(w):
                ic.warn, ic.alarm = float(f"{w:.4g}"), float(f"{a:.4g}")
                n += 1
        return n
