"""Level 3 product contracts: digital twin, scenario injector and reports.

These immutable Pydantic v2 models expose the interactive product surface on
top of the unified five-module GRIDMIND platform:

* :class:`DigitalTwinTopologySnapshot` - live visual distribution-grid graph
  with per-asset inspector payloads and executive summary counters;
* :class:`InteractiveSimulationStateResponse` and
  :class:`SimulationControlRequest` - deterministic playback controls over the
  in-process OpenDSS/ONNX/MILP digital twin;
* :class:`ScenarioInjectionRequest` / :class:`ScenarioInjectionResponse` - the
  eight bounded disturbance injectors and their immediate cross-module effects;
* :class:`EngineeringReportPayload` - the structured multi-format CSV, JSON,
  PDF and PNG report document model.

Every contract preserves GRIDMIND's honest software-only boundaries:
``telemetry_source`` is always ``REAL_TIME_SIMULATED_TELEMETRY``,
``proprietary_sdk_used`` is ``False``, FLISR switching always requires operator
approval and NTL records never auto-disconnect.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from gridmind.schemas.common import GridMindModel, UtcDatetime, utc_now

TelemetrySource = Literal["REAL_TIME_SIMULATED_TELEMETRY"]
TELEMETRY_SOURCE: TelemetrySource = "REAL_TIME_SIMULATED_TELEMETRY"

InteractiveSimulationStatus = Literal["IDLE", "RUNNING", "PAUSED", "COMPLETED"]
SimulationControlAction = Literal["START", "PAUSE", "STEP", "RESET", "SET_SPEED"]
InjectionType = Literal[
    "TRANSFORMER_OVERLOAD",
    "TRANSFORMER_DEGRADATION",
    "FEEDER_FAULT",
    "RENEWABLE_FLUCTUATION",
    "BATTERY_CONSTRAINT",
    "VOLTAGE_IMBALANCE",
    "ENERGY_THEFT_DISCREPANCY",
    "COMMUNICATION_INTERRUPTION",
]
INJECTION_TYPES: tuple[InjectionType, ...] = (
    "TRANSFORMER_OVERLOAD",
    "TRANSFORMER_DEGRADATION",
    "FEEDER_FAULT",
    "RENEWABLE_FLUCTUATION",
    "BATTERY_CONSTRAINT",
    "VOLTAGE_IMBALANCE",
    "ENERGY_THEFT_DISCREPANCY",
    "COMMUNICATION_INTERRUPTION",
)

DigitalTwinAssetType = Literal[
    "SUBSTATION",
    "TRANSFORMER",
    "BUS",
    "PV_DER",
    "WIND_DER",
    "BESS",
    "CONSUMER_LOAD",
]
DigitalTwinNodeStatus = Literal["NORMAL", "WARNING", "CRITICAL", "FAULTED", "OFFLINE"]
DigitalTwinEdgeType = Literal[
    "FEEDER_LINE",
    "TRANSFORMER_LINK",
    "SECTIONALIZING_SWITCH",
    "TIE_SWITCH",
]
TwinObservabilityTier = Literal["DIRECT_SENSOR", "PSEUDO_ESTIMATED"]

ReportScope = Literal[
    "unified",
    "m1_transformer",
    "m2_fault_flisr",
    "m3_microgrid",
    "m4_state_estimation",
    "m5_ntl_accounting",
]
REPORT_SCOPES: tuple[ReportScope, ...] = (
    "unified",
    "m1_transformer",
    "m2_fault_flisr",
    "m3_microgrid",
    "m4_state_estimation",
    "m5_ntl_accounting",
)
ReportFormat = Literal["csv", "json", "pdf", "png"]
REPORT_FORMATS: tuple[ReportFormat, ...] = ("csv", "json", "pdf", "png")
ReportCell = str | int | float | bool | None

ALLOWED_SPEED_MULTIPLIERS: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0)


def _check_speed(value: float | None) -> float | None:
    if value is None:
        return None
    if value not in ALLOWED_SPEED_MULTIPLIERS:
        allowed = ", ".join(f"{item:g}" for item in ALLOWED_SPEED_MULTIPLIERS)
        raise ValueError(f"speed_multiplier must be one of [{allowed}]")
    return float(value)


class ActiveInjectionRecord(GridMindModel):
    """One active, reversible disturbance currently applied to the simulator."""

    injection_id: str
    injection_type: InjectionType
    target_asset: str | None = None
    severity: float = Field(default=1.0, ge=0.1, le=3.0)
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)
    notes: str = ""
    applied_at_utc: UtcDatetime = Field(default_factory=utc_now)
    started_step: int = Field(default=0, ge=0)
    responding_modules: list[str] = Field(default_factory=list)
    reversible: Literal[True] = True
    requires_operator_approval: Literal[True] = True
    auto_disconnect: Literal[False] = False


class ScenarioInjectionRequest(GridMindModel):
    """Bounded operator request to inject one synthetic grid disturbance."""

    injection_type: InjectionType
    target_asset: str | None = None
    severity: float = Field(default=1.0, ge=0.1, le=3.0)
    notes: str = ""
    fault_type: Literal["SLG", "LL", "THREE_PHASE"] = "SLG"
    renewable_mode: Literal["CLOUD_DROP", "SURGE"] = "CLOUD_DROP"


class ScenarioInjectionResponse(GridMindModel):
    """Immediate cross-module response after an injected disturbance."""

    injection_id: str
    injection_type: InjectionType
    applied: bool = True
    target_asset: str | None = None
    severity: float = Field(ge=0.1, le=3.0)
    step: int = Field(ge=0)
    responding_modules: list[str] = Field(default_factory=list)
    new_alerts: list[str] = Field(default_factory=list)
    new_alert_count: int = Field(default=0, ge=0)
    responding_directives: list[str] = Field(default_factory=list)
    updated_health_score: float = Field(default=100.0, ge=0.0, le=100.0)
    telemetry_source: TelemetrySource = TELEMETRY_SOURCE
    details: dict[str, str | int | float | bool] = Field(default_factory=dict)
    active_injections: list[ActiveInjectionRecord] = Field(default_factory=list)
    requires_operator_approval: Literal[True] = True
    auto_disconnect: Literal[False] = False
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class SimulationTimelineEntry(GridMindModel):
    """Compact per-step simulated telemetry record for replay scrubbing."""

    sim_step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    feeder_id: str = ""
    substation_import_kw: float = 0.0
    pv_generation_kw: float = 0.0
    wind_generation_kw: float = 0.0
    load_kw: float = 0.0
    bess_power_kw: float = 0.0
    bess_soc_pct: float = 0.0
    voltage_min_pu: float = 1.0
    voltage_max_pu: float = 1.0
    transformer_hot_spot_c: float = 0.0
    transformer_top_oil_c: float = 0.0
    transformer_health_index: float = 100.0
    transformer_risk_level: str = "NORMAL"
    transformer_fault_mode: str = "NORMAL"
    flisr_fault_detected: bool = False
    flisr_fault_type: str | None = None
    flisr_suspected_section: str | None = None
    flisr_unserved_kw: float = 0.0
    flisr_restored_kw: float = 0.0
    grid_anomaly_mode: str = "NORMAL_STATE"
    bad_data_flags: list[str] = Field(default_factory=list)
    platform_health_score: float = Field(default=100.0, ge=0.0, le=100.0)
    alerts_count: int = Field(default=0, ge=0)
    directives_count: int = Field(default=0, ge=0)
    active_injections: list[str] = Field(default_factory=list)
    operating_condition: str = "NORMAL_GRID_CONNECTED"
    active_conditions: list[str] = Field(default_factory=list)
    estimated_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    atc_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    suspected_ntl_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class InteractiveSimulationStateResponse(GridMindModel):
    """Current state of the interactive in-memory simulation controller."""

    status: InteractiveSimulationStatus = "IDLE"
    current_step: int = Field(default=0, ge=0)
    total_steps: int = Field(default=0, ge=0)
    speed_multiplier: float = 1.0
    feeder_id: str = ""
    scenario_id: str = ""
    active_injections: list[ActiveInjectionRecord] = Field(default_factory=list)
    telemetry_source: TelemetrySource = TELEMETRY_SOURCE
    latest_health_score: float = Field(default=100.0, ge=0.0, le=100.0)
    latest_platform_status: str = "OPTIMAL"
    cloud_connected: bool = True
    last_step_latency_ms: float = Field(default=0.0, ge=0.0)
    recent_timeline: list[SimulationTimelineEntry] = Field(default_factory=list)
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False
    auto_disconnect: Literal[False] = False


class SimulationControlRequest(GridMindModel):
    """Playback control command for the interactive simulation controller."""

    action: SimulationControlAction
    steps: int = Field(default=1, ge=1, le=200)
    speed_multiplier: float | None = None
    feeder_id: str | None = None
    scenario_id: str | None = None

    @field_validator("speed_multiplier")
    @classmethod
    def _validate_speed(cls, value: float | None) -> float | None:
        return _check_speed(value)

    @model_validator(mode="after")
    def _require_speed_for_set_speed(self) -> SimulationControlRequest:
        if self.action == "SET_SPEED" and self.speed_multiplier is None:
            raise ValueError("SET_SPEED requires speed_multiplier (1.0, 2.0, 5.0, or 10.0)")
        return self


class DigitalTwinNode(GridMindModel):
    """One asset node in the visual distribution-grid digital twin."""

    node_id: str
    asset_type: DigitalTwinAssetType
    label: str = ""
    x: float
    y: float
    voltage_pu: float = 1.0
    loading_pct: float = 0.0
    status: DigitalTwinNodeStatus = "NORMAL"
    observability_tier: TwinObservabilityTier = "PSEUDO_ESTIMATED"
    inspector_details: dict[str, object] = Field(default_factory=dict)


class DigitalTwinEdge(GridMindModel):
    """One electrical branch or switch edge in the visual digital twin."""

    edge_id: str
    from_node: str
    to_node: str
    edge_type: DigitalTwinEdgeType
    is_closed: bool = True
    loading_pct: float = 0.0
    reverse_power_flow: bool = False
    is_faulted_segment: bool = False
    label: str = ""


class DigitalTwinSummary(GridMindModel):
    """Executive summary counters for the digital twin snapshot."""

    monitored_transformers: int = Field(default=0, ge=0)
    active_anomalies: int = Field(default=0, ge=0)
    current_network_loading_pct: float = Field(default=0.0, ge=0.0)
    renewable_generation_kw: float = Field(default=0.0, ge=0.0)
    bess_soc_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    active_faults: int = Field(default=0, ge=0)
    estimated_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    atc_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    suspected_ntl_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    platform_health_score: float = Field(default=100.0, ge=0.0, le=100.0)


class DigitalTwinTopologySnapshot(GridMindModel):
    """Live visual topology snapshot plus executive summary counters."""

    feeder_id: str = ""
    step: int = Field(default=0, ge=0)
    timestamp_utc: UtcDatetime = Field(default_factory=utc_now)
    nodes: list[DigitalTwinNode] = Field(default_factory=list)
    edges: list[DigitalTwinEdge] = Field(default_factory=list)
    summary: DigitalTwinSummary = Field(default_factory=DigitalTwinSummary)
    monitored_transformers: int = Field(default=0, ge=0)
    active_anomalies: int = Field(default=0, ge=0)
    current_network_loading_pct: float = Field(default=0.0, ge=0.0)
    renewable_generation_kw: float = Field(default=0.0, ge=0.0)
    bess_soc_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    active_faults: int = Field(default=0, ge=0)
    estimated_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    atc_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    suspected_ntl_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    platform_health_score: float = Field(default=100.0, ge=0.0, le=100.0)
    telemetry_source: TelemetrySource = TELEMETRY_SOURCE
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False
    auto_disconnect: Literal[False] = False


class EngineeringReportPayload(GridMindModel):
    """Deterministic multi-format engineering report document payload."""

    scope: ReportScope
    generated_at: UtcDatetime = Field(default_factory=utc_now)
    gridmind_version: Literal["3.0.0"] = "3.0.0"
    telemetry_source: TelemetrySource = TELEMETRY_SOURCE
    proprietary_sdk_used: Literal[False] = False
    auto_disconnect: Literal[False] = False
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    feeder_id: str = ""
    scenario_id: str = ""
    sim_step: int = Field(default=0, ge=0)
    platform_health_score: float = Field(default=100.0, ge=0.0, le=100.0)
    platform_status: str = "OPTIMAL"
    module_scores: dict[str, float] = Field(default_factory=dict)
    summary_metrics: dict[str, float] = Field(default_factory=dict)
    metric_units: dict[str, str] = Field(default_factory=dict)
    summary_text: dict[str, str] = Field(default_factory=dict)
    timeseries: list[dict[str, ReportCell]] = Field(default_factory=list)
    assets: list[dict[str, ReportCell]] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    flisr_incidents: list[dict[str, ReportCell]] = Field(default_factory=list)
    system_boundaries: list[str] = Field(
        default_factory=lambda: [
            "100% software-only digital twin; zero physical hardware or live SCADA feeds",
            "Generic open-API Ecrio compatibility adapter (proprietary_sdk_used: false)",
            "Decision support only; not a certified protection relay or breaker controller",
            "FLISR switching requires explicit operator approval; "
            "NTL audit-only (no auto-disconnect)",
        ]
    )
    safety_disclaimer: str = (
        "GRIDMIND is an operational decision-support and simulation platform. "
        "All telemetry is real-time simulated telemetry from OpenDSS, ONNX Runtime "
        "and HiGHS. No switching or consumer disconnection is ever auto-executed."
    )
