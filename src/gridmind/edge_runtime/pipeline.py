"""Part C Stage 1 - unified 5-module GRIDMIND edge pipeline.

``GridMindEdgePipeline`` wires :class:`ScenarioRunner` telemetry through all
five Part B modules in canonical order::

    TelemetryFrame -> M4 (WLS state estimation)
                   -> M1 (transformer thermal intelligence)
                   -> M2 (fault detection / FLISR)
                   -> M3 (renewable EMS rolling-horizon MILP)
                   -> M5 (optional energy-balance / NTL audit)
                   -> DecisionFusionEngine (risk fusion + safety guardrails)
                   -> OfflineResilienceManager (SQLite WAL + FIFO outbox)

The pipeline is deliberately transport-agnostic: callers may drive it from a
live telemetry subscriber callback or replay stored frames directly.  It is the
reusable orchestration seam for Part C Stage 2's API adapter and Stage 3's
operational dashboard.
"""

import time
import uuid
from collections import deque
from pathlib import Path
from typing import Literal

from pydantic import Field

from gridmind.edge_runtime.decision_engine import (
    GRIDMIND_NAMESPACE_UUID,
    DecisionEngineConfig,
    DecisionFusionEngine,
    FusedDecisionSnapshot,
    deterministic_flisr_incident_id,
    load_decision_engine_config,
)
from gridmind.edge_runtime.offline_store import (
    CloudSyncSink,
    ConnectivityMode,
    OfflineEdgeStore,
    OfflineResilienceManager,
    SimulatedCloudSink,
    StepPersistenceResult,
)
from gridmind.edge_runtime.onnx_plugin_host import OnnxPluginHost
from gridmind.modules.energy_loss import (
    EnergyLossConfig,
    NtlCoordinator,
    build_inspection_case,
    load_energy_loss_config,
)
from gridmind.modules.fault_flisr import FlisrConfig, FlisrCoordinator, load_flisr_config
from gridmind.modules.renewable_ems import (
    MicrogridStatusSnapshot,
    RenewableEmsConfig,
    RenewableEmsCoordinator,
    load_renewable_ems_config,
)
from gridmind.modules.state_estimation import (
    GridMonitoringService,
    StateEstimationConfig,
    ThreePhaseNetworkModel,
    ThreePhaseWLSEstimator,
    load_state_estimation_config,
)
from gridmind.modules.transformer_intel import (
    TransformerIntelConfig,
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
)
from gridmind.schemas import (
    CrossModuleDirective,
    DerAccountingSync,
    DispatchPlanEvent,
    FlisrIncidentRecord,
    FlisrIncidentStatus,
    FlisrPlanEvent,
    GridAnomalyClassification,
    GridConstraintAudit,
    GridMindModel,
    MicrogridAdvisory,
    MicrogridAdvisorySyncStatus,
    NtlAuditEvent,
    NtlInspectionStatus,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
    UnifiedPlatformHealthSnapshot,
)
from gridmind.simulation import load_c5791_config
from gridmind.simulation.scenario_runner import ScenarioRunner


class EdgeStepOutput(GridMindModel):
    """Immutable output bundle for one fused edge pipeline step."""

    frame: TelemetryFrame
    state_estimate: StateEstimateResult
    transformer_risks: tuple[TransformerRiskEvent, ...]
    flisr_plan: FlisrPlanEvent
    dispatch_plan: DispatchPlanEvent
    ntl_audit: NtlAuditEvent | None = None
    decision: FusedDecisionSnapshot
    persistence: StepPersistenceResult
    pipeline_latency_ms: float = Field(ge=0.0)
    microgrid_advisories_queued: int = Field(default=0, ge=0)
    microgrid_advisories_duplicate: int = Field(default=0, ge=0)
    grid_audit: GridConstraintAudit | None = None
    grid_anomaly: GridAnomalyClassification | None = None
    cross_module_directives: tuple[CrossModuleDirective, ...] = ()
    unified_health: UnifiedPlatformHealthSnapshot | None = None


class GridMindEdgePipeline:
    """Unified 5-module inference, fusion and offline-persistence orchestrator."""

    def __init__(
        self,
        *,
        runner: ScenarioRunner,
        config: DecisionEngineConfig,
        plugin_host: OnnxPluginHost,
        estimator: ThreePhaseWLSEstimator,
        transformer_monitor: TransformerIntelligenceMonitor,
        flisr_coordinator: FlisrCoordinator,
        ems_coordinator: RenewableEmsCoordinator,
        ntl_coordinator: NtlCoordinator,
        fusion_engine: DecisionFusionEngine,
        store: OfflineEdgeStore,
        resilience: OfflineResilienceManager,
        ntl_window_steps: int,
        grid_monitor: GridMonitoringService | None = None,
        owns_store: bool = True,
    ) -> None:
        self._runner = runner
        self._config = config
        self._host = plugin_host
        self._estimator = estimator
        self._transformer_monitor = transformer_monitor
        self._flisr_coordinator = flisr_coordinator
        self._ems_coordinator = ems_coordinator
        self._ntl_coordinator = ntl_coordinator
        self._grid_monitor = (
            grid_monitor
            if grid_monitor is not None
            else GridMonitoringService(
                estimator.network,
                estimator.config,
                plugin_host,
            )
        )
        self._fusion_engine = fusion_engine
        self._store = store
        self._resilience = resilience
        self._owns_store = bool(owns_store)
        self._ntl_window_steps = max(2, ntl_window_steps)
        self._ntl_frames: deque[TelemetryFrame] = deque(maxlen=self._ntl_window_steps)
        self._ntl_bad_data_buses: deque[tuple[str, ...]] = deque(
            maxlen=self._ntl_window_steps
        )
        self._ntl_der_syncs: deque[DerAccountingSync] = deque(
            maxlen=self._ntl_window_steps
        )
        self._transformer_bus_map: dict[str, tuple[str, ...]] = (
            self._build_transformer_bus_map(runner)
        )
        self._active_flisr_incidents: set[tuple[str, str]] = set()
        self._flisr_incident_ids: set[str] = set()
        self._active_feedback_loops: set[str] = set()
        self._total_cross_module_directives = 0
        self._latest_cross_module_directives: tuple[CrossModuleDirective, ...] = ()
        self._latest_unified_health: UnifiedPlatformHealthSnapshot | None = None
        self._latest_grid_audit: GridConstraintAudit | None = None
        self._latest_grid_anomaly: GridAnomalyClassification | None = None
        self._closed = False

    @staticmethod
    def _build_transformer_bus_map(
        runner: ScenarioRunner,
    ) -> dict[str, tuple[str, ...]]:
        """Map transformer asset ids to their OpenDSS terminal buses."""
        mapping: dict[str, list[str]] = {}
        for edge in runner.engine.get_topology_edges():
            if edge.element_type != "transformer":
                continue
            asset_id = edge.element_name.split(".")[-1].strip().lower()
            buses = mapping.setdefault(asset_id, [])
            for bus in (edge.bus1, edge.bus2):
                cleaned = str(bus).strip().lower()
                if cleaned and cleaned not in buses:
                    buses.append(cleaned)
        return {
            asset_id: tuple(sorted(buses))
            for asset_id, buses in sorted(mapping.items())
        }

    @classmethod
    def from_scenario_runner(
        cls,
        runner: ScenarioRunner,
        db_path: Path | str,
        cloud_sink: CloudSyncSink | None = None,
        *,
        project_root: Path | None = None,
        decision_config: DecisionEngineConfig | None = None,
    ) -> "GridMindEdgePipeline":
        """Build a full 5-module edge pipeline bound to ``runner.engine``."""
        root = (
            project_root
            if project_root is not None
            else Path(__file__).resolve().parents[3]
        ).resolve()
        config = (
            decision_config
            if decision_config is not None
            else load_decision_engine_config(root / "configs" / "decision_engine.yaml")
        )
        host = OnnxPluginHost(require_checksum=True)

        flisr_config_rw = load_flisr_config(root / "configs" / "flisr.yaml")
        feeder_buses = {bus.lower() for bus in runner.engine.bus_names}
        valid_ties = [
            tie
            for tie in flisr_config_rw.tie_switches
            if tie.bus1.lower() in feeder_buses and tie.bus2.lower() in feeder_buses
        ]
        flisr_config: FlisrConfig = flisr_config_rw.model_copy(
            update={"tie_switches": valid_ties}
        )
        flisr_coordinator = FlisrCoordinator(
            runner.engine, flisr_config, plugin_host=host, project_root=root
        )

        est_config: StateEstimationConfig = load_state_estimation_config(
            root / "configs" / "state_estimation.yaml"
        )
        estimator = ThreePhaseWLSEstimator(
            ThreePhaseNetworkModel(runner.engine, flisr_coordinator.base_snapshot),
            est_config,
        )

        thermal_config = load_c5791_config(root / "configs" / "transformer_c5791.yaml")
        intel_config: TransformerIntelConfig = load_transformer_intel_config(
            root / "configs" / "transformer_intel.yaml"
        )
        transformer_monitor = TransformerIntelligenceMonitor(
            host, thermal_config, intel_config, project_root=root
        )

        ems_config: RenewableEmsConfig = load_renewable_ems_config(
            root / "configs" / "renewable_ems.yaml"
        )
        ems_coordinator = RenewableEmsCoordinator.from_base_snapshot(
            ems_config,
            root / runner.config.feeder_config_path,
            host,
            flisr_coordinator.base_snapshot,
            project_root=root,
        )

        loss_config: EnergyLossConfig = load_energy_loss_config(
            root / "configs" / "energy_loss.yaml"
        )
        account_base_kw = {
            name: float(kw)
            for name, (_bus, kw) in runner.engine.get_load_kw_by_name().items()
        }
        ntl_coordinator = NtlCoordinator(
            loss_config,
            host,
            account_base_kw=account_base_kw,
            project_root=root,
            topology_edges=runner.engine.get_topology_edges(),
            source_bus=runner.engine.source_bus,
        )

        grid_monitor = GridMonitoringService(
            estimator.network, est_config, host, project_root=root
        )
        fusion_engine = DecisionFusionEngine(config)
        store = OfflineEdgeStore(
            db_path,
            busy_timeout_ms=config.offline_sync.sqlite_busy_timeout_ms,
        )
        sink: CloudSyncSink = cloud_sink if cloud_sink is not None else SimulatedCloudSink()
        resilience = OfflineResilienceManager(store, sink, config.offline_sync)
        return cls(
            runner=runner,
            config=config,
            plugin_host=host,
            estimator=estimator,
            transformer_monitor=transformer_monitor,
            flisr_coordinator=flisr_coordinator,
            ems_coordinator=ems_coordinator,
            ntl_coordinator=ntl_coordinator,
            fusion_engine=fusion_engine,
            store=store,
            resilience=resilience,
            ntl_window_steps=loss_config.window_steps,
            grid_monitor=grid_monitor,
        )

    # ------------------------------ properties ------------------------------ #
    @property
    def runner(self) -> ScenarioRunner:
        return self._runner

    @property
    def config(self) -> DecisionEngineConfig:
        return self._config

    @property
    def host(self) -> OnnxPluginHost:
        return self._host

    @property
    def plugin_host(self) -> OnnxPluginHost:
        return self._host

    @property
    def estimator(self) -> ThreePhaseWLSEstimator:
        return self._estimator

    @property
    def transformer_monitor(self) -> TransformerIntelligenceMonitor:
        return self._transformer_monitor

    @property
    def flisr_coordinator(self) -> FlisrCoordinator:
        return self._flisr_coordinator

    @property
    def ems_coordinator(self) -> RenewableEmsCoordinator:
        return self._ems_coordinator

    @property
    def ntl_coordinator(self) -> NtlCoordinator:
        return self._ntl_coordinator

    @property
    def grid_monitor(self) -> GridMonitoringService:
        return self._grid_monitor

    @property
    def latest_grid_audit(self) -> GridConstraintAudit | None:
        return self._latest_grid_audit

    @property
    def latest_grid_anomaly(self) -> GridAnomalyClassification | None:
        return self._latest_grid_anomaly

    @property
    def latest_unified_health(self) -> UnifiedPlatformHealthSnapshot | None:
        return self._latest_unified_health

    @property
    def latest_cross_module_directives(self) -> tuple[CrossModuleDirective, ...]:
        return self._latest_cross_module_directives

    @property
    def active_feedback_loops(self) -> tuple[str, ...]:
        return tuple(sorted(self._active_feedback_loops))

    @property
    def total_cross_module_directives(self) -> int:
        return self._total_cross_module_directives

    @property
    def transformer_bus_map(self) -> dict[str, tuple[str, ...]]:
        return dict(self._transformer_bus_map)

    @property
    def decision_engine(self) -> DecisionFusionEngine:
        return self._fusion_engine

    @property
    def fusion_engine(self) -> DecisionFusionEngine:
        return self._fusion_engine

    @property
    def store(self) -> OfflineEdgeStore:
        return self._store

    @property
    def offline_store(self) -> OfflineEdgeStore:
        return self._store

    @property
    def resilience(self) -> OfflineResilienceManager:
        return self._resilience

    @staticmethod
    def _microgrid_advisory_id(
        feeder_id: str, sim_step: int, tag: str
    ) -> str:
        key = f"microgrid_advisory|{feeder_id}|{sim_step}|{tag}"
        return str(uuid.uuid5(GRIDMIND_NAMESPACE_UUID, key))

    def _queue_microgrid_advisories(
        self,
        frame: TelemetryFrame,
        snapshot: MicrogridStatusSnapshot,
    ) -> tuple[int, int]:
        """Buffer Ecrio-tagged microgrid advisories while the WAN link is down."""
        queued = 0
        duplicates = 0
        rec = (
            snapshot.active_recommendations[0]
            if snapshot.active_recommendations
            else "Continue local ONNX + HiGHS MILP dispatch with offline SoC reserve."
        )
        specs: tuple[tuple[Literal["iota-e", "iota-dm", "iota-dg"], str, str, str], ...] = (
            (
                "iota-e",
                "OFFLINE_FORECAST_DISPATCH_TELEMETRY",
                (
                    f"Local edge dispatch buffered: pv={snapshot.pv_dispatched_kw:.1f} kW, "
                    f"wind={snapshot.wind_dispatched_kw:.1f} kW, "
                    f"load={snapshot.total_load_kw:.1f} kW, "
                    f"bess={snapshot.bess_power_kw:.1f} kW, "
                    f"grid_import={snapshot.grid_import_kw:.1f} kW, "
                    f"milp={snapshot.milp_solve_ms:.2f} ms"
                ),
                "Deliver buffered iota-e ONNX/MILP telemetry when WAN reconnects.",
            ),
            (
                "iota-dm",
                snapshot.operating_condition,
                (
                    f"Microgrid {snapshot.operating_condition}: SoC "
                    f"{snapshot.bess_soc_pct:.1f}%, effective floor "
                    f"{snapshot.bess_soc_min_effective_pct:.1f}%, EFC "
                    f"{snapshot.bess_efc_cumulative:.4f}"
                ),
                rec,
            ),
            (
                "iota-dg",
                "AUTONOMOUS_OFFLINE_MODE",
                (
                    "LOCAL EDGE AUTONOMY ACTIVE - field HUD advisory queued; "
                    "no cloud dependency for dispatch"
                ),
                rec,
            ),
        )
        for tag, condition, message, recommendation in specs:
            advisory_id = self._microgrid_advisory_id(
                frame.feeder_id, frame.sim_step, tag
            )
            record = MicrogridAdvisory(
                advisory_id=advisory_id,
                idempotency_key=f"mgadvisory:{advisory_id}",
                feeder_id=frame.feeder_id,
                sim_step=frame.sim_step,
                timestamp_utc=frame.timestamp_utc,
                interface_tag=tag,
                condition=condition,
                message=message,
                recommendation=recommendation,
                sync_status=MicrogridAdvisorySyncStatus.PENDING,
            )
            if self._store.save_microgrid_advisory(record):
                queued += 1
            else:
                duplicates += 1
        return queued, duplicates

    # ------------------------------- processing ----------------------------- #
    def process_frame(
        self, frame: TelemetryFrame, *, run_ntl_audit: bool = False
    ) -> EdgeStepOutput:
        """Run M4 -> M1 -> M2 -> M3 -> (optional M5) -> fusion -> persistence."""
        started = time.perf_counter()
        snapshot = self._runner.last_snapshot
        ground_truth = (
            snapshot.bus_voltages_pu
            if snapshot is not None and snapshot.step_index == frame.sim_step
            else None
        )
        state_estimate = self._estimator.estimate(
            frame, ground_truth_voltages=ground_truth
        )
        state_estimate, grid_audit, grid_anomaly = self._grid_monitor.evaluate(
            frame, state_estimate, snapshot=snapshot
        )
        self._latest_grid_audit = grid_audit
        self._latest_grid_anomaly = grid_anomaly
        cross_context = self._fusion_engine.analyze_m4_feedback(
            frame,
            state_estimate=state_estimate,
            grid_audit=grid_audit,
            grid_anomaly=grid_anomaly,
            transformer_bus_map=self._transformer_bus_map,
        )
        transformer_risks = tuple(
            self._transformer_monitor.evaluate(
                frame,
                state_estimate,
                untrusted_sensor_assets=cross_context.m1_sensor_trust_assets,
            )
        )
        flisr_plan = self._flisr_coordinator.process(frame, state_estimate)
        if flisr_plan.fault_detected:
            section = flisr_plan.suspected_section or "unknown_section"
            incident_key = (section, flisr_plan.fault_type.value)
            if incident_key not in self._active_flisr_incidents:
                incident_id = deterministic_flisr_incident_id(
                    frame.feeder_id,
                    section,
                    flisr_plan.fault_type.value,
                    frame.sim_step,
                )
                self._store.save_flisr_incident(
                    FlisrIncidentRecord(
                        incident_id=incident_id,
                        feeder_id=frame.feeder_id,
                        detected_step=frame.sim_step,
                        timestamp_utc=frame.timestamp_utc,
                        status=FlisrIncidentStatus.AWAITING_APPROVAL,
                        plan=flisr_plan,
                        switching_authorized=False,
                    )
                )
                self._flisr_incident_ids.add(incident_id)
                self._active_flisr_incidents.add(incident_key)
        else:
            self._active_flisr_incidents.clear()
        cross_context = self._fusion_engine.plan_cross_module_steering(
            cross_context,
            frame=frame,
            state_estimate=state_estimate,
            transformer_risks=transformer_risks,
            flisr_plan=flisr_plan,
            grid_audit=grid_audit,
            grid_anomaly=grid_anomaly,
            meter_bus_by_id={
                meter_id: reading.bus_id
                for meter_id, reading in frame.smart_meters.items()
            },
        )
        offline_now = self._resilience.mode is ConnectivityMode.OFFLINE
        self._ems_coordinator.set_connectivity(cloud_connected=not offline_now)
        dispatch_plan = self._ems_coordinator.process(
            frame,
            state_estimate,
            transformer_risks,
            thermal_relief=cross_context.thermal_relief,
            voltage_guard=cross_context.voltage_guard,
            fault_hold=cross_context.fault_hold,
        )
        ems_diagnostics = self._ems_coordinator.last_diagnostics
        der_sync = self._fusion_engine.build_der_accounting_sync(
            frame, dispatch_plan, ems_diagnostics
        )
        cross_context = cross_context.model_copy(update={"der_sync": der_sync})
        microgrid_snapshot = self._ems_coordinator.status_snapshot()
        advisories_queued = 0
        advisories_duplicate = 0
        if offline_now:
            advisories_queued, advisories_duplicate = (
                self._queue_microgrid_advisories(frame, microgrid_snapshot)
            )

        self._ntl_frames.append(frame)
        self._ntl_bad_data_buses.append(cross_context.bad_data_buses)
        self._ntl_der_syncs.append(der_sync)
        ntl_audit = self._ntl_coordinator.ingest(
            frame,
            bad_data_buses=cross_context.bad_data_buses,
            der_sync=der_sync,
        )
        if run_ntl_audit and ntl_audit is None and len(self._ntl_frames) >= 1:
            ntl_audit = self._ntl_coordinator.audit(
                list(self._ntl_frames),
                bad_data_buses=sorted(
                    {
                        bus
                        for entry in self._ntl_bad_data_buses
                        for bus in entry
                    }
                ),
                der_syncs=list(self._ntl_der_syncs),
            )
        if ntl_audit is not None:
            for candidate in ntl_audit.investigation_candidates:
                self._store.save_ntl_inspection_case(
                    build_inspection_case(
                        candidate,
                        feeder_id=ntl_audit.feeder_id,
                        created_at_utc=frame.timestamp_utc,
                    )
                )
            if ntl_audit.bad_data_guarded_meters:
                cross_context = cross_context.model_copy(
                    update={
                        "m5_bad_data_guarded_meters": tuple(
                            ntl_audit.bad_data_guarded_meters
                        )
                    }
                )

        directives = self._fusion_engine.build_cross_module_directives(
            cross_context,
            frame=frame,
            transformer_risks=transformer_risks,
            flisr_plan=flisr_plan,
            dispatch_plan=dispatch_plan,
            ems_diagnostics=ems_diagnostics,
            ntl_audit=ntl_audit,
            state_estimate=state_estimate,
            grid_audit=grid_audit,
            grid_anomaly=grid_anomaly,
        )
        for directive in directives:
            self._store.save_cross_module_directive(directive)
            self._active_feedback_loops.add(directive.loop_code)
            self._total_cross_module_directives += 1
        self._latest_cross_module_directives = directives

        decision = self._fusion_engine.evaluate(
            frame=frame,
            state_estimate=state_estimate,
            transformer_risks=transformer_risks,
            flisr_plan=flisr_plan,
            dispatch_plan=dispatch_plan,
            ntl_audit=ntl_audit,
        )
        persistence = self._resilience.ingest_step(frame, decision)
        ntl_cases = self._store.list_ntl_inspection_cases(limit=10_000)
        open_cases = sum(
            1
            for case in ntl_cases
            if case.status is NtlInspectionStatus.OPEN_FOR_INVESTIGATION
        )
        store_stats = self._store.get_store_stats()
        health = self._fusion_engine.build_platform_health_snapshot(
            feeder_id=frame.feeder_id,
            scenario_id=self._runner.config.scenario_id,
            frame=frame,
            fleet=self._transformer_monitor.get_fleet_summary(),
            flisr_plan=flisr_plan,
            flisr_incidents_total=len(self._flisr_incident_ids),
            microgrid=microgrid_snapshot,
            ems_diagnostics=ems_diagnostics,
            state_estimate=state_estimate,
            grid_audit=grid_audit,
            grid_anomaly=grid_anomaly,
            ntl_accounting=self._ntl_coordinator.last_accounting,
            ntl_audit=ntl_audit,
            open_ntl_cases=open_cases,
            total_ntl_cases=len(ntl_cases),
            active_feedback_loops=tuple(self._active_feedback_loops),
            total_directives=self._total_cross_module_directives,
            registered_onnx_plugins=len(self._host.list_plugins()),
            offline_wal_pending=store_stats.pending_outbox,
            cloud_connected=self._resilience.mode is not ConnectivityMode.OFFLINE,
        )
        self._latest_unified_health = health
        latency_ms = (time.perf_counter() - started) * 1000.0
        return EdgeStepOutput(
            frame=frame,
            state_estimate=state_estimate,
            transformer_risks=transformer_risks,
            flisr_plan=flisr_plan,
            dispatch_plan=dispatch_plan,
            ntl_audit=ntl_audit,
            decision=decision,
            persistence=persistence,
            pipeline_latency_ms=latency_ms,
            microgrid_advisories_queued=advisories_queued,
            microgrid_advisories_duplicate=advisories_duplicate,
            grid_audit=grid_audit,
            grid_anomaly=grid_anomaly,
            cross_module_directives=directives,
            unified_health=health,
        )

    # ------------------------------- lifecycle ------------------------------ #
    def close(self) -> None:
        """Close the underlying SQLite edge store when owned by this pipeline."""
        if not self._closed:
            if self._owns_store:
                self._store.close()
            self._closed = True

    def __enter__(self) -> "GridMindEdgePipeline":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        del exc_type, exc, tb
        self.close()
