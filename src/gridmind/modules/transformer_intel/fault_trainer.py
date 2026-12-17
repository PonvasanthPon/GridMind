"""Deterministic physics-grounded 5-mode transformer fault classifier training.

Generates a balanced synthetic dataset from IEEE C57.91 Clause 7 thermal
physics for the five ``TransformerFaultMode`` regimes:

* ``NORMAL`` - healthy cooling, normal loading/ambient, realistic feeder
  unbalance envelope, small RTD noise and no impossible sensor jumps;
* ``OVERLOAD_RAMP`` - sustained load factor above 1.0 with a healthy cooling
  system (near-zero thermal residual) and a positive hot-spot rate of rise;
* ``COOLING_DEGRADATION`` - degraded cooling efficiency at moderate load,
  producing a positive hot-spot residual against the healthy thermal shadow;
* ``PHASE_UNBALANCE_STRESS`` - excessive NEMA current unbalance and negative-
  sequence ratio causing localized winding / neutral stress;
* ``SENSOR_FAULT_OR_DRIFT`` - stuck/flatline RTD, physically inconsistent
  negative temperature residual, or an impossible single-step temperature jump.

The ``StandardScaler + RandomForestClassifier`` pipeline is exported to
``transformer_fault_mode.onnx`` with a SHA-256 verified manifest via
:func:`gridmind.edge_runtime.export_sklearn_to_onnx_plugin`.
"""

from __future__ import annotations

import argparse
import json
import math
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

from gridmind.edge_runtime import export_sklearn_to_onnx_plugin
from gridmind.modules.transformer_intel.features import (
    FAULT_MODE_CLASSES,
    FAULT_MODE_FEATURE_COUNT,
    FAULT_MODE_FEATURE_NAMES,
    extract_fault_mode_feature_vector,
)
from gridmind.schemas import SourceModule, TransformerFaultMode
from gridmind.simulation.thermal_model import C5791Config, aging_acceleration_factor

PLUGIN_ID = "transformer_fault_mode"
PLUGIN_VERSION = "1.0.0"
DEFAULT_SAMPLES_PER_CLASS = 500
DEFAULT_TRAINING_SEED = 42
N_ESTIMATORS = 80
MAX_DEPTH = 10

Array = np.ndarray[Any, Any]


@dataclass(frozen=True)
class FaultDatasetBundle:
    """Generated 10-feature matrix and integer ``TransformerFaultMode`` labels."""

    features: Array
    labels: Array


class FaultModeTrainingMetrics(BaseModel):
    """Held-out evaluation and ONNX parity of the 5-mode classifier."""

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


def _healthy_temperatures(
    load_factor_k: float, ambient_c: float, config: C5791Config
) -> tuple[float, float, float, float]:
    """Return ``(top_oil_c, hot_spot_c, top_oil_rise_c, gradient_c)``."""
    ratio = (load_factor_k**2 * config.loss_ratio_r + 1.0) / (
        config.loss_ratio_r + 1.0
    )
    top_oil_rise = float(config.rated_top_oil_rise_c * ratio**config.oil_exp_n)
    gradient = float(
        config.rated_hotspot_grad_c * load_factor_k ** (2.0 * config.winding_exp_m)
    )
    top_oil = ambient_c + top_oil_rise
    return top_oil, top_oil + gradient, top_oil_rise, gradient


def _log1p_faa(hot_spot_c: float, config: C5791Config) -> float:
    safe_hot_spot = max(-200.0, hot_spot_c)
    return math.log1p(max(0.0, aging_acceleration_factor(safe_hot_spot, config)))


def _vector(
    *,
    load_factor_k: float,
    top_oil_c: float,
    hot_spot_c: float,
    thermal_residual_c: float,
    d_hotspot_dt_c_per_hr: float,
    phase_unbalance_pct: float,
    neg_seq_ratio: float,
    sensor_delta_abs_c: float,
    config: C5791Config,
) -> tuple[float, ...]:
    # Reuse the exact production feature builder so training and serving cannot drift.
    features = extract_fault_mode_feature_vector(
        load_factor_k=load_factor_k,
        top_oil_c=top_oil_c,
        hot_spot_c=hot_spot_c,
        thermal_residual_c=thermal_residual_c,
        d_hotspot_dt_c_per_hr=d_hotspot_dt_c_per_hr,
        log1p_faa=_log1p_faa(hot_spot_c, config),
        phase_unbalance_pct=phase_unbalance_pct,
        neg_seq_ratio=neg_seq_ratio,
        sensor_delta_abs_c=sensor_delta_abs_c,
    )
    return tuple(float(value) for value in features[0])


def _sample_normal(rng: np.random.Generator, config: C5791Config) -> tuple[float, ...]:
    ambient = float(rng.uniform(18.0, 38.0))
    load_k = float(rng.uniform(0.20, 1.02))
    top_oil, hot_spot, _rise, _grad = _healthy_temperatures(load_k, ambient, config)
    residual = float(np.clip(rng.normal(0.0, 0.85), -2.5, 2.5))
    top_oil_meas = top_oil + float(np.clip(rng.normal(0.0, 0.45), -1.2, 1.2))
    hot_spot_meas = hot_spot + residual
    rate_hr = float(np.clip(rng.normal(0.0, 6.0), -25.0, 25.0))
    # Mostly normal diurnal sensor movement; a small fraction near steady state.
    if float(rng.random()) < 0.18:
        sensor_delta = float(rng.uniform(0.0, 0.25))
        residual = float(np.clip(residual, -0.8, 0.8))
        hot_spot_meas = hot_spot + residual
    else:
        sensor_delta = float(np.clip(abs(rng.normal(0.0, 1.4)), 0.15, 4.8))
    unbalance = float(rng.uniform(0.2, 42.0))
    neg_seq = float(rng.uniform(0.005, 0.20 + 0.002 * unbalance))
    return _vector(
        load_factor_k=load_k,
        top_oil_c=top_oil_meas,
        hot_spot_c=hot_spot_meas,
        thermal_residual_c=residual,
        d_hotspot_dt_c_per_hr=rate_hr,
        phase_unbalance_pct=unbalance,
        neg_seq_ratio=min(0.30, neg_seq),
        sensor_delta_abs_c=sensor_delta,
        config=config,
    )


def _sample_overload(rng: np.random.Generator, config: C5791Config) -> tuple[float, ...]:
    ambient = float(rng.uniform(18.0, 40.0))
    if float(rng.random()) < 0.12:
        load_k = float(rng.uniform(1.85, 2.80))
    else:
        load_k = float(rng.uniform(1.06, 1.80))
    top_oil, hot_spot, _rise, _grad = _healthy_temperatures(load_k, ambient, config)
    residual = float(np.clip(rng.normal(0.2, 1.25), -2.5, 3.5))
    top_oil_meas = top_oil + float(np.clip(rng.normal(0.0, 0.7), -2.0, 2.0))
    hot_spot_meas = hot_spot + residual
    rate_hr = (
        float(rng.uniform(1.0, 130.0))
        if float(rng.random()) < 0.82
        else float(rng.uniform(-45.0, -0.5))
    )
    sensor_delta = float(np.clip(abs(rng.normal(0.0, 2.0)), 0.15, 8.0))
    unbalance = float(rng.uniform(0.5, 40.0))
    neg_seq = float(rng.uniform(0.005, 0.28))
    return _vector(
        load_factor_k=load_k,
        top_oil_c=top_oil_meas,
        hot_spot_c=hot_spot_meas,
        thermal_residual_c=residual,
        d_hotspot_dt_c_per_hr=rate_hr,
        phase_unbalance_pct=unbalance,
        neg_seq_ratio=min(0.30, neg_seq),
        sensor_delta_abs_c=sensor_delta,
        config=config,
    )


def _sample_cooling(rng: np.random.Generator, config: C5791Config) -> tuple[float, ...]:
    ambient = float(rng.uniform(18.0, 38.0))
    load_k = float(rng.uniform(0.50, 1.05))
    cooling_eta = float(rng.uniform(0.52, 0.90))
    _healthy_top, healthy_hot, top_rise, gradient = _healthy_temperatures(
        load_k, ambient, config
    )
    for _ in range(200):
        estimated_residual = top_rise * (1.0 / cooling_eta - 1.0)
        if estimated_residual >= 4.2:
            break
        cooling_eta = float(rng.uniform(0.52, 0.92))
    real_top = ambient + top_rise / cooling_eta
    real_hot = real_top + gradient
    # Positive hot-spot residual against the healthy C57.91 shadow.
    thermal_residual = float(np.clip(real_hot - healthy_hot + rng.normal(0.0, 0.35), 4.2, 45.0))
    top_oil_meas = real_top + float(np.clip(rng.normal(0.0, 0.5), -1.5, 1.5))
    hot_spot_meas = healthy_hot + thermal_residual
    rate_hr = float(rng.uniform(0.5, 28.0))
    sensor_delta = float(np.clip(abs(rng.normal(0.0, 1.5)), 0.25, 6.5))
    unbalance = float(rng.uniform(0.5, 35.0))
    neg_seq = float(rng.uniform(0.005, 0.22))
    return _vector(
        load_factor_k=load_k,
        top_oil_c=top_oil_meas,
        hot_spot_c=hot_spot_meas,
        thermal_residual_c=thermal_residual,
        d_hotspot_dt_c_per_hr=rate_hr,
        phase_unbalance_pct=unbalance,
        neg_seq_ratio=neg_seq,
        sensor_delta_abs_c=sensor_delta,
        config=config,
    )


def _sample_phase_stress(
    rng: np.random.Generator, config: C5791Config
) -> tuple[float, ...]:
    ambient = float(rng.uniform(18.0, 38.0))
    load_k = float(rng.uniform(0.80, 1.35))
    top_oil, hot_spot, _rise, _grad = _healthy_temperatures(load_k, ambient, config)
    residual = float(np.clip(rng.normal(0.0, 1.15), -2.5, 2.5))
    top_oil_meas = top_oil + float(np.clip(rng.normal(0.0, 0.5), -1.5, 1.5))
    hot_spot_meas = hot_spot + residual
    rate_hr = float(rng.uniform(-10.0, 35.0))
    sensor_delta = float(np.clip(abs(rng.normal(0.0, 1.6)), 0.25, 6.0))
    unbalance = float(rng.uniform(48.0, 80.0))
    neg_seq = float(rng.uniform(0.42, 0.95))
    return _vector(
        load_factor_k=load_k,
        top_oil_c=top_oil_meas,
        hot_spot_c=hot_spot_meas,
        thermal_residual_c=residual,
        d_hotspot_dt_c_per_hr=rate_hr,
        phase_unbalance_pct=unbalance,
        neg_seq_ratio=neg_seq,
        sensor_delta_abs_c=sensor_delta,
        config=config,
    )


def _sample_sensor_fault(
    rng: np.random.Generator, config: C5791Config
) -> tuple[float, ...]:
    ambient = float(rng.uniform(20.0, 38.0))
    load_k = float(rng.uniform(0.35, 1.25))
    healthy_top, healthy_hot, _rise, gradient = _healthy_temperatures(
        load_k, ambient, config
    )
    subtype = int(rng.integers(0, 3))
    if subtype == 0:
        # Stuck/flatline RTD while the expected thermal state changes.
        drift_amount = float(rng.uniform(8.0, 35.0))
        top_oil_meas = max(20.0, healthy_top - drift_amount)
        hot_spot_meas = top_oil_meas + max(8.0, gradient - float(rng.uniform(0.0, 4.0)))
        thermal_residual = hot_spot_meas - healthy_hot
        if thermal_residual > -4.0:
            thermal_residual = -4.0 - float(rng.uniform(0.5, 6.0))
            hot_spot_meas = healthy_hot + thermal_residual
        rate_hr = float(rng.uniform(-0.2, 0.2))
        sensor_delta = float(rng.uniform(0.0, 0.2))
    elif subtype == 1:
        # Negative drift / calibration offset on temperature channels.
        offset = float(rng.uniform(12.0, 40.0))
        top_oil_meas = healthy_top - offset * float(rng.uniform(0.75, 1.0))
        hot_spot_meas = healthy_hot - offset
        thermal_residual = hot_spot_meas - healthy_hot
        rate_hr = float(rng.uniform(-8.0, 8.0))
        sensor_delta = float(np.clip(abs(rng.normal(0.0, 1.1)), 0.25, 4.5))
    else:
        # Impossible positive step jump in one 15-minute telemetry interval.
        jump = float(rng.uniform(20.0, 45.0))
        residual = float(rng.uniform(8.0, 35.0))
        top_oil_meas = healthy_top + jump
        hot_spot_meas = healthy_hot + residual
        thermal_residual = residual
        rate_hr = float(rng.uniform(45.0, 220.0))
        sensor_delta = jump
    unbalance = float(rng.uniform(0.5, 35.0))
    neg_seq = float(rng.uniform(0.005, 0.20))
    return _vector(
        load_factor_k=load_k,
        top_oil_c=top_oil_meas,
        hot_spot_c=hot_spot_meas,
        thermal_residual_c=thermal_residual,
        d_hotspot_dt_c_per_hr=rate_hr,
        phase_unbalance_pct=unbalance,
        neg_seq_ratio=neg_seq,
        sensor_delta_abs_c=sensor_delta,
        config=config,
    )


_SAMPLER_BY_MODE = {
    TransformerFaultMode.NORMAL: _sample_normal,
    TransformerFaultMode.OVERLOAD_RAMP: _sample_overload,
    TransformerFaultMode.COOLING_DEGRADATION: _sample_cooling,
    TransformerFaultMode.PHASE_UNBALANCE_STRESS: _sample_phase_stress,
    TransformerFaultMode.SENSOR_FAULT_OR_DRIFT: _sample_sensor_fault,
}


def generate_fault_mode_dataset(
    *,
    seed: int = DEFAULT_TRAINING_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
    thermal_config: C5791Config | None = None,
) -> FaultDatasetBundle:
    """Generate a balanced deterministic 5-class dataset (default 2,500 rows)."""
    if samples_per_class <= 0:
        raise ValueError("samples_per_class must be positive")
    config = thermal_config if thermal_config is not None else C5791Config()
    rng = np.random.Generator(np.random.PCG64(seed))
    rows: list[tuple[float, ...]] = []
    labels: list[int] = []
    for class_index, mode in enumerate(FAULT_MODE_CLASSES):
        sampler = _SAMPLER_BY_MODE[mode]
        for _ in range(samples_per_class):
            rows.append(sampler(rng, config))
            labels.append(class_index)
    features = np.asarray(rows, dtype=np.float32)
    return FaultDatasetBundle(
        features=features,
        labels=np.asarray(labels, dtype=np.int64),
    )


def train_and_export_transformer_fault_mode(
    output_dir: Path,
    *,
    seed: int = DEFAULT_TRAINING_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
    thermal_config: C5791Config | None = None,
    tolerance_parity: float = 1e-4,
    min_macro_f1: float = 0.94,
    min_class_recall: float = 0.90,
) -> FaultModeTrainingMetrics:
    """Train, validate and export the 5-mode ONNX classifier with SHA-256 manifest."""
    bundle = generate_fault_mode_dataset(
        seed=seed,
        samples_per_class=samples_per_class,
        thermal_config=thermal_config,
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
    class_count = len(FAULT_MODE_CLASSES)
    confusion = np.zeros((class_count, class_count), dtype=np.int64)
    for true_label, predicted_label in zip(actual, predicted, strict=True):
        confusion[int(true_label), int(predicted_label)] += 1
    per_class_recall: dict[str, float] = {}
    per_class_precision: dict[str, float] = {}
    per_class_f1: list[float] = []
    for index, mode in enumerate(FAULT_MODE_CLASSES):
        true_positive = float(confusion[index, index])
        actual_total = float(confusion[index, :].sum())
        predicted_total = float(confusion[:, index].sum())
        recall = true_positive / actual_total if actual_total > 0.0 else 0.0
        precision = true_positive / predicted_total if predicted_total > 0.0 else 0.0
        f1 = (
            2.0 * precision * recall / (precision + recall)
            if (precision + recall) > 0.0
            else 0.0
        )
        per_class_recall[mode.value] = recall
        per_class_precision[mode.value] = precision
        per_class_f1.append(f1)
    recall_macro = float(np.mean(list(per_class_recall.values())))
    precision_macro = float(np.mean(list(per_class_precision.values())))
    macro_f1 = float(np.mean(np.asarray(per_class_f1, dtype=np.float64)))
    min_recall = min(per_class_recall.values())
    if macro_f1 < min_macro_f1:
        raise RuntimeError(
            f"5-mode classifier macro-F1 {macro_f1:.4f} below required {min_macro_f1:.4f}"
        )
    if min_recall < min_class_recall:
        raise RuntimeError(
            f"5-mode classifier minimum class recall {min_recall:.4f} below "
            f"required {min_class_recall:.4f}"
        )

    metadata: dict[str, str | int | float | bool] = {
        "training_seed": seed,
        "samples_per_class": samples_per_class,
        "total_samples": int(bundle.features.shape[0]),
        "n_train": int(labels_train.size),
        "n_test": int(labels_test.size),
        "holdout_macro_f1": macro_f1,
        "holdout_macro_precision": precision_macro,
        "holdout_macro_recall": recall_macro,
        "holdout_min_class_recall": min_recall,
        "n_estimators": N_ESTIMATORS,
        "max_depth": MAX_DEPTH,
        "model": "StandardScaler+RandomForestClassifier(80, depth 10)",
        "max_onnx_parity_abs_diff": 0.0,
    }
    for mode in FAULT_MODE_CLASSES:
        metadata[f"holdout_recall_{mode.value}"] = per_class_recall[mode.value]

    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id=PLUGIN_ID,
        version=PLUGIN_VERSION,
        module_owner=SourceModule.TRANSFORMER_INTEL,
        description=(
            "Physics-grounded 5-mode distribution transformer fault classifier "
            "(NORMAL, OVERLOAD_RAMP, COOLING_DEGRADATION, "
            "PHASE_UNBALANCE_STRESS, SENSOR_FAULT_OR_DRIFT)"
        ),
        n_features=FAULT_MODE_FEATURE_COUNT,
        feature_names=list(FAULT_MODE_FEATURE_NAMES),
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
            if len(node.shape) == 2
            and (node.shape[1] == len(FAULT_MODE_CLASSES) or node.shape[1] is None)
        ),
        None,
    )
    if probability_output is None:
        raise RuntimeError("exported fault-mode ONNX graph has no probability output")
    sklearn_probabilities = pipeline.predict_proba(features_test)
    onnx_probabilities = np.asarray(
        session.run([probability_output], {"features": features_test})[0],
        dtype=np.float64,
    )
    if onnx_probabilities.shape != sklearn_probabilities.shape:
        raise RuntimeError(
            f"ONNX parity shape mismatch: {onnx_probabilities.shape} vs "
            f"{sklearn_probabilities.shape}"
        )
    parity = float(np.max(np.abs(onnx_probabilities - sklearn_probabilities)))
    if parity > tolerance_parity:
        raise RuntimeError(
            f"ONNX parity max abs diff {parity:.3e} exceeds {tolerance_parity:.1e}"
        )
    # Persist the measured parity in the manifest metadata without changing graph info.
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["metadata"]["max_onnx_parity_abs_diff"] = parity
    manifest_path.write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )

    return FaultModeTrainingMetrics(
        macro_f1=macro_f1,
        macro_precision=precision_macro,
        macro_recall=recall_macro,
        per_class_recall=per_class_recall,
        min_class_recall=min_recall,
        onnx_parity_max_abs_diff=parity,
        n_train=int(labels_train.size),
        n_test=int(labels_test.size),
        manifest_path=manifest_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Train and export the GRIDMIND transformer fault-mode ONNX plugin"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/models"))
    parser.add_argument("--seed", type=int, default=DEFAULT_TRAINING_SEED)
    parser.add_argument(
        "--samples-per-class", type=int, default=DEFAULT_SAMPLES_PER_CLASS
    )
    args = parser.parse_args(argv)
    metrics = train_and_export_transformer_fault_mode(
        args.output_dir,
        seed=args.seed,
        samples_per_class=args.samples_per_class,
    )
    print(
        f"manifest: {metrics.manifest_path}; macro_f1={metrics.macro_f1:.4f}; "
        f"min_recall={metrics.min_class_recall:.4f}; "
        f"parity={metrics.onnx_parity_max_abs_diff:.2e}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
