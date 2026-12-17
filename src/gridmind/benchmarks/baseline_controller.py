"""Part D Stage 1 - conventional utility baseline controller & benchmark schemas.

This module defines the frozen Pydantic v2 benchmark result contracts and a
fair, physics-bounded conventional utility baseline:

* sparse unestimated SCADA voltage readings with nominal 1.00 p.u. fill;
* static 120 degC transformer hot-spot alarm (no prognostic early warning);
* manual fault restoration (no automated FLISR restoration within the window);
* fixed time-of-use BESS schedule ignoring thermal / voltage coupling;
* feeder-level billing variance without OpenDSS loss closure;
* cloud-only alerting with no local SQLite WAL store-and-forward queue.

Every metric is measured live by ``gridmind.benchmarks.evaluate`` against the
real OpenDSS + ONNX + HiGHS + SQLite WAL stack.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import Field, model_validator

from gridmind.schemas import GridMindModel, UtcDatetime

_PROJECT_ROOT = Path(__file__).resolve().parents[3]


# --------------------------------------------------------------------------- #
# Benchmark configuration
# --------------------------------------------------------------------------- #
class StateEstimationBenchmarkConfig(GridMindModel):
    """Sparse-sensing and bad-data injection settings for Module 4."""

    observability_fraction: float = Field(gt=0.0, le=1.0)
    voltage_noise_std_pu: float = Field(ge=0.0)
    bias_injection_pu: float
    ieee13_bias_bus: str
    ieee123_bias_bus: str


class ScenarioABenchmarkConfig(GridMindModel):
    """Scenario A thermal + WAN outage benchmark settings."""

    config_path: str
    baseline_alarm_hotspot_c: float
    wan_disconnect_step: int = Field(ge=0)
    wan_reconnect_step: int = Field(ge=1)

    @model_validator(mode="after")
    def _check_wan_window(self) -> ScenarioABenchmarkConfig:
        if self.wan_reconnect_step <= self.wan_disconnect_step:
            raise ValueError("wan_reconnect_step must be greater than wan_disconnect_step")
        return self


class ScenarioBBenchmarkConfig(GridMindModel):
    """Scenario B FLISR benchmark settings."""

    config_path: str


class ScenarioCBenchmarkConfig(GridMindModel):
    """Scenario C EMS + NTL benchmark settings."""

    config_path: str


class BaselineBessConfig(GridMindModel):
    """Fair conventional fixed time-of-use BESS schedule settings."""

    charge_hours: tuple[int, ...] = Field(min_length=1)
    discharge_hours: tuple[int, ...] = Field(min_length=1)
    charge_fraction_of_rated: float = Field(ge=0.0, le=1.0)
    discharge_fraction_of_rated: float = Field(ge=0.0, le=1.0)
    soc_min_pct: float = Field(ge=0.0, le=100.0)
    soc_max_pct: float = Field(ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _check_hours_and_soc(self) -> BaselineBessConfig:
        if any(hour < 0 or hour > 23 for hour in (*self.charge_hours, *self.discharge_hours)):
            raise ValueError("BESS schedule hours must lie in [0, 23]")
        if self.soc_max_pct <= self.soc_min_pct:
            raise ValueError("soc_max_pct must be greater than soc_min_pct")
        return self


class BenchmarkConfig(GridMindModel):
    """Top-level Part D benchmark configuration (``configs/benchmarks.yaml``)."""

    seed: int
    output_dir: str
    state_estimation: StateEstimationBenchmarkConfig
    scenario_a: ScenarioABenchmarkConfig
    scenario_b: ScenarioBBenchmarkConfig
    scenario_c: ScenarioCBenchmarkConfig
    baseline_bess: BaselineBessConfig


def load_benchmark_config(config_path: str | Path) -> BenchmarkConfig:
    """Load and validate ``configs/benchmarks.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"benchmark configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"benchmark configuration must be a mapping: {path}")
    return BenchmarkConfig.model_validate(raw)


# --------------------------------------------------------------------------- #
# Frozen benchmark result schemas
# --------------------------------------------------------------------------- #
class StateEstimationBenchmarkResult(GridMindModel):
    """Module 4 - sparse baseline vs. WLS state-estimation accuracy."""

    feeder_id: str
    node_count: int = Field(ge=1)
    observability_pct: float = Field(ge=0.0, le=100.0)
    noise_std_pu: float = Field(ge=0.0)
    baseline_rmse_pu: float = Field(ge=0.0)
    gridmind_rmse_pu: float = Field(ge=0.0)
    rmse_improvement_pct: float
    baseline_bias_detected: bool
    gridmind_bias_detected: bool
    gridmind_post_rejection_rmse_pu: float = Field(ge=0.0)
    gridmind_median_solve_ms: float = Field(ge=0.0)


class ScenarioAThermalBenchmarkResult(GridMindModel):
    """Module 1 + M1->M3 coupled Scenario A thermal overload benchmark."""

    feeder_id: str
    steps: int = Field(ge=1)
    baseline_first_alarm_step: int | None = None
    gridmind_first_warning_step: int | None = None
    early_warning_lead_steps: int
    early_warning_lead_minutes: int
    peak_hotspot_c: float
    zero_headroom_steps: int = Field(ge=0)
    baseline_peak_import_kw: float = Field(ge=0.0)
    gridmind_peak_import_kw: float = Field(ge=0.0)
    peak_import_reduction_pct: float
    baseline_peak_transformer_kva: float = Field(ge=0.0)
    gridmind_peak_transformer_kva: float = Field(ge=0.0)
    gridmind_flexible_load_shed_kwh: float = Field(ge=0.0)
    gridmind_bess_discharge_kwh: float = Field(ge=0.0)
    onnx_p50_latency_ms: float = Field(ge=0.0)
    onnx_p95_latency_ms: float = Field(ge=0.0)
    fault_mode_onnx_p50_ms: float = Field(default=0.0, ge=0.0)
    fault_mode_onnx_p95_ms: float = Field(default=0.0, ge=0.0)


class ScenarioBFlisrBenchmarkResult(GridMindModel):
    """Module 2 FLISR restoration benchmark."""

    feeder_id: str
    steps: int = Field(ge=1)
    fault_events_evaluated: int = Field(ge=0)
    zone02_unserved_kw: float = Field(ge=0.0)
    zone02_baseline_restored_kw: float = Field(ge=0.0)
    zone02_gridmind_restored_kw: float = Field(ge=0.0)
    zone02_restoration_pct: float
    zone02_switching_steps: tuple[str, ...]
    zone04_unserved_kw: float = Field(ge=0.0)
    zone04_baseline_restored_kw: float = Field(ge=0.0)
    zone04_gridmind_restored_kw: float = Field(ge=0.0)
    zone04_restoration_pct: float
    zone04_switching_steps: tuple[str, ...]
    total_unserved_kw: float = Field(ge=0.0)
    total_restored_kw: float = Field(ge=0.0)
    overall_restoration_pct: float
    radiality_pass_rate_pct: float = Field(ge=0.0, le=100.0)
    powerflow_pass_rate_pct: float = Field(ge=0.0, le=100.0)
    false_positives_healthy_steps: int = Field(ge=0)
    false_positives_scenario_a_c: int = Field(ge=0)
    all_plans_require_operator_approval: bool
    median_planning_ms: float = Field(ge=0.0)
    fault_classifier_p50_ms: float = Field(default=0.0, ge=0.0)
    fault_classifier_p95_ms: float = Field(default=0.0, ge=0.0)


class ScenarioCEmsNtlBenchmarkResult(GridMindModel):
    """Module 3 EMS + Module 5 NTL energy-loss Scenario C benchmark."""

    baseline_peak_import_kw: float = Field(ge=0.0)
    gridmind_peak_import_kw: float = Field(ge=0.0)
    peak_import_reduction_pct: float
    baseline_peak_transformer_kva: float = Field(ge=0.0)
    gridmind_peak_transformer_kva: float = Field(ge=0.0)
    peak_transformer_reduction_pct: float
    baseline_midday_max_v_pu: float = Field(ge=0.0)
    gridmind_midday_max_v_pu: float = Field(ge=0.0)
    gridmind_pv_curtailment_kwh: float = Field(ge=0.0)
    gridmind_soc_violations: int = Field(ge=0)
    gridmind_inverter_violations: int = Field(ge=0)
    ems_median_milp_ms: float = Field(ge=0.0)
    forecaster_p50_ms: float = Field(ge=0.0)
    forecaster_p95_ms: float = Field(ge=0.0)
    energy_supplied_kwh: float = Field(ge=0.0)
    energy_metered_kwh: float = Field(ge=0.0)
    technical_loss_kwh: float = Field(ge=0.0)
    unexplained_residual_kwh: float
    ntl_ratio_pct: float
    baseline_theft_accounts_identified: int = Field(ge=0)
    gridmind_theft_accounts_identified: int = Field(ge=0)
    gridmind_identified_ids: tuple[str, ...]
    drift_account_separated_as_drift: bool
    clean_control_false_theft_flags: int = Field(ge=0)
    all_records_auto_disconnect_false: bool
    ntl_onnx_p50_ms: float = Field(ge=0.0)
    microgrid_forecaster_p50_ms: float = Field(default=0.0, ge=0.0)
    microgrid_forecaster_p95_ms: float = Field(default=0.0, ge=0.0)
    microgrid_forecast_inferences: int = Field(default=0, ge=0)
    gridmind_flexible_load_shifted_kwh: float = Field(default=0.0, ge=0.0)
    gridmind_flex_energy_obligation_met: bool = True
    gridmind_cumulative_efc: float = Field(default=0.0, ge=0.0)
    gridmind_tou_cost_usd: float = 0.0
    gridmind_tou_savings_usd: float = 0.0
    gridmind_renewable_self_consumption_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    gridmind_operating_condition: str = "NORMAL_GRID_CONNECTED"
    commercial_billing_gap_kwh: float = Field(default=0.0, ge=0.0)
    attributed_meter_drift_kwh: float = Field(default=0.0, ge=0.0)
    attributed_suspected_ntl_kwh: float = Field(default=0.0, ge=0.0)
    billing_efficiency_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    collection_efficiency_pct: float = Field(default=96.5, gt=0.0, le=100.0)
    td_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    atc_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    suspected_ntl_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    estimated_revenue_at_risk_usd: float = Field(default=0.0, ge=0.0)
    root_cause_classifier_p50_ms: float = Field(default=0.0, ge=0.0)
    root_cause_classifier_p95_ms: float = Field(default=0.0, ge=0.0)


class OfflineResilienceBenchmarkResult(GridMindModel):
    """Edge AI performance and cloud-disconnect offline resilience benchmark."""

    disconnect_step: int = Field(ge=0)
    reconnect_step: int = Field(ge=1)
    offline_steps_count: int = Field(ge=0)
    baseline_alerts_dropped_offline: int = Field(ge=0)
    baseline_alerts_recovered: int = Field(ge=0)
    gridmind_alerts_buffered_offline: int = Field(ge=0)
    gridmind_alerts_synced_on_reconnect: int = Field(ge=0)
    gridmind_alerts_dropped: int = Field(ge=0)
    gridmind_duplicate_deliveries: int = Field(ge=0)
    pipeline_ieee13_median_ms: float = Field(ge=0.0)
    pipeline_ieee123_median_ms: float = Field(ge=0.0)
    onnx_plugins_loaded: int = Field(ge=0)
    onnx_total_errors: int = Field(ge=0)
    grid_anomaly_detector_p50_ms: float = Field(default=0.0, ge=0.0)
    grid_anomaly_detector_p95_ms: float = Field(default=0.0, ge=0.0)


class ModuleComparisonRow(GridMindModel):
    """One executive comparison-table row rendered into the summary report."""

    module: str
    metric: str
    baseline: str
    gridmind: str
    improvement: str


class UnifiedPlatformBenchmarkResult(GridMindModel):
    """Unified Pillar cross-module directive and composite health metrics."""

    scenario_a_loop_counts: dict[str, int] = Field(default_factory=dict)
    scenario_b_loop_counts: dict[str, int] = Field(default_factory=dict)
    scenario_c_loop_counts: dict[str, int] = Field(default_factory=dict)
    scenario_a_active_loops: tuple[str, ...] = ()
    scenario_b_active_loops: tuple[str, ...] = ()
    scenario_c_active_loops: tuple[str, ...] = ()
    scenario_a_min_platform_health: float = Field(default=100.0, ge=0.0, le=100.0)
    scenario_a_mean_platform_health: float = Field(default=100.0, ge=0.0, le=100.0)
    scenario_b_min_platform_health: float = Field(default=100.0, ge=0.0, le=100.0)
    scenario_b_mean_platform_health: float = Field(default=100.0, ge=0.0, le=100.0)
    scenario_c_min_platform_health: float = Field(default=100.0, ge=0.0, le=100.0)
    scenario_c_mean_platform_health: float = Field(default=100.0, ge=0.0, le=100.0)
    scenario_c_max_platform_health: float = Field(default=100.0, ge=0.0, le=100.0)
    nominal_platform_health_score: float = Field(default=100.0, ge=0.0, le=100.0)
    stressed_platform_health_min: float = Field(default=100.0, ge=0.0, le=100.0)
    registered_onnx_plugins: int = Field(default=8, ge=0)
    safety_invariants_ok: bool = True


class BenchmarkSuiteReport(GridMindModel):
    """Canonical machine-readable empirical benchmark report."""

    generated_at_utc: UtcDatetime
    git_commit_sha: str
    python_version: str
    seed: int
    proprietary_sdk_used: Literal[False] = False
    state_estimation: tuple[StateEstimationBenchmarkResult, ...]
    scenario_a: ScenarioAThermalBenchmarkResult
    scenario_b: ScenarioBFlisrBenchmarkResult
    scenario_c: ScenarioCEmsNtlBenchmarkResult
    offline_resilience: OfflineResilienceBenchmarkResult
    unified_platform: UnifiedPlatformBenchmarkResult = Field(
        default_factory=UnifiedPlatformBenchmarkResult
    )
    summary_table_rows: tuple[ModuleComparisonRow, ...]


# --------------------------------------------------------------------------- #
# Conventional baseline controller
# --------------------------------------------------------------------------- #
class BessUnitLike(Protocol):
    """Structural rating attributes required for the fixed TOU BESS schedule."""

    max_kw: float
    energy_kwh: float


class ConventionalBaselineController:
    """Fair conventional utility baseline (no M1/M3/M4/M5 coupling)."""

    def __init__(self, config: BenchmarkConfig | None = None) -> None:
        self._config = (
            config
            if config is not None
            else load_benchmark_config(_PROJECT_ROOT / "configs" / "benchmarks.yaml")
        )

    @property
    def config(self) -> BenchmarkConfig:
        return self._config

    def estimate_voltages_flat(
        self,
        ground_truth_nodes: Mapping[str, float],
        observed_voltages_pu: Mapping[str, float],
    ) -> tuple[dict[str, float], float]:
        """Raw sparse telemetry with 1.00 p.u. nominal fill for blind nodes."""
        estimates: dict[str, float] = {}
        squared_errors: list[float] = []
        for node_id, truth in ground_truth_nodes.items():
            estimate = float(observed_voltages_pu.get(node_id, 1.0))
            estimates[node_id] = estimate
            squared_errors.append((estimate - float(truth)) ** 2)
        if not squared_errors:
            return estimates, 0.0
        rmse = math.sqrt(sum(squared_errors) / len(squared_errors))
        return estimates, float(rmse)

    def compute_fixed_tou_bess_setpoint(
        self,
        hour_of_day: int,
        bess_unit: BessUnitLike,
        current_soc_pct: float,
        step_minutes: float = 15.0,
    ) -> float:
        """Physically bounded fixed TOU setpoint (positive = discharge)."""
        if step_minutes <= 0.0:
            raise ValueError(f"step_minutes must be positive: {step_minutes}")
        schedule = self._config.baseline_bess
        step_hours = step_minutes / 60.0
        hour = int(hour_of_day) % 24
        max_kw = float(bess_unit.max_kw)
        energy_kwh = float(bess_unit.energy_kwh)
        if max_kw <= 0.0 or energy_kwh <= 0.0:
            raise ValueError("bess_unit must have positive max_kw and energy_kwh")
        soc = float(current_soc_pct)
        if hour in schedule.charge_hours and hour not in schedule.discharge_hours:
            headroom_kwh = max(0.0, schedule.soc_max_pct - soc) / 100.0 * energy_kwh
            charge_kw = min(
                schedule.charge_fraction_of_rated * max_kw,
                headroom_kwh / step_hours,
            )
            return -float(max(0.0, charge_kw))
        if hour in schedule.discharge_hours and hour not in schedule.charge_hours:
            available_kwh = max(0.0, soc - schedule.soc_min_pct) / 100.0 * energy_kwh
            discharge_kw = min(
                schedule.discharge_fraction_of_rated * max_kw,
                available_kwh / step_hours,
            )
            return float(max(0.0, discharge_kw))
        return 0.0

    def check_static_thermal_alarm(
        self, hot_spot_c: float, threshold_c: float = 120.0
    ) -> bool:
        """Static threshold alarm (no prognostic thermal-residual early warning)."""
        return float(hot_spot_c) >= float(threshold_c)

    def evaluate_cloud_only_alert_drop(
        self, alerts_emitted_during_outage: int
    ) -> tuple[int, int]:
        """Cloud-only alerting drops all offline alerts and recovers none."""
        dropped = max(0, int(alerts_emitted_during_outage))
        return dropped, 0
