"""Module 2 Edge AI 5th ONNX plugin: multi-resistance fault classifier.

The classifier consumes a 12-dimensional, physics-grounded float32 vector
derived from live telemetry and the converged healthy base snapshot:

1. min voltage phase A/B/C (p.u.)
2. voltage phase spread (max phase-min phase)
3. maximum branch current ratio per phase A/B/C
4. zero-sequence current indicator (phase-magnitude imbalance)
5. negative-sequence current indicator (deviation from phase mean)
6. number of phases sagged below 0.85 p.u.
7. maximum branch current surge ratio
8. substation minimum voltage (p.u.)

Outputs are a 4-class probability tensor over ``HEALTHY``, ``SLG``, ``LL`` and
``THREE_PHASE``.  Training data combines bolted/low/medium/high-impedance
OpenDSS-consistent fault signatures (0.01-15 ohm) with normal overload/PV
transients so deterministic physics guardrails remain the primary authority.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
from gridmind.schemas import SourceModule, TelemetryFrame
from gridmind.simulation.opendss_engine import PowerFlowSnapshot

Array = np.ndarray[Any, Any]

PLUGIN_ID = "fault_classifier"
PLUGIN_VERSION = "1.0.0"
DEFAULT_SEED = 42
DEFAULT_SAMPLES_PER_CLASS = 600
N_ESTIMATORS = 80
MAX_DEPTH = 10

FAULT_CLASSIFIER_LABELS: tuple[str, ...] = ("HEALTHY", "SLG", "LL", "THREE_PHASE")
FAULT_CLASSIFIER_FEATURE_NAMES: tuple[str, ...] = (
    "min_v_phase_a_pu",
    "min_v_phase_b_pu",
    "min_v_phase_c_pu",
    "v_phase_spread_pu",
    "max_i_ratio_a",
    "max_i_ratio_b",
    "max_i_ratio_c",
    "i_zero_seq_ratio",
    "i_neg_seq_ratio",
    "sagged_phase_count",
    "max_branch_surge_ratio",
    "substation_min_v_pu",
)
FAULT_CLASSIFIER_FEATURE_COUNT = len(FAULT_CLASSIFIER_FEATURE_NAMES)


def _phase_voltage_minima(
    voltages: Mapping[str, Mapping[int, float]],
) -> tuple[float, float, float]:
    minima: dict[int, float] = {1: math.inf, 2: math.inf, 3: math.inf}
    for phases in voltages.values():
        for phase in (1, 2, 3):
            if phase in phases:
                minima[phase] = min(minima[phase], float(phases[phase]))
    resolved = tuple(
        float(minima[phase]) if math.isfinite(minima[phase]) else 1.0
        for phase in (1, 2, 3)
    )
    return resolved[0], resolved[1], resolved[2]


def extract_fault_feature_vector(
    frame: TelemetryFrame,
    base_snapshot: PowerFlowSnapshot,
    *,
    voltages: Mapping[str, Mapping[int, float]] | None = None,
) -> Array:
    """Return the canonical ``(1, 12)`` float32 feature vector for a frame."""
    voltage_map: dict[str, dict[int, float]] = {}
    if voltages is not None:
        voltage_map = {
            str(bus).lower(): {int(p): float(v) for p, v in phases.items()}
            for bus, phases in voltages.items()
        }
    else:
        for bus, measurement in frame.bus_measurements.items():
            if measurement.observed and measurement.phase_voltages_pu:
                voltage_map[str(bus).lower()] = {
                    int(p): float(v)
                    for p, v in measurement.phase_voltages_pu.items()
                }

    min_a, min_b, min_c = _phase_voltage_minima(voltage_map)
    phase_spread = max(min_a, min_b, min_c) - min(min_a, min_b, min_c)
    if phase_spread < 0.0:
        phase_spread = 0.0

    base_phase_currents: dict[str, Sequence[float]] = {
        str(name).lower(): [float(v) for v in currents]
        for name, currents in base_snapshot.branch_currents_a.items()
    }
    max_ratio_by_phase: list[float] = [1.0, 1.0, 1.0]
    max_zero_seq = 0.0
    max_neg_seq = 0.0
    worst_branch_surge = 1.0
    for branch, currents in frame.branch_currents_a.items():
        base = base_phase_currents.get(str(branch).lower())
        if not base or not currents:
            continue
        base_max = max(base)
        if base_max <= 1e-9:
            continue
        count = min(3, len(currents), len(base))
        ratios: list[float] = []
        for index in range(count):
            base_value = base[index] if base[index] > 1e-9 else base_max
            ratio = float(currents[index]) / base_value
            ratios.append(ratio)
            max_ratio_by_phase[index] = max(max_ratio_by_phase[index], ratio)
            worst_branch_surge = max(worst_branch_surge, ratio)
        if len(ratios) == 3:
            array = np.asarray(ratios, dtype=np.float64)
            maximum = float(max(array))
            minimum = float(min(array))
            mean = float(array.mean())
            if maximum > 1e-9:
                zero_proxy = (maximum - minimum) / maximum
                max_zero_seq = max(max_zero_seq, zero_proxy)
            if mean > 1e-9:
                neg_proxy = float(np.max(np.abs(array - mean))) / mean
                max_neg_seq = max(max_neg_seq, min(1.0, neg_proxy))

    sagged_phase_count = float(
        sum(1 for value in (min_a, min_b, min_c) if value < 0.85)
    )
    substation_bus = str(frame.metadata.get("substation_bus", "")).lower()
    if substation_bus and substation_bus in voltage_map:
        substation_min_v = float(min(voltage_map[substation_bus].values()))
    else:
        substation_min_v = float(min(min_a, min_b, min_c))

    values = (
        min_a,
        min_b,
        min_c,
        phase_spread,
        max_ratio_by_phase[0],
        max_ratio_by_phase[1],
        max_ratio_by_phase[2],
        float(np.clip(max_zero_seq, 0.0, 1.0)),
        float(np.clip(max_neg_seq, 0.0, 1.0)),
        sagged_phase_count,
        worst_branch_surge,
        substation_min_v,
    )
    return np.asarray([values], dtype=np.float32)


@dataclass(frozen=True)
class FaultClassifierResult:
    """One ONNX fault-classifier prediction."""

    label: str
    probabilities: tuple[float, ...]
    fault_confidence: float
    latency_ms: float


class FaultClassifier:
    """SHA-256 verified wrapper around the 5th ONNX plugin."""

    def __init__(
        self,
        plugin_host: OnnxPluginHost,
        manifest_path: Path | str,
        *,
        plugin_id: str = PLUGIN_ID,
    ) -> None:
        path = Path(manifest_path)
        manifest: ModelManifest = plugin_host.load_plugin(path)
        if manifest.plugin_id != plugin_id:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match '{plugin_id}'"
            )
        if manifest.inputs[0].shape != [None, FAULT_CLASSIFIER_FEATURE_COUNT]:
            raise ValueError(
                "fault_classifier manifest input shape must be "
                f"[None, {FAULT_CLASSIFIER_FEATURE_COUNT}]"
            )
        if manifest.inputs[0].feature_names not in (
            None,
            list(FAULT_CLASSIFIER_FEATURE_NAMES),
        ):
            raise ValueError("fault_classifier manifest feature_names mismatch")
        probability_output = next(
            (
                spec.name
                for spec in manifest.outputs
                if len(spec.shape) == 2
                and spec.dtype in ("float32", "float64")
                and spec.shape[1] == len(FAULT_CLASSIFIER_LABELS)
            ),
            None,
        )
        if probability_output is None:
            raise ValueError(
                "fault_classifier manifest must declare a 4-class probability output"
            )
        self._host = plugin_host
        self._manifest = manifest
        self._plugin_id = plugin_id
        self._probability_output = probability_output

    @property
    def manifest(self) -> ModelManifest:
        return self._manifest

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    def classify(
        self,
        frame: TelemetryFrame,
        base_snapshot: PowerFlowSnapshot,
        *,
        voltages: Mapping[str, Mapping[int, float]] | None = None,
    ) -> FaultClassifierResult:
        vector = extract_fault_feature_vector(
            frame, base_snapshot, voltages=voltages
        )
        inference = self._host.infer(self._plugin_id, {"features": vector})
        probabilities = np.asarray(
            inference.outputs[self._probability_output], dtype=np.float64
        )
        if probabilities.shape != (1, len(FAULT_CLASSIFIER_LABELS)):
            raise PluginSchemaError(
                f"fault_classifier returned shape {probabilities.shape}, expected "
                f"(1, {len(FAULT_CLASSIFIER_LABELS)})"
            )
        row = probabilities[0]
        label_index = int(np.argmax(row))
        label = FAULT_CLASSIFIER_LABELS[label_index]
        fault_confidence = float(np.clip(1.0 - float(row[0]), 0.0, 1.0))
        return FaultClassifierResult(
            label=label,
            probabilities=tuple(float(value) for value in row),
            fault_confidence=fault_confidence,
            latency_ms=float(inference.latency_ms),
        )


@dataclass(frozen=True)
class FaultDatasetBundle:
    """Synthetic 12-feature fault-classifier dataset."""

    features: Array
    labels: Array


class FaultClassifierTrainingMetrics(BaseModel):
    """Held-out metrics and ONNX parity for the 5th edge plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    macro_f1: float
    macro_precision: float
    macro_recall: float
    per_class_recall: dict[str, float]
    min_class_recall: float
    onnx_parity_max_abs_diff: float
    n_train: int
    n_test: int
    manifest_path: Path


def _normalized_proxies(ratios: Sequence[float]) -> tuple[float, float]:
    array = np.asarray([max(0.0, float(value)) for value in ratios], dtype=np.float64)
    maximum = float(array.max()) if array.size else 1.0
    minimum = float(array.min()) if array.size else 1.0
    mean = float(array.mean()) if array.size else 1.0
    zero_proxy = (maximum - minimum) / max(maximum, 1e-9)
    neg_proxy = float(np.max(np.abs(array - mean))) / max(mean, 1e-9)
    return float(np.clip(zero_proxy, 0.0, 1.0)), float(np.clip(neg_proxy, 0.0, 1.0))


def _synthetic_vector(
    *,
    phase_voltages: tuple[float, float, float],
    phase_ratios: tuple[float, float, float],
    zero_seq: float,
    neg_seq: float,
    substation_v: float,
) -> tuple[float, ...]:
    min_a, min_b, min_c = phase_voltages
    spread = max(min_a, min_b, min_c) - min(min_a, min_b, min_c)
    sagged = float(sum(1 for value in phase_voltages if value < 0.85))
    return (
        float(min_a),
        float(min_b),
        float(min_c),
        float(max(0.0, spread)),
        float(phase_ratios[0]),
        float(phase_ratios[1]),
        float(phase_ratios[2]),
        float(np.clip(zero_seq, 0.0, 1.0)),
        float(np.clip(neg_seq, 0.0, 1.0)),
        sagged,
        float(max(1.0, *phase_ratios)),
        float(substation_v),
    )


def _healthy_sample(rng: np.random.Generator) -> tuple[float, ...]:
    if float(rng.random()) < 0.70:
        surge = float(rng.uniform(0.55, 2.05))
        # Heavy feeder loading depresses the phase minima while currents rise.
        base_voltage = max(
            0.90,
            min(1.03, 1.05 - 0.052 * surge - float(rng.uniform(0.0, 0.012))),
        )
        voltage_spread = float(rng.uniform(0.002, 0.082))
        # Feeder phase minima often show one lower phase (single-phase lateral
        # loading) with two near-nominal phases, even while phase-max currents
        # stay nearly balanced.
        low_phase = int(rng.integers(0, 3))
        center_offsets = [0.0, 0.0, 0.0]
        for phase in range(3):
            if phase == low_phase:
                center_offsets[phase] = -0.5 * voltage_spread
            else:
                center_offsets[phase] = 0.5 * voltage_spread * float(
                    rng.uniform(0.15, 1.0)
                )
        phase_voltages = (
            float(np.clip(base_voltage + center_offsets[0], 0.90, 1.04)),
            float(np.clip(base_voltage + center_offsets[1], 0.90, 1.04)),
            float(np.clip(base_voltage + center_offsets[2], 0.90, 1.04)),
        )
        ratio_spread = 0.012
    else:
        surge = float(rng.uniform(0.55, 1.30))
        base_voltage = float(rng.uniform(0.98, 1.055))
        voltage_spread = float(rng.uniform(0.002, 0.055))
        raw_offsets = (
            float(rng.uniform(-0.5, 0.5) * voltage_spread),
            float(rng.uniform(-0.5, 0.5) * voltage_spread),
            float(rng.uniform(-0.5, 0.5) * voltage_spread),
        )
        offset_center = sum(raw_offsets) / 3.0
        phase_voltages = (
            float(np.clip(base_voltage + raw_offsets[0] - offset_center, 0.94, 1.06)),
            float(np.clip(base_voltage + raw_offsets[1] - offset_center, 0.94, 1.06)),
            float(np.clip(base_voltage + raw_offsets[2] - offset_center, 0.94, 1.06)),
        )
        ratio_spread = 0.012
    phase_ratios = (
        float(np.clip(surge * (1.0 + rng.normal(0.0, ratio_spread)), 0.35, 2.10)),
        float(np.clip(surge * (1.0 + rng.normal(0.0, ratio_spread)), 0.35, 2.10)),
        float(np.clip(surge * (1.0 + rng.normal(0.0, ratio_spread)), 0.35, 2.10)),
    )
    # Existing unbalanced single-phase laterals produce independent aggregate
    # per-branch imbalance in healthy states even when phase-max ratios are equal.
    zero_seq = float(rng.uniform(0.01, 0.56))
    neg_seq = float(np.clip(0.78 * zero_seq + rng.normal(0.0, 0.03), 0.01, 0.46))
    substation_v = float(rng.uniform(0.985, 1.01))
    return _synthetic_vector(
        phase_voltages=phase_voltages,
        phase_ratios=phase_ratios,
        zero_seq=zero_seq,
        neg_seq=neg_seq,
        substation_v=substation_v,
    )


def _slg_sample(rng: np.random.Generator) -> tuple[float, ...]:
    fault_phase = int(rng.integers(0, 3))
    severity = float(rng.random())
    if severity < 0.30:
        fault_ratio = float(rng.uniform(5.0, 30.0))
        fault_voltage = float(rng.uniform(0.01, 0.55))
    elif severity < 0.60:
        fault_ratio = float(rng.uniform(2.6, 6.0))
        fault_voltage = float(rng.uniform(0.50, 0.86))
    else:
        fault_ratio = float(rng.uniform(1.45, 2.90))
        fault_voltage = float(rng.uniform(0.86, 0.99))
    voltages = [float(rng.uniform(0.97, 1.04)) for _ in range(3)]
    voltages[fault_phase] = fault_voltage
    ratios = [float(rng.uniform(0.98, 1.18)) for _ in range(3)]
    ratios[fault_phase] = fault_ratio
    zero_seq, neg_seq = _normalized_proxies(ratios)
    return _synthetic_vector(
        phase_voltages=(voltages[0], voltages[1], voltages[2]),
        phase_ratios=(ratios[0], ratios[1], ratios[2]),
        zero_seq=float(np.clip(zero_seq + rng.uniform(0.0, 0.07), 0.0, 1.0)),
        neg_seq=float(np.clip(neg_seq + rng.uniform(-0.03, 0.05), 0.0, 1.0)),
        substation_v=float(rng.uniform(0.98, 1.005)),
    )


def _ll_sample(rng: np.random.Generator) -> tuple[float, ...]:
    healthy_phase = int(rng.integers(0, 3))
    fault_phases = [phase for phase in range(3) if phase != healthy_phase]
    severity = float(rng.random())
    if severity < 0.30:
        high = float(rng.uniform(5.0, 35.0))
        low = float(rng.uniform(3.0, 25.0))
        voltages_fault = (
            float(rng.uniform(0.02, 0.65)),
            float(rng.uniform(0.02, 0.65)),
        )
    elif severity < 0.60:
        high = float(rng.uniform(2.5, 8.0))
        low = float(rng.uniform(2.0, 6.0))
        voltages_fault = (
            float(rng.uniform(0.55, 0.90)),
            float(rng.uniform(0.50, 0.88)),
        )
    else:
        high = float(rng.uniform(1.65, 3.2))
        low = float(rng.uniform(1.5, 2.9))
        voltages_fault = (
            float(rng.uniform(0.86, 0.99)),
            float(rng.uniform(0.86, 0.99)),
        )
    ratios = [float(rng.uniform(1.0, 1.25)) for _ in range(3)]
    voltages = [float(rng.uniform(0.97, 1.04)) for _ in range(3)]
    ratios[fault_phases[0]] = high
    ratios[fault_phases[1]] = low
    voltages[fault_phases[0]] = voltages_fault[0]
    voltages[fault_phases[1]] = voltages_fault[1]
    zero_seq, neg_seq = _normalized_proxies(ratios)
    return _synthetic_vector(
        phase_voltages=(voltages[0], voltages[1], voltages[2]),
        phase_ratios=(ratios[0], ratios[1], ratios[2]),
        zero_seq=float(np.clip(zero_seq + rng.uniform(0.0, 0.08), 0.0, 1.0)),
        neg_seq=float(np.clip(neg_seq + rng.uniform(0.0, 0.06), 0.0, 1.0)),
        substation_v=float(rng.uniform(0.98, 1.005)),
    )


def _three_phase_sample(rng: np.random.Generator) -> tuple[float, ...]:
    severity = float(rng.random())
    if severity < 0.35:
        ratio_base = float(rng.uniform(5.0, 35.0))
        voltage_base = float(rng.uniform(0.01, 0.55))
        ratio_spread = 0.05
        voltage_spread = 0.02
    elif severity < 0.65:
        ratio_base = float(rng.uniform(2.5, 7.0))
        voltage_base = float(rng.uniform(0.55, 0.86))
        ratio_spread = 0.05
        voltage_spread = 0.025
    else:
        ratio_base = float(rng.uniform(1.55, 2.25))
        voltage_base = float(rng.uniform(0.955, 0.999))
        ratio_spread = 0.05
        voltage_spread = 0.02
    phase_voltages = (
        float(np.clip(voltage_base + rng.normal(0.0, voltage_spread), 0.01, 1.03)),
        float(np.clip(voltage_base + rng.normal(0.0, voltage_spread), 0.01, 1.03)),
        float(np.clip(voltage_base + rng.normal(0.0, voltage_spread), 0.01, 1.03)),
    )
    phase_ratios = (
        float(np.clip(ratio_base * (1.0 + rng.normal(0.0, ratio_spread)), 1.2, 40.0)),
        float(np.clip(ratio_base * (1.0 + rng.normal(0.0, ratio_spread)), 1.2, 40.0)),
        float(np.clip(ratio_base * (1.0 + rng.normal(0.0, ratio_spread)), 1.2, 40.0)),
    )
    zero_seq, neg_seq = _normalized_proxies(phase_ratios)
    zero_seq = float(np.clip(zero_seq + rng.uniform(0.0, 0.08), 0.0, 0.45))
    neg_seq = float(np.clip(neg_seq + rng.uniform(0.0, 0.05), 0.0, 0.32))
    return _synthetic_vector(
        phase_voltages=phase_voltages,
        phase_ratios=phase_ratios,
        zero_seq=zero_seq,
        neg_seq=neg_seq,
        substation_v=float(rng.uniform(0.98, 1.005)),
    )


_SAMPLE_BY_CLASS = {
    "HEALTHY": _healthy_sample,
    "SLG": _slg_sample,
    "LL": _ll_sample,
    "THREE_PHASE": _three_phase_sample,
}


def generate_fault_classifier_dataset(
    *,
    seed: int = DEFAULT_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
) -> FaultDatasetBundle:
    """Generate the deterministic 2,400-sample physics-calibrated dataset."""
    if samples_per_class <= 0:
        raise ValueError("samples_per_class must be positive")
    rng = np.random.Generator(np.random.PCG64(seed))
    rows: list[tuple[float, ...]] = []
    labels: list[int] = []
    for class_index, label in enumerate(FAULT_CLASSIFIER_LABELS):
        sampler = _SAMPLE_BY_CLASS[label]
        for _ in range(samples_per_class):
            rows.append(sampler(rng))
            labels.append(class_index)
    return FaultDatasetBundle(
        features=np.asarray(rows, dtype=np.float32),
        labels=np.asarray(labels, dtype=np.int64),
    )


def train_and_export_fault_classifier(
    output_dir: Path,
    *,
    seed: int = DEFAULT_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
    tolerance_parity: float = 1e-4,
    min_macro_f1: float = 0.96,
    min_class_recall: float = 0.94,
) -> FaultClassifierTrainingMetrics:
    """Train, validate and export the SHA-256 verified 5th ONNX plugin."""
    bundle = generate_fault_classifier_dataset(
        seed=seed, samples_per_class=samples_per_class
    )
    features_train, features_test, labels_train, labels_test = train_test_split(
        bundle.features,
        bundle.labels,
        test_size=0.2,
        random_state=seed,
        stratify=bundle.labels,
    )
    classifier = RandomForestClassifier(
        n_estimators=N_ESTIMATORS,
        max_depth=MAX_DEPTH,
        random_state=seed,
        n_jobs=1,
    )
    pipeline = Pipeline([("scaler", StandardScaler()), ("clf", classifier)])
    pipeline.fit(features_train, labels_train)
    predicted = np.asarray(pipeline.predict(features_test), dtype=np.int64)
    actual = np.asarray(labels_test, dtype=np.int64)
    class_count = len(FAULT_CLASSIFIER_LABELS)
    confusion = np.zeros((class_count, class_count), dtype=np.int64)
    for true_label, predicted_label in zip(actual, predicted, strict=True):
        confusion[int(true_label), int(predicted_label)] += 1
    per_class_recall: dict[str, float] = {}
    per_class_precision: dict[str, float] = {}
    per_class_f1: list[float] = []
    for index, label in enumerate(FAULT_CLASSIFIER_LABELS):
        tp = float(confusion[index, index])
        support = float(confusion[index, :].sum())
        predicted_count = float(confusion[:, index].sum())
        recall = tp / support if support > 0.0 else 0.0
        precision = tp / predicted_count if predicted_count > 0.0 else 0.0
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
            f"fault_classifier macro-F1 {macro_f1:.4f} below required {min_macro_f1:.4f}"
        )
    if min_recall < min_class_recall:
        raise RuntimeError(
            f"fault_classifier minimum class recall {min_recall:.4f} below "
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
        "max_onnx_parity_abs_diff": 0.0,
    }
    for label in FAULT_CLASSIFIER_LABELS:
        metadata[f"holdout_recall_{label}"] = per_class_recall[label]
    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id=PLUGIN_ID,
        version=PLUGIN_VERSION,
        module_owner=SourceModule.FAULT_FLISR,
        description=(
            "Physics-grounded 12-feature multi-resistance fault classifier "
            "(HEALTHY, SLG, LL, THREE_PHASE; 0.01-15 ohm + normal transients)"
        ),
        n_features=FAULT_CLASSIFIER_FEATURE_COUNT,
        feature_names=list(FAULT_CLASSIFIER_FEATURE_NAMES),
        output_dir=output_dir,
        dtype="float32",
        metadata=metadata,
        options={id(classifier): {"zipmap": False}},
    )
    model_path = output_dir / f"{PLUGIN_ID}.onnx"
    session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    probability_output = next(
        (
            node.name
            for node in session.get_outputs()
            if len(node.shape) == 2 and node.shape[1] == len(FAULT_CLASSIFIER_LABELS)
        ),
        None,
    )
    if probability_output is None:
        raise RuntimeError("exported fault_classifier ONNX has no 4-class probability output")
    sklearn_probabilities = pipeline.predict_proba(features_test)
    onnx_probabilities = np.asarray(
        session.run([probability_output], {"features": features_test})[0],
        dtype=np.float64,
    )
    if onnx_probabilities.shape != sklearn_probabilities.shape:
        raise RuntimeError(
            f"fault_classifier ONNX parity shape mismatch: {onnx_probabilities.shape} "
            f"vs {sklearn_probabilities.shape}"
        )
    parity = float(np.max(np.abs(onnx_probabilities - sklearn_probabilities)))
    if parity > tolerance_parity:
        raise RuntimeError(
            f"fault_classifier ONNX parity {parity:.3e} exceeds {tolerance_parity:.1e}"
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["metadata"]["max_onnx_parity_abs_diff"] = parity
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return FaultClassifierTrainingMetrics(
        macro_f1=macro_f1,
        macro_precision=macro_precision,
        macro_recall=macro_recall,
        per_class_recall=per_class_recall,
        min_class_recall=min_recall,
        onnx_parity_max_abs_diff=parity,
        n_train=int(labels_train.size),
        n_test=int(labels_test.size),
        manifest_path=manifest_path,
    )
