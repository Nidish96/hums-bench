"""Interactive asset picture with one status marker per subcomponent.

* Click a marker → opens that subcomponent's tab.
* *Edit layout* mode → drag markers onto the right spot; positions are stored
  (normalised 0..1) in the project so they survive image changes/resizes.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import (Property, QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF,
                            Qt, Signal)
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsObject, QGraphicsPixmapItem, QGraphicsScene,
                               QGraphicsView)

from hums.core.status import Severity
from hums.ui import theme
from hums.ui.widgets.common import ASSETS


class Marker(QGraphicsObject):
    R = 15

    def __init__(self, sub_id: str, name: str, view: "AssetView"):
        super().__init__()
        self.sub_id = sub_id
        self.name = name
        self.view = view
        self.sev = Severity.UNKNOWN
        self.summary = ""
        self._pulse = 0.0
        self.setZValue(10)
        self.setCursor(Qt.PointingHandCursor)
        self.setAcceptHoverEvents(True)
        self._hover = False
        self._anim = QPropertyAnimation(self, b"pulse")
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(1400)
        self._anim.setLoopCount(-1)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)

    def get_pulse(self):
        return self._pulse

    def set_pulse(self, v):
        self._pulse = v
        self.update()

    pulse = Property(float, get_pulse, set_pulse)

    def set_status(self, sev: Severity, summary: str = ""):
        self.sev = sev
        self.summary = summary
        self.setToolTip(f"<b>{self.name}</b> — {sev.label}<br>{summary}<br><i>Click to open</i>")
        if sev in (Severity.ALARM, Severity.WARNING):
            if self._anim.state() != QPropertyAnimation.Running:
                self._anim.start()
        else:
            self._anim.stop()
            self._pulse = 0.0
        self.update()

    def boundingRect(self):
        return QRectF(-130, -60, 260, 100)

    def paint(self, p: QPainter, opt, w=None):
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(theme.sev_color(self.sev))
        r = 9 if self.view.compact else self.R
        if self._pulse > 0:
            pc = QColor(c)
            pc.setAlphaF(0.6 * (1 - self._pulse))
            p.setPen(QPen(pc, 3))
            p.setBrush(Qt.NoBrush)
            rr = r + 22 * self._pulse
            p.drawEllipse(QPointF(0, 0), rr, rr)
        glow = QColor(c)
        glow.setAlpha(70)
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(0, 0), r + 6, r + 6)
        p.setBrush(QColor(theme.SURFACE))
        p.setPen(QPen(c, 3))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(0, 0), r * 0.5, r * 0.5)
        # label
        f = QFont()
        f.setPointSizeF(8.5 if self.view.compact else 9.5)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        txt = self.name
        tw = fm.horizontalAdvance(txt) + 18
        hh = 20 if self.view.compact else 24
        rect = QRectF(-tw / 2, -r - hh - 8, tw, hh)
        p.setBrush(QColor(*theme.MARKER_BG))
        p.setPen(QPen(c if self._hover else QColor(theme.BORDER), 1.2))
        p.drawRoundedRect(rect, 6, 6)
        p.setPen(QColor(theme.TEXT))
        p.drawText(rect, Qt.AlignCenter, txt)

    def hoverEnterEvent(self, e):
        self._hover = True
        self.update()

    def hoverLeaveEvent(self, e):
        self._hover = False
        self.update()

    def mousePressEvent(self, e):
        self._press = e.scenePos()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if self.view.edit_mode:
            self.view.marker_moved(self)
        elif (e.scenePos() - getattr(self, "_press", e.scenePos())).manhattanLength() < 4:
            self.view.marker_clicked.emit(self.sub_id)


class AssetView(QGraphicsView):
    marker_clicked = Signal(str)
    marker_moved_signal = Signal(str, float, float)

    def __init__(self, parent=None, compact: bool = False, fallback_stub: bool = True):
        super().__init__(parent)
        self.compact = compact            # small markers (sensor positions on a component picture)
        self.fallback_stub = fallback_stub
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.restyle()
        self._img = None
        self._rect = QRectF(0, 0, 1600, 800)
        self.markers: dict[str, Marker] = {}
        self.edit_mode = False

    def restyle(self):
        self.setStyleSheet(f"background: {theme.SURFACE}; border-radius: 10px;")
        self.setBackgroundBrush(QBrush(QColor(theme.SURFACE)))
        if getattr(self, "_is_stub", False):     # redraw the themed placeholder in the new palette
            self.set_image(getattr(self, "_path", ""))
        self.scene().update() if self.scene() else None

    # ------------------------------------------------------------------ image
    def set_image(self, path: str = ""):
        self._path = path
        if self._img is not None:
            self.scene().removeItem(self._img)
            self._img = None
        name = path[len("builtin:"):] if path and path.startswith("builtin:") else ""
        # built-in placeholders are drawn in the current palette (and redraw on theme switch)
        themed = {"asset_stub.svg": "turbine", "gearbox_stub.svg": "gearbox"}.get(name)
        resolved = str(ASSETS / name) if name else path
        p = Path(resolved) if resolved else None
        missing = p is None or not p.exists()
        if themed or (missing and self.fallback_stub):
            self._is_stub = True
            item = QGraphicsSvgItem(_themed_stub_file(themed or "turbine"))
        elif missing:
            self._is_stub = True
            item = QGraphicsSvgItem(str(ASSETS / "asset_stub.svg"))
        else:
            self._is_stub = False
            if p.suffix.lower() == ".svg":
                item = QGraphicsSvgItem(str(p))
            else:
                item = QGraphicsPixmapItem(QPixmap(str(p)))
                item.setTransformationMode(Qt.SmoothTransformation)
        item.setZValue(0)
        self.scene().addItem(item)
        self._img = item
        self._rect = item.boundingRect()
        self.scene().setSceneRect(self._rect)
        for m in self.markers.values():
            self._place(m, getattr(m, "_norm", (0.5, 0.5)))
        self._fit()

    # ------------------------------------------------------------------ markers
    def set_markers(self, subs):
        """subs: iterable of (id, name, (x, y) normalised)."""
        for m in self.markers.values():
            self.scene().removeItem(m)
        self.markers.clear()
        for sid, name, pos in subs:
            m = Marker(sid, name, self)
            m.setFlag(QGraphicsItem.ItemIsMovable, self.edit_mode)
            self.scene().addItem(m)
            self._place(m, pos)
            self.markers[sid] = m

    def _place(self, m: Marker, pos):
        m._norm = tuple(pos)
        m.setPos(self._rect.left() + pos[0] * self._rect.width(),
                 self._rect.top() + pos[1] * self._rect.height())

    def set_edit_mode(self, on: bool):
        self.edit_mode = on
        for m in self.markers.values():
            m.setFlag(QGraphicsItem.ItemIsMovable, on)
            m.setCursor(Qt.SizeAllCursor if on else Qt.PointingHandCursor)

    def marker_moved(self, m: Marker):
        x = (m.pos().x() - self._rect.left()) / self._rect.width()
        y = (m.pos().y() - self._rect.top()) / self._rect.height()
        x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
        m._norm = (x, y)
        self.marker_moved_signal.emit(m.sub_id, x, y)

    def set_status(self, sid: str, sev: Severity, summary: str = ""):
        if sid in self.markers:
            self.markers[sid].set_status(sev, summary)

    # ------------------------------------------------------------------ sizing
    def _fit(self):
        self.fitInView(self._rect, Qt.KeepAspectRatio)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        self._fit()


# ---------------------------------------------------------------------------- themed placeholder
def _themed_stub_file(kind: str = "turbine") -> str:
    """Write (once per palette) a clean, theme-adaptive line schematic and return its path. Pure
    line-art on a transparent ground, so it sits on the panel surface and reads in both the cream
    and pine themes; the user replaces it via Overview / the subcomponent > Asset image."""
    import tempfile
    from hums.ui import theme as T
    d = Path(tempfile.gettempdir()) / "hums_theme_icons"
    d.mkdir(exist_ok=True)
    f = d / f"schematic_{kind}_{T.MODE}.svg"
    if not f.exists():
        f.write_text(_gearbox_svg() if kind == "gearbox" else _schematic_svg(), encoding="utf-8")
    return f.as_posix()


def _gearbox_svg() -> str:
    """Clean line drawing of a single-stage reduction gearbox (pinion -> wheel) in the palette."""
    stroke, soft, fill, accent = theme.BORDER_HI, theme.MUTED, theme.SURFACE_2, theme.ACCENT
    import math
    W, H = 1200, 700
    e = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
         f'font-family="Inter, sans-serif">']
    # housing
    e.append(f'<rect x="150" y="150" width="900" height="420" rx="22" fill="{fill}" fill-opacity="0.45" '
             f'stroke="{stroke}" stroke-width="3"/>')
    e.append(f'<rect x="190" y="190" width="820" height="340" rx="14" fill="none" stroke="{stroke}" '
             f'stroke-width="1.5" stroke-dasharray="3 7" opacity="0.6"/>')

    def gear(cx, cy, r, teeth, col, lw):
        out = [f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{col}" stroke-width="{lw}"/>',
               f'<circle cx="{cx}" cy="{cy}" r="{r*0.26:.0f}" fill="none" stroke="{col}" stroke-width="{lw}"/>']
        for i in range(teeth):
            a = 2 * math.pi * i / teeth
            x1, y1 = cx + r * math.cos(a), cy + r * math.sin(a)
            x2, y2 = cx + (r + 16) * math.cos(a), cy + (r + 16) * math.sin(a)
            out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{col}" stroke-width="{lw}"/>')
        return "".join(out)

    # pinion (small, input) meshing with wheel (large, output)
    e.append(gear(470, 300, 70, 14, accent, 3))
    e.append(gear(690, 400, 150, 30, soft, 3))
    # shafts
    e.append(f'<rect x="150" y="291" width="250" height="18" rx="9" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    e.append(f'<rect x="760" y="391" width="290" height="18" rx="9" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    # bearings at the housing walls
    for bx, by in ((205, 300), (1000, 400)):
        e.append(f'<rect x="{bx-16}" y="{by-26}" width="32" height="52" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="2.5"/>')
    # labels
    e.append(f'<text x="175" y="275" fill="{soft}" font-size="22" font-weight="600" letter-spacing="1">INPUT</text>')
    e.append(f'<text x="1035" y="378" fill="{soft}" font-size="22" font-weight="600" letter-spacing="1" text-anchor="end">OUTPUT</text>')
    e.append(f'<text x="470" y="300" fill="{accent}" font-size="18" text-anchor="middle" dy="6">pinion</text>')
    e.append(f'<text x="690" y="400" fill="{soft}" font-size="18" text-anchor="middle" dy="6">wheel</text>')
    e.append("</svg>")
    return "".join(e)


def _schematic_svg() -> str:
    stroke, soft, fill = theme.BORDER_HI, theme.MUTED, theme.SURFACE_2
    accent, ink, faint = theme.ACCENT, theme.MUTED, theme.BORDER
    W, H, cy = 1600, 720, 360
    e = []
    e.append(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
             f'font-family="Inter, sans-serif">')
    # outer casing silhouette (inlet lip -> compressor swell -> waist -> turbine -> exhaust flare)
    top = ("M120 300 C 180 250 300 236 430 232 L 740 210 "
           "C 820 206 900 214 960 238 L 1180 250 "
           "C 1300 256 1400 286 1480 250")
    bot = ("M120 420 C 180 470 300 484 430 488 L 740 510 "
           "C 820 514 900 506 960 482 L 1180 470 "
           "C 1300 464 1400 434 1480 470")
    e.append(f'<path d="{top}" fill="none" stroke="{stroke}" stroke-width="3"/>')
    e.append(f'<path d="{bot}" fill="none" stroke="{stroke}" stroke-width="3"/>')
    e.append(f'<path d="{top} L 1480 470 {bot[1:].replace("M120 420","L 120 420")} Z" '
             f'fill="{fill}" fill-opacity="0.35" stroke="none"/>')
    # shaft + two bearings
    e.append(f'<rect x="150" y="{cy-6}" width="1300" height="12" rx="6" fill="{faint}"/>')
    for bx, lab in ((470, "BRG #1"), (1120, "BRG #2")):
        e.append(f'<rect x="{bx-14}" y="{cy-26}" width="28" height="52" rx="5" fill="{fill}" '
                 f'stroke="{stroke}" stroke-width="2.5"/>')
        e.append(f'<text x="{bx}" y="{cy+74}" fill="{soft}" font-size="20" text-anchor="middle" '
                 f'letter-spacing="1">{lab}</text>')
    # inlet guide vanes
    for i in range(5):
        x = 170 + i * 46
        e.append(f'<line x1="{x}" y1="{cy-78+i*4}" x2="{x}" y2="{cy+78-i*4}" stroke="{soft}" '
                 f'stroke-width="2" opacity="0.5"/>')
    # compressor: converging blade stack
    for i in range(14):
        x = 440 + i * 20
        hgt = 150 - i * 6
        e.append(f'<line x1="{x}" y1="{cy-hgt//2}" x2="{x}" y2="{cy+hgt//2}" stroke="{soft}" stroke-width="3"/>')
    # combustor: two annular cans (subtle accent)
    for dy in (-120, 120):
        e.append(f'<rect x="770" y="{cy+dy-34}" width="170" height="68" rx="34" fill="{accent}" '
                 f'fill-opacity="0.16" stroke="{accent}" stroke-width="2.5"/>')
        e.append(f'<circle cx="930" cy="{cy+dy}" r="7" fill="{accent}" opacity="0.8"/>')
    e.append(f'<path d="M740 320 L 770 332 M740 400 L 770 388" stroke="{accent}" stroke-width="2.5" opacity="0.7"/>')
    e.append(f'<path d="M940 332 L 970 322 M940 388 L 970 398" stroke="{accent}" stroke-width="2.5" opacity="0.7"/>')
    # turbine: diverging blade stack
    for i in range(10):
        x = 985 + i * 20
        hgt = 96 + i * 9
        e.append(f'<line x1="{x}" y1="{cy-hgt//2}" x2="{x}" y2="{cy+hgt//2}" stroke="{soft}" stroke-width="3"/>')
    # exhaust cone
    e.append(f'<path d="M1210 268 L 1480 250 M1210 452 L 1480 470" fill="none" stroke="{stroke}" '
             f'stroke-width="2.5" opacity="0.8"/>')
    # accessory gearbox (bottom right) + drive line
    e.append(f'<path d="M1300 486 C 1340 560 1360 580 1392 598" fill="none" stroke="{accent}" '
             f'stroke-width="2.5" stroke-dasharray="7 7" opacity="0.75"/>')
    e.append(f'<rect x="1344" y="588" width="96" height="60" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2.5"/>')
    for gx in (1372, 1412):
        e.append(f'<circle cx="{gx}" cy="618" r="13" fill="none" stroke="{soft}" stroke-width="2.5"/>')
    # lube unit (bottom left)
    e.append(f'<rect x="196" y="556" width="110" height="52" rx="9" fill="{fill}" stroke="{stroke}" stroke-width="2.5"/>')
    e.append(f'<path d="M251 556 L 251 500 L 430 486" fill="none" stroke="{soft}" stroke-width="2" '
             f'stroke-dasharray="6 6" opacity="0.6"/>')
    # section labels
    for x, lab in ((250, "INLET"), (576, "COMPRESSOR"), (856, "COMBUSTOR"),
                   (1072, "TURBINE"), (1350, "EXHAUST")):
        e.append(f'<text x="{x}" y="150" fill="{soft}" font-size="21" font-weight="600" '
                 f'text-anchor="middle" letter-spacing="1.5">{lab}</text>')
    e.append(f'<text x="800" y="690" fill="{soft}" font-size="17" text-anchor="middle" opacity="0.7">'
             f'Reference schematic — load your own asset image via Overview ▸ Asset image…</text>')
    e.append("</svg>")
    return "\n".join(e)
