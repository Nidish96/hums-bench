"""Detail tab for one subcomponent: live waveform, spectrum, indicator table,
model outputs and trends."""
from __future__ import annotations

import math
from typing import Dict, List, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFrame,
                               QHBoxLayout, QHeaderView, QLabel, QMenu, QProgressBar, QPushButton,
                               QScrollArea, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem,
                               QToolButton, QVBoxLayout, QWidget)

from hums.core import registry
from hums.core.config import ProjectState, SubcomponentConfig
from hums.core.datahub import DataHub
from hums.core.engine import ModelResult, SubResult
from hums.core.status import Severity
from hums.core.trends import TrendStore
from hums.indicators import dsp
from hums.ui import theme
from hums.ui.widgets.asset_view import AssetView
from hums.ui.widgets.panel_host import ElidedLabel, PanelHost, RButton, panel_from_frame
from hums.ui.widgets.common import Card, StatusPill, fmt_value


def _alpha(color: str, a: int) -> QColor:
    c = QColor(color)
    c.setAlpha(a)
    return c


def _tool(icon, tip, cb, text=""):
    b = RButton(theme.icon(icon), text)
    b.setToolTip(f"{text} – {tip}" if text else tip)
    b.setIconSize(QSize(16, 16))
    b.clicked.connect(cb)
    return b


class ModelCard(Card):
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    trend_requested = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        cls = registry.MODELS.get(cfg.type_id)
        self.kind = getattr(cls, "kind", "regressor")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(theme.icon("brain", theme.ACCENT, 18).pixmap(18, 18))
        top.addWidget(ic)
        t = ElidedLabel(cfg.label)
        t.setStyleSheet("font-weight: 600;")
        top.addWidget(t, 1)
        k = QLabel(self.kind.upper())
        k.setObjectName("Chip")
        top.addWidget(k)
        self.pill = StatusPill(compact=True)
        top.addWidget(self.pill)
        for icn, tip, sig in (("activity", "Show trend", self.trend_requested),
                              ("edit", "Edit model", self.edit_requested),
                              ("trash", "Remove model", self.delete_requested)):
            b = QToolButton()
            b.setIcon(theme.icon(icn, theme.MUTED, 16))
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, s=sig: s.emit(self.cfg.id))
            top.addWidget(b)
        lay.addLayout(top)
        self.value = QLabel("—")
        self.value.setObjectName("BigValue")
        lay.addWidget(self.value)
        self.band = QLabel("")
        self.band.setProperty("muted", True)
        lay.addWidget(self.band)
        self.bars: Dict[str, QProgressBar] = {}
        self.bar_box = QVBoxLayout()
        self.bar_box.setSpacing(3)
        lay.addLayout(self.bar_box)
        self.msg = QLabel(cls.name if cls else f"⚠ unknown type {cfg.type_id}")
        self.msg.setProperty("muted", True)
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)

    def update_result(self, r: ModelResult):
        self.pill.set(r.severity)
        out = r.output
        if self.kind == "classifier" and out is not None and out.label:
            self.value.setText(out.label)
            for name, p in out.probabilities.items():
                if name not in self.bars:
                    row = QHBoxLayout()
                    lab = QLabel(name)
                    lab.setFixedWidth(120)
                    lab.setProperty("muted", True)
                    lab.setStyleSheet("font-size:9pt;")
                    bar = QProgressBar()
                    bar.setRange(0, 1000)
                    bar.setTextVisible(False)
                    bar.setFixedHeight(8)
                    pct = QLabel()
                    pct.setFixedWidth(40)
                    pct.setStyleSheet("font-size:9pt;")
                    row.addWidget(lab)
                    row.addWidget(bar, 1)
                    row.addWidget(pct)
                    self.bar_box.addLayout(row)
                    bar._pct = pct
                    self.bars[name] = bar
                b = self.bars[name]
                p = float(p) if p is not None and math.isfinite(p) else 0.0
                b.setValue(int(round(p * 1000)))
                b._pct.setText(f"{100 * p:.0f}%")
                c = theme.sev_color(r.severity) if name == out.label else theme.BAR_OTHER
                b.setStyleSheet(f"QProgressBar::chunk {{ background: {c}; border-radius: 4px; }}")
        else:
            self.value.setText(fmt_value(r.value, r.unit))
        self.value.setStyleSheet(f"color: {theme.sev_color(r.severity) if r.severity in (Severity.WARNING, Severity.ALARM) else theme.TEXT}; font-size: 20pt; font-weight: 600;")
        if out is not None and out.lower is not None and out.upper is not None:
            self.band.setText(f"Confidence band: {fmt_value(out.lower)} – {fmt_value(out.upper, r.unit)}")
        else:
            self.band.setText("")
        self.msg.setText(r.message or "")


class SubcomponentTab(QWidget):
    request_edit = Signal(str)                 # sub id
    request_add_indicator = Signal(str)
    request_edit_indicator = Signal(str, str)  # sub id, indicator id
    request_delete_indicator = Signal(str, str)
    request_duplicate_indicator = Signal(str, str)
    request_add_model = Signal(str)
    request_edit_model = Signal(str, str)
    request_delete_model = Signal(str, str)
    plot_config_changed = Signal()
    request_kinematics = Signal(str)
    request_suggest = Signal(str)
    request_baseline = Signal(str)

    def __init__(self, project: ProjectState, sub: SubcomponentConfig, hub: DataHub, trends: TrendStore,
                 parent=None):
        super().__init__(parent)
        self.project = project
        self.sub = sub
        self.hub = hub
        self.trends = trends
        self._trend_keys: List[str] = []
        self._last: Optional[SubResult] = None
        self._build()
        self.rebuild()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_plots)
        self._timer.start(100)

    # ================================================================== layout
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        self.setMinimumSize(360, 300)        # explicit: never inflate the main window

        # ---------------- header
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = ElidedLabel()
        self.title.setStyleSheet("font-size: 17pt; font-weight: 600;")
        self.title.setMinimumWidth(160)
        self.desc = ElidedLabel()
        self.desc.setProperty("muted", True)
        self.desc.setMinimumWidth(160)
        col.addWidget(self.title)
        col.addWidget(self.desc)
        head.addLayout(col, 1)
        head.addSpacing(12)
        self.pill = StatusPill()
        head.addWidget(self.pill, 0, Qt.AlignVCenter)
        self.rpm_lbl = QLabel()
        self.rpm_lbl.setProperty("muted", True)
        self.rpm_lbl.setStyleSheet("margin-left: 12px;")
        head.addWidget(self.rpm_lbl, 0, Qt.AlignVCenter)
        head.addSpacing(8)
        head.addWidget(_tool("plus", "Add a fault/defect indicator", lambda: self.request_add_indicator.emit(self.sub.id), "Indicator"))
        head.addWidget(_tool("brain", "Add an ML model (classifier / RUL / anomaly)", lambda: self.request_add_model.emit(self.sub.id), "Model"))
        head.addWidget(_tool("bolt", "Suggest indicators from sensors, type, bearings and gears", lambda: self.request_suggest.emit(self.sub.id), "Suggest"))
        head.addWidget(_tool("gauge", "Derive thresholds from healthy-state statistics", lambda: self.request_baseline.emit(self.sub.id), "Baseline"))
        self.pic_btn = _tool("image", "Picture of this subcomponent with sensor markers", lambda: None, "Picture")
        pm = QMenu(self)
        pm.addAction(theme.icon("image"), "Choose picture…", self._choose_picture)
        self.arrange_act = pm.addAction(theme.icon("move"), "Arrange sensor markers")
        self.arrange_act.setCheckable(True)
        self.arrange_act.toggled.connect(self._arrange)
        self.show_pic_act = pm.addAction("Show picture panel")
        self.show_pic_act.setCheckable(True)
        self.show_pic_act.setChecked(True)
        self.show_pic_act.toggled.connect(lambda on: self.pic_dock.setVisible(on and bool(self.sub.image)))
        pm.addSeparator()
        pm.addAction(theme.icon("trash"), "Remove picture", self._remove_picture)
        self.pic_btn.setMenu(pm)
        head.addWidget(self.pic_btn)
        head.addWidget(_tool("cpu", "Bearings & gears: geometry, tooth counts, defect / mesh frequencies", lambda: self.request_kinematics.emit(self.sub.id), "Kinematics"))
        head.addWidget(_tool("settings", "Edit subcomponent (name, type, channels, speed reference)", lambda: self.request_edit.emit(self.sub.id), "Configure"))
        root.addLayout(head)
        self._head = head

        # ---------------- body: dockable panels (drag by their headers, Panels ▸ to restore)
        self.host = PanelHost()
        root.addWidget(self.host, 1)
        frames = {}

        # waveform panel
        wf_panel = QFrame()
        wf_panel.setObjectName("Panel")
        wl = QVBoxLayout(wf_panel)
        wl.setContentsMargins(10, 8, 10, 6)
        bar = QHBoxLayout()
        lab = QLabel("Waveform")
        lab.setObjectName("SectionTitle")
        bar.addWidget(lab)
        self.chan_btn = QPushButton(theme.icon("layers"), "Channels")
        self.chan_menu = QMenu(self)
        self.chan_btn.setMenu(self.chan_menu)
        bar.addWidget(self.chan_btn)
        bar.addStretch(1)
        bar.addWidget(QLabel("Span"))
        self.span = QDoubleSpinBox()
        self.span.setRange(0.01, 600)
        self.span.setDecimals(2)
        self.span.setSuffix(" s")
        self.span.valueChanged.connect(self._plot_cfg)
        bar.addWidget(self.span)
        self.pause_btn = QPushButton(theme.icon("pause"), "")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setToolTip("Freeze plots")
        bar.addWidget(self.pause_btn)
        wl.addLayout(bar)
        self.wf = pg.PlotWidget()
        theme.style_plot(self.wf, "time [s]", "")
        self.wf.setClipToView(True)
        self.wf.setDownsampling(auto=True, mode="peak")
        self.wf_legend = self.wf.addLegend(offset=(-10, 10), labelTextColor=theme.MUTED, brush=theme.legend_brush())
        wl.addWidget(self.wf, 1)
        frames["waveform"] = ("Waveform", wf_panel)

        # spectrum panel
        sp_panel = QFrame()
        sp_panel.setObjectName("Panel")
        sl = QVBoxLayout(sp_panel)
        sl.setContentsMargins(10, 8, 10, 6)
        bar = QHBoxLayout()
        lab = QLabel("Spectrum")
        lab.setObjectName("SectionTitle")
        bar.addWidget(lab)
        bar.addStretch(1)
        self.marker_btn = QPushButton(theme.icon("activity"), "Markers")
        self.marker_btn.setToolTip("Overlay shaft orders, bearing defect frequencies and gear mesh / sidebands")
        mm = QMenu(self)
        self.marker_acts = {}
        for key, text in (("shaft", "Shaft orders (1X…6X)"), ("bearing", "Bearing defect frequencies"),
                          ("gear", "Gear mesh harmonics"), ("sideband", "Gear sidebands (±f_in)")):
            a = mm.addAction(text)
            a.setCheckable(True)
            a.setChecked(key != "sideband")
            self.marker_acts[key] = a
        self.marker_btn.setMenu(mm)
        bar.addWidget(self.marker_btn)
        self.log_cb = QCheckBox("dB")
        self.log_cb.setToolTip("Show amplitude in dB (20·log10)")
        self.log_cb.toggled.connect(self._plot_cfg)
        bar.addWidget(self.log_cb)
        bar.addWidget(QLabel("Max"))
        self.fmax = QDoubleSpinBox()
        self.fmax.setRange(0, 1e6)
        self.fmax.setDecimals(0)
        self.fmax.setSuffix(" Hz")
        self.fmax.setSpecialValueText("Nyquist")
        self.fmax.valueChanged.connect(self._plot_cfg)
        bar.addWidget(self.fmax)
        sl.addLayout(bar)
        self.sp = pg.PlotWidget()
        theme.style_plot(self.sp, "frequency [Hz]", "amplitude")
        sl.addWidget(self.sp, 1)
        self._order_lines = []
        self._marker_style = {
            "shaft": (QColor(*theme.GRID_LINE), theme.MUTED, 0.93),
            "bearing": (_alpha(theme.PLOT_COLORS[1], 160), theme.PLOT_COLORS[1], 0.80),
            "gear": (_alpha(theme.PLOT_COLORS[6], 180), theme.PLOT_COLORS[6], 0.67),
            "sideband": (_alpha(theme.PLOT_COLORS[6], 80), theme.MUTED, 0.55),
        }
        for k in range(60):
            ln = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(QColor(*theme.GRID_LINE), width=1, style=Qt.DashLine),
                                 label="", labelOpts={"position": 0.92, "color": theme.MUTED, "rotateAxis": (1, 0)})
            ln.setVisible(False)
            self.sp.addItem(ln, ignoreBounds=True)
            self._order_lines.append(ln)
        frames["spectrum"] = ("Spectrum", sp_panel)

        # trend panel
        tr_panel = QFrame()
        tr_panel.setObjectName("Panel")
        tl = QVBoxLayout(tr_panel)
        tl.setContentsMargins(10, 8, 10, 6)
        bar = QHBoxLayout()
        self.trend_title = ElidedLabel("Trend")
        self.trend_title.setObjectName("SectionTitle")
        bar.addWidget(self.trend_title, 1)
        hint = QLabel()
        hint.setPixmap(theme.icon("activity", theme.MUTED, 14).pixmap(14, 14))
        hint.setToolTip("Select rows in the indicator table (several to overlay), or click ⧉ on a model card")
        bar.addWidget(hint)
        tl.addLayout(bar)
        self.tr = pg.PlotWidget(axisItems={"bottom": theme.TimeAxis()})
        theme.style_plot(self.tr)
        self.tr_legend = self.tr.addLegend(offset=(10, 10), labelTextColor=theme.MUTED, brush=theme.legend_brush())
        tl.addWidget(self.tr, 1)
        frames["trend"] = ("Trend", tr_panel)

        # right: picture, indicators, models
        pic_frame = QFrame()
        pl = QVBoxLayout(pic_frame)
        pl.setContentsMargins(10, 8, 10, 10)
        hb = QHBoxLayout()
        lab = ElidedLabel("Picture & sensors")
        lab.setObjectName("SectionTitle")
        hb.addWidget(lab, 1)
        self.pic_hint = ElidedLabel("click a sensor to plot it")
        self.pic_hint.setMaximumWidth(260)
        self.pic_hint.setProperty("muted", True)
        hb.addWidget(self.pic_hint)
        pl.addLayout(hb)
        self.pic_view = AssetView(compact=True)
        self.pic_view.setMinimumHeight(160)
        self.pic_view.marker_clicked.connect(self._sensor_clicked)
        self.pic_view.marker_moved_signal.connect(self._sensor_moved)
        pl.addWidget(self.pic_view, 1)
        frames["picture"] = ("Picture & sensors", pic_frame)
        ind_panel = QFrame()
        ind_panel.setObjectName("Panel")
        il = QVBoxLayout(ind_panel)
        il.setContentsMargins(10, 8, 10, 10)
        hb = QHBoxLayout()
        lab = ElidedLabel("Fault / defect indicators")
        lab.setObjectName("SectionTitle")
        hb.addWidget(lab, 1)
        b = QToolButton()
        b.setIcon(theme.icon("plus", None, 16))
        b.setToolTip("Add indicator")
        b.clicked.connect(lambda: self.request_add_indicator.emit(self.sub.id))
        hb.addWidget(b)
        il.addLayout(hb)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["", "Indicator", "Value", "Warn", "Alarm", "Channels"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 26)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        for c in (2, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.Interactive)
        self.table.setColumnWidth(5, 120)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.cellDoubleClicked.connect(self._edit_row)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        il.addWidget(self.table, 1)
        frames["indicators"] = ("Fault / defect indicators", ind_panel)

        mdl_panel = QFrame()
        mdl_panel.setObjectName("Panel")
        ml = QVBoxLayout(mdl_panel)
        ml.setContentsMargins(10, 8, 10, 10)
        hb = QHBoxLayout()
        lab = ElidedLabel("Models – classification / RUL / anomaly")
        lab.setObjectName("SectionTitle")
        hb.addWidget(lab, 1)
        b = QToolButton()
        b.setIcon(theme.icon("plus", None, 16))
        b.setToolTip("Add model")
        b.clicked.connect(lambda: self.request_add_model.emit(self.sub.id))
        hb.addWidget(b)
        ml.addLayout(hb)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.model_host = QWidget()
        self.model_lay = QVBoxLayout(self.model_host)
        self.model_lay.setContentsMargins(0, 0, 0, 0)
        self.model_lay.setSpacing(8)
        scroll.setWidget(self.model_host)
        ml.addWidget(scroll, 1)
        frames["models"] = ("Models", mdl_panel)

        P = {k: panel_from_frame(f"{k}", t, f, self.host) for k, (t, f) in frames.items()}
        h = self.host
        h.add(P["waveform"], Qt.LeftDockWidgetArea)
        h.below(P["waveform"], P["spectrum"])
        h.below(P["spectrum"], P["trend"])
        h.add(P["picture"], Qt.RightDockWidgetArea)
        h.below(P["picture"], P["indicators"])
        h.below(P["indicators"], P["models"])
        h.resizeDocks([P["waveform"], P["picture"]], [900, 560], Qt.Horizontal)
        h.resizeDocks([P["waveform"], P["spectrum"], P["trend"]], [300, 260, 260], Qt.Vertical)
        h.resizeDocks([P["picture"], P["indicators"], P["models"]], [240, 300, 330], Qt.Vertical)
        h.finish()
        self.pic_dock = P["picture"]
        self.pic_panel = pic_frame
        self.panels_btn = _tool("panels", "Show / hide panels, reset the layout. Drag any panel by its header to "
                                "rearrange; drop it on another panel to stack them as tabs.", lambda: None, "Panels")
        self.panels_btn.setMenu(h.panels_menu(self))
        self._head.insertWidget(self._head.count() - 1, self.panels_btn)
        # narrow windows: one "Actions" menu instead of eight buttons
        am = QMenu(self)
        for icon, text, fn in (("plus", "Add indicator…", lambda: self.request_add_indicator.emit(self.sub.id)),
                               ("brain", "Add model…", lambda: self.request_add_model.emit(self.sub.id)),
                               ("bolt", "Suggest indicators…", lambda: self.request_suggest.emit(self.sub.id)),
                               ("gauge", "Baseline thresholds…", lambda: self.request_baseline.emit(self.sub.id)),
                               ("cpu", "Kinematics (bearings & gears)…", lambda: self.request_kinematics.emit(self.sub.id)),
                               ("settings", "Configure subcomponent…", lambda: self.request_edit.emit(self.sub.id))):
            am.addAction(theme.icon(icon), text, fn)
        am.addSeparator()
        pm2 = am.addMenu(theme.icon("image"), "Picture")
        pm2.addActions(self.pic_btn.menu().actions())
        am.addMenu(h.panels_menu(self)).setIcon(theme.icon("panels"))
        self.actions_btn = _tool("settings", "All actions for this subcomponent", lambda: None, "Actions")
        self.actions_btn.setMenu(am)
        self.actions_btn.hide()
        self._head.addWidget(self.actions_btn)

    # ================================================================== config
    def rebuild(self):
        s = self.sub
        self.title.setText(s.name)
        self.desc.setText(s.description or f"{len(s.channels)} channels · {len(s.indicators)} indicators · {len(s.models)} models")
        self.span.blockSignals(True)
        self.span.setValue(s.plot.time_span_s)
        self.span.blockSignals(False)
        self.fmax.blockSignals(True)
        self.fmax.setValue(s.plot.spectrum_max_hz)
        self.fmax.blockSignals(False)
        self.log_cb.blockSignals(True)
        self.log_cb.setChecked(s.plot.spectrum_log)
        self.log_cb.blockSignals(False)
        theme.set_axis_label(self.sp, 'left', 'amplitude [dB]' if s.plot.spectrum_log else 'amplitude')
        # channel menu
        self.chan_menu.clear()
        for c in s.channels:
            a = QAction(c, self.chan_menu)
            a.setCheckable(True)
            a.setChecked(c in s.plot.channels)
            a.toggled.connect(lambda on, name=c: self._toggle_channel(name, on))
            self.chan_menu.addAction(a)
        if not s.channels:
            a = self.chan_menu.addAction("(no channels – use Configure)")
            a.setEnabled(False)
        self._build_curves()
        self._rebuild_picture()
        # indicator table
        self.table.setRowCount(len(s.indicators))
        for r, ic in enumerate(s.indicators):
            items = [QTableWidgetItem(""), QTableWidgetItem(ic.label), QTableWidgetItem("—"),
                     QTableWidgetItem(fmt_value(ic.warn) if ic.warn is not None else "–"),
                     QTableWidgetItem(fmt_value(ic.alarm) if ic.alarm is not None else "–"),
                     QTableWidgetItem(", ".join(ic.channels))]
            cls = registry.INDICATORS.get(ic.type_id)
            items[1].setToolTip(f"{cls.name if cls else ic.type_id}\n{(cls.description if cls else '')}")
            items[1].setData(Qt.UserRole, ic.id)
            if not ic.enabled:
                for it in items:
                    it.setForeground(QColor(theme.INACTIVE))
            items[0].setIcon(theme.dot_icon(theme.sev_color(Severity.UNKNOWN)))
            f = QFont()
            f.setBold(True)
            items[2].setFont(f)
            for c in (2, 3, 4):
                items[c].setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            arrow = {"high": "▲", "low": "▼"}.get(ic.direction, "")
            items[3].setText(f"{items[3].text()} {arrow}".strip())
            for c, it in enumerate(items):
                self.table.setItem(r, c, it)
        # model cards
        while self.model_lay.count():
            w = self.model_lay.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        self.model_cards: Dict[str, ModelCard] = {}
        for mc in s.models:
            card = ModelCard(mc)
            card.edit_requested.connect(lambda mid: self.request_edit_model.emit(self.sub.id, mid))
            card.delete_requested.connect(lambda mid: self.request_delete_model.emit(self.sub.id, mid))
            card.trend_requested.connect(self._model_trend)
            self.model_lay.addWidget(card)
            self.model_cards[mc.id] = card
        if not s.models:
            e = QLabel("No models yet.\nClick ＋ to attach a classifier, RUL estimator or anomaly detector.")
            e.setAlignment(Qt.AlignCenter)
            e.setProperty("muted", True)
            self.model_lay.addWidget(e)
        self.model_lay.addStretch(1)
        valid = {ic.id for ic in s.indicators} | {"model:" + m.id for m in s.models}
        self._trend_keys = [k for k in self._trend_keys if k in valid]
        if not self._trend_keys and s.indicators:
            self._trend_keys = [s.indicators[0].id]
        if self._last:
            self.update_results(self._last)
        self.refresh_trend()

    def _build_curves(self):
        self.wf.clear()
        self.sp.clear()
        self.wf_legend.clear()
        for ln in self._order_lines:
            self.sp.addItem(ln, ignoreBounds=True)
        self._wf_curves, self._sp_curves = {}, {}
        for i, c in enumerate(self.sub.plot.channels):
            col = theme.PLOT_COLORS[i % len(theme.PLOT_COLORS)]
            ch = self.project.channel(c)
            name = f"{c} [{ch.units}]" if ch else c
            self._wf_curves[c] = self.wf.plot(pen=pg.mkPen(col, width=1.2), name=name)
            self._sp_curves[c] = self.sp.plot(pen=pg.mkPen(col, width=1.2))

    def _toggle_channel(self, name, on):
        ch = self.sub.plot.channels
        if on and name not in ch:
            ch.append(name)
        elif not on and name in ch:
            ch.remove(name)
        self._build_curves()
        self.plot_config_changed.emit()

    def _plot_cfg(self):
        self.sub.plot.time_span_s = self.span.value()
        self.sub.plot.spectrum_max_hz = self.fmax.value()
        self.sub.plot.spectrum_log = self.log_cb.isChecked()
        theme.set_axis_label(self.sp, 'left', 'amplitude [dB]' if self.sub.plot.spectrum_log else 'amplitude')
        self.plot_config_changed.emit()

    # ================================================================== table interaction
    def _row_id(self, row):
        it = self.table.item(row, 1)
        return it.data(Qt.UserRole) if it else None

    def _edit_row(self, row, col):
        iid = self._row_id(row)
        if iid:
            self.request_edit_indicator.emit(self.sub.id, iid)

    def _table_menu(self, pos):
        row = self.table.rowAt(pos.y())
        m = QMenu(self)
        if row >= 0:
            iid = self._row_id(row)
            m.addAction(theme.icon("edit"), "Edit…", lambda: self.request_edit_indicator.emit(self.sub.id, iid))
            m.addAction(theme.icon("layers"), "Duplicate", lambda: self.request_duplicate_indicator.emit(self.sub.id, iid))
            m.addAction(theme.icon("trash"), "Remove", lambda: self.request_delete_indicator.emit(self.sub.id, iid))
            m.addSeparator()
        m.addAction(theme.icon("plus"), "Add indicator…", lambda: self.request_add_indicator.emit(self.sub.id))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _selection_changed(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        keys = [self._row_id(r) for r in rows if self._row_id(r)]
        if keys:
            self._trend_keys = keys
            self.refresh_trend()

    def _model_trend(self, mid):
        self._trend_keys = ["model:" + mid]
        self.table.clearSelection()
        self.refresh_trend()

    # ================================================================== live updates
    def resizeEvent(self, e):
        super().resizeEvent(e)
        # toolbar collapses to icons on narrow windows instead of forcing the window wider
        width = self.width()
        compact = width < 1380
        narrow = width < 980
        for i in range(self._head.count()):
            w = self._head.itemAt(i).widget()
            if isinstance(w, RButton) and w is not getattr(self, "actions_btn", None):
                w.set_compact(compact)
                w.setVisible(not narrow)
        if hasattr(self, "actions_btn"):
            self.actions_btn.setVisible(narrow)
        self.rpm_lbl.setVisible(width >= 760)

    def restyle(self):
        """Re-apply theme colours in place (called on a light/dark switch) instead of rebuilding
        the whole tab. Window-level restyle handles the QSS, axes and legends; here we re-colour
        the persistent plot curves, the spectrum markers and the asset picture."""
        import pyqtgraph as pg
        pc = theme.PLOT_COLORS
        for i, cur in enumerate(getattr(self, "_wf_curves", {}).values()):
            cur.setPen(pg.mkPen(pc[i % len(pc)], width=1.2))
        for i, cur in enumerate(getattr(self, "_sp_curves", {}).values()):
            cur.setPen(pg.mkPen(pc[i % len(pc)], width=1.2))
        self._marker_style = {
            "shaft": (QColor(*theme.GRID_LINE), theme.MUTED, 0.93),
            "bearing": (_alpha(pc[1], 160), pc[1], 0.80),
            "gear": (_alpha(pc[6], 180), pc[6], 0.67),
            "sideband": (_alpha(pc[6], 80), theme.MUTED, 0.55),
        }
        for ln in getattr(self, "_order_lines", []):
            ln.setPen(pg.mkPen(QColor(*theme.GRID_LINE), width=1, style=Qt.DashLine))
        for lg in (getattr(self, "wf_legend", None), getattr(self, "tr_legend", None)):
            if lg is not None:
                lg.setBrush(theme.legend_brush())
                lg.setLabelTextColor(theme.MUTED)
        if hasattr(self, "pic_view"):
            self.pic_view.restyle()

    # ================================================================== picture
    def _rebuild_picture(self):
        s = self.sub
        has = bool(s.image)
        self.pic_dock.setVisible(has and self.show_pic_act.isChecked())
        if not has:
            return
        self.pic_view.set_image(s.image)
        n = len(s.channels)
        for i, c in enumerate(s.channels):
            if c not in s.sensor_pos:
                s.sensor_pos[c] = [round(0.1 + 0.8 * (i / max(n - 1, 1)), 3), 0.88]
        self.pic_view.set_markers([(c, c, s.sensor_pos[c]) for c in s.channels])
        self.pic_view.set_edit_mode(self.arrange_act.isChecked())

    def _choose_picture(self):
        from PySide6.QtWidgets import QFileDialog
        f, _ = QFileDialog.getOpenFileName(self, f"Picture of {self.sub.name}", "",
                                           "Images (*.png *.jpg *.jpeg *.bmp *.svg);;All files (*)")
        if f:
            self.sub.image = f
            self.show_pic_act.setChecked(True)
            self._rebuild_picture()
            self.plot_config_changed.emit()
            self.pic_hint.setText("use Picture ▸ Arrange sensor markers to place the sensors")

    def _remove_picture(self):
        self.sub.image = ""
        self._rebuild_picture()
        self.plot_config_changed.emit()

    def _arrange(self, on):
        self.pic_view.set_edit_mode(on)
        self.pic_hint.setText("drag the sensor markers, then untick Arrange" if on else "click a sensor to plot it")

    def _sensor_moved(self, ch, x, y):
        self.sub.sensor_pos[ch] = [round(x, 4), round(y, 4)]
        self.plot_config_changed.emit()

    def _sensor_clicked(self, ch):
        if ch not in self.sub.plot.channels:
            self.sub.plot.channels.append(ch)
            for a in self.chan_menu.actions():
                if a.text() == ch:
                    a.blockSignals(True)
                    a.setChecked(True)
                    a.blockSignals(False)
            self._build_curves()
        rows = [r for r in range(self.table.rowCount())
                if ch in next((i.channels for i in self.sub.indicators if i.id == self._row_id(r)), [])]
        self.table.clearSelection()
        for r in rows:
            self.table.selectRow(r) if r == rows[0] else self.table.item(r, 1).setSelected(True)

    def _update_picture_status(self, r: SubResult):
        if not self.sub.image:
            return
        by_ch: Dict[str, list] = {}
        res = {x.id: x for x in r.indicators}
        for ic in self.sub.indicators:
            x = res.get(ic.id)
            if x is None:
                continue
            for c in ic.channels:
                by_ch.setdefault(c, []).append(x)
        for c in self.sub.channels:
            lst = by_ch.get(c, [])
            sev = Severity.worst([x.severity for x in lst if x.severity != Severity.UNKNOWN]) if any(
                x.severity != Severity.UNKNOWN for x in lst) else (Severity.NORMAL if self.hub.has(c) else Severity.UNKNOWN)
            ch = self.project.channel(c)
            live = fmt_value(self.hub.last_value(c), ch.units if ch else "") if self.hub.has(c) else "no data"
            summary = f"Live: {live}<br>" + "<br>".join(f"{x.label}: {fmt_value(x.value, x.unit)}" for x in lst[:6])
            self.pic_view.set_status(c, sev, summary)

    def update_results(self, r: SubResult):
        self._last = r
        self._update_picture_status(r)
        self.pill.set(r.severity)
        by_id = {x.id: x for x in r.indicators}
        for row in range(self.table.rowCount()):
            iid = self._row_id(row)
            ir = by_id.get(iid)
            if ir is None:
                continue
            col = theme.sev_color(ir.severity)
            self.table.item(row, 0).setIcon(theme.dot_icon(col))
            v = self.table.item(row, 2)
            v.setText(fmt_value(ir.value, ir.unit) if ir.value is not None else (ir.message or "—"))
            v.setForeground(QColor(col if ir.severity in (Severity.WARNING, Severity.ALARM, Severity.FAULT) else theme.TEXT))
            v.setToolTip(ir.message or ir.severity.label)
        for mr in r.models:
            card = getattr(self, "model_cards", {}).get(mr.id)
            if card:
                card.update_result(mr)
        if self.isVisible():
            self.refresh_trend()

    def _rpm(self):
        s = self.sub
        if s.speed_channel and self.hub.has(s.speed_channel):
            w = self.hub.window(s.speed_channel, 1.0)
            w = w[np.isfinite(w)]
            if len(w):
                return float(w.mean())
        return s.nominal_rpm or None

    def refresh_plots(self):
        if not self.isVisible() or self.pause_btn.isChecked():
            return
        rpm = self._rpm()
        self.rpm_lbl.setText(f"⟳ {rpm:,.0f} rpm" if rpm else "")
        span = self.sub.plot.time_span_s
        fmax_cfg = self.sub.plot.spectrum_max_hz
        fmax_seen = 0
        for c, curve in self._wf_curves.items():
            if not self.hub.has(c):
                curve.setData([], [])
                self._sp_curves[c].setData([], [])
                continue
            fs = self.hub.fs(c)
            y = self.hub.window(c, span)
            if len(y):
                t = (np.arange(len(y)) - len(y)) / fs
                curve.setData(t, y)
            ys = self.hub.window(c, max(2.0, span)) if fs >= 50 else self.hub.window(c, 60.0)
            ys = ys[np.isfinite(ys)]
            if len(ys) >= 32:
                f, a = dsp.amplitude_spectrum(ys, fs, avg=self.sub.plot.spectrum_avg)
                m = f <= (fmax_cfg or f[-1])
                if self.sub.plot.spectrum_log:
                    a = 20 * np.log10(np.maximum(a, 1e-9))
                self._sp_curves[c].setData(f[m], a[m])
                fmax_seen = max(fmax_seen, f[m][-1] if m.any() else 0)
        self._update_markers(rpm, fmax_cfg or fmax_seen or 1e9)

    def _update_markers(self, rpm, fmax):
        from hums.core.machinery import characteristic_frequencies
        on = {k for k, a in self.marker_acts.items() if a.isChecked()}
        cf = sorted([c for c in characteristic_frequencies(self.sub, rpm, n_orders=6) if c.kind in on and 0 < c.hz <= fmax], key=lambda c: (c.hz, c.kind != "gear")) if rpm else []
        cf = cf[:len(self._order_lines)]
        (x0, x1), _ = self.sp.getViewBox().viewRange()
        min_gap = 0.025 * max(x1 - x0, 1e-9)          # label spacing: 2.5 % of visible span
        last_lab = -1e18
        show_lab = []
        for c in cf:
            ok = c.kind != "sideband" and c.hz - last_lab >= min_gap
            show_lab.append(ok)
            if ok:
                last_lab = c.hz
        for i, ln in enumerate(self._order_lines):
            if i < len(cf):
                c = cf[i]
                pen_c, txt_c, pos = self._marker_style[c.kind]
                key = (c.component, c.label, show_lab[i])
                if getattr(ln, "_key", None) != key:
                    ln._key = key
                    ln.setPen(pg.mkPen(pen_c, width=1, style=Qt.DashLine))
                    lab = "" if not show_lab[i] else (c.label if c.kind != "bearing" else f"{c.label} {c.component[8:]}")
                    ln.label.setFormat(lab)
                    ln.label.setColor(txt_c)
                    ln.label.setPosition(pos)
                    ln.setToolTip(f"{c.component}: {c.label} = {c.hz:.2f} Hz")
                ln.setPos(c.hz)
                ln.setVisible(True)
            else:
                ln.setVisible(False)

    def refresh_trend(self):
        self.tr.clear()
        self.tr_legend.clear()
        names = []
        single = len(self._trend_keys) == 1
        for i, key in enumerate(self._trend_keys):
            if key.startswith("model:"):
                cfg = next((m for m in self.sub.models if m.id == key[6:]), None)
            else:
                cfg = next((x for x in self.sub.indicators if x.id == key), None)
            if cfg is None:
                continue
            t, v = self.trends.get(self.sub.id, key)
            col = theme.PLOT_COLORS[i % len(theme.PLOT_COLORS)]
            ok = np.isfinite(v) & np.isfinite(t)
            if ok.any():          # an all-NaN series (still buffering) breaks the date axis autorange
                self.tr.plot(t[ok], v[ok], pen=pg.mkPen(col, width=1.6), name=cfg.label)
            names.append(cfg.label)
            if single:
                for th, sev in ((cfg.warn, Severity.WARNING), (cfg.alarm, Severity.ALARM)):
                    if th is not None and cfg.direction != "none":
                        pen = pg.mkPen(theme.sev_color(sev), width=1.2, style=Qt.DashLine)
                        self.tr.addItem(pg.InfiniteLine(pos=th, angle=0, pen=pen))
                        # threshold value goes in the legend – on-plot labels collide when limits are close
                        self.tr.plot([], [], pen=pen, name=f"{sev.label} {fmt_value(th)}")
        self.trend_title.setText("Trend — " + ", ".join(names) if names else "Trend")
