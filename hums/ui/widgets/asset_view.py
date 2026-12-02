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
        self.scene().update() if self.scene() else None

    # ------------------------------------------------------------------ image
    def set_image(self, path: str = ""):
        if self._img is not None:
            self.scene().removeItem(self._img)
            self._img = None
        if path and path.startswith("builtin:"):
            path = str(ASSETS / path[len("builtin:"):])
        p = Path(path) if path else None
        if p is None or not p.exists():
            p = ASSETS / "asset_stub.svg"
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
