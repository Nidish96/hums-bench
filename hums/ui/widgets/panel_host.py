"""Rearrangeable panel layouts.

:class:`PanelHost` is a QMainWindow used *inside* a tab: every panel is a QDockWidget that the
user can drag by its header to another edge, stack as tabs, float as its own window, or close
(and bring back from the *Panels* menu). Layouts can be saved/restored as a string and locked.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import (QDockWidget, QFrame, QHBoxLayout, QLabel, QLayout, QMainWindow,
                               QMenu, QSizePolicy, QToolButton, QWidget)

from hums.ui import theme

# (no GroupedDragging: it floats panels inside an extra wrapper window that cannot get a native frame)
DOCK_OPTIONS = QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks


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
            lay.addLayout(bar, 1)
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
        self.title_bar = PanelTitle(self, title, bar)
        self.setTitleBarWidget(self.title_bar)
        body.setObjectName("PanelBody")
        self.setWidget(body)
        self.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable |
                         QDockWidget.DockWidgetClosable)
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
        self.title_bar.set_locked(locked)
        self.setFeatures(QDockWidget.NoDockWidgetFeatures if locked else
                         QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable |
                         QDockWidget.DockWidgetClosable)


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
