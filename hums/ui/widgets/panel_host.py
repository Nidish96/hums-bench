"""Rearrangeable panel layouts.

:class:`PanelHost` is a QMainWindow used *inside* a tab: every panel is a QDockWidget that the
user can drag by its header to another edge, stack as tabs, float as its own window, or close
(and bring back from the *Panels* menu). Layouts can be saved/restored as a string and locked.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import QByteArray, QMimeData, QObject, QEvent, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QDrag, QGuiApplication, QPen, QPixmap
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import (QApplication, QDockWidget, QFrame, QHBoxLayout, QLabel, QLayout,
                               QMainWindow, QMenu, QPushButton, QSizePolicy, QToolButton, QWidget)

from hums.ui import theme

# (no GroupedDragging: it floats panels inside an extra wrapper window that cannot get a native frame)
DOCK_OPTIONS = QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks


MIME = "application/x-hums-panel"
PANEL_MIN = QSize(120, 70)          # explicit minimums stop panels from inflating the window


class RButton(QPushButton):
    """Push button that can collapse to icon-only (text kept as tooltip) when space is tight."""

    def __init__(self, icon=None, text: str = "", parent=None):
        super().__init__(parent)
        self._full = ""
        self._compact = False
        if icon is not None:
            self.setIcon(icon)
        self.setText(text)

    def setText(self, text: str):
        self._full = text or ""
        super().setText("" if (self._compact and not self.icon().isNull()) else self._full)
        if self._full and (not self.toolTip() or self.toolTip() == getattr(self, "_auto_tip", None)):
            self._auto_tip = self._full
            super().setToolTip(self._full)

    def text(self) -> str:
        return self._full

    def set_compact(self, compact: bool):
        if compact != self._compact:
            self._compact = compact
            self.setText(self._full)


class ElidedLabel(QLabel):
    """Single-line label that shortens its text with “…” instead of overflowing; the full
    text is available as tooltip."""

    def __init__(self, text: str = "", parent=None, mode=Qt.ElideRight):
        super().__init__(parent)
        self._full = ""
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(20)
        self.setText(text)

    def setText(self, text: str):
        self._full = text or ""
        super().setText(self._full)
        self.setToolTip(self._full if self._full else "")

    def text(self) -> str:
        return self._full

    def minimumSizeHint(self):
        return QSize(20, super().minimumSizeHint().height())

    def paintEvent(self, e):
        p = QPainter(self)
        fm = QFontMetrics(self.font())
        r = self.contentsRect()
        el = fm.elidedText(self._full, self._mode, r.width())
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(r, int(self.alignment() | Qt.AlignVCenter), el)


class ClipBox(QWidget):
    """Holds a row of controls at their natural size; if there is not enough room the overflow is
    clipped at the right edge instead of squashing the controls into each other."""

    def __init__(self, inner: QWidget, parent=None):
        super().__init__(parent)
        self.inner = inner
        self.setObjectName("ClipBox")
        inner.setObjectName("ClipRow")
        inner.setParent(self)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def sizeHint(self):
        return self.inner.sizeHint()

    def minimumSizeHint(self):
        return QSize(24, self.inner.minimumSizeHint().height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = max(self.width(), self.inner.minimumSizeHint().width())
        self.inner.setGeometry(0, 0, w, self.height())


class PanelTitle(QFrame):
    """Header used as the dock title bar: grip · title · (panel controls) · float · close.
    Dragging anywhere on the non-interactive part moves the panel."""

    def __init__(self, dock: QDockWidget, title: str, bar: Optional[QLayout] = None):
        super().__init__()
        self.setObjectName("PanelTitle")
        self.dock = dock
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 6, 4)
        lay.setSpacing(6)
        self.grip = QLabel()
        self.grip.setPixmap(theme.icon("grip", theme.MUTED, 14).pixmap(14, 14))
        self.grip.setToolTip("Drag to move this panel – drop on an edge, onto another panel to stack as tabs, "
                             "or outside to float")
        self.grip.setCursor(Qt.OpenHandCursor)
        lay.addWidget(self.grip)
        if bar is not None:
            row = QWidget()
            row.setAttribute(Qt.WA_TranslucentBackground, True)
            bar.setContentsMargins(0, 0, 0, 0)
            row.setLayout(bar)
            lay.addWidget(ClipBox(row), 1)
        else:
            t = ElidedLabel(title)
            t.setObjectName("SectionTitle")
            lay.addWidget(t, 1)
            dock.windowTitleChanged.connect(t.setText)
        self.float_btn = QToolButton()
        self.float_btn.setObjectName("PanelBtn")
        self.float_btn.setIcon(theme.icon("float", theme.MUTED, 14))
        self.float_btn.setToolTip("Pop this panel out into its own window")
        self.float_btn.clicked.connect(lambda: dock.dock_back() if dock.isFloating() else dock.setFloating(True))
        lay.addWidget(self.float_btn)
        self.close_btn = QToolButton()
        self.close_btn.setObjectName("PanelBtn")
        self.close_btn.setIcon(theme.icon("close", theme.MUTED, 14))
        self.close_btn.setToolTip("Hide this panel (restore it from the Panels menu)")
        self.close_btn.clicked.connect(dock.close)
        lay.addWidget(self.close_btn)

    # ------------------------------------------------------------------ drag to rearrange
    # Qt's built-in dock dragging moves a floating window under the cursor, which some window
    # systems (e.g. Wayland) do not allow – so panels could not be dragged at all. Instead the header
    # starts an ordinary drag-and-drop; the host shows drop zones and re-docks on release.
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
            self.grip.setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = None
        self.grip.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        p0 = getattr(self, "_press", None)
        if p0 is None or not (e.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(e)
        if (e.position().toPoint() - p0).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None
        if self.dock.isFloating() or getattr(self.dock, "_locked", False):
            return
        self.dock.start_drag()

    def show_float_state(self, floating: bool):
        self.float_btn.setIcon(theme.icon("dock" if floating else "float", theme.ACCENT_2 if floating else theme.MUTED, 14))
        self.float_btn.setToolTip("Put this panel back into the main window (or double-click this header)"
                                  if floating else "Pop this panel out into its own window")
        self.grip.setVisible(not floating and self.float_btn.isVisible())

    def set_locked(self, locked: bool):
        self.grip.setVisible(not locked)
        self.float_btn.setVisible(not locked)
        self.close_btn.setVisible(not locked)

    def mouseDoubleClickEvent(self, e):
        if self.dock.isFloating():
            self.dock.dock_back()                 # always allowed, even when the layout is locked
        elif self.float_btn.isVisible():
            self.dock.setFloating(True)


class Panel(QDockWidget):
    def __init__(self, name: str, title: str, body: QWidget, bar: Optional[QLayout] = None, parent=None):
        super().__init__(title, parent)
        self.setObjectName(name)
        self._locked = False
        self.title_bar = PanelTitle(self, title, bar)
        self.title_bar.setMinimumWidth(PANEL_MIN.width())
        self.setTitleBarWidget(self.title_bar)
        body.setObjectName("PanelBody")
        # the body keeps its natural minimum size inside a scroll area: a small panel scrolls
        # instead of squashing its contents (and the panel never forces the window wider)
        from PySide6.QtWidgets import QScrollArea
        sc = QScrollArea()
        sc.setObjectName("PanelScroll")
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(body)
        sc.setMinimumSize(PANEL_MIN)
        self.body = body
        self.setWidget(sc)
        # no DockWidgetMovable: dragging is done by our own drag-and-drop (see PanelTitle)
        self.setFeatures(QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
        # A floating dock with a custom title bar is a frameless window that Qt has to move itself –
        # which some window systems (e.g. Wayland) do not allow, so it can get stuck. Once the drag
        # that floated it has ended, give it a normal native frame instead.
        self._native_timer = QTimer(self)
        self._native_timer.setInterval(60)
        self._native_timer.timeout.connect(self._apply_native_frame)
        self.topLevelChanged.connect(self._floating_changed)

    def _floating_changed(self, floating: bool):
        self.title_bar.show_float_state(floating)
        if floating:
            self._native_timer.start()
        else:
            self._native_timer.stop()

    def _apply_native_frame(self):
        from PySide6.QtWidgets import QApplication
        if QApplication.mouseButtons() != Qt.NoButton:
            return                                # still dragging – let Qt finish the drop first
        self._native_timer.stop()
        if not self.isFloating():
            return
        geo = self.geometry()
        if self.windowFlags() & Qt.FramelessWindowHint or not (self.windowFlags() & Qt.WindowTitleHint):
            self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint |
                                Qt.WindowMinMaxButtonsHint)
        self.setWindowTitle(self.windowTitle())
        # a sensible window size (a docked strip can be 1800×190 – an awkward shape for a window)
        geo.setSize(QSize(min(max(geo.width(), 640), 1100), min(max(geo.height(), 360), 900)))
        self.setGeometry(geo)
        self.ensure_on_screen()
        self.show()
        self.raise_()

    def ensure_on_screen(self):
        """Move a floating panel back onto a visible screen (e.g. after a monitor was unplugged)."""
        g = self.frameGeometry()
        scr = QGuiApplication.screenAt(g.center())
        if scr is not None and scr.availableGeometry().intersected(g).height() > 60:
            return
        host = self.parentWidget().window() if self.parentWidget() else None
        target = host.frameGeometry() if host is not None else QGuiApplication.primaryScreen().availableGeometry()
        w, h = min(g.width(), target.width() - 40), min(g.height(), target.height() - 40)
        self.setGeometry(target.center().x() - w // 2, target.center().y() - h // 2, w, h)

    def dock_back(self):
        self._native_timer.stop()
        self.setFloating(False)
        self.show()

    def set_locked(self, locked: bool):
        self._locked = locked
        self.title_bar.set_locked(locked)
        self.setFeatures(QDockWidget.NoDockWidgetFeatures if locked else
                         QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)

    def start_drag(self):
        host = self.parentWidget()
        drag = QDrag(self.title_bar)
        md = QMimeData()
        md.setData(MIME, f"{id(host)}|{self.objectName()}".encode())
        drag.setMimeData(md)
        pm = self.grab()
        if not pm.isNull():
            pm = pm.scaled(min(pm.width(), 360), min(pm.height(), 240), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            faded = QPixmap(pm.size())
            faded.fill(Qt.transparent)
            from PySide6.QtGui import QPainter as _P
            p = _P(faded)
            p.setOpacity(0.75)
            p.drawPixmap(0, 0, pm)
            p.end()
            drag.setPixmap(faded)
            drag.setHotSpot(QPoint(24, 14))
        res = drag.exec(Qt.MoveAction)
        if res == Qt.IgnoreAction:
            # released outside the window → pop the panel out as its own window at the cursor
            top = host.window() if host is not None else None
            if top is not None and not top.frameGeometry().contains(QCursor.pos()):
                self.setFloating(True)
                g = self.geometry()
                self.move(QCursor.pos() - QPoint(40, 16))
                self.resize(max(g.width(), 640), max(g.height(), 360))


def panel_from_frame(name: str, title: str, frame: QWidget, parent=None) -> Panel:
    """Turn a QFrame whose first layout item is its header bar into a dockable Panel: the header
    becomes the (draggable) title bar, the rest stays as the body."""
    lay = frame.layout()
    bar = None
    if lay is not None and lay.count():
        item = lay.itemAt(0)
        if item.layout() is not None:
            lay.takeAt(0)
            bar = item.layout()
        elif item.widget() is not None:
            w = lay.takeAt(0).widget()
            bar = QHBoxLayout()
            bar.setContentsMargins(0, 0, 0, 0)
            bar.addWidget(w, 1)
        top = lay.contentsMargins()
        lay.setContentsMargins(top.left(), 4, top.right(), top.bottom())
    return Panel(name, title, frame, bar, parent)


class PanelHost(QMainWindow):
    """A tab's content area made of dockable panels."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Widget)
        self.setDockOptions(DOCK_OPTIONS)
        self.setDockNestingEnabled(True)
        self.setObjectName("PanelHost")
        self.setMinimumSize(320, 240)        # explicit: panels' content must not inflate the window
        self.dnd = DockDropController(self)
        self.panels: Dict[str, Panel] = {}
        self._default: Optional[QByteArray] = None
        self._locked = False

    # ------------------------------------------------------------------ building
    def add(self, panel: Panel, area=Qt.LeftDockWidgetArea) -> Panel:
        self.addDockWidget(area, panel)
        self.panels[panel.objectName()] = panel
        panel.set_locked(self._locked)
        return panel

    def below(self, first: Panel, second: Panel) -> Panel:
        self.panels[second.objectName()] = second
        second.set_locked(self._locked)
        self.splitDockWidget(first, second, Qt.Vertical)
        return second

    def beside(self, first: Panel, second: Panel) -> Panel:
        self.panels[second.objectName()] = second
        second.set_locked(self._locked)
        self.splitDockWidget(first, second, Qt.Horizontal)
        return second

    def finish(self):
        """Call after the default arrangement is built – remembers it for *Reset layout*."""
        self._default = self.saveState()

    # ------------------------------------------------------------------ persistence
    def layout_state(self) -> str:
        return bytes(self.saveState().toBase64()).decode()

    def restore_layout(self, s: str) -> bool:
        if not s:
            return False
        try:
            return bool(self.restoreState(QByteArray.fromBase64(s.encode())))
        except Exception:
            return False

    def reset_layout(self):
        for p in self.panels.values():
            p.dock_back()
        if self._default is not None:
            self.restoreState(self._default)

    def set_locked(self, locked: bool):
        self._locked = locked
        for p in self.panels.values():
            p.set_locked(locked)

    def panels_menu(self, parent=None) -> QMenu:
        m = QMenu("Panels", parent or self)
        for p in self.panels.values():
            a = p.toggleViewAction()
            a.setText(p.windowTitle())
            m.addAction(a)
        m.addSeparator()
        m.addAction(theme.icon("refresh"), "Reset layout", self.reset_layout)
        return m


# =============================================================================== drop handling
class DropOverlay(QWidget):
    """Translucent highlight showing where a dragged panel will go."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.zone = QRect()
        self.text = ""
        self.hide()

    def show_zone(self, rect: QRect, text: str):
        self.setGeometry(self.parentWidget().rect())
        self.zone, self.text = rect, text
        self.raise_()
        self.show()
        self.update()

    def paintEvent(self, e):
        from PySide6.QtGui import QPainter
        if self.zone.isNull():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(theme.ACCENT)
        fill = QColor(c)
        fill.setAlpha(55)
        p.setBrush(fill)
        p.setPen(QPen(c, 2))
        p.drawRoundedRect(self.zone.adjusted(3, 3, -3, -3), 8, 8)
        if self.text:
            fm = p.fontMetrics()
            w = fm.horizontalAdvance(self.text) + 24
            r = QRect(0, 0, w, fm.height() + 12)
            r.moveCenter(self.zone.center())
            p.setBrush(c)
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            p.setPen(QColor("white"))
            p.drawText(r, Qt.AlignCenter, self.text)


class DockDropController(QObject):
    """Accepts panel drags on a QMainWindow (PanelHost or the main window): shows drop zones and
    re-docks the panel on release. Drop on another panel: its left / right / top / bottom half
    to split, its centre to stack both as tabs; near the window edge: dock along that edge."""
    EDGE = 28

    def __init__(self, win: QMainWindow):
        super().__init__(win)
        self.win = win
        win.setAcceptDrops(True)
        win.installEventFilter(self)
        self.overlay = DropOverlay(win)
        self._target = None

    def _key_ok(self, md) -> Optional[str]:
        if not md.hasFormat(MIME):
            return None
        key, name = bytes(md.data(MIME)).decode().split("|", 1)
        return name if key == str(id(self.win)) else None

    def _docks(self):
        return [d for d in self.win.findChildren(QDockWidget)
                if d.parentWidget() is self.win and d.isVisible() and not d.isFloating()
                and not d.visibleRegion().isEmpty()]

    def _compute(self, pos: QPoint, src: QDockWidget):
        w = self.win
        cw = w.centralWidget()
        inner = w.rect()
        if w.menuWidget() is not None:
            inner.setTop(w.menuWidget().geometry().bottom() + 1)
        from PySide6.QtWidgets import QStatusBar
        sb = next((x for x in w.findChildren(QStatusBar) if x.parentWidget() is w and x.isVisible()), None)
        if sb is not None:                   # (statusBar() would create one on hosts that have none)
            inner.setBottom(sb.geometry().top() - 1)
        e = self.EDGE
        # window edges → outer dock areas
        edges = [(pos.x() - inner.left(), Qt.LeftDockWidgetArea, QRect(inner.left(), inner.top(), inner.width() // 4, inner.height()), "Dock left"),
                 (inner.right() - pos.x(), Qt.RightDockWidgetArea, QRect(inner.right() - inner.width() // 4, inner.top(), inner.width() // 4, inner.height()), "Dock right"),
                 (pos.y() - inner.top(), Qt.TopDockWidgetArea, QRect(inner.left(), inner.top(), inner.width(), inner.height() // 4), "Dock top"),
                 (inner.bottom() - pos.y(), Qt.BottomDockWidgetArea, QRect(inner.left(), inner.bottom() - inner.height() // 4, inner.width(), inner.height() // 4), "Dock bottom")]
        d, area, rect, txt = min(edges, key=lambda x: x[0])
        if d < e:
            return ("edge", area, None), rect, txt
        for t in self._docks():
            g = t.geometry()
            if not g.contains(pos):
                continue
            if t is src:
                return None, g, ""
            rx = (pos.x() - g.left()) / max(g.width(), 1)
            ry = (pos.y() - g.top()) / max(g.height(), 1)
            if 0.3 < rx < 0.7 and 0.3 < ry < 0.7:
                return ("tab", t, None), g, "Stack as tabs"
            dist = {"left": rx, "right": 1 - rx, "top": ry, "bottom": 1 - ry}
            side = min(dist, key=dist.get)
            half = {"left": QRect(g.left(), g.top(), g.width() // 2, g.height()),
                    "right": QRect(g.center().x(), g.top(), g.width() // 2, g.height()),
                    "top": QRect(g.left(), g.top(), g.width(), g.height() // 2),
                    "bottom": QRect(g.left(), g.center().y(), g.width(), g.height() // 2)}[side]
            return ("split", t, side), half, {"left": "Left of", "right": "Right of", "top": "Above",
                                               "bottom": "Below"}[side] + f" {t.windowTitle()}"
        if cw is not None and cw.isVisible() and cw.geometry().contains(pos):
            # over the central widget (main window): nearest outer area
            g = cw.geometry()
            dist = {Qt.LeftDockWidgetArea: pos.x() - g.left(), Qt.RightDockWidgetArea: g.right() - pos.x(),
                    Qt.TopDockWidgetArea: pos.y() - g.top(), Qt.BottomDockWidgetArea: g.bottom() - pos.y()}
            area = min(dist, key=dist.get)
            rect = {Qt.LeftDockWidgetArea: QRect(g.left(), g.top(), g.width() // 4, g.height()),
                    Qt.RightDockWidgetArea: QRect(g.right() - g.width() // 4, g.top(), g.width() // 4, g.height()),
                    Qt.TopDockWidgetArea: QRect(g.left(), g.top(), g.width(), g.height() // 4),
                    Qt.BottomDockWidgetArea: QRect(g.left(), g.bottom() - g.height() // 4, g.width(), g.height() // 4)}[area]
            return ("edge", area, None), rect, {Qt.LeftDockWidgetArea: "Dock left", Qt.RightDockWidgetArea: "Dock right",
                                                Qt.TopDockWidgetArea: "Dock top", Qt.BottomDockWidgetArea: "Dock bottom"}[area]
        return None, QRect(), ""

    def _src(self, name):
        d = self.win.findChild(QDockWidget, name)
        return d if d is not None and d.parentWidget() is self.win else None

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QEvent.DragEnter, QEvent.DragMove):
            name = self._key_ok(ev.mimeData())
            src = self._src(name) if name else None
            if src is None:
                return False
            pos = ev.position().toPoint() if hasattr(ev, "position") else ev.pos()
            action, rect, text = self._compute(pos, src)
            self._target = action
            if action is None:
                self.overlay.hide()
            else:
                self.overlay.show_zone(rect, text)
            ev.setDropAction(Qt.MoveAction)
            ev.accept()
            return True
        if t == QEvent.DragLeave:
            self.overlay.hide()
            self._target = None
            return False
        if t == QEvent.Drop:
            name = self._key_ok(ev.mimeData())
            src = self._src(name) if name else None
            self.overlay.hide()
            if src is None:
                return False
            if self._target is not None:
                self.apply(src, self._target)
            ev.setDropAction(Qt.MoveAction)
            ev.accept()
            self._target = None
            return True
        return False

    def apply(self, src: QDockWidget, action):
        kind, target, side = action
        w = self.win
        if src.isFloating():
            src.setFloating(False)
        if kind == "edge":
            w.removeDockWidget(src)
            w.addDockWidget(target, src)
        elif kind == "tab":
            w.tabifyDockWidget(target, src)
        elif kind == "split":
            area = w.dockWidgetArea(target)
            w.removeDockWidget(src)
            w.addDockWidget(area, src)
            orient = Qt.Horizontal if side in ("left", "right") else Qt.Vertical
            w.splitDockWidget(target, src, orient)          # src after target (right / below)
            if side in ("left", "top"):
                w.splitDockWidget(src, target, orient)      # swap: target after src
        src.show()
        src.raise_()
