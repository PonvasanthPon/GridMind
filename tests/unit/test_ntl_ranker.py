"""Unit tests for Module 5C - ONNX NTL ranker and NtlCoordinator."""

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.energy_loss import (
    FEATURE_NAMES,
    EnergyLossConfig,
    NtlCoordinator,
    NtlRanker,
    generate_rank_dataset,
    load_energy_loss_config,
    train_and_export_ntl_ranker,
)
from gridmind.schemas import (
    LossClassification,
    NtlAuditEvent,
    SmartMeterReading,
    SuspiciousAccountRecord,
    TelemetryFrame,
)

ROOT = Path(__file__).resolve().parents[2]
LOSS_CONFIG = ROOT / "configs" / "energy_loss.yaml"
RANKER_ONNX = ROOT / "data" / "models" / "ntl_ranker.onnx"
RANKER_MANIFEST = ROOT / "data" / "models" / "ntl_ranker.manifest.json"
START = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def config() -> EnergyLossConfig:
    return load_energy_loss_config(LOSS_CONFIG)


def _account_frames(
    base_kw: dict[str, float],
    *,
    steps: int = 96,
    seed: int = 3,
    bypass_fraction: dict[str, float] | None = None,
    drift_fraction: dict[str, float] | None = None,
) -> list[TelemetryFrame]:
    rng = np.random.Generator(np.random.PCG64(seed))
    bypass = bypass_fraction or {}
    drift = drift_fraction or {}
    hours = (np.arange(steps) % 96) * 0.25
    shape = 0.9 + 0.15 * np.sin(2.0 * np.pi * (hours - 8.0) / 24.0)
    energies: dict[str, np.ndarray] = {}
    for meter_id, kw in base_kw.items():
        series = kw * shape * 0.25 * (1.0 + rng.normal(0.0, 0.003, steps))
        series = series * (1.0 - bypass.get(meter_id, 0.0)) * (1.0 - drift.get(meter_id, 0.0))
        energies[meter_id] = series
    frames: list[TelemetryFrame] = []
    for step in range(steps):
        meters = {
            meter_id: float(values[step]) for meter_id, values in energies.items()
        }
        total_kw = float(sum(meters.values())) / 0.25
        frames.append(
            TelemetryFrame(
                frame_id=f"synthetic-step-{step:05d}",
                timestamp_utc=START + timedelta(minutes=15 * step),
                sim_step=step,
                dt_seconds=900.0,
                feeder_id="synthetic",
                substation_p_kw=total_kw + 12.0,
                substation_q_kvar=0.0,
                technical_losses_kw=12.0,
                bus_measurements={},
                branch_currents_a={},
                transformers={},
                smart_meters={
                    meter_id: SmartMeterReading(
                        meter_id=meter_id, bus_id="bus-1", interval_kwh=energy
                    )
                    for meter_id, energy in meters.items()
                },
                pv_outputs_kw={},
                bess_soc_pct={},
                bess_power_kw={},
                switch_states={},
                ambient_temp_c=25.0,
                sensor_observability_pct=100.0,
            )
        )
    return frames


# --------------------------------------------------------------------------- #
# Committed artefacts + held-out gates
# --------------------------------------------------------------------------- #
def test_committed_ranker_artifacts_load_with_checksum() -> None:
    assert RANKER_ONNX.is_file()
    assert RANKER_MANIFEST.is_file()
    assert RANKER_ONNX.stat().st_size < 2 * 1024 * 1024

    payload = json.loads(RANKER_MANIFEST.read_text(encoding="utf-8"))
    assert payload["plugin_id"] == "ntl_ranker"
    assert payload["module_owner"] == "energy_loss"
    assert len(payload["sha256"]) == 64
    assert payload["inputs"][0]["feature_names"] == list(FEATURE_NAMES)
    assert payload["inputs"][0]["shape"] == [None, 8]
    probability_outputs = [
        output
        for output in payload["outputs"]
        if output["dtype"] == "float32" and output["shape"] == [None, 2]
    ]
    assert probability_outputs

    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(RANKER_MANIFEST)
    assert manifest.plugin_id == "ntl_ranker"


def test_held_out_metrics_meet_exit_gates(config: EnergyLossConfig) -> None:
    dataset = generate_rank_dataset(config)
    _, x_test, _, y_test = train_test_split(
        dataset.features,
        dataset.labels,
        test_size=config.ranker.test_fraction,
        random_state=config.seed,
        stratify=dataset.labels,
    )
    ranker = NtlRanker(config, OnnxPluginHost(require_checksum=True), project_root=ROOT)
    batch = ranker.score(x_test)
    probabilities = np.asarray(batch.theft_probability, dtype=np.float64)
    predicted = (probabilities >= 0.5).astype(np.int64)

    precision = float(precision_score(y_test, predicted, zero_division=0))
    recall = float(recall_score(y_test, predicted, zero_division=0))
    f1 = float(f1_score(y_test, predicted, zero_division=0))
    roc_auc = float(roc_auc_score(y_test, probabilities))

    assert precision >= 0.92
    assert recall >= 0.92
    assert f1 >= 0.92
    assert roc_auc >= 0.98

    metadata = json.loads(RANKER_MANIFEST.read_text(encoding="utf-8"))["metadata"]
    assert metadata["holdout_precision"] == pytest.approx(precision, abs=1e-6)
    assert metadata["holdout_recall"] == pytest.approx(recall, abs=1e-6)
    assert metadata["holdout_f1"] == pytest.approx(f1, abs=1e-6)
    assert metadata["holdout_roc_auc"] == pytest.approx(roc_auc, abs=1e-6)
    assert metadata["n_test"] == int(np.asarray(y_test).size)


def test_retraining_reproduces_parity_and_artifact(
    tmp_path: Path, config: EnergyLossConfig
) -> None:
    metrics = train_and_export_ntl_ranker(tmp_path, config=config, accounts=400)
    assert (tmp_path / "ntl_ranker.onnx").is_file()
    assert metrics.manifest_path == tmp_path / "ntl_ranker.manifest.json"
    assert metrics.onnx_max_abs_diff < 1e-4
    assert metrics.precision >= 0.92
    assert metrics.recall >= 0.92
    assert metrics.f1 >= 0.92
    assert metrics.roc_auc >= 0.98
    assert metrics.n_train + metrics.n_test == 400


def test_dataset_contains_all_four_physical_regimes(config: EnergyLossConfig) -> None:
    dataset = generate_rank_dataset(config)
    assert dataset.features.shape == (1200, 8)
    assert dataset.features.dtype == np.float32
    assert int(dataset.labels.sum()) == int((dataset.class_ids == 3).sum())
    counts = {int(class_id): int((dataset.class_ids == class_id).sum()) for class_id in range(4)}
    assert counts[0] == 720
    assert counts[1] == 180
    assert counts[2] == 120
    assert counts[3] == 180
    # drift accounts keep expected_ratio near 1 (never 20-60 % deficits)
    drift_ratio = dataset.features[dataset.class_ids == 1, 0]
    assert float(drift_ratio.min()) >= 0.93
    # theft accounts show real shortfalls
    theft_ratio = dataset.features[dataset.class_ids == 3, 0]
    assert float(np.median(theft_ratio)) < 0.85


# --------------------------------------------------------------------------- #
# Separation test through the full coordinator
# --------------------------------------------------------------------------- #
def test_coordinator_separates_bypass_from_drift_and_normal(
    config: EnergyLossConfig,
) -> None:
    base_kw = {
        "acct_normal_a": 100.0,
        "acct_normal_b": 80.0,
        "acct_bypass": 100.0,
        "acct_drift": 100.0,
    }
    frames = _account_frames(
        base_kw,
        bypass_fraction={"acct_bypass": 0.35},
        drift_fraction={"acct_drift": 0.02},
    )
    host = OnnxPluginHost(require_checksum=True)
    coordinator = NtlCoordinator(config, host, account_base_kw=base_kw, project_root=ROOT)
    event = coordinator.audit(frames)

    by_id = {record.meter_id: record for record in event.suspicious_accounts}
    assert "acct_bypass" in by_id
    assert by_id["acct_bypass"].classification is LossClassification.SUSPECTED_NTL
    assert by_id["acct_bypass"].anomaly_score >= config.ranker.theft_probability_threshold
    assert by_id["acct_bypass"].estimated_missing_kwh > 0.0
    assert "acct_drift" in by_id
    assert by_id["acct_drift"].classification is LossClassification.METER_DRIFT
    assert by_id["acct_drift"].classification is not LossClassification.SUSPECTED_NTL
    assert "acct_normal_a" not in by_id
    assert "acct_normal_b" not in by_id
    assert event.auto_disconnect is False
    # ranking: theft confidence descending
    scores = [record.anomaly_score for record in event.suspicious_accounts]
    assert scores == sorted(scores, reverse=True)
    # event round-trips JSON
    assert NtlAuditEvent.model_validate_json(event.model_dump_json()) == event


def test_coordinator_emits_audit_only_when_window_completes(config: EnergyLossConfig) -> None:
    base_kw = {"acct_a": 60.0, "acct_b": 70.0, "acct_c": 50.0, "acct_d": 40.0}
    frames = _account_frames(base_kw, seed=5)
    coordinator = NtlCoordinator(
        config, OnnxPluginHost(require_checksum=True), account_base_kw=base_kw, project_root=ROOT
    )
    events = [coordinator.ingest(frame) for frame in frames]
    assert all(event is None for event in events[:-1])
    final = events[-1]
    assert final is not None
    assert final.window_start_utc == frames[0].timestamp_utc
    assert final.window_end_utc == frames[-1].timestamp_utc + timedelta(seconds=900.0)
    assert final.auto_disconnect is False
    diagnostics = coordinator.last_diagnostics
    assert diagnostics is not None
    assert diagnostics.flagged_accounts == 0
    assert diagnostics.suspected_ntl_accounts == 0
    assert diagnostics.ranker_latency_ms >= 0.0


def test_coordinator_without_registry_still_scores(config: EnergyLossConfig) -> None:
    base_kw = {"m1": 60.0, "m2": 70.0, "m3": 50.0, "m4": 40.0}
    frames = _account_frames(base_kw, seed=9)
    coordinator = NtlCoordinator(
        config, OnnxPluginHost(require_checksum=True), project_root=ROOT
    )
    event = coordinator.audit(frames)
    assert event.auto_disconnect is False
    assert coordinator.last_diagnostics is not None
    assert coordinator.last_diagnostics.registry_base_count == 0


# --------------------------------------------------------------------------- #
# Safety invariant & API validation
# --------------------------------------------------------------------------- #
def test_auto_disconnect_true_is_rejected_by_contract() -> None:
    payload = {
        "window_start_utc": START,
        "window_end_utc": START + timedelta(hours=24),
        "feeder_id": "ieee123",
        "energy_supplied_kwh": 1000.0,
        "energy_metered_kwh": 950.0,
        "technical_loss_kwh": 20.0,
        "unexplained_residual_kwh": 30.0,
        "unexplained_loss_pct": 3.0,
        "suspicious_accounts": [],
    }
    event = NtlAuditEvent.model_validate(payload)
    assert event.auto_disconnect is False
    with pytest.raises(ValidationError):
        NtlAuditEvent.model_validate({**payload, "auto_disconnect": True})


def test_record_fields_are_validated() -> None:
    record = SuspiciousAccountRecord(
        meter_id="m1",
        bus_id="bus",
        anomaly_score=0.8,
        classification=LossClassification.SUSPECTED_NTL,
        estimated_missing_kwh=10.0,
        recommended_audit_action="audit",
    )
    assert record.classification is LossClassification.SUSPECTED_NTL
    with pytest.raises(ValidationError):
        SuspiciousAccountRecord(
            meter_id="m1",
            bus_id="bus",
            anomaly_score=1.5,
            classification=LossClassification.NORMAL,
            estimated_missing_kwh=10.0,
            recommended_audit_action="audit",
        )


def test_ranker_score_validates_batch_shape(config: EnergyLossConfig) -> None:
    ranker = NtlRanker(config, OnnxPluginHost(require_checksum=True), project_root=ROOT)
    empty = ranker.score(np.zeros((0, 8), dtype=np.float32))
    assert empty.accounts == 0
    assert empty.theft_probability == ()
    with pytest.raises(ValueError, match="shape"):
        ranker.score(np.zeros((4, 7), dtype=np.float32))
    with pytest.raises(ValueError, match="shape"):
        ranker.score(np.zeros(8, dtype=np.float32))


def test_batch_inference_latency_p95_under_five_ms(config: EnergyLossConfig) -> None:
    dataset = generate_rank_dataset(config, accounts=91)
    ranker = NtlRanker(config, OnnxPluginHost(require_checksum=True), project_root=ROOT)
    samples: list[float] = []
    for _ in range(30):
        started = time.perf_counter()
        batch = ranker.score(dataset.features)
        samples.append((time.perf_counter() - started) * 1000.0)
        assert batch.accounts == 91
    samples.sort()
    p95 = samples[int(0.95 * (len(samples) - 1))]
    assert p95 < 5.0
