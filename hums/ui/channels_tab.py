"""Channels tab: acquisition hardware, task groups and every sensor channel in one place,
with a live signal preview for checking wiring and scaling."""
from __future__ import annotations

from typing import Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMenu, QPushButton, QScrollArea, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from hums.core.config import CHANNEL_KINDS, ProjectState
from hums.core.datahub import DataHub
from hums.core.recommend import SENSOR_PRESETS
from hums.ui import theme
from hums.ui.widgets.common import Card, fmt_value


class BatchAddDialog(QDialog):
    """Add N sensors of one type at once (same presets as the setup wizard)."""

    def __init__(self, project: ProjectState, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add sensors")
        self.resize(520, 260)
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.count = QSpinBox()
        self.count.setRange(1, 64)
        self.count.setValue(1)
        f.addRow("Number of sensors", self.count)
        self.preset = QComboBox()
        self.preset.addItems(list(SENSOR_PRESETS))
        f.addRow("Sensor type", self.preset)
        self.prefix = QLineEdit("ACC")
        f.addRow("Name prefix", self.prefix)
        self.group = QComboBox()
        self.group.addItem("(automatic – by sensor type)", "")
        for g in project.hardware.groups:
            self.group.addItem(f"{g.name} ({g.sample_rate:g} S/s)", g.id)
        f.addRow("Task group", self.group)
        lay.addLayout(f)
        n = QLabel("DAQmx settings, task group and physical channels are filled in automatically; "
                   "fine-tune each channel afterwards with Edit.")
        n.setWordWrap(True)
        n.setProperty("muted", True)
        lay.addWidget(n)
        self.preset.currentTextChanged.connect(lambda t: self.prefix.setText(
            {"Accel": "ACC", "Dynam": "DYN_P", "Press": "P", "Therm": "TC", "RTD P": "RTD", "Speed": "SPEED",
             "Volta": "V"}.get(t[:5], "CH")))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Add")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class GroupCard(Card):
    def __init__(self, title, lines, gid, parent=None):
        super().__init__(parent, clickable=True)
        self.gid = gid
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet("font-weight: 600;")
        lay.addWidget(t)
        for l in lines:
            x = QLabel(l)
            x.setProperty("muted", True)
            x.setStyleSheet("font-size: 9pt;")
            lay.addWidget(x)

    def set_selected(self, on: bool):
        self.setStyleSheet(f"QFrame#Card {{ border: 2px solid {theme.ACCENT}; }}" if on else "")


class ChannelSetupTab(QWidget):
    add_requested = Signal()
    batch_requested = Signal()
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    duplicate_requested = Signal(str)
    hardware_requested = Signal()
    enabled_toggled = Signal(str, bool)

    COLS = ["On", "Channel", "Live value", "Group", "Physical channel", "Measurement", "Class", "Sensitivity / scaling",
            "Used by"]

    def __init__(self, project: ProjectState, hub: DataHub, parent=None):
        super().__init__(parent)
        self.project, self.hub = project, hub
        self._filter_group: Optional[str] = None
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel("Channels & acquisition")
        t.setStyleSheet("font-size: 17pt; font-weight: 600;")
        self.summary = QLabel()
        self.summary.setProperty("muted", True)
        col.addWidget(t)
        col.addWidget(self.summary)
        head.addLayout(col)
        head.addStretch(1)
        for icon, text, tip, sig, primary in (
                ("plus", "Add sensors", "Add one or more sensors from a preset", self.batch_requested, True),
                ("wave", "Add channel", "Add a single channel with full settings", self.add_requested, False),
                ("cpu", "Hardware && task groups", "Backend, sample clocks, NI device discovery", self.hardware_requested, False)):
            b = QPushButton(theme.icon(icon, "#ffffff" if primary else None), text)
            b.setToolTip(tip)
            if primary:
                b.setObjectName("Primary")
            b.clicked.connect(sig)
            head.addWidget(b)
        root.addLayout(head)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)

        # left: task groups
        left = QFrame()
        left.setObjectName("Panel")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(10, 8, 10, 10)
        lab = QLabel("Task groups (sample clocks)")
        lab.setObjectName("SectionTitle")
        ll.addWidget(lab)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        self.group_host = QWidget()
        self.group_lay = QVBoxLayout(self.group_host)
        self.group_lay.setContentsMargins(0, 0, 4, 0)
        self.group_lay.setSpacing(8)
        sc.setWidget(self.group_host)
        ll.addWidget(sc, 1)
        left.setMinimumWidth(240)
        split.addWidget(left)

        # middle: table
        mid = QFrame()
        mid.setObjectName("Panel")
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(10, 8, 10, 10)
        bar = QHBoxLayout()
        self.table_title = QLabel("All channels")
        self.table_title.setObjectName("SectionTitle")
        bar.addWidget(self.table_title)
        bar.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name, module, type…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self._apply_filter)
        bar.addWidget(self.search)
        for icon, tip, fn in (("edit", "Edit selected", lambda: self._emit(self.edit_requested)),
                              ("layers", "Duplicate selected", lambda: self._emit(self.duplicate_requested)),
                              ("trash", "Delete selected", lambda: self._emit(self.delete_requested))):
            b = QPushButton(theme.icon(icon), "")
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bar.addWidget(b)
        ml.addLayout(bar)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, c: c != 0 and self._emit(self.edit_requested))
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        ml.addWidget(self.table, 1)
        split.addWidget(mid)

        # right: live preview
        right = QFrame()
        right.setObjectName("Panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 8, 10, 10)
        self.prev_title = QLabel("Live preview")
        self.prev_title.setObjectName("SectionTitle")
        rl.addWidget(self.prev_title)
        self.prev_info = QLabel("Select a channel to check its signal (wiring, polarity, scaling).")
        self.prev_info.setWordWrap(True)
        self.prev_info.setProperty("muted", True)
        rl.addWidget(self.prev_info)
        self.plot = pg.PlotWidget()
        theme.style_plot(self.plot, "time [s]", "")
        self.curve = self.plot.plot(pen=pg.mkPen(theme.PLOT_COLORS[0], width=1.2))
        self.plot.setDownsampling(auto=True, mode="peak")
        self.plot.setClipToView(True)
        rl.addWidget(self.plot, 1)
        grid = QGridLayout()
        self.stats = {}
        for i, k in enumerate(("Mean", "RMS (AC)", "Min", "Max", "Peak-peak", "Sample rate")):
            a = QLabel(k)
            a.setProperty("muted", True)
            v = QLabel("—")
            v.setStyleSheet("font-weight: 600;")
            grid.addWidget(a, i // 2, (i % 2) * 2)
            grid.addWidget(v, i // 2, (i % 2) * 2 + 1)
            self.stats[k] = v
        rl.addLayout(grid)
        h = QHBoxLayout()
        h.addWidget(QLabel("Window"))
        self.win = QComboBox()
        for s in ("0.1 s", "0.5 s", "2 s", "10 s", "60 s"):
            self.win.addItem(s, float(s.split()[0]))
        self.win.setCurrentIndex(2)
        h.addWidget(self.win)
        h.addStretch(1)
        rl.addLayout(h)
        right.setMinimumWidth(320)
        split.addWidget(right)
        split.setSizes([260, 900, 420])

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._live)
        self._timer.start(250)
        self.rebuild()

    # ------------------------------------------------------------------ build
    def rebuild(self):
        p = self.project
        rate = sum(g.sample_rate * len(p.channels_in_group(g.id)) for g in p.hardware.groups)
        backend = {"simulated": "Simulator", "nidaqmx": "NI-DAQmx"}.get(p.hardware.backend, p.hardware.backend)
        self.summary.setText(f"{backend} · {len(p.hardware.groups)} task groups · {len(p.channels)} channels "
                             f"({sum(c.enabled for c in p.channels)} enabled) · {rate / 1000:.1f} kS/s aggregate · "
                             f"≈ {rate * 4 * 3600 / 1e9:.2f} GB/h when recording")
        # group cards
        while self.group_lay.count():
            w = self.group_lay.takeAt(0).widget()
            if w:
                w.setParent(None)        # detach now; deleteLater alone leaves it visible until the next loop
                w.deleteLater()
        self.cards = []
        allc = GroupCard("All channels", [f"{len(p.channels)} channels"], None)
        allc.clicked.connect(lambda: self._set_group(None))
        self.group_lay.addWidget(allc)
        self.cards.append(allc)
        for g in p.hardware.groups:
            chs = [c for c in p.channels if c.group_id == g.id]
            mods = sorted({c.physical_channel.split("/")[0] for c in chs if "/" in c.physical_channel})
            card = GroupCard(g.name, [f"{g.sample_rate:g} S/s · read {g.read_block_s:g} s · buffer {g.buffer_s:g} s",
                                      f"{len(chs)} channels" + (f" · {', '.join(mods)}" if mods else "")], g.id)
            card.clicked.connect(lambda gid=g.id: self._set_group(gid))
            self.group_lay.addWidget(card)
            self.cards.append(card)
        orphans = [c for c in p.channels if not p.group(c.group_id)]
        if orphans:
            w = QLabel(f"⚠ {len(orphans)} channel(s) without a task group – edit them.")
            w.setWordWrap(True)
            w.setStyleSheet(f"color:{theme.sev_color(2)};")
            self.group_lay.addWidget(w)
        self.group_lay.addStretch(1)
        # table
        used = {}
        for s in p.subcomponents:
            for c in s.channels:
                used.setdefault(c, []).append(s.name)
        self.table.blockSignals(True)
        self.table.setRowCount(len(p.channels))
        for r, c in enumerate(p.channels):
            g = p.group(c.group_id)
            if c.kind in ("accelerometer", "iepe"):
                sens = f"{c.sensitivity:g} mV/{c.units if c.kind == 'iepe' else 'g'}"
            elif c.kind in ("thermocouple",):
                sens = f"type {c.tc_type}"
            elif c.kind == "rtd":
                sens = f"{c.rtd_type}, {c.rtd_wires}-wire"
            else:
                sens = ""
            if c.scale != 1.0 or c.offset != 0.0:
                sens += ("  ·  " if sens else "") + f"×{c.scale:g} {'+' if c.offset >= 0 else '−'} {abs(c.offset):g}"
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            on.setCheckState(Qt.Checked if c.enabled else Qt.Unchecked)
            on.setData(Qt.UserRole, c.id)
            self.table.setItem(r, 0, on)
            vals = [c.name, "—", g.name if g else "⚠ none", c.physical_channel,
                    CHANNEL_KINDS.get(c.kind, (c.kind,))[0], c.sensor_class, sens, ", ".join(used.get(c.name, [])) or "—"]
            for k, v in enumerate(vals, start=1):
                it = QTableWidgetItem(v)
                it.setData(Qt.UserRole, c.id)
                if k == 1:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                    it.setToolTip(c.description)
                if k == 2:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if not c.enabled:
                    it.setForeground(QColor(theme.INACTIVE))
                self.table.setItem(r, k, it)
        self.table.blockSignals(False)
        self._set_group(self._filter_group if (self._filter_group is None or p.group(self._filter_group)) else None)

    # ------------------------------------------------------------------ filter / selection
    def _set_group(self, gid):
        self._filter_group = gid
        for c in self.cards:
            c.set_selected(c.gid == gid)
        g = self.project.group(gid) if gid else None
        self.table_title.setText(f"{g.name} – {g.sample_rate:g} S/s" if g else "All channels")
        self._apply_filter()

    def _apply_filter(self, *_):
        q = self.search.text().strip().lower()
        for r, c in enumerate(self.project.channels):
            show = (self._filter_group is None or c.group_id == self._filter_group)
            if q:
                hay = " ".join([c.name, c.physical_channel, c.kind, c.sensor_class, c.units, c.description]).lower()
                show = show and q in hay
            self.table.setRowHidden(r, not show)

    def _cid(self) -> Optional[str]:
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.UserRole) if it else None

    def _emit(self, sig):
        cid = self._cid()
        if cid:
            sig.emit(cid)

    def _menu(self, pos):
        m = QMenu(self)
        if self.table.rowAt(pos.y()) >= 0:
            m.addAction(theme.icon("edit"), "Edit…", lambda: self._emit(self.edit_requested))
            m.addAction(theme.icon("layers"), "Duplicate", lambda: self._emit(self.duplicate_requested))
            m.addAction(theme.icon("trash"), "Delete", lambda: self._emit(self.delete_requested))
            m.addSeparator()
        m.addAction(theme.icon("plus"), "Add sensors…", self.batch_requested.emit)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _item_changed(self, item):
        if item.column() == 0:
            self.enabled_toggled.emit(item.data(Qt.UserRole), item.checkState() == Qt.Checked)

    def _selected(self):
        cid = self._cid()
        c = next((x for x in self.project.channels if x.id == cid), None)
        if c is None:
            return
        self.prev_title.setText(f"Live preview – {c.name}")
        g = self.project.group(c.group_id)
        self.prev_info.setText(f"{c.physical_channel} · {CHANNEL_KINDS.get(c.kind, (c.kind,))[0]} · {c.units}"
                               + (f" · {g.sample_rate:g} S/s" if g else ""))
        theme.set_axis_label(self.plot, "left", c.units)
        if g:
            idx = 2 if g.sample_rate >= 1000 else 4
            self.win.setCurrentIndex(idx)

    def _live(self):
        if not self.isVisible():
            return
        for r, c in enumerate(self.project.channels):
            it = self.table.item(r, 2)
            if it is not None and not self.table.isRowHidden(r):
                it.setText(fmt_value(self.hub.last_value(c.name), c.units) if self.hub.has(c.name) else "—")
        cid = self._cid()
        c = next((x for x in self.project.channels if x.id == cid), None)
        if c is None or not self.hub.has(c.name):
            self.curve.setData([], [])
            for v in self.stats.values():
                v.setText("—")
            return
        fs = self.hub.fs(c.name)
        y = self.hub.window(c.name, self.win.currentData())
        y = y[np.isfinite(y)]
        if len(y) == 0:
            return
        t = (np.arange(len(y)) - len(y)) / fs
        self.curve.setPen(pg.mkPen(theme.PLOT_COLORS[0], width=1.2))
        self.curve.setData(t, y)
        u = c.units
        self.stats["Mean"].setText(fmt_value(float(np.mean(y)), u))
        self.stats["RMS (AC)"].setText(fmt_value(float(np.std(y)), u))
        self.stats["Min"].setText(fmt_value(float(np.min(y)), u))
        self.stats["Max"].setText(fmt_value(float(np.max(y)), u))
        self.stats["Peak-peak"].setText(fmt_value(float(np.ptp(y)), u))
        self.stats["Sample rate"].setText(f"{fs:g} S/s")
