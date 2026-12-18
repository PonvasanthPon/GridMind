"""Common base class for the nine state-driven Qt 6 engineering screens."""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from gridmind.desktop.worker import DesktopStateBundle


class BaseScreen(QWidget):
    """QWidget screen that renders one :class:`DesktopStateBundle`."""

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh screen widgets from the latest engine state bundle."""
        raise NotImplementedError
