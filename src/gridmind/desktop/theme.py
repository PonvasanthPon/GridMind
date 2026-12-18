"""Industrial dark ADMS / ETAP control-room theme for GRIDMIND Desktop.

Centralizes the palette, electrical energization / severity colors, Qt
stylesheets (QSS) and pyqtgraph dark defaults so every native Qt 6 screen
shares one crisp, high-contrast visual language.
"""

from __future__ import annotations

from typing import Final

import pyqtgraph as pg
from PySide6.QtGui import QColor, QFont

# ------------------------------- surfaces ---------------------------------- #
BG_MAIN: Final[str] = "#0B0F14"
BG_PANEL: Final[str] = "#121821"
BG_CARD: Final[str] = "#18212E"
BORDER: Final[str] = "#253244"
BG_CANVAS: Final[str] = "#06090D"
ROW_ALT_A: Final[str] = "#10161F"
ROW_ALT_B: Final[str] = "#141C27"

TEXT_PRIMARY: Final[str] = "#E6EDF7"
TEXT_SECONDARY: Final[str] = "#9FB0C7"
TEXT_MUTED: Final[str] = "#6B7D96"
ACCENT: Final[str] = "#29B6F6"

# -------------------- electrical energization / severity ------------------- #
ENERGIZED_NORMAL: Final[str] = "#00E676"
BACKUP_RESTORED_FEED: Final[str] = "#29B6F6"
BACKUP_RESTORED_ALT: Final[str] = "#BA68C8"
WARNING_RANGE_A: Final[str] = "#FFB300"
FAULT_CRITICAL: Final[str] = "#FF3D57"
DE_ENERGIZED_ISOLATED: Final[str] = "#546E7A"

UI_FONT_FAMILY: Final[str] = "Inter, Segoe UI, DejaVu Sans, sans-serif"
MONO_FONT_FAMILY: Final[str] = "JetBrains Mono, DejaVu Sans Mono, monospace"

_STATUS_COLORS: Final[dict[str, str]] = {
    "NORMAL": ENERGIZED_NORMAL,
    "ENERGIZED_NORMAL": ENERGIZED_NORMAL,
    "BACKUP_RESTORED": BACKUP_RESTORED_FEED,
    "WARNING": WARNING_RANGE_A,
    "RANGE_A_WARN": WARNING_RANGE_A,
    "CRITICAL": FAULT_CRITICAL,
    "FAULTED": FAULT_CRITICAL,
    "RANGE_B_VIOLATION": FAULT_CRITICAL,
    "OFFLINE": DE_ENERGIZED_ISOLATED,
    "DE_ENERGIZED": DE_ENERGIZED_ISOLATED,
}

_SEVERITY_COLORS: Final[dict[str, str]] = {
    "INFO": "#38BDF8",
    "LOW": "#38BDF8",
    "WARNING": WARNING_RANGE_A,
    "MEDIUM": WARNING_RANGE_A,
    "HIGH": "#FF8A3D",
    "CRITICAL": FAULT_CRITICAL,
}


def status_color(status: str) -> str:
    """Return the ADMS energization color for a node / ANSI status."""
    return _STATUS_COLORS.get(status.upper(), ENERGIZED_NORMAL)


def severity_color(severity: str) -> str:
    """Return the severity badge color for an alert / risk level."""
    return _SEVERITY_COLORS.get(severity.upper(), TEXT_SECONDARY)


def qcolor(hex_value: str, alpha: int = 255) -> QColor:
    """Build a QColor from a palette hex string with optional alpha."""
    color = QColor(hex_value)
    color.setAlpha(alpha)
    return color


def ui_font(size: int = 10, *, bold: bool = False) -> QFont:
    """Return the UI sans-serif font used across the workstation."""
    font = QFont("DejaVu Sans")
    font.setStyleHint(QFont.StyleHint.SansSerif)
    font.setPointSize(size)
    font.setBold(bold)
    return font


def mono_font(size: int = 10, *, bold: bool = False) -> QFont:
    """Return the strict monospace font used for live electrical readouts."""
    font = QFont("DejaVu Sans Mono")
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(size)
    font.setBold(bold)
    return font


def configure_pyqtgraph() -> None:
    """Apply the global dark pyqtgraph defaults (idempotent)."""
    pg.setConfigOptions(
        background=BG_MAIN,
        foreground="#C9D4E2",
        antialias=True,
    )


def build_stylesheet() -> str:
    """Return the complete dark industrial ADMS / ETAP Qt stylesheet."""
    return f"""
QMainWindow, QWidget {{
    background-color: {BG_MAIN};
    color: {TEXT_PRIMARY};
    font-family: {UI_FONT_FAMILY};
    font-size: 9.5pt;
}}
QMainWindow::separator {{
    background: {BORDER};
    width: 2px;
    height: 2px;
}}
QMenuBar {{
    background-color: {BG_PANEL};
    color: {TEXT_PRIMARY};
    border-bottom: 1px solid {BORDER};
    padding: 2px 6px;
}}
QMenuBar::item {{
    padding: 4px 10px;
    border-radius: 4px;
    background: transparent;
}}
QMenuBar::item:selected {{
    background-color: {BG_CARD};
    color: {ACCENT};
}}
QMenu {{
    background-color: {BG_PANEL};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 24px 6px 14px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {BG_CARD};
    color: {ACCENT};
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 4px 8px;
}}
QToolBar {{
    background-color: {BG_PANEL};
    border: none;
    border-bottom: 1px solid {BORDER};
    spacing: 6px;
    padding: 4px 8px;
}}
QToolBar QLabel {{
    background: transparent;
    color: {TEXT_SECONDARY};
    padding: 0px 4px;
}}
QStatusBar {{
    background-color: {BG_PANEL};
    color: {TEXT_SECONDARY};
    border-top: 1px solid {BORDER};
}}
QDockWidget {{
    color: {TEXT_PRIMARY};
    titlebar-close-icon: none;
    titlebar-normal-icon: none;
}}
QDockWidget::title {{
    background-color: {BG_PANEL};
    color: {TEXT_PRIMARY};
    padding: 6px 10px;
    border: 1px solid {BORDER};
    font-weight: 600;
    letter-spacing: 0.4px;
}}
QFrame#Panel, QFrame#Card, QFrame#AlarmBar, QFrame#SafetyStrip {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER};
    border-radius: 6px;
}}
QFrame#Sidebar {{
    background-color: {BG_PANEL};
    border-right: 1px solid {BORDER};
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
    font-size: 13pt;
    font-weight: 700;
    color: {TEXT_PRIMARY};
    letter-spacing: 0.4px;
}}
QLabel[role="subtitle"] {{
    color: {TEXT_SECONDARY};
    font-size: 9pt;
}}
QLabel[role="cardTitle"] {{
    color: {TEXT_SECONDARY};
    font-size: 8.5pt;
    font-weight: 600;
    letter-spacing: 0.5px;
    text-transform: uppercase;
}}
QLabel[role="mono"] {{
    font-family: {MONO_FONT_FAMILY};
    color: {TEXT_PRIMARY};
}}
QLabel[role="monoValue"] {{
    font-family: {MONO_FONT_FAMILY};
    font-size: 17pt;
    font-weight: 700;
    color: {TEXT_PRIMARY};
}}
QLabel[role="badge"] {{
    border-radius: 9px;
    padding: 3px 10px;
    font-family: {MONO_FONT_FAMILY};
    font-size: 8.5pt;
    font-weight: 700;
}}
QLabel[role="warningBanner"] {{
    background-color: #3A1B1F;
    color: #FFD7DE;
    border: 1px solid {FAULT_CRITICAL};
    border-radius: 5px;
    padding: 7px 10px;
    font-family: {MONO_FONT_FAMILY};
    font-weight: 700;
}}
QLabel[role="safetyStrip"] {{
    color: {TEXT_SECONDARY};
    font-family: {MONO_FONT_FAMILY};
    font-size: 8.5pt;
    padding: 4px 6px;
}}
QLabel[role="errorBanner"] {{
    background-color: #3A1B1F;
    color: #FFD7DE;
    border: 1px solid {FAULT_CRITICAL};
    border-radius: 4px;
    padding: 5px 10px;
    font-family: {MONO_FONT_FAMILY};
}}
QListWidget#NavList {{
    background-color: {BG_PANEL};
    border: none;
    outline: none;
    padding: 6px 4px;
}}
QListWidget#NavList::item {{
    padding: 10px 12px;
    margin: 2px 4px;
    border-radius: 5px;
    color: {TEXT_SECONDARY};
    border-left: 3px solid transparent;
}}
QListWidget#NavList::item:hover {{
    background-color: {BG_CARD};
    color: {TEXT_PRIMARY};
}}
QListWidget#NavList::item:selected {{
    background-color: {BG_CARD};
    color: {TEXT_PRIMARY};
    border-left: 3px solid {ACCENT};
    font-weight: 600;
}}
QPushButton {{
    background-color: {BG_CARD};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    border-radius: 5px;
    padding: 5px 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    border-color: {ACCENT};
    color: {ACCENT};
}}
QPushButton:pressed {{
    background-color: #0F2633;
}}
QPushButton:disabled {{
    color: {TEXT_MUTED};
    border-color: #1A2431;
    background-color: #111720;
}}
QPushButton[accent="true"] {{
    background-color: #0F2F3F;
    border-color: {ACCENT};
    color: #E6F7FF;
}}
QPushButton[danger="true"] {{
    background-color: #3A1B1F;
    border-color: {FAULT_CRITICAL};
    color: #FFD7DE;
}}
QPushButton[success="true"] {{
    background-color: #103226;
    border-color: {ENERGIZED_NORMAL};
    color: #D7FFE8;
}}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {BG_CARD};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 18px;
    selection-background-color: #0F2F3F;
}}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {ACCENT};
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background-color: {BG_PANEL};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    selection-background-color: {BG_CARD};
    selection-color: {ACCENT};
    outline: none;
}}
QCheckBox {{
    color: {TEXT_PRIMARY};
    spacing: 6px;
    background: transparent;
}}
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid {BORDER};
    border-radius: 3px;
    background-color: {BG_CARD};
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
}}
QTableWidget, QTableView {{
    background-color: {ROW_ALT_A};
    alternate-background-color: {ROW_ALT_B};
    color: {TEXT_PRIMARY};
    gridline-color: {BORDER};
    border: 1px solid {BORDER};
    border-radius: 4px;
    selection-background-color: #163A4D;
    selection-color: #FFFFFF;
    font-family: {MONO_FONT_FAMILY};
    font-size: 8.5pt;
}}
QTableWidget::item, QTableView::item {{
    padding: 3px 6px;
}}
QHeaderView::section {{
    background-color: {BG_PANEL};
    color: {TEXT_SECONDARY};
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid {BORDER};
    padding: 5px 6px;
    font-weight: 700;
    font-size: 8.5pt;
    font-family: {UI_FONT_FAMILY};
}}
QPlainTextEdit, QTextEdit {{
    background-color: {BG_CANVAS};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER};
    border-radius: 4px;
    font-family: {MONO_FONT_FAMILY};
    font-size: 8.5pt;
    selection-background-color: #163A4D;
}}
QGroupBox {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER};
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 14px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    color: {TEXT_SECONDARY};
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QSlider::groove:horizontal {{
    height: 5px;
    background: {BORDER};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {TEXT_PRIMARY};
    border: 1px solid {ACCENT};
    width: 12px;
    margin: -5px 0;
    border-radius: 6px;
}}
QScrollBar:vertical {{
    background: {BG_MAIN};
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    min-height: 24px;
    border-radius: 4px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: {BG_MAIN};
    height: 10px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {BORDER};
    min-width: 24px;
    border-radius: 4px;
}}
QSplitter::handle {{
    background-color: {BORDER};
}}
QToolTip {{
    background-color: {BG_CARD};
    color: {TEXT_PRIMARY};
    border: 1px solid {ACCENT};
    padding: 4px;
}}
"""
