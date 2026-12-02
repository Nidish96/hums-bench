"""Dialogs for indicators, models and subcomponents."""
from __future__ import annotations

import copy
from typing import Optional

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox,
                               QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from hums.core import registry
from hums.core.config import (SUBCOMPONENT_KINDS, IndicatorConfig, ModelConfig, ProjectState,
                              SubcomponentConfig)
from hums.core.datahub import DataHub
from hums.ui import theme
from hums.ui.dialogs.forms import CheckList, OptionalFloat, ParamForm
from hums.ui.widgets.common import fmt_value

DIRECTIONS = [("high", "Higher is worse ▲"), ("low", "Lower is worse ▼"), ("none", "Informational")]


def _dir_combo(value):
    c = QComboBox()
    for k, t in DIRECTIONS:
        c.addItem(t, k)
    c.setCurrentIndex([k for k, _ in DIRECTIONS].index(value) if value in dict(DIRECTIONS) else 0)
    return c


class _TypePicker(QTreeWidget):
    """Tree of plug-in types grouped by category."""

    def __init__(self, table: dict, current: str, group_attr: str):
        super().__init__()
        self.setHeaderHidden(True)
        self.setMinimumWidth(260)
        cats = {}
        for tid, cls in sorted(table.items(), key=lambda kv: (getattr(kv[1], group_attr, ""), kv[1].name)):
            cat = str(getattr(cls, group_attr, "General")).capitalize()
            if cat not in cats:
                ci = QTreeWidgetItem([cat])
                ci.setFlags(Qt.ItemIsEnabled)
                f = ci.font(0)
                f.setBold(True)
                ci.setFont(0, f)
                ci.setForeground(0, Qt.gray)
                self.addTopLevelItem(ci)
                cats[cat] = ci
            src = registry.PLUGIN_SOURCES.get(tid, "")
            label = cls.name + ("" if src == "built-in" else "  ⧉")
            it = QTreeWidgetItem([label])
            it.setData(0, Qt.UserRole, tid)
            it.setToolTip(0, f"{cls.description}\n\nSource: {src}")
            cats[cat].addChild(it)
            if tid == current:
                self.setCurrentItem(it)
        self.expandAll()

    def current_type(self) -> Optional[str]:
        it = self.currentItem()
        return it.data(0, Qt.UserRole) if it else None


# =============================================================================== indicator
class IndicatorDialog(QDialog):
    def __init__(self, project: ProjectState, sub: SubcomponentConfig, cfg: Optional[IndicatorConfig],
                 hub: DataHub, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit indicator" if cfg else "Add indicator")
        self.resize(1120, 700)
        self.project, self.sub, self.hub = project, sub, hub
        self.cfg = copy.deepcopy(cfg) if cfg else IndicatorConfig(type_id="rms", label="")
        self._new = cfg is None
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        lay.addWidget(split, 1)

        self.picker = _TypePicker(registry.INDICATORS, self.cfg.type_id, "category")
        self.picker.currentItemChanged.connect(self._type_changed)
        split.addWidget(self.picker)

        right = QWidget()
        rl = QVBoxLayout(right)
        self.desc = QLabel()
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet(f"color:{theme.MUTED}; padding: 6px; background:{theme.SURFACE_2}; border-radius:6px;")
        rl.addWidget(self.desc)
        form = QFormLayout()
        self.label = QLineEdit(self.cfg.label)
        self.label.setPlaceholderText("e.g. Brg1 velocity")
        form.addRow("Label", self.label)
        self.window = QDoubleSpinBox()
        self.window.setRange(0.01, 3600)
        self.window.setDecimals(2)
        self.window.setSuffix(" s")
        self.window.setValue(self.cfg.window_s)
        form.addRow("Analysis window", self.window)
        self.direction = _dir_combo(self.cfg.direction)
        form.addRow("Threshold direction", self.direction)
        self.warn = OptionalFloat(self.cfg.warn)
        self.alarm = OptionalFloat(self.cfg.alarm)
        form.addRow("Warning level", self.warn)
        form.addRow("Alarm level", self.alarm)
        self.overview = QCheckBox("Show on overview card")
        self.overview.setChecked(self.cfg.show_on_overview)
        self.enabled = QCheckBox("Enabled")
        self.enabled.setChecked(self.cfg.enabled)
        h = QHBoxLayout()
        h.addWidget(self.overview)
        h.addWidget(self.enabled)
        h.addStretch(1)
        form.addRow("", h)
        rl.addLayout(form)

        mid = QHBoxLayout()
        chbox = QGroupBox("Channels (check in order)")
        cl = QVBoxLayout(chbox)
        self.all_ch = QCheckBox("Show all project channels")
        self.all_ch.toggled.connect(self._fill_channels)
        cl.addWidget(self.all_ch)
        self.ch_host = QVBoxLayout()
        cl.addLayout(self.ch_host)
        self.ch_hint = QLabel()
        self.ch_hint.setProperty("muted", True)
        cl.addWidget(self.ch_hint)
        mid.addWidget(chbox, 2)
        self.pbox = QGroupBox("Parameters")
        self.pbox_lay = QVBoxLayout(self.pbox)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setWidget(self.pbox)
        mid.addWidget(sc, 3)
        rl.addLayout(mid, 1)

        test = QHBoxLayout()
        tb = QPushButton(theme.icon("activity"), "Test on live data")
        tb.clicked.connect(self._test)
        test.addWidget(tb)
        self.test_out = QLabel("")
        test.addWidget(self.test_out, 1)
        rl.addLayout(test)
        split.addWidget(right)
        split.setSizes([290, 830])

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.checklist = None
        self.form = None
        self._fill_channels()
        self._type_changed()

    def _fill_channels(self):
        prev = self.checklist.checked() if self.checklist else self.cfg.channels
        if self.checklist:
            self.checklist.setParent(None)
        names = [c.name for c in self.project.channels] if self.all_ch.isChecked() else list(self.sub.channels)
        for c in prev:
            if c not in names:
                names.append(c)
        self.checklist = CheckList(names, prev)
        self.ch_host.addWidget(self.checklist)

    def _type_changed(self, *_):
        tid = self.picker.current_type()
        if not tid:
            return
        cls = registry.INDICATORS[tid]
        self.desc.setText(f"<b>{cls.name}</b><br>{cls.description or ''}")
        if self.form:
            self.form.setParent(None)
        vals = self.cfg.params if tid == self.cfg.type_id else {}
        self.form = ParamForm(cls.params, vals, refs={"bearing": [b.name for b in self.sub.bearings],
                                                      "gear": [g.name for g in self.sub.gears]})
        self.pbox_lay.addWidget(self.form)
        mx = "any number" if cls.max_channels > 16 else str(cls.max_channels)
        self.ch_hint.setText(f"Needs {cls.min_channels}…{mx} channel(s)"
                             + (f" · suggested: {', '.join(cls.sensor_classes)}" if cls.sensor_classes else ""))
        if self._new or tid != self.cfg.type_id:
            i = [k for k, _ in DIRECTIONS].index(cls.default_direction)
            self.direction.setCurrentIndex(i)
        if not self.label.text() or self.label.text() in {c.name for c in registry.INDICATORS.values()}:
            self.label.setText(cls.name)

    def _collect(self) -> IndicatorConfig:
        c = self.cfg
        c.type_id = self.picker.current_type() or c.type_id
        c.label = self.label.text().strip() or registry.INDICATORS[c.type_id].name
        c.window_s = self.window.value()
        c.direction = self.direction.currentData()
        c.warn, c.alarm = self.warn.value(), self.alarm.value()
        c.show_on_overview = self.overview.isChecked()
        c.enabled = self.enabled.isChecked()
        c.channels = self.checklist.checked()
        state = c.params.get("__state__")
        c.params = self.form.values()
        if state is not None:
            c.params["__state__"] = state
        return c

    def _test(self):
        from hums.core.engine import Evaluator
        c = self._collect()
        sub = copy.deepcopy(self.sub)
        sub.indicators = [copy.deepcopy(c)]
        sub.models = []
        p = copy.copy(self.project)
        p.subcomponents = [sub]
        ev = Evaluator(self.hub)
        ev.set_project(p)
        r = ev.evaluate()
        if not r:
            self.test_out.setText("No data – start acquisition or open a log first.")
            return
        ir = r[sub.id].indicators[0]
        self.test_out.setText(f"<b>{fmt_value(ir.value, ir.unit)}</b>  ·  "
                              f"<span style='color:{theme.sev_color(ir.severity)}'>{ir.severity.label}</span>  {ir.message}")

    def _accept(self):
        c = self._collect()
        cls = registry.INDICATORS[c.type_id]
        if len(c.channels) < cls.min_channels or len(c.channels) > cls.max_channels:
            QMessageBox.warning(self, "Channels", f"{cls.name} needs between {cls.min_channels} and "
                                f"{cls.max_channels} channels (selected {len(c.channels)}).")
            return
        dup = [i for i in self.sub.indicators if i.label == c.label and i.id != c.id]
        if dup:
            QMessageBox.warning(self, "Label", "Another indicator of this subcomponent already uses that label.")
            return
        self.result_cfg = c
        self.accept()


# =============================================================================== model
class ModelDialog(QDialog):
    def __init__(self, project: ProjectState, sub: SubcomponentConfig, cfg: Optional[ModelConfig], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit model" if cfg else "Add model")
        self.resize(980, 640)
        self.project, self.sub = project, sub
        self.cfg = copy.deepcopy(cfg) if cfg else ModelConfig(label="")
        self._new = cfg is None
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        lay.addWidget(split, 1)
        if not registry.MODELS:
            lay.addWidget(QLabel("No model plug-ins registered."))
        self.picker = _TypePicker(registry.MODELS, self.cfg.type_id, "kind")
        self.picker.currentItemChanged.connect(self._type_changed)
        split.addWidget(self.picker)
        right = QWidget()
        rl = QVBoxLayout(right)
        self.desc = QLabel()
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet(f"color:{theme.MUTED}; padding: 6px; background:{theme.SURFACE_2}; border-radius:6px;")
        rl.addWidget(self.desc)
        form = QFormLayout()
        self.label = QLineEdit(self.cfg.label)
        form.addRow("Label", self.label)
        self.window = QDoubleSpinBox()
        self.window.setRange(0.01, 3600)
        self.window.setSuffix(" s")
        self.window.setValue(self.cfg.window_s)
        form.addRow("Raw window", self.window)
        self.hist = QSpinBox()
        self.hist.setRange(1, 100000)
        self.hist.setValue(self.cfg.history_len)
        form.addRow("Feature history length", self.hist)
        self.update_s = QDoubleSpinBox()
        self.update_s.setRange(0.05, 86400)
        self.update_s.setSuffix(" s")
        self.update_s.setValue(self.cfg.update_s)
        form.addRow("Run every", self.update_s)
        self.direction = _dir_combo(self.cfg.direction)
        form.addRow("Threshold direction", self.direction)
        self.warn = OptionalFloat(self.cfg.warn)
        self.alarm = OptionalFloat(self.cfg.alarm)
        form.addRow("Warning level", self.warn)
        form.addRow("Alarm level", self.alarm)
        h = QHBoxLayout()
        self.overview = QCheckBox("Show on overview card")
        self.overview.setChecked(self.cfg.show_on_overview)
        self.enabled = QCheckBox("Enabled")
        self.enabled.setChecked(self.cfg.enabled)
        h.addWidget(self.overview)
        h.addWidget(self.enabled)
        h.addStretch(1)
        form.addRow("", h)
        rl.addLayout(form)
        mid = QHBoxLayout()
        g1 = QGroupBox("Raw channel inputs")
        l1 = QVBoxLayout(g1)
        self.chans = CheckList(list(dict.fromkeys(sub.channels + self.cfg.channels)), self.cfg.channels)
        l1.addWidget(self.chans)
        mid.addWidget(g1)
        g2 = QGroupBox("Indicator feature inputs")
        l2 = QVBoxLayout(g2)
        self.feats = CheckList([i.label for i in sub.indicators], self.cfg.features)
        l2.addWidget(self.feats)
        mid.addWidget(g2)
        self.pbox = QGroupBox("Parameters")
        self.pbox_lay = QVBoxLayout(self.pbox)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(self.pbox)
        mid.addWidget(sc, 1)
        self.g1, self.g2 = g1, g2
        rl.addLayout(mid, 1)
        split.addWidget(right)
        split.setSizes([280, 700])
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.form = None
        self._type_changed()

    def _type_changed(self, *_):
        tid = self.picker.current_type()
        if not tid:
            return
        cls = registry.MODELS[tid]
        src = registry.PLUGIN_SOURCES.get(tid, "")
        self.desc.setText(f"<b>{cls.name}</b> &nbsp;<i>({cls.kind}, inputs: {cls.inputs})</i><br>"
                          f"{cls.description}<br><small>Source: {src}</small>")
        if self.form:
            self.form.setParent(None)
        self.form = ParamForm(cls.params, self.cfg.params if tid == self.cfg.type_id else {})
        self.pbox_lay.addWidget(self.form)
        self.g1.setEnabled(cls.inputs in ("raw", "both"))
        self.g2.setEnabled(cls.inputs in ("features", "both"))
        if self._new or tid != self.cfg.type_id:
            self.direction.setCurrentIndex([k for k, _ in DIRECTIONS].index(cls.default_direction))
        if not self.label.text() or self.label.text() in {c.name for c in registry.MODELS.values()}:
            self.label.setText(cls.name)

    def _accept(self):
        c = self.cfg
        tid = self.picker.current_type()
        if not tid:
            return
        c.type_id = tid
        c.label = self.label.text().strip() or registry.MODELS[tid].name
        c.window_s = self.window.value()
        c.history_len = self.hist.value()
        c.update_s = self.update_s.value()
        c.direction = self.direction.currentData()
        c.warn, c.alarm = self.warn.value(), self.alarm.value()
        c.show_on_overview = self.overview.isChecked()
        c.enabled = self.enabled.isChecked()
        c.channels = self.chans.checked()
        c.features = self.feats.checked()
        c.params = self.form.values()
        self.result_cfg = c
        self.accept()


# =============================================================================== subcomponent
class SubcomponentDialog(QDialog):
    def __init__(self, project: ProjectState, sub: Optional[SubcomponentConfig], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Subcomponent" if sub else "New subcomponent")
        self.resize(560, 620)
        self.project = project
        self.sub = copy.deepcopy(sub) if sub else SubcomponentConfig(name="New subcomponent")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(self.sub.name)
        form.addRow("Name", self.name)
        self.kind = QComboBox()
        for k, t in SUBCOMPONENT_KINDS.items():
            self.kind.addItem(t, k)
        self.kind.setCurrentIndex(max(self.kind.findData(self.sub.kind), 0))
        self.kind.setToolTip("Used to suggest suitable indicators")
        form.addRow("Type", self.kind)
        self.desc = QLineEdit(self.sub.description)
        form.addRow("Description", self.desc)
        self.color_btn = QPushButton()
        self._color = self.sub.color
        self._paint_color()
        self.color_btn.clicked.connect(self._pick_color)
        form.addRow("Colour", self.color_btn)
        self.speed = QComboBox()
        self.speed.addItem("(none – use nominal)", "")
        for c in project.channels:
            self.speed.addItem(c.name, c.name)
        i = self.speed.findData(self.sub.speed_channel)
        self.speed.setCurrentIndex(max(i, 0))
        form.addRow("Speed channel [rpm]", self.speed)
        self.rpm = QDoubleSpinBox()
        self.rpm.setRange(0, 1e6)
        self.rpm.setDecimals(0)
        self.rpm.setSuffix(" rpm")
        self.rpm.setValue(self.sub.nominal_rpm)
        form.addRow("Nominal speed", self.rpm)
        lay.addLayout(form)
        g = QGroupBox("Channels belonging to this subcomponent")
        gl = QVBoxLayout(g)
        self.chans = CheckList([c.name for c in project.channels], self.sub.channels)
        gl.addWidget(self.chans)
        lay.addWidget(g, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _paint_color(self):
        self.color_btn.setText(self._color)
        self.color_btn.setStyleSheet(f"QPushButton {{ border-left: 14px solid {self._color}; }}")

    def _pick_color(self):
        from PySide6.QtGui import QColor
        c = QColorDialog.getColor(QColor(self._color), self)
        if c.isValid():
            self._color = c.name()
            self._paint_color()

    def _accept(self):
        name = self.name.text().strip()
        if not name:
            return
        if any(s.name == name and s.id != self.sub.id for s in self.project.subcomponents):
            QMessageBox.warning(self, "Name", "A subcomponent with this name already exists.")
            return
        s = self.sub
        s.name, s.description, s.color = name, self.desc.text(), self._color
        s.kind = self.kind.currentData()
        s.speed_channel = self.speed.currentData()
        s.nominal_rpm = self.rpm.value()
        s.channels = self.chans.checked()
        s.plot.channels = [c for c in s.plot.channels if c in s.channels] or s.channels[:2]
        self.result_cfg = s
        self.accept()
