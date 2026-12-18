"""Screen 1 — Executive Overview & Digital Twin Command Center."""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from gridmind.desktop.screens.base import BaseScreen
from gridmind.desktop.theme import (
    ACCENT,
    ENERGIZED_NORMAL,
    FAULT_CRITICAL,
    TEXT_SECONDARY,
    WARNING_RANGE_A,
    mono_font,
    severity_color,
)
from gridmind.desktop.widgets import (
    KpiCard,
    color_for_health,
    configure_table,
    format_timestamp,
    make_plot,
    set_table_rows,
)
from gridmind.desktop.worker import DesktopStateBundle, SimulationEngineBridge
from gridmind.schemas import CROSS_MODULE_LOOP_CODES


class OverviewScreen(BaseScreen):
    """8 executive KPI cards, 5-module grid, loop chart, events and guardrails."""

    def __init__(
        self, engine: SimulationEngineBridge, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.last_bundle: DesktopStateBundle | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.content_scroll = QScrollArea()
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.content_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.content_widget = QWidget()
        layout = QVBoxLayout(self.content_widget)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        self.content_scroll.setWidget(self.content_widget)
        outer.addWidget(self.content_scroll)

        header = QHBoxLayout()
        title = QLabel("Overview — Executive Digital Twin Command Center")
        title.setProperty("role", "title")
        header.addWidget(title)
        header.addStretch(1)
        self.telemetry_badge = QLabel(
            "REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN"
        )
        self.telemetry_badge.setProperty("role", "mono")
        self.telemetry_badge.setStyleSheet(
            f"color: {ACCENT}; font-weight: 700;"
        )
        header.addWidget(self.telemetry_badge)
        layout.addLayout(header)

        # ---------------------------- KPI grid ----------------------------- #
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(6)
        self.kpi_cards: dict[str, KpiCard] = {
            "health": KpiCard(
                "Platform Health Score",
                unit="/100",
                subtitle="Weighted M1-M5 composite",
            ),
            "substations": KpiCard("Substations", subtitle="Simulated source substations"),
            "feeders": KpiCard("Distribution Feeders", subtitle="Active feeder models"),
            "transformers": KpiCard("Monitored Transformers", subtitle="OpenDSS feeder fleet"),
            "consumers": KpiCard("Connected Consumers", subtitle="Simulated load points"),
            "demand": KpiCard("Electrical Demand", unit="kW", subtitle="Total connected load"),
            "generation": KpiCard("Total Generation", unit="kW", subtitle="Import + DER + storage"),
            "renewable": KpiCard("Renewable Generation", unit="kW", subtitle="PV + Wind dispatch"),
            "battery_capacity": KpiCard(
                "Battery Capacity", unit="kWh", subtitle="Installed BESS energy"
            ),
            "battery_energy": KpiCard(
                "Battery Energy", unit="kWh", subtitle="Available stored energy"
            ),
            "anomalies": KpiCard("Active Anomalies", subtitle="WARNING / CRITICAL / OFFLINE"),
            "critical_alerts": KpiCard("Critical Alerts", subtitle="Unresolved CRITICAL alerts"),
            "loading": KpiCard(
                "Network Loading",
                unit="%",
                subtitle="Peak branch / transformer loading",
            ),
            "faults": KpiCard("Active Faults", subtitle="FLISR advisory only"),
            "suspicious": KpiCard("Suspicious Discrepancies", subtitle="Audit-only NTL cases"),
            "losses": KpiCard("AT&C / Suspected NTL", unit="%", subtitle="RDSS energy accounting"),
        }
        order = (
            "health",
            "substations",
            "feeders",
            "transformers",
            "consumers",
            "demand",
            "generation",
            "renewable",
            "battery_capacity",
            "battery_energy",
            "anomalies",
            "critical_alerts",
            "loading",
            "faults",
            "suspicious",
            "losses",
        )
        for index, key in enumerate(order):
            kpi_grid.addWidget(self.kpi_cards[key], index // 4, index % 4)
        layout.addLayout(kpi_grid)

        # -------------------- modules + loops row -------------------------- #
        middle = QHBoxLayout()
        middle.setSpacing(10)
        module_box = QGroupBox("5-Module Live Status Grid")
        module_box.setFixedHeight(188)
        module_layout = QVBoxLayout(module_box)
        module_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.module_table = QTableWidget()
        configure_table(
            self.module_table,
            ["Module", "Score", "Key Live Metric", "Status"],
        )
        self.module_table.setFixedHeight(150)
        self.module_table.verticalHeader().setDefaultSectionSize(23)
        self.module_table.setWordWrap(False)
        self.module_table.setStyleSheet(
            "QTableWidget { background-color: #FFFFFF; "
            "alternate-background-color: #F8FAFC; gridline-color: #E2E8F0; "
            "font-size: 7.5pt; }"
        )
        self.module_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        module_layout.addWidget(self.module_table)
        middle.addWidget(module_box, 3)

        loops_box = QGroupBox("Cross-Module Feedback Loops")
        loops_box.setFixedHeight(188)
        loops_layout = QVBoxLayout(loops_box)
        self.loops_plot = make_plot(
            left_label="Directives",
            bottom_label="Closed-loop coupling",
            min_height=120,
        )
        loops_layout.addWidget(self.loops_plot)
        middle.addWidget(loops_box, 2)
        layout.addLayout(middle, 0)

        # --------------------- charts + critical assets -------------------- #
        analytics_row = QHBoxLayout()
        analytics_row.setSpacing(10)
        balance_box = QGroupBox("Generation vs Consumption — Timeline")
        balance_layout = QVBoxLayout(balance_box)
        self.balance_plot = make_plot(
            title="Generation vs Consumption (Simulated Telemetry)",
            left_label="Power (kW)",
            bottom_label="Simulation step",
            legend=True,
            min_height=180,
        )
        balance_layout.addWidget(self.balance_plot)
        analytics_row.addWidget(balance_box, 3)

        severity_box = QGroupBox("Alert Severity Distribution")
        severity_layout = QVBoxLayout(severity_box)
        self.severity_plot = make_plot(
            title="Alert Severity Distribution",
            left_label="Alerts",
            bottom_label="Severity",
            min_height=180,
        )
        severity_layout.addWidget(self.severity_plot)
        analytics_row.addWidget(severity_box, 2)
        layout.addLayout(analytics_row, 0)

        lower_row = QHBoxLayout()
        lower_row.setSpacing(10)
        events_box = QGroupBox("Recent Events Summary")
        events_layout = QVBoxLayout(events_box)
        self.events_table = QTableWidget()
        configure_table(
            self.events_table,
            ["Time", "Severity", "Module", "Asset", "Summary"],
        )
        self.events_table.setMinimumHeight(155)
        events_layout.addWidget(self.events_table)
        lower_row.addWidget(events_box, 3)

        critical_box = QGroupBox("Top Critical Assets")
        critical_layout = QVBoxLayout(critical_box)
        self.critical_assets_table = QTableWidget()
        configure_table(
            self.critical_assets_table,
            ["Asset", "Type", "Health", "Loading %", "Hot-Spot °C", "Risk"],
        )
        self.critical_assets_table.setMinimumHeight(155)
        critical_layout.addWidget(self.critical_assets_table)
        lower_row.addWidget(critical_box, 2)
        layout.addLayout(lower_row, 0)

        # ------------------------- safety guardrails ----------------------- #
        self.safety_strip = QFrame()
        self.safety_strip.setObjectName("SafetyStrip")
        safety_layout = QHBoxLayout(self.safety_strip)
        safety_layout.setContentsMargins(10, 6, 10, 6)
        self.safety_label = QLabel(
            "SAFETY GUARDRAILS · REAL-TIME SIMULATED TELEMETRY · "
            "FLISR: OPERATOR APPROVAL REQUIRED (requires_operator_approval=True) · "
            "NTL: AUTO-DISCONNECT DISABLED (auto_disconnect=False) · "
            "GENERIC_OPEN_API_EMULATION · proprietary_sdk_used=False · "
            "Decision support only — software-only digital twin"
        )
        self.safety_label.setProperty("role", "safetyStrip")
        self.safety_label.setFont(mono_font(8))
        self.safety_label.setWordWrap(True)
        safety_layout.addWidget(self.safety_label)
        layout.addWidget(self.safety_strip)

    # ------------------------------ update -------------------------------- #
    def update_bundle(self, bundle: DesktopStateBundle) -> None:
        """Refresh every overview widget from one engine state bundle."""
        self.last_bundle = bundle
        replay = bundle.replay_entry
        topology = bundle.topology
        unified = bundle.unified

        health = (
            float(replay.platform_health_score)
            if replay is not None
            else float(unified.platform_health_score)
        )
        self.kpi_cards["health"].set_value(
            f"{health:.2f}",
            subtitle=f"{unified.platform_status} · step {bundle.simulation.current_step}",
            color=color_for_health(health),
        )
        self.kpi_cards["transformers"].set_value(
            str(topology.monitored_transformers),
            subtitle=f"{len(topology.nodes)} nodes / {len(topology.edges)} edges",
            color=ENERGIZED_NORMAL,
        )
        self.kpi_cards["anomalies"].set_value(
            str(topology.active_anomalies),
            subtitle="Node status anomalies",
            color=WARNING_RANGE_A if topology.active_anomalies else ENERGIZED_NORMAL,
        )
        self.kpi_cards["loading"].set_value(
            f"{topology.current_network_loading_pct:.1f}",
            subtitle="Peak network loading",
            color=(
                FAULT_CRITICAL
                if topology.current_network_loading_pct >= 100.0
                else WARNING_RANGE_A
                if topology.current_network_loading_pct >= 85.0
                else ENERGIZED_NORMAL
            ),
        )
        renewable = (
            float(replay.pv_generation_kw) + float(replay.wind_generation_kw)
            if replay is not None
            else float(topology.renewable_generation_kw)
        )
        self.kpi_cards["renewable"].set_value(
            f"{renewable:.1f}",
            subtitle="PV + wind output",
            color=ACCENT,
        )
        bess_soc = (
            float(replay.bess_soc_pct)
            if replay is not None
            else float(topology.bess_soc_pct)
        )
        faults = (
            (1 if replay.flisr_fault_detected else 0)
            if replay is not None
            else int(topology.active_faults)
        )
        self.kpi_cards["faults"].set_value(
            str(faults),
            subtitle="Advisory isolation / restoration",
            color=FAULT_CRITICAL if faults else ENERGIZED_NORMAL,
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
        self.kpi_cards["losses"].set_value(
            f"{atc:.2f} / {ntl:.2f}",
            subtitle="AT&C loss / suspected NTL",
            color=WARNING_RANGE_A if ntl > 2.0 else TEXT_SECONDARY,
        )
        nodes = list(topology.nodes)
        substation_count = sum(
            1 for node in nodes if node.asset_type == "SUBSTATION"
        )
        consumer_count = sum(
            1 for node in nodes if node.asset_type == "CONSUMER_LOAD"
        )
        transformer_count = sum(
            1 for node in nodes if node.asset_type == "TRANSFORMER"
        )
        total_demand_kw = 0.0
        bess_capacity_kwh = 0.0
        bess_energy_kwh = 0.0
        for node in nodes:
            details = node.inspector_details
            if node.asset_type == "CONSUMER_LOAD":
                total_demand_kw += self._as_float(details.get("actual_kw"), 0.0)
            elif node.asset_type == "BESS":
                capacity = self._as_float(
                    details.get("energy_kwh", details.get("capacity_kwh", 0.0)), 0.0
                )
                soc = self._as_float(details.get("soc_pct", bess_soc), bess_soc)
                bess_capacity_kwh += capacity
                bess_energy_kwh += capacity * max(0.0, min(100.0, soc)) / 100.0
        if total_demand_kw <= 0.0 and replay is not None:
            total_demand_kw = float(replay.load_kw)
        elif total_demand_kw <= 0.0 and bundle.history:
            total_demand_kw = float(bundle.history[-1].load_kw)
        total_generation_kw = renewable
        if bundle.latest_output is not None and bundle.latest_output.dispatch_plan is not None:
            plan = bundle.latest_output.dispatch_plan
            total_generation_kw += max(0.0, float(plan.expected_peak_reduction_pct))
        if bundle.latest_output is not None and bundle.history:
            total_generation_kw = max(
                renewable, float(bundle.history[-1].substation_import_kw)
            )
        critical_alert_count = sum(
            1 for alert in bundle.alerts if alert.severity.value == "CRITICAL"
        )
        suspicious_count = len(bundle.ntl_cases.cases)
        renewable_available = max(
            float(bundle.microgrid_status.pv_available_kw)
            + float(bundle.microgrid_status.wind_available_kw),
            0.0,
        )
        renewable_util_pct = (
            renewable / renewable_available * 100.0
            if renewable_available > 0.0
            else float(bundle.microgrid_status.renewable_self_consumption_pct)
        )
        self.kpi_cards["substations"].set_value(
            str(substation_count), subtitle="Utility source substations",
            color=ENERGIZED_NORMAL,
        )
        self.kpi_cards["feeders"].set_value(
            "1" if topology.feeder_id else "0",
            subtitle=f"IEEE {topology.feeder_id.replace('ieee', '')}-Node model",
            color=ACCENT,
        )
        self.kpi_cards["transformers"].set_value(
            str(max(transformer_count, int(topology.monitored_transformers))),
            subtitle=f"{len(topology.nodes)} nodes / {len(topology.edges)} edges",
            color=ENERGIZED_NORMAL,
        )
        self.kpi_cards["consumers"].set_value(
            str(consumer_count), subtitle="Residential / commercial / industrial",
            color=ENERGIZED_NORMAL,
        )
        self.kpi_cards["demand"].set_value(
            f"{total_demand_kw:,.1f}",
            subtitle="Sum of connected load demand",
            color=ACCENT,
        )
        self.kpi_cards["generation"].set_value(
            f"{total_generation_kw:,.1f}",
            subtitle="Substation import + PV/wind + BESS",
            color=ACCENT,
        )
        self.kpi_cards["battery_capacity"].set_value(
            f"{bess_capacity_kwh:,.0f}",
            subtitle="Installed BESS energy capacity",
            color=ACCENT,
        )
        self.kpi_cards["battery_energy"].set_value(
            f"{bess_energy_kwh:,.1f}",
            subtitle=f"Available stored energy · SoC {bess_soc:.1f}%",
            color=ENERGIZED_NORMAL if bess_soc >= 25.0 else WARNING_RANGE_A,
        )
        self.kpi_cards["critical_alerts"].set_value(
            str(critical_alert_count),
            subtitle=f"{len(bundle.alerts)} total alerts",
            color=FAULT_CRITICAL if critical_alert_count else ENERGIZED_NORMAL,
        )
        self.kpi_cards["suspicious"].set_value(
            str(suspicious_count),
            subtitle=f"Audit-only · renewable util {renewable_util_pct:.1f}%",
            color=WARNING_RANGE_A if suspicious_count else ENERGIZED_NORMAL,
        )

        # 5-module table.
        module_rows: list[list[object]] = []
        for module in ("M1", "M2", "M3", "M4", "M5"):
            summary = unified.module_summaries.get(module, {})
            score = self._as_float(summary.get("module_score", 0.0), 0.0)
            key_metric, status = self._module_summary_text(module, summary)
            module_rows.append(
                [module, f"{score:.2f}", key_metric, status]
            )
        set_table_rows(self.module_table, module_rows)
        self.module_table.resizeColumnsToContents()
        self.module_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.module_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.module_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.module_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        for row in range(self.module_table.rowCount()):
            self.module_table.setRowHeight(row, 23)

        # Feedback loops chart.
        counts = {str(code): 0 for code in CROSS_MODULE_LOOP_CODES}
        for directive in bundle.directives:
            counts[str(directive.loop_code)] = (
                counts.get(str(directive.loop_code), 0) + 1
            )
        plot_item = self.loops_plot.getPlotItem()
        plot_item.clear()
        codes = [str(code) for code in CROSS_MODULE_LOOP_CODES]
        xs = list(range(len(codes)))
        heights = [float(counts.get(code, 0)) for code in codes]
        colors = [
            ENERGIZED_NORMAL
            if height > 0.0
            else "#33465C"
            for height in heights
        ]
        bar = pg.BarGraphItem(
            x=xs,
            height=heights,
            width=0.62,
            brushes=colors,
            pen=None,
        )
        plot_item.addItem(bar)
        short_labels = [
            "M1→M3",
            "M4→M3",
            "M4→M1",
            "M4→M5",
            "M2→M3",
            "M2→M1",
            "M3→M5",
        ]
        plot_item.getAxis("bottom").setTicks(
            [[(index, short_labels[index]) for index in xs]]
        )
        plot_item.getAxis("bottom").setStyle(tickFont=mono_font(6))
        max_height = max(heights) if heights else 1.0
        plot_item.setYRange(0.0, max(1.0, max_height * 1.25))
        self.loops_plot.setTitle(
            f"Latest-step directives: {len(bundle.directives)} · "
            f"active loops: {len(unified.active_feedback_loops)}",
            color=TEXT_SECONDARY,
            size="8pt",
        )

        # Recent events.
        alerts = sorted(
            bundle.alerts,
            key=lambda item: item.timestamp_utc,
            reverse=True,
        )[:20]
        if alerts:
            event_rows: list[list[object]] = [
                [
                    format_timestamp(alert.timestamp_utc),
                    alert.severity.value,
                    alert.source_module.value,
                    alert.asset_id,
                    alert.summary,
                ]
                for alert in alerts
            ]
        else:
            event_rows = [
                [
                    "--:--:--",
                    "INFO",
                    "SYSTEM",
                    bundle.feeder_id,
                    "No alerts recorded — nominal simulated grid state",
                ]
            ]
        set_table_rows(
            self.events_table,
            event_rows,
            colors={1: severity_color(alerts[0].severity.value)} if alerts else None,
        )
        self.events_table.resizeColumnsToContents()
        self.events_table.horizontalHeader().setStretchLastSection(True)
        self.events_table.setProperty("rowCount", len(event_rows))

        # Generation vs consumption trend and alert severity distribution.
        balance_item = self.balance_plot.getPlotItem()
        balance_item.clear()
        history = list(bundle.history)
        if history:
            steps = [float(entry.sim_step) for entry in history]
            balance_item.plot(
                steps,
                [float(entry.substation_import_kw) for entry in history],
                pen=pg.mkPen(ACCENT, width=1.8),
                name="Substation import kW",
            )
            balance_item.plot(
                steps,
                [float(entry.load_kw) for entry in history],
                pen=pg.mkPen(FAULT_CRITICAL, width=1.8),
                name="Load demand kW",
            )
            balance_item.plot(
                steps,
                [
                    float(entry.pv_generation_kw) + float(entry.wind_generation_kw)
                    for entry in history
                ],
                pen=pg.mkPen(ENERGIZED_NORMAL, width=1.8),
                name="Renewable kW",
            )
        elif replay is not None:
            balance_item.plot(
                [float(replay.sim_step)],
                [float(replay.substation_import_kw)],
                pen=pg.mkPen(ACCENT, width=1.8),
                name="Substation import kW",
            )
            balance_item.plot(
                [float(replay.sim_step)],
                [float(replay.load_kw)],
                pen=pg.mkPen(FAULT_CRITICAL, width=1.8),
                name="Load demand kW",
            )
        self.balance_plot.refresh_legend_from_plot()
        severity_item = self.severity_plot.getPlotItem()
        severity_item.clear()
        severities = ("INFO", "WARNING", "HIGH", "CRITICAL")
        severity_counts = [
            sum(1 for alert in bundle.alerts if alert.severity.value == sev)
            for sev in severities
        ]
        bars = pg.BarGraphItem(
            x=list(range(len(severities))),
            height=[float(value) for value in severity_counts],
            width=0.62,
            brushes=[severity_color(sev) for sev in severities],
            pen=None,
        )
        severity_item.addItem(bars)
        severity_item.getAxis("bottom").setTicks(
            [[(index, sev) for index, sev in enumerate(severities)]]
        )
        severity_item.getAxis("bottom").setStyle(tickFont=mono_font(6))
        severity_item.setYRange(
            0.0, float(max(severity_counts) + 1 if severity_counts else 1)
        )

        # Top critical assets from M1 fleet.
        fleet_assets = list(bundle.fleet.assets) if bundle.fleet is not None else []
        ranked = sorted(
            fleet_assets,
            key=lambda item: (item.health_index, -item.load_factor_k, item.asset_id),
        )[:8]
        if ranked:
            set_table_rows(
                self.critical_assets_table,
                [
                    [
                        risk.asset_id,
                        "Transformer",
                        f"{risk.health_index:.1f}",
                        f"{risk.load_factor_k * 100.0:.1f}",
                        f"{risk.hot_spot_c:.1f}",
                        risk.risk_level.value,
                    ]
                    for risk in ranked
                ],
            )
        else:
            set_table_rows(
                self.critical_assets_table,
                [["—", "—", "—", "—", "—", "NORMAL"]],
            )
        self.critical_assets_table.resizeColumnsToContents()
        self.critical_assets_table.horizontalHeader().setStretchLastSection(True)

    @staticmethod
    def _as_float(value: object, default: float) -> float:
        if isinstance(value, bool):
            return default
        if isinstance(value, (int, float)):
            return float(value)
        return default

    def _module_summary_text(
        self, module: str, summary: dict[str, object]
    ) -> tuple[str, str]:
        if module == "M1":
            hot = self._as_float(summary.get("worst_hot_spot_c", 0.0), 0.0)
            risk = str(summary.get("worst_risk_level", "NORMAL"))
            return f"hot-spot {hot:.1f} °C · risk {risk}", risk
        if module == "M2":
            detected = bool(summary.get("fault_detected", False))
            if detected:
                section = str(summary.get("suspected_section", ""))
                return (
                    f"{summary.get('fault_type', 'NONE')} @ {section} · "
                    f"restored {self._as_float(summary.get('restored_kw', 0.0), 0.0):.0f} kW",
                    "AWAITING_APPROVAL",
                )
            return "No fault · radiality/powerflow verified", "NORMAL"
        if module == "M3":
            condition = str(
                summary.get("operating_condition", "NORMAL_GRID_CONNECTED")
            )
            savings = self._as_float(summary.get("cumulative_savings_usd", 0.0), 0.0)
            return (
                f"{condition} · savings ${savings:.2f} · "
                f"SoC {self._as_float(summary.get('bess_soc_pct', 0.0), 0.0):.1f}%",
                condition,
            )
        if module == "M4":
            mode = str(summary.get("anomaly_mode", "NORMAL_STATE"))
            obs = self._as_float(summary.get("direct_observability_pct", 0.0), 0.0)
            return f"{mode} · observability {obs:.1f}%", mode
        if module == "M5":
            atc = self._as_float(summary.get("atc_loss_pct", 0.0), 0.0)
            ntl = self._as_float(summary.get("suspected_ntl_pct", 0.0), 0.0)
            return (
                f"AT&C {atc:.2f}% · NTL {ntl:.2f}% · "
                f"cases {int(self._as_float(summary.get('open_audit_cases', 0.0), 0.0))}",
                "AUDIT_ONLY",
            )
        return "", "NORMAL"
