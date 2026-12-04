"""“Generate test report” dialog: collects test metadata, renders trend plots and pictures,
and writes a PDF and/or a self-contained HTML report."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Dict, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QBuffer, QByteArray, QDateTime, QIODevice, QMarginsF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPageLayout, QPageSize, QTextDocument
from PySide6.QtWidgets import (QCheckBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from hums.core.report import ReportData, build_html, summarize
from hums.core.status import Severity
from hums.ui import theme


def _png(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


class _LightTheme:
    """Temporarily switch the theme module to the light (print) palette while rendering."""

    def __enter__(self):
        self.prev = theme.MODE
        theme.set_mode("light")

    def __exit__(self, *a):
        theme.set_mode(self.prev)


def render_trend(t, v, label, unit, warn, alarm, direction, t0, t1, width=560, height=230) -> Optional[bytes]:
    m = np.isfinite(t) & np.isfinite(v)
    if not m.any():
        return None
    pw = pg.PlotWidget(axisItems={"bottom": theme.TimeAxis()})
    pw.setBackground("#ffffff")
    it = pw.getPlotItem()
    it.showGrid(x=True, y=True, alpha=0.18)
    for ax in ("left", "bottom"):
        a = it.getAxis(ax)
        a.setPen(pg.mkPen("#c3ccd8"))
        a.setTextPen(pg.mkPen("#5b6779"))
        a.enableAutoSIPrefix(False)
    it.setTitle(f"<span style='color:#18212c; font-size:12pt'><b>{label}</b> [{unit}]</span>" if unit else
                f"<span style='color:#18212c; font-size:12pt'><b>{label}</b></span>")
    theme.no_si_prefix(it)
    pw.plot(t[m], v[m], pen=pg.mkPen("#1f7a55", width=2))
    lc = {Severity.WARNING: "#d98a0b", Severity.ALARM: "#e03131"}
    if direction != "none" and (warn is not None or alarm is not None):
        leg = it.addLegend(offset=(-6, 4), labelTextColor="#5b6779", brush=pg.mkBrush(255, 255, 255, 220))
        for th, sev in ((warn, Severity.WARNING), (alarm, Severity.ALARM)):
            if th is not None:
                pen = pg.mkPen(lc[sev], width=1.5, style=Qt.DashLine)
                pw.addItem(pg.InfiniteLine(pos=th, angle=0, pen=pen))
                leg.addItem(pw.plot([], [], pen=pen), f"{sev.label} {th:g}")
    it.setXRange(t0, t1, padding=0.01)
    return _grab(pw, width, height, scale=3)


def _grab(widget, width, height, scale=2) -> bytes:
    """Lay out a widget off-screen at its real size and render it at ``scale``× resolution."""
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QEvent
    widget.setAttribute(Qt.WA_DontShowOnScreen, True)
    widget.resize(width, height)
    widget.show()                                   # delivers pending resize events synchronously
    QApplication.sendPostedEvents(None, QEvent.LayoutRequest)   # lay out plot items – no repaint of the live UI
    img = QImage(width * scale, height * scale, QImage.Format_ARGB32)
    img.setDevicePixelRatio(scale)
    img.fill(QColor("#ffffff"))
    from PySide6.QtWidgets import QWidget
    QWidget.render(widget, img)        # QGraphicsView overrides render() with a scene variant
    widget.hide()
    widget.setParent(None)
    widget.deleteLater()
    return _png(img)


def render_logo(height: int = 192) -> Optional[bytes]:
    """Institute logo on a transparent background (rendered straight from the SVG/PNG, not
    grabbed from the themed UI, so it never carries the window background colour)."""
    from PySide6.QtGui import QPainter
    from PySide6.QtSvg import QSvgRenderer
    from hums.ui.widgets.common import ASSETS
    for name in ("iitm_logo.svg", "iitm_logo.png", "iitm_logo.jpg"):
        f = ASSETS / name
        if not f.exists():
            continue
        if f.suffix == ".svg":
            r = QSvgRenderer(str(f))
            if not r.isValid():
                continue
            ds = r.defaultSize()
            w = max(1, int(height * ds.width() / max(ds.height(), 1)))
            img = QImage(w, height, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing)
            r.render(p)
            p.end()
            return _png(img)
        img = QImage(str(f))
        if not img.isNull():
            return _png(img.scaledToHeight(height, Qt.SmoothTransformation))
    return None


def render_picture(image_path: str, markers, statuses: Dict[str, Severity], compact=False,
                   size=QSize(1200, 600)) -> Optional[bytes]:
    from hums.ui.widgets.asset_view import AssetView
    v = AssetView(compact=compact)
    v.resize(size)
    v.set_image(image_path)
    v.set_markers(markers)
    for mid, sev in statuses.items():
        v.set_status(mid, sev)
        m = v.markers.get(mid)
        if m:
            m._anim.stop()
            m._pulse = 0.0
    v.restyle()
    v.setAttribute(Qt.WA_DontShowOnScreen, True)
    v.show()
    v._fit()
    return _grab(v, size.width(), size.height())


class ReportDialog(QDialog):
    def __init__(self, win, t0: float, t1: float, default_dir: Path, analyse_cb: Optional[Callable] = None,
                 offline_unanalysed: bool = False, parent=None):
        super().__init__(parent or win)
        self.win = win
        self.setWindowTitle("Generate test report")
        self.resize(760, 760)
        p = win.project
        lay = QVBoxLayout(self)
        intro = QLabel("Summarises the test: overall and per-subcomponent condition, indicator statistics "
                       "(min / mean / max / end, time above limits), model outputs, usage, events, trend plots, "
                       "pictures and the measurement configuration.")
        intro.setWordWrap(True)
        intro.setProperty("muted", True)
        lay.addWidget(intro)

        g = QGroupBox("Test information")
        f = QFormLayout(g)
        self.title = QLineEdit(f"{p.name} – test report")
        f.addRow("Report title", self.title)
        self.test_id = QLineEdit()
        self.test_id.setPlaceholderText("e.g. T-2026-014, run 3")
        f.addRow("Test ID", self.test_id)
        self.operator = QLineEdit()
        f.addRow("Operator / engineer", self.operator)
        self.location = QLineEdit()
        f.addRow("Facility / location", self.location)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Test conditions, load profile, deviations…")
        self.notes.setMaximumHeight(70)
        f.addRow("Test notes", self.notes)
        self.concl = QPlainTextEdit()
        self.concl.setPlaceholderText("Findings and recommended actions (optional)")
        self.concl.setMaximumHeight(70)
        f.addRow("Conclusions", self.concl)
        lay.addWidget(g)

        g2 = QGroupBox("Time window")
        f2 = QFormLayout(g2)
        self.t_from = QDateTimeEdit(QDateTime.fromSecsSinceEpoch(int(t0)))
        self.t_to = QDateTimeEdit(QDateTime.fromSecsSinceEpoch(int(np.ceil(t1))))
        for w in (self.t_from, self.t_to):
            w.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            w.setCalendarPopup(True)
        f2.addRow("From", self.t_from)
        f2.addRow("To", self.t_to)
        self._full = (t0, t1)
        h = QHBoxLayout()
        b = QPushButton("Whole session")
        b.clicked.connect(self._whole)
        h.addWidget(b)
        self.lastn = QSpinBox()
        self.lastn.setRange(1, 100000)
        self.lastn.setValue(10)
        self.lastn.setSuffix(" min")
        b2 = QPushButton("Last")
        b2.clicked.connect(self._last)
        h.addWidget(b2)
        h.addWidget(self.lastn)
        h.addStretch(1)
        f2.addRow("", h)
        self.analyse = QCheckBox("Analyse the whole log first (recommended in offline mode)")
        self.analyse.setVisible(analyse_cb is not None)
        self.analyse.setChecked(offline_unanalysed)
        self._analyse_cb = analyse_cb
        f2.addRow("", self.analyse)
        lay.addWidget(g2)

        g3 = QGroupBox("Content & output")
        f3 = QFormLayout(g3)
        self.inc = {}
        row = QHBoxLayout()
        for k, txt in (("trends", "Trend plots"), ("pictures", "Pictures"), ("events", "Events"),
                       ("config", "Configuration appendix"), ("all_indicators", "All indicators")):
            cb = QCheckBox(txt)
            cb.setChecked(True)
            self.inc[k] = cb
            row.addWidget(cb)
        row.addStretch(1)
        f3.addRow("Include", row)
        self.max_trends = QSpinBox()
        self.max_trends.setRange(0, 50)
        self.max_trends.setValue(6)
        f3.addRow("Trend plots per subcomponent (max)", self.max_trends)
        h2 = QHBoxLayout()
        stamp = time.strftime("%Y%m%d_%H%M")
        safe = "".join(ch if ch.isalnum() else "_" for ch in p.name).strip("_") or "asset"
        self.path = QLineEdit(str(default_dir / f"{safe}_report_{stamp}"))
        h2.addWidget(self.path, 1)
        b3 = QPushButton("…")
        b3.setFixedWidth(32)
        b3.clicked.connect(self._browse)
        h2.addWidget(b3)
        f3.addRow("File (without extension)", h2)
        fmt = QHBoxLayout()
        self.pdf = QCheckBox("PDF")
        self.pdf.setChecked(True)
        self.html = QCheckBox("HTML (self-contained)")
        self.html.setChecked(True)
        self.open_after = QCheckBox("Open when done")
        self.open_after.setChecked(True)
        for w in (self.pdf, self.html, self.open_after):
            fmt.addWidget(w)
        fmt.addStretch(1)
        f3.addRow("Formats", fmt)
        lay.addWidget(g3)
        lay.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Generate report")
        bb.accepted.connect(self._generate)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.outputs = []

    def _whole(self):
        self.t_from.setDateTime(QDateTime.fromSecsSinceEpoch(int(self._full[0])))
        self.t_to.setDateTime(QDateTime.fromSecsSinceEpoch(int(np.ceil(self._full[1]))))

    def _last(self):
        t1 = self._full[1]
        self.t_to.setDateTime(QDateTime.fromSecsSinceEpoch(int(np.ceil(t1))))
        self.t_from.setDateTime(QDateTime.fromSecsSinceEpoch(int(max(t1 - 60 * self.lastn.value(), self._full[0]))))

    def _browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Report file", self.path.text(), "PDF (*.pdf);;HTML (*.html)")
        if f:
            self.path.setText(str(Path(f).with_suffix("")))

    # ------------------------------------------------------------------ generation
    def _generate(self):
        if not (self.pdf.isChecked() or self.html.isChecked()):
            return
        if self.analyse.isVisible() and self.analyse.isChecked() and self._analyse_cb:
            self._analyse_cb()
            tr = self.win.trends.time_range()
            if tr:
                self._full = tr
                self._whole()
        t0 = self.t_from.dateTime().toSecsSinceEpoch()
        t1 = self.t_to.dateTime().toSecsSinceEpoch() + 0.999
        if t1 <= t0:
            QMessageBox.warning(self, "Time window", "'To' must be after 'From'.")
            return
        try:
            self.outputs = generate_report(self.win, t0, t1, self.collect_meta(), Path(self.path.text()),
                                           pdf=self.pdf.isChecked(), html_out=self.html.isChecked(),
                                           include={k: cb.isChecked() for k, cb in self.inc.items()},
                                           max_trends=self.max_trends.value(), title=self.title.text().strip())
        except Exception as exc:
            QMessageBox.critical(self, "Report", f"Could not generate the report:\n{type(exc).__name__}: {exc}")
            return
        if self.open_after.isChecked():
            for o in self.outputs[:1]:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(o)))
        self.accept()

    def collect_meta(self) -> Dict[str, str]:
        p = self.win.project
        src = self.win.report_source_text()
        return {"Test ID": self.test_id.text().strip(), "Operator": self.operator.text().strip(),
                "Location": self.location.text().strip(), "Data source": src,
                "_notes": self.notes.toPlainText().strip(), "_conclusions": self.concl.toPlainText().strip()}


def generate_report(win, t0: float, t1: float, meta: Dict[str, str], base: Path, pdf=True, html_out=True,
                    include: Optional[Dict[str, bool]] = None, max_trends: int = 6, title: str = ""):
    """Build the report for main window ``win`` over [t0, t1]; returns the written paths."""
    p = win.project
    include = include or {}
    data: ReportData = summarize(p, win.trends, win.events_panel.events, t0, t1, meta=meta,
                                 last_results=win._last_results, title=title)
    images: Dict[str, bytes] = {}
    with _LightTheme():
        if include.get("pictures", True):
            asset = p.asset_image
            if asset and not Path(asset).is_absolute():
                asset = str(win._plugin_base() / asset)
            stat = {s.id: s.final if s.final != Severity.UNKNOWN else s.worst for s in data.subs}
            images["asset"] = render_picture(asset, [(s.id, s.name, s.marker_pos) for s in p.subcomponents], stat)
            for s, ss in zip(p.subcomponents, data.subs):
                if s.image:
                    st = {}
                    for c in s.channels:
                        lst = [q.worst for q in ss.series if c in q.channels and q.worst != Severity.UNKNOWN]
                        st[c] = Severity.worst(lst) if lst else Severity.NORMAL
                    images[f"sub:{s.id}"] = render_picture(
                        s.image, [(c, c, s.sensor_pos.get(c, [0.5, 0.9])) for c in s.channels], st, compact=True,
                        size=QSize(1000, 560))
        if include.get("trends", True) and max_trends > 0:
            for s, ss in zip(p.subcomponents, data.subs):
                cand = [q for q in ss.series if q.n and not q.usage]
                cand.sort(key=lambda q: (-int(q.worst >= Severity.WARNING), -(q.frac_alarm + q.frac_warn),
                                         -int(q.show_on_overview), q.kind != "indicator"))
                for q in cand[:max_trends]:
                    t, v = win.trends.get(s.id, q.key)
                    sel = (t >= t0) & (t <= t1)
                    png = render_trend(t[sel], v[sel], q.label, q.unit, q.warn, q.alarm, q.direction, t0, t1)
                    if png:
                        images[f"trend:{s.id}:{q.key}"] = png
        images["logo"] = render_logo(192)
    images = {k: v for k, v in images.items() if v}
    logo = images.pop("logo", None)
    out = []
    base.parent.mkdir(parents=True, exist_ok=True)
    if pdf:
        doc = QTextDocument()
        for k, v in images.items():
            doc.addResource(QTextDocument.ImageResource, QUrl(f"img:{k}"), QImage.fromData(v, "PNG"))
        if logo:
            doc.addResource(QTextDocument.ImageResource, QUrl("img:logo"), QImage.fromData(logo, "PNG"))
        doc.setHtml(build_html(data, images, embed=False, include=include, logo_src="img:logo" if logo else None))
        from PySide6.QtPrintSupport import QPrinter
        printer = QPrinter(QPrinter.HighResolution)
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(14, 14, 14, 14),
                                          QPageLayout.Millimeter))
        path = base.with_suffix(".pdf")
        printer.setOutputFileName(str(path))
        printer.setDocName(data.title)
        doc.print_(printer)
        out.append(path)
    if html_out:
        import base64
        logo_src = f"data:image/png;base64,{base64.b64encode(logo).decode()}" if logo else None
        path = base.with_suffix(".html")
        path.write_text(build_html(data, images, embed=True, include=include, logo_src=logo_src), encoding="utf-8")
        out.append(path)
    return out
