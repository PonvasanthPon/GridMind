"""Unit tests for Module 3A - ONNX 4-hour PV & feeder load forecaster."""

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from gridmind.edge_runtime import OnnxPluginHost, PluginLoadError
from gridmind.modules.renewable_ems import (
    CANONICAL_LAGS,
    FEATURE_NAMES,
    PvLoadForecaster,
    RenewableEmsConfig,
    build_training_dataset,
    generate_training_profiles,
    load_renewable_ems_config,
    train_and_export_forecaster,
)
from gridmind.schemas import TelemetryFrame

ROOT = Path(__file__).resolve().parents[2]
EMS_CONFIG = ROOT / "configs" / "renewable_ems.yaml"
FORECAST_ONNX = ROOT / "data" / "models" / "pv_load_forecast.onnx"
FORECAST_MANIFEST = ROOT / "data" / "models" / "pv_load_forecast.manifest.json"
START = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)


def _frame(
    step: int,
    *,
    substation_kw: float,
    pv_kw: float = 0.0,
    load_kw: float | None = None,
    losses_kw: float = 30.0,
    ambient_c: float = 25.0,
) -> TelemetryFrame:
    """Minimal synthetic telemetry frame for forecaster-only tests."""
    return TelemetryFrame(
        frame_id=f"test-step-{step:05d}",
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        dt_seconds=900.0,
        feeder_id="synthetic",
        substation_p_kw=substation_kw,
        substation_q_kvar=0.0,
        technical_losses_kw=losses_kw,
        bus_measurements={},
        branch_currents_a={},
        transformers={},
        smart_meters={},
        pv_outputs_kw={"pv": pv_kw},
        bess_soc_pct={},
        bess_power_kw={},
        switch_states={},
        ambient_temp_c=ambient_c,
        sensor_observability_pct=0.0,
    )


def _host(config: RenewableEmsConfig) -> OnnxPluginHost:
    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(ROOT / config.forecaster.manifest_path)
    return host


def _forecaster(config: RenewableEmsConfig) -> PvLoadForecaster:
    return PvLoadForecaster(
        config, _host(config), pv_nameplate_kw=1000.0, base_load_kw=3500.0, project_root=ROOT
    )


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def test_config_loads_canonical_yaml() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    assert config.seed == 20260301
    assert config.step_minutes == 15.0
    assert config.horizon_steps == 16
    assert config.forecaster.plugin_name == "pv_load_forecast"
    assert config.forecaster.training_days == 90
    assert config.forecaster.test_fraction == 0.20
    assert config.forecaster.n_features == 12
    assert config.forecaster.history_lags == [0, 1, 2, 4]
    assert config.bess.soc_min_pct == 15.0
    assert config.bess.soc_max_pct == 90.0
    assert config.bess.charge_efficiency == 0.94
    assert config.bess.discharge_efficiency == 0.94
    assert config.bess.degradation_cost_per_kwh == 0.04
    assert config.bess.offline_soc_reserve_pct == 25.0
    assert config.tariff.on_peak_price == 0.34
    assert config.tariff.off_peak_price == 0.11
    assert config.tariff.mid_peak_price == 0.18
    assert config.tariff.export_credit_per_kwh == 0.05
    assert config.tariff.peak_demand_charge_per_kw == 0.45
    assert config.penalties.transformer_overload_per_kwh == 5.00
    assert config.constraints.max_flexible_load_shed_fraction == 0.15
    assert config.constraints.assumed_power_factor == 0.95
    assert config.constraints.voltage_high_margin_pu == 1.035
    assert config.constraints.voltage_low_margin_pu == 0.960
    assert config.constraints.max_reverse_export_kw_normal == 500.0
    assert config.constraints.max_reverse_export_kw_high_voltage == 50.0
    assert config.constraints.solver_time_limit_s == 0.5
    assert config.tariff.tou_price_per_kwh(18) == 0.34
    assert config.tariff.tou_price_per_kwh(3) == 0.11
    assert config.tariff.tou_price_per_kwh(12) == 0.18


def test_config_rejects_invalid_values() -> None:
    with pytest.raises(ValidationError):
        RenewableEmsConfig(bess={"soc_min_pct": 90.0, "soc_max_pct": 15.0})
    with pytest.raises(ValidationError):
        RenewableEmsConfig(forecaster={"n_features": 11})
    with pytest.raises(ValidationError):
        RenewableEmsConfig(forecaster={"history_lags": []})
    with pytest.raises(ValidationError):
        RenewableEmsConfig(constraints={"voltage_low_margin_pu": 1.05})
    with pytest.raises(ValidationError):
        RenewableEmsConfig(tariff={"on_peak_hours": [24]})
    with pytest.raises(ValidationError):
        RenewableEmsConfig(horizon_steps=0)


# --------------------------------------------------------------------------- #
# Committed artefact + held-out metric gates
# --------------------------------------------------------------------------- #
def test_committed_bi_forecast_artifacts_load_with_checksum() -> None:
    assert FORECAST_ONNX.is_file()
    assert FORECAST_MANIFEST.is_file()
    assert FORECAST_ONNX.stat().st_size < 2 * 1024 * 1024

    manifest_payload = json.loads(FORECAST_MANIFEST.read_text(encoding="utf-8"))
    assert manifest_payload["plugin_id"] == "pv_load_forecast"
    assert len(manifest_payload["sha256"]) == 64
    assert manifest_payload["inputs"][0]["feature_names"] == list(FEATURE_NAMES)
    assert manifest_payload["outputs"][0]["shape"] == [None, 32]
    assert manifest_payload["outputs"][0]["dtype"] == "float32"

    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(FORECAST_MANIFEST)
    assert manifest.plugin_id == "pv_load_forecast"
    assert manifest.module_owner.value == "renewable_ems"
    assert manifest.inputs[0].shape == [None, 12]
    assert host.get_metrics("pv_load_forecast").total_inferences == 0


def test_held_out_metrics_meet_exit_gates() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    profiles = generate_training_profiles(config.seed, config.forecaster.training_days)
    dataset = build_training_dataset(
        profiles, horizon_steps=config.horizon_steps, lags=config.forecaster.history_lags
    )
    n = dataset.features.shape[0]
    split = round(n * (1.0 - config.forecaster.test_fraction))
    x_test = dataset.features[split:]
    y_test = dataset.targets[split:].astype(np.float64)

    host = _host(config)
    predictions = np.zeros_like(y_test)
    batch = 512
    for start in range(0, x_test.shape[0], batch):
        chunk = x_test[start : start + batch]
        out = host.infer("pv_load_forecast", {"features": chunk}).outputs["variable"]
        predictions[start : start + batch] = out.astype(np.float64)

    h = config.horizon_steps
    pv_mae = float(np.mean(np.abs(predictions[:, :h] - y_test[:, :h])))
    pv_rmse = float(np.sqrt(np.mean((predictions[:, :h] - y_test[:, :h]) ** 2)))
    load_mae = float(np.mean(np.abs(predictions[:, h:] - y_test[:, h:])))
    load_rmse = float(np.sqrt(np.mean((predictions[:, h:] - y_test[:, h:]) ** 2)))

    assert pv_mae < 0.08
    assert pv_rmse < 0.12
    assert load_mae < 0.06
    assert load_rmse < 0.09

    metadata = json.loads(FORECAST_MANIFEST.read_text(encoding="utf-8"))["metadata"]
    assert metadata["pv_mae_norm"] == pytest.approx(pv_mae, abs=5e-4)
    assert metadata["load_mae_norm"] == pytest.approx(load_mae, abs=5e-4)
    assert metadata["pv_rmse_norm"] == pytest.approx(pv_rmse, abs=5e-4)
    assert metadata["load_rmse_norm"] == pytest.approx(load_rmse, abs=5e-4)


def test_retraining_reproduces_parity_and_artifact(tmp_path: Path) -> None:
    metrics = train_and_export_forecaster(tmp_path, seed=20260301, days=90)
    assert (tmp_path / "pv_load_forecast.onnx").is_file()
    assert metrics.manifest_path == tmp_path / "pv_load_forecast.manifest.json"
    assert metrics.onnx_max_abs_diff < 1e-4
    assert metrics.n_train + metrics.n_test > 0
    assert metrics.pv_mae_norm < 0.08
    assert metrics.pv_rmse_norm < 0.12
    assert metrics.load_mae_norm < 0.06
    assert metrics.load_rmse_norm < 0.09


def test_training_profiles_are_deterministic() -> None:
    first = generate_training_profiles(7, 5)
    second = generate_training_profiles(7, 5)
    third = generate_training_profiles(8, 5)
    assert np.array_equal(first.pv_norm, second.pv_norm)
    assert np.array_equal(first.load_norm, second.load_norm)
    assert not np.array_equal(first.pv_norm, third.pv_norm)
    assert first.pv_norm.min() == 0.0
    assert first.pv_norm.max() <= 1.0
    assert first.load_norm.min() >= 0.40 - 1e-12
    assert first.load_norm.max() <= 1.50 + 1e-12
    assert CANONICAL_LAGS == (0, 1, 2, 4)


# --------------------------------------------------------------------------- #
# Forecaster behaviour
# --------------------------------------------------------------------------- #
def test_midnight_forecast_clamps_night_pv_to_zero() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    forecaster = _forecaster(config)
    result = forecaster.forecast(_frame(0, substation_kw=3000.0, pv_kw=0.0))

    assert len(result.predicted_pv_kw) == 16
    assert len(result.predicted_load_kw) == 16
    # 00:00 + 4 hours is still night: PV must be clamped to exactly zero
    assert result.predicted_pv_kw == (0.0,) * 16
    assert all(value >= 0.0 for value in result.predicted_load_kw)
    assert result.inference_latency_ms >= 0.0


def test_midday_forecast_is_positive_and_bounded_by_nameplate() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    forecaster = _forecaster(config)
    # 10:00 with 100 % PV and light load
    result = forecaster.forecast(
        _frame(40, substation_kw=1300.0, pv_kw=1000.0, ambient_c=30.0)
    )

    assert max(result.predicted_pv_kw) > 0.3 * 1000.0
    assert all(0.0 <= value <= 1000.0 for value in result.predicted_pv_kw)
    assert all(0.0 <= value <= 1.5 * 3500.0 for value in result.predicted_load_kw)


def test_cold_start_single_observation_forecast_works() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    forecaster = _forecaster(config)
    result = forecaster.forecast(_frame(4, substation_kw=2500.0, pv_kw=100.0))
    assert len(result.predicted_pv_kw) == 16
    assert len(result.predicted_load_kw) == 16

    empty = _forecaster(config)
    with pytest.raises(RuntimeError, match="observe"):
        empty.forecast()


def test_observe_then_forecast_matches_forecast_with_frame() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    first = _forecaster(config)
    result_a = first.forecast(_frame(20, substation_kw=2600.0, pv_kw=300.0, ambient_c=28.0))

    second = _forecaster(config)
    second.observe(_frame(20, substation_kw=2600.0, pv_kw=300.0, ambient_c=28.0))
    result_b = second.forecast()
    assert result_a.predicted_pv_kw == result_b.predicted_pv_kw
    assert result_a.predicted_load_kw == result_b.predicted_load_kw


def test_gross_load_is_recovered_from_power_balance() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    forecaster = _forecaster(config)
    # P_sub = load + losses - pv - bess => 3500 + 30 - 500 - 100 = 2930
    frame = _frame(44, substation_kw=2930.0, pv_kw=500.0, losses_kw=30.0)
    frame = frame.model_copy(update={"bess_power_kw": {"b": 100.0}})
    pv_norm, load_norm = forecaster.observe(frame)
    assert pv_norm == pytest.approx(0.5)
    assert load_norm == pytest.approx(1.0)


def test_forecaster_scales_with_feeder_rating() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    host_a = _host(config)
    small = PvLoadForecaster(
        config, host_a, pv_nameplate_kw=500.0, base_load_kw=2000.0, project_root=ROOT
    )
    host_b = _host(config)
    large = PvLoadForecaster(
        config, host_b, pv_nameplate_kw=1000.0, base_load_kw=4000.0, project_root=ROOT
    )
    # identical normalized state in both ratings: pv 0.8, gross load 0.5
    # small: gross 1000 = 630 + 400 - 30 ; large: gross 2000 = 1230 + 800 - 30
    frame_small = _frame(40, substation_kw=630.0, pv_kw=400.0)
    frame_large = _frame(40, substation_kw=1230.0, pv_kw=800.0)
    pred_small = small.forecast(frame_small)
    pred_large = large.forecast(frame_large)
    for a, b in zip(pred_small.predicted_pv_kw, pred_large.predicted_pv_kw, strict=True):
        assert b == pytest.approx(2.0 * a, rel=1e-5, abs=1e-3)
    for a, b in zip(pred_small.predicted_load_kw, pred_large.predicted_load_kw, strict=True):
        assert b == pytest.approx(2.0 * a, rel=1e-5, abs=1e-3)


def test_forecast_latency_p95_under_five_ms() -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    forecaster = _forecaster(config)
    samples: list[float] = []
    for step in range(40, 70):
        started = time.perf_counter()
        forecaster.forecast(_frame(step, substation_kw=1800.0, pv_kw=600.0))
        samples.append((time.perf_counter() - started) * 1000.0)
    samples.sort()
    p95 = samples[int(0.95 * (len(samples) - 1))]
    assert p95 < 5.0


def test_forecaster_validates_constructor_inputs(tmp_path: Path) -> None:
    config = load_renewable_ems_config(EMS_CONFIG)
    host = OnnxPluginHost()
    with pytest.raises(ValueError, match="pv_nameplate_kw"):
        PvLoadForecaster(config, host, pv_nameplate_kw=0.0, base_load_kw=3500.0, project_root=ROOT)
    with pytest.raises(ValueError, match="base_load_kw"):
        PvLoadForecaster(config, host, pv_nameplate_kw=1000.0, base_load_kw=-1.0, project_root=ROOT)
    with pytest.raises(PluginLoadError):
        PvLoadForecaster(
            config, host, pv_nameplate_kw=1000.0, base_load_kw=3500.0, project_root=tmp_path
        )
