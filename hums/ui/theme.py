"""Visual theme: colour palette, Qt stylesheet, pyqtgraph defaults and a tiny SVG icon set."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from hums.core.status import Severity

# ------------------------------------------------------------------ palettes
# Green <-> cream design system. Dark = deep pine/charcoal with warm cream text and a
# jade accent; light = warm cream with deep pine text and a forest-green accent. Institute
# maroon is kept for the logo mark only – maroon + cream + green is a deliberate triad.
PALETTES = {
    "dark": dict(
        BG="#0f1e16", SURFACE="#16271d", SURFACE_2="#1d3325", SURFACE_3="#26402f", BORDER="#2e4836",
        BORDER_HI="#466449", TEXT="#e9e4d6", MUTED="#9ab0a0", DISABLED="#5c6c5e", ACCENT="#3fb37c",
        ACCENT_2="#5bcd98", SELECT="#204834", CHECKED="#1a3b28", ALT_ROW="#13241a", SCROLL="#355140",
        HEADER_A="#132619", HEADER_B="#0f1e16", DANGER_BG="#3d1719", DANGER_BORDER="#7f2d2f",
        DANGER_TEXT="#ffb7b3", REC_BG="#5e1515", ICON_BG="#183a27", LEGEND=(22, 39, 29, 214),
        MARKER_BG=(22, 39, 29, 240), GRID_LINE=(233, 228, 214, 34), PLACEHOLDER="#657563",
        INACTIVE="#59665b", BAR_OTHER="#3e5f49",
        SEV={Severity.UNKNOWN: "#6c7b6f", Severity.NORMAL: "#39c07e", Severity.WARNING: "#e8a23c",
             Severity.ALARM: "#f05a52", Severity.FAULT: "#a98be6"},
        PLOTS=["#4ec9b0", "#e3a254", "#5bb5e8", "#ec736b", "#b394e8", "#43c59e", "#d8c46a", "#7fa8ea",
               "#ec9ad0", "#c6cfb9"]),
    "light": dict(
        BG="#f1ece0", SURFACE="#fdfcf7", SURFACE_2="#f6f1e7", SURFACE_3="#ebe4d5", BORDER="#ddd5c4",
        BORDER_HI="#b7a98f", TEXT="#1b2a22", MUTED="#5f6d61", DISABLED="#a7b0a2", ACCENT="#1f7a55",
        ACCENT_2="#17603f", SELECT="#d9ecdf", CHECKED="#d9ecdf", ALT_ROW="#f8f4ec", SCROLL="#cec5b2",
        HEADER_A="#fdfcf7", HEADER_B="#f5efe4", DANGER_BG="#fce8e5", DANGER_BORDER="#f0aaa4",
        DANGER_TEXT="#b4241b", REC_BG="#d6372f", ICON_BG="#e1efe7", LEGEND=(253, 252, 247, 232),
        MARKER_BG=(253, 252, 247, 242), GRID_LINE=(27, 42, 34, 58), PLACEHOLDER="#9aa394",
        INACTIVE="#a7b0a2", BAR_OTHER="#9cc2ab",
        SEV={Severity.UNKNOWN: "#7d8a7e", Severity.NORMAL: "#1e9e5c", Severity.WARNING: "#c27d12",
             Severity.ALARM: "#cf3a33", Severity.FAULT: "#6a46c4"},
        PLOTS=["#0f8a7a", "#bf6f16", "#2b74c2", "#c1413c", "#6b4fc0", "#1a8f5f", "#9c7d12", "#2f6fb0",
               "#b03f92", "#45514a"]),
}
MODE = "dark"
IITM = "#8c1d18"           # institute maroon used sparingly for the logo mark
FONT_UI = "Inter"
FONT_MONO = "IBM Plex Mono"
_FONTS_LOADED = False

# module-level names are (re)bound by set_mode(); widgets read them at paint/build time
SEVERITY_COLORS: dict = {}
PLOT_COLORS: list = []


def set_mode(mode: str) -> None:
    """Switch the palette. Updates module globals in place (lists/dicts keep identity)."""
    global MODE
    MODE = mode if mode in PALETTES else "dark"
    pal = PALETTES[MODE]
    g = globals()
    for k, v in pal.items():
        if k == "SEV":
            SEVERITY_COLORS.clear()
            SEVERITY_COLORS.update(v)
        elif k == "PLOTS":
            PLOT_COLORS[:] = v
        else:
            g[k] = v


set_mode("dark")


def sev_color(sev: Severity) -> str:
    return SEVERITY_COLORS.get(sev, SEVERITY_COLORS[Severity.UNKNOWN])


def legend_brush():
    return pg.mkBrush(*LEGEND)


_CHECK = (Path(__file__).resolve().parents[1] / "assets" / "check.svg").as_posix()


def _arrow(direction: str, color: str) -> str:
    """Path to a small chevron SVG in ``color`` (generated once per colour, used by the QSS
    for spin-box buttons and combo-box drop-downs)."""
    import tempfile
    d = Path(tempfile.gettempdir()) / "hums_theme_icons"
    d.mkdir(exist_ok=True)
    f = d / f"chev_{direction}_{color.lstrip('#')}.svg"
    if not f.exists():
        pts = "6 9 12 15 18 9" if direction == "down" else "6 15 12 9 18 15"
        f.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" fill="none" '
                     f'stroke="{color}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">'
                     f'<polyline points="{pts}"/></svg>', encoding="utf-8")
    return f.as_posix()


def build_qss() -> str:
    up, down = _arrow("up", MUTED), _arrow("down", MUTED)
    up_h, down_h = _arrow("up", TEXT), _arrow("down", TEXT)
    down_dis = _arrow("down", DISABLED)
    return f"""
* {{ outline: 0; }}
QWidget {{ background: {BG}; color: {TEXT}; font-size: 10pt; }}
QToolTip {{ background: {SURFACE_3}; color: {TEXT}; border: 1px solid {BORDER}; padding: 6px; border-radius: 4px; }}

QFrame#Header {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {HEADER_A}, stop:1 {HEADER_B});
                 border-bottom: 1px solid {BORDER}; }}
QFrame#VSep {{ background: {BORDER}; }}
QToolBar#HeaderBar {{ background: transparent; border: none; padding: 0; spacing: 0; }}
QLabel#AppTitle {{ font-size: 15pt; font-weight: 600; letter-spacing: 0.2px; background: transparent; }}
QLabel#AppSubtitle {{ color: {MUTED}; font-size: 9pt; background: transparent; }}
QLabel#Muted, QLabel[muted="true"] {{ color: {MUTED}; background: transparent; }}
QLabel#Clock {{ color: {TEXT}; font-family: "{FONT_MONO}"; font-size: 11pt; letter-spacing: 0.5px; background: transparent; }}
QLabel#KpiTitle {{ color: {MUTED}; font-size: 8pt; font-weight: 600; letter-spacing: 1.0px; background: transparent; }}
QLabel#KpiIcon {{ background: {ICON_BG}; border-radius: 9px; }}
QLabel#Accent {{ color: {ACCENT_2}; background: transparent; }}
QLabel#Chip {{ color: {MUTED}; font-size: 8pt; border: 1px solid {BORDER}; border-radius: 5px; padding: 1px 6px; background: transparent; }}
QLabel#Hint {{ color: {MUTED}; background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 10px; }}
QLabel#Desc {{ color: {MUTED}; padding: 6px; background: {SURFACE_2}; border-radius: 6px; }}
QLabel#SectionTitle {{ font-size: 11pt; font-weight: 600; letter-spacing: 0.2px; background: transparent; }}
QLabel#BigValue {{ font-family: "{FONT_MONO}"; font-size: 21pt; font-weight: 600; background: transparent; }}
QFrame#HLine {{ background: {BORDER}; max-height: 1px; border: none; }}

QFrame#Card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#Card:hover {{ border-color: {BORDER_HI}; }}
QFrame#Panel {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#Card QLabel, QFrame#Panel QLabel {{ background: transparent; }}

/* dockable panels: title bar + body read as one rounded card.
   Separators are the drag handles — kept visible (a faint gutter) so they read as grabbable,
   like MATLAB figure panes, and turn green while hovered/dragged. */
QMainWindow#PanelHost {{ background: {BG}; }}
QMainWindow#PanelHost::separator {{ background: {BORDER}; width: 8px; height: 8px; }}
QMainWindow#PanelHost::separator:hover, QMainWindow::separator:hover {{ background: {ACCENT}; }}
QFrame#PanelTitle {{ background: {SURFACE}; border: 1px solid {BORDER}; border-bottom: none;
                     border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QFrame#PanelBody {{ background: {SURFACE}; border: 1px solid {BORDER}; border-top: none;
                    border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }}
QFrame#PanelTitle QLabel, QFrame#PanelBody QLabel {{ background: transparent; }}
QScrollArea#PanelScroll, QScrollArea#PanelScroll > QWidget#qt_scrollarea_viewport {{ background: transparent; border: none; }}
QWidget#ClipBox, QWidget#ClipRow {{ background: transparent; }}
QDockWidget[floating="true"] QFrame#PanelTitle {{ border-radius: 0; }}
QToolButton#PanelBtn {{ border: none; padding: 2px; border-radius: 4px; }}
QToolButton#PanelBtn:hover {{ background: {SURFACE_3}; }}

/* "new subcomponent" button at the end of the tab bar */
QWidget#TabCorner {{ background: transparent; }}
QToolButton#TabAdd {{ background: {CHECKED}; color: {ACCENT_2}; border: 1px solid transparent; border-radius: 12px;
                      padding: 3px 12px 3px 8px; font-weight: 600; }}
QToolButton#TabAdd:hover {{ background: {ACCENT}; color: white; }}
QToolButton#TabAdd:pressed {{ background: {ACCENT_2}; color: white; }}

QPushButton {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 7px;
               padding: 7px 13px; color: {TEXT}; }}
QPushButton:hover {{ background: {SURFACE_3}; border-color: {BORDER_HI}; }}
QPushButton:pressed {{ background: {SURFACE_3}; }}
QPushButton:disabled {{ color: {DISABLED}; border-color: {BORDER}; }}
QPushButton:checked {{ background: {CHECKED}; border-color: {ACCENT}; color: {TEXT}; }}
QPushButton#Primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {ACCENT_2}; border-color: {ACCENT_2}; }}
QPushButton#Primary:pressed {{ background: {ACCENT_2}; }}
QPushButton#Danger {{ background: {DANGER_BG}; border-color: {DANGER_BORDER}; color: {DANGER_TEXT}; }}
QPushButton#Record:checked {{ background: {REC_BG}; border-color: #ff4d4f; color: white; }}
QPushButton#Flat {{ background: transparent; border: none; padding: 4px; }}
QPushButton#Flat:hover {{ background: {SURFACE_3}; }}
QPushButton#Segment {{ border-radius: 0; padding: 6px 16px; }}
QPushButton#SegmentLeft {{ border-top-right-radius: 0; border-bottom-right-radius: 0; padding: 6px 16px; }}
QPushButton#SegmentRight {{ border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: none; padding: 6px 16px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px; }}
QToolButton:hover {{ background: {SURFACE_3}; border-color: {BORDER}; }}
QToolButton:checked {{ background: {CHECKED}; border-color: {ACCENT}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QTextBrowser {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 7px; padding: 5px 8px;
    selection-background-color: {ACCENT}; selection-color: white; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox {{ padding-right: 24px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 22px; border: none;
                        background: transparent; }}
QComboBox::down-arrow {{ image: url({down}); width: 11px; height: 11px; }}
QComboBox::down-arrow:hover, QComboBox::down-arrow:on {{ image: url({down_h}); }}
QComboBox::down-arrow:disabled {{ image: url({down_dis}); }}
QAbstractSpinBox {{ padding-right: 20px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
    subcontrol-origin: border; width: 18px; border: none; background: transparent; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 5px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 5px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {SURFACE_3}; }}
QAbstractSpinBox::up-arrow {{ image: url({up}); width: 9px; height: 9px; }}
QAbstractSpinBox::down-arrow {{ image: url({down}); width: 9px; height: 9px; }}
QAbstractSpinBox::up-arrow:hover {{ image: url({up_h}); }}
QAbstractSpinBox::down-arrow:hover {{ image: url({down_h}); }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image: none; }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image: none; }}
QDateTimeEdit::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 22px; border: none; }}
QDateTimeEdit::down-arrow {{ image: url({down}); width: 11px; height: 11px; }}

/* editors embedded in tables: borderless until hovered / focused, so rows stay clean */
QTableWidget QAbstractSpinBox, QTableWidget QComboBox, QTableWidget QLineEdit {{
    background: transparent; border: 1px solid transparent; border-radius: 4px; }}
QTableWidget QAbstractSpinBox:hover, QTableWidget QComboBox:hover, QTableWidget QLineEdit:hover {{
    border-color: {BORDER_HI}; background: {SURFACE}; }}
QTableWidget QAbstractSpinBox:focus, QTableWidget QComboBox:focus, QTableWidget QLineEdit:focus {{
    border-color: {ACCENT}; background: {SURFACE}; }}
QWidget#CellEditor, QWidget#CellEditor QLabel {{ background: transparent; color: {MUTED}; }}
QTableWidget QLabel {{ background: transparent; }}

/* dialog tab pages use the dialog surface, not the window background */
QDialog QTabWidget QStackedWidget, QDialog QTabWidget QStackedWidget > QWidget {{ background: {SURFACE}; }}
QDialog QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; top: -1px; background: {SURFACE}; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; border: 1px solid {BORDER}; selection-background-color: {SELECT}; selection-color: {TEXT}; }}
QCheckBox, QRadioButton {{ background: transparent; spacing: 6px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 3px; border: 1px solid {BORDER_HI}; background: {SURFACE_2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({_CHECK}); }}
QListWidget::indicator, QTreeWidget::indicator, QTableWidget::indicator {{ width: 15px; height: 15px; border-radius: 3px; border: 1px solid {BORDER_HI}; background: {SURFACE_2}; }}
QListWidget::indicator:checked, QTreeWidget::indicator:checked, QTableWidget::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({_CHECK}); }}

QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER}; top: -1px; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 10px 18px; margin-right: 2px;
                border: none; border-bottom: 2px solid transparent; font-weight: 500; }}
QTabBar::tab:hover {{ color: {TEXT}; background: {SURFACE}; border-top-left-radius: 7px; border-top-right-radius: 7px; }}
QTabBar::tab:selected {{ color: {ACCENT_2}; border-bottom: 2px solid {ACCENT}; background: {SURFACE};
                         border-top-left-radius: 7px; border-top-right-radius: 7px; font-weight: 600; }}
QTabBar::close-button {{ subcontrol-position: right; }}

QTableWidget, QTableView, QTreeWidget, QListWidget {{
    background: {SURFACE}; alternate-background-color: {ALT_ROW}; border: 1px solid {BORDER};
    border-radius: 6px; gridline-color: {BORDER}; selection-background-color: {SELECT}; selection-color: {TEXT}; }}
QHeaderView::section {{ background: {SURFACE_2}; color: {MUTED}; padding: 7px 6px; border: none;
                        border-bottom: 1px solid {BORDER}; font-weight: 600; font-size: 8pt;
                        letter-spacing: 0.4px; }}
QTableCornerButton::section {{ background: {SURFACE_2}; border: none; }}

QDockWidget {{ titlebar-close-icon: none; color: {TEXT}; }}
QDockWidget::title {{ background: {SURFACE}; padding: 7px 10px; border-bottom: 1px solid {BORDER}; font-weight: 600; }}
QMainWindow::separator {{ background: {BORDER}; width: 8px; height: 8px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {SCROLL}; min-height: 30px; border-radius: 5px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {SCROLL}; min-width: 30px; border-radius: 5px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSlider::groove:horizontal {{ height: 4px; background: {SURFACE_3}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; border: 1px solid {BORDER_HI}; width: 14px; height: 14px; margin: -6px 0; border-radius: 8px; }}

QMenuBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {SURFACE_3}; border-radius: 4px; }}
QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {SELECT}; color: {TEXT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}

QStatusBar {{ background: {SURFACE}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QStatusBar QLabel {{ background: transparent; color: {MUTED}; padding: 0 8px; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding-top: 8px; background: {SURFACE}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; font-weight: 600; background: transparent; }}
QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 8px; }}
QSplitter::handle:vertical {{ height: 8px; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
QSplitter::handle:pressed {{ background: {ACCENT_2}; }}
QProgressBar {{ background: {SURFACE_3}; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QDialog, QWizard, QWizardPage {{ background: {SURFACE}; }}
QDialog QLabel, QWizardPage QLabel, QDialog QCheckBox, QDialog QRadioButton {{ background: transparent; }}
QWizardPage QCheckBox, QWizardPage QRadioButton {{ background: transparent; }}
QFrame#WizSide {{ background: {BG}; border-right: 1px solid {BORDER}; }}
QFrame#WizSide QLabel {{ border: none; background: transparent; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport {{ background: transparent; }}
"""


def load_fonts() -> None:
    """Register the bundled IBM Plex Sans/Mono weights so the UI renders identically on every
    machine, whatever is installed. Safe to call more than once."""
    global _FONTS_LOADED
    if _FONTS_LOADED:
        return
    from PySide6.QtGui import QFontDatabase
    d = Path(__file__).resolve().parents[1] / "assets" / "fonts"
    if d.is_dir():
        for f in sorted(d.glob("*.ttf")):
            QFontDatabase.addApplicationFont(f.as_posix())
    _FONTS_LOADED = True


def apply(app) -> None:
    load_fonts()
    if app.style().name().lower() != "fusion":     # never replace the style object at runtime
        app.setStyle("Fusion")
    pal = QPalette()
    for role, col in [(QPalette.Window, BG), (QPalette.Base, SURFACE_2), (QPalette.AlternateBase, SURFACE),
                      (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.Button, SURFACE_2),
                      (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT),
                      (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, SURFACE_3),
                      (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, PLACEHOLDER),
                      (QPalette.Link, ACCENT)]:
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    f = QFont()
    f.setFamilies([FONT_UI, "Inter", "Segoe UI", "SF Pro Text", "Noto Sans", "DejaVu Sans", "Arial"])
    f.setPointSizeF(10)
    app.setFont(f)
    app.setStyleSheet(build_qss())
    pg.setConfigOptions(antialias=True, background=SURFACE, foreground=MUTED)


def _palette() -> QPalette:
    pal = QPalette()
    for role, col in [(QPalette.Window, BG), (QPalette.Base, SURFACE_2), (QPalette.AlternateBase, SURFACE),
                      (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.Button, SURFACE_2),
                      (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT),
                      (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, SURFACE_3),
                      (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, PLACEHOLDER),
                      (QPalette.Link, ACCENT)]:
        pal.setColor(role, QColor(col))
    return pal


def apply_runtime(window) -> None:
    """Fast theme re-apply for a live light/dark switch. Setting the (large) stylesheet on the
    QApplication re-polishes every top-level widget and is ~5x slower than scoping it to the main
    window, whose subtree (tabs, dialogs, popups parented to it) is all that actually needs it."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    app.setPalette(_palette())
    app.setStyleSheet("")                   # drop the previous global sheet (cheap)
    window.setStyleSheet(build_qss())       # scope the new one to the window tree
    pg.setConfigOptions(background=SURFACE, foreground=MUTED)


def restyle_plots(root) -> None:
    """Re-apply plot colours to every pyqtgraph widget under ``root`` (after set_mode)."""
    for pw in root.findChildren(pg.PlotWidget):
        pw.setBackground(SURFACE)
        style_plot(pw)
        it = pw.getPlotItem()
        for ax in ("left", "bottom"):
            lab = it.getAxis(ax).label
            if lab is not None:
                lab.setDefaultTextColor(QColor(MUTED))
        if it.legend is not None:
            it.legend.setBrush(legend_brush())
            it.legend.setLabelTextColor(MUTED)


# icons whose colour follows the theme are re-created on mode change
_ICON_REG: dict = {}      # QIcon.cacheKey() -> (name, color, size)


def refresh_icons(root, old: dict) -> None:
    """Swap icons drawn in the previous palette's TEXT/MUTED/ACCENT colours for the new ones."""
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton, QTabWidget
    remap = {old["TEXT"]: TEXT, old["MUTED"]: MUTED, old["ACCENT_2"]: ACCENT_2, old["ACCENT"]: ACCENT}

    def fix(ic):
        meta = _ICON_REG.get(ic.cacheKey()) if ic is not None else None
        if meta and meta[1] in remap:
            return icon(meta[0], remap[meta[1]], meta[2])
        return None

    for w in root.findChildren(QAbstractButton):
        n = fix(w.icon())
        if n is not None:
            w.setIcon(n)
    for a in root.findChildren(QAction):
        n = fix(a.icon())
        if n is not None:
            a.setIcon(n)
    for tw in root.findChildren(QTabWidget):
        for i in range(tw.count()):
            n = fix(tw.tabIcon(i))
            if n is not None:
                tw.setTabIcon(i, n)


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
    no_si_prefix(item)


def no_si_prefix(item) -> None:
    """Disable pyqtgraph's automatic SI-prefix axis scaling. Must be re-applied after every
    ``setLabel`` call: in pyqtgraph ≥ 0.13.4 setLabel resets the enable ranges, and the axis then
    silently multiplies values by 1000 for ranges below 1 even with enableAutoSIPrefix(False)."""
    item = item.getPlotItem() if isinstance(item, pg.PlotWidget) else item
    for ax in ("left", "bottom", "right", "top"):
        a = item.getAxis(ax)
        a.autoSIPrefix = False
        if hasattr(a, "setSIPrefixEnableRanges"):
            a.setSIPrefixEnableRanges(())
        a.updateAutoSIPrefix() if hasattr(a, "updateAutoSIPrefix") else None


class TimeAxis(pg.DateAxisItem):
    """Date/time axis with consistent clock labels (no "59.000 / 01.000" second-fraction ticks):
    HH:MM:SS for spans below a day, "dd Mon HH:MM" above; sub-second only when zoomed that far."""

    def tickStrings(self, values, scale, spacing):
        import time as _t
        out = []
        for v in values:
            try:
                lt = _t.localtime(v)
            except (OverflowError, OSError, ValueError):
                out.append("")
                continue
            if spacing >= 86400:
                out.append(_t.strftime("%d %b", lt))
            elif spacing >= 3600:
                out.append(_t.strftime("%d %b %H:%M", lt))
            elif spacing >= 1 or abs(v - round(v)) < 1e-6:
                out.append(_t.strftime("%H:%M:%S", lt))
            else:
                out.append(_t.strftime("%H:%M:%S", lt) + f".{int(round((v % 1) * 10)) % 10}")
        return out


def set_axis_label(item, axis: str, text: str) -> None:
    item.setLabel(axis, text, color=MUTED)
    no_si_prefix(item)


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
    "upload": '<path d="M12 20V8"/><polyline points="7 13 12 8 17 13"/><path d="M4 4h16"/>',
    "download": '<path d="M12 3v12"/><polyline points="7 10 12 15 17 10"/><path d="M4 19h16"/>',
    "skip_back": '<polygon points="19 5 9 12 19 19" fill="C" stroke="none"/><line x1="5" y1="5" x2="5" y2="19"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/>',
    "grip": '<circle cx="9" cy="6" r="1.3" fill="C"/><circle cx="15" cy="6" r="1.3" fill="C"/><circle cx="9" cy="12" r="1.3" fill="C"/><circle cx="15" cy="12" r="1.3" fill="C"/><circle cx="9" cy="18" r="1.3" fill="C"/><circle cx="15" cy="18" r="1.3" fill="C"/>',
    "float": '<rect x="4" y="8" width="12" height="12" rx="2"/><path d="M9 4h9a2 2 0 0 1 2 2v9"/>',
    "dock": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M14 9l-4 4"/><polyline points="10 9 10 13 14 13"/>',
    "close": '<line x1="6" y1="6" x2="18" y2="18"/><line x1="18" y1="6" x2="6" y2="18"/>',
    "panels": '<rect x="3" y="4" width="8" height="16" rx="1.5"/><rect x="13" y="4" width="8" height="7" rx="1.5"/><rect x="13" y="13" width="8" height="7" rx="1.5"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "moon": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    "report": '<path d="M6 2h9l5 5v15H6z"/><path d="M14 2v6h6"/><path d="M9 13h7M9 17h7M9 9h2"/>',
}


def icon(name: str, color: str = None, size: int = 18) -> QIcon:
    """Stroke icon in ``color`` (default: current theme text colour)."""
    return _icon(name, color or TEXT, size)


@lru_cache(maxsize=512)
def _icon(name: str, color: str, size: int) -> QIcon:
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
    _ICON_REG[ic.cacheKey()] = (name, color, size)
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
