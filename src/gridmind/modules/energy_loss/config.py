"""Configuration models for Module 5 - Energy Loss Intelligence & NTL detection."""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

FEATURE_COUNT = 8


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EnergyBalanceConfig(_Frozen):
    """Feeder-level energy balance reconciliation thresholds."""

    ntl_alert_threshold_pct: float = Field(default=3.0, gt=0.0)
    technical_loss_fallback_pct: float = Field(default=3.5, ge=0.0)
    meter_aggregation_tolerance_pct: float = Field(default=0.5, ge=0.0)


class FeatureExtractionConfig(_Frozen):
    """Per-account load-profile feature extraction settings."""

    baseline_prefix_steps: int = Field(default=16, ge=1)
    zero_read_threshold_kwh: float = Field(default=0.005, ge=0.0)
    peer_min_group_size: int = Field(default=3, ge=1)
    rolling_window: int = Field(default=4, ge=1)
    under_report_ratio: float = Field(default=0.85, gt=0.0, lt=1.0)
    min_expected_kwh: float = Field(default=1.0e-6, gt=0.0)


class RankerConfig(_Frozen):
    """ONNX theft-ranker plug-in and training settings."""

    plugin_name: str = "ntl_ranker"
    model_path: str = "data/models/ntl_ranker.onnx"
    manifest_path: str = "data/models/ntl_ranker.manifest.json"
    n_features: int = Field(default=FEATURE_COUNT, ge=1)
    training_accounts: int = Field(default=1200, ge=20)
    test_fraction: float = Field(default=0.25, gt=0.0, lt=0.5)
    theft_probability_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    drift_slope_max_drop_ratio: float = Field(default=0.08, ge=0.0)
    max_reported_accounts: int = Field(default=15, ge=1)

    def model_post_init(self, __context: object) -> None:
        if self.n_features != FEATURE_COUNT:
            raise ValueError(f"n_features must be {FEATURE_COUNT} for the canonical feature schema")


class RootCauseClassifierConfig(_Frozen):
    """8th ONNX plug-in - 4-class energy-accounting root-cause classifier."""

    plugin_name: str = "ntl_root_cause_classifier"
    model_path: str = "data/models/ntl_root_cause_classifier.onnx"
    manifest_path: str = "data/models/ntl_root_cause_classifier.manifest.json"
    n_features: int = Field(default=12, ge=1)
    training_samples_per_class: int = Field(default=600, ge=20)
    test_fraction: float = Field(default=0.2, gt=0.0, lt=0.5)
    theft_probability_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    flat_read_fraction_threshold: float = Field(default=0.25, ge=0.0, le=1.0)
    commercial_gap_ratio_threshold: float = Field(default=0.05, ge=0.0, le=1.0)


class EnergyAccountingConfig(_Frozen):
    """RDSS / DISCOM energy-accounting defaults (AT&C vs. NTL split)."""

    default_collection_efficiency_pct: float = Field(default=96.5, gt=0.0, le=100.0)
    default_tariff_usd_per_kwh: float = Field(default=0.14, gt=0.0, le=5.0)
    priority_weight_classifier: float = Field(default=0.35, ge=0.0, le=1.0)
    priority_weight_energy: float = Field(default=0.20, ge=0.0, le=1.0)
    priority_weight_peer_zscore: float = Field(default=0.15, ge=0.0, le=1.0)
    priority_weight_step_drop: float = Field(default=0.10, ge=0.0, le=1.0)
    priority_weight_zone_residual: float = Field(default=0.20, ge=0.0, le=1.0)


class ClassificationConfig(_Frozen):
    """Physical safety-net rules applied after the ONNX theft probability."""

    drift_min_deficit_ratio: float = Field(default=0.008, ge=0.0)
    drift_max_deficit_ratio: float = Field(default=0.10, gt=0.0)
    hard_deficit_ratio: float = Field(default=0.12, gt=0.0)
    glitch_zero_read_fraction: float = Field(default=0.03, ge=0.0)
    glitch_ratio_std: float = Field(default=0.08, ge=0.0)

    def model_post_init(self, __context: object) -> None:
        if not self.drift_min_deficit_ratio < self.drift_max_deficit_ratio:
            raise ValueError("drift_min_deficit_ratio must be below drift_max_deficit_ratio")
        if self.hard_deficit_ratio < self.drift_max_deficit_ratio:
            raise ValueError("hard_deficit_ratio must not be below drift_max_deficit_ratio")


class EnergyLossConfig(_Frozen):
    """Top-level Module 5 configuration (``configs/energy_loss.yaml``)."""

    seed: int = 20260302
    window_steps: int = Field(default=96, ge=2, le=672)
    step_minutes: float = Field(default=15.0, gt=0.0)
    min_window_steps: int = Field(default=24, ge=1)
    energy_balance: EnergyBalanceConfig = Field(default_factory=EnergyBalanceConfig)
    feature_extraction: FeatureExtractionConfig = Field(
        default_factory=FeatureExtractionConfig
    )
    ranker: RankerConfig = Field(default_factory=RankerConfig)
    root_cause_classifier: RootCauseClassifierConfig = Field(
        default_factory=RootCauseClassifierConfig
    )
    accounting: EnergyAccountingConfig = Field(default_factory=EnergyAccountingConfig)
    classification: ClassificationConfig = Field(default_factory=ClassificationConfig)

    def model_post_init(self, __context: object) -> None:
        if self.min_window_steps > self.window_steps:
            raise ValueError("min_window_steps must not exceed window_steps")

    @property
    def step_hours(self) -> float:
        return self.step_minutes / 60.0


def load_energy_loss_config(config_path: str | Path) -> EnergyLossConfig:
    """Load and validate ``configs/energy_loss.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"energy loss configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"energy loss configuration must be a mapping: {path}")
    return EnergyLossConfig.model_validate(raw)
