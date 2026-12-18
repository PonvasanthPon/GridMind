"""GRIDMIND Desktop entry point — native Qt 6 engineering workstation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from gridmind.desktop import __version__
from gridmind.desktop.main_window import GridMindMainWindow
from gridmind.desktop.theme import build_stylesheet, configure_pyqtgraph


def resolve_project_root() -> Path:
    """Return the runtime project root (PyInstaller bundle aware)."""
    frozen = bool(getattr(sys, "frozen", False))
    meipass = getattr(sys, "_MEIPASS", None)
    if frozen and isinstance(meipass, str) and meipass:
        return Path(meipass).resolve()
    return Path(__file__).resolve().parents[3]


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gridmind-desktop",
        description=(
            "GRIDMIND Desktop v6.0.0 — native Qt 6 (PySide6 + PyQtGraph) "
            "software-only distribution-grid digital twin workstation."
        ),
    )
    parser.add_argument(
        "--feeder",
        choices=("ieee13", "ieee123"),
        default="ieee13",
        help="Initial IEEE test feeder (default: ieee13).",
    )
    parser.add_argument(
        "--scenario",
        choices=("scenario_a", "scenario_b", "scenario_c"),
        default="scenario_a",
        help="Initial canonical scenario (default: scenario_a).",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Run the engine in synchronous direct-call mode (debug/CI).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"GRIDMIND Desktop {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Launch the native Qt 6 GRIDMIND Desktop workstation."""
    raw_args = list(sys.argv if argv is None else argv)
    parsed = build_argument_parser().parse_args(raw_args[1:])
    configure_pyqtgraph()
    existing = QApplication.instance()
    qt_app = existing if isinstance(existing, QApplication) else QApplication(raw_args)
    qt_app.setApplicationName("GRIDMIND Desktop")
    qt_app.setOrganizationName("GRIDMIND Engineering")
    qt_app.setApplicationVersion(__version__)
    qt_app.setStyleSheet(build_stylesheet())

    window = GridMindMainWindow(
        project_root=resolve_project_root(),
        sync_mode=bool(parsed.sync),
    )
    if parsed.feeder != "ieee13" or parsed.scenario != "scenario_a":
        window.engine.reset_simulation(parsed.feeder, parsed.scenario)
    window.show()
    return int(qt_app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
