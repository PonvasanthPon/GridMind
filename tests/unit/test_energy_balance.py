"""Unit tests for Module 5 energy-balance reconciliation and feature extraction."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from gridmind.modules.energy_loss import (
    FEATURE_NAMES,
    EnergyBalanceReconciler,
    EnergyLossConfig,
    compute_account_features,
    extract_account_features,
    load_energy_loss_config,
)
from gridmind.schemas import SmartMeterReading, TelemetryFrame
from gridmind.simulation import OpenDSSEngine

ROOT = Path(__file__).resolve().parents[2]
LOSS_CONFIG = ROOT / "configs" / "energy_loss.yaml"
START = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
STEPS = 96


def _frame(
    step: int,
    *,
    substation_kw: float,
    losses_kw: float,
    meters_kwh: dict[str, float],
    pv_kw: float = 0.0,
    bess_kw: float = 0.0,
    feeder_id: str = "ieee123",
) -> TelemetryFrame:
    return TelemetryFrame(
        frame_id=f"{feeder_id}-step-{step:05d}",
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        dt_seconds=900.0,
        feeder_id=feeder_id,
        substation_p_kw=substation_kw,
        substation_q_kvar=0.0,
        technical_losses_kw=losses_kw,
        bus_measurements={},
        branch_currents_a={},
        transformers={},
        smart_meters={
            meter_id: SmartMeterReading(
                meter_id=meter_id, bus_id="bus", interval_kwh=energy
            )
            for meter_id, energy in meters_kwh.items()
        },
        pv_outputs_kw={"pv": pv_kw},
        bess_soc_pct={},
        bess_power_kw={"bess": bess_kw},
        switch_states={},
        ambient_temp_c=25.0,
        sensor_observability_pct=100.0,
    )


def _uniform_meters(total_kwh: float, count: int = 5) -> dict[str, float]:
    share = total_kwh / count
    return {f"m{index}": share for index in range(count)}


@pytest.fixture(scope="module")
def config() -> EnergyLossConfig:
    return load_energy_loss_config(LOSS_CONFIG)


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def test_config_loads_canonical_yaml(config: EnergyLossConfig) -> None:
    assert config.seed == 20260302
    assert config.window_steps == 96
    assert config.step_minutes == 15.0
    assert config.min_window_steps == 24
    assert config.energy_balance.ntl_alert_threshold_pct == 3.0
    assert config.energy_balance.technical_loss_fallback_pct == 3.5
    assert config.energy_balance.meter_aggregation_tolerance_pct == 0.5
    assert config.feature_extraction.baseline_prefix_steps == 16
    assert config.feature_extraction.zero_read_threshold_kwh == 0.005
    assert config.feature_extraction.peer_min_group_size == 3
    assert config.ranker.plugin_name == "ntl_ranker"
    assert config.ranker.n_features == 8
    assert config.ranker.training_accounts == 1200
    assert config.ranker.test_fraction == 0.25
    assert config.ranker.theft_probability_threshold == 0.55
    assert config.ranker.drift_slope_max_drop_ratio == 0.08
    assert config.ranker.max_reported_accounts == 15
    assert len(FEATURE_NAMES) == 8


def test_config_rejects_invalid_values() -> None:
    with pytest.raises(ValidationError):
        EnergyLossConfig(min_window_steps=120, window_steps=96)
    with pytest.raises(ValidationError):
        EnergyLossConfig(ranker={"n_features": 7})
    with pytest.raises(ValidationError):
        EnergyLossConfig(
            classification={"drift_min_deficit_ratio": 0.2, "drift_max_deficit_ratio": 0.1}
        )
    with pytest.raises(ValidationError):
        EnergyLossConfig(energy_balance={"ntl_alert_threshold_pct": 0.0})


# --------------------------------------------------------------------------- #
# Energy balance reconciler
# --------------------------------------------------------------------------- #
def test_clean_feeder_balance_closes(config: EnergyLossConfig) -> None:
    rng = np.random.Generator(np.random.PCG64(7))
    frames = []
    for step in range(STEPS):
        # load 1000 kW, PV 100 kW, BESS discharging 50 kW, losses 30 kW
        # P_sub = load + losses - pv - bess = 880 kW
        noise = 1.0 + rng.normal(0.0, 0.003, 5)
        shares = 50.0 * noise
        meters = {f"m{i}": float(shares[i]) for i in range(5)}
        frames.append(
            _frame(
                step,
                substation_kw=880.0,
                pv_kw=100.0,
                bess_kw=50.0,
                losses_kw=30.0,
                meters_kwh=meters,
            )
        )

    summary = EnergyBalanceReconciler(config).reconcile(frames)

    assert summary.steps == STEPS
    assert summary.window_end - summary.window_start == timedelta(hours=24)
    assert summary.energy_supplied_kwh == pytest.approx(24720.0, abs=1e-6)
    assert summary.technical_loss_kwh == pytest.approx(720.0, abs=1e-6)
    assert summary.energy_metered_kwh == pytest.approx(24000.0, rel=0.01)
    assert abs(summary.unexplained_residual_kwh) / summary.energy_supplied_kwh < 0.01
    assert summary.feeder_alert_triggered is False
    assert summary.technical_loss_source == "opendss_telemetry"


def test_ten_percent_ntl_injection_is_recovered(config: EnergyLossConfig) -> None:
    frames = []
    missing_total = 0.0
    for step in range(STEPS):
        meters = {"m0": 50.0, "m1": 50.0, "m2": 50.0, "m3": 45.0, "m4": 45.0}
        missing_total += 5.0 + 5.0  # 10 % bypass on m3 and m4
        frames.append(
            _frame(
                step,
                substation_kw=880.0,
                pv_kw=100.0,
                bess_kw=50.0,
                losses_kw=30.0,
                meters_kwh=meters,
            )
        )

    summary = EnergyBalanceReconciler(config).reconcile(frames)

    assert summary.raw_residual_kwh == pytest.approx(missing_total, rel=0.02)
    assert summary.unexplained_residual_kwh == pytest.approx(missing_total, rel=0.02)
    assert summary.ntl_ratio_pct > config.energy_balance.ntl_alert_threshold_pct
    assert summary.feeder_alert_triggered is True


def test_fallback_loss_pct_used_when_telemetry_absent(config: EnergyLossConfig) -> None:
    frames = [
        _frame(step, substation_kw=1000.0, losses_kw=0.0, meters_kwh=_uniform_meters(250.0))
        for step in range(10)
    ]
    summary = EnergyBalanceReconciler(config).reconcile(frames)

    assert summary.technical_loss_source == "fallback_pct"
    expected_loss = 0.035 * summary.energy_supplied_kwh
    assert summary.technical_loss_kwh == pytest.approx(expected_loss, rel=1e-9)
    assert summary.feeder_alert_triggered is False


def test_reconciler_rejects_empty_or_mixed_windows(config: EnergyLossConfig) -> None:
    reconciler = EnergyBalanceReconciler(config)
    with pytest.raises(ValueError, match="empty"):
        reconciler.reconcile([])
    frames = [
        _frame(
            0,
            substation_kw=1000.0,
            losses_kw=30.0,
            meters_kwh=_uniform_meters(242.5),
            feeder_id="a",
        ),
        _frame(
            1,
            substation_kw=1000.0,
            losses_kw=30.0,
            meters_kwh=_uniform_meters(242.5),
            feeder_id="b",
        ),
    ]
    with pytest.raises(ValueError, match="one feeder"):
        reconciler.reconcile(frames)


@pytest.mark.parametrize(
    "feeder_yaml", ["configs/feeder_ieee13.yaml", "configs/feeder_ieee123.yaml"]
)
def test_live_opendss_technical_losses_are_physically_plausible(feeder_yaml: str) -> None:
    engine = OpenDSSEngine.from_yaml(ROOT / feeder_yaml)
    engine.load()
    snapshot = engine.solve(advance_step=False)
    ratio = snapshot.total_losses_kw / snapshot.substation_p_kw
    assert snapshot.total_losses_kw > 0.0
    assert 0.01 < ratio < 0.08


# --------------------------------------------------------------------------- #
# Account feature extraction
# --------------------------------------------------------------------------- #
def _accounts_frames(
    energies: dict[str, np.ndarray], *, dt_kwh: float = 0.25
) -> list[TelemetryFrame]:
    steps = next(iter(energies.values())).size
    frames = []
    for step in range(steps):
        meters = {
            meter_id: float(values[step]) for meter_id, values in energies.items()
        }
        total_kw = float(sum(meters.values())) / dt_kwh
        frames.append(
            _frame(step, substation_kw=total_kw + 20.0, losses_kw=20.0, meters_kwh=meters)
        )
    return frames


def test_feature_extractor_constant_bypass_and_drift(config: EnergyLossConfig) -> None:
    rng = np.random.Generator(np.random.PCG64(11))
    steps = 96
    hour = (np.arange(steps) % 96) * 0.25
    shape = 0.9 + 0.15 * np.sin(2.0 * np.pi * (hour - 8.0) / 24.0)
    base = {
        **{f"healthy{index}": 90.0 + 5.0 * index for index in range(7)},
        "bypass": 80.0,
        "drift": 60.0,
        "glitch": 50.0,
    }
    energies: dict[str, np.ndarray] = {}
    for meter_id, base_kw in base.items():
        energies[meter_id] = base_kw * shape * 0.25 * (1.0 + rng.normal(0.0, 0.004, steps))
    energies["bypass"] *= 0.65  # 35 % sustained bypass
    energies["drift"] *= 0.98  # 2 % calibration drift
    energies["glitch"][24] = 0.0
    energies["glitch"][25] = 0.0

    frames = _accounts_frames(energies)
    feature_set = extract_account_features(
        frames, config.feature_extraction, account_base_kw=base
    )
    rows = {meter_id: row for row, meter_id in enumerate(feature_set.meter_ids)}

    healthy = feature_set.features[rows["healthy0"]]
    assert float(healthy[0]) == pytest.approx(1.0, abs=0.02)
    assert float(healthy[3]) == pytest.approx(0.0, abs=1e-6)
    for index in range(7):
        assert float(feature_set.features[rows[f"healthy{index}"], 0]) == pytest.approx(
            1.0, abs=0.02
        )

    bypass = feature_set.features[rows["bypass"]]
    assert float(bypass[0]) == pytest.approx(0.65, abs=0.02)
    assert float(bypass[3]) == pytest.approx(1.0, abs=0.05)

    drift = feature_set.features[rows["drift"]]
    assert float(drift[0]) == pytest.approx(0.98, abs=0.02)
    assert float(drift[2]) < config.ranker.drift_slope_max_drop_ratio
    assert float(drift[3]) == pytest.approx(0.0, abs=1e-6)

    glitch = feature_set.features[rows["glitch"]]
    assert float(glitch[4]) == pytest.approx(2.0 / 96.0, abs=0.01)
    assert feature_set.registry_base_count == 10


def test_feature_extractor_early_baseline_fallback_without_registry(
    config: EnergyLossConfig,
) -> None:
    steps = 96
    energies = {
        "a": np.full(steps, 25.0),
        "b": np.full(steps, 50.0),
        "c": np.full(steps, 75.0),
    }
    feature_set = extract_account_features(_accounts_frames(energies), config.feature_extraction)
    assert feature_set.registry_base_count == 0
    # constant profiles: every account matches the peer curve
    for row in range(3):
        assert float(feature_set.features[row, 0]) == pytest.approx(1.0, abs=1e-6)


def test_compute_account_features_validates_shapes(config: EnergyLossConfig) -> None:
    with pytest.raises(ValueError, match="2-D"):
        compute_account_features(
            np.zeros(10), np.zeros(10), np.ones(1), np.ones(10), np.ones(10, dtype=bool),
            config.feature_extraction,
        )
