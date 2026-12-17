"""Configuration models for Module 3 - Renewable Energy & Microgrid EMS."""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from gridmind.modules.renewable_ems.microgrid_physics import (
    FlexibleLoadSpec,
    default_flexible_load_specs,
)

FEATURE_COUNT = 12


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ForecasterConfig(_Frozen):
    """ONNX 4-hour PV & feeder load forecaster settings."""

    plugin_name: str = "pv_load_forecast"
    model_path: str = "data/models/pv_load_forecast.onnx"
    manifest_path: str = "data/models/pv_load_forecast.manifest.json"
    training_days: int = Field(default=90, ge=2)
    test_fraction: float = Field(default=0.20, gt=0.0, lt=0.5)
    n_features: int = Field(default=FEATURE_COUNT, ge=1)
    history_lags: list[int] = Field(default_factory=lambda: [0, 1, 2, 4])

    @field_validator("history_lags")
    @classmethod
    def _check_lags(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("history_lags must not be empty")
        if any(lag < 0 for lag in value):
            raise ValueError("history_lags must be non-negative")
        if len(set(value)) != len(value):
            raise ValueError("history_lags must not contain duplicates")
        return value

    def model_post_init(self, __context: object) -> None:
        if self.n_features != FEATURE_COUNT:
            raise ValueError(f"n_features must be {FEATURE_COUNT} for the canonical feature schema")


class BessConfig(_Frozen):
    """Shared BESS physics parameters (per-unit ratings come from FeederConfig)."""

    soc_min_pct: float = Field(default=15.0, ge=0.0, le=100.0)
    soc_max_pct: float = Field(default=90.0, ge=0.0, le=100.0)
    offline_soc_reserve_pct: float = Field(default=25.0, ge=15.0, le=50.0)
    charge_efficiency: float = Field(default=0.94, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.94, gt=0.0, le=1.0)
    default_initial_soc_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    degradation_cost_per_kwh: float = Field(default=0.04, ge=0.0)
    terminal_energy_value_per_kwh: float = Field(default=0.0, ge=0.0)
    p_charge_max_kw: float | None = Field(default=None, gt=0.0)
    p_discharge_max_kw: float | None = Field(default=None, gt=0.0)
    s_max_kva: float | None = Field(default=None, gt=0.0)

    def model_post_init(self, __context: object) -> None:
        if not self.soc_min_pct < self.soc_max_pct:
            raise ValueError("soc_min_pct must be strictly below soc_max_pct")
        if not self.soc_min_pct <= self.offline_soc_reserve_pct < self.soc_max_pct:
            raise ValueError(
                "offline_soc_reserve_pct must lie in [soc_min_pct, soc_max_pct)"
            )

    def effective_soc_min_pct(
        self, *, cloud_connected: bool = True, offline_reserve_pct: float | None = None
    ) -> float:
        """Effective BESS lower SoC floor (tightened during WAN/cloud outages)."""
        floor = self.soc_min_pct
        if not cloud_connected:
            reserve = (
                self.offline_soc_reserve_pct
                if offline_reserve_pct is None
                else offline_reserve_pct
            )
            floor = max(floor, min(self.soc_max_pct, reserve))
        return float(floor)


class TariffConfig(_Frozen):
    """Time-of-use energy tariff, export penalty and peak demand charge."""

    off_peak_price: float = Field(default=0.11, ge=0.0)
    mid_peak_price: float = Field(default=0.18, ge=0.0)
    on_peak_price: float = Field(default=0.34, ge=0.0)
    on_peak_hours: list[int] = Field(default_factory=lambda: [16, 17, 18, 19, 20, 21])
    off_peak_hours: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 22, 23])
    export_credit_per_kwh: float = Field(default=0.05, ge=0.0)
    export_penalty_per_kwh: float = Field(default=0.0, ge=0.0)
    peak_demand_charge_per_kw: float = Field(default=0.45, ge=0.0)

    @field_validator("on_peak_hours", "off_peak_hours")
    @classmethod
    def _check_hours(cls, value: list[int]) -> list[int]:
        invalid = [hour for hour in value if not 0 <= hour <= 23]
        if invalid:
            raise ValueError(f"tariff hours must lie in 0..23: {invalid}")
        if len(set(value)) != len(value):
            raise ValueError("tariff hours must not contain duplicates")
        return value

    @field_validator("on_peak_hours", "off_peak_hours", mode="after")
    @classmethod
    def _sorted_hours(cls, value: list[int]) -> list[int]:
        return sorted(value)

    def tou_price_per_kwh(self, hour: int) -> float:
        """Energy price in $/kWh for an hour of day (UTC)."""
        hour = hour % 24
        if hour in self.on_peak_hours:
            return self.on_peak_price
        if hour in self.off_peak_hours:
            return self.off_peak_price
        return self.mid_peak_price

    def export_net_value_per_kwh(self, hour: int) -> float:
        """Net export cost ($/kWh): negative means feed-in credit revenue."""
        del hour
        return float(self.export_penalty_per_kwh - self.export_credit_per_kwh)


class PenaltyConfig(_Frozen):
    """Soft-constraint and opportunity-cost penalties ($/kWh or $/kW)."""

    pv_curtailment_per_kwh: float = Field(default=0.25, ge=0.0)
    flexible_load_shed_per_kwh: float = Field(default=2.00, ge=0.0)
    transformer_overload_per_kwh: float = Field(default=5.00, ge=0.0)
    voltage_high_export_penalty_per_kwh: float = Field(default=0.60, ge=0.0)
    voltage_low_import_penalty_per_kwh: float = Field(default=0.35, ge=0.0)


class ConstraintsConfig(_Frozen):
    """Physical limits and coupling rules of the rolling-horizon MILP."""

    max_flexible_load_shed_fraction: float = Field(default=0.15, ge=0.0, le=1.0)
    assumed_power_factor: float = Field(default=0.95, gt=0.0, le=1.0)
    voltage_high_margin_pu: float = Field(default=1.035, gt=0.0)
    voltage_low_margin_pu: float = Field(default=0.960, gt=0.0)
    max_reverse_export_kw_normal: float = Field(default=500.0, ge=0.0)
    max_reverse_export_kw_high_voltage: float = Field(default=50.0, ge=0.0)
    solver_time_limit_s: float = Field(default=0.5, gt=0.0)
    mip_rel_gap: float = Field(default=1e-3, ge=0.0)

    risk_gamma_elevated: float = Field(default=0.90, gt=0.0, le=1.0)
    risk_gamma_high: float = Field(default=0.80, gt=0.0, le=1.0)
    risk_gamma_critical: float = Field(default=0.70, gt=0.0, le=1.0)
    zero_headroom_load_cap_fraction: float = Field(default=0.85, gt=0.0, le=1.0)

    near_term_steps: int = Field(default=4, ge=0)
    flexible_load_id: str = Field(default="feeder_flexible_load", min_length=1)
    peak_tolerance_kw: float = Field(default=1e-4, ge=0.0)

    def model_post_init(self, __context: object) -> None:
        if not self.voltage_low_margin_pu < self.voltage_high_margin_pu:
            raise ValueError("voltage_low_margin_pu must be below voltage_high_margin_pu")
        if self.max_reverse_export_kw_high_voltage > self.max_reverse_export_kw_normal:
            raise ValueError("high-voltage export cap must not exceed the normal export cap")


class WindConfig(_Frozen):
    """Pure-software wind turbine model settings (runtime OpenDSS injection)."""

    name: str = "gridmind_wind_67"
    bus: str = "67"
    kv: float = 4.16
    phases: tuple[int, ...] = (1, 2, 3)
    rated_kw: float = Field(default=200.0, gt=0.0)
    cut_in_ms: float = Field(default=3.0, gt=0.0)
    rated_ms: float = Field(default=12.0, gt=0.0)
    cut_out_ms: float = Field(default=25.0, gt=0.0)
    air_density_ratio: float = Field(default=1.0, gt=0.0)
    default_enabled: bool = False

    def model_post_init(self, __context: object) -> None:
        if not self.cut_in_ms < self.rated_ms < self.cut_out_ms:
            raise ValueError("wind speeds must satisfy cut_in < rated < cut_out")


class MicrogridForecastConfig(_Frozen):
    """Sixth ONNX plugin: multi-output solar + wind + load forecast horizon."""

    plugin_name: str = "microgrid_renewable_forecast"
    model_path: str = "data/models/microgrid_renewable_forecast.onnx"
    manifest_path: str = "data/models/microgrid_renewable_forecast.manifest.json"
    n_features: int = 16
    horizon_steps: int = 16


class RenewableEmsConfig(_Frozen):
    """Top-level Module 3 configuration (``configs/renewable_ems.yaml``)."""

    seed: int = 20260301
    step_minutes: float = Field(default=15.0, gt=0.0)
    horizon_steps: int = Field(default=16, ge=1, le=96)
    forecaster: ForecasterConfig = Field(default_factory=ForecasterConfig)
    microgrid_forecaster: MicrogridForecastConfig = Field(
        default_factory=MicrogridForecastConfig
    )
    bess: BessConfig = Field(default_factory=BessConfig)
    tariff: TariffConfig = Field(default_factory=TariffConfig)
    penalties: PenaltyConfig = Field(default_factory=PenaltyConfig)
    constraints: ConstraintsConfig = Field(default_factory=ConstraintsConfig)
    flexible_loads: tuple[FlexibleLoadSpec, ...] = Field(
        default_factory=default_flexible_load_specs
    )
    wind: WindConfig = Field(default_factory=WindConfig)

    @property
    def step_hours(self) -> float:
        return self.step_minutes / 60.0


def load_renewable_ems_config(config_path: str | Path) -> RenewableEmsConfig:
    """Load and validate ``configs/renewable_ems.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"renewable EMS configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"renewable EMS configuration must be a mapping: {path}")
    return RenewableEmsConfig.model_validate(raw)
