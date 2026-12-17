"""Unified Pillar contracts - cross-module intelligence fusion & platform health.

These immutable Pydantic v2 models carry the closed-loop directives exchanged by
Modules 1-5 (``CrossModuleContext`` and ``CrossModuleDirective``), the composite
``UnifiedPlatformHealthSnapshot`` exposed by the unified executive API, and the
typed ``UnifiedDecisionLogResponse`` returned by the cross-module decision trace
endpoint.  Every contract preserves the honest generic Ecrio emulation
boundaries and the hard safety invariants (``auto_disconnect: Literal[False]``).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from gridmind.schemas.common import GridMindModel, UtcDatetime, utc_now

CrossModuleModule = Literal["M1", "M2", "M3", "M4", "M5"]
CrossModuleLoopCode = Literal[
    "M1_TO_M3_THERMAL_RELIEF",
    "M4_TO_M3_VOLTAGE_GUARD",
    "M4_TO_M1_SENSOR_TRUST",
    "M4_TO_M5_BAD_DATA_GUARD",
    "M2_TO_M3_FAULT_HOLD",
    "M2_TO_M1_BACKUP_HEADROOM_CHECK",
    "M3_TO_M5_DER_ACCOUNTING_SYNC",
]
EcrioDirectiveChannel = Literal["iota-e", "iota-dm", "iota-dg", "MCPTT_PTT"]
PlatformStatus = Literal["OPTIMAL", "ADVISORY", "DEGRADED", "CRITICAL_ATTENTION"]
ThermalReliefUrgency = Literal["ADVISORY", "HIGH", "CRITICAL"]

CROSS_MODULE_MODULES: tuple[CrossModuleModule, ...] = ("M1", "M2", "M3", "M4", "M5")
CROSS_MODULE_LOOP_CODES: tuple[CrossModuleLoopCode, ...] = (
    "M1_TO_M3_THERMAL_RELIEF",
    "M4_TO_M3_VOLTAGE_GUARD",
    "M4_TO_M1_SENSOR_TRUST",
    "M4_TO_M5_BAD_DATA_GUARD",
    "M2_TO_M3_FAULT_HOLD",
    "M2_TO_M1_BACKUP_HEADROOM_CHECK",
    "M3_TO_M5_DER_ACCOUNTING_SYNC",
)
PLATFORM_HEALTH_WEIGHTS: dict[str, float] = {
    "M1": 0.25,
    "M2": 0.20,
    "M3": 0.20,
    "M4": 0.20,
    "M5": 0.15,
}


class ThermalReliefDirective(GridMindModel):
    """Live M1 -> M3 directive asking the EMS to relieve transformer stress."""

    step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    asset_id: str = ""
    target_peak_reduction_kw: float = Field(default=0.0, ge=0.0)
    urgency: ThermalReliefUrgency = "ADVISORY"
    trigger_reason: str = ""


class VoltageGuardDirective(GridMindModel):
    """Live M4 -> M3 directive carrying WLS voltage / reverse-flow limits."""

    step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    v_max_pu: float = Field(default=1.0, gt=0.0)
    v_min_pu: float = Field(default=1.0, gt=0.0)
    reverse_flow_kw: float = Field(default=0.0, ge=0.0)
    guard_active: bool = True
    trigger_reason: str = ""


class FaultHoldDirective(GridMindModel):
    """Live M2 -> M3 directive placing EMS in FAULT_HOLD during an active fault."""

    step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    fault_type: str = "NONE"
    suspected_section: str = ""
    active: bool = True
    reason: str = ""


class BackupHeadroomCheck(GridMindModel):
    """M2 -> M1 backup/head transformer thermal headroom verification record."""

    step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    fault_type: str = "NONE"
    suspected_section: str = ""
    restored_kw: float = Field(default=0.0, ge=0.0)
    transformer_asset_id: str = ""
    transformer_headroom_kva: float = Field(default=0.0)
    rated_kva: float = Field(default=0.0, ge=0.0)
    current_load_kva: float = Field(default=0.0, ge=0.0)
    projected_loading_kva: float = Field(default=0.0, ge=0.0)
    thermal_violation_risk: bool = False
    requires_operator_approval: bool = True


class DerAccountingSync(GridMindModel):
    """Step-level M3 -> M5 DER generation / BESS / flexible-load accounting sync."""

    step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    pv_generation_kwh: float = Field(default=0.0, ge=0.0)
    wind_generation_kwh: float = Field(default=0.0, ge=0.0)
    bess_charge_kwh: float = Field(default=0.0, ge=0.0)
    bess_discharge_kwh: float = Field(default=0.0, ge=0.0)
    planned_bess_net_kw: float = 0.0
    flexible_load_shifted_kwh: float = 0.0
    grid_import_kwh: float = Field(default=0.0, ge=0.0)
    grid_export_kwh: float = Field(default=0.0, ge=0.0)
    operating_condition: str = "NORMAL_GRID_CONNECTED"


class CrossModuleContext(GridMindModel):
    """Shared per-step cross-module state passed through the five modules."""

    feeder_id: str
    step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    bad_data_detected: bool = False
    bad_data_buses: tuple[str, ...] = ()
    bad_data_max_lnr: float = Field(default=0.0, ge=0.0)
    bad_data_anomaly_mode: str = "NORMAL_STATE"
    m1_sensor_trust_assets: tuple[str, ...] = ()
    m5_bad_data_guarded_meters: tuple[str, ...] = ()
    thermal_relief: ThermalReliefDirective | None = None
    voltage_guard: VoltageGuardDirective | None = None
    fault_hold: FaultHoldDirective | None = None
    backup_headroom_check: BackupHeadroomCheck | None = None
    der_sync: DerAccountingSync | None = None
    m3_fault_hold_suppressed_charge_kw: float = Field(default=0.0, ge=0.0)
    m3_fault_hold_held_flexible_kw: float = 0.0


class CrossModuleDirective(GridMindModel):
    """Auditable per-step closed-loop directive emitted by DecisionFusionEngine."""

    directive_id: str
    feeder_id: str = ""
    step: int = Field(ge=0)
    timestamp: UtcDatetime
    loop_code: CrossModuleLoopCode
    source_module: CrossModuleModule
    target_module: CrossModuleModule
    trigger_signal: str
    action_taken: str
    quantified_impact: str
    requires_human_approval: bool = False
    auto_disconnect: Literal[False] = False
    ecrio_channel: EcrioDirectiveChannel


class UnifiedPlatformHealthSnapshot(GridMindModel):
    """Composite five-module platform health & safety invariant snapshot."""

    feeder_id: str = ""
    scenario_id: str = ""
    step: int = Field(default=0, ge=0)
    timestamp: UtcDatetime = Field(default_factory=utc_now)
    platform_health_score: float = Field(default=100.0, ge=0.0, le=100.0)
    platform_status: PlatformStatus = "OPTIMAL"
    module_summaries: dict[str, dict[str, object]] = Field(default_factory=dict)
    active_feedback_loops: list[str] = Field(default_factory=list)
    total_cross_module_directives: int = Field(default=0, ge=0)
    registered_onnx_plugins: int = Field(default=8, ge=0)
    offline_wal_pending: int = Field(default=0, ge=0)
    cloud_connected: bool = True
    safety_invariants: dict[str, bool] = Field(
        default_factory=lambda: {
            "software_only": True,
            "human_in_the_loop_flisr": True,
            "audit_only_ntl": True,
            "proprietary_sdk_used": False,
        }
    )
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False

    @model_validator(mode="after")
    def _check_safety_invariants(self) -> UnifiedPlatformHealthSnapshot:
        required: dict[str, bool] = {
            "software_only": True,
            "human_in_the_loop_flisr": True,
            "audit_only_ntl": True,
            "proprietary_sdk_used": False,
        }
        for key, expected in required.items():
            if self.safety_invariants.get(key) is not expected:
                raise ValueError(
                    f"safety_invariants['{key}'] must be {expected} for GRIDMIND"
                )
        return self


class UnifiedDecisionLogResponse(GridMindModel):
    """Typed filtered cross-module decision trace log response."""

    total_count: int = Field(default=0, ge=0)
    loop_counts: dict[str, int] = Field(default_factory=dict)
    decisions: list[CrossModuleDirective] = Field(default_factory=list)
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False
