"""Pillar 4 unit tests for Module 4 monitoring, WLS observability and audit."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from gridmind.edge_runtime import OnnxPluginHost, load_ecrio_adapter_config
from gridmind.modules.state_estimation import (
    GridConstraintAuditor,
    GridMonitoringService,
    ThreePhaseNetworkModel,
    ThreePhaseWLSEstimator,
    compute_vuf_and_sequence,
    load_state_estimation_config,
    train_and_export_grid_anomaly_detector,
)
from gridmind.schemas import (
    GRID_ANOMALY_CLASSES,
    GRID_ANOMALY_FEATURE_NAMES,
    BusObservabilityEntry,
    FeederObservabilityMap,
    StateEstimateResult,
    TelemetryFrame,
)
from gridmind.simulation import (
    OpenDSSEngine,
    TransformerThermalBank,
    load_c5791_config,
)
from gridmind.simulation.virtual_sensors import SensorConfig, VirtualSensorEmulator

ROOT = Path(__file__).resolve().parents[2]
IEEE13_CONFIG = ROOT / "configs" / "feeder_ieee13.yaml"
IEEE123_CONFIG = ROOT / "configs" / "feeder_ieee123.yaml"
EST_CONFIG = load_state_estimation_config(ROOT / "configs" / "state_estimation.yaml")
THERMAL_CONFIG = load_c5791_config(ROOT / "configs" / "transformer_c5791.yaml")
TIMESTAMP = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _setup(feeder_config: Path = IEEE13_CONFIG):
    engine = OpenDSSEngine.from_yaml(feeder_config, project_root=ROOT)
    engine.load()
    snapshot = engine.solve(advance_step=False)
    network = ThreePhaseNetworkModel(engine, snapshot)
    bank = TransformerThermalBank(THERMAL_CONFIG, engine.transformer_names)
    estimator = ThreePhaseWLSEstimator(network, EST_CONFIG)
    auditor = GridConstraintAuditor(network, EST_CONFIG)
    return engine, snapshot, network, bank, estimator, auditor


def _emulate(
    engine: OpenDSSEngine,
    bank: TransformerThermalBank,
    snapshot,
    *,
    seed: int = 42,
    fraction: float = 0.30,
    noise: float = 0.01,
    drift: dict[str, float] | None = None,
) -> TelemetryFrame:
    emulator = VirtualSensorEmulator(
        SensorConfig(
            seed=seed,
            ami_observability_ratio=fraction,
            voltage_noise_std_pu=noise,
            drift_sensors=drift or {},
        ),
        substation_bus=engine.source_bus,
    )
    thermal_states = bank.step_from_snapshot(snapshot, 30.0, 900.0)
    return emulator.emulate(
        snapshot=snapshot,
        thermal_states=thermal_states,
        timestamp_utc=TIMESTAMP,
        dt_seconds=900.0,
        ambient_temp_c=30.0,
        bess_soc_pct={},
        bess_power_kw={},
        pv_outputs_kw={},
        meter_loads_kw=engine.get_load_kw_by_name(),
    )


def test_multisource_weighting_and_full_observability_map() -> None:
    engine, snapshot, network, bank, estimator, _auditor = _setup()
    frame = _emulate(engine, bank, snapshot, fraction=0.30)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
    observability = result.observability_map
    assert observability is not None
    assert observability.total_buses == len(network.buses)
    assert (
        observability.direct_sensor_buses + observability.pseudo_estimated_buses
        == observability.total_buses
    )
    assert observability.direct_observability_pct == pytest.approx(
        100.0 * observability.direct_sensor_buses / observability.total_buses
    )
    counts = observability.source_counts
    assert counts.substation_count > 0
    assert counts.transformer_count > 0
    assert counts.smart_meter_count > 0
    assert counts.pseudo_count > 0
    assert counts.total == network.node_count
    assert (
        observability.mean_posterior_sigma_direct_pu
        < observability.mean_posterior_sigma_pseudo_pu
    )
    assert observability.chi_square_threshold > 0.0
    assert observability.degrees_of_freedom >= 1
    assert observability.chi_square_passed is True
    for bus in observability.buses:
        assert bus.posterior_sigma_pu >= 0.0
        assert set(bus.estimated_v_pu) <= {"A", "B", "C"}
        assert set(bus.phases_present) <= {"A", "B", "C"}
        assert bus.ansi_status in {"NORMAL", "RANGE_A_WARN", "RANGE_B_VIOLATION"}
        if bus.observability_tier == "PSEUDO_ESTIMATED":
            assert bus.sensor_source == "PSEUDO_MEASUREMENT"
        else:
            assert bus.sensor_source in {
                "SUBSTATION_SCADA",
                "TRANSFORMER_MONITOR",
                "SMART_METER_AMI",
            }
    assert result.source_counts == counts
    assert StateEstimateResult.model_validate_json(result.model_dump_json()) == result


def test_unmetered_voltage_violation_reconstructed() -> None:
    engine, _snapshot, _network, bank, estimator, auditor = _setup()
    engine.set_load_multiplier(1.5)
    snapshot = engine.solve(advance_step=False)
    frame = _emulate(engine, bank, snapshot, fraction=0.30, noise=0.01)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
    assert result.observability_map is not None
    unmetered_low = [
        bus
        for bus in result.observability_map.buses
        if bus.observability_tier == "PSEUDO_ESTIMATED"
        and min(bus.estimated_v_pu.values()) < 0.95
    ]
    assert unmetered_low, "test requires at least one blind bus below 0.95 p.u."
    audit = auditor.audit(result, frame, snapshot=snapshot)
    assert audit.total_voltage_violations >= 1
    assert audit.unmetered_voltage_violations_caught >= 1
    assert any(
        item.observability_tier == "PSEUDO_ESTIMATED"
        for item in audit.voltage_violations
    )


def test_phase_unbalance_ranking_and_balanced_baseline() -> None:
    balanced_vuf, balanced_seq = compute_vuf_and_sequence(
        {1: 1.0, 2: 1.0, 3: 1.0},
        {1: 0.0, 2: -120.0, 3: 120.0},
    )
    assert balanced_vuf == pytest.approx(0.0, abs=1e-9)
    assert balanced_seq == pytest.approx(0.0, abs=1e-9)
    imbalanced_vuf, imbalanced_seq = compute_vuf_and_sequence(
        {1: 1.0, 2: 1.0, 3: 0.86},
        {1: 0.0, 2: -120.0, 3: 120.0},
    )
    assert imbalanced_vuf > 3.0
    assert imbalanced_seq > 0.03

    engine, snapshot, network, _bank, _estimator, auditor = _setup()
    base_bank = TransformerThermalBank(THERMAL_CONFIG, engine.transformer_names)
    base_frame = _emulate(engine, base_bank, snapshot, fraction=1.0)
    assert network.node_count == 41
    buses = (
        BusObservabilityEntry(
            bus_id="balanced_bus",
            phases_present=["A", "B", "C"],
            observability_tier="DIRECT_SENSOR",
            sensor_source="SMART_METER_AMI",
            estimated_v_pu={"A": 1.0, "B": 1.0, "C": 1.0},
            posterior_sigma_pu=0.002,
            ansi_status="NORMAL",
            vuf_pct=0.0,
            v2_v1_ratio=0.0,
        ),
        BusObservabilityEntry(
            bus_id="unbalanced_bus",
            phases_present=["A", "B", "C"],
            observability_tier="DIRECT_SENSOR",
            sensor_source="SMART_METER_AMI",
            estimated_v_pu={"A": 1.0, "B": 1.0, "C": 0.86},
            posterior_sigma_pu=0.002,
            ansi_status="NORMAL",
            vuf_pct=imbalanced_vuf,
            v2_v1_ratio=imbalanced_seq,
        ),
    )
    observability = FeederObservabilityMap(
        feeder_id="ieee13",
        sim_step=0,
        timestamp_utc=TIMESTAMP,
        total_buses=2,
        direct_sensor_buses=2,
        pseudo_estimated_buses=0,
        direct_observability_pct=100.0,
        buses=buses,
    )
    synthetic = StateEstimateResult(
        timestamp_utc=TIMESTAMP,
        sim_step=0,
        feeder_id="ieee13",
        converged=True,
        estimated_voltages_pu={
            "balanced_bus": {1: 1.0, 2: 1.0, 3: 1.0},
            "unbalanced_bus": {1: 1.0, 2: 1.0, 3: 0.86},
        },
        estimated_angles_deg={
            "balanced_bus": {1: 0.0, 2: -120.0, 3: 120.0},
            "unbalanced_bus": {1: 0.0, 2: -120.0, 3: 120.0},
        },
        max_normalized_residual=0.5,
        observability_pct=100.0,
        solve_time_ms=0.1,
        observability_map=observability,
    )
    audit = auditor.audit(synthetic, base_frame, snapshot=snapshot)
    assert audit.top_unbalanced_buses
    assert audit.top_unbalanced_buses[0].bus_id == "unbalanced_bus"
    assert audit.top_unbalanced_buses[0].exceeds_critical is True
    assert audit.phase_imbalance_hotspots
    assert any(
        item.bus_id == "unbalanced_bus" and item.severity == "CRITICAL"
        for item in audit.phase_imbalance_hotspots
    )


def test_reverse_power_flow_detection_high_der_and_nominal_zero() -> None:
    engine, snapshot, _network, bank, estimator, auditor = _setup()
    nominal_frame = _emulate(engine, bank, snapshot, fraction=1.0, noise=0.004)
    nominal_estimate = estimator.estimate(
        nominal_frame, ground_truth_voltages=snapshot.bus_voltages_pu
    )
    nominal_audit = auditor.audit(
        nominal_estimate, nominal_frame, snapshot=snapshot
    )
    assert nominal_audit.reverse_power_flow_branches == ()
    assert nominal_audit.max_reverse_flow_kw == 0.0

    engine.set_load_multiplier(0.01)
    for unit in engine.config.pv_units:
        engine.set_pv_output(unit.name, unit.rated_kw)
    reverse_snapshot = engine.solve(advance_step=False)
    reverse_frame = _emulate(
        engine, bank, reverse_snapshot, fraction=1.0, noise=0.004
    )
    reverse_estimate = estimator.estimate(
        reverse_frame, ground_truth_voltages=reverse_snapshot.bus_voltages_pu
    )
    reverse_audit = auditor.audit(
        reverse_estimate, reverse_frame, snapshot=reverse_snapshot
    )
    assert reverse_audit.reverse_power_flow_branches
    top = reverse_audit.reverse_power_flow_branches[0]
    assert top.p_reverse_kw > 5.0
    assert top.p_from_to_kw < -5.0
    assert reverse_audit.max_reverse_flow_kw >= top.p_reverse_kw
    assert top.from_bus and top.to_bus


def test_loading_constraint_thresholds_normal_emerging_overload() -> None:
    engine, snapshot, network, bank, estimator, auditor = _setup()
    frame = _emulate(engine, bank, snapshot, fraction=1.0, noise=0.004)
    estimate = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
    base_audit = auditor.audit(estimate, frame, snapshot=snapshot)
    # IEEE 13 base line 650632 is loaded above 100 % in OpenDSS; lightly loaded
    # synthetic elements are verified below via explicit line/transformer records.
    assert base_audit.max_loading_pct > 0.0
    assert any(
        item.status == "OVERLOAD" for item in base_audit.emerging_constraints
    )
    transformer_id = next(iter(frame.transformers))
    reading = frame.transformers[transformer_id]
    emerging_reading = reading.model_copy(
        update={
            "load_factor_k": 0.88,
            "load_kva": reading.rated_kva * 0.88,
        }
    )
    emerging_transformers = dict(frame.transformers)
    emerging_transformers[transformer_id] = emerging_reading
    emerging_frame = frame.model_copy(
        update={"transformers": emerging_transformers}
    )
    emerging_audit = auditor.audit(estimate, emerging_frame, snapshot=snapshot)
    matching = [
        item
        for item in emerging_audit.emerging_constraints
        if item.element_id == transformer_id
    ]
    assert matching and matching[0].status == "EMERGING_CONSTRAINT"
    overload_reading = reading.model_copy(
        update={
            "load_factor_k": 1.05,
            "load_kva": reading.rated_kva * 1.05,
        }
    )
    overload_transformers = dict(frame.transformers)
    overload_transformers[transformer_id] = overload_reading
    overload_frame = frame.model_copy(
        update={"transformers": overload_transformers}
    )
    overload_audit = auditor.audit(estimate, overload_frame, snapshot=snapshot)
    overload_matching = [
        item
        for item in overload_audit.emerging_constraints
        if item.element_id == transformer_id
    ]
    assert overload_matching and overload_matching[0].status == "OVERLOAD"

    line_edge = next(
        edge for edge in network.line_edges if edge.norm_amps > 0.0
    )
    short_name = line_edge.element_name.split(".", 1)[-1]
    if short_name in frame.branch_currents_a:
        line_key = short_name
    else:
        line_key = next(iter(frame.branch_currents_a))
        matched = next(
            edge
            for edge in network.line_edges
            if edge.element_name.lower().endswith(line_key.lower())
        )
        line_edge = matched
    branch_currents = dict(frame.branch_currents_a)
    branch_currents[line_key] = [
        line_edge.norm_amps * 0.90 for _ in line_edge.phases
    ]
    line_frame = frame.model_copy(update={"branch_currents_a": branch_currents})
    line_audit = auditor.audit(estimate, line_frame, snapshot=snapshot)
    line_records = [
        item
        for item in line_audit.emerging_constraints
        if item.element_id == line_edge.element_name and item.loading_pct == pytest.approx(90.0)
    ]
    assert line_records and line_records[0].status == "EMERGING_CONSTRAINT"


def test_topology_mismatch_vs_single_sensor_bias_separation() -> None:
    engine, snapshot, network, bank, estimator, auditor = _setup()
    service = GridMonitoringService(
        network, EST_CONFIG, OnnxPluginHost(require_checksum=True), project_root=ROOT
    )
    biased_frame = _emulate(
        engine,
        bank,
        snapshot,
        fraction=1.0,
        noise=0.004,
        drift={"632": 0.10},
    )
    bias_estimate = estimator.estimate(
        biased_frame, ground_truth_voltages=snapshot.bus_voltages_pu
    )
    assert "632" in bias_estimate.bad_data_flags
    assert bias_estimate.max_normalized_residual > 3.5
    bias_audit = auditor.audit(bias_estimate, biased_frame, snapshot=snapshot)
    assert bias_audit.topology_consistent is True
    assert bias_audit.topology_candidates == ()
    assert bias_audit.bad_data_candidates
    assert bias_audit.bad_data_candidates[0].bus_id == "632"
    assert bias_audit.bad_data_candidates[0].is_bad_data is True
    enriched_bias, _audit, bias_class = service.evaluate(
        biased_frame, bias_estimate, snapshot=snapshot
    )
    assert bias_class.mode == "SENSOR_BAD_DATA_OR_BIAS"
    assert enriched_bias.anomaly_classification is not None

    # Physical switch opens while SCADA/topology still assumes CLOSED.
    engine.set_switch_state("Line.671692", False)
    open_snapshot = engine.solve(advance_step=False)
    open_frame = _emulate(
        engine, bank, open_snapshot, fraction=1.0, noise=0.004
    ).model_copy(update={"switch_states": dict(snapshot.switch_states)})
    open_network_estimator = ThreePhaseWLSEstimator(network, EST_CONFIG)
    open_estimate = open_network_estimator.estimate(
        open_frame, ground_truth_voltages=open_snapshot.bus_voltages_pu
    )
    open_audit = auditor.audit(
        open_estimate, open_frame, snapshot=open_snapshot
    )
    assert open_audit.topology_consistent is False
    assert open_audit.topology_candidates
    top_candidate = open_audit.topology_candidates[0]
    assert top_candidate.switch_id == "Line.671692"
    assert top_candidate.assumed_state == "CLOSED"
    assert top_candidate.inferred_state == "OPEN"
    assert top_candidate.confidence >= EST_CONFIG.topology_confidence_threshold
    _enriched_open, _open_audit, open_class = service.evaluate(
        open_frame, open_estimate, snapshot=open_snapshot
    )
    assert open_class.mode == "TOPOLOGY_MISMATCH"


def test_seventh_onnx_plugin_contract_registry_and_gates() -> None:
    config = load_ecrio_adapter_config(ROOT / "configs" / "ecrio_adapter.yaml")
    assert len(config.default_plugins) == 8
    assert "grid_anomaly_detector" in {item.name for item in config.default_plugins}
    manifest_path = ROOT / "data" / "models" / "grid_anomaly_detector.manifest.json"
    model_path = ROOT / "data" / "models" / "grid_anomaly_detector.onnx"
    assert manifest_path.is_file() and model_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["plugin_id"] == "grid_anomaly_detector"
    assert manifest["module_owner"] == "state_estimation"
    assert manifest["inputs"][0]["shape"] == [None, 14]
    assert manifest["inputs"][0]["feature_names"] == list(GRID_ANOMALY_FEATURE_NAMES)
    probability_spec = next(
        item for item in manifest["outputs"] if item["shape"] == [None, 5]
    )
    assert probability_spec["dtype"] == "float32"
    assert manifest["metadata"]["holdout_macro_f1"] >= 0.96
    assert manifest["metadata"]["holdout_min_class_recall"] >= 0.94
    assert manifest["metadata"]["max_onnx_parity_abs_diff"] < 1e-4
    digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
    assert manifest["sha256"] == digest
    host = OnnxPluginHost(require_checksum=True)
    loaded = host.load_plugin(manifest_path)
    assert loaded.plugin_id == "grid_anomaly_detector"
    features = np.ones((8, 14), dtype=np.float32)
    output = host.infer("grid_anomaly_detector", {"features": features})
    probabilities = output.outputs["probabilities"]
    assert probabilities.shape == (8, 5)
    assert probabilities.dtype == np.float32
    assert np.allclose(probabilities.sum(axis=1), 1.0, atol=1e-4)
    assert len(GRID_ANOMALY_CLASSES) == 5


def test_grid_anomaly_training_reproducible_and_meets_quality_gates(
    tmp_path: Path,
) -> None:
    metrics = train_and_export_grid_anomaly_detector(
        tmp_path / "models",
        seed=20260401,
        samples_per_class=600,
    )
    assert metrics.macro_f1 >= 0.96
    assert metrics.min_class_recall >= 0.94
    assert metrics.onnx_parity_max_abs_diff < 1e-4
    assert metrics.p50_latency_ms < 1.0
    assert metrics.p95_latency_ms < 2.0
    assert metrics.n_train + metrics.n_test == 3000
    assert metrics.healthy_calibration_vectors >= 4
    manifest = json.loads(metrics.manifest_path.read_text(encoding="utf-8"))
    assert manifest["plugin_id"] == "grid_anomaly_detector"
    assert set(metrics.per_class_recall) == set(GRID_ANOMALY_CLASSES)


@pytest.mark.parametrize(
    "feeder_config", [IEEE13_CONFIG, IEEE123_CONFIG], ids=["ieee13", "ieee123"]
)
@pytest.mark.parametrize("fraction,noise", [(0.30, 0.004), (1.0, 0.004)])
def test_clean_nominal_states_zero_false_positive_anomalies(
    feeder_config: Path, fraction: float, noise: float
) -> None:
    engine, snapshot, network, bank, estimator, _auditor = _setup(feeder_config)
    frame = _emulate(
        engine, bank, snapshot, fraction=fraction, noise=noise
    )
    estimate = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
    service = GridMonitoringService(
        network, EST_CONFIG, OnnxPluginHost(require_checksum=True), project_root=ROOT
    )
    enriched, audit, classification = service.evaluate(
        frame, estimate, snapshot=snapshot
    )
    assert audit.topology_consistent is True
    assert audit.chi_square_ratio <= 1.0
    assert audit.max_lnr <= EST_CONFIG.bad_data_threshold
    assert audit.reverse_power_flow_branches == ()
    assert classification.mode == "NORMAL_STATE"
    assert enriched.anomaly_classification is not None
    assert enriched.anomaly_classification.mode == "NORMAL_STATE"
