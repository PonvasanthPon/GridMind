"""Module 3A - ONNX 4-hour PV generation & feeder load forecaster.

A compact ``PolynomialFeatures(degree=2) -> StandardScaler -> Ridge(alpha=10)``
multi-output regressor is trained on 90 days of deterministic, physics-grounded
synthetic solar/load profiles (clear-sky PV envelope with AR(1) cloud
attenuation and temperature derating; cosine-diurnal demand days with random
level, amplitude and peak hour, weekday/weekend, HVAC sensitivity, AR(1) noise
and occasional raised-cosine overload plateau events) and exported to ONNX
through :func:`~gridmind.edge_runtime.onnx_plugin_host.export_sklearn_to_onnx_plugin`.

The exported plug-in maps a 12-dimensional ``float32`` feature vector to a
32-dimensional ``float32`` target vector: ``[0:16]`` normalized PV output and
``[16:32]`` normalized feeder load for the next 16 steps (4 hours at 15 min).

:class:`PvLoadForecaster` serves the plug-in exclusively through
:class:`~gridmind.edge_runtime.onnx_plugin_host.OnnxPluginHost` (SHA-256 verified)
and converts normalized predictions back to physical kW.
"""

import argparse
import math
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
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

from gridmind.edge_runtime import ModelManifest, OnnxPluginHost, export_sklearn_to_onnx_plugin
from gridmind.modules.renewable_ems.config import RenewableEmsConfig
from gridmind.schemas import SourceModule, TelemetryFrame

Array = np.ndarray[Any, Any]

CANONICAL_LAGS: tuple[int, ...] = (0, 1, 2, 4)
SUNRISE_HOUR = 6.0
SUNSET_HOUR = 18.5
PV_NOISE_FREE_NIGHT = 1e-9
PLATEAU_EVENT_FRACTION = 0.15
COSINE_DAY_FRACTION = 1.0
RIDGE_ALPHA = 10.0


def _bell(x: Array, center: float, width: float) -> Array:
    return np.exp(-(((x - center) / width) ** 2))


def feature_names_for_lags(lags: Sequence[int] = CANONICAL_LAGS) -> tuple[str, ...]:
    """Canonical ordered feature names for the given history lags."""
    names = ["sin_tod", "cos_tod"]
    names.extend(f"pv_lag_{lag}" for lag in lags)
    names.extend(f"load_lag_{lag}" for lag in lags)
    names.extend(["ambient_temp_norm", "clear_sky_proxy"])
    return tuple(names)


FEATURE_NAMES: tuple[str, ...] = feature_names_for_lags()
TARGET_SPLIT_INDEX = 16  # first 16 targets = PV, next 16 = load

# --------------------------------------------------------------------------- #
# Physics-grounded synthetic profiles
# --------------------------------------------------------------------------- #


def clear_sky_array(step_of_day: Array, steps_per_day: int) -> Array:
    """Deterministic clear-sky PV envelope in [0, 1] between sunrise and sunset."""
    hour = (step_of_day % steps_per_day) * (24.0 / steps_per_day)
    phase = (hour - SUNRISE_HOUR) / (SUNSET_HOUR - SUNRISE_HOUR)
    inside = (hour >= SUNRISE_HOUR) & (hour <= SUNSET_HOUR)
    return np.where(inside, np.maximum(0.0, np.sin(np.pi * phase)), 0.0)


def clear_sky_at_step(step_of_day: int, steps_per_day: int) -> float:
    """Scalar clear-sky envelope for one step-of-day."""
    return float(clear_sky_array(np.asarray([step_of_day]), steps_per_day)[0])


@dataclass(frozen=True)
class TrainingProfiles:
    """Normalized 15-minute PV/load/ambient time series for ``days`` days."""

    steps_per_day: int
    pv_norm: Array
    load_norm: Array
    ambient_c: Array


def generate_training_profiles(
    seed: int,
    days: int,
    *,
    step_minutes: float = 15.0,
    cosine_day_fraction: float = COSINE_DAY_FRACTION,
) -> TrainingProfiles:
    """Generate deterministic multi-day solar PV, load and ambient profiles.

    Each day draws a **cosine-diurnal** load shape with random level, amplitude
    and peak hour (``cosine_day_fraction = 1.0``); a legacy double-hump day is
    available by lowering the fraction.  A 15 % subset of days additionally
    carries a raised-cosine overload plateau event.  The per-day family draw is
    always consumed so the generator's random stream is stable.
    """
    steps_per_day = round(24.0 * 60.0 / step_minutes)
    n = days * steps_per_day
    rng = np.random.Generator(np.random.PCG64(seed))
    t = np.arange(n)
    hour = (t % steps_per_day) * (24.0 / steps_per_day)
    day = t // steps_per_day
    day_float = day.astype(np.float64)

    ambient = (
        23.0
        + 7.0 * np.sin(2.0 * np.pi * (hour - 9.0) / 24.0)
        + 4.0 * np.sin(2.0 * np.pi * day_float / max(1, days) - 0.7)
        + rng.normal(0.0, 0.4, n)
    )

    # AR(1) cloud-cover persistence (stationary std ~0.20 after clipping)
    rho_c, sigma_c = 0.985, 0.035
    cloud = np.zeros(n)
    cloud[0] = rng.uniform(0.0, 0.3)
    cloud_noise = rng.normal(0.0, 1.0, n)
    innov = sigma_c * math.sqrt(1.0 - rho_c * rho_c)
    for index in range(1, n):
        cloud[index] = min(1.0, max(0.0, rho_c * cloud[index - 1] + innov * cloud_noise[index]))
    attenuation = 1.0 - 0.62 * cloud
    temp_derate = np.clip(1.0 - 0.004 * (ambient - 25.0), 0.85, 1.05)
    envelope = clear_sky_array(t % steps_per_day, steps_per_day)
    pv_norm = np.clip(envelope * attenuation * temp_derate, 0.0, 1.0)
    pv_norm[envelope <= PV_NOISE_FREE_NIGHT] = 0.0

    # Day-shape diversity: each day draws a cosine-diurnal baseline (random
    # level, amplitude and peak hour) so the forecaster generalises to flat,
    # cosine and plateau feeders; a 15 % subset of days additionally carries a
    # raised-cosine overload plateau event (Scenario-A-like ramp).
    shape = np.zeros(n)
    for day_index in range(days):
        start_idx = day_index * steps_per_day
        stop_idx = start_idx + steps_per_day
        hours = hour[start_idx:stop_idx]
        if rng.random() < cosine_day_fraction:
            base = rng.uniform(0.55, 0.90)
            amplitude = rng.uniform(0.03, 0.40)
            peak_hour = rng.uniform(11.0, 21.0)
            phase = 0.5 + 0.5 * np.cos(2.0 * np.pi * (hours - peak_hour) / 24.0)
            day_shape = base + amplitude * phase
        else:
            day_shape = (
                0.55
                + 0.20 * _bell(hours, 8.5, 1.5)
                + 0.18 * _bell(hours, 12.5, 2.2)
                + 0.55 * _bell(hours, 19.5, 2.1)
            )
        if rng.random() < PLATEAU_EVENT_FRACTION:
            event_start = rng.uniform(10.0, 16.0)
            duration = rng.uniform(2.5, 5.0)
            ramp = rng.uniform(0.75, 1.5)
            target = rng.uniform(1.15, 1.50)
            event_end = event_start + duration
            level = np.zeros(steps_per_day)
            for pos, hour_value in enumerate(hours):
                if event_start <= hour_value <= event_end:
                    level[pos] = 1.0
                elif event_start - ramp < hour_value < event_start:
                    level[pos] = 0.5 * (1.0 + math.cos(math.pi * (event_start - hour_value) / ramp))
                elif event_end < hour_value < event_end + ramp:
                    level[pos] = 0.5 * (1.0 + math.cos(math.pi * (hour_value - event_end) / ramp))
            day_shape = day_shape + (target - day_shape) * level
        shape[start_idx:stop_idx] = day_shape

    weekend = (day % 7 >= 5).astype(np.float64)
    day_factor = np.where(
        weekend > 0.0, rng.normal(0.95, 0.01, n), rng.normal(1.0, 0.01, n)
    )

    hvac = np.clip(0.012 * (ambient - 22.0), -0.10, 0.18)
    rho_l, sigma_l = 0.9, 0.012
    demand_noise = np.zeros(n)
    demand_noise[0] = 0.0
    demand_innov = sigma_l * math.sqrt(1.0 - rho_l * rho_l)
    demand_draws = rng.normal(0.0, 1.0, n)
    for index in range(1, n):
        demand_noise[index] = rho_l * demand_noise[index - 1] + demand_innov * demand_draws[index]
    load_norm = np.clip((shape + hvac) * day_factor * (1.0 + demand_noise), 0.40, 1.50)

    return TrainingProfiles(
        steps_per_day=steps_per_day,
        pv_norm=pv_norm.astype(np.float64),
        load_norm=load_norm.astype(np.float64),
        ambient_c=ambient.astype(np.float64),
    )


@dataclass(frozen=True)
class ForecasterDataset:
    features: Array
    targets: Array


def build_training_dataset(
    profiles: TrainingProfiles,
    *,
    horizon_steps: int,
    lags: Sequence[int] = CANONICAL_LAGS,
    step_minutes: float = 15.0,
) -> ForecasterDataset:
    """Build ``(N, 12) -> (N, 32)`` training samples from profile arrays."""
    pv = profiles.pv_norm
    load = profiles.load_norm
    ambient = profiles.ambient_c
    n = pv.size
    steps_per_day = profiles.steps_per_day
    max_lag = max(lags)
    index = np.arange(max_lag, n - horizon_steps)
    if index.size == 0:
        raise ValueError("profile too short for the requested horizon and lags")

    tod = index % steps_per_day
    angle = 2.0 * np.pi * tod / steps_per_day
    columns: list[Array] = [np.sin(angle), np.cos(angle)]
    columns.extend(pv[index - lag] for lag in lags)
    columns.extend(load[index - lag] for lag in lags)
    columns.append((ambient[index] - 25.0) / 15.0)
    columns.append(clear_sky_array(tod, steps_per_day))
    features = np.column_stack(columns).astype(np.float32)

    pv_targets = np.stack([pv[index + k] for k in range(1, horizon_steps + 1)], axis=1)
    load_targets = np.stack([load[index + k] for k in range(1, horizon_steps + 1)], axis=1)
    targets = np.hstack([pv_targets, load_targets]).astype(np.float32)
    return ForecasterDataset(features=features, targets=targets)


# --------------------------------------------------------------------------- #
# Training + ONNX export
# --------------------------------------------------------------------------- #
class ForecasterTrainingMetrics(BaseModel):
    """Held-out evaluation of the exported PV/load forecasting plug-in."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pv_mae_norm: float
    pv_rmse_norm: float
    load_mae_norm: float
    load_rmse_norm: float
    onnx_max_abs_diff: float
    n_train: int
    n_test: int
    manifest_path: Path


def build_forecaster_pipeline(seed: int) -> Pipeline:
    """Canonical compact multi-output forecaster estimator pipeline."""
    del seed  # Ridge with a fixed alpha is deterministic; kept for API symmetry
    return Pipeline(
        [
            ("poly", PolynomialFeatures(degree=2, include_bias=False)),
            ("scaler", StandardScaler()),
            ("ridge", Ridge(alpha=RIDGE_ALPHA)),
        ]
    )


def train_and_export_forecaster(
    output_dir: Path,
    *,
    seed: int = 20260301,
    days: int = 90,
    test_fraction: float = 0.20,
    horizon_steps: int = 16,
    lags: Sequence[int] = CANONICAL_LAGS,
    step_minutes: float = 15.0,
) -> ForecasterTrainingMetrics:
    """Train, evaluate (chronological split) and export the ONNX forecaster."""
    profiles = generate_training_profiles(seed, days, step_minutes=step_minutes)
    dataset = build_training_dataset(
        profiles, horizon_steps=horizon_steps, lags=lags, step_minutes=step_minutes
    )
    n = dataset.features.shape[0]
    split = round(n * (1.0 - test_fraction))
    x_train, x_test = dataset.features[:split], dataset.features[split:]
    y_train, y_test = dataset.targets[:split], dataset.targets[split:]

    pipeline = build_forecaster_pipeline(seed)
    pipeline.fit(x_train, y_train)
    predictions = np.asarray(pipeline.predict(x_test), dtype=np.float64)
    truth = y_test.astype(np.float64)
    h = horizon_steps
    pv_mae = float(np.mean(np.abs(predictions[:, :h] - truth[:, :h])))
    pv_rmse = float(np.sqrt(np.mean((predictions[:, :h] - truth[:, :h]) ** 2)))
    load_mae = float(np.mean(np.abs(predictions[:, h:] - truth[:, h:])))
    load_rmse = float(np.sqrt(np.mean((predictions[:, h:] - truth[:, h:]) ** 2)))

    feature_names = list(feature_names_for_lags(lags))
    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id="pv_load_forecast",
        version="1.0.0",
        module_owner=SourceModule.RENEWABLE_EMS,
        description=(
            "4-hour PV generation and feeder load forecaster "
            "(polynomial ridge regression, 12 features -> 32 targets)"
        ),
        n_features=len(feature_names),
        feature_names=feature_names,
        output_dir=output_dir,
        metadata={
            "training_seed": seed,
            "training_days": days,
            "step_minutes": step_minutes,
            "horizon_steps": horizon_steps,
            "pv_mae_norm": pv_mae,
            "pv_rmse_norm": pv_rmse,
            "load_mae_norm": load_mae,
            "load_rmse_norm": load_rmse,
            "n_train": int(split),
            "n_test": int(n - split),
            "model": f"PolynomialFeatures(2)+StandardScaler+Ridge(alpha={RIDGE_ALPHA})",
        },
    )

    # Re-load through the production host to verify SHA-256 + ONNX parity.
    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(manifest_path)
    probe = x_test[: min(512, x_test.shape[0])]
    onnx_out = host.infer("pv_load_forecast", {"features": probe}).outputs["variable"]
    sklearn_out = np.asarray(pipeline.predict(probe), dtype=np.float32)
    max_diff = float(np.max(np.abs(onnx_out.astype(np.float64) - sklearn_out.astype(np.float64))))

    return ForecasterTrainingMetrics(
        pv_mae_norm=pv_mae,
        pv_rmse_norm=pv_rmse,
        load_mae_norm=load_mae,
        load_rmse_norm=load_rmse,
        onnx_max_abs_diff=max_diff,
        n_train=int(split),
        n_test=int(n - split),
        manifest_path=manifest_path,
    )


# --------------------------------------------------------------------------- #
# Production forecaster
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ForecastHorizonResult:
    """One 4-hour forecast in physical units."""

    predicted_pv_kw: tuple[float, ...]
    predicted_load_kw: tuple[float, ...]
    inference_latency_ms: float


class PvLoadForecaster:
    """ONNX-backed rolling forecaster with normalized multi-step history."""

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
            raise ValueError(f"pv_nameplate_kw must be positive: {pv_nameplate_kw}")
        if base_load_kw <= 0.0:
            raise ValueError(f"base_load_kw must be positive: {base_load_kw}")
        self._config = config
        self._host = plugin_host
        self._pv_nameplate_kw = float(pv_nameplate_kw)
        self._base_load_kw = float(base_load_kw)
        self._lags = tuple(config.forecaster.history_lags)
        self._expected_features = feature_names_for_lags(self._lags)
        if len(self._expected_features) != config.forecaster.n_features:
            raise ValueError(
                f"history_lags produce {len(self._expected_features)} features but "
                f"n_features is {config.forecaster.n_features}"
            )

        root = (project_root if project_root is not None else Path(__file__).resolve().parents[4])
        manifest_path = Path(config.forecaster.manifest_path)
        if not manifest_path.is_absolute():
            manifest_path = root.resolve() / manifest_path
        existing = next(
            (
                item
                for item in plugin_host.list_plugins()
                if item.plugin_id == config.forecaster.plugin_name
            ),
            None,
        )
        manifest = existing if existing is not None else plugin_host.load_plugin(manifest_path)
        if manifest.plugin_id != config.forecaster.plugin_name:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match "
                f"'{config.forecaster.plugin_name}'"
            )
        if manifest.inputs[0].feature_names not in (None, list(self._expected_features)):
            raise ValueError("forecaster manifest feature_names do not match the canonical schema")
        self._manifest: ModelManifest = manifest
        self._output_name = self._resolve_output_name(manifest)

        self._history_pv: deque[float] = deque(maxlen=max(self._lags) + 1)
        self._history_load: deque[float] = deque(maxlen=max(self._lags) + 1)
        self._last_timestamp: datetime | None = None
        self._last_ambient_c: float = 25.0
        self._last_step_seconds: float = config.step_minutes * 60.0

    def _resolve_output_name(self, manifest: ModelManifest) -> str:
        expected_targets = 2 * self._config.horizon_steps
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
    def host(self) -> OnnxPluginHost:
        return self._host

    @property
    def pv_nameplate_kw(self) -> float:
        return self._pv_nameplate_kw

    @property
    def base_load_kw(self) -> float:
        return self._base_load_kw

    def reset(self) -> None:
        """Clear the observation history (e.g. at the start of a new scenario)."""
        self._history_pv.clear()
        self._history_load.clear()
        self._last_timestamp = None

    # ------------------------------ observation ---------------------------- #
    def _steps_per_day(self) -> int:
        return round(24.0 * 60.0 / self._config.step_minutes)

    def _step_of_day(self, timestamp: datetime) -> int:
        seconds = timestamp.hour * 3600 + timestamp.minute * 60 + timestamp.second
        step_seconds = self._config.step_minutes * 60.0
        return round(seconds / step_seconds) % self._steps_per_day()

    def observe(self, frame: TelemetryFrame) -> tuple[float, float]:
        """Update the history ring buffer from one telemetry frame.

        Gross feeder demand is reconstructed from the power balance
        ``P_load = P_sub + P_pv + P_bess - P_losses`` (BESS positive =
        discharging), so it is immune to meter corruption / NTL injection.
        """
        pv_kw = float(sum(frame.pv_outputs_kw.values()))
        bess_kw = float(sum(frame.bess_power_kw.values()))
        gross_load_kw = frame.substation_p_kw + pv_kw + bess_kw - frame.technical_losses_kw
        pv_norm = min(1.0, max(0.0, pv_kw / self._pv_nameplate_kw))
        load_norm = max(0.0, gross_load_kw / self._base_load_kw)
        self._history_pv.append(pv_norm)
        self._history_load.append(load_norm)
        self._last_timestamp = frame.timestamp_utc
        self._last_ambient_c = float(frame.ambient_temp_c)
        self._last_step_seconds = float(frame.dt_seconds)
        return pv_norm, load_norm

    def _lag_value(self, history: deque[float], lag: int) -> float:
        index = max(0, len(history) - 1 - lag)
        return float(history[index])

    def _feature_vector(self) -> Array:
        if self._last_timestamp is None or not self._history_pv:
            raise RuntimeError("observe() or forecast(frame) must be called before forecasting")
        steps_per_day = self._steps_per_day()
        step_of_day = self._step_of_day(self._last_timestamp)
        angle = 2.0 * math.pi * step_of_day / steps_per_day
        values: list[float] = [math.sin(angle), math.cos(angle)]
        values.extend(self._lag_value(self._history_pv, lag) for lag in self._lags)
        values.extend(self._lag_value(self._history_load, lag) for lag in self._lags)
        values.append((self._last_ambient_c - 25.0) / 15.0)
        values.append(clear_sky_at_step(step_of_day, steps_per_day))
        return np.asarray([values], dtype=np.float32)

    # ------------------------------- forecast ------------------------------ #
    def forecast(self, frame: TelemetryFrame | None = None) -> ForecastHorizonResult:
        """Forecast PV and load over the next ``horizon_steps`` steps."""
        if frame is not None:
            self.observe(frame)
        features = self._feature_vector()
        inference = self._host.infer(
            self._config.forecaster.plugin_name, {"features": features}
        )
        raw = np.asarray(inference.outputs[self._output_name], dtype=np.float64).reshape(-1)
        horizon = self._config.horizon_steps
        if raw.size != 2 * horizon:
            raise ValueError(f"unexpected forecaster output size {raw.size}")

        pv_norm = np.clip(raw[:horizon], 0.0, 1.0)
        load_norm = np.maximum(raw[horizon:], 0.0)

        steps_per_day = self._steps_per_day()
        assert self._last_timestamp is not None
        pv_kw: list[float] = []
        for offset in range(horizon):
            future_ts = self._last_timestamp + timedelta(
                seconds=(offset + 1) * self._last_step_seconds
            )
            future_sky = clear_sky_at_step(self._step_of_day(future_ts), steps_per_day)
            if future_sky <= PV_NOISE_FREE_NIGHT:
                pv_kw.append(0.0)
            else:
                pv_kw.append(float(pv_norm[offset]) * self._pv_nameplate_kw)
        load_kw = [float(value) * self._base_load_kw for value in load_norm]

        return ForecastHorizonResult(
            predicted_pv_kw=tuple(pv_kw),
            predicted_load_kw=tuple(load_kw),
            inference_latency_ms=float(inference.latency_ms),
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Train and export the GRIDMIND PV/load forecast ONNX plugin"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/models"))
    parser.add_argument("--seed", type=int, default=20260301)
    parser.add_argument("--days", type=int, default=90)
    args = parser.parse_args(argv)

    metrics = train_and_export_forecaster(args.output_dir, seed=args.seed, days=args.days)
    size_kb = (args.output_dir / "pv_load_forecast.onnx").stat().st_size / 1024.0
    print(f"manifest: {metrics.manifest_path} ({size_kb:.1f} KiB onnx)")
    print(
        f"holdout: pv_mae={metrics.pv_mae_norm:.4f} pv_rmse={metrics.pv_rmse_norm:.4f} "
        f"load_mae={metrics.load_mae_norm:.4f} load_rmse={metrics.load_rmse_norm:.4f} "
        f"onnx_diff={metrics.onnx_max_abs_diff:.2e} n_train={metrics.n_train} "
        f"n_test={metrics.n_test}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
