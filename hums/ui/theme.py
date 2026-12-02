"""Visual theme: colour palette, Qt stylesheet, pyqtgraph defaults and a tiny SVG icon set."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from hums.core.status import Severity

# ------------------------------------------------------------------ palette
BG = "#0b1016"
SURFACE = "#121922"
SURFACE_2 = "#18212c"
SURFACE_3 = "#202b38"
BORDER = "#263241"
TEXT = "#e6edf3"
MUTED = "#8a97a8"
ACCENT = "#3d8bfd"
ACCENT_2 = "#5aa2ff"
IITM = "#8c1d18"           # institute maroon used sparingly in the header

SEVERITY_COLORS = {
    Severity.UNKNOWN: "#5b6878",
    Severity.NORMAL: "#2ecc71",
    Severity.WARNING: "#f5a623",
    Severity.ALARM: "#ff4d4f",
    Severity.FAULT: "#a970ff",
}

PLOT_COLORS = ["#4ea1ff", "#ff9f43", "#2ed573", "#ff6b81", "#a970ff", "#1dd1a1",
               "#feca57", "#54a0ff", "#ff9ff3", "#c8d6e5"]


def sev_color(sev: Severity) -> str:
    return SEVERITY_COLORS.get(sev, SEVERITY_COLORS[Severity.UNKNOWN])


_CHECK = (Path(__file__).resolve().parents[1] / "assets" / "check.svg").as_posix()

QSS = f"""
* {{ outline: 0; }}
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QMainWindow::separator {{ background: {BORDER}; width: 1px; height: 1px; }}
QToolTip {{ background: {SURFACE_3}; color: {TEXT}; border: 1px solid {BORDER}; padding: 6px; border-radius: 4px; }}

QFrame#Header {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #101824, stop:1 #0e1520);
                 border-bottom: 1px solid {BORDER}; }}
QLabel#AppTitle {{ font-size: 15pt; font-weight: 600; background: transparent; }}
QLabel#AppSubtitle {{ color: {MUTED}; font-size: 9pt; background: transparent; }}
QLabel#Muted, QLabel[muted="true"] {{ color: {MUTED}; background: transparent; }}
QLabel#SectionTitle {{ font-size: 11pt; font-weight: 600; background: transparent; }}
QLabel#BigValue {{ font-size: 20pt; font-weight: 600; background: transparent; }}

QFrame#Card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#Card:hover {{ border-color: #35465b; }}
QFrame#Panel {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#Card QLabel, QFrame#Panel QLabel {{ background: transparent; }}

QPushButton {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 6px;
               padding: 6px 12px; color: {TEXT}; }}
QPushButton:hover {{ background: {SURFACE_3}; border-color: #3a4a5e; }}
QPushButton:pressed {{ background: #16202b; }}
QPushButton:disabled {{ color: #4f5b69; border-color: #1d2631; }}
QPushButton:checked {{ background: #17345c; border-color: {ACCENT}; }}
QPushButton#Primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {ACCENT_2}; }}
QPushButton#Danger {{ background: #3a1518; border-color: #7a2a2f; color: #ffb3b5; }}
QPushButton#Record:checked {{ background: #5a1216; border-color: #ff4d4f; color: white; }}
QPushButton#Flat {{ background: transparent; border: none; padding: 4px; }}
QPushButton#Flat:hover {{ background: {SURFACE_3}; }}
QPushButton#Segment {{ border-radius: 0; padding: 6px 16px; }}
QPushButton#SegmentLeft {{ border-top-right-radius: 0; border-bottom-right-radius: 0; padding: 6px 16px; }}
QPushButton#SegmentRight {{ border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: none; padding: 6px 16px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px; }}
QToolButton:hover {{ background: {SURFACE_3}; border-color: {BORDER}; }}
QToolButton:checked {{ background: #17345c; border-color: {ACCENT}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 5px; padding: 4px 6px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; border: 1px solid {BORDER}; selection-background-color: #1f3b63; }}
QCheckBox {{ background: transparent; spacing: 6px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 3px; border: 1px solid #3a4a5e; background: {SURFACE_2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({_CHECK}); }}
QListWidget::indicator {{ width: 15px; height: 15px; border-radius: 3px; border: 1px solid #3a4a5e; background: {SURFACE_2}; }}
QListWidget::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({_CHECK}); }}

QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER}; top: -1px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 9px 16px; margin-right: 2px;
                border: none; border-bottom: 2px solid transparent; font-weight: 500; }}
QTabBar::tab:hover {{ color: {TEXT}; background: {SURFACE}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; background: {SURFACE}; }}
QTabBar::close-button {{ subcontrol-position: right; }}

QTableWidget, QTableView, QTreeWidget, QListWidget {{
    background: {SURFACE}; alternate-background-color: #141c26; border: 1px solid {BORDER};
    border-radius: 6px; gridline-color: {BORDER}; selection-background-color: #1f3b63; }}
QHeaderView::section {{ background: {SURFACE_2}; color: {MUTED}; padding: 6px; border: none;
                        border-bottom: 1px solid {BORDER}; font-weight: 600; }}
QTableCornerButton::section {{ background: {SURFACE_2}; border: none; }}

QDockWidget {{ titlebar-close-icon: none; color: {TEXT}; }}
QDockWidget::title {{ background: {SURFACE}; padding: 7px 10px; border-bottom: 1px solid {BORDER}; font-weight: 600; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #2b3848; min-height: 30px; border-radius: 5px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #2b3848; min-width: 30px; border-radius: 5px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSlider::groove:horizontal {{ height: 4px; background: {SURFACE_3}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}

QMenuBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {SURFACE_3}; border-radius: 4px; }}
QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: #1f3b63; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}

QStatusBar {{ background: {SURFACE}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QStatusBar QLabel {{ background: transparent; color: {MUTED}; padding: 0 8px; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding-top: 8px; background: {SURFACE}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; font-weight: 600; background: transparent; }}
QSplitter::handle {{ background: {BG}; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
QProgressBar {{ background: {SURFACE_3}; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QDialog {{ background: {SURFACE}; }}
QDialog QLabel, QWizardPage QLabel, QDialog QCheckBox, QDialog QRadioButton {{ background: transparent; }}
QWizardPage QCheckBox, QWizardPage QRadioButton {{ background: transparent; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
"""


def apply(app) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    for role, col in [(QPalette.Window, BG), (QPalette.Base, SURFACE_2), (QPalette.AlternateBase, SURFACE),
                      (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.Button, SURFACE_2),
                      (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT),
                      (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, SURFACE_3),
                      (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, "#5d6a7a")]:
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    f = QFont()
    f.setFamilies(["Inter", "Segoe UI", "SF Pro Text", "Noto Sans", "DejaVu Sans", "Arial"])
    f.setPointSizeF(10)
    app.setFont(f)
    app.setStyleSheet(QSS)
    pg.setConfigOptions(antialias=True, background=SURFACE, foreground=MUTED)


def style_plot(pw: pg.PlotWidget | pg.PlotItem, xlabel: str = "", ylabel: str = "") -> None:
    item = pw.getPlotItem() if isinstance(pw, pg.PlotWidget) else pw
    item.showGrid(x=True, y=True, alpha=0.12)
    for ax in ("left", "bottom"):
        a = item.getAxis(ax)
        a.setPen(pg.mkPen(BORDER))
        a.setTextPen(pg.mkPen(MUTED))
        a.enableAutoSIPrefix(False)
    if xlabel:
        item.setLabel("bottom", xlabel, color=MUTED)
    if ylabel:
        item.setLabel("left", ylabel, color=MUTED)


# ------------------------------------------------------------------ icons (stroke style, 24x24)
_ICONS = {
    "play": '<polygon points="7 4 20 12 7 20 7 4" fill="C" stroke="none"/>',
    "pause": '<rect x="6" y="4" width="4" height="16" rx="1" fill="C" stroke="none"/><rect x="14" y="4" width="4" height="16" rx="1" fill="C" stroke="none"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2" fill="C" stroke="none"/>',
    "record": '<circle cx="12" cy="12" r="7" fill="C" stroke="none"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "save": '<path d="M5 3h11l5 5v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M7 3v5h8V3"/><rect x="7" y="13" width="10" height="8"/>',
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/><line x1="13.5" y1="6.5" x2="17.5" y2="10.5"/>',
    "trash": '<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13"/><path d="M9 7V4h6v3"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-2.9 1.2V21a2 2 0 1 1-4 0v-.1A1.7 1.7 0 0 0 7 19.4l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.7 1.7 0 0 0 3 13.7H3a2 2 0 1 1 0-4h.1A1.7 1.7 0 0 0 4.6 7l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1A1.7 1.7 0 0 0 10.3 3V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 2.9 1.2l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0 1.2 2.9H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    "image": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5L5 20"/>',
    "activity": '<polyline points="3 12 7 12 10 4 14 20 17 12 21 12"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="1"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    "brain": '<path d="M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 3 3h1V4z"/><path d="M15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-3 3h-1V4z"/>',
    "gauge": '<path d="M4 18a8 8 0 1 1 16 0"/><line x1="12" y1="18" x2="16" y2="11"/>',
    "layers": '<polygon points="12 3 21 8 12 13 3 8 12 3"/><polyline points="3 13 12 18 21 13"/>',
    "bell": '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 21h4"/>',
    "check": '<polyline points="5 12 10 17 19 7"/>',
    "move": '<path d="M12 3v18M3 12h18"/><polyline points="9 6 12 3 15 6"/><polyline points="9 18 12 21 15 18"/><polyline points="6 9 3 12 6 15"/><polyline points="18 9 21 12 18 15"/>',
    "refresh": '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><polyline points="20 4 20 11 13 11"/>',
    "chevron": '<polyline points="9 6 15 12 9 18"/>',
    "wave": '<path d="M2 12c2-6 4-6 6 0s4 6 6 0 4-6 6 0"/>',
    "bolt": '<polygon points="13 2 4 14 11 14 10 22 20 9 13 9 13 2"/>',
    "download": '<path d="M12 3v12"/><polyline points="7 10 12 15 17 10"/><path d="M4 19h16"/>',
    "skip_back": '<polygon points="19 5 9 12 19 19" fill="C" stroke="none"/><line x1="5" y1="5" x2="5" y2="19"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/>',
}


@lru_cache(maxsize=256)
def icon(name: str, color: str = TEXT, size: int = 18) -> QIcon:
    body = _ICONS.get(name, _ICONS["activity"]).replace('"C"', f'"{color}"')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    r = QSvgRenderer(QByteArray(svg.encode()))
    ic = QIcon()
    for s in (size, size * 2):
        pm = QPixmap(QSize(s, s))
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        r.render(p)
        p.end()
        ic.addPixmap(pm)
    return ic


def dot_icon(color: str, size: int = 12) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(4, 4, size * 2 - 8, size * 2 - 8)
    p.end()
    return QIcon(pm)
