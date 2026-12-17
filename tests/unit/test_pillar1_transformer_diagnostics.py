"""Pillar 1 unit verification - IEEE C57.91 aging, forecast, 3-phase unbalance,
5-mode ONNX fault diagnosis, Health Index and sensor-fault guardrails.
"""

from __future__ import annotations

import hashlib
import itertools
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import opendssdirect as dss
import pytest
from sklearn.model_selection import train_test_split

from gridmind.edge_runtime import DecisionFusionEngine, OnnxPluginHost
from gridmind.modules.transformer_intel import (
    FAULT_MODE_FEATURE_NAMES,
    HealthIndexBreakdown,
    TransformerIntelligenceMonitor,
    generate_fault_mode_dataset,
    load_transformer_intel_config,
    train_and_export_transformer_fault_mode,
)
from gridmind.schemas import (
    RiskLevel,
    TelemetryFrame,
    TransformerFaultMode,
    TransformerRiskEvent,
    TransformerSensorReading,
)
from gridmind.simulation import (
    NORMAL_INSULATION_LIFE_HOURS,
    OpenDSSEngine,
    TransformerThermalModel,
    aging_acceleration_factor,
    load_c5791_config,
)

ROOT = Path(__file__).resolve().parents[2]
THERMAL_CONFIG_PATH = ROOT / "configs" / "transformer_c5791.yaml"
INTEL_CONFIG_PATH = ROOT / "configs" / "transformer_intel.yaml"
FAULT_MANIFEST = ROOT / "data" / "models" / "transformer_fault_mode.manifest.json"
FAULT_MODEL = ROOT / "data" / "models" / "transformer_fault_mode.onnx"
IEEE13_CONFIG = ROOT / "configs" / "feeder_ieee13.yaml"
IEEE123_CONFIG = ROOT / "configs" / "feeder_ieee123.yaml"
START = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)


def _monitor() -> TransformerIntelligenceMonitor:
    host = OnnxPluginHost(require_checksum=True)
    return TransformerIntelligenceMonitor(
        host,
        load_c5791_config(THERMAL_CONFIG_PATH),
        load_transformer_intel_config(INTEL_CONFIG_PATH),
        project_root=ROOT,
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _reading(
    *,
    asset_id: str = "sub",
    load_factor_k: float,
    ambient_c: float,
    top_oil_c: float,
    hot_spot_c: float,
    rated_kva: float = 5000.0,
    unbalance_pct: float = 5.0,
    neg_seq_ratio: float = 0.05,
    faa: float | None = None,
) -> TransformerSensorReading:
    config = load_c5791_config(THERMAL_CONFIG_PATH)
    aging = (
        float(faa)
        if faa is not None
        else aging_acceleration_factor(hot_spot_c, config)
    )
    return TransformerSensorReading(
        asset_id=asset_id,
        load_kva=load_factor_k * rated_kva,
        rated_kva=rated_kva,
        load_factor_k=load_factor_k,
        phase_currents_a=[100.0, 100.0, 100.0],
        phase_unbalance_pct=unbalance_pct,
        neg_seq_ratio=neg_seq_ratio,
        neutral_current_a=0.0,
        ambient_temp_c=ambient_c,
        top_oil_temp_c=top_oil_c,
        hot_spot_temp_c=hot_spot_c,
        aging_factor_faa=aging,
    )


def _frame(reading: TransformerSensorReading, *, step: int = 0) -> TelemetryFrame:
    return TelemetryFrame(
        frame_id=f"pillar1-step-{step:05d}",
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        dt_seconds=900.0,
        feeder_id="ieee13",
        substation_p_kw=reading.load_kva * 0.9,
        substation_q_kvar=0.0,
        technical_losses_kw=10.0,
        bus_measurements={},
        branch_currents_a={},
        transformers={reading.asset_id: reading},
        smart_meters={},
        pv_outputs_kw={},
        bess_soc_pct={},
        bess_power_kw={},
        switch_states={},
        ambient_temp_c=reading.ambient_temp_c,
        sensor_observability_pct=0.0,
    )


# --------------------------------------------------------------------------- #
# IEEE C57.91 Clause 5 cumulative aging
# --------------------------------------------------------------------------- #
def test_clause5_aging_at_110c_for_24h_matches_ieee_reference() -> None:
    config = load_c5791_config(THERMAL_CONFIG_PATH)
    assert NORMAL_INSULATION_LIFE_HOURS == 180_000.0
    assert config.normal_life_hours == 180_000.0
    model = TransformerThermalModel("sub", config)
    model.initialize_steady_state(1.0, 30.0)
    state = model.step(1.0, 30.0, 900.0)
    for _ in range(95):
        state = model.step(1.0, 30.0, 900.0)

    assert state.hot_spot_c == pytest.approx(110.0, abs=0.01)
    assert state.interval_equivalent_aging_factor == pytest.approx(1.0, abs=0.001)
    assert model.equivalent_aging_factor == pytest.approx(1.0, abs=0.001)
    assert state.cumulative_equivalent_aging_hours == pytest.approx(24.0, abs=0.01)
    assert state.loss_of_life_fraction == pytest.approx(24.0 / 180_000.0, rel=1e-4)
    assert state.loss_of_life_pct == pytest.approx(
        (24.0 / 180_000.0) * 100.0, abs=1e-5
    )


def test_clause5_aging_at_140c_for_24h_matches_ieee_reference() -> None:
    config = load_c5791_config(THERMAL_CONFIG_PATH)
    model = TransformerThermalModel("sub", config)
    model.initialize_steady_state(1.0, 60.0)
    state = model.step(1.0, 60.0, 900.0)
    for _ in range(95):
        state = model.step(1.0, 60.0, 900.0)

    assert state.hot_spot_c == pytest.approx(140.0, abs=0.01)
    assert state.interval_equivalent_aging_factor == pytest.approx(17.1995, abs=0.05)
    assert state.loss_of_life_pct == pytest.approx(0.2293, abs=0.005)
    assert state.loss_of_life_pct == pytest.approx(
        state.interval_equivalent_aging_factor * 24.0 / 180_000.0 * 100.0,
        rel=1e-3,
    )


# --------------------------------------------------------------------------- #
# 2-hour forward thermal forecast
# --------------------------------------------------------------------------- #
def test_two_hour_forecast_rises_crosses_120_and_does_not_mutate_state() -> None:
    config = load_c5791_config(THERMAL_CONFIG_PATH)
    model = TransformerThermalModel("sub", config)
    model.initialize_steady_state(0.8, 30.0)
    model.step(0.8, 30.0, 900.0)
    before = (
        model.top_oil_c,
        model.hotspot_gradient_c,
        model.hot_spot_c,
        model.cumulative_equivalent_aging_hours,
        model.simulated_hours,
        model.interval_equivalent_aging_factor,
    )

    forecast = model.forecast_thermal_trajectory(
        top_oil_c=model.top_oil_c,
        hot_spot_c=model.hot_spot_c,
        ambient_c=30.0,
        load_factor_k=1.35,
        cooling_efficiency=1.0,
        horizon_steps=8,
        step_minutes=15.0,
    )

    assert len(forecast.projected_hotspot_c) == 8
    assert all(
        later > earlier
        for earlier, later in itertools.pairwise(forecast.projected_hotspot_c)
    )
    assert forecast.predicted_hotspot_60m_c == pytest.approx(
        forecast.projected_hotspot_c[3]
    )
    assert forecast.predicted_hotspot_120m_c == pytest.approx(
        forecast.projected_hotspot_c[7]
    )
    assert forecast.estimated_minutes_to_120c is not None
    assert 0.0 < forecast.estimated_minutes_to_120c < 120.0
    assert forecast.estimated_minutes_to_140c is None

    after = (
        model.top_oil_c,
        model.hotspot_gradient_c,
        model.hot_spot_c,
        model.cumulative_equivalent_aging_hours,
        model.simulated_hours,
        model.interval_equivalent_aging_factor,
    )
    assert after == before


def test_two_hour_forecast_boundaries_and_validation() -> None:
    config = load_c5791_config(THERMAL_CONFIG_PATH)
    model = TransformerThermalModel("sub", config)
    model.initialize_steady_state(0.4, 20.0)
    model.step(0.4, 20.0, 900.0)
    low = model.forecast_thermal_trajectory(
        model.top_oil_c, model.hot_spot_c, 20.0, 0.4, 1.0
    )
    assert low.estimated_minutes_to_120c is None
    assert low.estimated_minutes_to_140c is None

    already_hot = model.forecast_thermal_trajectory(
        95.0, 122.0, 30.0, 1.0, 1.0
    )
    assert already_hot.estimated_minutes_to_120c == 0.0
    hot_enough = model.forecast_thermal_trajectory(110.0, 145.0, 30.0, 1.5, 1.0)
    assert hot_enough.estimated_minutes_to_140c == 0.0

    with pytest.raises(ValueError, match="cooling_efficiency"):
        model.forecast_thermal_trajectory(60.0, 80.0, 30.0, 1.0, 0.2)
    with pytest.raises(ValueError, match="horizon_steps"):
        model.forecast_thermal_trajectory(60.0, 80.0, 30.0, 1.0, 1.0, horizon_steps=0)


# --------------------------------------------------------------------------- #
# Three-phase current unbalance extraction
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("config_path", "transformer_name", "bus", "kv"),
    [
        (IEEE13_CONFIG, "sub", "671", 4.16),
        (IEEE123_CONFIG, "reg1a", "60", 4.16),
    ],
)
def test_three_phase_unbalance_balanced_vs_severe(
    config_path: Path, transformer_name: str, bus: str, kv: float
) -> None:
    engine = OpenDSSEngine.from_yaml(config_path)
    engine.load()
    for index in range(1, dss.Loads.Count() + 1):
        dss.Loads.Idx(index)
        dss.Loads.kW(0.0)
        dss.Loads.kvar(0.0)
    for index in range(1, dss.Capacitors.Count() + 1):
        dss.Capacitors.Idx(index)
        dss.CktElement.Enabled(False)

    dss.Text.Command(
        f"New Load.pillar1_balanced Bus1={bus}.1.2.3 Phases=3 kV={kv} "
        "kW=600 kvar=180 Model=1"
    )
    balanced = engine.solve().transformer_metrics[transformer_name]
    assert balanced.phase_unbalance_pct < 1.0
    assert balanced.neg_seq_ratio < 0.02

    dss.Text.Command("Disable Load.pillar1_balanced")
    dss.Text.Command(
        f"New Load.pillar1_unbalanced Bus1={bus}.1 Phases=1 kV={kv} "
        "kW=3000 kvar=750 Model=1"
    )
    severe = engine.solve().transformer_metrics[transformer_name]
    assert severe.phase_unbalance_pct > 15.0
    assert severe.neg_seq_ratio > 0.30
    assert severe.neutral_current_a >= 0.0


def test_single_phase_transformer_reports_zero_unbalance_fields() -> None:
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    metrics = engine.solve().transformer_metrics["reg1"]
    assert metrics.phase_unbalance_pct == 0.0
    assert metrics.neg_seq_ratio == 0.0
    assert metrics.neutral_current_a == 0.0


# --------------------------------------------------------------------------- #
# Committed 5-mode ONNX fault classifier
# --------------------------------------------------------------------------- #
def test_committed_fault_mode_onnx_loads_verifies_and_meets_holdout_gates(
    tmp_path: Path,
) -> None:
    assert FAULT_MODEL.is_file() and FAULT_MANIFEST.is_file()
    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(FAULT_MANIFEST)
    assert manifest.plugin_id == "transformer_fault_mode"
    assert manifest.module_owner.value == "transformer_intel"
    assert manifest.inputs[0].shape == [None, len(FAULT_MODE_FEATURE_NAMES)]
    assert manifest.inputs[0].feature_names == list(FAULT_MODE_FEATURE_NAMES)
    assert manifest.outputs[1].shape == [None, len(TransformerFaultMode)]
    assert manifest.sha256 == _sha256(FAULT_MODEL)
    assert manifest.sha256 in manifest.model_dump_json()

    dataset = generate_fault_mode_dataset(seed=42, samples_per_class=500)
    assert dataset.features.shape == (2500, len(FAULT_MODE_FEATURE_NAMES))
    _train_x, test_x, _train_y, test_y = train_test_split(
        dataset.features,
        dataset.labels,
        test_size=0.2,
        random_state=42,
        stratify=dataset.labels,
    )
    result = host.infer("transformer_fault_mode", {"features": test_x.astype(np.float32)})
    probabilities = np.asarray(result.outputs["probabilities"], dtype=np.float64)
    assert probabilities.shape == (500, len(TransformerFaultMode))
    assert np.allclose(probabilities.sum(axis=1), 1.0, atol=1e-4)
    predicted = probabilities.argmax(axis=1)
    class_count = len(TransformerFaultMode)
    confusion = np.zeros((class_count, class_count), dtype=np.int64)
    for true_label, predicted_label in zip(test_y, predicted, strict=True):
        confusion[int(true_label), int(predicted_label)] += 1
    recalls: list[float] = []
    f1_scores: list[float] = []
    for index in range(class_count):
        tp = float(confusion[index, index])
        actual = float(confusion[index, :].sum())
        predicted_total = float(confusion[:, index].sum())
        recall = tp / actual if actual else 0.0
        precision = tp / predicted_total if predicted_total else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        recalls.append(recall)
        f1_scores.append(f1)
    assert min(recalls) >= 0.90
    assert float(np.mean(f1_scores)) >= 0.94

    # Live export gate verifies sklearn <-> ONNX parity < 1e-4 on the full 2,500-row protocol.
    metrics = train_and_export_transformer_fault_mode(tmp_path, seed=42)
    assert metrics.n_train + metrics.n_test == 2500
    assert metrics.macro_f1 >= 0.94
    assert metrics.min_class_recall >= 0.90
    assert metrics.onnx_parity_max_abs_diff < 1e-4
    assert set(metrics.per_class_recall) == {mode.value for mode in TransformerFaultMode}

    # p95 inference latency through the verified host stays below 2 ms.
    sample = dataset.features[:256].astype(np.float32)
    latencies: list[float] = []
    for row in sample:
        inference = host.infer(
            "transformer_fault_mode", {"features": row.reshape(1, -1)}
        )
        latencies.append(inference.latency_ms)
    p50 = float(np.percentile(latencies, 50))
    p95 = float(np.percentile(latencies, 95))
    assert p50 >= 0.0
    assert p95 < 2.0
    assert host.get_metrics("transformer_fault_mode").error_count == 0


# --------------------------------------------------------------------------- #
# Composite Health Index & sensor-fault guardrail
# --------------------------------------------------------------------------- #
def test_health_index_degrades_monotonically_through_all_bands() -> None:
    monitor = _monitor()
    sweep: list[tuple[dict[str, float], str]] = [
        (
            {
                "hot_spot_c": 80.0,
                "thermal_residual_c": 0.0,
                "anomaly_score": 0.05,
                "phase_unbalance_pct": 5.0,
                "equivalent_aging_feqa": 1.0,
                "cumulative_lol_pct": 0.0,
            },
            "GOOD",
        ),
        (
            {
                "hot_spot_c": 95.0,
                "thermal_residual_c": 2.5,
                "anomaly_score": 0.30,
                "phase_unbalance_pct": 8.0,
                "equivalent_aging_feqa": 2.0,
                "cumulative_lol_pct": 0.01,
            },
            "FAIR",
        ),
        (
            {
                "hot_spot_c": 108.0,
                "thermal_residual_c": 6.0,
                "anomaly_score": 0.70,
                "phase_unbalance_pct": 16.0,
                "equivalent_aging_feqa": 5.0,
                "cumulative_lol_pct": 0.08,
            },
            "POOR",
        ),
        (
            {
                "hot_spot_c": 135.0,
                "thermal_residual_c": 15.0,
                "anomaly_score": 0.95,
                "phase_unbalance_pct": 25.0,
                "equivalent_aging_feqa": 20.0,
                "cumulative_lol_pct": 0.50,
            },
            "CRITICAL",
        ),
    ]
    results: list[HealthIndexBreakdown] = [
        monitor.compute_health_index(**kwargs) for kwargs, _band in sweep
    ]
    assert [item.health_band for item in results] == [band for _kwargs, band in sweep]
    assert all(
        0.0 <= later.health_index < earlier.health_index
        for earlier, later in itertools.pairwise(results)
    )
    for breakdown in results:
        assert breakdown.thermal_penalty >= 0.0
        assert breakdown.cooling_penalty >= 0.0
        assert breakdown.unbalance_penalty >= 0.0
        assert breakdown.aging_penalty >= 0.0
        assert math.isclose(
            breakdown.health_index,
            max(
                0.0,
                100.0
                - (
                    breakdown.thermal_penalty
                    + breakdown.cooling_penalty
                    + breakdown.unbalance_penalty
                    + breakdown.aging_penalty
                ),
            ),
            abs_tol=1e-6,
        )


def test_stuck_sensor_mode_guardrail_caps_risk_and_preserves_headroom() -> None:
    monitor = _monitor()
    config = load_c5791_config(THERMAL_CONFIG_PATH)
    reference = TransformerThermalModel("shadow", config)
    top_oil, gradient = reference.steady_state_c(0.6, 25.0)
    hot_spot = top_oil + gradient
    healthy = _reading(
        load_factor_k=0.6,
        ambient_c=25.0,
        top_oil_c=top_oil,
        hot_spot_c=hot_spot,
    )
    monitor.evaluate(_frame(healthy, step=0))

    # RTD is stuck at the earlier reading while feeder load climbs to rated.
    stuck = healthy.model_copy(
        update={
            "load_kva": 5000.0,
            "load_factor_k": 1.0,
        }
    )
    frame = _frame(stuck, step=1)
    event = monitor.evaluate_mapping(frame)["sub"]
    assert event.fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT
    assert event.risk_level is RiskLevel.ELEVATED
    assert event.recommended_headroom_kva > 0.0
    assert "RTD" in event.inspection_action or "PT100" in event.inspection_action

    # Defensive fusion guardrail also caps a corrupted CRITICAL sensor-fault event.
    corrupted = event.model_copy(update={"risk_level": RiskLevel.CRITICAL})
    snapshot = DecisionFusionEngine().evaluate(frame, transformer_risks=[corrupted])
    assert snapshot.safety_checks_passed is True
    assert len(snapshot.alerts) == 1
    alert = snapshot.alerts[0]
    assert alert.severity.value == "WARNING"
    assert alert.mobile_card.key_metrics["risk_level"] == "ELEVATED"
    assert alert.mobile_card.key_metrics["fault_mode"] == "SENSOR_FAULT_OR_DRIFT"
    assert any(
        "DO NOT shed load" in item
        for item in alert.mobile_card.inspection_checklist
    )
    assert any(
        "handheld IR" in item for item in alert.mobile_card.inspection_checklist
    )
    assert len(alert.glass_steps.steps) == 3
    assert all(len(step.short_instruction) <= 80 for step in alert.glass_steps.steps)


def test_transformer_event_schema_defaults_stay_backward_compatible() -> None:
    event = TransformerRiskEvent(
        timestamp_utc=START,
        sim_step=0,
        asset_id="sub",
        load_factor_k=0.8,
        top_oil_c=70.0,
        hot_spot_c=90.0,
        thermal_residual_c=1.0,
        rate_of_rise_c_per_min=0.1,
        aging_factor_faa=0.2,
        anomaly_score=0.1,
        risk_level=RiskLevel.NORMAL,
        recommended_headroom_kva=1000.0,
        inspection_action="Monitor",
        inference_latency_ms=0.1,
    )
    assert event.fault_mode is TransformerFaultMode.NORMAL
    assert event.health_index == 100.0
    assert event.health_band == "GOOD"
    assert event.cumulative_lol_pct == 0.0
    assert event.estimated_minutes_to_120c is None
    restored = TransformerRiskEvent.model_validate_json(event.model_dump_json())
    assert restored == event
