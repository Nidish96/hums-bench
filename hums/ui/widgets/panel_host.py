"""Rearrangeable panel layouts.

:class:`PanelHost` is a QMainWindow used *inside* a tab: every panel is a QDockWidget that the
user can drag by its header to another edge, stack as tabs, float as its own window, or close
(and bring back from the *Panels* menu). Layouts can be saved/restored as a string and locked.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import QByteArray, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import (QDockWidget, QFrame, QHBoxLayout, QLabel, QLayout, QMainWindow,
                               QMenu, QSizePolicy, QToolButton, QWidget)

from hums.ui import theme

DOCK_OPTIONS = (QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks |
                QMainWindow.GroupedDragging)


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
        self.float_btn.setToolTip("Float / dock this panel")
        self.float_btn.clicked.connect(lambda: dock.setFloating(not dock.isFloating()))
        lay.addWidget(self.float_btn)
        self.close_btn = QToolButton()
        self.close_btn.setObjectName("PanelBtn")
        self.close_btn.setIcon(theme.icon("close", theme.MUTED, 14))
        self.close_btn.setToolTip("Hide this panel (restore it from the Panels menu)")
        self.close_btn.clicked.connect(dock.close)
        lay.addWidget(self.close_btn)

    def set_locked(self, locked: bool):
        self.grip.setVisible(not locked)
        self.float_btn.setVisible(not locked)
        self.close_btn.setVisible(not locked)

    def mouseDoubleClickEvent(self, e):
        if self.float_btn.isVisible():
            self.dock.setFloating(not self.dock.isFloating())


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
            p.setFloating(False)
            p.show()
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
