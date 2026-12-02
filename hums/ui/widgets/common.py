"""Reusable small widgets."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from hums.core.status import Severity
from hums.ui import theme

ASSETS = Path(__file__).resolve().parents[2] / "assets"


def fmt_value(v, unit: str = "", digits: int = 3) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "—"
    a = abs(v)
    if a >= 1e4:
        s = f"{v:,.0f}"
    elif a >= 100:
        s = f"{v:.1f}"
    elif a >= 1:
        s = f"{v:.{max(digits - 1, 0)}f}"
    elif a == 0:
        s = "0"
    else:
        s = f"{v:.{digits}g}"
    return f"{s} {unit}".strip()


class StatusPill(QLabel):
    def __init__(self, sev: Severity = Severity.UNKNOWN, text: str = "", parent=None, compact=False):
        super().__init__(parent)
        self._compact = compact
        self.setAlignment(Qt.AlignCenter)
        self.set(sev, text)

    def set(self, sev: Severity, text: str = ""):
        c = theme.sev_color(sev)
        q = QColor(c)
        bg = f"rgba({q.red()},{q.green()},{q.blue()},40)"
        pad = "2px 8px" if self._compact else "4px 12px"
        self.setText(("● " if not self._compact else "") + (text or sev.label).upper())
        self.setStyleSheet(f"QLabel {{ color: {c}; background: {bg}; border: 1px solid {c}; "
                           f"border-radius: 10px; padding: {pad}; font-weight: 700; "
                           f"font-size: {'8' if self._compact else '9'}pt; letter-spacing: 0.5px; }}")


class Card(QFrame):
    clicked = Signal()

    def __init__(self, parent=None, clickable=False):
        super().__init__(parent)
        self.setObjectName("Card")
        self._clickable = clickable
        if clickable:
            self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if self._clickable and e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class AccentCard(Card):
    """Card with a coloured strip on the left (status)."""

    def __init__(self, parent=None, clickable=False):
        super().__init__(parent, clickable)
        self._accent = QColor(theme.sev_color(Severity.UNKNOWN))

    def set_accent(self, color: str):
        self._accent = QColor(color)
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path.addRoundedRect(r, 10, 10)
        p.setClipPath(path)
        p.fillRect(QRectF(0, 0, 4, self.height()), self._accent)


class Sparkline(QWidget):
    """Tiny line chart with optional warn/alarm bands."""

    def __init__(self, parent=None, height=34):
        super().__init__(parent)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._v = np.empty(0)
        self._color = QColor(theme.ACCENT)
        self._warn = self._alarm = None

    def set_data(self, v, color: str = None, warn=None, alarm=None):
        self._v = np.asarray(v, float)
        if color:
            self._color = QColor(color)
        self._warn, self._alarm = warn, alarm
        self.update()

    def paintEvent(self, e):
        v = self._v[np.isfinite(self._v)] if len(self._v) else self._v
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        if len(v) < 2:
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DashLine))
            p.drawLine(0, h / 2, w, h / 2)
            return
        lo, hi = float(v.min()), float(v.max())
        for th in (self._warn, self._alarm):
            if th is not None and math.isfinite(th) and lo - (hi - lo) <= th <= hi + (hi - lo):
                lo, hi = min(lo, th), max(hi, th)
        if hi - lo < 1e-12:
            lo, hi = lo - 1, hi + 1
        pad = 3

        def y(val):
            return h - pad - (val - lo) / (hi - lo) * (h - 2 * pad)

        for th, col in ((self._warn, Severity.WARNING), (self._alarm, Severity.ALARM)):
            if th is not None and lo <= th <= hi:
                c = QColor(theme.sev_color(col))
                c.setAlpha(110)
                p.setPen(QPen(c, 1, Qt.DashLine))
                p.drawLine(QPointF(0, y(th)), QPointF(w, y(th)))
        n = len(v)
        path = QPainterPath(QPointF(0, y(v[0])))
        for i in range(1, n):
            path.lineTo(QPointF(i / (n - 1) * w, y(v[i])))
        fill = QPainterPath(path)
        fill.lineTo(w, h)
        fill.lineTo(0, h)
        fill.closeSubpath()
        c = QColor(self._color)
        c.setAlpha(40)
        p.fillPath(fill, c)
        p.setPen(QPen(self._color, 1.6))
        p.drawPath(path)


class LogoWidget(QWidget):
    """Displays the institute logo from ``hums/assets/iitm_logo.(svg|png)``.

    If the file is missing, a neutral text badge is drawn instead – drop the official
    logo file in ``hums/assets/`` and it is picked up automatically.
    """

    def __init__(self, parent=None, height=44):
        super().__init__(parent)
        self.setFixedHeight(height)
        self._svg = None
        self._pm = None
        for name in ("iitm_logo.svg", "iitm_logo.png", "iitm_logo.jpg"):
            f = ASSETS / name
            if f.exists():
                if f.suffix == ".svg":
                    r = QSvgRenderer(str(f))
                    if r.isValid():
                        self._svg = r
                else:
                    pm = QPixmap(str(f))
                    if not pm.isNull():
                        self._pm = pm
                break
        if self._svg is not None:
            s = self._svg.defaultSize()
            self.setFixedWidth(int(height * s.width() / max(s.height(), 1)))
        elif self._pm is not None:
            self.setFixedWidth(int(height * self._pm.width() / max(self._pm.height(), 1)))
        else:
            self.setFixedWidth(int(height * 2.6))
            self.setToolTip("Place the IIT Madras logo at hums/assets/iitm_logo.svg (or .png)")

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect())
        if self._svg is not None:
            self._svg.render(p, r)
            return
        if self._pm is not None:
            p.drawPixmap(r.toRect(), self._pm)
            return
        # placeholder badge
        p.setPen(QPen(QColor(theme.IITM).lighter(150), 1.5))
        p.setBrush(QColor(theme.IITM))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 8, 8)
        p.setPen(QColor("#ffffff"))
        f = QFont(self.font())
        f.setBold(True)
        f.setPointSizeF(r.height() * 0.24)
        p.setFont(f)
        p.drawText(r.adjusted(0, 2, 0, -r.height() * 0.38), Qt.AlignHCenter | Qt.AlignBottom, "IIT MADRAS")
        f.setBold(False)
        f.setPointSizeF(r.height() * 0.14)
        p.setFont(f)
        p.setPen(QColor("#f1d9d7"))
        p.drawText(r.adjusted(0, r.height() * 0.6, 0, -2), Qt.AlignHCenter | Qt.AlignTop, "logo placeholder")


class KPITile(QFrame):
    def __init__(self, title: str, icon_name: str = "activity", parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        ic = QLabel()
        ic.setPixmap(theme.icon(icon_name, theme.ACCENT, 22).pixmap(22, 22))
        ic.setFixedSize(QSize(36, 36))
        ic.setAlignment(Qt.AlignCenter)
        ic.setObjectName("KpiIcon")
        lay.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = QLabel(title.upper())
        self.title.setObjectName("KpiTitle")
        from hums.ui.widgets.panel_host import ElidedLabel
        self.value = ElidedLabel("—")
        self.value.setStyleSheet("font-size: 15pt; font-weight: 600;")
        col.addWidget(self.title)
        col.addWidget(self.value)
        lay.addLayout(col, 1)

    def set(self, text: str, color: str = None):
        self.value.setText(text)
        self._color = color
        self.value.setStyleSheet(f"font-size: 15pt; font-weight: 600; color: {color or theme.TEXT};")

    def restyle(self):
        self.value.setStyleSheet(f"font-size: 15pt; font-weight: 600; color: {getattr(self, '_color', None) or theme.TEXT};")


def hline():
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setObjectName("HLine")
    f.setFrameShape(QFrame.NoFrame)
    f.setFixedHeight(1)
    return f
