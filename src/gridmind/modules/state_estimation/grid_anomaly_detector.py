"""7th ONNX edge plugin: physics-calibrated distribution grid anomaly detector.

Tensor contract: ``float32 (N, 14) -> (N, 5)`` probabilities over the ordered
classes ``NORMAL_STATE``, ``SENSOR_BAD_DATA_OR_BIAS``, ``TOPOLOGY_MISMATCH``,
``VOLTAGE_OR_REVERSE_FLOW_STRESS`` and ``PHASE_UNBALANCE_OR_OVERLOAD``.

Training combines deterministic, physics-grounded synthetic samples for all
five classes with real healthy WLS/auditor feature envelopes measured from the
unmodified IEEE 13 and IEEE 123 OpenDSS base cases, so clean nominal states
never trip false anomaly alerts.  Runtime guardrails require measurement and
topology corroboration before surfacing a non-normal diagnosis.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from pydantic import BaseModel, ConfigDict
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from gridmind.edge_runtime.onnx_plugin_host import (
    ModelManifest,
    OnnxPluginHost,
    PluginSchemaError,
    export_sklearn_to_onnx_plugin,
)
from gridmind.modules.state_estimation.estimator import (
    StateEstimationConfig,
    ThreePhaseWLSEstimator,
    load_state_estimation_config,
)
from gridmind.modules.state_estimation.grid_audit import GridConstraintAuditor
from gridmind.modules.state_estimation.network_model import ThreePhaseNetworkModel
from gridmind.schemas import (
    GRID_ANOMALY_CLASSES,
    GRID_ANOMALY_FEATURE_NAMES,
    GridAnomalyClassification,
    GridAnomalyMode,
    GridConstraintAudit,
    SourceModule,
    StateEstimateResult,
)

Array = np.ndarray[Any, Any]

PLUGIN_ID = "grid_anomaly_detector"
PLUGIN_VERSION = "1.0.0"
DEFAULT_SEED = 20260401
DEFAULT_SAMPLES_PER_CLASS = 600
N_ESTIMATORS = 80
MAX_DEPTH = 10
FEATURE_COUNT = len(GRID_ANOMALY_FEATURE_NAMES)
CLASS_COUNT = len(GRID_ANOMALY_CLASSES)
DEFAULT_TOLERANCE_PARITY = 1e-4
DEFAULT_MIN_MACRO_F1 = 0.96
DEFAULT_MIN_CLASS_RECALL = 0.94
_PACKAGE_ROOT = Path(__file__).resolve().parents[4]


def _project_root(project_root: Path | None) -> Path:
    return (project_root if project_root is not None else _PACKAGE_ROOT).resolve()


# --------------------------------------------------------------------------- #
# Real healthy envelope calibration
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=4)
def _collect_real_healthy_features_cached(root_text: str) -> tuple[tuple[float, ...], ...]:
    from datetime import UTC, datetime

    from gridmind.schemas import TelemetryFrame
    from gridmind.simulation.opendss_engine import OpenDSSEngine
    from gridmind.simulation.thermal_model import TransformerThermalBank, load_c5791_config
    from gridmind.simulation.virtual_sensors import SensorConfig, VirtualSensorEmulator

    root = Path(root_text)
    est_config_path = root / "configs" / "state_estimation.yaml"
    est_config = (
        load_state_estimation_config(est_config_path)
        if est_config_path.is_file()
        else StateEstimationConfig()
    )
    thermal_config = load_c5791_config(root / "configs" / "transformer_c5791.yaml")
    timestamp = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    specs: tuple[tuple[str, tuple[float, ...], tuple[float, ...]], ...] = (
        ("configs/feeder_ieee13.yaml", (0.80, 1.00), (0.30, 1.00)),
        ("configs/feeder_ieee123.yaml", (0.80, 1.00), (0.30, 1.00)),
    )
    vectors: list[tuple[float, ...]] = []
    for feeder_config_path, multipliers, observabilities in specs:
        feeder_path = root / feeder_config_path
        if not feeder_path.is_file():
            continue
        engine = OpenDSSEngine.from_yaml(feeder_path, project_root=root)
        engine.load()
        thermal_bank = TransformerThermalBank(thermal_config, engine.transformer_names)
        for multiplier in multipliers:
            engine.set_load_multiplier(multiplier)
            snapshot = engine.solve(advance_step=False)
            network = ThreePhaseNetworkModel(engine, snapshot)
            estimator = ThreePhaseWLSEstimator(network, est_config)
            auditor = GridConstraintAuditor(network, est_config)
            for observability in observabilities:
                emulator = VirtualSensorEmulator(
                    SensorConfig(
                        seed=DEFAULT_SEED,
                        ami_observability_ratio=observability,
                        voltage_noise_std_pu=0.01,
                    ),
                    substation_bus=engine.source_bus,
                )
                thermal_states = thermal_bank.step_from_snapshot(snapshot, 30.0, 900.0)
                frame: TelemetryFrame = emulator.emulate(
                    snapshot=snapshot,
                    thermal_states=thermal_states,
                    timestamp_utc=timestamp,
                    dt_seconds=900.0,
                    ambient_temp_c=30.0,
                    bess_soc_pct={},
                    bess_power_kw={},
                    pv_outputs_kw={},
                    meter_loads_kw=engine.get_load_kw_by_name(),
                )
                estimate = estimator.estimate(
                    frame, ground_truth_voltages=snapshot.bus_voltages_pu
                )
                audit = auditor.audit(estimate, frame, snapshot=snapshot)
                vectors.append(audit.feature_vector)
        engine.set_load_multiplier(1.0)
    if not vectors:
        # Deterministic fallback envelope if OpenDSS feeder assets are absent.
        vectors.append(
            (
                0.963,
                1.060,
                0.097,
                1.70,
                0.020,
                1.90,
                0.0,
                0.10,
                0.005,
                0.0,
                0.0,
                95.0,
                35.0,
                1.0,
            )
        )
    return tuple(vectors)


def collect_real_healthy_feature_envelopes(
    project_root: Path | None = None,
) -> Array:
    """Measure real healthy IEEE 13 / IEEE 123 WLS-audit feature vectors."""
    root = _project_root(project_root)
    vectors = _collect_real_healthy_features_cached(str(root))
    return np.asarray(vectors, dtype=np.float32)


# --------------------------------------------------------------------------- #
# Synthetic training dataset
# --------------------------------------------------------------------------- #
class GridAnomalyDataset(BaseModel):
    """Deterministic 5-class grid anomaly training bundle."""

    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    features: Array
    labels: Array
    class_names: tuple[str, ...] = GRID_ANOMALY_CLASSES
    healthy_templates: Array


def _clip_feature_rows(rows: Array) -> Array:
    result = rows.astype(np.float64, copy=True)
    result[:, 0] = np.clip(result[:, 0], 0.0, 1.25)
    result[:, 1] = np.clip(result[:, 1], 0.0, 1.25)
    result[:, 2] = np.clip(result[:, 2], 0.0, 1.0)
    result[:, 3] = np.clip(result[:, 3], 0.0, 20.0)
    result[:, 4] = np.clip(result[:, 4], 0.0, 1.0)
    result[:, 5] = np.clip(result[:, 5], 0.0, 200.0)
    result[:, 6] = np.clip(np.round(result[:, 6]), 0.0, 60.0)
    result[:, 7] = np.clip(result[:, 7], 0.0, 50.0)
    result[:, 8] = np.clip(result[:, 8], 0.0, 0.75)
    result[:, 9] = np.clip(result[:, 9], 0.0, 1.0)
    result[:, 10] = np.clip(result[:, 10], 0.0, 750.0)
    result[:, 11] = np.clip(result[:, 11], 0.0, 260.0)
    result[:, 12] = np.clip(result[:, 12], 0.0, 100.0)
    result[:, 13] = np.clip(np.round(result[:, 13]), 0.0, 80.0)
    return np.asarray(result, dtype=np.float32)


def _normal_sample(
    rng: np.random.Generator, templates: Array
) -> tuple[float, ...]:
    # 35% calibrated around real healthy WLS/auditor envelopes; 65% broad
    # physically healthy operating states.
    if float(rng.random()) < 0.35 and templates.shape[0] > 0:
        template = templates[int(rng.integers(0, templates.shape[0]))].astype(np.float64)
        noise_scale = np.asarray(
            [0.008, 0.008, 0.008, 0.30, 0.004, 0.30, 0.20, 0.12, 0.003, 0.015, 1.0, 4.0, 5.0, 0.5],
            dtype=np.float64,
        )
        row = template + rng.normal(0.0, noise_scale)
        row[6] = max(0.0, round(row[6]))
        row[13] = max(0.0, round(row[13]))
        return tuple(float(value) for value in np.clip(row, 0.0, None))
    obs = float(rng.uniform(25.0, 100.0))
    v_min = float(rng.uniform(0.950, 1.025))
    v_max = float(rng.uniform(max(1.02, v_min + 0.015), 1.076))
    vuf = float(rng.uniform(0.05, 2.05))
    seq = float(np.clip(vuf / 100.0 + rng.normal(0.0, 0.002), 0.0, 0.03))
    max_lnr = float(rng.uniform(0.3, 2.9))
    lnr_count = int(0 if max_lnr < 2.7 and rng.random() < 0.75 else rng.integers(0, 2))
    chi_ratio = float(rng.uniform(0.05, 0.95))
    switch_delta = float(rng.uniform(0.0, 0.012))
    zone_ratio = float(rng.uniform(0.0, 0.10))
    reverse = float(rng.uniform(0.0, 4.2))
    loading = float(rng.uniform(15.0, 115.0))
    if rng.random() < 0.18:
        loading = float(rng.uniform(100.0, 150.0))
    unmetered = int(rng.integers(0, 4))
    return (
        v_min,
        v_max,
        v_max - v_min,
        vuf,
        seq,
        max_lnr,
        float(lnr_count),
        chi_ratio,
        switch_delta,
        zone_ratio,
        reverse,
        loading,
        obs,
        float(unmetered),
    )


def _sensor_bad_sample(
    rng: np.random.Generator, templates: Array
) -> tuple[float, ...]:
    base = list(_normal_sample(rng, templates))
    base[5] = float(rng.uniform(4.2, 55.0))
    base[6] = float(rng.integers(1, 12))
    base[7] = float(rng.uniform(1.15, 18.0))
    base[0] = float(np.clip(rng.uniform(0.935, 1.02), 0.0, 1.25))
    base[1] = float(np.clip(rng.uniform(1.01, 1.085), 0.0, 1.25))
    base[2] = max(0.0, base[1] - base[0])
    base[3] = float(rng.uniform(0.1, 2.4))
    base[4] = float(rng.uniform(0.0, 0.035))
    base[8] = float(rng.uniform(0.0, 0.015))
    base[9] = float(rng.uniform(0.0, 0.12))
    base[10] = float(rng.uniform(0.0, 4.5))
    base[11] = float(rng.uniform(20.0, 135.0))
    base[12] = float(rng.uniform(25.0, 100.0))
    base[13] = float(rng.integers(0, 3))
    return tuple(base)


def _topology_mismatch_sample(
    rng: np.random.Generator, templates: Array
) -> tuple[float, ...]:
    del templates
    obs = float(rng.uniform(25.0, 100.0))
    switch_delta = float(rng.uniform(0.035, 0.45))
    zone_ratio = float(rng.uniform(0.45, 1.0))
    v_min = float(rng.uniform(0.02, 0.94))
    v_max = float(rng.uniform(1.01, 1.08))
    vuf = float(rng.uniform(0.4, 4.2))
    seq = float(np.clip(vuf / 100.0 + rng.normal(0.0, 0.005), 0.01, 0.08))
    max_lnr = float(rng.uniform(4.5, 28.0))
    lnr_count = float(rng.integers(2, 18))
    chi_ratio = float(rng.uniform(1.4, 16.0))
    reverse = float(rng.uniform(0.0, 4.5))
    loading = float(rng.uniform(20.0, 140.0))
    unmetered = float(rng.integers(1, 12))
    return (
        v_min,
        v_max,
        max(0.0, v_max - v_min),
        vuf,
        seq,
        max_lnr,
        lnr_count,
        chi_ratio,
        switch_delta,
        zone_ratio,
        reverse,
        loading,
        obs,
        unmetered,
    )


def _voltage_reverse_sample(
    rng: np.random.Generator, templates: Array
) -> tuple[float, ...]:
    del templates
    obs = float(rng.uniform(25.0, 100.0))
    stress_kind = float(rng.random())
    if stress_kind < 0.45:
        # Low-voltage / high-voltage stress.
        low = float(rng.random()) < 0.6
        if low:
            v_min = float(rng.uniform(0.72, 0.935))
            v_max = float(rng.uniform(1.00, 1.07))
        else:
            v_min = float(rng.uniform(0.95, 1.03))
            v_max = float(rng.uniform(1.075, 1.18))
        reverse = float(rng.uniform(0.0, 4.5))
        unmetered = float(rng.integers(2, 20))
    elif stress_kind < 0.80:
        # Reverse active power flow with local voltage rise.
        v_min = float(rng.uniform(0.95, 1.04))
        v_max = float(rng.uniform(1.03, 1.115))
        reverse = float(rng.uniform(8.0, 420.0))
        unmetered = float(rng.integers(1, 12))
    else:
        v_min = float(rng.uniform(0.84, 0.938))
        v_max = float(rng.uniform(1.06, 1.14))
        reverse = float(rng.uniform(6.0, 180.0))
        unmetered = float(rng.integers(2, 16))
    vuf = float(rng.uniform(0.2, 2.6))
    seq = float(np.clip(vuf / 100.0 + rng.normal(0.0, 0.004), 0.0, 0.045))
    max_lnr = float(rng.uniform(0.5, 4.8))
    lnr_count = float(rng.integers(0, 4))
    chi_ratio = float(rng.uniform(0.25, 2.6))
    switch_delta = float(rng.uniform(0.0, 0.018))
    zone_ratio = float(rng.uniform(0.0, 0.15))
    loading = float(rng.uniform(20.0, 100.0))
    return (
        v_min,
        v_max,
        max(0.0, v_max - v_min),
        vuf,
        seq,
        max_lnr,
        lnr_count,
        chi_ratio,
        switch_delta,
        zone_ratio,
        reverse,
        loading,
        obs,
        unmetered,
    )


def _phase_overload_sample(
    rng: np.random.Generator, templates: Array
) -> tuple[float, ...]:
    del templates
    obs = float(rng.uniform(25.0, 100.0))
    if float(rng.random()) < 0.50:
        # Strong phase unbalance / VUF hot spot.
        vuf = float(rng.uniform(3.1, 15.0))
        seq = float(np.clip(vuf / 100.0 * float(rng.uniform(0.85, 1.35)), 0.02, 0.45))
        loading = float(rng.uniform(35.0, 120.0))
        v_min = float(rng.uniform(0.90, 1.01))
        v_max = float(rng.uniform(1.01, 1.085))
        unmetered = float(rng.integers(0, 8))
    else:
        # Thermal / line overload stress.
        vuf = float(rng.uniform(0.3, 2.1))
        seq = float(np.clip(vuf / 100.0 + rng.normal(0.0, 0.003), 0.0, 0.03))
        loading = float(rng.uniform(172.0, 250.0))
        v_min = float(rng.uniform(0.90, 0.995))
        v_max = float(rng.uniform(1.00, 1.068))
        unmetered = float(rng.integers(0, 5))
    max_lnr = float(rng.uniform(0.4, 2.9))
    lnr_count = float(rng.integers(0, 2))
    chi_ratio = float(rng.uniform(0.1, 1.25))
    switch_delta = float(rng.uniform(0.0, 0.015))
    zone_ratio = float(rng.uniform(0.0, 0.12))
    reverse = float(rng.uniform(0.0, 4.5))
    return (
        v_min,
        v_max,
        max(0.0, v_max - v_min),
        vuf,
        seq,
        max_lnr,
        lnr_count,
        chi_ratio,
        switch_delta,
        zone_ratio,
        reverse,
        loading,
        obs,
        unmetered,
    )


_SAMPLER_BY_CLASS = (
    _normal_sample,
    _sensor_bad_sample,
    _topology_mismatch_sample,
    _voltage_reverse_sample,
    _phase_overload_sample,
)


def generate_grid_anomaly_dataset(
    *,
    seed: int = DEFAULT_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
    project_root: Path | None = None,
) -> GridAnomalyDataset:
    """Generate the deterministic five-class grid anomaly dataset."""
    if samples_per_class <= 0:
        raise ValueError("samples_per_class must be positive")
    templates = collect_real_healthy_feature_envelopes(project_root)
    rng = np.random.Generator(np.random.PCG64(seed))
    rows: list[tuple[float, ...]] = []
    labels: list[int] = []
    for class_index, sampler in enumerate(_SAMPLER_BY_CLASS):
        for _ in range(samples_per_class):
            rows.append(sampler(rng, templates))
            labels.append(class_index)
    features = _clip_feature_rows(np.asarray(rows, dtype=np.float64))
    return GridAnomalyDataset(
        features=features,
        labels=np.asarray(labels, dtype=np.int64),
        class_names=GRID_ANOMALY_CLASSES,
        healthy_templates=templates,
    )


# --------------------------------------------------------------------------- #
# Training / export
# --------------------------------------------------------------------------- #
class GridAnomalyTrainingMetrics(BaseModel):
    """Held-out quality, parity and latency metrics of the 7th ONNX plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    macro_f1: float
    macro_precision: float
    macro_recall: float
    per_class_recall: dict[str, float]
    min_class_recall: float
    onnx_parity_max_abs_diff: float
    p50_latency_ms: float
    p95_latency_ms: float
    n_train: int
    n_test: int
    healthy_calibration_vectors: int
    manifest_path: Path


def train_and_export_grid_anomaly_detector(
    output_dir: Path,
    *,
    seed: int = DEFAULT_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
    project_root: Path | None = None,
    tolerance_parity: float = DEFAULT_TOLERANCE_PARITY,
    min_macro_f1: float = DEFAULT_MIN_MACRO_F1,
    min_class_recall: float = DEFAULT_MIN_CLASS_RECALL,
) -> GridAnomalyTrainingMetrics:
    """Train, validate and export the SHA-256 verified 7th ONNX plugin."""
    bundle = generate_grid_anomaly_dataset(
        seed=seed,
        samples_per_class=samples_per_class,
        project_root=project_root,
    )
    if bundle.features.shape[1] != FEATURE_COUNT:
        raise RuntimeError(
            f"anomaly dataset has {bundle.features.shape[1]} features, expected {FEATURE_COUNT}"
        )
    features_train, features_test, labels_train, labels_test = train_test_split(
        bundle.features,
        bundle.labels,
        test_size=0.2,
        random_state=seed,
        stratify=bundle.labels,
    )
    scaler = StandardScaler()
    classifier = RandomForestClassifier(
        n_estimators=N_ESTIMATORS,
        max_depth=MAX_DEPTH,
        random_state=seed,
        n_jobs=1,
    )
    pipeline = Pipeline([("scaler", scaler), ("clf", classifier)])
    pipeline.fit(features_train, labels_train)
    predicted = np.asarray(pipeline.predict(features_test), dtype=np.int64)
    actual = np.asarray(labels_test, dtype=np.int64)
    confusion = np.zeros((CLASS_COUNT, CLASS_COUNT), dtype=np.int64)
    for true_label, predicted_label in zip(actual, predicted, strict=True):
        confusion[int(true_label), int(predicted_label)] += 1
    per_class_recall: dict[str, float] = {}
    per_class_precision: dict[str, float] = {}
    per_class_f1: list[float] = []
    for index, label in enumerate(GRID_ANOMALY_CLASSES):
        true_positive = float(confusion[index, index])
        support = float(confusion[index, :].sum())
        predicted_count = float(confusion[:, index].sum())
        recall = true_positive / support if support > 0.0 else 0.0
        precision = true_positive / predicted_count if predicted_count > 0.0 else 0.0
        f1 = (
            2.0 * precision * recall / (precision + recall)
            if (precision + recall) > 0.0
            else 0.0
        )
        per_class_recall[label] = recall
        per_class_precision[label] = precision
        per_class_f1.append(f1)
    macro_f1 = float(np.mean(np.asarray(per_class_f1, dtype=np.float64)))
    macro_precision = float(np.mean(list(per_class_precision.values())))
    macro_recall = float(np.mean(list(per_class_recall.values())))
    min_recall = min(per_class_recall.values())
    if macro_f1 < min_macro_f1:
        raise RuntimeError(
            f"grid_anomaly_detector macro-F1 {macro_f1:.4f} below required {min_macro_f1:.4f}"
        )
    if min_recall < min_class_recall:
        raise RuntimeError(
            f"grid_anomaly_detector minimum class recall {min_recall:.4f} below "
            f"required {min_class_recall:.4f}"
        )
    metadata: dict[str, str | int | float | bool] = {
        "training_seed": seed,
        "samples_per_class": samples_per_class,
        "total_samples": int(bundle.features.shape[0]),
        "n_train": int(labels_train.size),
        "n_test": int(labels_test.size),
        "holdout_macro_f1": macro_f1,
        "holdout_macro_precision": macro_precision,
        "holdout_macro_recall": macro_recall,
        "holdout_min_class_recall": min_recall,
        "n_estimators": N_ESTIMATORS,
        "max_depth": MAX_DEPTH,
        "model": "StandardScaler+RandomForestClassifier(80, depth 10)",
        "classes": ",".join(GRID_ANOMALY_CLASSES),
        "healthy_calibration_vectors": int(bundle.healthy_templates.shape[0]),
        "max_onnx_parity_abs_diff": 0.0,
        "measured_p50_latency_ms": 0.0,
        "measured_p95_latency_ms": 0.0,
    }
    for label in GRID_ANOMALY_CLASSES:
        metadata[f"holdout_recall_{label}"] = per_class_recall[label]
    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id=PLUGIN_ID,
        version=PLUGIN_VERSION,
        module_owner=SourceModule.STATE_ESTIMATION,
        description=(
            "Physics-calibrated 14-feature distribution grid anomaly classifier "
            "(NORMAL_STATE, SENSOR_BAD_DATA_OR_BIAS, TOPOLOGY_MISMATCH, "
            "VOLTAGE_OR_REVERSE_FLOW_STRESS, PHASE_UNBALANCE_OR_OVERLOAD)"
        ),
        n_features=FEATURE_COUNT,
        feature_names=list(GRID_ANOMALY_FEATURE_NAMES),
        output_dir=output_dir,
        dtype="float32",
        metadata=metadata,
        options={id(classifier): {"zipmap": False}, id(scaler): {"div": "div"}},
    )
    model_path = output_dir / f"{PLUGIN_ID}.onnx"
    session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    probability_output = next(
        (
            node.name
            for node in session.get_outputs()
            if len(node.shape) == 2 and node.shape[1] == CLASS_COUNT
        ),
        None,
    )
    if probability_output is None:
        raise RuntimeError(
            "exported grid_anomaly_detector ONNX has no 5-class probability output"
        )
    sklearn_probabilities = pipeline.predict_proba(features_test)
    onnx_probabilities = np.asarray(
        session.run([probability_output], {"features": features_test})[0],
        dtype=np.float64,
    )
    if onnx_probabilities.shape != sklearn_probabilities.shape:
        raise RuntimeError(
            f"grid_anomaly_detector ONNX parity shape mismatch: "
            f"{onnx_probabilities.shape} vs {sklearn_probabilities.shape}"
        )
    parity = float(np.max(np.abs(onnx_probabilities - sklearn_probabilities)))
    if parity >= tolerance_parity:
        raise RuntimeError(
            f"grid_anomaly_detector ONNX parity {parity:.3e} exceeds "
            f"{tolerance_parity:.1e}"
        )
    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(manifest_path)
    single = features_test[:1]
    latency_samples: list[float] = []
    for _ in range(100):
        started = time.perf_counter()
        host.infer(PLUGIN_ID, {"features": single})
        latency_samples.append((time.perf_counter() - started) * 1000.0)
    latency_samples.sort()
    p50 = float(np.percentile(latency_samples, 50))
    p95 = float(np.percentile(latency_samples, 95))
    if p50 >= 1.0 or p95 >= 2.0:
        raise RuntimeError(
            f"grid_anomaly_detector latency p50/p95={p50:.4f}/{p95:.4f} ms "
            "exceeds 1.0/2.0 ms gate"
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["metadata"]["max_onnx_parity_abs_diff"] = parity
    manifest["metadata"]["measured_p50_latency_ms"] = p50
    manifest["metadata"]["measured_p95_latency_ms"] = p95
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return GridAnomalyTrainingMetrics(
        macro_f1=macro_f1,
        macro_precision=macro_precision,
        macro_recall=macro_recall,
        per_class_recall=per_class_recall,
        min_class_recall=min_recall,
        onnx_parity_max_abs_diff=parity,
        p50_latency_ms=p50,
        p95_latency_ms=p95,
        n_train=int(labels_train.size),
        n_test=int(labels_test.size),
        healthy_calibration_vectors=int(bundle.healthy_templates.shape[0]),
        manifest_path=manifest_path,
    )


# --------------------------------------------------------------------------- #
# Runtime wrapper + deterministic physics guardrails
# --------------------------------------------------------------------------- #
def apply_grid_anomaly_guardrails(
    probabilities: Array,
    audit: GridConstraintAudit,
    estimate: StateEstimateResult,
    *,
    config: StateEstimationConfig | None = None,
) -> tuple[GridAnomalyMode, float, bool, GridAnomalyMode]:
    """Apply physics corroboration rules to raw 5-class probabilities."""
    est_config = config if config is not None else StateEstimationConfig()
    prob = np.asarray(probabilities, dtype=np.float64).reshape(-1)
    if prob.size != CLASS_COUNT:
        raise PluginSchemaError(
            f"grid_anomaly_detector returned {prob.size} probabilities, expected {CLASS_COUNT}"
        )
    raw_index = int(np.argmax(prob))
    raw_mode = GRID_ANOMALY_CLASSES[raw_index]
    chosen = raw_mode
    feature = audit.feature_vector
    if len(feature) != FEATURE_COUNT:
        all_voltages = [
            float(value)
            for phases in estimate.estimated_voltages_pu.values()
            for value in phases.values()
        ]
        fallback_min = min(all_voltages) if all_voltages else 1.0
        fallback_max = max(all_voltages) if all_voltages else 1.0
        feature = (
            fallback_min,
            fallback_max,
            max(0.0, fallback_max - fallback_min),
            float(audit.max_vuf_pct),
            float(audit.max_v2_v1_ratio),
            float(audit.max_lnr),
            float(audit.lnr_exceed_count),
            float(audit.chi_square_ratio),
            float(audit.max_switch_delta_v_pu),
            float(audit.coherent_zone_residual_ratio),
            float(audit.max_reverse_flow_kw),
            float(audit.max_loading_pct),
            float(audit.direct_observability_pct),
            float(audit.unmetered_violation_count),
        )
    v_min = float(feature[0])
    v_max = float(feature[1])
    max_vuf = float(feature[3])
    max_lnr = float(audit.max_lnr)
    reverse_flow = float(audit.max_reverse_flow_kw)
    loading = float(audit.max_loading_pct)
    bad_data_present = bool(estimate.bad_data_flags) or max_lnr > max(
        3.0, est_config.bad_data_threshold
    )
    topology_present = (not audit.topology_consistent) and bool(
        audit.topology_candidates
    )
    voltage_or_reverse_present = (
        v_min < 0.935
        or v_max > 1.075
        or reverse_flow > est_config.reverse_flow_threshold_kw
    )
    overload_or_unbalance_present = (
        max_vuf > 2.2 or loading >= est_config.loading_emerging_pct
    )
    if chosen == "SENSOR_BAD_DATA_OR_BIAS" and not (
        max_lnr > 3.0 or bool(estimate.bad_data_flags)
    ):
        chosen = "NORMAL_STATE"
    elif chosen == "TOPOLOGY_MISMATCH" and not topology_present:
        chosen = (
            "SENSOR_BAD_DATA_OR_BIAS" if bad_data_present else "NORMAL_STATE"
        )
    elif (
        chosen == "VOLTAGE_OR_REVERSE_FLOW_STRESS"
        and not voltage_or_reverse_present
    ) or (
        chosen == "PHASE_UNBALANCE_OR_OVERLOAD"
        and not overload_or_unbalance_present
    ):
        chosen = "NORMAL_STATE"
    elif topology_present and chosen in (
        "NORMAL_STATE",
        "SENSOR_BAD_DATA_OR_BIAS",
    ):
        chosen = "TOPOLOGY_MISMATCH"
    elif chosen == "NORMAL_STATE" and bad_data_present and max_lnr > 3.5:
        chosen = "SENSOR_BAD_DATA_OR_BIAS"
    elif chosen == "NORMAL_STATE" and (
        reverse_flow > est_config.reverse_flow_threshold_kw
        or v_min < 0.90
        or v_max > 1.10
    ):
        chosen = "VOLTAGE_OR_REVERSE_FLOW_STRESS"
    # Healthy nominal guardrail: no bad data, coherent topology, chi-square
    # passed and mild voltage/loading envelope -> never emit false anomalies.
    healthy_nominal = (
        not estimate.bad_data_flags
        and max_lnr <= max(3.0, est_config.bad_data_threshold)
        and audit.topology_consistent
        and audit.chi_square_ratio <= 1.0
        and reverse_flow <= est_config.reverse_flow_threshold_kw
        and v_min >= 0.945
        and v_max <= 1.058
        and max_vuf <= 2.2
        and loading <= 105.0
        and audit.unmetered_violation_count == 0
    )
    if healthy_nominal and chosen != "NORMAL_STATE":
        chosen = "NORMAL_STATE"
    guardrail_applied = chosen != raw_mode
    chosen_index = GRID_ANOMALY_CLASSES.index(chosen)
    confidence = float(np.clip(prob[chosen_index], 0.0, 1.0))
    if guardrail_applied and chosen != "NORMAL_STATE":
        confidence = max(confidence, 0.85)
    return chosen, confidence, guardrail_applied, raw_mode


class GridAnomalyDetector:
    """SHA-256 verified runtime wrapper around the 7th ONNX plugin."""

    def __init__(
        self,
        plugin_host: OnnxPluginHost,
        manifest_path: Path | str | None = None,
        *,
        plugin_id: str = PLUGIN_ID,
        project_root: Path | None = None,
    ) -> None:
        root = _project_root(project_root)
        existing = next(
            (
                manifest
                for manifest in plugin_host.list_plugins()
                if manifest.plugin_id == plugin_id
            ),
            None,
        )
        if existing is not None:
            manifest = existing
        else:
            path = (
                Path(manifest_path)
                if manifest_path is not None
                else root / "data" / "models" / f"{plugin_id}.manifest.json"
            )
            manifest = plugin_host.load_plugin(path)
        if manifest.plugin_id != plugin_id:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match '{plugin_id}'"
            )
        if manifest.inputs[0].shape != [None, FEATURE_COUNT]:
            raise ValueError(
                "grid_anomaly_detector manifest input shape must be "
                f"[None, {FEATURE_COUNT}]"
            )
        if manifest.inputs[0].feature_names not in (
            None,
            list(GRID_ANOMALY_FEATURE_NAMES),
        ):
            raise ValueError("grid_anomaly_detector manifest feature_names mismatch")
        probability_output = next(
            (
                spec.name
                for spec in manifest.outputs
                if len(spec.shape) == 2
                and spec.dtype in ("float32", "float64")
                and spec.shape[1] == CLASS_COUNT
            ),
            None,
        )
        if probability_output is None:
            raise ValueError(
                "grid_anomaly_detector manifest must declare a 5-class probability output"
            )
        self._host = plugin_host
        self._manifest: ModelManifest = manifest
        self._plugin_id = plugin_id
        self._probability_output = probability_output

    @property
    def manifest(self) -> ModelManifest:
        return self._manifest

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    def predict_probabilities(self, features: Array | Sequence[float]) -> tuple[Array, float]:
        array = np.asarray(features, dtype=np.float32)
        if array.ndim == 1:
            array = array.reshape(1, FEATURE_COUNT)
        if array.ndim != 2 or array.shape[1] != FEATURE_COUNT:
            raise PluginSchemaError(
                f"grid anomaly features must have shape (N, {FEATURE_COUNT}), "
                f"got {array.shape}"
            )
        inference = self._host.infer(self._plugin_id, {"features": array})
        probabilities = np.asarray(
            inference.outputs[self._probability_output], dtype=np.float64
        )
        if probabilities.ndim != 2 or probabilities.shape[1] != CLASS_COUNT:
            raise PluginSchemaError(
                f"grid_anomaly_detector returned shape {probabilities.shape}, "
                f"expected (N, {CLASS_COUNT})"
            )
        return probabilities, float(inference.latency_ms)

    def classify(
        self,
        features: Array | Sequence[float],
        *,
        audit: GridConstraintAudit,
        estimate: StateEstimateResult,
        config: StateEstimationConfig | None = None,
    ) -> GridAnomalyClassification:
        """Run ONNX inference and apply deterministic physics guardrails."""
        probabilities, latency_ms = self.predict_probabilities(features)
        row = probabilities[0]
        mode, confidence, guardrail_applied, raw_mode = apply_grid_anomaly_guardrails(
            row, audit, estimate, config=config
        )
        probability_map: dict[str, float] = {
            str(label): float(row[index])
            for index, label in enumerate(GRID_ANOMALY_CLASSES)
        }
        return GridAnomalyClassification(
            plugin_id="grid_anomaly_detector",
            mode=mode,
            class_index=GRID_ANOMALY_CLASSES.index(mode),
            confidence=confidence,
            class_probabilities=probability_map,
            guardrail_applied=guardrail_applied,
            raw_mode=raw_mode,
            latency_ms=latency_ms,
        )


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Train and export GRIDMIND's 7th ONNX grid anomaly plugin"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/models"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--samples-per-class", type=int, default=DEFAULT_SAMPLES_PER_CLASS)
    args = parser.parse_args(argv)
    metrics = train_and_export_grid_anomaly_detector(
        args.output_dir,
        seed=args.seed,
        samples_per_class=args.samples_per_class,
    )
    print(
        f"grid_anomaly_detector: manifest={metrics.manifest_path} "
        f"macro_f1={metrics.macro_f1:.4f} min_recall={metrics.min_class_recall:.4f} "
        f"parity={metrics.onnx_parity_max_abs_diff:.2e} "
        f"p50={metrics.p50_latency_ms:.4f}ms p95={metrics.p95_latency_ms:.4f}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
