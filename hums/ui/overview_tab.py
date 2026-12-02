"""Overview: large asset picture with live status markers + one summary card per
subcomponent ("at a glance"). Click any marker or card to drill down."""
from __future__ import annotations

import time
from typing import Dict

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSplitter, QVBoxLayout, QWidget)

from hums.core.config import ProjectState, SubcomponentConfig
from hums.core.engine import SubResult
from hums.core.status import Severity
from hums.core.trends import TrendStore
from hums.ui import theme
from hums.ui.widgets.asset_view import AssetView
from hums.ui.widgets.panel_host import ElidedLabel
from hums.ui.widgets.common import AccentCard, KPITile, Sparkline, StatusPill, fmt_value, hline


class SummaryCard(AccentCard):
    open_requested = Signal(str)
    MAX_ROWS = 4

    def __init__(self, sub: SubcomponentConfig, parent=None):
        super().__init__(parent, clickable=True)
        self.sub = sub
        self.clicked.connect(lambda: self.open_requested.emit(self.sub.id))
        self.setMinimumWidth(300)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 14, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background:{sub.color}; border-radius:5px;")
        top.addWidget(dot)
        name = QLabel(sub.name)
        name.setStyleSheet("font-size: 12pt; font-weight: 600;")
        top.addWidget(name)
        top.addStretch(1)
        self.pill = StatusPill(compact=True)
        top.addWidget(self.pill)
        go = QPushButton(theme.icon("chevron", theme.MUTED, 16), "")
        go.setObjectName("Flat")
        go.setToolTip("Open details")
        go.clicked.connect(lambda: self.open_requested.emit(self.sub.id))
        top.addWidget(go)
        lay.addLayout(top)
        self.headline = QLabel("Waiting for data…")
        self.headline.setProperty("muted", True)
        self.headline.setWordWrap(True)
        lay.addWidget(self.headline)
        lay.addWidget(hline())

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self.rows: Dict[str, tuple] = {}
        shown = [i for i in sub.indicators if i.show_on_overview and i.enabled]
        r = 0
        for ic in shown[: self.MAX_ROWS]:
            lab = ElidedLabel(ic.label)
            lab.setProperty("muted", True)
            lab.setStyleSheet("font-size:9pt;")
            val = QLabel("—")
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setStyleSheet("font-weight:600;")
            spark = Sparkline(height=22)
            spark.setFixedWidth(90)
            grid.addWidget(lab, r, 0)
            grid.addWidget(spark, r, 1)
            grid.addWidget(val, r, 2)
            self.rows[ic.id] = (val, spark, ic)
            r += 1
        for mc in [m for m in sub.models if m.show_on_overview and m.enabled][:2]:
            lab = ElidedLabel("◆ " + mc.label)
            lab.setObjectName("Accent")
            lab.setStyleSheet("font-size:9pt;")
            val = QLabel("—")
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setStyleSheet("font-weight:600;")
            spark = Sparkline(height=22)
            spark.setFixedWidth(90)
            grid.addWidget(lab, r, 0)
            grid.addWidget(spark, r, 1)
            grid.addWidget(val, r, 2)
            self.rows["model:" + mc.id] = (val, spark, mc)
            r += 1
        grid.setColumnStretch(0, 1)
        lay.addLayout(grid)
        extra = len(shown) - self.MAX_ROWS
        if extra > 0:
            more = QLabel(f"+{extra} more indicators")
            more.setProperty("muted", True)
            more.setStyleSheet("font-size:8pt;")
            lay.addWidget(more)
        if not self.rows:
            e = QLabel("No indicators yet – open the tab to add some.")
            e.setProperty("muted", True)
            lay.addWidget(e)

    def update_result(self, r: SubResult, trends: TrendStore):
        self.pill.set(r.severity)
        self.set_accent(theme.sev_color(r.severity))
        bad = [i for i in r.indicators if i.severity in (Severity.ALARM, Severity.WARNING)]
        bad += [m for m in r.models if m.severity in (Severity.ALARM, Severity.WARNING)]
        bad.sort(key=lambda x: -int(x.severity))
        if bad:
            self.headline.setText("⚠ " + " · ".join(
                f"{b.label} {fmt_value(b.value, b.unit) if not getattr(b, 'output', None) or not b.output.label else b.output.label}"
                for b in bad[:3]))
            self.headline.setStyleSheet(f"color:{theme.sev_color(bad[0].severity)};")
        elif r.severity == Severity.NORMAL:
            self.headline.setText("All monitored indicators within limits")
            self.headline.setStyleSheet(f"color:{theme.MUTED};")
        else:
            errs = [i for i in r.indicators + r.models if i.severity == Severity.FAULT]
            self.headline.setText(f"{len(errs)} evaluation error(s) – open for details" if errs else "Waiting for data…")
            self.headline.setStyleSheet(f"color:{theme.MUTED};")
        res = {x.id: x for x in r.indicators}
        res.update({"model:" + m.id: m for m in r.models})
        for key, (val, spark, cfg) in self.rows.items():
            x = res.get(key)
            if x is None:
                continue
            col = theme.sev_color(x.severity)
            out = getattr(x, "output", None)
            txt = out.label if out is not None and out.label else fmt_value(x.value, x.unit)
            val.setText(txt)
            val.setStyleSheet(f"font-weight:600; color:{col if x.severity in (Severity.WARNING, Severity.ALARM) else theme.TEXT};")
            _, v = trends.get(self.sub.id, key, last=120)
            spark.set_data(v, col if x.severity in (Severity.WARNING, Severity.ALARM) else self.sub.color,
                           cfg.warn if cfg.direction != "none" else None,
                           cfg.alarm if cfg.direction != "none" else None)


class OverviewTab(QWidget):
    open_sub = Signal(str)
    marker_moved = Signal(str, float, float)
    image_changed = Signal(str)
    add_sub_requested = Signal()

    def __init__(self, project: ProjectState, trends: TrendStore, parent=None):
        super().__init__(parent)
        self.project = project
        self.trends = trends
        self.cards: Dict[str, SummaryCard] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(12)

        # KPI row
        kpis = QGridLayout()
        kpis.setSpacing(12)
        self.kpi_grid = kpis
        self._kpi_cols = 0
        self.k_health = KPITile("Asset health", "activity")
        self.k_alarms = KPITile("Active alarms", "bell")
        self.k_warn = KPITile("Warnings", "bolt")
        self.k_time = KPITile("Data time", "clock")
        self.k_source = KPITile("Source", "cpu")
        self.kpis = [self.k_health, self.k_alarms, self.k_warn, self.k_time, self.k_source]
        self._layout_kpis()
        root.addLayout(kpis)

        from hums.ui.widgets.panel_host import ElidedLabel, PanelHost, panel_from_frame
        self.host = PanelHost()
        root.addWidget(self.host, 1)

        # asset view panel
        panel = QFrame()
        panel.setObjectName("Panel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(10, 8, 10, 10)
        bar = QHBoxLayout()
        self.asset_title = ElidedLabel()
        self.asset_title.setObjectName("SectionTitle")
        bar.addWidget(self.asset_title, 1)
        self.edit_btn = QPushButton(theme.icon("move"), "Arrange markers")
        self.edit_btn.setCheckable(True)
        self.edit_btn.setToolTip("Drag the subcomponent markers onto the picture")
        self.edit_btn.toggled.connect(self._edit_mode)
        bar.addWidget(self.edit_btn)
        img = QPushButton(theme.icon("image"), "Asset image…")
        img.clicked.connect(self._choose_image)
        bar.addWidget(img)
        pl.addLayout(bar)
        self.view = AssetView()
        self.view.marker_clicked.connect(self.open_sub)
        self.view.marker_moved_signal.connect(self.marker_moved)
        pl.addWidget(self.view, 1)
        self.edit_hint = QLabel("Layout mode: drag markers to position them, then click “Arrange markers” again.")
        self.edit_hint.setObjectName("Accent")
        self.edit_hint.hide()
        pl.addWidget(self.edit_hint)

        # cards
        right = QFrame()
        right.setObjectName("Panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 8, 10, 10)
        hb = QHBoxLayout()
        t = ElidedLabel("Subcomponents at a glance")
        t.setObjectName("SectionTitle")
        hb.addWidget(t, 1)
        add = QPushButton(theme.icon("plus"), "Add")
        add.clicked.connect(self.add_sub_requested)
        hb.addWidget(add)
        rl.addLayout(hb)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.card_host = QWidget()
        self.card_grid = QGridLayout(self.card_host)
        self.card_grid.setContentsMargins(0, 0, 4, 0)
        self.card_grid.setSpacing(10)
        scroll.setWidget(self.card_host)
        rl.addWidget(scroll, 1)
        pa = panel_from_frame("asset", "Asset", panel, self.host)
        pc = panel_from_frame("cards", "Subcomponents at a glance", right, self.host)
        self.host.add(pa, Qt.LeftDockWidgetArea)
        self.host.beside(pa, pc)
        self.host.resizeDocks([pa, pc], [1000, 480], Qt.Horizontal)
        self.host.finish()
        self._cols = 1
        self.rebuild()

    def rebuild(self):
        p = self.project
        self.asset_title.setText(p.name)
        self.view.set_image(p.asset_image)
        self.view.set_markers([(s.id, s.name, s.marker_pos) for s in p.subcomponents])
        for c in self.cards.values():
            c.setParent(None)
            c.deleteLater()
        self.cards.clear()
        for s in p.subcomponents:
            card = SummaryCard(s)
            card.open_requested.connect(self.open_sub)
            self.cards[s.id] = card
        self._layout_cards(force=True)

    def _layout_cards(self, force=False):
        cols = 2 if self.card_host.width() > 700 else 1
        if cols == self._cols and not force:
            return
        self._cols = cols
        while self.card_grid.count():
            self.card_grid.takeAt(0)
        for i, card in enumerate(self.cards.values()):
            self.card_grid.addWidget(card, i // cols, i % cols)
        self.card_grid.setRowStretch(len(self.cards) // cols + 1, 1)

    def _layout_kpis(self):
        # tiles re-flow into more rows on narrow windows instead of being squeezed
        cols = max(1, min(5, self.width() // 230)) if self.width() > 0 else 5
        cols = {4: 3}.get(cols, cols)          # 5 tiles: 5 / 3+2 / 2+2+1 – never a lone tile in a row of 4
        if cols == self._kpi_cols:
            return
        self._kpi_cols = cols
        while self.kpi_grid.count():
            self.kpi_grid.takeAt(0)
        for i, k in enumerate(self.kpis):
            self.kpi_grid.addWidget(k, i // cols, i % cols)
        for c in range(5):
            self.kpi_grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._layout_kpis()
        self._layout_cards()

    def _edit_mode(self, on):
        self.view.set_edit_mode(on)
        self.edit_hint.setVisible(on)

    def _choose_image(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose asset image", "",
                                           "Images (*.png *.jpg *.jpeg *.bmp *.svg);;All files (*)")
        if f:
            self.image_changed.emit(f)

    def update_results(self, results: Dict[str, SubResult]):
        n_alarm = n_warn = 0
        sevs = []
        for sid, r in results.items():
            sevs.append(r.severity)
            for x in r.indicators + r.models:
                n_alarm += x.severity == Severity.ALARM
                n_warn += x.severity == Severity.WARNING
            card = self.cards.get(sid)
            if card:
                card.update_result(r, self.trends)
            summary = "<br>".join(f"{i.label}: {fmt_value(i.value, i.unit)}" for i in r.indicators[:5])
            self.view.set_status(sid, r.severity, summary)
        worst = Severity.worst([s for s in sevs if s != Severity.UNKNOWN]) if sevs else Severity.UNKNOWN
        self.k_health.set(worst.label, theme.sev_color(worst))
        self.k_alarms.set(str(n_alarm), theme.sev_color(Severity.ALARM) if n_alarm else None)
        self.k_warn.set(str(n_warn), theme.sev_color(Severity.WARNING) if n_warn else None)
        if results:
            t = next(iter(results.values())).t
            self.k_time.set(time.strftime("%H:%M:%S", time.localtime(t)))

    def restyle(self):
        for k in (self.k_health, self.k_alarms, self.k_warn, self.k_time, self.k_source):
            k.restyle()
        self.view.restyle()
        self.rebuild()

    def set_source(self, text: str, color: str = None):
        self.k_source.set(text, color)
