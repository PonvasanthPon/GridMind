"""Part C Stage 2 - generic Ecrio-compatible API adapter service.

HONESTY ATTRIBUTION: this module implements a **generic open-API compatibility
adapter** modeled on Ecrio's publicly documented ``iota-e`` (edge AI edge model
plug-ins), ``iota-dm`` (mobile AI SDK cards), ``iota-dg`` (smart-glasses HUD
overlays) and 3GPP MCPTT / IMS / RCS escalation transcript patterns.
``proprietary_sdk_used`` is strictly ``False``: no proprietary Ecrio SDK
binaries or closed-source libraries are executed anywhere in GRIDMIND.

:class:`EcrioAdapterService` wraps the local ONNX Runtime plugin host, the
SQLite WAL edge store, the offline resilience manager and the unified 5-module
:class:`~gridmind.edge_runtime.pipeline.GridMindEdgePipeline`.  Scenario runs
are serialized with a thread lock because OpenDSS maintains a process-wide
circuit singleton.
"""

import statistics
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
import yaml
from pydantic import Field, field_validator

from gridmind.edge_runtime.decision_engine import (
    GRIDMIND_NAMESPACE_UUID,
    DecisionEngineConfig,
    DecisionFusionEngine,
    deterministic_flisr_incident_id,
    load_decision_engine_config,
)
from gridmind.edge_runtime.offline_store import (
    CloudSyncSink,
    ConnectivityAuditEntry,
    ConnectivityMode,
    OfflineEdgeStore,
    OfflineResilienceManager,
    SimulatedCloudSink,
    SyncDrainReport,
)
from gridmind.edge_runtime.onnx_plugin_host import (
    ModelManifest,
    OnnxPluginHost,
    PluginNotFoundError,
    PluginSchemaError,
    TensorSpec,
)
from gridmind.edge_runtime.pipeline import EdgeStepOutput, GridMindEdgePipeline
from gridmind.modules.energy_loss import (
    NtlCoordinator,
    load_energy_loss_config,
    recompute_accounting_kpis,
    reprice_dt_zones,
)
from gridmind.modules.fault_flisr import FlisrCoordinator, load_flisr_config
from gridmind.modules.renewable_ems import (
    MicrogridScheduleSnapshot,
    MicrogridStatusSnapshot,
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
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
)
from gridmind.schemas import (
    CROSS_MODULE_LOOP_CODES,
    NTL_ROOT_CAUSE_CLASSES,
    BadDataCandidate,
    BusObservabilityEntry,
    CrossModuleDirective,
    CustomerImpactSummary,
    DigitalTwinTopologySnapshot,
    DispatchPlanEvent,
    DtZoneEnergyBalance,
    EcrioAlertEnvelope,
    EnergyAccountingResponse,
    EnergyAccountingWaterfall,
    FeederObservabilityMap,
    FlisrCandidateEvaluation,
    FlisrIncidentRecord,
    FlisrIncidentStatus,
    GlassOverlayStep,
    GridAnomalyClassification,
    GridAnomalyMode,
    GridConstraintAudit,
    GridMindModel,
    InteractiveSimulationStateResponse,
    LoadingConstraintRecord,
    MeasurementSourceCounts,
    MicrogridAdvisory,
    MicrogridAdvisorySyncStatus,
    MobileAlertCard,
    NtlAuditEvent,
    NtlCaseListResponse,
    NtlCaseSummary,
    NtlInspectionCase,
    NtlInspectionStatus,
    NtlRecommendedTeam,
    NtlRootCauseClass,
    PhaseImbalanceHotspot,
    ProtectionSafetyReport,
    ReportFormat,
    ReportScope,
    ReversePowerFlowBranch,
    ScenarioInjectionRequest,
    ScenarioInjectionResponse,
    SeverityLevel,
    SimulationControlRequest,
    SimulationTimelineEntry,
    SourceModule,
    StateEstimateResult,
    SyncStatus,
    TelemetryFrame,
    TopologyMismatchCandidate,
    TransformerFleetSummary,
    TransformerRiskEvent,
    UnifiedDecisionLogResponse,
    UnifiedPlatformHealthSnapshot,
    UtcDatetime,
    is_terminal_ntl_status,
    utc_now,
)
from gridmind.simulation import (
    OpenDSSEngine,
    TransformerThermalBank,
    load_c5791_config,
)
from gridmind.simulation.interactive_controller import InteractiveSimulationController
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.simulation.virtual_sensors import (
    SensorConfig,
    VirtualSensorEmulator,
    load_sensor_config,
)
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

if TYPE_CHECKING:
    from gridmind.reporting.exporter import ReportExportResult

Array = np.ndarray[Any, Any]
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_LOCK_TYPE = Literal["MCPTT_PTT", "IMS_SIP", "RCS_FALLBACK"]
_DELIVERY_STATUS = Literal["DELIVERED", "BUFFERED_OFFLINE"]
_SAFETY_LOCK_FLISR = "OPERATOR APPROVAL REQUIRED \u2014 DO NOT AUTO-EXECUTE"
_SAFETY_LOCK_NTL = "AUDIT ONLY \u2014 AUTO-DISCONNECT DISABLED"
_SAFETY_LOCK_FIELD = "VERIFY FIELD CONDITIONS"
_HONEST_DISCLAIMER = (
    "Generic open-API compatibility adapter modeled on Ecrio documented "
    "interfaces; no proprietary Ecrio SDK binaries are executed."
)


class AdapterStateError(ValueError):
    """Invalid API / operator state transition (mapped to HTTP 400)."""


class AdapterValidationError(ValueError):
    """Invalid adapter request parameters (mapped to HTTP 400)."""


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
class DefaultPluginConfig(GridMindModel):
    """One committed ONNX plug-in shipped with the edge gateway."""

    name: str
    model_path: str
    manifest_path: str


class McpttConfig(GridMindModel):
    """MCPTT / IMS / RCS escalation routing defaults."""

    control_room_talkgroup: str = "tg-control-room-primary"
    field_crew_talkgroup: str = "tg-field-ops-dispatch"
    simulated_delivery_latency_ms: float = Field(default=18.5, ge=0.0)
    escalate_severities: tuple[SeverityLevel, ...] = (
        SeverityLevel.CRITICAL,
        SeverityLevel.HIGH,
        SeverityLevel.WARNING,
    )


class ScenariosConfig(GridMindModel):
    """Canonical scenario YAML paths exposed by the replay endpoint."""

    scenario_a: str
    scenario_b: str
    scenario_c: str


class EcrioAdapterConfig(GridMindModel):
    """Top-level Stage 2 configuration (``configs/ecrio_adapter.yaml``)."""

    gateway_id: str = "gridmind-edge-01"
    site_name: str = "IEEE-Distribution-Substation-Sim"
    adapter_version: str = "0.1.0"
    compatibility_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False
    default_db_path: str = "data/runtime/gridmind_edge.sqlite"
    default_plugins: tuple[DefaultPluginConfig, ...] = Field(min_length=1)
    mcptt: McpttConfig = Field(default_factory=McpttConfig)
    scenarios: ScenariosConfig


def load_ecrio_adapter_config(config_path: str | Path) -> EcrioAdapterConfig:
    """Load and validate ``configs/ecrio_adapter.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"Ecrio adapter configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"Ecrio adapter configuration must be a mapping: {path}")
    return EcrioAdapterConfig.model_validate(raw)


# --------------------------------------------------------------------------- #
# Adapter data models (frozen Pydantic v2)
# --------------------------------------------------------------------------- #
class EcrioCompatibilityProfile(GridMindModel):
    """Honest, machine-readable compatibility profile of this gateway."""

    mode: Literal["GENERIC_OPEN_API_EMULATION"] = "GENERIC_OPEN_API_EMULATION"
    proprietary_sdk_used: Literal[False] = False
    mapped_interfaces: tuple[str, ...] = (
        "iota-e-onnx-plugins",
        "iota-dm-mobile-cards",
        "iota-dg-glass-overlays",
        "mcptt-escalation-transcripts",
        "management-console-heartbeat",
    )
    disclaimer: str = _HONEST_DISCLAIMER


class EdgeGatewayHeartbeat(GridMindModel):
    """Management-console gateway health snapshot."""

    gateway_id: str
    site_name: str
    adapter_version: str
    status: Literal["HEALTHY", "DEGRADED"]
    connectivity_mode: ConnectivityMode
    loaded_plugins_count: int = Field(ge=0)
    plugin_names: tuple[str, ...]
    onnx_total_inferences: int = Field(ge=0)
    onnx_total_errors: int = Field(ge=0)
    pending_outbox_count: int = Field(ge=0)
    dead_letter_count: int = Field(ge=0)
    total_alerts: int = Field(ge=0)
    total_escalations: int = Field(ge=0)
    sqlite_journal_mode: str
    uptime_seconds: float = Field(ge=0.0)
    timestamp_utc: UtcDatetime
    compatibility_profile: EcrioCompatibilityProfile


class PluginTensorSpecView(GridMindModel):
    """JSON-friendly view of one ONNX input/output tensor spec."""

    name: str
    dtype: str
    shape: tuple[int | None, ...]
    feature_names: tuple[str, ...] | None = None


class PluginRegistryEntry(GridMindModel):
    """iota-e plug-in registry entry with verified checksum and telemetry."""

    plugin_name: str
    model_version: str
    sha256_checksum: str
    checksum_verified: bool
    execution_providers: tuple[str, ...]
    inputs: tuple[PluginTensorSpecView, ...]
    outputs: tuple[PluginTensorSpecView, ...]
    inference_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    p50_latency_ms: float = Field(ge=0.0)
    p95_latency_ms: float = Field(ge=0.0)
    max_latency_ms: float = Field(ge=0.0)


class PluginInferenceRequest(GridMindModel):
    """Live ONNX inference request: tensor name -> 2D float batch."""

    inputs: dict[str, list[list[float]]]

    @field_validator("inputs")
    @classmethod
    def _check_inputs(cls, value: dict[str, list[list[float]]]) -> dict[str, list[list[float]]]:
        if not value:
            raise ValueError("inputs must contain at least one named tensor batch")
        return value


class PluginInferenceResponse(GridMindModel):
    """Live ONNX inference response with measured runtime latency."""

    plugin_name: str
    model_version: str
    checksum_verified: bool
    latency_ms: float = Field(ge=0.0)
    outputs: dict[str, list[list[float]]]
    timestamp_utc: UtcDatetime


class EcrioMobilePayload(GridMindModel):
    """``iota-dm``-compatible mobile AI SDK view of an alert card."""

    interface_profile: Literal["iota-dm-compatible"] = "iota-dm-compatible"
    proprietary_sdk_used: Literal[False] = False
    alert_id: str
    timestamp_utc: UtcDatetime
    source_module: SourceModule
    severity: SeverityLevel
    asset_id: str
    sync_status: SyncStatus
    summary: str
    mobile_card: MobileAlertCard
    mcptt_talkgroup: str
    acknowledge_url: str
    resolve_url: str


class EcrioGlassPayload(GridMindModel):
    """``iota-dg``-compatible smart-glasses HUD view of alert steps."""

    interface_profile: Literal["iota-dg-compatible"] = "iota-dg-compatible"
    proprietary_sdk_used: Literal[False] = False
    alert_id: str
    asset_id: str
    severity: SeverityLevel
    hud_banner: str = Field(max_length=80)
    safety_lock_notice: str
    glass_steps: tuple[GlassOverlayStep, ...]


class McpttEscalationTranscript(GridMindModel):
    """One structured MCPTT / IMS / RCS escalation or acknowledgment transcript."""

    escalation_id: str
    alert_id: str
    timestamp_utc: UtcDatetime
    talkgroup_id: str
    channel_type: _LOCK_TYPE
    severity: SeverityLevel
    asset_id: str
    sender_role: Literal["GRIDMIND_EDGE_AI", "CONTROL_ROOM", "FIELD_CREW"]
    recipient_roles: tuple[str, ...]
    message_text: str
    requires_operator_approval: bool
    auto_disconnect: Literal[False] = False
    delivery_latency_ms: float = Field(ge=0.0)
    delivery_status: _DELIVERY_STATUS


class ConnectivityStatusResponse(GridMindModel):
    """Gateway connectivity, outbox and transition-audit view."""

    connectivity_mode: ConnectivityMode
    pending_outbox_count: int = Field(ge=0)
    synced_outbox_count: int = Field(ge=0)
    dead_letter_count: int = Field(ge=0)
    total_alerts: int = Field(ge=0)
    sync_report: SyncDrainReport | None = None
    audit_trail: tuple[ConnectivityAuditEntry, ...]


class MicrogridScheduleStepResponse(GridMindModel):
    """One forward-horizon step of the microgrid dispatch schedule."""

    step_offset: int = Field(ge=0)
    pv_forecast_kw: float = Field(ge=0.0)
    wind_forecast_kw: float = Field(ge=0.0)
    load_forecast_kw: float = Field(ge=0.0)
    bess_power_kw: float
    projected_soc_pct: float = Field(ge=0.0, le=100.0)
    flexible_load_kw: float = Field(ge=0.0)
    projected_grid_import_kw: float = Field(ge=0.0)
    tou_tariff_usd_per_kwh: float = Field(ge=0.0)


class MicrogridConstraintsVerified(GridMindModel):
    """Constraint verification flags for the forward microgrid schedule."""

    soc_bounds_ok: bool
    inverter_limits_ok: bool
    flex_energy_obligation_ok: bool
    no_simultaneous_charge_discharge: bool


class MicrogridScheduleResponse(GridMindModel):
    """Typed 16-step forward microgrid dispatch schedule."""

    steps: tuple[MicrogridScheduleStepResponse, ...]
    horizon_steps: int = Field(ge=1)
    solver_status: str
    milp_solve_ms: float = Field(ge=0.0)
    constraints_verified: MicrogridConstraintsVerified
    forecast_plugin_id: Literal["microgrid_renewable_forecast"] = (
        "microgrid_renewable_forecast"
    )
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class MicrogridStatusResponse(GridMindModel):
    """Live microgrid EMS operating status and operator recommendations."""

    feeder_id: str
    timestamp_utc: UtcDatetime
    sim_step: int = Field(default=0, ge=0)
    cloud_connected: bool
    offline_autonomy_active: bool
    operating_condition: str
    pv_available_kw: float = Field(ge=0.0)
    pv_dispatched_kw: float = Field(ge=0.0)
    wind_available_kw: float = Field(ge=0.0)
    wind_dispatched_kw: float = Field(ge=0.0)
    total_load_kw: float = Field(ge=0.0)
    flexible_load_kw: float = Field(ge=0.0)
    flexible_load_shifted_kw: float
    bess_soc_pct: float = Field(ge=0.0, le=100.0)
    bess_power_kw: float
    bess_efc_cumulative: float = Field(ge=0.0)
    bess_soc_min_effective_pct: float = Field(ge=0.0, le=100.0)
    grid_import_kw: float = Field(ge=0.0)
    tou_tariff_usd_per_kwh: float = Field(ge=0.0)
    cumulative_cost_usd: float
    cumulative_savings_usd: float
    renewable_self_consumption_pct: float = Field(ge=0.0, le=100.0)
    total_curtailment_kwh: float = Field(ge=0.0)
    milp_solve_ms: float = Field(ge=0.0)
    active_recommendations: tuple[str, ...]
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False
    active_conditions: tuple[str, ...] = ()
    wind_enabled: bool = False
    tariff_override_mode: str = "STANDARD_TOU"
    energy_obligation_met: bool = True
    forecast_plugin_id: str = "microgrid_renewable_forecast"
    microgrid_forecast_latency_ms: float = Field(default=0.0, ge=0.0)
    pending_offline_advisories: int = Field(default=0, ge=0)
    synced_offline_advisories: int = Field(default=0, ge=0)


class MicrogridModeRequest(GridMindModel):
    """Operator control of microgrid cloud connectivity / reserve / tariff mode."""

    cloud_connected: bool
    offline_soc_reserve_pct: float | None = Field(default=None, ge=15.0, le=50.0)
    tariff_override_mode: Literal["STANDARD_TOU", "PEAK_EVENT"] | None = None
    operator_id: str = Field(min_length=1)
    reason: str = ""
    wind_enabled: bool | None = None


class GridObservabilitySummary(GridMindModel):
    """Feeder-level observability counts and posterior uncertainty means."""

    total_buses: int = Field(default=0, ge=0)
    direct_sensor_buses: int = Field(default=0, ge=0)
    pseudo_estimated_buses: int = Field(default=0, ge=0)
    direct_observability_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    source_counts: MeasurementSourceCounts = Field(
        default_factory=MeasurementSourceCounts
    )
    mean_posterior_sigma_direct_pu: float = Field(default=0.0, ge=0.0)
    mean_posterior_sigma_pseudo_pu: float = Field(default=0.0, ge=0.0)


class GridWlsMetrics(GridMindModel):
    """Convergence, residual and chi-square statistics for the WLS solve."""

    converged: bool = True
    solve_time_ms: float = Field(default=0.0, ge=0.0)
    rmse_pu: float | None = Field(default=None, ge=0.0)
    chi_square_j: float = Field(default=0.0, ge=0.0)
    chi_square_threshold: float = Field(default=0.0, ge=0.0)
    chi_square_passed: bool = True
    max_lnr: float = Field(default=0.0, ge=0.0)


class GridVoltageSummary(GridMindModel):
    """Reconstructed voltage extrema and ANSI violation counts."""

    v_min_pu: float = 1.0
    v_max_pu: float = 1.0
    v_min_bus: str | None = None
    v_max_bus: str | None = None
    total_voltage_violations: int = Field(default=0, ge=0)
    unmetered_voltage_violations_caught: int = Field(default=0, ge=0)


class GridMonitoringAlertPayload(GridMindModel):
    """Structured ``iota-e`` / ``iota-dm`` grid monitoring advisory."""

    alert_id: str
    timestamp_utc: UtcDatetime
    interface_tag: Literal["iota-e", "iota-dm", "iota-dg"] = "iota-dm"
    condition: str = "NORMAL_STATE"
    severity: SeverityLevel = SeverityLevel.INFO
    asset_id: str = ""
    summary: str = ""
    recommended_action: str = ""
    requires_operator_approval: bool = False
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class GridStateMonitoringResponse(GridMindModel):
    """Live Module 4 grid state monitoring summary and anomaly classification."""

    feeder_id: str = ""
    step: int = Field(default=0, ge=0)
    timestamp_utc: UtcDatetime = Field(default_factory=utc_now)
    observability_summary: GridObservabilitySummary = Field(
        default_factory=GridObservabilitySummary
    )
    wls_metrics: GridWlsMetrics = Field(default_factory=GridWlsMetrics)
    voltage_summary: GridVoltageSummary = Field(default_factory=GridVoltageSummary)
    top_unbalanced_buses: tuple[PhaseImbalanceHotspot, ...] = ()
    reverse_power_flow_branches: tuple[ReversePowerFlowBranch, ...] = ()
    emerging_constraints: tuple[LoadingConstraintRecord, ...] = ()
    topology_consistent: bool = True
    topology_candidates: tuple[TopologyMismatchCandidate, ...] = ()
    bad_data_candidates: tuple[BadDataCandidate, ...] = ()
    anomaly_classification: GridAnomalyClassification = Field(
        default_factory=GridAnomalyClassification
    )
    ecrio_alerts: tuple[GridMonitoringAlertPayload, ...] = ()
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class GridObservabilityResponse(GridMindModel):
    """Per-bus observability map, uncertainty and ANSI status."""

    feeder_id: str = ""
    step: int = Field(default=0, ge=0)
    timestamp_utc: UtcDatetime = Field(default_factory=utc_now)
    summary: GridObservabilitySummary = Field(
        default_factory=GridObservabilitySummary
    )
    total_buses: int = Field(default=0, ge=0)
    direct_sensor_buses: int = Field(default=0, ge=0)
    pseudo_estimated_buses: int = Field(default=0, ge=0)
    direct_observability_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    source_counts: MeasurementSourceCounts = Field(
        default_factory=MeasurementSourceCounts
    )
    mean_posterior_sigma_direct_pu: float = Field(default=0.0, ge=0.0)
    mean_posterior_sigma_pseudo_pu: float = Field(default=0.0, ge=0.0)
    buses: tuple[BusObservabilityEntry, ...] = ()
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class TopologyAuditRequest(GridMindModel):
    """Read-only topology / bad-data audit injection request."""

    mode: Literal[
        "LIVE_CHECK", "INJECT_SENSOR_BIAS", "INJECT_SWITCH_MISMATCH"
    ] = "LIVE_CHECK"
    target_bus: str | None = None
    bias_pu: float = Field(default=0.10, ge=-0.25, le=0.25)
    target_switch: str | None = None


class TopologyAuditResponse(GridMindModel):
    """Result of one isolated topology consistency / bad-data audit."""

    audit_mode: Literal[
        "LIVE_CHECK", "INJECT_SENSOR_BIAS", "INJECT_SWITCH_MISMATCH"
    ]
    chi_square_passed: bool
    max_lnr: float = Field(ge=0.0)
    bad_data_candidates: tuple[BadDataCandidate, ...] = ()
    topology_candidates: tuple[TopologyMismatchCandidate, ...] = ()
    anomaly_mode: GridAnomalyMode = "NORMAL_STATE"
    anomaly_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    recommended_action: str = ""
    ecrio_alert_payload: GridMonitoringAlertPayload
    proprietary_sdk_used: Literal[False] = False
    topology_consistent: bool = True
    anomaly_class_probabilities: dict[str, float] = Field(default_factory=dict)
    chi_square_j: float = Field(default=0.0, ge=0.0)
    total_voltage_violations: int = Field(default=0, ge=0)
    unmetered_voltage_violations_caught: int = Field(default=0, ge=0)
    target_bus: str | None = None
    target_switch: str | None = None
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )


class NtlCaseActionResponse(GridMindModel):
    """Updated NTL inspection case plus the emitted MCPTT field transcript."""

    case: NtlInspectionCase
    case_id: str
    status: NtlInspectionStatus
    root_cause_class: NtlRootCauseClass
    recommended_team: NtlRecommendedTeam
    auto_disconnect: Literal[False] = False
    transcript: McpttEscalationTranscript
    transcripts: tuple[McpttEscalationTranscript, ...] = ()
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class ScenarioRunRequest(GridMindModel):
    """Replay one canonical scenario through the live edge pipeline."""

    scenario_id: Literal["scenario_a", "scenario_b", "scenario_c"]
    disconnect_step: int | None = Field(default=None, ge=0)
    reconnect_step: int | None = Field(default=None, ge=0)
    run_ntl_audit_at_end: bool = True


class ScenarioExecutionSummary(GridMindModel):
    """Aggregate result of one live scenario replay."""

    scenario_id: str
    feeder_id: str
    steps_executed: int = Field(ge=0)
    alerts_generated: int = Field(ge=0)
    escalations_generated: int = Field(ge=0)
    max_composite_risk_score: float = Field(ge=0.0, le=100.0)
    disconnect_step: int | None = None
    reconnect_step: int | None = None
    offline_alerts_buffered: int = Field(ge=0)
    reconnect_sync_report: SyncDrainReport | None = None
    duplicate_deliveries: int = Field(ge=0)
    final_connectivity_mode: ConnectivityMode
    mean_step_latency_ms: float = Field(ge=0.0)
    microgrid_advisories_buffered: int = Field(default=0, ge=0)
    microgrid_advisories_synced: int = Field(default=0, ge=0)
    microgrid_advisories_dropped: int = Field(default=0, ge=0)
    microgrid_advisories_duplicates: int = Field(default=0, ge=0)
    microgrid_advisories_pending: int = Field(default=0, ge=0)


class TopologyEdgeView(GridMindModel):
    """Compact topology edge view for downstream dashboard visualization."""

    name: str
    from_bus: str
    to_bus: str
    is_switch: bool
    is_closed: bool
    is_tie: bool = False


class ScenarioStepTrace(GridMindModel):
    """Compact per-step replay trace across all five coupled modules."""

    sim_step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    substation_import_kw: float
    total_pv_kw: float
    total_load_kw: float
    voltage_min_pu: float
    voltage_max_pu: float
    voltage_rmse_pu: float = Field(ge=0.0)
    observability_pct: float = Field(ge=0.0, le=100.0)
    bad_data_flags: tuple[str, ...] = ()
    bus_voltages_pu: dict[str, float] = Field(default_factory=dict)
    transformer_top_oil_c: float
    transformer_hot_spot_c: float
    transformer_aging_faa: float = Field(ge=0.0)
    transformer_risk_level: str
    transformer_anomaly_score: float = Field(ge=0.0, le=1.0)
    transformer_headroom_kva: float = Field(ge=0.0)
    transformer_health_index: float = Field(default=100.0, ge=0.0, le=100.0)
    transformer_fault_mode: str = "NORMAL"
    transformer_lol_pct: float = Field(default=0.0, ge=0.0)
    transformer_unbalance_pct: float = Field(default=0.0, ge=0.0)
    transformer_predicted_60m_c: float | None = None
    transformer_predicted_120m_c: float | None = None
    transformer_minutes_to_120c: float | None = Field(default=None, ge=0.0)
    flisr_fault_detected: bool
    flisr_fault_type: str | None = None
    flisr_suspected_section: str | None = None
    flisr_unserved_kw: float = Field(ge=0.0)
    flisr_restored_kw: float = Field(ge=0.0)
    flisr_radiality_verified: bool
    flisr_powerflow_verified: bool
    flisr_switching_steps: tuple[str, ...] = ()
    flisr_top_fault_segment: str | None = None
    flisr_customer_impact: CustomerImpactSummary | None = None
    flisr_protection_safety: ProtectionSafetyReport | None = None
    flisr_candidate_evaluations: tuple[FlisrCandidateEvaluation, ...] = ()
    flisr_onnx_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    ems_bess_net_kw: float
    ems_bess_mean_soc_pct: float = Field(ge=0.0, le=100.0)
    ems_flexible_load_shed_kw: float = Field(ge=0.0)
    ems_curtailment_kwh: float = Field(ge=0.0)
    ems_peak_reduction_pct: float
    ems_dispatch_permitted: bool
    composite_risk_score: float = Field(ge=0.0, le=100.0)
    dominant_module: str | None = None
    connectivity_mode: ConnectivityMode
    alerts_emitted_count: int = Field(ge=0)


class ScenarioTracePayload(GridMindModel):
    """Latest executed scenario replay trace for dashboard rendering."""

    scenario_id: str
    feeder_id: str
    summary: ScenarioExecutionSummary
    topology_edges: tuple[TopologyEdgeView, ...]
    steps: tuple[ScenarioStepTrace, ...]
    ntl_audit: NtlAuditEvent | None = None
    last_dispatch_plan: DispatchPlanEvent | None = None


_RISK_LEVEL_ORDER: dict[str, int] = {
    "NORMAL": 0,
    "ELEVATED": 1,
    "HIGH": 2,
    "CRITICAL": 3,
}


def _short_switch_name(switch_name: str) -> str:
    lowered = switch_name.lower()
    for prefix in ("line.", "switch."):
        if lowered.startswith(prefix):
            return switch_name[len(prefix) :]
    return switch_name


# --------------------------------------------------------------------------- #
# Builder helpers
# --------------------------------------------------------------------------- #
def _clip_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "\u2026"


def _tensor_view(spec: TensorSpec) -> PluginTensorSpecView:
    return PluginTensorSpecView(
        name=spec.name,
        dtype=str(spec.dtype),
        shape=tuple(spec.shape),
        feature_names=tuple(spec.feature_names) if spec.feature_names is not None else None,
    )


def _requires_operator_approval(alert: EcrioAlertEnvelope) -> bool:
    if alert.source_module is SourceModule.FAULT_FLISR:
        return True
    parts = [
        alert.summary,
        alert.mobile_card.root_cause_summary,
        alert.mobile_card.headline,
        *alert.mobile_card.inspection_checklist,
        *(step.short_instruction for step in alert.glass_steps.steps),
    ]
    return "OPERATOR APPROVAL REQUIRED" in " ".join(parts).upper()


class EcrioAdapterService:
    """Generic Ecrio-compatible adapter over the GRIDMIND edge runtime."""

    def __init__(
        self,
        config: EcrioAdapterConfig | None = None,
        *,
        db_path: str | Path | None = None,
        plugin_host: OnnxPluginHost | None = None,
        cloud_sink: CloudSyncSink | None = None,
        store: OfflineEdgeStore | None = None,
        resilience: OfflineResilienceManager | None = None,
        decision_config: DecisionEngineConfig | None = None,
        project_root: Path | None = None,
    ) -> None:
        self._project_root = (
            project_root if project_root is not None else _PROJECT_ROOT
        ).resolve()
        self._config = (
            config
            if config is not None
            else load_ecrio_adapter_config(self._project_root / "configs" / "ecrio_adapter.yaml")
        )
        self._decision_config = (
            decision_config
            if decision_config is not None
            else load_decision_engine_config(
                self._project_root / "configs" / "decision_engine.yaml"
            )
        )
        self._host = (
            plugin_host
            if plugin_host is not None
            else OnnxPluginHost(require_checksum=True)
        )
        self._ensure_default_plugins()

        if resilience is not None:
            self._resilience = resilience
            self._store = store if store is not None else resilience.store
            self._cloud_sink: CloudSyncSink = (
                cloud_sink if cloud_sink is not None else resilience.cloud_sink
            )
        else:
            if store is not None:
                self._store = store
            else:
                resolved_db = self._resolve_db_path(db_path)
                self._store = OfflineEdgeStore(
                    resolved_db,
                    busy_timeout_ms=self._decision_config.offline_sync.sqlite_busy_timeout_ms,
                )
            self._cloud_sink = cloud_sink if cloud_sink is not None else SimulatedCloudSink()
            self._resilience = OfflineResilienceManager(
                self._store, self._cloud_sink, self._decision_config.offline_sync
            )
        self._started_monotonic = time.monotonic()
        self._scenario_lock = threading.Lock()
        self._latest_trace: ScenarioTracePayload | None = None
        self._latest_fleet: TransformerFleetSummary | None = None
        self._ems_config = load_renewable_ems_config(
            self._project_root / "configs" / "renewable_ems.yaml"
        )
        self._microgrid_cloud_connected = (
            self._resilience.mode is not ConnectivityMode.OFFLINE
        )
        self._microgrid_offline_soc_reserve_pct: float | None = None
        self._microgrid_tariff_override_mode: Literal[
            "STANDARD_TOU", "PEAK_EVENT"
        ] = "STANDARD_TOU"
        self._microgrid_wind_enabled = bool(self._ems_config.wind.default_enabled)
        self._last_microgrid_status: MicrogridStatusSnapshot | None = None
        self._last_microgrid_schedule: MicrogridScheduleSnapshot | None = None
        self._last_grid_estimate: StateEstimateResult | None = None
        self._last_grid_audit: GridConstraintAudit | None = None
        self._last_grid_anomaly: GridAnomalyClassification | None = None
        self._last_grid_feeder_id: str = ""
        self._last_ntl_accounting: EnergyAccountingWaterfall | None = None
        self._last_ntl_zones: tuple[DtZoneEnergyBalance, ...] = ()
        self._last_ntl_feeder_id: str = ""
        self._last_ntl_step: int = 0
        self._last_ntl_timestamp: UtcDatetime | None = None
        self._last_unified_health: UnifiedPlatformHealthSnapshot | None = None
        self._latest_cross_module_directives: tuple[CrossModuleDirective, ...] | None = (
            None
        )
        self._interactive_controller: InteractiveSimulationController | None = None
        self._closed = False

    @classmethod
    def from_config(
        cls,
        config_path: str | Path | None = None,
        *,
        db_path: str | Path | None = None,
        plugin_host: OnnxPluginHost | None = None,
        cloud_sink: CloudSyncSink | None = None,
        decision_config: DecisionEngineConfig | None = None,
        project_root: Path | None = None,
    ) -> "EcrioAdapterService":
        """Build an adapter service from a config YAML path."""
        root = (project_root if project_root is not None else _PROJECT_ROOT).resolve()
        path = (
            Path(config_path)
            if config_path is not None
            else root / "configs" / "ecrio_adapter.yaml"
        )
        if not path.is_absolute():
            path = root / path
        config = load_ecrio_adapter_config(path)
        return cls(
            config,
            db_path=db_path,
            plugin_host=plugin_host,
            cloud_sink=cloud_sink,
            decision_config=decision_config,
            project_root=root,
        )

    def _resolve_db_path(self, db_path: str | Path | None) -> Path:
        raw = Path(db_path if db_path is not None else self._config.default_db_path)
        return raw if raw.is_absolute() else self._project_root / raw

    def _ensure_default_plugins(self) -> None:
        existing = {manifest.plugin_id for manifest in self._host.list_plugins()}
        for spec in self._config.default_plugins:
            if spec.name in existing:
                continue
            manifest_path = self._project_root / spec.manifest_path
            model_path = self._project_root / spec.model_path
            if not model_path.is_file():
                raise FileNotFoundError(f"ONNX model not found: {model_path}")
            if not manifest_path.is_file():
                raise FileNotFoundError(f"plugin manifest not found: {manifest_path}")
            manifest = self._host.load_plugin(manifest_path)
            if manifest.plugin_id != spec.name:
                raise ValueError(
                    f"manifest plugin_id '{manifest.plugin_id}' does not match "
                    f"configured plugin '{spec.name}'"
                )

    # ------------------------------ properties ------------------------------ #
    @property
    def config(self) -> EcrioAdapterConfig:
        return self._config

    @property
    def host(self) -> OnnxPluginHost:
        return self._host

    @property
    def plugin_host(self) -> OnnxPluginHost:
        return self._host

    @property
    def store(self) -> OfflineEdgeStore:
        return self._store

    @property
    def resilience(self) -> OfflineResilienceManager:
        return self._resilience

    @property
    def cloud_sink(self) -> CloudSyncSink:
        return self._cloud_sink

    @property
    def project_root(self) -> Path:
        return self._project_root

    @property
    def compatibility_profile(self) -> EcrioCompatibilityProfile:
        return EcrioCompatibilityProfile()

    # ------------------------------- heartbeat ------------------------------ #
    def heartbeat(self) -> EdgeGatewayHeartbeat:
        stats = self._store.get_store_stats()
        manifests = self._host.list_plugins()
        metrics = list(self._host.get_all_metrics().values())
        total_inferences = sum(item.total_inferences for item in metrics)
        total_errors = sum(item.error_count for item in metrics)
        status: Literal["HEALTHY", "DEGRADED"] = (
            "HEALTHY" if manifests and total_errors == 0 else "DEGRADED"
        )
        return EdgeGatewayHeartbeat(
            gateway_id=self._config.gateway_id,
            site_name=self._config.site_name,
            adapter_version=self._config.adapter_version,
            status=status,
            connectivity_mode=self._resilience.mode,
            loaded_plugins_count=len(manifests),
            plugin_names=tuple(manifest.plugin_id for manifest in manifests),
            onnx_total_inferences=total_inferences,
            onnx_total_errors=total_errors,
            pending_outbox_count=stats.pending_outbox,
            dead_letter_count=stats.dead_letter_outbox,
            total_alerts=stats.total_alerts,
            total_escalations=self._store.escalation_count(),
            sqlite_journal_mode=stats.journal_mode,
            uptime_seconds=max(0.0, time.monotonic() - self._started_monotonic),
            timestamp_utc=utc_now(),
            compatibility_profile=self.compatibility_profile,
        )

    # ------------------------------- plugins -------------------------------- #
    def _plugin_entry(self, manifest: ModelManifest) -> PluginRegistryEntry:
        metrics = self._host.get_metrics(manifest.plugin_id)
        return PluginRegistryEntry(
            plugin_name=manifest.plugin_id,
            model_version=manifest.version,
            sha256_checksum=manifest.sha256 or "",
            checksum_verified=manifest.sha256 is not None,
            execution_providers=tuple(self._host.providers),
            inputs=tuple(_tensor_view(spec) for spec in manifest.inputs),
            outputs=tuple(_tensor_view(spec) for spec in manifest.outputs),
            inference_count=metrics.total_inferences,
            error_count=metrics.error_count,
            p50_latency_ms=float(metrics.p50_latency_ms)
            if metrics.p50_latency_ms is not None
            else 0.0,
            p95_latency_ms=float(metrics.p95_latency_ms)
            if metrics.p95_latency_ms is not None
            else 0.0,
            max_latency_ms=float(metrics.max_latency_ms)
            if metrics.max_latency_ms is not None
            else 0.0,
        )

    def list_plugins(self) -> list[PluginRegistryEntry]:
        return [self._plugin_entry(manifest) for manifest in self._host.list_plugins()]

    def get_plugin(self, plugin_name: str) -> PluginRegistryEntry:
        for manifest in self._host.list_plugins():
            if manifest.plugin_id == plugin_name:
                return self._plugin_entry(manifest)
        raise PluginNotFoundError(f"ONNX plugin '{plugin_name}' is not loaded")

    def run_plugin_inference(
        self,
        plugin_name: str,
        inputs: dict[str, list[list[float]]] | PluginInferenceRequest,
    ) -> PluginInferenceResponse:
        """Run live ONNX inference through the verified plug-in host."""
        if self._closed:
            raise RuntimeError("EcrioAdapterService is closed")
        raw_inputs = inputs.inputs if isinstance(inputs, PluginInferenceRequest) else inputs
        if not raw_inputs:
            raise PluginSchemaError("inputs must contain at least one named tensor batch")
        arrays: dict[str, Array] = {}
        for tensor_name, rows in raw_inputs.items():
            try:
                array = np.asarray(rows, dtype=np.float32)
            except (TypeError, ValueError) as exc:
                raise PluginSchemaError(
                    f"input '{tensor_name}' must be a rectangular 2D float batch: {exc}"
                ) from exc
            if array.ndim != 2 or array.shape[0] <= 0:
                raise PluginSchemaError(
                    f"input '{tensor_name}' must be a non-empty 2D batch, got shape {array.shape}"
                )
            arrays[tensor_name] = array
        result = self._host.infer(plugin_name, arrays)
        manifest = next(
            (item for item in self._host.list_plugins() if item.plugin_id == plugin_name),
            None,
        )
        if manifest is None:
            raise PluginNotFoundError(f"ONNX plugin '{plugin_name}' is not loaded")
        outputs: dict[str, list[list[float]]] = {}
        for output_name, raw_value in result.outputs.items():
            arr = np.asarray(raw_value, dtype=np.float64)
            if arr.ndim == 1:
                rows64 = [[float(value)] for value in arr]
            elif arr.ndim == 2:
                rows64 = [[float(value) for value in row] for row in arr]
            else:
                reshaped = arr.reshape((arr.shape[0], -1))
                rows64 = [[float(value) for value in row] for row in reshaped]
            outputs[output_name] = rows64
        return PluginInferenceResponse(
            plugin_name=manifest.plugin_id,
            model_version=manifest.version,
            checksum_verified=manifest.sha256 is not None,
            latency_ms=max(0.0, float(result.latency_ms)),
            outputs=outputs,
            timestamp_utc=utc_now(),
        )

    # ------------------------ mobile / glass payloads ----------------------- #
    def _talkgroup_for_severity(self, severity: SeverityLevel) -> str:
        if severity is SeverityLevel.CRITICAL:
            return self._config.mcptt.control_room_talkgroup
        return self._config.mcptt.field_crew_talkgroup

    def _require_alert(self, alert_id: str) -> EcrioAlertEnvelope:
        alert = self._store.get_alert(alert_id)
        if alert is None:
            raise KeyError(f"alert '{alert_id}' not found")
        return alert

    def _resolve_alert(self, alert_or_id: str | EcrioAlertEnvelope) -> EcrioAlertEnvelope:
        if isinstance(alert_or_id, EcrioAlertEnvelope):
            return alert_or_id
        return self._require_alert(alert_or_id)

    def build_mobile_payload(self, alert: EcrioAlertEnvelope) -> EcrioMobilePayload:
        return EcrioMobilePayload(
            alert_id=alert.alert_id,
            timestamp_utc=alert.timestamp_utc,
            source_module=alert.source_module,
            severity=alert.severity,
            asset_id=alert.asset_id,
            sync_status=alert.sync_status,
            summary=alert.summary,
            mobile_card=alert.mobile_card,
            mcptt_talkgroup=self._talkgroup_for_severity(alert.severity),
            acknowledge_url=f"/api/v1/alerts/{alert.alert_id}/acknowledge",
            resolve_url=f"/api/v1/alerts/{alert.alert_id}/resolve",
        )

    def mobile_payload(
        self, alert_or_id: str | EcrioAlertEnvelope
    ) -> EcrioMobilePayload:
        return self.build_mobile_payload(self._resolve_alert(alert_or_id))

    def build_glass_payload(self, alert: EcrioAlertEnvelope) -> EcrioGlassPayload:
        if alert.source_module is SourceModule.FAULT_FLISR:
            safety_lock = _SAFETY_LOCK_FLISR
        elif alert.source_module is SourceModule.ENERGY_LOSS:
            safety_lock = _SAFETY_LOCK_NTL
        else:
            safety_lock = _SAFETY_LOCK_FIELD
        banner = alert.glass_steps.hud_banner or alert.mobile_card.headline
        return EcrioGlassPayload(
            alert_id=alert.alert_id,
            asset_id=alert.asset_id,
            severity=alert.severity,
            hud_banner=_clip_text(banner, 80),
            safety_lock_notice=safety_lock,
            glass_steps=tuple(alert.glass_steps.steps),
        )

    def glass_payload(
        self, alert_or_id: str | EcrioAlertEnvelope
    ) -> EcrioGlassPayload:
        return self.build_glass_payload(self._resolve_alert(alert_or_id))

    # ----------------------------- alert queries ---------------------------- #
    def get_alert(self, alert_id: str) -> EcrioAlertEnvelope | None:
        return self._store.get_alert(alert_id)

    def list_alerts(
        self,
        feeder_id: str | None = None,
        sync_status: SyncStatus | None = None,
        severity: SeverityLevel | None = None,
        limit: int = 100,
    ) -> list[EcrioAlertEnvelope]:
        return self._store.list_alerts(
            feeder_id=feeder_id,
            sync_status=sync_status,
            severity=severity,
            limit=limit,
        )

    def acknowledge_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        current = self._require_alert(alert_id)
        if current.sync_status is SyncStatus.RESOLVED:
            raise AdapterStateError(
                f"alert '{alert_id}' is already RESOLVED and cannot be acknowledged"
            )
        updated = self._store.acknowledge_alert(alert_id, operator_id, notes)
        transcript = self._build_acknowledgment_transcript(updated, operator_id, notes)
        self._persist_escalation(transcript)
        return updated

    def resolve_alert(
        self, alert_id: str, operator_id: str, notes: str = ""
    ) -> EcrioAlertEnvelope:
        current = self._require_alert(alert_id)
        if current.sync_status is SyncStatus.RESOLVED:
            raise AdapterStateError(f"alert '{alert_id}' is already RESOLVED")
        return self._store.resolve_alert(alert_id, operator_id, notes)

    # --------------------------- MCPTT escalations -------------------------- #
    def _delivery_status(self) -> _DELIVERY_STATUS:
        if self._resilience.mode is ConnectivityMode.OFFLINE:
            return "BUFFERED_OFFLINE"
        return "DELIVERED"

    def _escalation_id(
        self,
        alert_id: str,
        sender_role: str,
        channel_type: str,
        message_text: str,
    ) -> str:
        key = f"mcptt|{alert_id}|{sender_role}|{channel_type}|{message_text}"
        return str(uuid.uuid5(GRIDMIND_NAMESPACE_UUID, key))

    def _route_for_severity(
        self, severity: SeverityLevel
    ) -> tuple[_LOCK_TYPE, str, tuple[str, ...]]:
        if severity is SeverityLevel.CRITICAL:
            return (
                "MCPTT_PTT",
                self._config.mcptt.control_room_talkgroup,
                ("CONTROL_ROOM", "FIELD_CREW"),
            )
        if severity is SeverityLevel.HIGH:
            return (
                "IMS_SIP",
                self._config.mcptt.field_crew_talkgroup,
                ("CONTROL_ROOM", "FIELD_CREW"),
            )
        return (
            "RCS_FALLBACK",
            self._config.mcptt.field_crew_talkgroup,
            ("FIELD_CREW",),
        )

    def _persist_escalation(self, transcript: McpttEscalationTranscript) -> bool:
        return self._store.save_escalation(
            transcript.escalation_id,
            transcript.alert_id,
            transcript.timestamp_utc,
            transcript.model_dump_json(),
        )

    def escalate_alert(
        self, alert: EcrioAlertEnvelope
    ) -> McpttEscalationTranscript | None:
        """Generate & persist an MCPTT escalation transcript for an alert."""
        if alert.severity not in self._config.mcptt.escalate_severities:
            return None
        channel_type, talkgroup_id, recipient_roles = self._route_for_severity(
            alert.severity
        )
        requires_approval = _requires_operator_approval(alert)
        message_text = (
            f"{alert.severity.value} {alert.source_module.value} alert on "
            f"{alert.asset_id}: {alert.summary}"
        )
        transcript = McpttEscalationTranscript(
            escalation_id=self._escalation_id(
                alert.alert_id, "GRIDMIND_EDGE_AI", channel_type, message_text
            ),
            alert_id=alert.alert_id,
            timestamp_utc=alert.timestamp_utc,
            talkgroup_id=talkgroup_id,
            channel_type=channel_type,
            severity=alert.severity,
            asset_id=alert.asset_id,
            sender_role="GRIDMIND_EDGE_AI",
            recipient_roles=recipient_roles,
            message_text=message_text,
            requires_operator_approval=requires_approval,
            auto_disconnect=False,
            delivery_latency_ms=self._config.mcptt.simulated_delivery_latency_ms,
            delivery_status=self._delivery_status(),
        )
        self._persist_escalation(transcript)
        return transcript

    def _build_acknowledgment_transcript(
        self, alert: EcrioAlertEnvelope, operator_id: str, notes: str
    ) -> McpttEscalationTranscript:
        channel_type: _LOCK_TYPE = "IMS_SIP"
        talkgroup_id = self._config.mcptt.field_crew_talkgroup
        detail = notes if notes else "acknowledged; field crew dispatched"
        message_text = (
            f"Control room ({operator_id}) acknowledged {alert.alert_id} on "
            f"{alert.asset_id}: {detail}"
        )
        timestamp = alert.acknowledged_at_utc or utc_now()
        return McpttEscalationTranscript(
            escalation_id=self._escalation_id(
                alert.alert_id, "CONTROL_ROOM", channel_type, message_text
            ),
            alert_id=alert.alert_id,
            timestamp_utc=timestamp,
            talkgroup_id=talkgroup_id,
            channel_type=channel_type,
            severity=alert.severity,
            asset_id=alert.asset_id,
            sender_role="CONTROL_ROOM",
            recipient_roles=("FIELD_CREW",),
            message_text=message_text,
            requires_operator_approval=_requires_operator_approval(alert),
            auto_disconnect=False,
            delivery_latency_ms=self._config.mcptt.simulated_delivery_latency_ms,
            delivery_status=self._delivery_status(),
        )

    def list_escalations(
        self, alert_id: str | None = None, limit: int = 100
    ) -> list[McpttEscalationTranscript]:
        payloads = self._store.list_escalation_payloads(alert_id=alert_id, limit=limit)
        return [
            McpttEscalationTranscript.model_validate_json(payload) for payload in payloads
        ]

    # ---------------------------- connectivity ------------------------------ #
    def get_connectivity_status(
        self, sync_report: SyncDrainReport | None = None
    ) -> ConnectivityStatusResponse:
        stats = self._store.get_store_stats()
        return ConnectivityStatusResponse(
            connectivity_mode=self._resilience.mode,
            pending_outbox_count=stats.pending_outbox,
            synced_outbox_count=stats.synced_outbox,
            dead_letter_count=stats.dead_letter_outbox,
            total_alerts=stats.total_alerts,
            sync_report=sync_report,
            audit_trail=tuple(self._store.list_connectivity_audit()),
        )

    def set_connectivity(
        self, mode: ConnectivityMode, reason: str = "operator_request"
    ) -> ConnectivityStatusResponse:
        if mode is ConnectivityMode.SYNCING:
            raise AdapterStateError(
                "SYNCING is an internal transient state and cannot be set manually"
            )
        if mode is ConnectivityMode.OFFLINE:
            if isinstance(self._cloud_sink, SimulatedCloudSink):
                self._cloud_sink.is_reachable = False
            self._resilience.set_offline(reason)
            return self.get_connectivity_status()
        if isinstance(self._cloud_sink, SimulatedCloudSink):
            self._cloud_sink.is_reachable = True
        if self._resilience.mode is ConnectivityMode.OFFLINE:
            report = self._resilience.reconnect_and_sync(reason)
        else:
            report = self._resilience.sync_pending()
        return self.get_connectivity_status(sync_report=report)

    def sync_pending(self) -> SyncDrainReport:
        return self._resilience.sync_pending()

    # ----------------------------- scenario run ----------------------------- #
    def _scenario_path(self, scenario_id: str) -> Path:
        mapping = {
            "scenario_a": self._config.scenarios.scenario_a,
            "scenario_b": self._config.scenarios.scenario_b,
            "scenario_c": self._config.scenarios.scenario_c,
        }
        raw = mapping.get(scenario_id)
        if raw is None:
            raise AdapterValidationError(f"unknown scenario_id '{scenario_id}'")
        path = Path(raw)
        return path if path.is_absolute() else self._project_root / path

    def _build_pipeline(self, runner: ScenarioRunner) -> GridMindEdgePipeline:
        root = self._project_root
        host = self._host
        flisr_config_raw = load_flisr_config(root / "configs" / "flisr.yaml")
        feeder_buses = {bus.lower() for bus in runner.engine.bus_names}
        valid_ties = [
            tie
            for tie in flisr_config_raw.tie_switches
            if tie.bus1.lower() in feeder_buses and tie.bus2.lower() in feeder_buses
        ]
        flisr_config = flisr_config_raw.model_copy(update={"tie_switches": valid_ties})
        flisr = FlisrCoordinator(
            runner.engine,
            flisr_config,
            plugin_host=self._host,
            project_root=root,
        )
        est_config = load_state_estimation_config(root / "configs" / "state_estimation.yaml")
        estimator = ThreePhaseWLSEstimator(
            ThreePhaseNetworkModel(runner.engine, flisr.base_snapshot), est_config
        )
        thermal_config = load_c5791_config(root / "configs" / "transformer_c5791.yaml")
        intel_config = load_transformer_intel_config(
            root / "configs" / "transformer_intel.yaml"
        )
        monitor = TransformerIntelligenceMonitor(
            host, thermal_config, intel_config, project_root=root
        )
        ems_config = load_renewable_ems_config(root / "configs" / "renewable_ems.yaml")
        ems = RenewableEmsCoordinator.from_base_snapshot(
            ems_config,
            root / runner.config.feeder_config_path,
            host,
            flisr.base_snapshot,
            project_root=root,
        )
        loss_config = load_energy_loss_config(root / "configs" / "energy_loss.yaml")
        account_base_kw = {
            name: float(kw)
            for name, (_bus, kw) in runner.engine.get_load_kw_by_name().items()
        }
        ntl = NtlCoordinator(
            loss_config,
            host,
            account_base_kw=account_base_kw,
            project_root=root,
            topology_edges=runner.engine.get_topology_edges(),
            source_bus=runner.engine.source_bus,
        )
        fusion = DecisionFusionEngine(self._decision_config)
        return GridMindEdgePipeline(
            runner=runner,
            config=self._decision_config,
            plugin_host=host,
            estimator=estimator,
            transformer_monitor=monitor,
            flisr_coordinator=flisr,
            ems_coordinator=ems,
            ntl_coordinator=ntl,
            fusion_engine=fusion,
            store=self._store,
            resilience=self._resilience,
            ntl_window_steps=loss_config.window_steps,
            owns_store=False,
        )

    def _duplicate_delivery_count(self) -> int:
        return int(getattr(self._cloud_sink, "duplicate_delivery_count", 0))

    def _build_step_trace(self, output: EdgeStepOutput) -> ScenarioStepTrace:
        frame = output.frame
        estimate = output.state_estimate
        decision = output.decision
        plan = output.dispatch_plan
        flisr = output.flisr_plan

        phase_values = [
            float(value)
            for phases in estimate.estimated_voltages_pu.values()
            for value in phases.values()
        ]
        voltage_min = min(phase_values) if phase_values else 0.0
        voltage_max = max(phase_values) if phase_values else 0.0
        bus_voltages: dict[str, float] = {}
        for bus_id, phases in estimate.estimated_voltages_pu.items():
            if phases:
                bus_voltages[bus_id] = float(sum(phases.values()) / len(phases))

        risk_events: list[TransformerRiskEvent] = list(output.transformer_risks)
        top_oil_c = 0.0
        hot_spot_c = 0.0
        aging_faa = 0.0
        risk_level = "NORMAL"
        anomaly_score = 0.0
        headroom_kva = 0.0
        health_index = 100.0
        fault_mode = "NORMAL"
        lol_pct = 0.0
        unbalance_pct = 0.0
        predicted_60m_c: float | None = None
        predicted_120m_c: float | None = None
        minutes_to_120c: float | None = None
        if risk_events:
            worst_risk = max(
                risk_events,
                key=lambda event: (
                    _RISK_LEVEL_ORDER.get(event.risk_level.value, 0),
                    event.hot_spot_c,
                    event.asset_id,
                ),
            )
            top_oil_c = float(worst_risk.top_oil_c)
            hot_spot_c = float(worst_risk.hot_spot_c)
            aging_faa = float(worst_risk.aging_factor_faa)
            risk_level = worst_risk.risk_level.value
            anomaly_score = float(worst_risk.anomaly_score)
            headroom_kva = float(worst_risk.recommended_headroom_kva)
            health_index = float(worst_risk.health_index)
            fault_mode = worst_risk.fault_mode.value
            lol_pct = float(worst_risk.cumulative_lol_pct)
            unbalance_pct = float(worst_risk.phase_unbalance_pct)
            predicted_60m_c = worst_risk.predicted_hotspot_60m_c
            predicted_120m_c = worst_risk.predicted_hotspot_120m_c
            minutes_to_120c = worst_risk.estimated_minutes_to_120c
        elif frame.transformers:
            worst_reading = max(
                frame.transformers.values(), key=lambda reading: reading.hot_spot_temp_c
            )
            top_oil_c = float(worst_reading.top_oil_temp_c)
            hot_spot_c = float(worst_reading.hot_spot_temp_c)
            aging_faa = float(worst_reading.aging_factor_faa)
            unbalance_pct = float(worst_reading.phase_unbalance_pct)

        pv_kw = float(sum(frame.pv_outputs_kw.values()))
        bess_kw = float(sum(frame.bess_power_kw.values()))
        gross_load_kw = max(
            0.0,
            float(frame.substation_p_kw) + pv_kw + bess_kw - float(frame.technical_losses_kw),
        )

        ordered_switching = sorted(flisr.switching_sequence, key=lambda item: item.order)
        switching_steps = tuple(
            f"{item.action} {_short_switch_name(item.switch_name)}"
            for item in ordered_switching
        )
        soc_values = [float(value) for value in frame.bess_soc_pct.values()]
        mean_soc = statistics.mean(soc_values) if soc_values else 0.0
        bess_step0_values = [
            float(schedule[0]) for schedule in plan.bess_setpoints_kw.values() if schedule
        ]
        shed_step0_values = [
            float(schedule[0])
            for schedule in plan.flexible_load_shed_kw.values()
            if schedule
        ]
        rmse_value = (
            float(estimate.voltage_rmse_pu)
            if estimate.voltage_rmse_pu is not None
            else 0.0
        )
        return ScenarioStepTrace(
            sim_step=frame.sim_step,
            timestamp_utc=frame.timestamp_utc,
            substation_import_kw=float(frame.substation_p_kw),
            total_pv_kw=pv_kw,
            total_load_kw=gross_load_kw,
            voltage_min_pu=float(voltage_min),
            voltage_max_pu=float(voltage_max),
            voltage_rmse_pu=rmse_value,
            observability_pct=float(estimate.observability_pct),
            bad_data_flags=tuple(str(flag) for flag in estimate.bad_data_flags),
            bus_voltages_pu=bus_voltages,
            transformer_top_oil_c=top_oil_c,
            transformer_hot_spot_c=hot_spot_c,
            transformer_aging_faa=aging_faa,
            transformer_risk_level=risk_level,
            transformer_anomaly_score=anomaly_score,
            transformer_headroom_kva=headroom_kva,
            transformer_health_index=health_index,
            transformer_fault_mode=fault_mode,
            transformer_lol_pct=lol_pct,
            transformer_unbalance_pct=unbalance_pct,
            transformer_predicted_60m_c=predicted_60m_c,
            transformer_predicted_120m_c=predicted_120m_c,
            transformer_minutes_to_120c=minutes_to_120c,
            flisr_fault_detected=bool(flisr.fault_detected),
            flisr_fault_type=flisr.fault_type.value if flisr.fault_detected else None,
            flisr_suspected_section=(
                flisr.suspected_section if flisr.fault_detected else None
            ),
            flisr_unserved_kw=float(flisr.unserved_kw),
            flisr_restored_kw=float(flisr.restored_kw),
            flisr_radiality_verified=bool(flisr.radiality_verified),
            flisr_powerflow_verified=bool(flisr.powerflow_verified),
            flisr_switching_steps=switching_steps,
            flisr_top_fault_segment=(
                flisr.candidate_fault_locations[0].line_name
                if flisr.fault_detected and flisr.candidate_fault_locations
                else None
            ),
            flisr_customer_impact=(
                flisr.customer_impact if flisr.fault_detected else None
            ),
            flisr_protection_safety=(
                flisr.protection_safety if flisr.fault_detected else None
            ),
            flisr_candidate_evaluations=(
                flisr.candidate_plans_evaluated if flisr.fault_detected else ()
            ),
            flisr_onnx_confidence=flisr.onnx_fault_confidence,
            ems_bess_net_kw=float(sum(bess_step0_values)),
            ems_bess_mean_soc_pct=float(mean_soc),
            ems_flexible_load_shed_kw=float(sum(shed_step0_values)),
            ems_curtailment_kwh=float(plan.expected_curtailment_kwh),
            ems_peak_reduction_pct=float(plan.expected_peak_reduction_pct),
            ems_dispatch_permitted=bool(decision.ems_dispatch_permitted),
            composite_risk_score=float(decision.composite_risk_score),
            dominant_module=(
                decision.dominant_module.value
                if decision.dominant_module is not None
                else None
            ),
            connectivity_mode=self._resilience.mode,
            alerts_emitted_count=len(decision.alerts),
        )

    def run_scenario(self, request: ScenarioRunRequest) -> ScenarioExecutionSummary:
        """Replay a canonical scenario through the live 5-module pipeline."""
        if (
            request.disconnect_step is not None
            and request.reconnect_step is not None
            and request.reconnect_step <= request.disconnect_step
        ):
            raise AdapterValidationError(
                f"reconnect_step ({request.reconnect_step}) must be greater than "
                f"disconnect_step ({request.disconnect_step})"
            )
        scenario_path = self._scenario_path(request.scenario_id)
        if not scenario_path.is_file():
            raise AdapterValidationError(f"scenario configuration not found: {scenario_path}")
        with self._scenario_lock:
            self._dispose_interactive_controller()
            return self._execute_scenario(request, scenario_path)

    def _execute_scenario(
        self, request: ScenarioRunRequest, scenario_path: Path
    ) -> ScenarioExecutionSummary:
        scenario_config = load_scenario_config(scenario_path)
        broker = InMemoryTelemetryBroker()
        broker.connect()
        publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
        subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind")
        runner = ScenarioRunner(
            scenario_config, project_root=self._project_root, publisher=publisher
        )
        wind_injected = False
        if self._microgrid_wind_enabled:
            feeder_buses = {bus.lower() for bus in runner.engine.bus_names}
            if self._ems_config.wind.bus.lower() in feeder_buses:
                runner.enable_microgrid_wind(
                    bus=self._ems_config.wind.bus,
                    kv=self._ems_config.wind.kv,
                    rated_kw=self._ems_config.wind.rated_kw,
                    name=self._ems_config.wind.name,
                )
                wind_injected = True
        pipeline = self._build_pipeline(runner)
        pipeline.ems_coordinator.set_connectivity(
            cloud_connected=self._microgrid_cloud_connected,
            offline_soc_reserve_pct=self._microgrid_offline_soc_reserve_pct,
        )
        pipeline.ems_coordinator.set_wind_enabled(wind_injected)
        pipeline.ems_coordinator.set_tariff_override_mode(
            self._microgrid_tariff_override_mode
        )
        outputs: list[EdgeStepOutput] = []
        traces: list[ScenarioStepTrace] = []
        offline_alerts_buffered = 0
        escalations_generated = 0
        reconnect_report: SyncDrainReport | None = None
        active_incidents: dict[tuple[str, str], tuple[int, str]] = {}
        last_step = scenario_config.num_steps - 1
        microgrid_buffered = 0
        microgrid_duplicates = 0

        def on_frame(frame: TelemetryFrame) -> None:
            nonlocal offline_alerts_buffered, escalations_generated, reconnect_report
            nonlocal microgrid_buffered, microgrid_duplicates
            if request.disconnect_step is not None and frame.sim_step == request.disconnect_step:
                if isinstance(self._cloud_sink, SimulatedCloudSink):
                    self._cloud_sink.is_reachable = False
                self._resilience.set_offline("scenario_disconnect")
            if request.reconnect_step is not None and frame.sim_step == request.reconnect_step:
                if isinstance(self._cloud_sink, SimulatedCloudSink):
                    self._cloud_sink.is_reachable = True
                if self._resilience.mode is ConnectivityMode.OFFLINE:
                    reconnect_report = self._resilience.reconnect_and_sync(
                        "scenario_reconnect"
                    )
                else:
                    reconnect_report = self._resilience.sync_pending()
            output = pipeline.process_frame(
                frame,
                run_ntl_audit=(
                    request.run_ntl_audit_at_end and frame.sim_step == last_step
                ),
            )
            outputs.append(output)
            if output.grid_audit is not None:
                self._last_grid_estimate = output.state_estimate
                self._last_grid_audit = output.grid_audit
                self._last_grid_anomaly = output.grid_anomaly
                self._last_grid_feeder_id = frame.feeder_id
            microgrid_buffered += output.microgrid_advisories_queued
            microgrid_duplicates += output.microgrid_advisories_duplicate
            traces.append(self._build_step_trace(output))
            plan = output.flisr_plan
            if plan.fault_detected:
                section = plan.suspected_section or "unknown_section"
                incident_key = (section, plan.fault_type.value)
                if incident_key not in active_incidents:
                    incident_id = deterministic_flisr_incident_id(
                        frame.feeder_id,
                        section,
                        plan.fault_type.value,
                        frame.sim_step,
                    )
                    incident = FlisrIncidentRecord(
                        incident_id=incident_id,
                        feeder_id=frame.feeder_id,
                        detected_step=frame.sim_step,
                        timestamp_utc=frame.timestamp_utc,
                        status=FlisrIncidentStatus.AWAITING_APPROVAL,
                        plan=plan,
                        switching_authorized=False,
                    )
                    self._store.save_flisr_incident(incident)
                    active_incidents[incident_key] = (frame.sim_step, incident_id)
            else:
                active_incidents.clear()
            if self._resilience.mode is ConnectivityMode.OFFLINE:
                offline_alerts_buffered += len(output.decision.alerts)
            for alert in output.decision.alerts:
                transcript = self.escalate_alert(alert)
                if transcript is not None:
                    escalations_generated += 1

        subscriber.subscribe(on_frame)
        runner.run()
        if not outputs:
            raise AdapterValidationError("scenario produced no telemetry frames")
        total_alerts = sum(len(output.decision.alerts) for output in outputs)
        max_risk = max(output.decision.composite_risk_score for output in outputs)
        latencies = [output.pipeline_latency_ms for output in outputs]
        microgrid_synced = (
            reconnect_report.microgrid_advisories_synced
            if reconnect_report is not None
            else 0
        )
        microgrid_pending = self._store.pending_microgrid_advisory_count()
        microgrid_dropped = (
            max(0, microgrid_buffered - microgrid_synced)
            if reconnect_report is not None
            else 0
        )
        report_duplicates = (
            reconnect_report.microgrid_advisories_duplicates
            if reconnect_report is not None
            else 0
        )
        summary = ScenarioExecutionSummary(
            scenario_id=request.scenario_id,
            feeder_id=outputs[0].frame.feeder_id,
            steps_executed=len(outputs),
            alerts_generated=total_alerts,
            escalations_generated=escalations_generated,
            max_composite_risk_score=float(max_risk),
            disconnect_step=request.disconnect_step,
            reconnect_step=request.reconnect_step,
            offline_alerts_buffered=offline_alerts_buffered,
            reconnect_sync_report=reconnect_report,
            duplicate_deliveries=self._duplicate_delivery_count(),
            final_connectivity_mode=self._resilience.mode,
            mean_step_latency_ms=float(statistics.mean(latencies)),
            microgrid_advisories_buffered=microgrid_buffered,
            microgrid_advisories_synced=microgrid_synced,
            microgrid_advisories_dropped=microgrid_dropped,
            microgrid_advisories_duplicates=max(
                microgrid_duplicates, report_duplicates
            ),
            microgrid_advisories_pending=microgrid_pending,
        )
        self._microgrid_cloud_connected = (
            pipeline.ems_coordinator.cloud_connected
            and self._resilience.mode is not ConnectivityMode.OFFLINE
        )
        self._last_microgrid_status = pipeline.ems_coordinator.status_snapshot()
        self._last_microgrid_schedule = pipeline.ems_coordinator.last_schedule
        topology_edges = tuple(
            TopologyEdgeView(
                name=edge.element_name,
                from_bus=edge.bus1,
                to_bus=edge.bus2,
                is_switch=bool(edge.is_switch),
                is_closed=bool(edge.is_closed),
                is_tie=bool(edge.normally_open),
            )
            for edge in runner.engine.get_topology_edges()
        )
        final_ntl_audit = next(
            (output.ntl_audit for output in reversed(outputs) if output.ntl_audit is not None),
            None,
        )
        if final_ntl_audit is not None and final_ntl_audit.accounting is not None:
            self._last_ntl_accounting = final_ntl_audit.accounting
            self._last_ntl_zones = tuple(final_ntl_audit.dt_zones)
            self._last_ntl_feeder_id = final_ntl_audit.feeder_id
            self._last_ntl_step = int(outputs[-1].frame.sim_step)
            self._last_ntl_timestamp = outputs[-1].frame.timestamp_utc
        fleet = pipeline.transformer_monitor.get_fleet_summary()
        self._latest_fleet = fleet if fleet.total_assets > 0 else None
        all_directives = tuple(
            directive
            for output in outputs
            for directive in output.cross_module_directives
        )
        self._latest_cross_module_directives = all_directives
        latest_health = next(
            (
                output.unified_health
                for output in reversed(outputs)
                if output.unified_health is not None
            ),
            None,
        )
        if latest_health is not None:
            self._last_unified_health = latest_health.model_copy(
                update={"scenario_id": request.scenario_id}
            )
        self._latest_trace = ScenarioTracePayload(
            scenario_id=request.scenario_id,
            feeder_id=summary.feeder_id,
            summary=summary,
            topology_edges=topology_edges,
            steps=tuple(traces),
            ntl_audit=final_ntl_audit,
            last_dispatch_plan=outputs[-1].dispatch_plan,
        )
        return summary

    def get_latest_trace(self) -> ScenarioTracePayload | None:
        """Return the most recent scenario replay trace, if any."""
        return self._latest_trace

    # --------------------- unified platform API (Pillar U) ------------------ #
    @staticmethod
    def _default_module_summaries() -> dict[str, dict[str, object]]:
        return {
            "M1": {
                "fleet_min_health_index": 100.0,
                "fleet_mean_health_index": 100.0,
                "assets_at_risk_count": 0,
                "total_assets": 0,
                "max_cumulative_lol_pct": 0.0,
                "worst_risk_level": "NORMAL",
                "worst_hot_spot_c": 0.0,
                "module_score": 100.0,
            },
            "M2": {
                "fault_detected": False,
                "fault_type": "NONE",
                "suspected_section": "",
                "unserved_kw": 0.0,
                "restored_kw": 0.0,
                "radiality_verified": True,
                "powerflow_verified": True,
                "requires_operator_approval": True,
                "flisr_incidents_total": 0,
                "saidi_minutes_saved": 0.0,
                "module_score": 100.0,
            },
            "M3": {
                "operating_condition": "NORMAL_GRID_CONNECTED",
                "cumulative_savings_usd": 0.0,
                "bess_efc_cumulative": 0.0,
                "offline_autonomy_active": False,
                "cloud_connected": True,
                "energy_obligation_met": True,
                "bess_soc_pct": 50.0,
                "bess_power_kw": 0.0,
                "milp_solve_ms": 0.0,
                "constraint_autonomy_score": 100.0,
                "module_score": 100.0,
            },
            "M4": {
                "direct_observability_pct": 0.0,
                "observability_pct": 0.0,
                "voltage_rmse_pu": None,
                "anomaly_mode": "NORMAL_STATE",
                "chi_square_passed": True,
                "max_lnr": 0.0,
                "v_min_pu": 1.0,
                "v_max_pu": 1.0,
                "max_reverse_flow_kw": 0.0,
                "topology_consistent": True,
                "bad_data_flag_count": 0,
                "wls_observability_integrity_score": 100.0,
                "module_score": 100.0,
            },
            "M5": {
                "atc_loss_pct": 0.0,
                "suspected_ntl_pct": 0.0,
                "billing_efficiency_pct": 0.0,
                "residual_unaccounted_kwh": 0.0,
                "attributed_suspected_ntl_kwh": 0.0,
                "commercial_billing_gap_kwh": 0.0,
                "open_audit_cases": 0,
                "total_audit_cases": 0,
                "energy_accounting_health_score": 100.0,
                "der_accounting_sync_applied": False,
                "auto_disconnect": False,
                "module_score": 100.0,
            },
        }

    def get_unified_overview(self) -> UnifiedPlatformHealthSnapshot:
        """Return the composite five-module unified platform health snapshot."""
        stats = self._store.get_store_stats()
        clouds = self._resilience.mode is not ConnectivityMode.OFFLINE
        registered_plugins = len(self._host.list_plugins())
        if self._last_unified_health is not None:
            return self._last_unified_health.model_copy(
                update={
                    "offline_wal_pending": int(stats.pending_outbox),
                    "cloud_connected": bool(clouds),
                    "registered_onnx_plugins": int(registered_plugins),
                }
            )
        return UnifiedPlatformHealthSnapshot(
            feeder_id="",
            scenario_id="",
            step=0,
            timestamp=utc_now(),
            platform_health_score=100.0,
            platform_status="OPTIMAL",
            module_summaries=self._default_module_summaries(),
            active_feedback_loops=[],
            total_cross_module_directives=0,
            registered_onnx_plugins=int(registered_plugins),
            offline_wal_pending=int(stats.pending_outbox),
            cloud_connected=bool(clouds),
            safety_invariants={
                "software_only": True,
                "human_in_the_loop_flisr": True,
                "audit_only_ntl": True,
                "proprietary_sdk_used": False,
            },
            integration_mode="GENERIC_OPEN_API_EMULATION",
            proprietary_sdk_used=False,
        )

    def get_unified_decisions(
        self,
        *,
        loop_code: str | None = None,
        source_module: str = "ALL",
        limit: int = 50,
    ) -> UnifiedDecisionLogResponse:
        """Return filtered cross-module decision traces for the latest run."""
        allowed_sources = {"ALL", "M1", "M2", "M3", "M4", "M5"}
        if source_module not in allowed_sources:
            raise AdapterValidationError(
                f"unknown source_module filter '{source_module}'"
            )
        if limit < 1 or limit > 200:
            raise AdapterValidationError("limit must lie in [1, 200]")
        source: tuple[CrossModuleDirective, ...]
        if self._latest_cross_module_directives is not None:
            source = self._latest_cross_module_directives
        else:
            source = tuple(
                self._store.list_cross_module_directives(limit=100_000)
            )
        filtered = [
            item
            for item in source
            if (source_module == "ALL" or item.source_module == source_module)
            and (loop_code is None or item.loop_code == loop_code)
        ]
        loop_counts = {str(code): 0 for code in CROSS_MODULE_LOOP_CODES}
        for item in filtered:
            loop_counts[str(item.loop_code)] = loop_counts.get(str(item.loop_code), 0) + 1
        return UnifiedDecisionLogResponse(
            total_count=len(filtered),
            loop_counts=loop_counts,
            decisions=filtered[:limit],
            integration_mode="GENERIC_OPEN_API_EMULATION",
            proprietary_sdk_used=False,
        )

    def get_transformer_fleet(self) -> TransformerFleetSummary | None:
        """Return the most recent ranked transformer fleet health snapshot, if any."""
        return self._latest_fleet

    # ---------------------- grid monitoring / M4 API ----------------------- #
    @staticmethod
    def _grid_recommended_action(mode: str) -> str:
        mapping = {
            "NORMAL_STATE": (
                "No action required; continue normal monitoring and periodic "
                "sensor-health audits."
            ),
            "SENSOR_BAD_DATA_OR_BIAS": (
                "Quarantine the flagged sensor channel and dispatch field meter "
                "verification; do not trust biased readings for dispatch."
            ),
            "TOPOLOGY_MISMATCH": (
                "Verify field switch status against the topology model and inspect "
                "the mismatched switch; do not auto-execute switching."
            ),
            "VOLTAGE_OR_REVERSE_FLOW_STRESS": (
                "Review voltage and reverse-flow constraints and adjust local "
                "DER/BESS or flexible-load dispatch."
            ),
            "PHASE_UNBALANCE_OR_OVERLOAD": (
                "Review phase balancing and transformer/line loading headroom; "
                "schedule phase rebalancing or load transfer."
            ),
        }
        return mapping.get(
            mode, "Review grid monitoring diagnostics and operator recommendations."
        )

    @staticmethod
    def _grid_severity(mode: str) -> SeverityLevel:
        if mode in ("TOPOLOGY_MISMATCH", "VOLTAGE_OR_REVERSE_FLOW_STRESS"):
            return SeverityLevel.HIGH
        if mode in ("SENSOR_BAD_DATA_OR_BIAS", "PHASE_UNBALANCE_OR_OVERLOAD"):
            return SeverityLevel.WARNING
        return SeverityLevel.INFO

    @staticmethod
    def _grid_alert_id(
        feeder_id: str,
        step: int,
        mode: str,
        tag: str,
        asset_id: str,
    ) -> str:
        return str(
            uuid.uuid5(
                GRIDMIND_NAMESPACE_UUID,
                f"grid_monitoring|{feeder_id}|{step}|{mode}|{tag}|{asset_id}",
            )
        )

    def _grid_monitoring_alerts(
        self,
        *,
        feeder_id: str,
        step: int,
        timestamp: UtcDatetime,
        audit: GridConstraintAudit,
        anomaly: GridAnomalyClassification,
    ) -> tuple[GridMonitoringAlertPayload, ...]:
        if anomaly.mode == "NORMAL_STATE":
            return ()
        severity = self._grid_severity(anomaly.mode)
        recommendation = self._grid_recommended_action(anomaly.mode)
        asset = (
            audit.topology_candidates[0].switch_id
            if anomaly.mode == "TOPOLOGY_MISMATCH" and audit.topology_candidates
            else (
                next(
                    (
                        candidate.bus_id
                        for candidate in audit.bad_data_candidates
                        if candidate.is_bad_data
                    ),
                    feeder_id or "grid",
                )
                if anomaly.mode == "SENSOR_BAD_DATA_OR_BIAS"
                else (feeder_id or "grid")
            )
        )
        summary = (
            f"{anomaly.mode} detected: max_lnr={audit.max_lnr:.2f}, "
            f"chi_square_j={audit.chi_square_j:.2f}, "
            f"max_loading={audit.max_loading_pct:.1f}%, "
            f"max_vuf={audit.max_vuf_pct:.2f}%"
        )
        telemetry_alert = GridMonitoringAlertPayload(
            alert_id=self._grid_alert_id(feeder_id, step, anomaly.mode, "iota-e", asset),
            timestamp_utc=timestamp,
            interface_tag="iota-e",
            condition=anomaly.mode,
            severity=severity,
            asset_id=asset,
            summary=summary,
            recommended_action=recommendation,
        )
        operator_alert = GridMonitoringAlertPayload(
            alert_id=self._grid_alert_id(feeder_id, step, anomaly.mode, "iota-dm", asset),
            timestamp_utc=timestamp,
            interface_tag="iota-dm",
            condition=anomaly.mode,
            severity=severity,
            asset_id=asset,
            summary=(
                f"Operator alert ({anomaly.confidence * 100.0:.1f}% confidence) "
                f"on feeder {feeder_id or 'n/a'}: {anomaly.mode}"
            ),
            recommended_action=recommendation,
        )
        return (telemetry_alert, operator_alert)

    @staticmethod
    def _observability_summary(
        observability: FeederObservabilityMap | None,
    ) -> GridObservabilitySummary:
        if observability is None:
            return GridObservabilitySummary()
        return GridObservabilitySummary(
            total_buses=observability.total_buses,
            direct_sensor_buses=observability.direct_sensor_buses,
            pseudo_estimated_buses=observability.pseudo_estimated_buses,
            direct_observability_pct=observability.direct_observability_pct,
            source_counts=observability.source_counts,
            mean_posterior_sigma_direct_pu=(
                observability.mean_posterior_sigma_direct_pu
            ),
            mean_posterior_sigma_pseudo_pu=(
                observability.mean_posterior_sigma_pseudo_pu
            ),
        )

    def get_grid_state(self) -> GridStateMonitoringResponse:
        """Return the latest Module 4 grid state monitoring snapshot."""
        estimate = self._last_grid_estimate
        if estimate is None:
            return GridStateMonitoringResponse(
                feeder_id=self._last_grid_feeder_id,
                step=0,
                timestamp_utc=utc_now(),
                anomaly_classification=GridAnomalyClassification(
                    mode="NORMAL_STATE",
                    class_index=0,
                    confidence=1.0,
                    class_probabilities={"NORMAL_STATE": 1.0},
                ),
            )
        observability = estimate.observability_map
        audit = self._last_grid_audit or estimate.constraint_audit
        if audit is None:
            audit = GridConstraintAudit(
                feeder_id=estimate.feeder_id,
                sim_step=estimate.sim_step,
                feature_vector=(0.0,) * 14,
            )
        anomaly = (
            self._last_grid_anomaly
            or estimate.anomaly_classification
            or GridAnomalyClassification(
                mode="NORMAL_STATE",
                class_index=0,
                confidence=1.0,
                class_probabilities={"NORMAL_STATE": 1.0},
            )
        )
        phase_pairs: list[tuple[float, str]] = []
        if observability is not None:
            for bus in observability.buses:
                for voltage in bus.estimated_v_pu.values():
                    phase_pairs.append((float(voltage), bus.bus_id))
        v_min_bus: str | None = None
        v_max_bus: str | None = None
        if phase_pairs:
            v_min_value, v_min_bus = min(phase_pairs, key=lambda item: item[0])
            v_max_value, v_max_bus = max(phase_pairs, key=lambda item: item[0])
        else:
            v_min_value = v_max_value = 1.0
        chi_j = (
            observability.chi_square_j
            if observability is not None
            else audit.chi_square_j
        )
        chi_threshold = (
            observability.chi_square_threshold
            if observability is not None
            else audit.chi_square_threshold
        )
        chi_passed = (
            observability.chi_square_passed
            if observability is not None
            else audit.chi_square_ratio <= 1.0
        )
        summary = GridObservabilitySummary(
            **self._observability_summary(observability).model_dump()
        )
        return GridStateMonitoringResponse(
            feeder_id=estimate.feeder_id,
            step=estimate.sim_step,
            timestamp_utc=estimate.timestamp_utc,
            observability_summary=summary,
            wls_metrics=GridWlsMetrics(
                converged=estimate.converged,
                solve_time_ms=estimate.solve_time_ms,
                rmse_pu=estimate.voltage_rmse_pu,
                chi_square_j=chi_j,
                chi_square_threshold=chi_threshold,
                chi_square_passed=chi_passed,
                max_lnr=estimate.max_normalized_residual,
            ),
            voltage_summary=GridVoltageSummary(
                v_min_pu=v_min_value,
                v_max_pu=v_max_value,
                v_min_bus=v_min_bus,
                v_max_bus=v_max_bus,
                total_voltage_violations=audit.total_voltage_violations,
                unmetered_voltage_violations_caught=(
                    audit.unmetered_voltage_violations_caught
                ),
            ),
            top_unbalanced_buses=audit.top_unbalanced_buses,
            reverse_power_flow_branches=audit.reverse_power_flow_branches,
            emerging_constraints=audit.emerging_constraints,
            topology_consistent=audit.topology_consistent,
            topology_candidates=audit.topology_candidates,
            bad_data_candidates=audit.bad_data_candidates,
            anomaly_classification=anomaly,
            ecrio_alerts=self._grid_monitoring_alerts(
                feeder_id=estimate.feeder_id,
                step=estimate.sim_step,
                timestamp=estimate.timestamp_utc,
                audit=audit,
                anomaly=anomaly,
            ),
        )

    def get_grid_observability(
        self,
        *,
        only_violations: bool = False,
        tier: Literal["ALL", "DIRECT_SENSOR", "PSEUDO_ESTIMATED"] = "ALL",
    ) -> GridObservabilityResponse:
        """Return the latest per-bus observability and uncertainty map."""
        estimate = self._last_grid_estimate
        observability = estimate.observability_map if estimate is not None else None
        if estimate is None or observability is None:
            return GridObservabilityResponse(
                feeder_id=estimate.feeder_id if estimate is not None else "",
                step=estimate.sim_step if estimate is not None else 0,
                timestamp_utc=estimate.timestamp_utc if estimate is not None else utc_now(),
            )
        buses = list(observability.buses)
        if tier != "ALL":
            buses = [bus for bus in buses if bus.observability_tier == tier]
        if only_violations:
            buses = [bus for bus in buses if bus.ansi_status != "NORMAL"]
        summary = self._observability_summary(observability)
        return GridObservabilityResponse(
            feeder_id=estimate.feeder_id,
            step=estimate.sim_step,
            timestamp_utc=estimate.timestamp_utc,
            summary=summary,
            total_buses=summary.total_buses,
            direct_sensor_buses=summary.direct_sensor_buses,
            pseudo_estimated_buses=summary.pseudo_estimated_buses,
            direct_observability_pct=summary.direct_observability_pct,
            source_counts=summary.source_counts,
            mean_posterior_sigma_direct_pu=summary.mean_posterior_sigma_direct_pu,
            mean_posterior_sigma_pseudo_pu=summary.mean_posterior_sigma_pseudo_pu,
            buses=tuple(buses),
        )

    def run_topology_audit(
        self, request: TopologyAuditRequest
    ) -> TopologyAuditResponse:
        """Run an isolated WLS + LNR + topology + 7th-plugin audit."""
        with self._scenario_lock:
            self._dispose_interactive_controller()
            return self._execute_topology_audit(request)

    def _execute_topology_audit(
        self, request: TopologyAuditRequest
    ) -> TopologyAuditResponse:
        root = self._project_root
        latest_feeder = self._last_grid_feeder_id or (
            self._latest_trace.feeder_id if self._latest_trace is not None else ""
        )
        ordered: list[str] = []
        for fid in (latest_feeder, "ieee13", "ieee123"):
            if fid in ("ieee13", "ieee123") and fid not in ordered:
                ordered.append(fid)
        engine: OpenDSSEngine | None = None
        base_snapshot = None
        selected_feeder = ""
        for fid in ordered:
            feeder_path = root / "configs" / f"feeder_{fid}.yaml"
            if not feeder_path.is_file():
                continue
            candidate_engine = OpenDSSEngine.from_yaml(feeder_path, project_root=root)
            candidate_engine.load()
            candidate_snapshot = candidate_engine.solve(advance_step=False)
            bus_names = {
                str(bus).lower() for bus in candidate_snapshot.bus_voltages_pu
            }
            if (
                request.target_bus is not None
                and request.target_bus.strip().lower() not in bus_names
            ):
                continue
            if request.target_switch is not None:
                configured = {
                    switch.name.lower() for switch in candidate_engine.config.switches
                } | {
                    switch.name.lower().split(".", 1)[-1]
                    for switch in candidate_engine.config.switches
                }
                wanted = request.target_switch.strip().lower()
                if wanted not in configured and wanted.split(".", 1)[-1] not in configured:
                    continue
            engine = candidate_engine
            base_snapshot = candidate_snapshot
            selected_feeder = fid
            break
        if engine is None or base_snapshot is None:
            raise AdapterValidationError(
                "No IEEE feeder satisfies the audit target_bus/target_switch"
            )

        est_config_path = root / "configs" / "state_estimation.yaml"
        est_config: StateEstimationConfig = load_state_estimation_config(
            est_config_path
        )
        assumed_network = ThreePhaseNetworkModel(engine, base_snapshot)
        actual_snapshot = base_snapshot
        drift_sensors: dict[str, float] = {}
        stale_switch_states: dict[str, bool] | None = None
        target_bus_out = request.target_bus
        target_switch_out = request.target_switch

        if request.mode == "INJECT_SWITCH_MISMATCH":
            switches = list(engine.config.switches)
            chosen_switch = None
            if request.target_switch is not None:
                wanted = request.target_switch.strip().lower()
                for switch in switches:
                    short = switch.name.lower().split(".", 1)[-1]
                    if wanted in (switch.name.lower(), short):
                        chosen_switch = switch
                        break
                if chosen_switch is None:
                    raise AdapterValidationError(
                        f"unknown target_switch '{request.target_switch}' for {selected_feeder}"
                    )
            else:
                chosen_switch = next(
                    (switch for switch in switches if not switch.normally_open),
                    switches[0] if switches else None,
                )
            if chosen_switch is None:
                raise AdapterValidationError(
                    f"feeder '{selected_feeder}' has no configured switches"
                )
            target_switch_out = chosen_switch.name
            base_states = dict(base_snapshot.switch_states)
            base_closed = base_states.get(chosen_switch.name, not chosen_switch.normally_open)
            stale_switch_states = base_states
            if not chosen_switch.normally_open and base_closed:
                engine.set_switch_state(chosen_switch.name, False)
                actual_snapshot = engine.solve(advance_step=False)
            else:
                drift_sensors = {
                    chosen_switch.bus1.lower(): 0.04,
                    chosen_switch.bus2.lower(): 0.04,
                }
        elif request.mode == "INJECT_SENSOR_BIAS":
            if request.target_bus is not None:
                target = request.target_bus.strip().lower()
                matching = next(
                    (
                        bus
                        for bus in base_snapshot.bus_voltages_pu
                        if bus.lower() == target
                    ),
                    None,
                )
                if matching is None:
                    raise AdapterValidationError(
                        f"unknown target_bus '{request.target_bus}' for {selected_feeder}"
                    )
                target_bus_out = str(matching)
            else:
                three_phase = next(
                    (
                        bus
                        for bus in sorted(base_snapshot.bus_voltages_pu)
                        if len(base_snapshot.bus_voltages_pu[bus]) == 3
                        and bus.lower() != engine.source_bus.lower()
                    ),
                    None,
                )
                target_bus_out = str(
                    three_phase
                    if three_phase is not None
                    else sorted(base_snapshot.bus_voltages_pu)[0]
                )
            drift_sensors = {str(target_bus_out).lower(): float(request.bias_pu)}

        sensor_base = load_sensor_config(root / "configs" / "sensors.yaml")
        sensor_payload = sensor_base.model_dump()
        sensor_payload.update(
            {
                "seed": 20260401,
                "ami_observability_ratio": 1.0,
                "voltage_noise_std_pu": 0.004,
                "drift_sensors": drift_sensors,
            }
        )
        sensor_config = SensorConfig.model_validate(sensor_payload)
        emulator = VirtualSensorEmulator(
            sensor_config, substation_bus=engine.source_bus
        )
        thermal_config = load_c5791_config(root / "configs" / "transformer_c5791.yaml")
        thermal_bank = TransformerThermalBank(
            thermal_config,
            engine.transformer_names,
        )
        thermal_states = thermal_bank.step_from_snapshot(
            actual_snapshot, 30.0, 900.0
        )
        timestamp = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
        frame = emulator.emulate(
            snapshot=actual_snapshot,
            thermal_states=thermal_states,
            timestamp_utc=timestamp,
            dt_seconds=900.0,
            ambient_temp_c=30.0,
            bess_soc_pct={},
            bess_power_kw={},
            pv_outputs_kw={},
            meter_loads_kw=engine.get_load_kw_by_name(),
        )
        if stale_switch_states is not None:
            frame = frame.model_copy(
                update={"switch_states": dict(stale_switch_states)}
            )
        estimator = ThreePhaseWLSEstimator(assumed_network, est_config)
        raw_estimate = estimator.estimate(
            frame, ground_truth_voltages=actual_snapshot.bus_voltages_pu
        )
        monitor = GridMonitoringService(
            assumed_network,
            est_config,
            self._host,
            project_root=root,
        )
        audit_estimate, audit, classification = monitor.evaluate(
            frame, raw_estimate, snapshot=actual_snapshot
        )
        observability = audit_estimate.observability_map
        chi_square_passed = (
            observability.chi_square_passed if observability is not None else True
        )
        recommendation = self._grid_recommended_action(classification.mode)
        asset = target_bus_out or target_switch_out or selected_feeder
        payload = GridMonitoringAlertPayload(
            alert_id=self._grid_alert_id(
                selected_feeder, 0, classification.mode, "iota-dm", str(asset)
            ),
            timestamp_utc=timestamp,
            interface_tag="iota-dm",
            condition=classification.mode,
            severity=self._grid_severity(classification.mode),
            asset_id=str(asset),
            summary=(
                f"{request.mode} on {selected_feeder}: {classification.mode} "
                f"({classification.confidence * 100.0:.1f}% confidence, "
                f"max_lnr={audit.max_lnr:.2f})"
            ),
            recommended_action=recommendation,
        )
        return TopologyAuditResponse(
            audit_mode=request.mode,
            chi_square_passed=chi_square_passed,
            max_lnr=audit.max_lnr,
            bad_data_candidates=audit.bad_data_candidates,
            topology_candidates=audit.topology_candidates,
            anomaly_mode=classification.mode,
            anomaly_confidence=classification.confidence,
            recommended_action=recommendation,
            ecrio_alert_payload=payload,
            topology_consistent=audit.topology_consistent,
            anomaly_class_probabilities=classification.class_probabilities,
            chi_square_j=audit.chi_square_j,
            total_voltage_violations=audit.total_voltage_violations,
            unmetered_voltage_violations_caught=(
                audit.unmetered_voltage_violations_caught
            ),
            target_bus=target_bus_out,
            target_switch=target_switch_out,
        )

    # ------------------ energy accounting & NTL case API ------------------- #
    def get_ntl_accounting(
        self,
        collection_efficiency_pct: float = 96.5,
        tariff_usd_per_kwh: float = 0.14,
    ) -> EnergyAccountingResponse:
        """Return feeder + DT-zone energy accounting and RDSS/AT&C KPIs."""
        if not 0.0 < float(collection_efficiency_pct) <= 100.0:
            raise AdapterValidationError(
                "collection_efficiency_pct must lie in (0, 100]"
            )
        if not 0.0 < float(tariff_usd_per_kwh) <= 5.0:
            raise AdapterValidationError("tariff_usd_per_kwh must lie in (0, 5]")
        if self._last_ntl_accounting is None:
            base = EnergyAccountingWaterfall(
                feeder_id=self._last_ntl_feeder_id,
                collection_efficiency_pct=float(collection_efficiency_pct),
                tariff_usd_per_kwh=float(tariff_usd_per_kwh),
            )
            waterfall = recompute_accounting_kpis(
                base,
                collection_efficiency_pct=float(collection_efficiency_pct),
                tariff_usd_per_kwh=float(tariff_usd_per_kwh),
            )
            zones: tuple[DtZoneEnergyBalance, ...] = ()
            timestamp = self._last_ntl_timestamp or utc_now()
            step = self._last_ntl_step
        else:
            waterfall = recompute_accounting_kpis(
                self._last_ntl_accounting,
                collection_efficiency_pct=float(collection_efficiency_pct),
                tariff_usd_per_kwh=float(tariff_usd_per_kwh),
            )
            zones = reprice_dt_zones(
                self._last_ntl_zones,
                float(tariff_usd_per_kwh),
                float(collection_efficiency_pct),
            )
            timestamp = self._last_ntl_timestamp or utc_now()
            step = self._last_ntl_step
        return EnergyAccountingResponse(
            feeder_id=waterfall.feeder_id or self._last_ntl_feeder_id,
            step=step,
            timestamp_utc=timestamp,
            waterfall=waterfall,
            dt_zones=zones,
            collection_efficiency_pct=float(waterfall.collection_efficiency_pct),
            tariff_usd_per_kwh=float(waterfall.tariff_usd_per_kwh),
            auto_disconnect=False,
            integration_mode="GENERIC_OPEN_API_EMULATION",
            proprietary_sdk_used=False,
        )

    def list_ntl_cases(
        self,
        *,
        root_cause: str = "ALL",
        status: str = "ALL",
        limit: int = 100,
    ) -> NtlCaseListResponse:
        """Return priority-sorted NTL field-inspection cases + summaries."""
        allowed_roots = {"ALL", *NTL_ROOT_CAUSE_CLASSES}
        if root_cause not in allowed_roots:
            raise AdapterValidationError(
                f"unknown root_cause filter '{root_cause}'"
            )
        allowed_statuses = {
            "ALL",
            "OPEN_FOR_INVESTIGATION",
            "DISPATCHED_TO_FIELD",
            "CLOSED",
            *{item.value for item in NtlInspectionStatus},
        }
        if status not in allowed_statuses:
            raise AdapterValidationError(f"unknown status filter '{status}'")
        all_cases = self._store.list_ntl_inspection_cases(limit=10_000)
        cases = self._store.list_ntl_inspection_cases(
            root_cause=None if root_cause == "ALL" else root_cause,
            status=None if status == "ALL" else status,
            limit=limit,
        )
        root_counts = {class_name: 0 for class_name in NTL_ROOT_CAUSE_CLASSES}
        status_counts = {item.value: 0 for item in NtlInspectionStatus}
        for case in all_cases:
            root_counts[case.root_cause_class.value] = (
                root_counts.get(case.root_cause_class.value, 0) + 1
            )
            status_counts[case.status.value] = (
                status_counts.get(case.status.value, 0) + 1
            )
        closed_count = sum(
            1 for case in all_cases if is_terminal_ntl_status(case.status)
        )
        status_counts["CLOSED"] = closed_count
        open_count = sum(
            1
            for case in all_cases
            if case.status is NtlInspectionStatus.OPEN_FOR_INVESTIGATION
        )
        dispatched_count = sum(
            1
            for case in all_cases
            if case.status is NtlInspectionStatus.DISPATCHED_TO_FIELD
        )
        summary = NtlCaseSummary(
            total_cases=len(all_cases),
            open_cases=open_count,
            dispatched_cases=dispatched_count,
            closed_cases=closed_count,
            by_root_cause=dict(root_counts),
            by_status=dict(status_counts),
        )
        feeder_id = (
            all_cases[0].feeder_id
            if all_cases
            else (self._last_ntl_feeder_id or "")
        )
        return NtlCaseListResponse(
            feeder_id=feeder_id,
            root_cause_filter=root_cause,
            status_filter=status,
            summary=summary,
            root_cause_counts=dict(root_counts),
            status_counts=dict(status_counts),
            cases=tuple(cases),
            auto_disconnect=False,
            integration_mode="GENERIC_OPEN_API_EMULATION",
            proprietary_sdk_used=False,
        )

    def _build_ntl_transcript(
        self,
        case: NtlInspectionCase,
        action: Literal["DISPATCH", "CLOSE"],
        actor_id: str,
        *,
        crew_id: str | None = None,
        notes: str = "",
    ) -> McpttEscalationTranscript:
        sender_role: Literal["CONTROL_ROOM", "FIELD_CREW"]
        recipient_roles: tuple[str, ...]
        channel_type: _LOCK_TYPE = "MCPTT_PTT"
        if action == "DISPATCH":
            sender_role = "CONTROL_ROOM"
            recipient_roles = ("FIELD_CREW",)
            talkgroup = self._config.mcptt.field_crew_talkgroup
            timestamp = case.dispatched_at_utc or utc_now()
            message = (
                f"CONTROL ROOM ({actor_id}) DISPATCHED FIELD CREW "
                f"{crew_id or case.crew_id or 'unassigned'} for NTL inspection case "
                f"{case.case_id}: meter_id={case.meter_id}, dt_zone_id={case.dt_zone_id}, "
                f"root_cause_class={case.root_cause_class.value}, "
                f"recommended_team={case.recommended_team.value}. "
                "AUDIT ONLY \u2014 NO REMOTE DISCONNECTION. "
                f"Notes: {notes or case.recommended_action}"
            )
        else:
            sender_role = "FIELD_CREW"
            recipient_roles = ("CONTROL_ROOM",)
            talkgroup = self._config.mcptt.control_room_talkgroup
            timestamp = case.closed_at_utc or utc_now()
            message = (
                f"FIELD CREW ({actor_id}) closed NTL inspection case {case.case_id} "
                f"for meter_id={case.meter_id}, dt_zone_id={case.dt_zone_id}, "
                f"root_cause_class={case.root_cause_class.value}: verified field "
                f"outcome={case.status.value}. "
                "AUDIT ONLY \u2014 NO REMOTE DISCONNECTION. "
                f"Notes: {notes or 'field inspection completed'}"
            )
        return McpttEscalationTranscript(
            escalation_id=self._escalation_id(
                case.case_id, sender_role, channel_type, message
            ),
            alert_id=case.case_id,
            timestamp_utc=timestamp,
            talkgroup_id=talkgroup,
            channel_type=channel_type,
            severity=SeverityLevel.HIGH,
            asset_id=case.meter_id,
            sender_role=sender_role,
            recipient_roles=recipient_roles,
            message_text=message,
            requires_operator_approval=False,
            auto_disconnect=False,
            delivery_latency_ms=self._config.mcptt.simulated_delivery_latency_ms,
            delivery_status=self._delivery_status(),
        )

    def dispatch_ntl_case(
        self,
        case_id: str,
        dispatcher_id: str,
        crew_id: str,
        notes: str = "",
    ) -> NtlCaseActionResponse:
        """Dispatch one open NTL inspection case to a field crew (audit-only)."""
        try:
            updated = self._store.dispatch_ntl_inspection_case(
                case_id, dispatcher_id, crew_id, notes
            )
        except ValueError as exc:
            raise AdapterStateError(str(exc)) from exc
        transcript = self._build_ntl_transcript(
            updated,
            "DISPATCH",
            dispatcher_id,
            crew_id=crew_id,
            notes=notes,
        )
        self._persist_escalation(transcript)
        transcripts = tuple(
            self.list_escalations(alert_id=updated.case_id, limit=100)
        )
        return NtlCaseActionResponse(
            case=updated,
            case_id=updated.case_id,
            status=updated.status,
            root_cause_class=updated.root_cause_class,
            recommended_team=updated.recommended_team,
            auto_disconnect=False,
            transcript=transcript,
            transcripts=transcripts,
            integration_mode="GENERIC_OPEN_API_EMULATION",
            proprietary_sdk_used=False,
        )

    def close_ntl_case(
        self,
        case_id: str,
        inspector_id: str,
        outcome: str,
        notes: str = "",
    ) -> NtlCaseActionResponse:
        """Close an NTL inspection case with a verified field outcome."""
        try:
            updated = self._store.close_ntl_inspection_case(
                case_id, inspector_id, outcome, notes
            )
        except ValueError as exc:
            raise AdapterStateError(str(exc)) from exc
        except KeyError:
            raise
        transcript = self._build_ntl_transcript(
            updated,
            "CLOSE",
            inspector_id,
            notes=notes,
        )
        self._persist_escalation(transcript)
        transcripts = tuple(
            self.list_escalations(alert_id=updated.case_id, limit=100)
        )
        return NtlCaseActionResponse(
            case=updated,
            case_id=updated.case_id,
            status=updated.status,
            root_cause_class=updated.root_cause_class,
            recommended_team=updated.recommended_team,
            auto_disconnect=False,
            transcript=transcript,
            transcripts=transcripts,
            integration_mode="GENERIC_OPEN_API_EMULATION",
            proprietary_sdk_used=False,
        )

    # --------------------------- microgrid EMS API ------------------------- #
    def _microgrid_effective_soc_min_pct(self) -> float:
        return self._ems_config.bess.effective_soc_min_pct(
            cloud_connected=self._microgrid_cloud_connected,
            offline_reserve_pct=self._microgrid_offline_soc_reserve_pct,
        )

    def get_microgrid_status(self) -> MicrogridStatusResponse:
        """Return the live Module 3 microgrid EMS status snapshot."""
        stats = self._store.get_store_stats()
        snapshot = self._last_microgrid_status
        effective_soc_min = self._microgrid_effective_soc_min_pct()
        cloud = self._microgrid_cloud_connected
        if snapshot is not None:
            condition = snapshot.operating_condition
            active_conditions = snapshot.active_conditions
            recommendations = snapshot.active_recommendations
            if not cloud:
                condition = "AUTONOMOUS_OFFLINE_MODE"
                if "AUTONOMOUS_OFFLINE_MODE" not in active_conditions:
                    active_conditions = (*active_conditions, "AUTONOMOUS_OFFLINE_MODE")
                offline_rec = (
                    "Continue local ONNX forecasting and HiGHS MILP dispatch with "
                    "zero cloud calls; enforce the offline SoC reserve and queue "
                    "Ecrio advisories in the SQLite WAL outbox until WAN connectivity "
                    "returns."
                )
                if offline_rec not in recommendations:
                    recommendations = (offline_rec, *recommendations)
            elif condition == "AUTONOMOUS_OFFLINE_MODE":
                condition = "NORMAL_GRID_CONNECTED"
                active_conditions = ("NORMAL_GRID_CONNECTED",)
                recommendations = (
                    "No abnormal microgrid condition; maintain ToU-aware battery "
                    "dispatch, flexible-load shifting and renewable self-consumption.",
                )
            return MicrogridStatusResponse(
                feeder_id=snapshot.feeder_id,
                timestamp_utc=snapshot.timestamp_utc or utc_now(),
                sim_step=snapshot.sim_step,
                cloud_connected=cloud,
                offline_autonomy_active=not cloud,
                operating_condition=condition,
                pv_available_kw=max(0.0, snapshot.pv_available_kw),
                pv_dispatched_kw=max(0.0, snapshot.pv_dispatched_kw),
                wind_available_kw=max(0.0, snapshot.wind_available_kw),
                wind_dispatched_kw=max(0.0, snapshot.wind_dispatched_kw),
                total_load_kw=max(0.0, snapshot.total_load_kw),
                flexible_load_kw=max(0.0, snapshot.flexible_load_kw),
                flexible_load_shifted_kw=snapshot.flexible_load_shifted_kw,
                bess_soc_pct=min(100.0, max(0.0, snapshot.bess_soc_pct)),
                bess_power_kw=snapshot.bess_power_kw,
                bess_efc_cumulative=max(0.0, snapshot.bess_efc_cumulative),
                bess_soc_min_effective_pct=effective_soc_min,
                grid_import_kw=max(0.0, snapshot.grid_import_kw),
                tou_tariff_usd_per_kwh=max(
                    0.0, snapshot.tou_tariff_usd_per_kwh
                ),
                cumulative_cost_usd=snapshot.cumulative_cost_usd,
                cumulative_savings_usd=snapshot.cumulative_savings_usd,
                renewable_self_consumption_pct=min(
                    100.0,
                    max(0.0, snapshot.renewable_self_consumption_pct),
                ),
                total_curtailment_kwh=max(0.0, snapshot.total_curtailment_kwh),
                milp_solve_ms=max(0.0, snapshot.milp_solve_ms),
                active_recommendations=recommendations,
                active_conditions=active_conditions,
                wind_enabled=self._microgrid_wind_enabled,
                tariff_override_mode=self._microgrid_tariff_override_mode,
                energy_obligation_met=snapshot.energy_obligation_met,
                forecast_plugin_id=snapshot.forecast_plugin_id,
                microgrid_forecast_latency_ms=snapshot.microgrid_forecast_latency_ms,
                pending_offline_advisories=stats.microgrid_advisories_pending,
                synced_offline_advisories=stats.microgrid_advisories_synced,
            )
        condition = (
            "NORMAL_GRID_CONNECTED" if cloud else "AUTONOMOUS_OFFLINE_MODE"
        )
        rec = (
            "No abnormal microgrid condition; maintain ToU-aware dispatch."
            if cloud
            else "Offline autonomy active: local ONNX + MILP dispatch with "
            "offline SoC reserve."
        )
        return MicrogridStatusResponse(
            feeder_id="",
            timestamp_utc=utc_now(),
            sim_step=0,
            cloud_connected=cloud,
            offline_autonomy_active=not cloud,
            operating_condition=condition,
            pv_available_kw=0.0,
            pv_dispatched_kw=0.0,
            wind_available_kw=0.0,
            wind_dispatched_kw=0.0,
            total_load_kw=0.0,
            flexible_load_kw=0.0,
            flexible_load_shifted_kw=0.0,
            bess_soc_pct=self._ems_config.bess.default_initial_soc_pct,
            bess_power_kw=0.0,
            bess_efc_cumulative=0.0,
            bess_soc_min_effective_pct=effective_soc_min,
            grid_import_kw=0.0,
            tou_tariff_usd_per_kwh=0.0,
            cumulative_cost_usd=0.0,
            cumulative_savings_usd=0.0,
            renewable_self_consumption_pct=0.0,
            total_curtailment_kwh=0.0,
            milp_solve_ms=0.0,
            active_recommendations=(rec,),
            active_conditions=(condition,),
            wind_enabled=self._microgrid_wind_enabled,
            tariff_override_mode=self._microgrid_tariff_override_mode,
            energy_obligation_met=True,
            pending_offline_advisories=stats.microgrid_advisories_pending,
            synced_offline_advisories=stats.microgrid_advisories_synced,
        )

    def get_microgrid_schedule(self) -> MicrogridScheduleResponse:
        """Return the last 16-step forward schedule or a deterministic zero horizon."""
        horizon = self._ems_config.horizon_steps
        snapshot = self._last_microgrid_schedule
        if snapshot is None:
            steps = tuple(
                MicrogridScheduleStepResponse(
                    step_offset=offset,
                    pv_forecast_kw=0.0,
                    wind_forecast_kw=0.0,
                    load_forecast_kw=0.0,
                    bess_power_kw=0.0,
                    projected_soc_pct=self._ems_config.bess.default_initial_soc_pct,
                    flexible_load_kw=0.0,
                    projected_grid_import_kw=0.0,
                    tou_tariff_usd_per_kwh=0.0,
                )
                for offset in range(horizon)
            )
            return MicrogridScheduleResponse(
                steps=steps,
                horizon_steps=horizon,
                solver_status="NO_SOLUTION",
                milp_solve_ms=0.0,
                constraints_verified=MicrogridConstraintsVerified(
                    soc_bounds_ok=True,
                    inverter_limits_ok=True,
                    flex_energy_obligation_ok=True,
                    no_simultaneous_charge_discharge=True,
                ),
            )
        steps = tuple(
            MicrogridScheduleStepResponse(
                step_offset=step.step_offset,
                pv_forecast_kw=max(0.0, step.pv_forecast_kw),
                wind_forecast_kw=max(0.0, step.wind_forecast_kw),
                load_forecast_kw=max(0.0, step.load_forecast_kw),
                bess_power_kw=step.bess_power_kw,
                projected_soc_pct=min(100.0, max(0.0, step.projected_soc_pct)),
                flexible_load_kw=max(0.0, step.flexible_load_kw),
                projected_grid_import_kw=max(0.0, step.projected_grid_import_kw),
                tou_tariff_usd_per_kwh=max(0.0, step.tou_tariff_usd_per_kwh),
            )
            for step in snapshot.steps
        )
        return MicrogridScheduleResponse(
            steps=steps,
            horizon_steps=len(steps),
            solver_status=snapshot.solver_status,
            milp_solve_ms=snapshot.milp_solve_ms,
            constraints_verified=MicrogridConstraintsVerified(
                soc_bounds_ok=snapshot.soc_bounds_ok,
                inverter_limits_ok=snapshot.inverter_limits_ok,
                flex_energy_obligation_ok=snapshot.flex_energy_obligation_ok,
                no_simultaneous_charge_discharge=(
                    snapshot.no_simultaneous_charge_discharge
                ),
            ),
            forecast_plugin_id="microgrid_renewable_forecast",
        )

    def set_microgrid_mode(
        self, request: MicrogridModeRequest
    ) -> MicrogridStatusResponse:
        """Update local cloud-autonomy, SoC reserve, tariff and wind mode."""
        if request.offline_soc_reserve_pct is not None:
            self._microgrid_offline_soc_reserve_pct = float(
                request.offline_soc_reserve_pct
            )
        if request.tariff_override_mode is not None:
            self._microgrid_tariff_override_mode = request.tariff_override_mode
        if request.wind_enabled is not None:
            self._microgrid_wind_enabled = bool(request.wind_enabled)
        self._microgrid_cloud_connected = bool(request.cloud_connected)
        if request.cloud_connected and self._resilience.mode is ConnectivityMode.OFFLINE:
            self.set_connectivity(
                ConnectivityMode.ONLINE,
                f"microgrid_mode:{request.operator_id}:{request.reason}",
            )
        elif not request.cloud_connected and self._resilience.mode is not ConnectivityMode.OFFLINE:
            self.set_connectivity(
                ConnectivityMode.OFFLINE,
                f"microgrid_mode:{request.operator_id}:{request.reason}",
            )
        now = utc_now()
        advisory_id = str(
            uuid.uuid5(
                GRIDMIND_NAMESPACE_UUID,
                "microgrid_mode|"
                f"{request.operator_id}|{request.cloud_connected}|"
                f"{request.tariff_override_mode}|{request.offline_soc_reserve_pct}|"
                f"{request.wind_enabled}|{request.reason}|{now.isoformat()}",
            )
        )
        message = (
            f"OPERATOR {request.operator_id} set cloud_connected="
            f"{request.cloud_connected} offline_soc_reserve_pct="
            f"{self._microgrid_offline_soc_reserve_pct} tariff_override_mode="
            f"{self._microgrid_tariff_override_mode} wind_enabled="
            f"{self._microgrid_wind_enabled}: {request.reason}"
        )
        advisory = MicrogridAdvisory(
            advisory_id=advisory_id,
            idempotency_key=f"mgmode:{advisory_id}",
            feeder_id=self._last_microgrid_status.feeder_id
            if self._last_microgrid_status is not None
            else (self._config.site_name),
            sim_step=self._last_microgrid_status.sim_step
            if self._last_microgrid_status is not None
            else 0,
            timestamp_utc=now,
            interface_tag="iota-dm",
            condition="MICROGRID_MODE_CHANGE",
            message=message,
            recommendation=(
                "Local edge microgrid mode updated; monitor offline advisory "
                "outbox and preserve safety reserve."
            ),
            sync_status=(
                MicrogridAdvisorySyncStatus.SYNCED
                if self._microgrid_cloud_connected
                else MicrogridAdvisorySyncStatus.PENDING
            ),
            synced_at_utc=now if self._microgrid_cloud_connected else None,
        )
        self._store.save_microgrid_advisory(advisory)
        return self.get_microgrid_status()

    # ----------------------- FLISR incident lifecycle ----------------------- #
    def list_flisr_incidents(
        self,
        status: FlisrIncidentStatus | None = None,
        limit: int = 100,
    ) -> list[FlisrIncidentRecord]:
        """Return durable FLISR incidents ordered by first detection step."""
        return self._store.list_flisr_incidents(status=status, limit=limit)

    def get_flisr_incident(self, incident_id: str) -> FlisrIncidentRecord | None:
        """Return one durable FLISR incident by id, if present."""
        return self._store.get_flisr_incident(incident_id)

    def _build_flisr_transcript(
        self,
        incident: FlisrIncidentRecord,
        action: Literal["APPROVE", "REJECT", "RESOLVE"],
        operator_id: str,
        notes: str,
    ) -> McpttEscalationTranscript:
        plan = incident.plan
        section = plan.suspected_section or "unknown_section"
        sender_role: Literal["CONTROL_ROOM", "FIELD_CREW"]
        if action == "APPROVE":
            sender_role = "CONTROL_ROOM"
            recipient_roles: tuple[str, ...] = ("FIELD_CREW",)
            channel_type: _LOCK_TYPE = "MCPTT_PTT"
            talkgroup = self._config.mcptt.field_crew_talkgroup
            requires_approval = True
            message = (
                f"CONTROL ROOM ({operator_id}) APPROVED simulated FLISR switching "
                f"for incident {incident.incident_id} ({plan.fault_type.value} "
                f"{section}, {plan.restored_kw:.1f} kW restored). "
                "OPERATOR APPROVAL REQUIRED \u2014 DO NOT AUTO-EXECUTE. "
                f"Notes: {notes or 'approved simulated switching plan'}"
            )
            timestamp = incident.approved_at_utc or utc_now()
        elif action == "REJECT":
            sender_role = "CONTROL_ROOM"
            recipient_roles = ("FIELD_CREW",)
            channel_type = "IMS_SIP"
            talkgroup = self._config.mcptt.field_crew_talkgroup
            requires_approval = True
            message = (
                f"CONTROL ROOM ({operator_id}) placed FLISR incident "
                f"{incident.incident_id} ({plan.fault_type.value} {section}) on "
                "REJECTED_MANUAL_HOLD — no switching authorized. "
                f"Notes: {notes or 'manual hold requested'}"
            )
            timestamp = utc_now()
        else:
            sender_role = "FIELD_CREW"
            recipient_roles = ("CONTROL_ROOM",)
            channel_type = "IMS_SIP"
            talkgroup = self._config.mcptt.control_room_talkgroup
            requires_approval = False
            message = (
                f"FIELD CREW ({operator_id}) RESOLVED FLISR incident "
                f"{incident.incident_id} ({plan.fault_type.value} {section}). "
                f"Restoration notes: {notes or 'field restoration complete'}"
            )
            timestamp = incident.resolved_at_utc or utc_now()
        return McpttEscalationTranscript(
            escalation_id=self._escalation_id(
                incident.incident_id, sender_role, channel_type, message
            ),
            alert_id=incident.incident_id,
            timestamp_utc=timestamp,
            talkgroup_id=talkgroup,
            channel_type=channel_type,
            severity=SeverityLevel.CRITICAL,
            asset_id=section,
            sender_role=sender_role,
            recipient_roles=recipient_roles,
            message_text=message,
            requires_operator_approval=requires_approval,
            auto_disconnect=False,
            delivery_latency_ms=self._config.mcptt.simulated_delivery_latency_ms,
            delivery_status=self._delivery_status(),
        )

    def approve_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        try:
            updated = self._store.approve_flisr_incident(
                incident_id, operator_id, notes
            )
        except ValueError as exc:
            raise AdapterStateError(str(exc)) from exc
        transcript = self._build_flisr_transcript(
            updated, "APPROVE", operator_id, notes
        )
        self._persist_escalation(transcript)
        return updated

    def reject_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        try:
            updated = self._store.reject_flisr_incident(
                incident_id, operator_id, notes
            )
        except ValueError as exc:
            raise AdapterStateError(str(exc)) from exc
        transcript = self._build_flisr_transcript(
            updated, "REJECT", operator_id, notes
        )
        self._persist_escalation(transcript)
        return updated

    def resolve_flisr_incident(
        self, incident_id: str, operator_id: str, notes: str = ""
    ) -> FlisrIncidentRecord:
        try:
            updated = self._store.resolve_flisr_incident(
                incident_id, operator_id, notes
            )
        except ValueError as exc:
            raise AdapterStateError(str(exc)) from exc
        transcript = self._build_flisr_transcript(
            updated, "RESOLVE", operator_id, notes
        )
        self._persist_escalation(transcript)
        return updated

    # -------------------- interactive product layer (v3.0.0) --------------- #
    def _dispose_interactive_controller(self) -> None:
        if self._interactive_controller is not None:
            try:
                self._interactive_controller.close()
            finally:
                self._interactive_controller = None

    def _absorb_interactive_output(
        self, output: EdgeStepOutput, pipeline: GridMindEdgePipeline
    ) -> None:
        """Project one interactive step into the adapter's live module state."""
        frame = output.frame
        if output.grid_audit is not None:
            self._last_grid_estimate = output.state_estimate
            self._last_grid_audit = output.grid_audit
            self._last_grid_anomaly = output.grid_anomaly
            self._last_grid_feeder_id = frame.feeder_id
        self._last_microgrid_status = pipeline.ems_coordinator.status_snapshot()
        self._last_microgrid_schedule = pipeline.ems_coordinator.last_schedule
        self._last_unified_health = output.unified_health
        fleet = pipeline.transformer_monitor.get_fleet_summary()
        self._latest_fleet = fleet if fleet.total_assets > 0 else None
        self._latest_cross_module_directives = None
        if output.ntl_audit is not None and output.ntl_audit.accounting is not None:
            self._last_ntl_accounting = output.ntl_audit.accounting
            self._last_ntl_zones = tuple(output.ntl_audit.dt_zones)
            self._last_ntl_feeder_id = output.ntl_audit.feeder_id
            self._last_ntl_step = int(frame.sim_step)
            self._last_ntl_timestamp = frame.timestamp_utc

    def _ensure_interactive_controller(self) -> InteractiveSimulationController:
        if self._closed:
            raise RuntimeError("EcrioAdapterService is closed")
        if self._interactive_controller is None:
            scenario_paths = {
                "scenario_a": self._config.scenarios.scenario_a,
                "scenario_b": self._config.scenarios.scenario_b,
                "scenario_c": self._config.scenarios.scenario_c,
            }
            feeder_paths = {
                "ieee13": "configs/feeder_ieee13.yaml",
                "ieee123": "configs/feeder_ieee123.yaml",
            }
            self._interactive_controller = InteractiveSimulationController(
                project_root=self._project_root,
                scenario_paths=scenario_paths,
                feeder_paths=feeder_paths,
                pipeline_factory=self._build_pipeline,
                on_step=self._absorb_interactive_output,
                default_scenario_id="scenario_a",
                default_feeder_id="ieee13",
            )
        return self._interactive_controller

    def get_digital_twin_topology(self) -> DigitalTwinTopologySnapshot:
        """Return the live visual distribution-grid digital twin snapshot."""
        with self._scenario_lock:
            controller = self._ensure_interactive_controller()
            return controller.topology_snapshot()

    def get_interactive_simulation_state(
        self,
    ) -> InteractiveSimulationStateResponse:
        """Return current interactive playback state and recent timeline."""
        with self._scenario_lock:
            controller = self._ensure_interactive_controller()
            return controller.state()

    def control_interactive_simulation(
        self, request: SimulationControlRequest
    ) -> InteractiveSimulationStateResponse:
        """Apply START/PAUSE/STEP/RESET/SET_SPEED to the live simulator."""
        with self._scenario_lock:
            controller = self._ensure_interactive_controller()
            try:
                return controller.apply_control(request)
            except (ValueError, KeyError) as exc:
                raise AdapterValidationError(str(exc)) from exc

    def inject_scenario_disturbance(
        self, request: ScenarioInjectionRequest
    ) -> ScenarioInjectionResponse:
        """Inject one bounded disturbance and return immediate cross-module state."""
        with self._scenario_lock:
            controller = self._ensure_interactive_controller()
            try:
                return controller.inject(request)
            except (ValueError, KeyError) as exc:
                raise AdapterValidationError(str(exc)) from exc

    def get_interactive_replay_history(self) -> list[SimulationTimelineEntry]:
        """Return the complete recorded timeline for the live simulator."""
        with self._scenario_lock:
            if self._interactive_controller is None:
                return []
            return self._interactive_controller.replay_history()

    def get_latest_edge_output(self) -> EdgeStepOutput | None:
        """Return the latest fused edge pipeline output, if any."""
        with self._scenario_lock:
            if self._interactive_controller is None:
                return None
            return self._interactive_controller.last_output

    def export_report(
        self, scope: ReportScope, fmt: ReportFormat
    ) -> "ReportExportResult":
        """Build and export a downloadable CSV/JSON/PDF/PNG engineering report."""
        from gridmind.reporting.exporter import (
            ReportExportResult,
            ReportSources,
            build_report_payload,
            export_report_payload,
        )

        with self._scenario_lock:
            topology = (
                self._interactive_controller.topology_snapshot()
                if self._interactive_controller is not None
                else None
            )
            history: tuple[SimulationTimelineEntry, ...] = (
                tuple(self._interactive_controller.replay_history())
                if self._interactive_controller is not None
                else ()
            )
            sources = ReportSources(
                unified=self.get_unified_overview(),
                fleet=self.get_transformer_fleet(),
                grid_state=self.get_grid_state(),
                microgrid_status=self.get_microgrid_status(),
                microgrid_schedule=self.get_microgrid_schedule(),
                accounting=self.get_ntl_accounting(),
                alerts=tuple(self.list_alerts(limit=200)),
                flisr_incidents=tuple(self.list_flisr_incidents(limit=100)),
                trace=self.get_latest_trace(),
                topology=topology,
                history=history,
            )
            payload = build_report_payload(scope, sources)
            result = export_report_payload(payload, fmt)
            if not isinstance(result, ReportExportResult):
                raise RuntimeError("unexpected report export result")
            return result

    # ------------------------------- lifecycle ------------------------------ #
    def close(self) -> None:
        if not self._closed:
            self._dispose_interactive_controller()
            self._store.close()
            self._closed = True

    def __enter__(self) -> "EcrioAdapterService":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        del exc_type, exc, tb
        self.close()
