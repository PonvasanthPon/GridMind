"""Module 1 - Transformer Intelligence monitor.

Combines a *digital thermal shadow* (a healthy C57.91 reference model stepped
from the measured load factor and ambient temperature) with the ONNX
``transformer_risk`` plug-in served through :class:`OnnxPluginHost`.

The monitor is deliberately scoped to **physics-informed thermal-stress
monitoring, early cooling-degradation / overload anomaly detection and dynamic
thermal headroom estimation** - it never claims a multi-year Remaining Useful
Life forecast.

Headroom: the steady-state IEEE C57.91 hot-spot equation is monotonic in the
load factor ``K``, so a 20-step bisection finds the largest ``K_safe`` that
keeps the hot spot at ``target_hotspot_c`` (derated while a cooling residual is
present); ``recommended_headroom_kva`` is the remaining kVA before that limit.
"""

from pathlib import Path
from typing import Any

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from gridmind.edge_runtime import ModelManifest, OnnxPluginHost
from gridmind.modules.transformer_intel.features import (
    FEATURE_NAMES,
    extract_feature_vector,
)
from gridmind.schemas import (
    GridMindModel,
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
    TransformerSensorReading,
)
from gridmind.simulation.thermal_model import C5791Config, TransformerThermalModel

Array = np.ndarray[Any, Any]


class RiskThresholds(BaseModel):
    """IEEE C57.91 limits combined with the ONNX anomaly score."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    critical_hotspot_c: float = 130.0
    critical_top_oil_c: float = 110.0
    critical_hotspot_score_c: float = 120.0
    critical_score: float = Field(default=0.70, ge=0.0, le=1.0)
    high_hotspot_c: float = 115.0
    high_top_oil_c: float = 102.0
    high_score: float = Field(default=0.75, ge=0.0, le=1.0)
    high_residual_c: float = 10.0
    elevated_hotspot_c: float = 105.0
    elevated_score: float = Field(default=0.45, ge=0.0, le=1.0)
    elevated_residual_c: float = 5.0


class HeadroomConfig(BaseModel):
    """Dynamic headroom bisection settings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_derate_c: float = Field(default=15.0, ge=0.0)
    k_safe_min: float = Field(default=0.0, ge=0.0)
    k_safe_max: float = Field(default=1.25, gt=0.0)
    bisection_iterations: int = Field(default=20, ge=1)

    def model_post_init(self, __context: object) -> None:
        if self.k_safe_max <= self.k_safe_min:
            raise ValueError("k_safe_max must be greater than k_safe_min")


class TransformerIntelConfig(GridMindModel):
    """Configuration of Module 1 (``configs/transformer_intel.yaml``)."""

    plugin_id: str = "transformer_risk"
    model_manifest_path: str = "data/models/transformer_risk.manifest.json"
    training_seed: int = 42
    target_hotspot_c: float = 110.0
    feature_schema: list[str] = Field(default_factory=lambda: list(FEATURE_NAMES))
    risk_thresholds: RiskThresholds = Field(default_factory=RiskThresholds)
    headroom: HeadroomConfig = Field(default_factory=HeadroomConfig)

    @field_validator("feature_schema")
    @classmethod
    def _check_schema(cls, value: list[str]) -> list[str]:
        if tuple(value) != FEATURE_NAMES:
            raise ValueError(
                f"feature_schema must list the canonical features {list(FEATURE_NAMES)}"
            )
        return value


def load_transformer_intel_config(config_path: str | Path) -> TransformerIntelConfig:
    """Load and validate ``configs/transformer_intel.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"transformer intel configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"transformer intel configuration must be a mapping: {path}")
    return TransformerIntelConfig.model_validate(raw)


class TransformerIntelligenceMonitor:
    """Physics-residual + ONNX transformer health, risk and headroom monitor."""

    def __init__(
        self,
        plugin_host: OnnxPluginHost,
        thermal_config: C5791Config | None = None,
        config: TransformerIntelConfig | None = None,
        *,
        project_root: Path | None = None,
    ) -> None:
        self._host = plugin_host
        self._thermal_config = thermal_config if thermal_config is not None else C5791Config()
        self._config = config if config is not None else TransformerIntelConfig()
        self._project_root = (
            project_root if project_root is not None else Path(__file__).resolve().parents[4]
        ).resolve()

        healthy = C5791Config.model_validate(
            {**self._thermal_config.model_dump(), "cooling_efficiency_factor": 1.0}
        )
        self._healthy_config = healthy

        manifest_path = Path(self._config.model_manifest_path)
        if not manifest_path.is_absolute():
            manifest_path = self._project_root / manifest_path
        manifest = plugin_host.load_plugin(manifest_path)
        if manifest.plugin_id != self._config.plugin_id:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match configured "
                f"'{self._config.plugin_id}'"
            )
        if manifest.inputs[0].feature_names not in (None, list(FEATURE_NAMES)):
            raise ValueError("transformer risk manifest feature_names do not match the schema")
        self._manifest: ModelManifest = manifest
        self._probability_output = self._resolve_probability_output(manifest)

        self._shadows: dict[str, TransformerThermalModel] = {}
        self._previous_hot_spot: dict[str, float] = {}

    # ------------------------------ properties ----------------------------- #
    @property
    def config(self) -> TransformerIntelConfig:
        return self._config

    @property
    def manifest(self) -> ModelManifest:
        return self._manifest

    @property
    def plugin_host(self) -> OnnxPluginHost:
        return self._host

    @staticmethod
    def _resolve_probability_output(manifest: ModelManifest) -> str:
        """Name of the ``[N, 2]`` float output carrying class probabilities."""
        for spec in manifest.outputs:
            if spec.dtype in ("float32", "float64") and len(spec.shape) == 2:
                return spec.name
        raise ValueError(
            f"plugin '{manifest.plugin_id}' exposes no 2-D probability output; "
            "export classifiers with options={id(clf): {'zipmap': False}}"
        )

    # ------------------------------- physics ------------------------------- #
    def _shadow_hot_spot_c(
        self, asset_id: str, reading: TransformerSensorReading, dt_s: float
    ) -> TransformerThermalModel:
        shadow = self._shadows.get(asset_id)
        if shadow is None:
            shadow = TransformerThermalModel(f"shadow:{asset_id}", self._healthy_config)
            shadow.initialize_steady_state(reading.load_factor_k, reading.ambient_temp_c)
            self._shadows[asset_id] = shadow
        else:
            shadow.step(reading.load_factor_k, reading.ambient_temp_c, dt_s)
        return shadow

    def _hotspot_at_load(self, ambient_c: float, load_factor_k: float) -> float:
        cfg = self._healthy_config
        ratio = (load_factor_k**2 * cfg.loss_ratio_r + 1.0) / (cfg.loss_ratio_r + 1.0)
        top_oil_rise = cfg.rated_top_oil_rise_c * ratio**cfg.oil_exp_n
        gradient = cfg.rated_hotspot_grad_c * load_factor_k ** (2.0 * cfg.winding_exp_m)
        return float(ambient_c + top_oil_rise + gradient)

    def safe_load_factor(self, ambient_c: float, thermal_residual_c: float) -> float:
        """Steady-state load factor keeping the hot spot at the (derated) target."""
        settings = self._config.headroom
        derate = min(settings.max_derate_c, max(0.0, thermal_residual_c))
        target = self._config.target_hotspot_c - derate
        low, high = settings.k_safe_min, settings.k_safe_max
        if self._hotspot_at_load(ambient_c, high) <= target:
            return high
        for _ in range(settings.bisection_iterations):
            midpoint = 0.5 * (low + high)
            if self._hotspot_at_load(ambient_c, midpoint) < target:
                low = midpoint
            else:
                high = midpoint
        return 0.5 * (low + high)

    def recommended_headroom_kva(
        self, reading: TransformerSensorReading, thermal_residual_c: float
    ) -> float:
        k_safe = self.safe_load_factor(reading.ambient_temp_c, thermal_residual_c)
        return max(0.0, k_safe * reading.rated_kva - reading.load_kva)

    # ------------------------------- risk ---------------------------------- #
    def _classify(
        self,
        hot_spot_c: float,
        top_oil_c: float,
        anomaly_score: float,
        thermal_residual_c: float,
    ) -> RiskLevel:
        limits = self._config.risk_thresholds
        if (
            hot_spot_c >= limits.critical_hotspot_c
            or top_oil_c >= limits.critical_top_oil_c
            or (
                hot_spot_c >= limits.critical_hotspot_score_c
                and anomaly_score >= limits.critical_score
            )
        ):
            return RiskLevel.CRITICAL
        if (
            hot_spot_c >= limits.high_hotspot_c
            or top_oil_c >= limits.high_top_oil_c
            or anomaly_score >= limits.high_score
            or thermal_residual_c >= limits.high_residual_c
        ):
            return RiskLevel.HIGH
        if (
            hot_spot_c >= limits.elevated_hotspot_c
            or anomaly_score >= limits.elevated_score
            or thermal_residual_c >= limits.elevated_residual_c
        ):
            return RiskLevel.ELEVATED
        return RiskLevel.NORMAL

    def _inspection_action(
        self, risk_level: RiskLevel, thermal_residual_c: float
    ) -> str:
        limits = self._config.risk_thresholds
        if risk_level is RiskLevel.CRITICAL:
            return (
                "Immediately reduce transformer loading via BESS discharge / load shed "
                "and inspect the cooling system"
            )
        if thermal_residual_c >= limits.elevated_residual_c:
            return "Verify radiator cooling fans & oil circulation; shed or shift load via BESS"
        if risk_level is RiskLevel.HIGH:
            return "Reduce transformer loading; dispatch BESS discharge and shift flexible load"
        if risk_level is RiskLevel.ELEVATED:
            return "Monitor closely; pre-cool via BESS discharge and verify radiator airflow"
        return "Normal thermal operation; continue routine edge monitoring"

    # -------------------------------- public ------------------------------- #
    def evaluate(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult | None = None,
    ) -> list[TransformerRiskEvent]:
        """Score every transformer reading in ``frame`` and emit risk events.

        ``state_estimate`` is accepted for pipeline parity; the transformer
        readings already carry both electrical loading and thermal channels, so
        it is not required for scoring.
        """
        del state_estimate
        dt_s = frame.dt_seconds
        dt_min = dt_s / 60.0
        events: list[TransformerRiskEvent] = []

        for asset_id in sorted(frame.transformers):
            reading = frame.transformers[asset_id]
            shadow = self._shadow_hot_spot_c(asset_id, reading, dt_s)
            thermal_residual = reading.hot_spot_temp_c - shadow.hot_spot_c
            oil_residual = reading.top_oil_temp_c - shadow.top_oil_c

            previous = self._previous_hot_spot.get(asset_id)
            rate = (
                0.0
                if previous is None
                else (reading.hot_spot_temp_c - previous) / dt_min
            )
            self._previous_hot_spot[asset_id] = reading.hot_spot_temp_c

            vector = extract_feature_vector(
                reading,
                thermal_residual_c=thermal_residual,
                oil_residual_c=oil_residual,
                rate_of_rise_c_per_min=rate,
            )
            inference = self._host.infer(self._config.plugin_id, {"features": vector})
            probabilities = np.asarray(
                inference.outputs[self._probability_output], dtype=np.float64
            )
            anomaly_score = float(np.clip(probabilities[0, 1], 0.0, 1.0))

            risk_level = self._classify(
                reading.hot_spot_temp_c,
                reading.top_oil_temp_c,
                anomaly_score,
                thermal_residual,
            )
            headroom = self.recommended_headroom_kva(reading, thermal_residual)

            events.append(
                TransformerRiskEvent(
                    timestamp_utc=frame.timestamp_utc,
                    sim_step=frame.sim_step,
                    asset_id=asset_id,
                    load_factor_k=reading.load_factor_k,
                    top_oil_c=reading.top_oil_temp_c,
                    hot_spot_c=reading.hot_spot_temp_c,
                    thermal_residual_c=thermal_residual,
                    rate_of_rise_c_per_min=rate,
                    aging_factor_faa=reading.aging_factor_faa,
                    anomaly_score=anomaly_score,
                    risk_level=risk_level,
                    recommended_headroom_kva=headroom,
                    inspection_action=self._inspection_action(risk_level, thermal_residual),
                    inference_latency_ms=float(inference.latency_ms),
                )
            )

        return events

    def evaluate_mapping(self, frame: TelemetryFrame) -> dict[str, TransformerRiskEvent]:
        """Convenience helper returning ``{asset_id: event}``."""
        return {event.asset_id: event for event in self.evaluate(frame)}
