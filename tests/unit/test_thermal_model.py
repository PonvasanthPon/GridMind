"""Unit tests for the IEEE Std C57.91-2011 Clause 7 thermal model (Phase 2)."""

import math
from pathlib import Path

import pytest

from gridmind.simulation import (
    C5791Config,
    OpenDSSEngine,
    ThermalRegime,
    TransformerThermalBank,
    TransformerThermalModel,
    aging_acceleration_factor,
    classify_thermal_regime,
    load_c5791_config,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "configs" / "transformer_c5791.yaml"
IEEE13_CONFIG = ROOT / "configs" / "feeder_ieee13.yaml"
CONFIG = load_c5791_config(CONFIG_PATH)

STEP_S = 900.0
REGIME_SEVERITY = {
    ThermalRegime.NORMAL: 0,
    ThermalRegime.PLANNED_OVERLOAD: 1,
    ThermalRegime.LONG_TIME_EMERGENCY: 2,
    ThermalRegime.SHORT_TIME_EMERGENCY: 3,
}


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def test_configuration_matches_ieee_nameplate_defaults() -> None:
    assert CONFIG.rated_top_oil_rise_c == 55.0
    assert CONFIG.rated_hotspot_grad_c == 25.0
    assert CONFIG.loss_ratio_r == 5.0
    assert CONFIG.oil_exp_n == 0.8
    assert CONFIG.winding_exp_m == 0.8
    assert CONFIG.tau_oil_min == 180.0
    assert CONFIG.tau_winding_min == 5.0
    assert CONFIG.ref_hotspot_c == 110.0
    assert CONFIG.normal_life_hours == 180000.0
    assert CONFIG.cooling_efficiency_factor == 1.0
    assert CONFIG.max_substep_s == 30.0


def test_configuration_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="cooling_efficiency_factor"):
        C5791Config(cooling_efficiency_factor=1.5)
    with pytest.raises(ValueError, match="positive"):
        C5791Config(tau_oil_min=0.0)
    with pytest.raises(ValueError, match="strictly increasing"):
        C5791Config(planned_hotspot_limit_c=110.0)


# --------------------------------------------------------------------------- #
# Arrhenius aging
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("hot_spot_c", "expected", "tolerance"),
    [
        (110.0, 1.00, 0.005),
        (120.0, 2.71, 0.02),
        (130.0, 6.98, 0.05),
        (140.0, 17.2, 0.2),
    ],
)
def test_arrhenius_reference_values(hot_spot_c: float, expected: float, tolerance: float) -> None:
    assert aging_acceleration_factor(hot_spot_c, CONFIG) == pytest.approx(
        expected, abs=tolerance
    )


def test_arrhenius_rejects_non_physical_temperature() -> None:
    with pytest.raises(ValueError, match="not physically valid"):
        aging_acceleration_factor(-300.0, CONFIG)


# --------------------------------------------------------------------------- #
# Regime classification
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("top_oil_c", "hot_spot_c", "expected"),
    [
        (85.0, 110.0, ThermalRegime.NORMAL),
        (105.0, 120.0, ThermalRegime.NORMAL),
        (100.0, 125.0, ThermalRegime.PLANNED_OVERLOAD),
        (108.0, 115.0, ThermalRegime.PLANNED_OVERLOAD),
        (105.0, 135.0, ThermalRegime.LONG_TIME_EMERGENCY),
        (110.0, 140.0, ThermalRegime.LONG_TIME_EMERGENCY),
        (110.5, 100.0, ThermalRegime.SHORT_TIME_EMERGENCY),
        (90.0, 140.5, ThermalRegime.SHORT_TIME_EMERGENCY),
    ],
)
def test_regime_classification(
    top_oil_c: float, hot_spot_c: float, expected: ThermalRegime
) -> None:
    assert classify_thermal_regime(top_oil_c, hot_spot_c, CONFIG) is expected


# --------------------------------------------------------------------------- #
# Static physics
# --------------------------------------------------------------------------- #
def test_ultimate_rises_at_rated_load() -> None:
    model = TransformerThermalModel("t1", CONFIG)
    assert model.ultimate_top_oil_rise_c(1.0) == pytest.approx(55.0, abs=1e-9)
    assert model.ultimate_hotspot_gradient_c(1.0) == pytest.approx(25.0, abs=1e-9)


def test_steady_state_initialisation_at_rated_load() -> None:
    model = TransformerThermalModel("t1", CONFIG)
    model.initialize_steady_state(1.0, 30.0)

    assert model.top_oil_c == pytest.approx(30.0 + CONFIG.rated_top_oil_rise_c, abs=0.01)
    assert model.hot_spot_c == pytest.approx(
        30.0 + CONFIG.rated_top_oil_rise_c + CONFIG.rated_hotspot_grad_c, abs=0.01
    )


def test_long_integration_converges_to_analytic_steady_state() -> None:
    model = TransformerThermalModel("t1", CONFIG)
    model.initialize_steady_state(0.7, 30.0)

    state = model.step(1.0, 30.0, STEP_S)
    for _ in range(95):  # 24 h in total, i.e. 8 oil time constants
        state = model.step(1.0, 30.0, STEP_S)

    assert state.top_oil_c == pytest.approx(30.0 + CONFIG.rated_top_oil_rise_c, abs=0.01)
    assert state.hot_spot_c == pytest.approx(
        30.0 + CONFIG.rated_top_oil_rise_c + CONFIG.rated_hotspot_grad_c, abs=0.01
    )
    assert state.simulated_hours == pytest.approx(24.0)


def test_step_overload_rises_monotonically_and_escalates_regime() -> None:
    model = TransformerThermalModel("t1", CONFIG)
    model.initialize_steady_state(0.7, 25.0)

    regimes: list[ThermalRegime] = []
    previous_hot_spot = model.hot_spot_c
    for _ in range(96):
        state = model.step(1.35, 25.0, STEP_S)
        assert state.hot_spot_c >= previous_hot_spot - 1e-9
        previous_hot_spot = state.hot_spot_c
        regimes.append(state.thermal_regime)

    assert regimes[0] is ThermalRegime.NORMAL
    assert regimes[-1] is ThermalRegime.SHORT_TIME_EMERGENCY
    assert set(regimes) == set(ThermalRegime)
    severities = [REGIME_SEVERITY[regime] for regime in regimes]
    assert severities == sorted(severities)


def test_cooling_degradation_raises_steady_state_temperatures() -> None:
    healthy = TransformerThermalModel("healthy", C5791Config(cooling_efficiency_factor=1.0))
    degraded = TransformerThermalModel("degraded", C5791Config(cooling_efficiency_factor=0.65))

    for model in (healthy, degraded):
        model.initialize_steady_state(1.0, 30.0)
        for _ in range(96):
            model.step(1.0, 30.0, STEP_S)

    assert degraded.top_oil_c > healthy.top_oil_c
    assert degraded.hot_spot_c > healthy.hot_spot_c
    assert healthy.top_oil_c == pytest.approx(85.0, abs=0.01)
    assert degraded.top_oil_c == pytest.approx(30.0 + 55.0 / 0.65, abs=0.05)


def test_substepping_is_independent_of_outer_step_size() -> None:
    coarse = TransformerThermalModel("coarse", CONFIG)
    fine = TransformerThermalModel("fine", CONFIG)
    coarse.initialize_steady_state(0.7, 30.0)
    fine.initialize_steady_state(0.7, 30.0)

    coarse_state = coarse.step(1.3, 30.0, 900.0)
    fine_state = fine.step(1.3, 30.0, 30.0)
    for _ in range(29):
        fine_state = fine.step(1.3, 30.0, 30.0)

    assert coarse_state.hot_spot_c == pytest.approx(fine_state.hot_spot_c, abs=1e-9)
    assert coarse_state.cumulative_equivalent_aging_hours == pytest.approx(
        fine_state.cumulative_equivalent_aging_hours, abs=1e-9
    )


def test_headroom_and_rate_of_rise() -> None:
    model = TransformerThermalModel("t1", CONFIG)
    model.initialize_steady_state(0.5, 20.0)
    state = model.step(1.2, 20.0, STEP_S)

    assert state.thermal_headroom_c == pytest.approx(
        CONFIG.normal_hotspot_limit_c - state.hot_spot_c
    )
    assert state.rate_of_rise_c_per_min > 0.0
    assert state.hot_spot_c == pytest.approx(state.top_oil_c + state.hotspot_gradient_c)


def test_aging_accumulates_one_equivalent_hour_per_hour_at_reference() -> None:
    model = TransformerThermalModel("t1", CONFIG)
    model.initialize_steady_state(1.0, 30.0)
    state = model.step(1.0, 30.0, 3600.0)

    assert state.hot_spot_c == pytest.approx(110.0, abs=0.01)
    assert state.aging_acceleration_factor == pytest.approx(1.0, abs=1e-3)
    assert state.cumulative_equivalent_aging_hours == pytest.approx(1.0, abs=1e-3)
    assert state.interval_equivalent_aging_factor == pytest.approx(1.0, abs=1e-3)
    assert state.loss_of_life_fraction == pytest.approx(1.0 / 180000.0, rel=1e-6)


def test_rolling_window_prunes_old_intervals() -> None:
    config = C5791Config(feqa_window_hours=1.0)
    model = TransformerThermalModel("t1", config)
    model.initialize_steady_state(1.0, 30.0)
    for _ in range(5):
        model.step(1.0, 30.0, 3600.0)

    assert model.interval_equivalent_aging_factor == pytest.approx(1.0, abs=1e-3)
    assert model.cumulative_equivalent_aging_hours == pytest.approx(5.0, abs=1e-2)


def test_invalid_step_inputs_are_rejected() -> None:
    model = TransformerThermalModel("t1", CONFIG)
    with pytest.raises(ValueError, match="load factor"):
        model.step(-0.1, 30.0, STEP_S)
    with pytest.raises(ValueError, match="ambient"):
        model.step(1.0, math.nan, STEP_S)
    with pytest.raises(ValueError, match="dt_seconds"):
        model.step(1.0, 30.0, 0.0)


# --------------------------------------------------------------------------- #
# Coupling to OpenDSS
# --------------------------------------------------------------------------- #
def test_bank_steps_every_transformer_from_snapshot() -> None:
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    snapshot = engine.solve()

    bank = TransformerThermalBank.from_snapshot(snapshot, CONFIG, ambient_c=30.0)
    states = bank.step_from_snapshot(snapshot, 30.0, STEP_S)

    assert set(states) == set(snapshot.transformer_metrics)
    for name, state in states.items():
        assert state.transformer_name == name
        assert state.load_factor_k == snapshot.transformer_metrics[name].load_factor_k
        assert state.dt_seconds == STEP_S


def test_bank_rejects_mismatched_transformer_sets() -> None:
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    snapshot = engine.solve()

    bank = TransformerThermalBank(CONFIG, ["sub", "reg1"])
    with pytest.raises(KeyError, match="mismatch"):
        bank.step_from_snapshot(snapshot, 30.0, STEP_S)


def test_bank_initialisation_requires_every_transformer() -> None:
    bank = TransformerThermalBank(CONFIG, ["sub", "reg1"])
    with pytest.raises(KeyError, match="missing load factors"):
        bank.initialize_steady_state({"sub": 0.8}, 30.0)


def test_coupled_24_hour_diurnal_sweep_on_ieee13() -> None:
    """96 x 15-minute steps of load + PV + ambient driving the thermal bank."""
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    bank = TransformerThermalBank.from_snapshot(engine.solve(), CONFIG, ambient_c=24.0)

    for step in range(96):
        hour = step * STEP_S / 3600.0
        load_multiplier = 0.72 + 0.30 * math.sin((hour - 8.0) / 24.0 * 2.0 * math.pi)
        ambient_c = 24.0 + 9.0 * math.sin((hour - 9.0) / 24.0 * 2.0 * math.pi)
        daylight = 6.0 <= hour <= 18.0
        pv_factor = max(0.0, math.sin((hour - 6.0) / 12.0 * math.pi)) if daylight else 0.0

        engine.set_load_multiplier(load_multiplier)
        engine.set_pv_output("gridmind_pv_671", pv_factor * 250.0)
        engine.set_pv_output("gridmind_pv_675", pv_factor * 200.0)

        snapshot = engine.solve()
        assert snapshot.converged is True

        states = bank.step_from_snapshot(snapshot, ambient_c, STEP_S)
        for state in states.values():
            assert math.isfinite(state.top_oil_c)
            assert math.isfinite(state.hot_spot_c)
            assert math.isfinite(state.aging_acceleration_factor)
            assert state.top_oil_c > ambient_c
            assert state.top_oil_c < 200.0
            assert state.hot_spot_c >= state.top_oil_c
            assert state.hot_spot_c < 250.0
            assert state.cumulative_equivalent_aging_hours > 0.0

    final = bank.model_for("sub")
    assert final.simulated_hours == pytest.approx(24.0)
    assert final.cumulative_equivalent_aging_hours > 0.0
