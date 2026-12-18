"""Screen 2 — Interactive Digital Twin Single-Line Diagram."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.sld_view import SingleLineDiagramView
from gridmind.desktop.theme import TEXT_SECONDARY, mono_font
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge


class DigitalTwinScreen(BaseScreen):
    """Full-bleed vector SLD with overlay toggles and live telemetry header."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("Digital Twin — Interactive Electrical Single-Line Diagram")
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.header_label = QLabel("Feeder: — | Step: 0 | Nodes: 0 | Edges: 0")
        self.header_label.setProperty("role", "mono")
        self.header_label.setFont(mono_font(9))
        self.header_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        header.addWidget(self.header_label)
        layout.addLayout(header)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.voltage_checkbox = QCheckBox("Voltage Coloring")
        self.voltage_checkbox.setChecked(True)
        self.loading_checkbox = QCheckBox("Loading %")
        self.loading_checkbox.setChecked(True)
        self.fault_checkbox = QCheckBox("Fault & FLISR Path")
        self.fault_checkbox.setChecked(True)
        self.ntl_checkbox = QCheckBox("NTL Residual Zones")
        self.ntl_checkbox.setChecked(True)
        self.labels_checkbox = QCheckBox("Telemetry Labels")
        self.labels_checkbox.setChecked(True)
        for checkbox in (
            self.voltage_checkbox,
            self.loading_checkbox,
            self.fault_checkbox,
            self.ntl_checkbox,
            self.labels_checkbox,
        ):
            controls.addWidget(checkbox)
        controls.addStretch(1)

        self.fit_button = QPushButton("Fit to View")
        self.zoom_in_button = QPushButton("Zoom +")
        self.zoom_out_button = QPushButton("Zoom -")
        self.toggle_labels_button = QPushButton("Toggle Telemetry Labels")
        controls.addWidget(self.fit_button)
        controls.addWidget(self.zoom_in_button)
        controls.addWidget(self.zoom_out_button)
        controls.addWidget(self.toggle_labels_button)
        layout.addLayout(controls)

        self.sld_view = SingleLineDiagramView()
        layout.addWidget(self.sld_view, 1)

        self.voltage_checkbox.toggled.connect(
            lambda checked: self.sld_view.set_overlay_option(
                "voltage_coloring", checked
            )
        )
        self.loading_checkbox.toggled.connect(
            lambda checked: self.sld_view.set_overlay_option(
                "loading_labels", checked
            )
        )
        self.fault_checkbox.toggled.connect(
            lambda checked: self.sld_view.set_overlay_option(
                "fault_flisr_path", checked
            )
        )
        self.ntl_checkbox.toggled.connect(
            lambda checked: self.sld_view.set_overlay_option(
                "ntl_residual_zones", checked
            )
        )
        self.labels_checkbox.toggled.connect(self._on_labels_toggled)
        self.fit_button.clicked.connect(self.sld_view.fit_to_view)
        self.zoom_in_button.clicked.connect(self.sld_view.zoom_in)
        self.zoom_out_button.clicked.connect(self.sld_view.zoom_out)
        self.toggle_labels_button.clicked.connect(self._toggle_labels)

    def _on_labels_toggled(self, checked: bool) -> None:
        self.sld_view.set_overlay_option("show_labels", checked)

    def _toggle_labels(self) -> None:
        new_state = self.sld_view.toggle_telemetry_labels()
        self.labels_checkbox.blockSignals(True)
        self.labels_checkbox.setChecked(new_state)
        self.labels_checkbox.blockSignals(False)

    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Rebuild the vector SLD from the latest topology snapshot."""
        self.last_bundle = bundle
        topology = bundle.topology
        substation_kw: float | None = None
        if bundle.replay_entry is not None:
            substation_kw = float(bundle.replay_entry.substation_import_kw)
        elif bundle.history:
            substation_kw = float(bundle.history[-1].substation_import_kw)
        ntl_buses = {
            str(case.bus_id).lower()
            for case in bundle.ntl_cases.cases
            if case.bus_id and not case.status.value.startswith("CLEARED")
        }
        self.sld_view.set_topology(
            topology,
            substation_import_kw=substation_kw,
            ntl_buses=ntl_buses,
        )
        self.header_label.setText(
            f"Feeder: {topology.feeder_id.upper()} | "
            f"Step: {bundle.simulation.current_step}/{bundle.simulation.total_steps} | "
            f"Nodes: {len(topology.nodes)} | Edges: {len(topology.edges)} | "
            f"Transformers: {topology.monitored_transformers} | "
            f"Health: {topology.platform_health_score:.2f} | "
            "REAL-TIME SIMULATED TELEMETRY"
        )
