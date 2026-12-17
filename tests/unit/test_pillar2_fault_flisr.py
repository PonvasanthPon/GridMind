"""Pillar 2 unit verification - FLISR localization/audit, customer census,
protection pre-checks, 5th ONNX fault classifier and incident persistence guards.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from sklearn.model_selection import train_test_split

from gridmind.edge_runtime import OfflineEdgeStore, OnnxPluginHost
from gridmind.modules.fault_flisr import (
    FAULT_CLASSIFIER_FEATURE_NAMES,
    FAULT_CLASSIFIER_LABELS,
    FaultClassifier,
    FaultDetector,
    FlisrCoordinator,
    extract_fault_feature_vector,
    generate_fault_classifier_dataset,
    load_flisr_config,
    train_and_export_fault_classifier,
)
from gridmind.schemas import (
    FaultType,
    FlisrIncidentRecord,
    FlisrIncidentStatus,
)
from gridmind.simulation import OpenDSSEngine, TransformerThermalBank, load_c5791_config
from gridmind.simulation.virtual_sensors import SensorConfig, VirtualSensorEmulator

ROOT = Path(__file__).resolve().parents[2]
IEEE123_CONFIG = ROOT / "configs" / "feeder_ieee123.yaml"
FLISR_CONFIG = ROOT / "configs" / "flisr.yaml"
THERMAL_CONFIG = load_c5791_config(ROOT / "configs" / "transformer_c5791.yaml")
FAULT_MANIFEST = ROOT / "data" / "models" / "fault_classifier.manifest.json"
FAULT_MODEL = ROOT / "data" / "models" / "fault_classifier.onnx"
TIMESTAMP = datetime(2026, 12, 15, 6, 0, tzinfo=UTC)
DT_SECONDS = 900.0
AMBIENT_C = 25.0
FULL_VISIBILITY = SensorConfig(
    seed=1, ami_observability_ratio=1.0, voltage_noise_std_pu=0.004
)


@pytest.fixture(scope="module")
def flisr_config():
    return load_flisr_config(FLISR_CONFIG)


class _Harness:
    def __init__(self, config) -> None:
        self.config = config
        self.engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
        self.engine.load()
        for tie in config.tie_switches:
            self.engine.add_tie_switch(
                tie.name,
                tie.bus1,
                tie.bus2,
                phases=tie.phases,
                r_ohm=tie.r_ohm,
                x_ohm=tie.x_ohm,
            )
        base = self.engine.solve(advance_step=False)
        self.bank = TransformerThermalBank(THERMAL_CONFIG, self.engine.transformer_names)
        self.emulator = VirtualSensorEmulator(
            FULL_VISIBILITY, substation_bus=self.engine.source_bus
        )
        self.coordinator = FlisrCoordinator(self.engine, config, base_snapshot=base)

    def frame_for(self, bus: str, fault: str, r_ohm: float = 0.01):
        self.engine.reset()
        self.engine.clear_fault()
        self.engine.inject_fault(bus, fault, r_ohm=r_ohm)
        snapshot = self.engine.solve(advance_step=False)
        thermal = self.bank.step_from_snapshot(snapshot, AMBIENT_C, DT_SECONDS)
        frame = self.emulator.emulate(
            snapshot=snapshot,
            thermal_states=thermal,
            timestamp_utc=TIMESTAMP,
            dt_seconds=DT_SECONDS,
            ambient_temp_c=AMBIENT_C,
            bess_soc_pct={},
            bess_power_kw={},
            pv_outputs_kw={},
            meter_loads_kw=self.engine.get_load_kw_by_name(),
        )
        return snapshot, thermal, frame


# --------------------------------------------------------------------------- #
# Localization, customer impact, candidate audit and protection checks
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("bus", "fault", "expected_type", "expected_zone"),
    [
        ("60", "SLG", FaultType.SLG, "zone-02"),
        ("67", "3PH", FaultType.THREE_PHASE, "zone-04"),
    ],
)
def test_top3_faulted_segment_ranking_and_census(
    flisr_config,
    bus: str,
    fault: str,
    expected_type: FaultType,
    expected_zone: str,
) -> None:
    harness = _Harness(flisr_config)
    _snapshot, _thermal, frame = harness.frame_for(bus, fault)
    plan = harness.coordinator.process(frame)

    assert plan.fault_detected is True
    assert plan.fault_type is expected_type
    assert plan.suspected_section == expected_zone
    locations = plan.candidate_fault_locations
    assert 1 <= len(locations) <= 3
    assert all(item.zone_id == expected_zone for item in locations)
    confidences = [item.confidence for item in locations]
    assert confidences == sorted(confidences, reverse=True)
    assert sum(confidences) <= 1.0 + 1e-9
    assert locations[0].surge_ratio > 0.0
    assert locations[0].line_name.startswith("Line.")
    assert "surge" in locations[0].evidence.lower() or "fault bus" in locations[0].evidence.lower()

    customer = plan.customer_impact
    assert customer is not None
    assert customer.restored_customers > 0
    assert customer.estimated_saidi_minutes_saved > 0.0
    assert (
        customer.affected_customers
        == customer.restored_customers + customer.isolated_customers
    )
    assert 0 <= customer.critical_loads_restored <= customer.critical_loads_affected

    protection = plan.protection_safety
    assert protection is not None
    assert protection.fault_zone_fully_isolated is True
    assert protection.open_before_close_ordered is True
    assert protection.radiality_tree_verified is True
    assert protection.opendss_limits_verified is True
    assert protection.all_checks_passed is True
    ordered = sorted(plan.switching_sequence, key=lambda step: step.order)
    opened = [step.order for step in ordered if step.action == "OPEN"]
    closed = [step.order for step in ordered if step.action == "CLOSE"]
    assert opened and closed
    assert max(opened) < min(closed)


def test_zone02_customer_census_exact_values(flisr_config) -> None:
    harness = _Harness(flisr_config)
    _snapshot, _thermal, frame = harness.frame_for("60", "SLG")
    plan = harness.coordinator.process(frame)
    customer = plan.customer_impact
    assert customer is not None
    assert customer.affected_customers == 198
    assert customer.restored_customers == 142
    assert customer.isolated_customers == 56
    assert customer.critical_loads_affected == 3
    assert customer.critical_loads_restored == 2
    assert customer.estimated_saidi_minutes_saved == pytest.approx(
        customer.restored_customers
        * (customer.manual_restoration_assumed_min - customer.flisr_switching_assumed_min)
        / 349.0
    )


def test_candidate_tie_audit_includes_accepted_and_rejected_ties(flisr_config) -> None:
    harness = _Harness(flisr_config)
    _snapshot, _thermal, frame = harness.frame_for("60", "SLG")
    plan = harness.coordinator.process(frame)
    evaluations = {item.tie_switch_name: item for item in plan.candidate_plans_evaluated}
    assert len(evaluations) == 4
    assert {
        "Line.gridmind_tie_135_160",
        "Line.gridmind_tie_151_300",
        "Line.gridmind_tie_97_151",
        "Line.gridmind_tie_54_94",
    } <= set(evaluations)

    accepted = evaluations["Line.gridmind_tie_135_160"]
    assert accepted.selected is True
    assert accepted.isolation_passed is True
    assert accepted.radiality_passed is True
    assert accepted.powerflow_passed is True
    assert accepted.rejection_reason is None
    assert accepted.min_voltage_pu is not None
    assert accepted.min_voltage_pu >= 0.90
    assert accepted.max_loading_pct is not None
    assert accepted.max_loading_pct <= 120.0

    rejected = evaluations["Line.gridmind_tie_97_151"]
    assert rejected.selected is False
    assert rejected.isolation_passed is True
    assert rejected.radiality_passed is True
    assert rejected.powerflow_passed is False
    assert rejected.min_voltage_pu is not None
    assert rejected.min_voltage_pu < 0.90
    assert rejected.rejection_reason is not None
    assert "OpenDSS voltage violation" in rejected.rejection_reason
    assert "Vmin=" in rejected.rejection_reason
    assert "0.90 p.u." in rejected.rejection_reason

    single_phase = evaluations["Line.gridmind_tie_54_94"]
    assert single_phase.selected is False
    assert single_phase.isolation_passed is False
    assert single_phase.powerflow_passed is False
    assert single_phase.rejection_reason is not None
    assert "Single-phase tie fails 3-phase" in single_phase.rejection_reason


# --------------------------------------------------------------------------- #
# 5th ONNX plugin gates and multi-resistance classification
# --------------------------------------------------------------------------- #
def test_committed_fault_classifier_onnx_gates_and_export(tmp_path: Path) -> None:
    assert FAULT_MODEL.is_file() and FAULT_MANIFEST.is_file()
    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(FAULT_MANIFEST)
    assert manifest.plugin_id == "fault_classifier"
    assert manifest.module_owner.value == "fault_flisr"
    assert manifest.inputs[0].shape == [None, len(FAULT_CLASSIFIER_FEATURE_NAMES)]
    assert manifest.inputs[0].feature_names == list(FAULT_CLASSIFIER_FEATURE_NAMES)
    assert manifest.outputs[1].shape == [None, len(FAULT_CLASSIFIER_LABELS)]

    dataset = generate_fault_classifier_dataset(seed=42, samples_per_class=600)
    assert dataset.features.shape == (2400, len(FAULT_CLASSIFIER_FEATURE_NAMES))
    _train_x, test_x, _train_y, test_y = train_test_split(
        dataset.features,
        dataset.labels,
        test_size=0.2,
        random_state=42,
        stratify=dataset.labels,
    )
    result = host.infer("fault_classifier", {"features": test_x.astype(np.float32)})
    probabilities = np.asarray(result.outputs["probabilities"], dtype=np.float64)
    assert probabilities.shape == (480, len(FAULT_CLASSIFIER_LABELS))
    predicted = probabilities.argmax(axis=1)
    class_count = len(FAULT_CLASSIFIER_LABELS)
    confusion = np.zeros((class_count, class_count), dtype=np.int64)
    for true_label, predicted_label in zip(test_y, predicted, strict=True):
        confusion[int(true_label), int(predicted_label)] += 1
    recalls: list[float] = []
    f1_scores: list[float] = []
    for index in range(class_count):
        tp = float(confusion[index, index])
        support = float(confusion[index, :].sum())
        predicted_count = float(confusion[:, index].sum())
        recall = tp / support if support else 0.0
        precision = tp / predicted_count if predicted_count else 0.0
        recalls.append(recall)
        f1_scores.append(
            2 * precision * recall / (precision + recall)
            if (precision + recall)
            else 0.0
        )
    assert min(recalls) >= 0.94
    assert float(np.mean(f1_scores)) >= 0.96

    metrics = train_and_export_fault_classifier(tmp_path, seed=42)
    assert metrics.n_train + metrics.n_test == 2400
    assert metrics.macro_f1 >= 0.96
    assert metrics.min_class_recall >= 0.94
    assert metrics.onnx_parity_max_abs_diff < 1e-4

    latencies: list[float] = []
    for row in dataset.features[:256].astype(np.float32):
        inference = host.infer("fault_classifier", {"features": row.reshape(1, -1)})
        latencies.append(inference.latency_ms)
    assert float(np.percentile(latencies, 95)) < 2.0
    assert host.get_metrics("fault_classifier").error_count == 0


@pytest.mark.parametrize(
    ("bus", "fault", "expected_label"),
    [
        ("60", "SLG", "SLG"),
        ("67", "LL", "LL"),
        ("67", "3PH", "THREE_PHASE"),
    ],
)
def test_fault_classifier_multi_resistance_and_detector_fusion(
    flisr_config, bus: str, fault: str, expected_label: str
) -> None:
    host = OnnxPluginHost(require_checksum=True)
    classifier = FaultClassifier(host, FAULT_MANIFEST)
    engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
    engine.load()
    for tie in flisr_config.tie_switches:
        engine.add_tie_switch(
            tie.name,
            tie.bus1,
            tie.bus2,
            phases=tie.phases,
            r_ohm=tie.r_ohm,
            x_ohm=tie.x_ohm,
        )
    base = engine.solve(advance_step=False)
    detector = FaultDetector(
        flisr_config, base, plugin_host=host, project_root=ROOT
    )
    bank = TransformerThermalBank(THERMAL_CONFIG, engine.transformer_names)
    emulator = VirtualSensorEmulator(
        FULL_VISIBILITY, substation_bus=engine.source_bus
    )
    for resistance in (0.01, 5.0, 15.0):
        engine.reset()
        engine.clear_fault()
        engine.inject_fault(bus, fault, r_ohm=resistance)
        snapshot = engine.solve(advance_step=False)
        thermal = bank.step_from_snapshot(snapshot, AMBIENT_C, DT_SECONDS)
        frame = emulator.emulate(
            snapshot=snapshot,
            thermal_states=thermal,
            timestamp_utc=TIMESTAMP,
            dt_seconds=DT_SECONDS,
            ambient_temp_c=AMBIENT_C,
            bess_soc_pct={},
            bess_power_kw={},
            pv_outputs_kw={},
            meter_loads_kw=engine.get_load_kw_by_name(),
        )
        voltages = detector._voltage_map(frame, None)
        classifier_result = classifier.classify(frame, base, voltages=voltages)
        assert classifier_result.label == expected_label
        assert classifier_result.fault_confidence >= 0.60
        detection = detector.detect(frame)
        assert detection.fault_detected is True
        assert detection.fault_type.value == expected_label
        assert detection.onnx_fault_confidence is not None
        assert detection.onnx_fault_confidence == pytest.approx(
            classifier_result.fault_confidence
        )
        vector = extract_fault_feature_vector(frame, base, voltages=voltages)
        assert vector.shape == (1, len(FAULT_CLASSIFIER_FEATURE_NAMES))


# --------------------------------------------------------------------------- #
# Durable incident guardrails at the store layer
# --------------------------------------------------------------------------- #
def test_store_refuses_approval_when_protection_checks_failed(
    flisr_config, tmp_path: Path
) -> None:
    harness = _Harness(flisr_config)
    _snapshot, _thermal, frame = harness.frame_for("60", "SLG")
    plan = harness.coordinator.process(frame)
    unsafe_safety = plan.protection_safety.model_copy(
        update={
            "opendss_limits_verified": False,
            "all_checks_passed": False,
        }
    )
    unsafe_plan = plan.model_copy(
        update={
            "radiality_verified": False,
            "protection_safety": unsafe_safety,
        }
    )
    record = FlisrIncidentRecord(
        incident_id="pillar2-unsafe-incident",
        feeder_id=frame.feeder_id,
        detected_step=frame.sim_step,
        timestamp_utc=frame.timestamp_utc,
        status=FlisrIncidentStatus.AWAITING_APPROVAL,
        plan=unsafe_plan,
        switching_authorized=False,
    )
    store = OfflineEdgeStore(tmp_path / "unsafe_flisr.sqlite")
    try:
        assert store.save_flisr_incident(record) is True
        # Idempotent duplicate insert must not overwrite the first record.
        assert store.save_flisr_incident(record) is False
        with pytest.raises(ValueError, match="protection/physics verification"):
            store.approve_flisr_incident(record.incident_id, "op-1", "attempt")
        stored = store.get_flisr_incident(record.incident_id)
        assert stored is not None
        assert stored.status is FlisrIncidentStatus.AWAITING_APPROVAL
        assert stored.switching_authorized is False
    finally:
        store.close()
