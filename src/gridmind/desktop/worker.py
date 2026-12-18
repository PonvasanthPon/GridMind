"""Decoupled background simulation engine bridge for GRIDMIND Desktop.

All OpenDSS power flow, ONNX Runtime inference, HiGHS MILP optimization and
SQLite WAL persistence run inside a dedicated worker object.  In interactive
desktop mode the worker lives on a :class:`QThread` and communicates with the
GUI exclusively through Qt Signals/Slots; in deterministic headless tests the
same bridge can run in ``sync_mode=True`` (direct-call) without a thread.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot

from gridmind.edge_runtime.ecrio_adapter import (
    EcrioAdapterService,
    GridObservabilityResponse,
    GridStateMonitoringResponse,
    McpttEscalationTranscript,
    MicrogridModeRequest,
    MicrogridScheduleResponse,
    MicrogridStatusResponse,
    NtlCaseActionResponse,
    TopologyAuditRequest,
    TopologyAuditResponse,
)
from gridmind.edge_runtime.pipeline import EdgeStepOutput
from gridmind.schemas import (
    CrossModuleDirective,
    DigitalTwinTopologySnapshot,
    EcrioAlertEnvelope,
    EnergyAccountingResponse,
    FlisrIncidentRecord,
    InteractiveSimulationStateResponse,
    NtlCaseListResponse,
    ReportFormat,
    ReportScope,
    ScenarioInjectionRequest,
    SimulationControlRequest,
    SimulationTimelineEntry,
    TransformerFleetSummary,
    UnifiedPlatformHealthSnapshot,
)


@dataclass(frozen=True)
class DesktopStateBundle:
    """Immutable GUI-ready snapshot emitted after every engine operation."""

    feeder_id: str
    scenario_id: str
    unified: UnifiedPlatformHealthSnapshot
    topology: DigitalTwinTopologySnapshot
    simulation: InteractiveSimulationStateResponse
    history: tuple[SimulationTimelineEntry, ...]
    replay_index: int | None
    replay_entry: SimulationTimelineEntry | None
    fleet: TransformerFleetSummary | None
    grid_state: GridStateMonitoringResponse
    observability: GridObservabilityResponse
    microgrid_status: MicrogridStatusResponse
    microgrid_schedule: MicrogridScheduleResponse
    accounting: EnergyAccountingResponse
    ntl_cases: NtlCaseListResponse
    flisr_incidents: tuple[FlisrIncidentRecord, ...]
    alerts: tuple[EcrioAlertEnvelope, ...]
    directives: tuple[CrossModuleDirective, ...]
    escalations: tuple[McpttEscalationTranscript, ...]
    latest_output: EdgeStepOutput | None
    plugin_count: int
    connectivity_mode: str


@dataclass(frozen=True)
class ExportedReport:
    """Result metadata for one native desktop report export."""

    scope: ReportScope
    fmt: ReportFormat
    filename: str
    dest_path: str
    byte_size: int
    sha256_hex: str
    media_type: str


class _EngineWorker(QObject):
    """Blocking engine worker (moved to a QThread in async desktop mode)."""

    snapshot_ready: Signal = Signal(object)
    injection_applied: Signal = Signal(object)
    action_completed: Signal = Signal(str, str)
    error_occurred: Signal = Signal(str)
    flisr_action_completed: Signal = Signal(object)
    ntl_action_completed: Signal = Signal(object)
    audit_ready: Signal = Signal(object)
    microgrid_updated: Signal = Signal(object)
    report_exported: Signal = Signal(object)

    def __init__(
        self,
        *,
        project_root: Path | None = None,
        db_path: str | Path | None = None,
    ) -> None:
        super().__init__()
        self._project_root = project_root
        self._configured_db_path = Path(db_path) if db_path is not None else None
        self._auto_db_path: Path | None = None
        self._adapter: EcrioAdapterService | None = None
        self._replay_index: int | None = None
        self._closed = False

    # ------------------------------ lifecycle ------------------------------ #
    def _ensure_adapter(self) -> EcrioAdapterService:
        if self._closed:
            raise RuntimeError("desktop engine bridge is closed")
        if self._adapter is None:
            if self._configured_db_path is not None:
                db_path = self._configured_db_path
            else:
                db_path = (
                    Path(tempfile.gettempdir())
                    / f"gridmind_desktop_{os.getpid()}_{uuid.uuid4().hex[:8]}.sqlite"
                )
                self._auto_db_path = db_path
            self._adapter = EcrioAdapterService.from_config(
                db_path=db_path,
                project_root=self._project_root,
            )
        return self._adapter

    def _safe(self, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception as exc:
            self.error_occurred.emit(str(exc))

    @Slot(str, str)
    def initialize(self, feeder_id: str, scenario_id: str) -> None:
        """Reset the engine to the requested feeder / scenario and emit state."""

        def _run() -> None:
            adapter = self._ensure_adapter()
            adapter.control_interactive_simulation(
                SimulationControlRequest(
                    action="RESET",
                    feeder_id=feeder_id,
                    scenario_id=scenario_id,
                )
            )
            self._replay_index = None
            self._emit_snapshot()

        self._safe(_run)

    @Slot()
    def refresh_snapshot(self) -> None:
        """Emit a fresh state bundle without changing simulation state."""
        self._safe(self._emit_snapshot)

    @Slot()
    def shutdown(self) -> None:
        """Close the adapter and remove auto-created temporary databases."""
        if self._closed:
            return
        self._closed = True
        adapter = self._adapter
        self._adapter = None
        if adapter is not None:
            with contextlib.suppress(Exception):
                adapter.close()
        if self._auto_db_path is not None:
            for suffix in ("", "-wal", "-shm"):
                candidate = Path(f"{self._auto_db_path}{suffix}")
                try:
                    if candidate.exists():
                        candidate.unlink()
                except OSError:
                    pass
            self._auto_db_path = None

    def edge_store_health(self) -> dict[str, object]:
        """Return live SQLite WAL store statistics (sync diagnostics path)."""
        adapter = self._ensure_adapter()
        stats = adapter.store.get_store_stats()
        return {
            "db_path": str(adapter.store.db_path),
            "journal_mode": stats.journal_mode,
            "telemetry_rows": stats.telemetry_rows,
            "decision_rows": stats.decision_rows,
            "total_alerts": stats.total_alerts,
            "pending_outbox": stats.pending_outbox,
            "ntl_inspection_cases": stats.ntl_inspection_cases,
            "cross_module_directives": stats.cross_module_directives,
        }

    # ---------------------------- bundle builder --------------------------- #
    def _build_bundle(self) -> DesktopStateBundle:
        adapter = self._ensure_adapter()
        simulation = adapter.get_interactive_simulation_state()
        topology = adapter.get_digital_twin_topology()
        unified = adapter.get_unified_overview()
        history = tuple(adapter.get_interactive_replay_history())
        replay_entry: SimulationTimelineEntry | None = None
        if (
            self._replay_index is not None
            and 0 <= self._replay_index < len(history)
        ):
            replay_entry = history[self._replay_index]
        fleet = adapter.get_transformer_fleet()
        grid_state = adapter.get_grid_state()
        observability = adapter.get_grid_observability()
        microgrid_status = adapter.get_microgrid_status()
        microgrid_schedule = adapter.get_microgrid_schedule()
        accounting = adapter.get_ntl_accounting()
        ntl_cases = adapter.list_ntl_cases()
        flisr_incidents = tuple(adapter.list_flisr_incidents(limit=100))
        alerts = tuple(adapter.list_alerts(limit=100))
        directives = tuple(adapter.get_unified_decisions(limit=200).decisions)
        escalations = tuple(adapter.list_escalations(limit=100))
        latest_output = adapter.get_latest_edge_output()
        plugin_count = len(adapter.list_plugins())
        connectivity = adapter.get_connectivity_status()
        return DesktopStateBundle(
            feeder_id=simulation.feeder_id or topology.feeder_id,
            scenario_id=simulation.scenario_id,
            unified=unified,
            topology=topology,
            simulation=simulation,
            history=history,
            replay_index=self._replay_index,
            replay_entry=replay_entry,
            fleet=fleet,
            grid_state=grid_state,
            observability=observability,
            microgrid_status=microgrid_status,
            microgrid_schedule=microgrid_schedule,
            accounting=accounting,
            ntl_cases=ntl_cases,
            flisr_incidents=flisr_incidents,
            alerts=alerts,
            directives=directives,
            escalations=escalations,
            latest_output=latest_output,
            plugin_count=plugin_count,
            connectivity_mode=str(connectivity.connectivity_mode),
        )

    def _emit_snapshot(self) -> None:
        bundle = self._build_bundle()
        self.snapshot_ready.emit(bundle)

    # ----------------------------- playback -------------------------------- #
    @Slot()
    def start_playback(self) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            adapter.control_interactive_simulation(
                SimulationControlRequest(action="START")
            )
            self._replay_index = None
            self._emit_snapshot()

        self._safe(_run)

    @Slot()
    def pause_playback(self) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            adapter.control_interactive_simulation(
                SimulationControlRequest(action="PAUSE")
            )
            self._emit_snapshot()

        self._safe(_run)

    @Slot(int)
    def step_simulation(self, steps: int) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            adapter.control_interactive_simulation(
                SimulationControlRequest(action="STEP", steps=max(1, int(steps)))
            )
            self._replay_index = None
            self._emit_snapshot()

        self._safe(_run)

    @Slot(str, str)
    def reset_simulation(self, feeder_id: str, scenario_id: str) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            adapter.control_interactive_simulation(
                SimulationControlRequest(
                    action="RESET",
                    feeder_id=feeder_id or None,
                    scenario_id=scenario_id or None,
                )
            )
            self._replay_index = None
            self._emit_snapshot()

        self._safe(_run)

    @Slot(float)
    def set_speed(self, multiplier: float) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            adapter.control_interactive_simulation(
                SimulationControlRequest(
                    action="SET_SPEED", speed_multiplier=float(multiplier)
                )
            )
            self._emit_snapshot()

        self._safe(_run)

    @Slot(int)
    def seek_history_step(self, step_idx: int) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            history = adapter.get_interactive_replay_history()
            if not history:
                raise ValueError(
                    "no recorded simulation steps available for replay scrubbing"
                )
            index = int(step_idx)
            if index < 0 or index >= len(history):
                raise ValueError(
                    f"replay step index {index} out of range [0, {len(history) - 1}]"
                )
            self._replay_index = index
            self._emit_snapshot()

        self._safe(_run)

    # ----------------------------- injection ------------------------------- #
    @Slot(object)
    def inject_scenario(self, request: ScenarioInjectionRequest) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            response = adapter.inject_scenario_disturbance(request)
            self._replay_index = None
            self.injection_applied.emit(response)
            self._emit_snapshot()

        self._safe(_run)

    # -------------------------- FLISR lifecycle ---------------------------- #
    @Slot(str, str, str)
    def approve_flisr(self, incident_id: str, operator: str, notes: str) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            updated = adapter.approve_flisr_incident(
                incident_id, operator or "operator-1", notes
            )
            self.flisr_action_completed.emit(updated)
            self.action_completed.emit(
                "FLISR Switching Approved",
                f"Incident {updated.incident_id} approved by {updated.operator_id}; "
                "simulated switching only — operator approval recorded.",
            )
            self._emit_snapshot()

        self._safe(_run)

    @Slot(str, str, str)
    def reject_flisr(self, incident_id: str, operator: str, notes: str) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            updated = adapter.reject_flisr_incident(
                incident_id, operator or "operator-1", notes
            )
            self.flisr_action_completed.emit(updated)
            self.action_completed.emit(
                "FLISR Switching Rejected",
                f"Incident {updated.incident_id} placed on manual hold.",
            )
            self._emit_snapshot()

        self._safe(_run)

    @Slot(str, str, str)
    def resolve_flisr(self, incident_id: str, operator: str, notes: str) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            updated = adapter.resolve_flisr_incident(
                incident_id, operator or "operator-1", notes
            )
            self.flisr_action_completed.emit(updated)
            self.action_completed.emit(
                "FLISR Incident Resolved",
                f"Incident {updated.incident_id} resolved by field crew.",
            )
            self._emit_snapshot()

        self._safe(_run)

    # --------------------------- NTL lifecycle ----------------------------- #
    @Slot(str, str, str, str)
    def dispatch_ntl_case(
        self, case_id: str, dispatcher_id: str, crew_id: str, notes: str
    ) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            response: NtlCaseActionResponse = adapter.dispatch_ntl_case(
                case_id,
                dispatcher_id or "operator-1",
                crew_id or "crew-alpha",
                notes,
            )
            self.ntl_action_completed.emit(response)
            self.action_completed.emit(
                "NTL Case Dispatched",
                f"Case {response.case_id} dispatched to field crew "
                f"{response.case.crew_id} — AUDIT ONLY, auto-disconnect disabled.",
            )
            self._emit_snapshot()

        self._safe(_run)

    @Slot(str, str, str, str)
    def close_ntl_case(
        self, case_id: str, inspector_id: str, outcome: str, notes: str
    ) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            response: NtlCaseActionResponse = adapter.close_ntl_case(
                case_id,
                inspector_id or "inspector-1",
                outcome,
                notes,
            )
            self.ntl_action_completed.emit(response)
            self.action_completed.emit(
                "NTL Case Closed",
                f"Case {response.case_id} closed as {response.status.value} — "
                "field-verified outcome recorded (audit only).",
            )
            self._emit_snapshot()

        self._safe(_run)

    # ---------------------------- microgrid -------------------------------- #
    @Slot(object)
    def set_microgrid_mode(self, request: MicrogridModeRequest) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            status = adapter.set_microgrid_mode(request)
            self.microgrid_updated.emit(status)
            self.action_completed.emit(
                "Microgrid Mode Updated",
                f"cloud_connected={status.cloud_connected}; "
                f"operating_condition={status.operating_condition}; "
                f"effective SoC floor={status.bess_soc_min_effective_pct:.1f}%.",
            )
            self._emit_snapshot()

        self._safe(_run)

    # ---------------------------- M4 audit --------------------------------- #
    @Slot(object)
    def run_topology_audit(self, request: TopologyAuditRequest) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            previous = adapter.get_interactive_simulation_state()
            response: TopologyAuditResponse = adapter.run_topology_audit(request)
            if previous.feeder_id and previous.scenario_id:
                adapter.control_interactive_simulation(
                    SimulationControlRequest(
                        action="RESET",
                        feeder_id=previous.feeder_id,
                        scenario_id=previous.scenario_id,
                    )
                )
                self._replay_index = None
            self.audit_ready.emit(response)
            self.action_completed.emit(
                "Topology / Bad-Data Audit Complete",
                f"{response.audit_mode}: anomaly={response.anomaly_mode} "
                f"({response.anomaly_confidence * 100.0:.1f}% confidence), "
                f"max_lnr={response.max_lnr:.2f}, "
                f"topology_consistent={response.topology_consistent}.",
            )
            self._emit_snapshot()

        self._safe(_run)

    # ----------------------------- reporting ------------------------------- #
    @Slot(str, str, str)
    def export_report(
        self, scope: ReportScope, fmt: ReportFormat, dest_path: str
    ) -> None:
        def _run() -> None:
            adapter = self._ensure_adapter()
            result = adapter.export_report(scope, fmt)
            path = Path(dest_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(result.content)
            event = ExportedReport(
                scope=result.scope,
                fmt=result.fmt,
                filename=result.filename,
                dest_path=str(path),
                byte_size=result.byte_size,
                sha256_hex=result.sha256_hex,
                media_type=result.media_type,
            )
            self.report_exported.emit(event)
            self.action_completed.emit(
                "Engineering Report Exported",
                f"{result.filename} ({result.byte_size} bytes) → {path}",
            )

        self._safe(_run)


class SimulationEngineBridge(QObject):
    """GUI-thread facade over a synchronous or QThread-backed engine worker."""

    snapshot_ready: Signal = Signal(object)
    injection_applied: Signal = Signal(object)
    action_completed: Signal = Signal(str, str)
    error_occurred: Signal = Signal(str)
    flisr_action_completed: Signal = Signal(object)
    ntl_action_completed: Signal = Signal(object)
    audit_ready: Signal = Signal(object)
    microgrid_updated: Signal = Signal(object)
    report_exported: Signal = Signal(object)

    _cmd_initialize: Signal = Signal(str, str)
    _cmd_refresh: Signal = Signal()
    _cmd_start: Signal = Signal()
    _cmd_pause: Signal = Signal()
    _cmd_step: Signal = Signal(int)
    _cmd_reset: Signal = Signal(str, str)
    _cmd_speed: Signal = Signal(float)
    _cmd_seek: Signal = Signal(int)
    _cmd_inject: Signal = Signal(object)
    _cmd_approve_flisr: Signal = Signal(str, str, str)
    _cmd_reject_flisr: Signal = Signal(str, str, str)
    _cmd_resolve_flisr: Signal = Signal(str, str, str)
    _cmd_dispatch_ntl: Signal = Signal(str, str, str, str)
    _cmd_close_ntl: Signal = Signal(str, str, str, str)
    _cmd_microgrid: Signal = Signal(object)
    _cmd_audit: Signal = Signal(object)
    _cmd_export: Signal = Signal(str, str, str)
    _cmd_shutdown: Signal = Signal()

    def __init__(
        self,
        *,
        project_root: Path | None = None,
        db_path: str | Path | None = None,
        sync_mode: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.sync_mode = bool(sync_mode)
        self._worker = _EngineWorker(
            project_root=project_root,
            db_path=db_path,
        )
        self._thread: QThread | None = None
        self._shutdown_done = False

        self._worker.snapshot_ready.connect(self.snapshot_ready.emit)
        self._worker.injection_applied.connect(self.injection_applied.emit)
        self._worker.action_completed.connect(self.action_completed.emit)
        self._worker.error_occurred.connect(self.error_occurred.emit)
        self._worker.flisr_action_completed.connect(
            self.flisr_action_completed.emit
        )
        self._worker.ntl_action_completed.connect(self.ntl_action_completed.emit)
        self._worker.audit_ready.connect(self.audit_ready.emit)
        self._worker.microgrid_updated.connect(self.microgrid_updated.emit)
        self._worker.report_exported.connect(self.report_exported.emit)

        if not self.sync_mode:
            self._thread = QThread(self)
            self._worker.moveToThread(self._thread)
            queued = Qt.ConnectionType.QueuedConnection
            self._cmd_initialize.connect(self._worker.initialize, queued)
            self._cmd_refresh.connect(self._worker.refresh_snapshot, queued)
            self._cmd_start.connect(self._worker.start_playback, queued)
            self._cmd_pause.connect(self._worker.pause_playback, queued)
            self._cmd_step.connect(self._worker.step_simulation, queued)
            self._cmd_reset.connect(self._worker.reset_simulation, queued)
            self._cmd_speed.connect(self._worker.set_speed, queued)
            self._cmd_seek.connect(self._worker.seek_history_step, queued)
            self._cmd_inject.connect(self._worker.inject_scenario, queued)
            self._cmd_approve_flisr.connect(self._worker.approve_flisr, queued)
            self._cmd_reject_flisr.connect(self._worker.reject_flisr, queued)
            self._cmd_resolve_flisr.connect(self._worker.resolve_flisr, queued)
            self._cmd_dispatch_ntl.connect(self._worker.dispatch_ntl_case, queued)
            self._cmd_close_ntl.connect(self._worker.close_ntl_case, queued)
            self._cmd_microgrid.connect(self._worker.set_microgrid_mode, queued)
            self._cmd_audit.connect(self._worker.run_topology_audit, queued)
            self._cmd_export.connect(self._worker.export_report, queued)
            self._cmd_shutdown.connect(
                self._worker.shutdown,
                Qt.ConnectionType.BlockingQueuedConnection,
            )
            self._thread.start()

    # ---------------------------- command facade --------------------------- #
    def initialize(
        self, feeder_id: str = "ieee13", scenario_id: str = "scenario_a"
    ) -> None:
        """Initialize (reset) the simulation on the requested feeder/scenario."""
        if self.sync_mode:
            self._worker.initialize(feeder_id, scenario_id)
        else:
            self._cmd_initialize.emit(feeder_id, scenario_id)

    def refresh_snapshot(self) -> None:
        """Request a fresh state snapshot emission."""
        if self.sync_mode:
            self._worker.refresh_snapshot()
        else:
            self._cmd_refresh.emit()

    def start_playback(self) -> None:
        """Start playback (sets controller status RUNNING)."""
        if self.sync_mode:
            self._worker.start_playback()
        else:
            self._cmd_start.emit()

    def pause_playback(self) -> None:
        """Pause playback."""
        if self.sync_mode:
            self._worker.pause_playback()
        else:
            self._cmd_pause.emit()

    def step_simulation(self, steps: int = 1) -> None:
        """Advance the deterministic simulation by ``steps`` steps."""
        if self.sync_mode:
            self._worker.step_simulation(steps)
        else:
            self._cmd_step.emit(int(steps))

    def reset_simulation(self, feeder_id: str, scenario_id: str) -> None:
        """Reset to a fresh feeder/scenario simulation."""
        if self.sync_mode:
            self._worker.reset_simulation(feeder_id, scenario_id)
        else:
            self._cmd_reset.emit(feeder_id, scenario_id)

    def set_speed(self, multiplier: float) -> None:
        """Set playback speed multiplier (1/2/5/10x)."""
        if self.sync_mode:
            self._worker.set_speed(multiplier)
        else:
            self._cmd_speed.emit(float(multiplier))

    def seek_history_step(self, step_idx: int) -> None:
        """Scrub replay view to a recorded timeline step (view-only)."""
        if self.sync_mode:
            self._worker.seek_history_step(step_idx)
        else:
            self._cmd_seek.emit(int(step_idx))

    def inject_scenario(self, request: ScenarioInjectionRequest) -> None:
        """Inject one bounded synthetic disturbance."""
        if self.sync_mode:
            self._worker.inject_scenario(request)
        else:
            self._cmd_inject.emit(request)

    def approve_flisr(
        self, incident_id: str, operator: str, notes: str = ""
    ) -> None:
        """Approve one FLISR incident (simulated switching, audited)."""
        if self.sync_mode:
            self._worker.approve_flisr(incident_id, operator, notes)
        else:
            self._cmd_approve_flisr.emit(incident_id, operator, notes)

    def reject_flisr(
        self, incident_id: str, operator: str, notes: str = ""
    ) -> None:
        """Reject one FLISR incident into manual hold."""
        if self.sync_mode:
            self._worker.reject_flisr(incident_id, operator, notes)
        else:
            self._cmd_reject_flisr.emit(incident_id, operator, notes)

    def resolve_flisr(
        self, incident_id: str, operator: str, notes: str = ""
    ) -> None:
        """Resolve one FLISR incident after field restoration."""
        if self.sync_mode:
            self._worker.resolve_flisr(incident_id, operator, notes)
        else:
            self._cmd_resolve_flisr.emit(incident_id, operator, notes)

    def dispatch_ntl_case(
        self,
        case_id: str,
        dispatcher_id: str,
        crew_id: str,
        notes: str = "",
    ) -> None:
        """Dispatch one NTL field-inspection case (audit only)."""
        if self.sync_mode:
            self._worker.dispatch_ntl_case(case_id, dispatcher_id, crew_id, notes)
        else:
            self._cmd_dispatch_ntl.emit(case_id, dispatcher_id, crew_id, notes)

    def close_ntl_case(
        self,
        case_id: str,
        inspector_id: str,
        outcome: str,
        notes: str = "",
    ) -> None:
        """Close one NTL field-inspection case with a terminal outcome."""
        if self.sync_mode:
            self._worker.close_ntl_case(case_id, inspector_id, outcome, notes)
        else:
            self._cmd_close_ntl.emit(case_id, inspector_id, outcome, notes)

    def set_microgrid_mode(self, request: MicrogridModeRequest) -> None:
        """Update microgrid cloud autonomy / SoC reserve mode."""
        if self.sync_mode:
            self._worker.set_microgrid_mode(request)
        else:
            self._cmd_microgrid.emit(request)

    def run_topology_audit(self, request: TopologyAuditRequest) -> None:
        """Run a read-only topology / bad-data audit."""
        if self.sync_mode:
            self._worker.run_topology_audit(request)
        else:
            self._cmd_audit.emit(request)

    def export_report(
        self, scope: ReportScope, fmt: ReportFormat, dest_path: str
    ) -> None:
        """Export one report and write bytes to ``dest_path``."""
        if self.sync_mode:
            self._worker.export_report(scope, fmt, dest_path)
        else:
            self._cmd_export.emit(scope, fmt, dest_path)

    def edge_store_health(self) -> dict[str, object]:
        """Return SQLite WAL diagnostics for sync or initialized async workers."""
        if self.sync_mode:
            return self._worker.edge_store_health()
        adapter = self._worker._adapter
        if adapter is not None:
            try:
                stats = adapter.store.get_store_stats()
                return {
                    "db_path": str(adapter.store.db_path),
                    "journal_mode": stats.journal_mode,
                    "telemetry_rows": stats.telemetry_rows,
                    "decision_rows": stats.decision_rows,
                    "total_alerts": stats.total_alerts,
                    "pending_outbox": stats.pending_outbox,
                    "ntl_inspection_cases": stats.ntl_inspection_cases,
                    "cross_module_directives": stats.cross_module_directives,
                    "async_mode": True,
                }
            except Exception as exc:  # pragma: no cover - defensive read-only guard
                return {"journal_mode": "unknown", "error": str(exc), "async_mode": True}
        return {
            "journal_mode": "unknown",
            "db_path": "(async worker initializing)",
            "telemetry_rows": 0,
            "total_alerts": 0,
            "pending_outbox": 0,
            "async_mode": True,
        }

    def shutdown(self) -> None:
        """Stop the worker thread and close the engine cleanly (idempotent)."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self.sync_mode or self._thread is None:
            self._worker.shutdown()
            return
        if self._thread.isRunning():
            self._cmd_shutdown.emit()
            self._thread.quit()
            self._thread.wait(10000)

    def __enter__(self) -> SimulationEngineBridge:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.shutdown()


def collect_debug_state(bundle: DesktopStateBundle) -> dict[str, Any]:
    """Return a compact JSON-friendly diagnostic view (used by tests)."""
    return {
        "feeder_id": bundle.feeder_id,
        "scenario_id": bundle.scenario_id,
        "step": bundle.simulation.current_step,
        "status": bundle.simulation.status,
        "nodes": len(bundle.topology.nodes),
        "edges": len(bundle.topology.edges),
        "alerts": len(bundle.alerts),
        "directives": len(bundle.directives),
        "history": len(bundle.history),
    }
