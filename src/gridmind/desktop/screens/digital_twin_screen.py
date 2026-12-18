"""Screen 2 — Interactive Digital Twin Single-Line Diagram."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.sld_view import SingleLineDiagramView
from gridmind.desktop.theme import (
    ACCENT,
    ENERGIZED_NORMAL,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
)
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
        title = QLabel("Digital Twin — Electrical Single-Line Diagram")
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.header_label = QLabel("IEEE 13 · Step 0/96 · 0 Nodes · 0 Edges")
        self.header_label.setProperty("role", "mono")
        self.header_label.setFont(mono_font(9, bold=True))
        self.header_label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        self.header_label.setMinimumWidth(0)
        self.header_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.header_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        header.addWidget(self.header_label, 1)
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
        layout.addLayout(controls)

        button_row = QHBoxLayout()
        button_row.setSpacing(6)
        self.fit_button = QPushButton("Fit to View")
        self.zoom_in_button = QPushButton("Zoom +")
        self.zoom_out_button = QPushButton("Zoom -")
        self.toggle_labels_button = QPushButton("Toggle Telemetry Labels")
        button_row.addStretch(1)
        button_row.addWidget(self.fit_button)
        button_row.addWidget(self.zoom_in_button)
        button_row.addWidget(self.zoom_out_button)
        button_row.addWidget(self.toggle_labels_button)
        layout.addLayout(button_row)

        self.kpi_strip = QFrame()
        self.kpi_strip.setObjectName("Card")
        kpi_layout = QHBoxLayout(self.kpi_strip)
        kpi_layout.setContentsMargins(8, 3, 8, 3)
        kpi_layout.setSpacing(10)
        self.kpi_strip_values: dict[str, QLabel] = {}
        for key, metric_title in (
            ("health", "Health"),
            ("substation_kw", "Substation kW"),
            ("peak_loading", "Peak Loading"),
            ("hot_spot", "Hot-Spot °C"),
            ("renewables", "Renewables kW"),
            ("bess_soc", "BESS SoC %"),
            ("active_faults", "Active Faults"),
            ("losses", "AT&C / NTL %"),
        ):
            box = QVBoxLayout()
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(0)
            title_label = QLabel(metric_title.upper())
            title_label.setProperty("role", "cardTitle")
            title_label.setFont(mono_font(7, bold=True))
            value_label = QLabel("—")
            value_label.setProperty("role", "mono")
            value_label.setFont(mono_font(9, bold=True))
            box.addWidget(title_label)
            box.addWidget(value_label)
            kpi_layout.addLayout(box, 1)
            self.kpi_strip_values[key] = value_label
        layout.addWidget(self.kpi_strip)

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
        replay = bundle.replay_entry
        latest_entry = replay if replay is not None else (
            bundle.history[-1] if bundle.history else None
        )
        feeder_label = (
            "IEEE 123" if topology.feeder_id == "ieee123" else "IEEE 13"
        )
        self.header_label.setText(
            f"{feeder_label} · Step {bundle.simulation.current_step}/"
            f"{bundle.simulation.total_steps} · {len(topology.nodes)} Nodes · "
            f"{len(topology.edges)} Edges · {topology.monitored_transformers} Xfmrs · "
            f"Health {topology.platform_health_score:.2f}"
        )
        health = (
            float(replay.platform_health_score)
            if replay is not None
            else float(bundle.unified.platform_health_score)
        )
        peak_loading = float(topology.current_network_loading_pct)
        hot_spot: float | None = None
        if bundle.fleet is not None and bundle.fleet.assets:
            hot_spot = max(
                float(item.hot_spot_c) for item in bundle.fleet.assets
            )
        elif bundle.latest_output is not None and bundle.latest_output.transformer_risks:
            hot_spot = max(
                float(item.hot_spot_c)
                for item in bundle.latest_output.transformer_risks
            )
        if hot_spot is None and latest_entry is not None:
            hot_spot = float(latest_entry.transformer_hot_spot_c)
        renewables = (
            float(replay.pv_generation_kw) + float(replay.wind_generation_kw)
            if replay is not None
            else float(topology.renewable_generation_kw)
        )
        bess_soc = (
            float(replay.bess_soc_pct)
            if replay is not None
            else float(topology.bess_soc_pct)
        )
        active_faults = (
            (1 if replay.flisr_fault_detected else 0)
            if replay is not None
            else int(topology.active_faults)
        )
        atc = (
            float(replay.atc_loss_pct)
            if replay is not None
            else float(topology.atc_loss_pct)
        )
        ntl = (
            float(replay.suspected_ntl_pct)
            if replay is not None
            else float(topology.suspected_ntl_pct)
        )
        values = {
            "health": (
                f"{health:.2f}",
                ENERGIZED_NORMAL if health >= 85.0 else WARNING_RANGE_A,
            ),
            "substation_kw": (
                f"{substation_kw:,.0f} kW" if substation_kw is not None else "—",
                ACCENT,
            ),
            "peak_loading": (
                f"{peak_loading:.1f}%",
                FAULT_CRITICAL
                if peak_loading >= 100.0
                else WARNING_RANGE_A
                if peak_loading >= 85.0
                else ENERGIZED_NORMAL,
            ),
            "hot_spot": (
                f"{hot_spot:.1f} °C" if hot_spot is not None else "—",
                FAULT_CRITICAL
                if hot_spot is not None and hot_spot >= 120.0
                else WARNING_RANGE_A
                if hot_spot is not None and hot_spot >= 100.0
                else ENERGIZED_NORMAL,
            ),
            "renewables": (f"{renewables:.1f} kW", ACCENT),
            "bess_soc": (
                f"{bess_soc:.1f}%",
                ENERGIZED_NORMAL if bess_soc >= 25.0 else WARNING_RANGE_A,
            ),
            "active_faults": (
                str(active_faults),
                FAULT_CRITICAL if active_faults else ENERGIZED_NORMAL,
            ),
            "losses": (
                f"{atc:.2f}/{ntl:.2f}%",
                WARNING_RANGE_A if ntl > 2.0 else TEXT_SECONDARY,
            ),
        }
        for key, (text, color) in values.items():
            label = self.kpi_strip_values[key]
            label.setText(text)
            label.setStyleSheet(f"color: {color};")
