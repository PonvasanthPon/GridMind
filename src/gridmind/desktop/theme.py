"""Classic ETAP Light CAD theme for GRIDMIND Desktop v6.2.0.

Authentic light silver-gray industrial CAD styling: crisp 1 px borders, white
drafting canvas, light blue-gray MDI headers, spreadsheet tables and white
PyQtGraph engineering plots.  Legacy constant names are retained so every
desktop module shares the same palette.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pyqtgraph as pg
from PySide6.QtGui import QColor, QFont

# ------------------------------- surfaces ---------------------------------- #
BG_MAIN: Final[str] = "#F3F5F8"
BG_PANEL: Final[str] = "#E9EDF2"
BG_CARD: Final[str] = "#FFFFFF"
BORDER: Final[str] = "#C5CEDB"
BG_CANVAS: Final[str] = "#FFFFFF"
ROW_ALT_A: Final[str] = "#FFFFFF"
ROW_ALT_B: Final[str] = "#F8FAFC"
RIBBON_BG: Final[str] = "#E9EDF2"
PANEL_HEADER_BG: Final[str] = "#DCE4F0"
PANEL_HEADER_ALT_BG: Final[str] = "#CFD9E8"
STATUS_BG: Final[str] = "#E9EDF2"

TEXT_PRIMARY: Final[str] = "#1E293B"
TEXT_SECONDARY: Final[str] = "#475569"
TEXT_MUTED: Final[str] = "#64748B"
TEXT_SLATE: Final[str] = "#334155"
ACCENT: Final[str] = "#1565C0"
CARD_BORDER: Final[str] = "#D8E0EA"
GRIDLINE: Final[str] = "#E2E8F0"
SECTION_BG: Final[str] = "#EEF2F7"

_ASSET_DIR = Path(__file__).resolve().parent / "assets"

# ----------------------- ETAP electrical CAD palette ----------------------- #
NAVY_BUS: Final[str] = "#1565C0"
BLACK_SYMBOL: Final[str] = "#111827"
FEEDER_BLACK: Final[str] = "#1E293B"
RED_POWER: Final[str] = "#B91C1C"
BLUE_Q: Final[str] = "#1D4ED8"
BUS_VOLTAGE_TEXT: Final[str] = "#0F172A"
GRID_DOT: Final[str] = "#CBD5E1"
CAUTION_BG: Final[str] = "#FEF3C7"
CAUTION_BORDER: Final[str] = "#D97706"
CAUTION_TEXT: Final[str] = "#92400E"
CRITICAL_BG: Final[str] = "#FEE2E2"
CRITICAL_TEXT: Final[str] = "#991B1B"
CLOSED_BREAKER_RED: Final[str] = "#D32F2F"
OPEN_BREAKER_GREEN: Final[str] = "#2E7D32"
FLISR_TIE_BLUE: Final[str] = "#0284C7"

# Legacy / semantic electrical energization & severity colors.
ENERGIZED_NORMAL: Final[str] = "#2E7D32"
BACKUP_RESTORED_FEED: Final[str] = "#0284C7"
BACKUP_RESTORED_ALT: Final[str] = "#7C3AED"
WARNING_RANGE_A: Final[str] = "#D97706"
FAULT_CRITICAL: Final[str] = "#C62828"
DE_ENERGIZED_ISOLATED: Final[str] = "#64748B"

UI_FONT_FAMILY: Final[str] = "DejaVu Sans, Segoe UI, Liberation Sans, sans-serif"
MONO_FONT_FAMILY: Final[str] = "DejaVu Sans Mono, monospace"

_STATUS_COLORS: Final[dict[str, str]] = {
    "NORMAL": ENERGIZED_NORMAL,
    "ENERGIZED_NORMAL": ENERGIZED_NORMAL,
    "BACKUP_RESTORED": BACKUP_RESTORED_FEED,
    "WARNING": WARNING_RANGE_A,
    "CAUTION": WARNING_RANGE_A,
    "RANGE_A_WARN": WARNING_RANGE_A,
    "CRITICAL": FAULT_CRITICAL,
    "OVERLOADED": FAULT_CRITICAL,
    "FAULTED": FAULT_CRITICAL,
    "RANGE_B_VIOLATION": FAULT_CRITICAL,
    "OFFLINE": DE_ENERGIZED_ISOLATED,
    "DE_ENERGIZED": DE_ENERGIZED_ISOLATED,
}

_SEVERITY_COLORS: Final[dict[str, str]] = {
    "INFO": "#1565C0",
    "LOW": "#1565C0",
    "WARNING": "#B45309",
    "MEDIUM": "#B45309",
    "HIGH": "#C2410C",
    "CRITICAL": "#B91C1C",
}


def status_color(status: str) -> str:
    """Return the light-CAD status color for a node / ANSI status."""
    return _STATUS_COLORS.get(status.upper(), ENERGIZED_NORMAL)


def severity_color(severity: str) -> str:
    """Return the severity color for an alert / risk badge."""
    return _SEVERITY_COLORS.get(severity.upper(), TEXT_SECONDARY)


def qcolor(hex_value: str, alpha: int = 255) -> QColor:
    """Build a QColor from a palette hex string with optional alpha."""
    color = QColor(hex_value)
    color.setAlpha(alpha)
    return color


def ui_font(size: int = 9, *, bold: bool = False) -> QFont:
    """Return the clean UI sans-serif font used across the workstation."""
    font = QFont("DejaVu Sans")
    font.setStyleHint(QFont.StyleHint.SansSerif)
    font.setPointSize(size)
    font.setBold(bold)
    return font


def mono_font(size: int = 9, *, bold: bool = False) -> QFont:
    """Return the monospace font used for live electrical readouts."""
    font = QFont("DejaVu Sans Mono")
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(size)
    font.setBold(bold)
    return font


def configure_pyqtgraph() -> None:
    """Apply global white-background ETAP engineering plot defaults."""
    pg.setConfigOptions(
        background=BG_CANVAS,
        foreground=TEXT_PRIMARY,
        antialias=True,
    )


def build_stylesheet() -> str:
    """Return the complete Classic ETAP Light CAD Qt stylesheet."""
    spin_up_url = (_ASSET_DIR / "spin_up.svg").as_posix()
    spin_down_url = (_ASSET_DIR / "spin_down.svg").as_posix()
    return f"""
QMainWindow, QWidget {{
    background-color: {BG_MAIN};
    color: {TEXT_PRIMARY};
    font-family: {UI_FONT_FAMILY};
    font-size: 9pt;
}}
QMainWindow::separator {{
    background: {BORDER};
    width: 2px;
    height: 2px;
}}
QMenuBar {{
    background-color: {BG_MAIN};
    color: {TEXT_PRIMARY};
    border-bottom: 1px solid {BORDER};
    padding: 2px 4px;
}}
QMenuBar::item {{
    padding: 4px 9px;
    background: transparent;
}}
QMenuBar::item:selected {{
    background-color: #DCE7F7;
    color: #0F172A;
}}
QMenu {{
    background-color: #FFFFFF;
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    padding: 3px;
}}
QMenu::item {{
    padding: 5px 26px 5px 12px;
}}
QMenu::item:selected {{
    background-color: #DCE7F7;
    color: #0F172A;
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 4px 8px;
}}
QToolBar {{
    background-color: {RIBBON_BG};
    border: none;
    border-bottom: 1px solid #CBD5E1;
    spacing: 2px;
    padding: 2px 2px;
}}
QToolBar QLabel {{
    background: transparent;
    color: {TEXT_SECONDARY};
    padding: 0px 1px;
    font-size: 7pt;
}}
QToolBar::separator {{
    background: #CBD5E1;
    width: 1px;
    margin: 4px 4px;
}}
QToolButton {{
    background-color: transparent;
    color: {TEXT_PRIMARY};
    border: 1px solid transparent;
    border-radius: 2px;
    padding: 2px 4px;
    font-size: 7pt;
}}
QToolBar QToolButton {{
    background-color: transparent;
    color: {TEXT_PRIMARY};
    border: 1px solid transparent;
    border-radius: 2px;
    padding: 0px;
    font-size: 7pt;
}}
QToolButton:hover {{
    background-color: #DCE7F7;
    border: 1px solid #9BB7D8;
}}
QToolButton:checked {{
    background-color: #CFE0F5;
    border: 1px solid #5B8FC9;
    color: #0F172A;
    font-weight: 600;
}}
QToolButton[studyMode="true"]:checked {{
    background-color: #DCE8F8;
    border: 1px solid #5B8FC9;
    border-bottom: 2px solid {ACCENT};
    color: #0F172A;
    font-weight: 700;
}}
QToolBar QToolButton[studyMode="true"]:checked {{
    background-color: #DCE8F8;
    border: 1px solid #5B8FC9;
    border-bottom: 2px solid {ACCENT};
    color: #0F172A;
    font-weight: 700;
}}
QToolButton:pressed {{
    background-color: #BCD2EC;
}}
QStatusBar {{
    background-color: {STATUS_BG};
    color: {TEXT_PRIMARY};
    border-top: 1px solid {BORDER};
    font-family: {MONO_FONT_FAMILY};
    font-size: 8.5pt;
}}
QStatusBar QLabel {{
    font-family: {MONO_FONT_FAMILY};
    font-size: 8.5pt;
    color: {TEXT_PRIMARY};
    padding: 0px 4px;
}}
QDockWidget {{
    color: {TEXT_PRIMARY};
    titlebar-close-icon: none;
    titlebar-normal-icon: none;
}}
QDockWidget::title {{
    background-color: {PANEL_HEADER_BG};
    color: {TEXT_PRIMARY};
    padding: 5px 8px;
    border: 1px solid {BORDER};
    font-weight: 700;
}}
QFrame#MdiPaneHeader {{
    background-color: {PANEL_HEADER_BG};
    border: 1px solid {BORDER};
    border-bottom: 2px solid {PANEL_HEADER_ALT_BG};
}}
QFrame#MdiPaneHeader QLabel {{
    background: transparent;
    color: {TEXT_PRIMARY};
    font-weight: 700;
}}
QFrame#Panel, QFrame#Card, QFrame#SafetyStrip, QFrame#RibbonGroup {{
    background-color: {BG_CARD};
    border: 1px solid {CARD_BORDER};
}}
QFrame#TopTicker {{
    background-color: {BG_PANEL};
    border-bottom: 1px solid {BORDER};
}}
QLabel {{
    background: transparent;
    color: {TEXT_PRIMARY};
}}
QLabel[role="title"] {{
    font-size: 11pt;
    font-weight: 700;
    color: {TEXT_PRIMARY};
}}
QLabel[role="subtitle"] {{
    color: {TEXT_SECONDARY};
    font-size: 8.5pt;
}}
QLabel[role="cardTitle"] {{
    color: {TEXT_SECONDARY};
    font-size: 8pt;
    font-weight: 700;
}}
QLabel[role="mono"] {{
    font-family: {MONO_FONT_FAMILY};
    color: {TEXT_PRIMARY};
}}
QLabel[role="monoValue"] {{
    font-family: {MONO_FONT_FAMILY};
    font-size: 14pt;
    font-weight: 700;
    color: {TEXT_PRIMARY};
}}
QLabel[role="badge"] {{
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 2px 6px;
    font-family: {MONO_FONT_FAMILY};
    font-size: 8pt;
    font-weight: 700;
    background-color: #FFFFFF;
}}
QLabel[role="warningBanner"] {{
    background-color: {CAUTION_BG};
    color: {CAUTION_TEXT};
    border: 1px solid {CAUTION_BORDER};
    padding: 5px 8px;
    font-family: {MONO_FONT_FAMILY};
    font-weight: 700;
}}
QLabel[role="safetyStrip"] {{
    color: {TEXT_SECONDARY};
    font-family: {MONO_FONT_FAMILY};
    font-size: 8pt;
    padding: 3px 5px;
}}
QLabel[role="errorBanner"] {{
    background-color: {CRITICAL_BG};
    color: {CRITICAL_TEXT};
    border: 1px solid #EF4444;
    padding: 4px 8px;
    font-family: {MONO_FONT_FAMILY};
}}
QListWidget, QTreeWidget {{
    background-color: #FFFFFF;
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    outline: none;
    font-size: 8.5pt;
}}
QListWidget::item, QTreeWidget::item {{
    padding: 3px 4px;
}}
QListWidget::item:selected, QTreeWidget::item:selected {{
    background-color: #DCE7F7;
    color: #0F172A;
}}
QTabWidget::pane {{
    border: 1px solid {BORDER};
    background-color: #FFFFFF;
    top: -1px;
}}
QTabBar::tab {{
    background-color: {BG_PANEL};
    color: {TEXT_SECONDARY};
    border: 1px solid {BORDER};
    border-bottom: none;
    padding: 3px 5px;
    margin-right: 1px;
    font-size: 7.5pt;
}}
QTabBar::tab:selected {{
    background-color: #FFFFFF;
    color: {TEXT_PRIMARY};
    font-weight: 700;
    border-top: 2px solid {ACCENT};
}}
QTabBar::tab:hover {{
    background-color: #F1F5F9;
}}
QPushButton {{
    background-color: #F8FAFC;
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 4px 9px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #E8F0FA;
    border-color: #7FA6D4;
}}
QPushButton:pressed {{
    background-color: #D6E4F5;
}}
QPushButton:disabled {{
    color: #94A3B8;
    background-color: #F1F5F9;
    border-color: #D8E0EA;
}}
QPushButton[accent="true"] {{
    background-color: #E3EEFA;
    border-color: #5B8FC9;
    color: #0F3E75;
}}
QPushButton[danger="true"] {{
    background-color: #FDECEC;
    border-color: #E08A8A;
    color: {CRITICAL_TEXT};
}}
QPushButton[success="true"] {{
    background-color: #E8F5E9;
    border-color: #81C784;
    color: #1B5E20;
}}
QPushButton[inject="true"] {{
    background-color: #EEF4FB;
    border: 1px solid {ACCENT};
    color: #0F4C97;
    font-weight: 700;
}}
QPushButton[inject="true"]:hover {{
    background-color: #DCE8F8;
}}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background-color: #FFFFFF;
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 3px 6px;
    min-height: 17px;
    selection-background-color: #DCE7F7;
    selection-color: #0F172A;
}}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: #7FA6D4;
}}
QSpinBox, QDoubleSpinBox {{
    padding-right: 18px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 17px;
    border-left: 1px solid #CBD5E1;
    border-bottom: 1px solid #CBD5E1;
    border-top-right-radius: 2px;
    background-color: #F8FAFC;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 17px;
    border-left: 1px solid #CBD5E1;
    border-bottom-right-radius: 2px;
    background-color: #F8FAFC;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: #DCE8F8;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url({spin_up_url});
    width: 8px;
    height: 5px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url({spin_down_url});
    width: 8px;
    height: 5px;
}}
QComboBox::drop-down {{
    border: none;
    width: 16px;
}}
QComboBox QAbstractItemView {{
    background-color: #FFFFFF;
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    selection-background-color: #DCE7F7;
    selection-color: #0F172A;
    outline: none;
}}
QCheckBox {{
    color: {TEXT_PRIMARY};
    spacing: 5px;
    background: transparent;
}}
QCheckBox::indicator {{
    width: 13px;
    height: 13px;
    border: 1px solid #94A3B8;
    background-color: #FFFFFF;
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
}}
QTableWidget, QTableView {{
    background-color: {ROW_ALT_A};
    alternate-background-color: {ROW_ALT_B};
    color: {TEXT_PRIMARY};
    gridline-color: {GRIDLINE};
    border: 1px solid {BORDER};
    selection-background-color: #DCE7F7;
    selection-color: #0F172A;
    font-family: {MONO_FONT_FAMILY};
    font-size: 8.5pt;
}}
QTableWidget::item, QTableView::item {{
    padding: 2px 5px;
}}
QHeaderView::section {{
    background-color: {SECTION_BG};
    color: {TEXT_PRIMARY};
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid {BORDER};
    padding: 4px 6px;
    font-weight: 700;
    font-size: 9pt;
    font-family: {UI_FONT_FAMILY};
}}
QPlainTextEdit, QTextEdit {{
    background-color: #FFFFFF;
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    font-family: {MONO_FONT_FAMILY};
    font-size: 8pt;
    selection-background-color: #DCE7F7;
}}
QGroupBox {{
    background-color: #FFFFFF;
    border: 1px solid {BORDER};
    margin-top: 9px;
    padding-top: 12px;
    font-weight: 700;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
    color: {TEXT_PRIMARY};
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {BORDER};
    border-radius: 1px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 1px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 1px solid {ACCENT};
    width: 10px;
    margin: -4px 0;
    border-radius: 5px;
}}
QScrollBar:vertical {{
    background: #F1F5F9;
    width: 11px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: #B8C4D4;
    min-height: 22px;
    border-radius: 3px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: #F1F5F9;
    height: 11px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: #B8C4D4;
    min-width: 22px;
    border-radius: 3px;
}}
QSplitter::handle {{
    background-color: #CBD5E1;
    border: 1px solid #CBD5E1;
}}
QSplitter::handle:horizontal {{
    width: 3px;
}}
QSplitter::handle:vertical {{
    height: 3px;
}}
QFrame#ScenarioCard {{
    background-color: #FFFFFF;
    border: 1px solid #D8E0EA;
    border-radius: 2px;
}}
QFrame#PlotLegendBar {{
    background-color: #FFFFFF;
}}
QGraphicsView#EngineeringPlotWidget {{
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
}}
QToolTip {{
    background-color: #FFFFFF;
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    padding: 3px;
}}
"""
