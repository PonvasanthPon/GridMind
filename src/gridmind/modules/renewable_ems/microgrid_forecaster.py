"""Module 3 - 6th ONNX edge plugin: solar + wind + load horizon forecaster.

The plugin has a strict tensor contract:

* input ``features`` ``float32 [N, 16]``:
  ``sin_hour, cos_hour, sin_doy, cos_doy, pv_kw_t, pv_kw_t_minus_1,
  pv_kw_t_minus_4, wind_speed_ms_t, wind_speed_ms_t_minus_1, wind_kw_t,
  load_kw_t, load_kw_t_minus_1, load_kw_t_minus_4, cloud_cover_proxy,
  ambient_temp_c, is_weekend``;
* output ``variable`` ``float32 [N, 48]``: next 16 steps (4 h at 15 min)
  flattened as ``[pv_1..pv_16, wind_1..wind_16, load_1..load_16]``.

Training data comes from deterministic physics-grounded multi-week profiles
(sunny / partly cloudy / overcast / calm / windy / ramp-shock days) with a
strict chronological train/test split and fixed seed ``20260401``.
"""

from __future__ import annotations

import argparse
import math
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from gridmind.edge_runtime import ModelManifest, OnnxPluginHost, export_sklearn_to_onnx_plugin
from gridmind.modules.renewable_ems.config import RenewableEmsConfig
from gridmind.modules.renewable_ems.microgrid_physics import (
    WIND_RATED_KW,
    generate_wind_speed_profile,
    wind_turbine_power_curve_kw,
)
from gridmind.schemas import SourceModule, TelemetryFrame

Array = np.ndarray[Any, Any]

MICROGRID_FORECAST_PLUGIN_ID = "microgrid_renewable_forecast"
MICROGRID_TRAINING_SEED = 20260401
MICROGRID_FORECAST_FEATURES: tuple[str, ...] = (
    "sin_hour",
    "cos_hour",
    "sin_doy",
    "cos_doy",
    "pv_kw_t",
    "pv_kw_t_minus_1",
    "pv_kw_t_minus_4",
    "wind_speed_ms_t",
    "wind_speed_ms_t_minus_1",
    "wind_kw_t",
    "load_kw_t",
    "load_kw_t_minus_1",
    "load_kw_t_minus_4",
    "cloud_cover_proxy",
    "ambient_temp_c",
    "is_weekend",
)
MICROGRID_INPUT_FEATURES = 16
MICROGRID_HORIZON_STEPS = 16
MICROGRID_OUTPUT_TARGETS = 3 * MICROGRID_HORIZON_STEPS
PV_TRAINING_NAMEPLATE_KW = 1000.0
WIND_TRAINING_RATED_KW = WIND_RATED_KW
LOAD_TRAINING_BASE_KW = 2600.0
TARGET_SCALE_VECTOR: tuple[float, ...] = (
    (PV_TRAINING_NAMEPLATE_KW,) * MICROGRID_HORIZON_STEPS
    + (WIND_TRAINING_RATED_KW,) * MICROGRID_HORIZON_STEPS
    + (LOAD_TRAINING_BASE_KW,) * MICROGRID_HORIZON_STEPS
)
SUNRISE_HOUR = 6.0
SUNSET_HOUR = 18.5
RIDGE_ALPHA = 2.0


def _clear_sky_array(step_of_day: Array, steps_per_day: int) -> Array:
    hour = (step_of_day % steps_per_day) * (24.0 / steps_per_day)
    phase = (hour - SUNRISE_HOUR) / (SUNSET_HOUR - SUNRISE_HOUR)
    inside = (hour >= SUNRISE_HOUR) & (hour <= SUNSET_HOUR)
    return np.where(inside, np.maximum(0.0, np.sin(np.pi * phase)), 0.0)


def _clear_sky_at(step_of_day: int, steps_per_day: int) -> float:
    return float(_clear_sky_array(np.asarray([step_of_day]), steps_per_day)[0])


@dataclass(frozen=True)
class MicrogridProfiles:
    """Deterministic physical-unit training profiles for solar + wind + load."""

    steps_per_day: int
    pv_kw: Array
    wind_speed_ms: Array
    wind_kw: Array
    load_kw: Array
    cloud_cover_proxy: Array
    ambient_c: Array
    is_weekend: Array


@dataclass(frozen=True)
class MicrogridForecastDataset:
    features: Array
    targets: Array
    pv_targets: Array
    wind_targets: Array
    load_targets: Array


def generate_microgrid_training_profiles(
    seed: int = MICROGRID_TRAINING_SEED,
    days: int = 60,
    *,
    step_minutes: float = 15.0,
) -> MicrogridProfiles:
    """Generate deterministic multi-week PV, wind, load and weather profiles.

    Days are assigned deterministic sunny / partly-cloudy / overcast /
    calm-wind / windy / ramp-shock regimes (with a fixed seed), ensuring broad
    forecast generalisation coverage across all three channels.
    """
    if days < 2:
        raise ValueError("days must be >= 2")
    if step_minutes <= 0.0:
        raise ValueError("step_minutes must be positive")
    steps_per_day = round(24.0 * 60.0 / step_minutes)
    n = days * steps_per_day
    rng = np.random.Generator(np.random.PCG64(seed))
    t = np.arange(n, dtype=np.float64)
    hour = (t % steps_per_day) * (24.0 / steps_per_day)
    day_index = (t // steps_per_day).astype(np.int64)
    # Spread profile days across a full seasonal cycle so calendar features
    # (sin_doy/cos_doy) generalise to any day of year without extrapolation.
    days_per_year = 365.0 / float(days)
    doy = ((day_index.astype(np.float64) + 0.5) * days_per_year) % 365.0

    # Ambient temperature: seasonal + diurnal + short persistence noise.
    ambient = (
        24.0
        + 6.0 * np.sin(2.0 * np.pi * (hour - 9.0) / 24.0)
        + 5.0 * np.sin(2.0 * np.pi * doy / 365.0 - 0.8)
        + rng.normal(0.0, 0.35, n)
    )

    # Day-level solar regimes: sunny (0), partly cloudy (1), overcast (2).
    day_regime = rng.integers(0, 3, size=days)
    ramp_day = rng.random(days) < 0.10
    base_cloud = np.array([0.08, 0.38, 0.78])[day_regime]
    cloud = np.zeros(n, dtype=np.float64)
    rho_c = 0.96
    sigma_c = 0.025
    innov_scale = sigma_c * math.sqrt(1.0 - rho_c * rho_c)
    cloud_noise = rng.normal(0.0, 1.0, n)
    for index in range(n):
        day = int(day_index[index])
        if index == 0 or day_index[index] != day_index[index - 1]:
            cloud[index] = float(base_cloud[day])
        else:
            cloud[index] = float(
                min(1.0, max(0.0, rho_c * cloud[index - 1] + innov_scale * cloud_noise[index]))
            )
    # Deterministic ramp-shock days: a sharp 3-hour overcast ramp mid-day.
    for day in range(days):
        if not bool(ramp_day[day]):
            continue
        start = day * steps_per_day + 40
        end = min((day + 1) * steps_per_day, start + 12)
        cloud[start:end] = np.maximum(cloud[start:end], 0.88)
    cloud_cover_proxy = np.clip(cloud, 0.0, 1.0)
    attenuation = 1.0 - 0.68 * cloud_cover_proxy
    temp_derate = np.clip(1.0 - 0.0035 * (ambient - 25.0), 0.88, 1.04)
    envelope = _clear_sky_array(t % steps_per_day, steps_per_day)
    pv_kw = np.clip(
        envelope * attenuation * temp_derate * PV_TRAINING_NAMEPLATE_KW,
        0.0,
        PV_TRAINING_NAMEPLATE_KW,
    )
    pv_kw[envelope <= 1e-9] = 0.0

    # Wind: deterministic diurnal/synoptic process with calm and windy days.
    wind_speed_overall = generate_wind_speed_profile(
        n,
        seed=seed + 17,
        step_minutes=step_minutes,
        start_hour=0.0,
        base_speed_ms=7.2,
        diurnal_amplitude_ms=2.0,
        synoptic_amplitude_ms=1.5,
        noise_std_ms=0.20,
    )
    # Smooth day-to-day calm/windy weather modulation (no midnight jumps).
    day_wind_scale = rng.uniform(0.82, 1.20, size=days)
    calm_days = rng.random(days) < 0.15
    windy_days = rng.random(days) < 0.15
    day_wind_scale = np.where(calm_days, 0.62, day_wind_scale)
    day_wind_scale = np.where(windy_days, 1.28, day_wind_scale)
    day_positions = np.arange(days, dtype=np.float64)
    sample_day = np.arange(n, dtype=np.float64) / float(steps_per_day)
    smooth_scale = np.interp(sample_day, day_positions, day_wind_scale)
    wind_speed_ms = np.maximum(0.0, wind_speed_overall * smooth_scale)
    wind_kw = wind_turbine_power_curve_kw(
        wind_speed_ms, rated_kw=WIND_TRAINING_RATED_KW
    )

    # Load: diurnal sine/cos, weekend factor, HVAC sensitivity + AR noise.
    day_level = rng.uniform(0.86, 1.14, size=days)
    weekend = (day_index % 7 >= 5).astype(np.float64)
    weekend_factor = np.where(weekend > 0.0, 0.90, 1.0)
    diurnal = 1.0 + 0.16 * np.cos(2.0 * np.pi * (hour - 15.0) / 24.0)
    hvac = 1.0 + 0.010 * (ambient - 22.0)
    rho_l, sigma_l = 0.88, 0.010
    noise = np.zeros(n, dtype=np.float64)
    draws = rng.normal(0.0, 1.0, n)
    innov_l = sigma_l * math.sqrt(1.0 - rho_l * rho_l)
    for index in range(1, n):
        noise[index] = rho_l * noise[index - 1] + innov_l * draws[index]
    load_kw = np.maximum(
        200.0,
        LOAD_TRAINING_BASE_KW
        * day_level[day_index]
        * weekend_factor
        * diurnal
        * hvac
        * (1.0 + noise),
    )

    return MicrogridProfiles(
        steps_per_day=steps_per_day,
        pv_kw=pv_kw.astype(np.float64),
        wind_speed_ms=wind_speed_ms.astype(np.float64),
        wind_kw=wind_kw.astype(np.float64),
        load_kw=load_kw.astype(np.float64),
        cloud_cover_proxy=cloud_cover_proxy.astype(np.float64),
        ambient_c=ambient.astype(np.float64),
        is_weekend=weekend.astype(np.float64),
    )


def build_microgrid_forecast_dataset(
    profiles: MicrogridProfiles,
    *,
    horizon_steps: int = MICROGRID_HORIZON_STEPS,
    max_lag: int = 4,
) -> MicrogridForecastDataset:
    """Assemble chronological ``(N, 16) -> (N, 48)`` forecasting samples."""
    n = profiles.pv_kw.size
    steps_per_day = profiles.steps_per_day
    index = np.arange(max_lag, n - horizon_steps)
    if index.size == 0:
        raise ValueError("profiles too short for the requested horizon and lags")
    hour = ((index % steps_per_day) * (24.0 / steps_per_day)).astype(np.float64)
    doy = (index * (24.0 / steps_per_day) % 365.0).astype(np.float64)
    features = np.column_stack(
        [
            np.sin(2.0 * np.pi * hour / 24.0),
            np.cos(2.0 * np.pi * hour / 24.0),
            np.sin(2.0 * np.pi * doy / 365.0),
            np.cos(2.0 * np.pi * doy / 365.0),
            profiles.pv_kw[index],
            profiles.pv_kw[index - 1],
            profiles.pv_kw[index - 4],
            profiles.wind_speed_ms[index],
            profiles.wind_speed_ms[index - 1],
            profiles.wind_kw[index],
            profiles.load_kw[index],
            profiles.load_kw[index - 1],
            profiles.load_kw[index - 4],
            profiles.cloud_cover_proxy[index],
            profiles.ambient_c[index],
            profiles.is_weekend[index],
        ]
    ).astype(np.float32)
    pv_targets = np.stack(
        [profiles.pv_kw[index + k] for k in range(1, horizon_steps + 1)], axis=1
    ).astype(np.float32)
    wind_targets = np.stack(
        [profiles.wind_kw[index + k] for k in range(1, horizon_steps + 1)], axis=1
    ).astype(np.float32)
    load_targets = np.stack(
        [profiles.load_kw[index + k] for k in range(1, horizon_steps + 1)], axis=1
    ).astype(np.float32)
    targets = np.hstack([pv_targets, wind_targets, load_targets]).astype(np.float32)
    return MicrogridForecastDataset(
        features=features,
        targets=targets,
        pv_targets=pv_targets,
        wind_targets=wind_targets,
        load_targets=load_targets,
    )


class MicrogridForecasterTrainingMetrics(BaseModel):
    """Held-out quality, parity and latency metrics of the 6th ONNX plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pv_r2: float
    wind_r2: float
    load_r2: float
    pv_nrmse: float
    wind_nrmse: float
    load_nrmse: float
    onnx_max_abs_diff: float
    p50_latency_ms: float
    p95_latency_ms: float
    n_train: int
    n_test: int
    manifest_path: Path


def build_microgrid_forecast_pipeline(seed: int) -> Pipeline:
    """Deterministic compact multi-output physics forecaster pipeline."""
    del seed
    return Pipeline(
        [
            ("scaler", StandardScaler()),
            ("ridge", Ridge(alpha=RIDGE_ALPHA)),
        ]
    )


def _r2_score(truth: Array, prediction: Array) -> float:
    truth_f = truth.astype(np.float64)
    pred_f = prediction.astype(np.float64)
    residual = float(np.sum((truth_f - pred_f) ** 2))
    total = float(np.sum((truth_f - np.mean(truth_f)) ** 2))
    if total <= 1e-12:
        return 1.0 if residual <= 1e-12 else 0.0
    return 1.0 - residual / total


def _nrmse(truth: Array, prediction: Array, rated: float) -> float:
    rmse = float(np.sqrt(np.mean((truth.astype(np.float64) - prediction.astype(np.float64)) ** 2)))
    return rmse / max(rated, 1e-9)


def train_and_export_microgrid_forecaster(
    output_dir: Path,
    *,
    seed: int = MICROGRID_TRAINING_SEED,
    days: int = 60,
    test_fraction: float = 0.20,
    horizon_steps: int = MICROGRID_HORIZON_STEPS,
    step_minutes: float = 15.0,
) -> MicrogridForecasterTrainingMetrics:
    """Train on a chronological split, export ONNX, verify parity and latency."""
    profiles = generate_microgrid_training_profiles(
        seed, days, step_minutes=step_minutes
    )
    dataset = build_microgrid_forecast_dataset(
        profiles, horizon_steps=horizon_steps
    )
    n = dataset.features.shape[0]
    split = round(n * (1.0 - test_fraction))
    x_train, x_test = dataset.features[:split], dataset.features[split:]
    y_train, y_test = dataset.targets[:split], dataset.targets[split:]

    scale = np.asarray(
        TARGET_SCALE_VECTOR[: 3 * horizon_steps], dtype=np.float64
    )
    y_train_norm = y_train.astype(np.float64) / scale
    pipeline = build_microgrid_forecast_pipeline(seed)
    pipeline.fit(x_train, y_train_norm)
    predictions_norm = np.asarray(pipeline.predict(x_test), dtype=np.float64)
    predictions = predictions_norm * scale
    truth = y_test.astype(np.float64)
    h = horizon_steps
    pv_pred, pv_truth = predictions[:, :h], truth[:, :h]
    wind_pred, wind_truth = predictions[:, h : 2 * h], truth[:, h : 2 * h]
    load_pred, load_truth = predictions[:, 2 * h : 3 * h], truth[:, 2 * h : 3 * h]
    pv_r2 = _r2_score(pv_truth, pv_pred)
    wind_r2 = _r2_score(wind_truth, wind_pred)
    load_r2 = _r2_score(load_truth, load_pred)
    pv_nrmse = _nrmse(pv_truth, pv_pred, PV_TRAINING_NAMEPLATE_KW)
    wind_nrmse = _nrmse(wind_truth, wind_pred, WIND_TRAINING_RATED_KW)
    load_nrmse = _nrmse(load_truth, load_pred, LOAD_TRAINING_BASE_KW)

    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id=MICROGRID_FORECAST_PLUGIN_ID,
        version="1.0.0",
        module_owner=SourceModule.RENEWABLE_EMS,
        description=(
            "4-hour solar PV + wind + feeder load horizon forecaster "
            "(standardized multi-output ridge regression, 16 features -> 48 targets)"
        ),
        n_features=MICROGRID_INPUT_FEATURES,
        feature_names=list(MICROGRID_FORECAST_FEATURES),
        output_dir=output_dir,
        metadata={
            "training_seed": seed,
            "training_days": days,
            "step_minutes": step_minutes,
            "horizon_steps": horizon_steps,
            "pv_r2": pv_r2,
            "wind_r2": wind_r2,
            "load_r2": load_r2,
            "pv_nrmse": pv_nrmse,
            "wind_nrmse": wind_nrmse,
            "load_nrmse": load_nrmse,
            "pv_output_scale_kw": PV_TRAINING_NAMEPLATE_KW,
            "wind_output_scale_kw": WIND_TRAINING_RATED_KW,
            "load_output_scale_kw": LOAD_TRAINING_BASE_KW,
            "n_train": int(split),
            "n_test": int(n - split),
            "model": f"StandardScaler+Ridge(alpha={RIDGE_ALPHA})",
        },
    )

    host = OnnxPluginHost(require_checksum=True)
    loaded = host.load_plugin(manifest_path)
    probe = x_test[: min(256, x_test.shape[0])]
    onnx_out = np.asarray(
        host.infer(MICROGRID_FORECAST_PLUGIN_ID, {"features": probe}).outputs["variable"],
        dtype=np.float64,
    ).reshape(-1, 3 * horizon_steps)
    sklearn_out = np.asarray(pipeline.predict(probe), dtype=np.float64)
    max_diff = float(
        np.max(np.abs(onnx_out.astype(np.float64) - sklearn_out.astype(np.float64)))
    )
    latency_samples: list[float] = []
    single = probe[:1]
    for _ in range(100):
        started = time.perf_counter()
        host.infer(MICROGRID_FORECAST_PLUGIN_ID, {"features": single})
        latency_samples.append((time.perf_counter() - started) * 1000.0)
    latency_samples.sort()
    p50 = float(np.percentile(latency_samples, 50))
    p95 = float(np.percentile(latency_samples, 95))
    if loaded.plugin_id != MICROGRID_FORECAST_PLUGIN_ID:
        raise RuntimeError("exported microgrid forecast plugin id mismatch")

    return MicrogridForecasterTrainingMetrics(
        pv_r2=pv_r2,
        wind_r2=wind_r2,
        load_r2=load_r2,
        pv_nrmse=pv_nrmse,
        wind_nrmse=wind_nrmse,
        load_nrmse=load_nrmse,
        onnx_max_abs_diff=max_diff,
        p50_latency_ms=p50,
        p95_latency_ms=p95,
        n_train=int(split),
        n_test=int(n - split),
        manifest_path=manifest_path,
    )


# --------------------------------------------------------------------------- #
# Production edge forecaster
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class MicrogridHorizonForecast:
    """One 16-step PV + wind + load forecast in physical kW."""

    predicted_pv_kw: tuple[float, ...]
    predicted_wind_kw: tuple[float, ...]
    predicted_load_kw: tuple[float, ...]
    inference_latency_ms: float
    cloud_cover_proxy: float


class MicrogridRenewableForecaster:
    """ONNX-backed solar + wind + load rolling-horizon forecaster."""

    def __init__(
        self,
        config: RenewableEmsConfig,
        plugin_host: OnnxPluginHost,
        *,
        pv_nameplate_kw: float,
        base_load_kw: float,
        project_root: Path | None = None,
    ) -> None:
        if pv_nameplate_kw <= 0.0:
            raise ValueError("pv_nameplate_kw must be positive")
        if base_load_kw <= 0.0:
            raise ValueError("base_load_kw must be positive")
        self._config = config
        self._host = plugin_host
        self._pv_nameplate_kw = float(pv_nameplate_kw)
        self._base_load_kw = float(base_load_kw)
        self._wind_rated_kw = float(config.wind.rated_kw)
        root = (
            project_root
            if project_root is not None
            else Path(__file__).resolve().parents[4]
        )
        manifest_path = Path(config.microgrid_forecaster.manifest_path)
        if not manifest_path.is_absolute():
            manifest_path = root.resolve() / manifest_path
        existing = next(
            (
                item
                for item in plugin_host.list_plugins()
                if item.plugin_id == config.microgrid_forecaster.plugin_name
            ),
            None,
        )
        manifest = (
            existing if existing is not None else plugin_host.load_plugin(manifest_path)
        )
        if manifest.plugin_id != config.microgrid_forecaster.plugin_name:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match "
                f"'{config.microgrid_forecaster.plugin_name}'"
            )
        if manifest.inputs[0].feature_names not in (
            None,
            list(MICROGRID_FORECAST_FEATURES),
        ):
            raise ValueError("microgrid forecast manifest feature names mismatch")
        self._manifest: ModelManifest = manifest
        training_pv_scale = float(
            manifest.metadata.get("pv_output_scale_kw", PV_TRAINING_NAMEPLATE_KW)
        )
        training_wind_scale = float(
            manifest.metadata.get("wind_output_scale_kw", WIND_TRAINING_RATED_KW)
        )
        training_load_scale = float(
            manifest.metadata.get("load_output_scale_kw", LOAD_TRAINING_BASE_KW)
        )
        # Model features are normalised to training plant ratings then mapped
        # back to this production microgrid's nameplate ratings.
        self._pv_input_scale = training_pv_scale / self._pv_nameplate_kw
        self._wind_input_scale = training_wind_scale / self._wind_rated_kw
        self._load_input_scale = training_load_scale / self._base_load_kw
        self._pv_output_scale = self._pv_nameplate_kw
        self._wind_output_scale = self._wind_rated_kw
        self._load_output_scale = self._base_load_kw
        self._output_name = self._resolve_output_name(manifest)
        self._pv_history: deque[float] = deque(maxlen=5)
        self._wind_speed_history: deque[float] = deque(maxlen=5)
        self._wind_kw_history: deque[float] = deque(maxlen=5)
        self._load_history: deque[float] = deque(maxlen=5)
        self._last_timestamp: datetime | None = None
        self._last_ambient_c: float = 25.0
        self._last_cloud_proxy: float = 0.30
        self._last_step_seconds: float = config.step_minutes * 60.0
        self._steps_per_day = round(24.0 * 60.0 / config.step_minutes)

    def _resolve_output_name(self, manifest: ModelManifest) -> str:
        expected_targets = 3 * self._config.horizon_steps
        for spec in manifest.outputs:
            if spec.dtype in ("float32", "float64") and spec.shape[-1] == expected_targets:
                return spec.name
        raise ValueError(
            f"forecaster plug-in '{manifest.plugin_id}' has no float output with "
            f"{expected_targets} targets"
        )

    @property
    def config(self) -> RenewableEmsConfig:
        return self._config

    @property
    def manifest(self) -> ModelManifest:
        return self._manifest

    @property
    def pv_nameplate_kw(self) -> float:
        return self._pv_nameplate_kw

    @property
    def wind_rated_kw(self) -> float:
        return self._wind_rated_kw

    @property
    def base_load_kw(self) -> float:
        return self._base_load_kw

    def reset(self) -> None:
        self._pv_history.clear()
        self._wind_speed_history.clear()
        self._wind_kw_history.clear()
        self._load_history.clear()
        self._last_timestamp = None
        self._last_cloud_proxy = 0.30

    def _step_of_day(self, timestamp: datetime) -> int:
        seconds = timestamp.hour * 3600 + timestamp.minute * 60 + timestamp.second
        return round(seconds / (self._config.step_minutes * 60.0)) % self._steps_per_day

    @staticmethod
    def _lag(history: deque[float], lag: int) -> float:
        if not history:
            return 0.0
        index = max(0, len(history) - 1 - lag)
        return float(history[index])

    def observe(self, frame: TelemetryFrame) -> None:
        """Update rolling history from one telemetry frame."""
        pv_kw = float(sum(frame.pv_outputs_kw.values()))
        wind_kw = float(sum(frame.wind_outputs_kw.values()))
        bess_kw = float(sum(frame.bess_power_kw.values()))
        gross_load_kw = max(
            0.0,
            frame.substation_p_kw
            + pv_kw
            + wind_kw
            + bess_kw
            - frame.technical_losses_kw,
        )
        step_of_day = self._step_of_day(frame.timestamp_utc)
        clear_sky_kw = (
            _clear_sky_at(step_of_day, self._steps_per_day) * self._pv_nameplate_kw
        )
        if clear_sky_kw > 1e-6:
            self._last_cloud_proxy = float(
                min(1.0, max(0.0, 1.0 - pv_kw / clear_sky_kw))
            )
        else:
            self._last_cloud_proxy = 0.30
        self._pv_history.append(pv_kw)
        self._wind_speed_history.append(float(frame.wind_speed_ms))
        self._wind_kw_history.append(wind_kw)
        self._load_history.append(gross_load_kw)
        self._last_timestamp = frame.timestamp_utc
        self._last_ambient_c = float(frame.ambient_temp_c)
        self._last_step_seconds = float(frame.dt_seconds)

    def _feature_vector(self) -> Array:
        if self._last_timestamp is None or not self._pv_history:
            raise RuntimeError("observe() or forecast(frame) must be called before forecasting")
        hour = (
            self._last_timestamp.hour
            + self._last_timestamp.minute / 60.0
            + self._last_timestamp.second / 3600.0
        )
        doy = float(self._last_timestamp.timetuple().tm_yday)
        weekend = 1.0 if self._last_timestamp.weekday() >= 5 else 0.0
        values: list[float] = [
            math.sin(2.0 * math.pi * hour / 24.0),
            math.cos(2.0 * math.pi * hour / 24.0),
            math.sin(2.0 * math.pi * doy / 365.0),
            math.cos(2.0 * math.pi * doy / 365.0),
            self._lag(self._pv_history, 0) * self._pv_input_scale,
            self._lag(self._pv_history, 1) * self._pv_input_scale,
            self._lag(self._pv_history, 4) * self._pv_input_scale,
            self._lag(self._wind_speed_history, 0),
            self._lag(self._wind_speed_history, 1),
            self._lag(self._wind_kw_history, 0) * self._wind_input_scale,
            self._lag(self._load_history, 0) * self._load_input_scale,
            self._lag(self._load_history, 1) * self._load_input_scale,
            self._lag(self._load_history, 4) * self._load_input_scale,
            self._last_cloud_proxy,
            self._last_ambient_c,
            weekend,
        ]
        return np.asarray([values], dtype=np.float32)

    def forecast(self, frame: TelemetryFrame | None = None) -> MicrogridHorizonForecast:
        """Forecast next 16 steps of PV, wind and load through the ONNX plugin."""
        if frame is not None:
            self.observe(frame)
        features = self._feature_vector()
        inference = self._host.infer(
            self._config.microgrid_forecaster.plugin_name, {"features": features}
        )
        raw = np.asarray(
            inference.outputs[self._output_name], dtype=np.float64
        ).reshape(-1)
        horizon = self._config.horizon_steps
        if raw.size != 3 * horizon:
            raise ValueError(
                f"unexpected microgrid forecaster output size {raw.size}, "
                f"expected {3 * horizon}"
            )
        pv_kw = np.maximum(raw[:horizon] * self._pv_output_scale, 0.0)
        wind_kw = np.maximum(
            raw[horizon : 2 * horizon] * self._wind_output_scale, 0.0
        )
        load_kw = np.maximum(
            raw[2 * horizon : 3 * horizon] * self._load_output_scale, 0.0
        )
        # Night-time PV must be exactly zero regardless of regression noise.
        night_mask = np.zeros(horizon, dtype=bool)
        if self._last_timestamp is not None:
            for offset in range(horizon):
                future_ts = self._last_timestamp + timedelta(
                    seconds=(offset + 1) * self._last_step_seconds
                )
                clear_sky = _clear_sky_at(self._step_of_day(future_ts), self._steps_per_day)
                if clear_sky <= 1e-9:
                    night_mask[offset] = True
        pv_kw = np.where(night_mask, 0.0, pv_kw)
        return MicrogridHorizonForecast(
            predicted_pv_kw=tuple(float(value) for value in pv_kw),
            predicted_wind_kw=tuple(float(value) for value in wind_kw),
            predicted_load_kw=tuple(float(value) for value in load_kw),
            inference_latency_ms=float(inference.latency_ms),
            cloud_cover_proxy=float(self._last_cloud_proxy),
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Train and export GRIDMIND's microgrid solar+wind+load ONNX plugin"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/models"))
    parser.add_argument("--seed", type=int, default=MICROGRID_TRAINING_SEED)
    parser.add_argument("--days", type=int, default=60)
    args = parser.parse_args(argv)
    metrics = train_and_export_microgrid_forecaster(
        args.output_dir, seed=args.seed, days=args.days
    )
    size_kb = (
        args.output_dir / f"{MICROGRID_FORECAST_PLUGIN_ID}.onnx"
    ).stat().st_size / 1024.0
    print(f"manifest: {metrics.manifest_path} ({size_kb:.1f} KiB onnx)")
    print(
        f"holdout: pv_r2={metrics.pv_r2:.4f} wind_r2={metrics.wind_r2:.4f} "
        f"load_r2={metrics.load_r2:.4f} pv_nrmse={metrics.pv_nrmse:.4f} "
        f"wind_nrmse={metrics.wind_nrmse:.4f} load_nrmse={metrics.load_nrmse:.4f} "
        f"onnx_diff={metrics.onnx_max_abs_diff:.2e} "
        f"p50={metrics.p50_latency_ms:.4f} p95={metrics.p95_latency_ms:.4f} "
        f"n_train={metrics.n_train} n_test={metrics.n_test}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
