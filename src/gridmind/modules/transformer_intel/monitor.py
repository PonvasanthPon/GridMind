"""Module 1 - Transformer Intelligence monitor.

Combines a *digital thermal shadow* (a healthy C57.91 reference model stepped
from the measured load factor and ambient temperature) with the ONNX
``transformer_risk`` plug-in and the 5-mode ``transformer_fault_mode`` plug-in
served through :class:`OnnxPluginHost`.

The monitor is deliberately scoped to **physics-informed thermal-stress
monitoring, early cooling-degradation / overload / phase-unbalance / sensor
fault diagnosis, short-horizon thermal countdown forecasting and dynamic
thermal headroom estimation** - it never claims a multi-year Remaining Useful
Life forecast.  ``%LoL`` is IEEE C57.91 Clause 5 cumulative thermal-stress
exposure during the observed simulation window.

Headroom: the steady-state IEEE C57.91 hot-spot equation is monotonic in the
load factor ``K``, so a 20-step bisection finds the largest ``K_safe`` that
keeps the hot spot at ``target_hotspot_c`` (derated while a cooling residual is
present); ``recommended_headroom_kva`` is the remaining kVA before that limit.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from gridmind.edge_runtime import ModelManifest, OnnxPluginHost
from gridmind.modules.transformer_intel.features import (
    FAULT_MODE_CLASSES,
    FAULT_MODE_FEATURE_NAMES,
    FEATURE_NAMES,
    extract_fault_mode_features_from_reading,
    extract_feature_vector,
)
from gridmind.schemas import (
    GridMindModel,
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    TransformerFaultMode,
    TransformerFleetSummary,
    TransformerRiskEvent,
    TransformerSensorReading,
)
from gridmind.simulation.thermal_model import (
    C5791Config,
    ThermalForecastResult,
    TransformerThermalModel,
)

Array = np.ndarray[Any, Any]
HealthBand = Literal["GOOD", "FAIR", "POOR", "CRITICAL"]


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
    fault_mode_plugin_id: str = "transformer_fault_mode"
    fault_mode_manifest_path: str = "data/models/transformer_fault_mode.manifest.json"
    training_seed: int = 42
    target_hotspot_c: float = 110.0
    feature_schema: list[str] = Field(default_factory=lambda: list(FEATURE_NAMES))
    fault_mode_feature_schema: list[str] = Field(
        default_factory=lambda: list(FAULT_MODE_FEATURE_NAMES)
    )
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

    @field_validator("fault_mode_feature_schema")
    @classmethod
    def _check_fault_schema(cls, value: list[str]) -> list[str]:
        if tuple(value) != FAULT_MODE_FEATURE_NAMES:
            raise ValueError(
                "fault_mode_feature_schema must list the canonical features "
                f"{list(FAULT_MODE_FEATURE_NAMES)}"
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


@dataclass(frozen=True)
class HealthIndexBreakdown:
    """Auditable decomposition of the composite 0-100 transformer health index."""

    health_index: float
    health_band: HealthBand
    thermal_penalty: float
    cooling_penalty: float
    unbalance_penalty: float
    aging_penalty: float


class TransformerIntelligenceMonitor:
    """Physics-residual + two-plugin ONNX transformer health/risk monitor."""

    def __init__(
        self,
        plugin_host: OnnxPluginHost,
        thermal_config: C5791Config | None = None,
        config: TransformerIntelConfig | None = None,
        *,
        project_root: Path | None = None,
    ) -> None:
        self._host = plugin_host
        self._thermal_config = (
            thermal_config if thermal_config is not None else C5791Config()
        )
        self._config = config if config is not None else TransformerIntelConfig()
        self._project_root = (
            project_root if project_root is not None else Path(__file__).resolve().parents[4]
        ).resolve()

        healthy = C5791Config.model_validate(
            {**self._thermal_config.model_dump(), "cooling_efficiency_factor": 1.0}
        )
        self._healthy_config = healthy

        manifest = plugin_host.load_plugin(
            self._resolve_manifest_path(self._config.model_manifest_path)
        )
        if manifest.plugin_id != self._config.plugin_id:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match configured "
                f"'{self._config.plugin_id}'"
            )
        if manifest.inputs[0].feature_names not in (None, list(FEATURE_NAMES)):
            raise ValueError("transformer risk manifest feature_names do not match the schema")
        self._manifest: ModelManifest = manifest
        self._probability_output = self._resolve_probability_output(
            manifest, expected_classes=2
        )

        fault_manifest = plugin_host.load_plugin(
            self._resolve_manifest_path(self._config.fault_mode_manifest_path)
        )
        if fault_manifest.plugin_id != self._config.fault_mode_plugin_id:
            raise ValueError(
                f"manifest plugin_id '{fault_manifest.plugin_id}' does not match "
                f"configured '{self._config.fault_mode_plugin_id}'"
            )
        if fault_manifest.inputs[0].feature_names not in (
            None,
            list(FAULT_MODE_FEATURE_NAMES),
        ):
            raise ValueError(
                "transformer fault-mode manifest feature_names do not match the schema"
            )
        self._fault_manifest: ModelManifest = fault_manifest
        self._fault_probability_output = self._resolve_probability_output(
            fault_manifest, expected_classes=len(FAULT_MODE_CLASSES)
        )

        self._shadows: dict[str, TransformerThermalModel] = {}
        self._previous_hot_spot: dict[str, float] = {}
        self._previous_top_oil: dict[str, float] = {}
        self._previous_load_factor: dict[str, float] = {}
        self._cumulative_aging_hours: dict[str, float] = {}
        self._elapsed_hours: dict[str, float] = {}
        self._latest_events: dict[str, TransformerRiskEvent] = {}
        self._latest_feeder_id: str = ""
        self._latest_timestamp: datetime | None = None
        self._latest_sim_step: int = 0

    # ------------------------------ properties ----------------------------- #
    @property
    def config(self) -> TransformerIntelConfig:
        return self._config

    @property
    def thermal_config(self) -> C5791Config:
        return self._thermal_config

    @property
    def manifest(self) -> ModelManifest:
        return self._manifest

    @property
    def fault_manifest(self) -> ModelManifest:
        return self._fault_manifest

    @property
    def plugin_host(self) -> OnnxPluginHost:
        return self._host

    def _resolve_manifest_path(self, raw: str) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else self._project_root / path

    @staticmethod
    def _resolve_probability_output(
        manifest: ModelManifest, expected_classes: int = 2
    ) -> str:
        """Name of the ``[N, expected_classes]`` float probability output."""
        for spec in manifest.outputs:
            if spec.dtype in ("float32", "float64") and len(spec.shape) == 2:
                if spec.shape[1] not in (None, expected_classes):
                    raise ValueError(
                        f"plugin '{manifest.plugin_id}' probability output has "
                        f"{spec.shape[1]} classes, expected {expected_classes}"
                    )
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
        ratio = (load_factor_k**2 * cfg.loss_ratio_r + 1.0) / (
            cfg.loss_ratio_r + 1.0
        )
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

    def _infer_cooling_efficiency(
        self, load_factor_k: float, oil_residual_c: float
    ) -> float:
        """Infer online cooling efficiency from the top-oil healthy-shadow residual."""
        cfg = self._healthy_config
        ratio = (load_factor_k**2 * cfg.loss_ratio_r + 1.0) / (
            cfg.loss_ratio_r + 1.0
        )
        nominal_rise = float(cfg.rated_top_oil_rise_c * ratio**cfg.oil_exp_n)
        if nominal_rise <= 1e-9:
            return 1.0
        eta = 1.0 / (1.0 + max(0.0, oil_residual_c) / nominal_rise)
        return float(
            np.clip(
                eta,
                self._thermal_config.forecast_cooling_efficiency_min,
                1.0,
            )
        )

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

    def health_band_for(self, health_index: float) -> HealthBand:
        cfg = self._thermal_config
        if health_index >= cfg.health_good_min:
            return "GOOD"
        if health_index >= cfg.health_fair_min:
            return "FAIR"
        if health_index >= cfg.health_poor_min:
            return "POOR"
        return "CRITICAL"

    def compute_health_index(
        self,
        *,
        hot_spot_c: float,
        thermal_residual_c: float,
        anomaly_score: float,
        phase_unbalance_pct: float,
        equivalent_aging_feqa: float,
        cumulative_lol_pct: float,
    ) -> HealthIndexBreakdown:
        """Compute the auditable 0-100 Composite Transformer Health Index."""
        cfg = self._thermal_config
        thermal_ratio = float(
            np.clip(
                (hot_spot_c - cfg.health_thermal_start_c)
                / (cfg.health_thermal_full_c - cfg.health_thermal_start_c),
                0.0,
                1.0,
            )
        )
        thermal_penalty = cfg.health_thermal_penalty_max * thermal_ratio

        positive_residual_ratio = float(
            np.clip(
                max(0.0, thermal_residual_c) / cfg.health_cooling_residual_span_c,
                0.0,
                1.0,
            )
        )
        anomaly = float(np.clip(anomaly_score, 0.0, 1.0))
        cooling_ratio = float(
            np.clip(
                cfg.health_cooling_residual_weight * positive_residual_ratio
                + cfg.health_cooling_anomaly_weight * anomaly,
                0.0,
                1.0,
            )
        )
        cooling_penalty = cfg.health_cooling_penalty_max * cooling_ratio

        unbalance_ratio = float(
            np.clip(
                (phase_unbalance_pct - cfg.health_unbalance_start_pct)
                / (cfg.health_unbalance_full_pct - cfg.health_unbalance_start_pct),
                0.0,
                1.0,
            )
        )
        unbalance_penalty = cfg.health_unbalance_penalty_max * unbalance_ratio

        feqa_log_ratio = float(
            np.clip(
                math.log1p(max(0.0, equivalent_aging_feqa))
                / math.log1p(cfg.health_aging_feqa_reference),
                0.0,
                1.0,
            )
        )
        lol_ratio = float(
            np.clip(
                max(0.0, cumulative_lol_pct) / cfg.health_aging_lol_reference_pct,
                0.0,
                1.0,
            )
        )
        aging_ratio = float(
            np.clip(
                cfg.health_aging_feqa_weight * feqa_log_ratio
                + cfg.health_aging_lol_weight * lol_ratio,
                0.0,
                1.0,
            )
        )
        aging_penalty = cfg.health_aging_penalty_max * aging_ratio

        health_index = float(
            np.clip(
                100.0
                - (
                    thermal_penalty
                    + cooling_penalty
                    + unbalance_penalty
                    + aging_penalty
                ),
                0.0,
                100.0,
            )
        )
        return HealthIndexBreakdown(
            health_index=health_index,
            health_band=self.health_band_for(health_index),
            thermal_penalty=float(thermal_penalty),
            cooling_penalty=float(cooling_penalty),
            unbalance_penalty=float(unbalance_penalty),
            aging_penalty=float(aging_penalty),
        )

    def _inspection_action(
        self,
        risk_level: RiskLevel,
        thermal_residual_c: float,
        fault_mode: TransformerFaultMode = TransformerFaultMode.NORMAL,
    ) -> str:
        limits = self._config.risk_thresholds
        if fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT:
            return (
                "Verify top-oil RTD/PT100 wiring, terminal block and gateway ADC "
                "channel; cross-check with handheld IR thermometer before load action"
            )
        if fault_mode is TransformerFaultMode.COOLING_DEGRADATION:
            return (
                "Verify ONAF cooling fan breakers/relays and radiator fins for "
                "fouling/blockage; check oil level and reduce loading via BESS/load shed"
            )
        if fault_mode is TransformerFaultMode.PHASE_UNBALANCE_STRESS:
            return (
                "Measure A/B/C and neutral currents with clamp meter; inspect "
                "single-phase lateral taps and open-phase fuses; verify neutral bushing"
            )
        if fault_mode is TransformerFaultMode.OVERLOAD_RAMP:
            return (
                "Reduce transformer loading via BESS discharge / load shed; monitor "
                "time-to-120C countdown and verify tap-changer position"
            )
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

    def _infer_fault_mode(
        self,
        probabilities: Array,
        *,
        thermal_residual_c: float,
        sensor_delta_abs_c: float,
    ) -> tuple[TransformerFaultMode, float]:
        if probabilities.ndim != 2 or probabilities.shape[0] != 1:
            raise ValueError(
                f"fault-mode probabilities must have shape (1, N), got {probabilities.shape}"
            )
        if probabilities.shape[1] != len(FAULT_MODE_CLASSES):
            raise ValueError(
                f"fault-mode probabilities have {probabilities.shape[1]} classes, "
                f"expected {len(FAULT_MODE_CLASSES)}"
            )
        row = probabilities[0]
        index = int(np.argmax(row))
        mode = FAULT_MODE_CLASSES[index]
        if mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT:
            # Guard against calling a normal operational transient a sensor fault:
            # sensor-mode evidence must be a physically inconsistent negative
            # residual or an impossible positive step jump.
            sensor_evidence = thermal_residual_c <= -3.5 or (
                sensor_delta_abs_c >= 15.0 and thermal_residual_c >= 4.0
            )
            if not sensor_evidence:
                masked = row.copy()
                masked[index] = -np.inf
                index = int(np.argmax(masked))
                mode = FAULT_MODE_CLASSES[index]
        return mode, float(row[index])

    # -------------------------------- public ------------------------------- #
    def evaluate(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult | None = None,
        *,
        untrusted_sensor_assets: Sequence[str] = (),
    ) -> list[TransformerRiskEvent]:
        """Score every transformer reading in ``frame`` and emit risk events.

        ``untrusted_sensor_assets`` is the Module 4 -> Module 1 sensor-trust
        signal: transformer assets whose substation/transformer voltage or
        current measurement is flagged as bad data are annotated and any
        HIGH/CRITICAL thermal risk is capped at ELEVATED for manual sensor
        verification instead of triggering emergency load rejection.
        """
        del state_estimate
        untrusted = {str(asset).strip().lower() for asset in untrusted_sensor_assets}
        dt_s = frame.dt_seconds
        dt_min = dt_s / 60.0
        dt_hours = dt_s / 3600.0
        normal_life_hours = self._thermal_config.normal_life_hours
        if frame.transformers:
            self._latest_feeder_id = frame.feeder_id
            self._latest_timestamp = frame.timestamp_utc
            self._latest_sim_step = frame.sim_step

        events: list[TransformerRiskEvent] = []
        for asset_id in sorted(frame.transformers):
            reading = frame.transformers[asset_id]
            shadow = self._shadow_hot_spot_c(asset_id, reading, dt_s)
            thermal_residual = reading.hot_spot_temp_c - shadow.hot_spot_c
            oil_residual = reading.top_oil_temp_c - shadow.top_oil_c

            previous_hot_spot = self._previous_hot_spot.get(asset_id)
            rate_per_min = (
                0.0
                if previous_hot_spot is None
                else (reading.hot_spot_temp_c - previous_hot_spot) / dt_min
            )
            previous_top_oil = self._previous_top_oil.get(asset_id)
            sensor_delta_abs_c = (
                0.0
                if previous_top_oil is None
                else abs(reading.top_oil_temp_c - previous_top_oil)
            )
            d_hotspot_dt_c_per_hr = rate_per_min * 60.0
            previous_load_factor = self._previous_load_factor.get(asset_id)
            load_factor_ramp_per_step = (
                0.0
                if previous_load_factor is None
                else float(
                    np.clip(
                        reading.load_factor_k - previous_load_factor, -0.20, 0.20
                    )
                )
            )
            if (
                load_factor_ramp_per_step < 0.0
                and self._thermal_config.forecast_horizon_steps > 1
            ):
                minimum_ramp = -reading.load_factor_k / float(
                    self._thermal_config.forecast_horizon_steps - 1
                )
                load_factor_ramp_per_step = max(
                    load_factor_ramp_per_step, minimum_ramp
                )

            cumulative_aging = self._cumulative_aging_hours.get(asset_id, 0.0)
            cumulative_aging += max(0.0, reading.aging_factor_faa) * dt_hours
            elapsed_hours = self._elapsed_hours.get(asset_id, 0.0) + dt_hours
            self._cumulative_aging_hours[asset_id] = cumulative_aging
            self._elapsed_hours[asset_id] = elapsed_hours
            equivalent_aging_feqa = (
                cumulative_aging / elapsed_hours if elapsed_hours > 0.0 else 0.0
            )
            cumulative_lol_pct = (
                cumulative_aging / normal_life_hours * 100.0
                if normal_life_hours > 0.0
                else 0.0
            )

            vector = extract_feature_vector(
                reading,
                thermal_residual_c=thermal_residual,
                oil_residual_c=oil_residual,
                rate_of_rise_c_per_min=rate_per_min,
            )
            inference = self._host.infer(
                self._config.plugin_id, {"features": vector}
            )
            probabilities = np.asarray(
                inference.outputs[self._probability_output], dtype=np.float64
            )
            anomaly_score = float(np.clip(probabilities[0, 1], 0.0, 1.0))

            fault_vector = extract_fault_mode_features_from_reading(
                reading,
                thermal_residual_c=thermal_residual,
                d_hotspot_dt_c_per_hr=d_hotspot_dt_c_per_hr,
                sensor_delta_abs_c=sensor_delta_abs_c,
            )
            fault_inference = self._host.infer(
                self._config.fault_mode_plugin_id, {"features": fault_vector}
            )
            fault_probabilities = np.asarray(
                fault_inference.outputs[self._fault_probability_output],
                dtype=np.float64,
            )
            fault_mode, fault_confidence = self._infer_fault_mode(
                fault_probabilities,
                thermal_residual_c=thermal_residual,
                sensor_delta_abs_c=sensor_delta_abs_c,
            )

            estimated_cooling_efficiency = self._infer_cooling_efficiency(
                reading.load_factor_k, oil_residual
            )
            forecast_eta = (
                1.0
                if fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT
                else estimated_cooling_efficiency
            )
            forecast: ThermalForecastResult = shadow.forecast_thermal_trajectory(
                top_oil_c=reading.top_oil_temp_c,
                hot_spot_c=reading.hot_spot_temp_c,
                ambient_c=reading.ambient_temp_c,
                load_factor_k=reading.load_factor_k,
                cooling_efficiency=forecast_eta,
                horizon_steps=self._thermal_config.forecast_horizon_steps,
                step_minutes=self._thermal_config.forecast_step_minutes,
                load_factor_ramp_per_step=load_factor_ramp_per_step,
            )

            health = self.compute_health_index(
                hot_spot_c=reading.hot_spot_temp_c,
                thermal_residual_c=thermal_residual,
                anomaly_score=anomaly_score,
                phase_unbalance_pct=reading.phase_unbalance_pct,
                equivalent_aging_feqa=equivalent_aging_feqa,
                cumulative_lol_pct=cumulative_lol_pct,
            )

            risk_level = self._classify(
                reading.hot_spot_temp_c,
                reading.top_oil_temp_c,
                anomaly_score,
                thermal_residual,
            )
            if fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT:
                # Broken temperature sensors must never trigger emergency load
                # shedding or a false CRITICAL load-rejection decision.
                risk_level = RiskLevel.ELEVATED
            elif (
                fault_mode is TransformerFaultMode.PHASE_UNBALANCE_STRESS
                and risk_level is RiskLevel.NORMAL
                and reading.phase_unbalance_pct
                >= self._thermal_config.phase_unbalance_severe_pct
            ):
                risk_level = RiskLevel.ELEVATED

            if fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT:
                headroom = self.recommended_headroom_kva(reading, 0.0)
            else:
                headroom = self.recommended_headroom_kva(reading, thermal_residual)
            inspection_action = self._inspection_action(
                risk_level, thermal_residual, fault_mode
            )
            rationale = (
                f"mode={fault_mode.value} (confidence {fault_confidence:.2f}); "
                f"C57.91 shadow residual {thermal_residual:+.1f} C; "
                f"health {health.health_index:.1f}/100 ({health.health_band}); "
                f"F_EQA {equivalent_aging_feqa:.3f}, cumulative LoL "
                f"{cumulative_lol_pct:.5f}%; unbalance {reading.phase_unbalance_pct:.1f}% "
                f"(I2/I1 {reading.neg_seq_ratio:.2f})"
            )
            sensor_trust_guarded = asset_id.strip().lower() in untrusted
            sensor_trust_note = ""
            if sensor_trust_guarded:
                if risk_level in (RiskLevel.HIGH, RiskLevel.CRITICAL):
                    risk_level = RiskLevel.ELEVATED
                sensor_trust_note = (
                    "M4 sensor-trust guard: substation/transformer sensor flagged "
                    "bad data; thermal decision annotated and risk capped at "
                    "ELEVATED pending sensor verification"
                )
                rationale = f"{rationale}; {sensor_trust_note}"

            event = TransformerRiskEvent(
                timestamp_utc=frame.timestamp_utc,
                sim_step=frame.sim_step,
                asset_id=asset_id,
                load_factor_k=reading.load_factor_k,
                top_oil_c=reading.top_oil_temp_c,
                hot_spot_c=reading.hot_spot_temp_c,
                thermal_residual_c=thermal_residual,
                rate_of_rise_c_per_min=rate_per_min,
                aging_factor_faa=reading.aging_factor_faa,
                anomaly_score=anomaly_score,
                risk_level=risk_level,
                recommended_headroom_kva=headroom,
                inspection_action=inspection_action,
                inference_latency_ms=float(
                    inference.latency_ms + fault_inference.latency_ms
                ),
                fault_mode=fault_mode,
                health_index=health.health_index,
                health_band=health.health_band,
                equivalent_aging_feqa=float(equivalent_aging_feqa),
                cumulative_lol_pct=float(cumulative_lol_pct),
                phase_unbalance_pct=float(reading.phase_unbalance_pct),
                predicted_hotspot_60m_c=forecast.predicted_hotspot_60m_c,
                predicted_hotspot_120m_c=forecast.predicted_hotspot_120m_c,
                estimated_minutes_to_120c=forecast.estimated_minutes_to_120c,
                estimated_minutes_to_140c=forecast.estimated_minutes_to_140c,
                diagnostic_rationale=rationale,
                sensor_trust_guarded=sensor_trust_guarded,
                sensor_trust_note=sensor_trust_note,
            )
            events.append(event)
            self._latest_events[asset_id] = event
            self._previous_hot_spot[asset_id] = reading.hot_spot_temp_c
            self._previous_top_oil[asset_id] = reading.top_oil_temp_c
            self._previous_load_factor[asset_id] = reading.load_factor_k

        return events

    def evaluate_mapping(
        self,
        frame: TelemetryFrame,
        *,
        untrusted_sensor_assets: Sequence[str] = (),
    ) -> dict[str, TransformerRiskEvent]:
        """Convenience helper returning ``{asset_id: event}``."""
        return {
            event.asset_id: event
            for event in self.evaluate(
                frame, untrusted_sensor_assets=untrusted_sensor_assets
            )
        }

    def get_fleet_summary(self) -> TransformerFleetSummary:
        """Rank all monitored transformers by ascending health index (worst first)."""
        assets = tuple(
            sorted(
                self._latest_events.values(),
                key=lambda event: (event.health_index, event.asset_id),
            )
        )
        if not assets:
            return TransformerFleetSummary(
                feeder_id=self._latest_feeder_id,
                timestamp_utc=self._latest_timestamp,
                sim_step=self._latest_sim_step,
                total_assets=0,
                fleet_min_health_index=100.0,
                fleet_mean_health_index=100.0,
                assets_at_risk_count=0,
                assets=(),
            )
        minimum = min(event.health_index for event in assets)
        mean = sum(event.health_index for event in assets) / len(assets)
        at_risk = sum(
            1
            for event in assets
            if event.health_index < self._thermal_config.health_good_min
        )
        return TransformerFleetSummary(
            feeder_id=self._latest_feeder_id,
            timestamp_utc=self._latest_timestamp,
            sim_step=self._latest_sim_step,
            total_assets=len(assets),
            fleet_min_health_index=float(minimum),
            fleet_mean_health_index=float(mean),
            assets_at_risk_count=at_risk,
            assets=assets,
        )


class TransformerIntelCoordinator(TransformerIntelligenceMonitor):
    """Coordinator facade used by the unified edge pipeline (module naming)."""
