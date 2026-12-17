"""8th ONNX edge plugin: 4-class NTL energy-accounting root-cause classifier.

Tensor contract: ``float32 (N, 12) -> (N, 4)`` probabilities over the ordered
classes ``NORMAL``, ``METER_DRIFT``, ``COMMERCIAL_BILLING_DISCREPANCY`` and
``SUSPECTED_NTL_THEFT``.

Training combines deterministic physics-grounded synthetic samples for all four
classes with live Scenario C calibration vectors (``s47`` / ``s48`` / ``s49b``
suspected theft, ``s50c`` meter drift and clean control meters).  The classifier
is exported with ``options={id(scaler): {"div": "div"}, id(clf): {"zipmap":
False}}`` so float32 division parity matches scikit-learn and the probability
output is a dense ``(N, 4)`` ``float32`` tensor.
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
from gridmind.modules.energy_loss.config import EnergyLossConfig
from gridmind.modules.energy_loss.root_cause import (
    compute_root_cause_features,
    extract_root_cause_features,
)
from gridmind.modules.renewable_ems.forecaster import generate_training_profiles
from gridmind.schemas import (
    NTL_ROOT_CAUSE_CLASSES,
    NTL_ROOT_CAUSE_FEATURE_NAMES,
    SourceModule,
)

Array = np.ndarray[Any, Any]

PLUGIN_ID = "ntl_root_cause_classifier"
PLUGIN_VERSION = "1.0.0"
DEFAULT_SEED = 20260401
DEFAULT_SAMPLES_PER_CLASS = 600
N_ESTIMATORS = 80
MAX_DEPTH = 10
FEATURE_COUNT = len(NTL_ROOT_CAUSE_FEATURE_NAMES)
CLASS_COUNT = len(NTL_ROOT_CAUSE_CLASSES)
DEFAULT_TOLERANCE_PARITY = 1e-4
DEFAULT_MIN_MACRO_F1 = 0.96
DEFAULT_MIN_CLASS_RECALL = 0.94
_PACKAGE_ROOT = Path(__file__).resolve().parents[4]
_CLASS_NORMAL = 0
_CLASS_DRIFT = 1
_CLASS_COMMERCIAL = 2
_CLASS_THEFT = 3


def _project_root(project_root: Path | None) -> Path:
    return (project_root if project_root is not None else _PACKAGE_ROOT).resolve()


class RootCauseDataset(BaseModel):
    """Deterministic 4-class root-cause training/evaluation bundle."""

    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    features: Array
    labels: Array
    class_names: tuple[str, ...] = NTL_ROOT_CAUSE_CLASSES
    real_calibration_samples: int = 0


class RootCauseTrainingMetrics(BaseModel):
    """Held-out quality, parity and latency metrics of the 8th ONNX plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    macro_f1: float
    macro_precision: float
    macro_recall: float
    min_class_recall: float
    per_class_recall: dict[str, float]
    per_class_precision: dict[str, float]
    onnx_parity_max_abs_diff: float
    p50_latency_ms: float
    p95_latency_ms: float
    total_samples: int
    samples_per_class: int
    n_train: int
    n_test: int
    real_calibration_samples: int
    manifest_path: Path


# --------------------------------------------------------------------------- #
# Real Scenario C calibration
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=4)
def _collect_real_calibration_cached(
    root_text: str,
) -> tuple[tuple[tuple[float, ...], int], ...]:
    from gridmind.modules.energy_loss.config import load_energy_loss_config
    from gridmind.simulation.opendss_engine import OpenDSSEngine
    from gridmind.simulation.scenario_runner import (
        ScenarioRunner,
        load_scenario_config,
    )

    root = Path(root_text)
    scenario_path = root / "configs" / "scenarios" / "scenario_c_solar_ntl.yaml"
    feeder_path = root / "configs" / "feeder_ieee123.yaml"
    if not scenario_path.is_file() or not feeder_path.is_file():
        return ()
    config = load_energy_loss_config(root / "configs" / "energy_loss.yaml")
    scenario = load_scenario_config(scenario_path)
    runner = ScenarioRunner(scenario, project_root=root)
    result = runner.run()
    frames = result.frames
    base_engine = OpenDSSEngine.from_yaml(feeder_path, project_root=root)
    base_engine.load()
    base_kw = {
        name: float(kw)
        for name, (_bus, kw) in base_engine.get_load_kw_by_name().items()
    }
    feature_set = extract_root_cause_features(
        frames,
        config,
        account_base_kw=base_kw,
        topology_edges=base_engine.get_topology_edges(),
        source_bus=base_engine.source_bus,
    )
    row_of = {meter_id: row for row, meter_id in enumerate(feature_set.meter_ids)}
    samples: list[tuple[tuple[float, ...], int]] = []
    for meter_id in ("s47", "s48", "s49b"):
        row = row_of.get(meter_id)
        if row is not None:
            samples.append(
                (
                    tuple(float(value) for value in feature_set.features[row]),
                    _CLASS_THEFT,
                )
            )
    drift_row = row_of.get("s50c")
    if drift_row is not None:
        samples.append(
            (
                tuple(float(value) for value in feature_set.features[drift_row]),
                _CLASS_DRIFT,
            )
        )
    anomalous = {"s47", "s48", "s49b", "s50c"}
    control_meters = [
        meter_id
        for meter_id in feature_set.meter_ids
        if meter_id not in anomalous
    ][:8]
    for meter_id in control_meters:
        row = row_of[meter_id]
        if row is not None:
            samples.append(
                (
                    tuple(float(value) for value in feature_set.features[row]),
                    _CLASS_NORMAL,
                )
            )
    return tuple(samples)


def collect_real_root_cause_calibration(
    project_root: Path | None = None,
) -> tuple[tuple[tuple[float, ...], int], ...]:
    """Return live Scenario C theft/drift/healthy calibration feature vectors."""
    root = _project_root(project_root)
    return _collect_real_calibration_cached(str(root))


# --------------------------------------------------------------------------- #
# Synthetic physics-grounded dataset
# --------------------------------------------------------------------------- #
def _class_feature_rows(
    class_id: int,
    *,
    samples: int,
    rng: np.random.Generator,
    profiles: Any,
    config: EnergyLossConfig,
    timestamps: Sequence[Any],
) -> tuple[Array, Array]:
    """Generate target rows (with 5 same-zone normal peers) for one class."""
    steps = config.window_steps
    dt_h = config.step_hours
    steps_per_day = int(profiles.steps_per_day)
    days = max(1, int(profiles.load_norm.size // steps_per_day))
    day_indices = rng.integers(0, days, size=samples)
    day_offsets = np.arange(steps, dtype=np.int64)
    profile_indices = day_indices[:, None] * steps_per_day + day_offsets[None, :]
    shape = np.asarray(profiles.load_norm, dtype=np.float64)[profile_indices] * dt_h
    shape = np.maximum(shape, 1e-4)

    target_base = rng.uniform(80.0, 300.0, size=samples)
    peer_base = rng.uniform(10.0, 120.0, size=(samples, 5))
    base = np.concatenate([target_base[:, None], peer_base], axis=1)
    expected = base[:, :, None] * shape[:, None, :]
    normal_noise = 1.0 + rng.normal(0.0, 0.005, size=expected.shape)
    normal_energy = np.maximum(expected * normal_noise, 0.0)
    target_true = normal_energy[:, 0, :].copy()
    peers_energy = normal_energy[:, 1:, :].copy()
    target_energy = target_true.copy()
    target_billed = target_true.copy()
    time_fraction = np.linspace(0.0, 1.0, steps)[None, :]
    step_grid = np.arange(steps)[None, :]

    if class_id == _CLASS_DRIFT:
        drift = rng.uniform(0.015, 0.090, size=samples)
        linear_mode = rng.random(samples) < 0.35
        constant_factor = np.repeat(1.0 - drift[:, None], steps, axis=1)
        ramp_drift = rng.uniform(0.040, 0.090, size=samples)
        linear_factor = 1.0 - ramp_drift[:, None] * time_fraction
        factor = np.where(linear_mode[:, None], linear_factor, constant_factor)
        target_energy = target_true * factor
        target_billed = target_energy.copy()
    elif class_id == _CLASS_COMMERCIAL:
        unbilled_mode = rng.random(samples) < 0.52
        gap = rng.uniform(0.15, 0.65, size=samples)
        unbilled_billed = target_true * (1.0 - gap[:, None])
        frozen_value = target_true.mean(axis=1) * rng.uniform(0.35, 0.85, size=samples)
        freeze_mask = rng.random(samples) < 0.7
        frozen_full = np.repeat(frozen_value[:, None], steps, axis=1)
        onset = rng.integers(12, 48, size=samples)
        after_onset = step_grid >= onset[:, None]
        frozen_partial = np.where(after_onset, frozen_value[:, None], target_true)
        stale_energy = np.where(
            freeze_mask[:, None], frozen_full, frozen_partial
        )
        target_energy = np.where(unbilled_mode[:, None], target_true, stale_energy)
        target_billed = np.where(
            unbilled_mode[:, None], unbilled_billed, target_energy
        )
    elif class_id == _CLASS_THEFT:
        family = rng.integers(0, 4, size=samples)
        # family 0 - sustained bypass
        b_sustain = rng.uniform(0.18, 0.65, size=samples)
        sustained = target_true * (1.0 - b_sustain[:, None])
        # family 1 - sudden onset
        onset = rng.integers(4, 40, size=samples)
        b_onset = rng.uniform(0.30, 0.70, size=samples)
        onset_mask = step_grid >= onset[:, None]
        sudden = target_true * (
            1.0 - b_onset[:, None] * onset_mask.astype(np.float64)
        )
        # family 2 - night tap / day-night shift
        hours = (np.arange(steps) * 24.0 / max(steps, 1)) % 24.0
        night = ((hours >= 18.0) | (hours < 6.0)).astype(np.float64)[None, :]
        b_night = rng.uniform(0.40, 0.75, size=samples)
        b_day = rng.uniform(0.0, 0.05, size=samples)
        night_factor = (
            1.0
            - b_night[:, None] * night
            - b_day[:, None] * (1.0 - night)
        )
        night_tap = target_true * night_factor
        # family 3 - intermittent shunt / periodic tap
        b_inter = rng.uniform(0.35, 0.75, size=samples)
        phase = rng.integers(0, 12, size=samples)
        width = rng.integers(5, 9, size=samples)
        active = ((step_grid + phase[:, None]) % 12) < width[:, None]
        intermittent = target_true * (
            1.0 - b_inter[:, None] * active.astype(np.float64)
        )
        choice = np.stack([sustained, sudden, night_tap, intermittent], axis=1)
        target_energy = choice[np.arange(samples), family]
        target_billed = target_energy.copy()

    all_energy = np.concatenate(
        [target_energy[:, None, :], peers_energy], axis=1
    ).reshape(samples * 6, steps)
    all_billed = np.concatenate(
        [
            target_billed[:, None, :],
            peers_energy,
        ],
        axis=1,
    ).reshape(samples * 6, steps)
    all_expected = expected.reshape(samples * 6, steps)
    base_flat = base.reshape(samples * 6)
    active_steps = np.ones(steps, dtype=bool)
    zone_ids = [
        f"synthetic-zone-{sample}"
        for sample in range(samples)
        for _ in range(6)
    ]
    phase_proxy = rng.uniform(0.5, 3.5, size=samples * 6)
    features = compute_root_cause_features(
        all_energy,
        all_expected,
        base_flat,
        np.zeros(steps, dtype=np.float64),
        active_steps,
        all_billed,
        zone_ids,
        timestamps,
        phase_unbalance_pct=phase_proxy,
        zero_read_threshold_kwh=config.feature_extraction.zero_read_threshold_kwh,
    )
    target_rows = np.arange(samples) * 6
    labels = np.full(samples, class_id, dtype=np.int64)
    return features[target_rows], labels


def generate_root_cause_dataset(
    config: EnergyLossConfig,
    *,
    seed: int = DEFAULT_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
    use_real_calibration: bool = True,
    project_root: Path | None = None,
) -> RootCauseDataset:
    """Generate the deterministic 4-class root-cause dataset."""
    if samples_per_class <= 0:
        raise ValueError("samples_per_class must be positive")
    rng = np.random.Generator(np.random.PCG64(seed))
    profiles = generate_training_profiles(
        int(rng.integers(0, 2**31 - 1)), 40, step_minutes=config.step_minutes
    )
    from datetime import UTC, datetime, timedelta

    start = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    timestamps = [
        start + timedelta(minutes=config.step_minutes * index)
        for index in range(config.window_steps)
    ]
    feature_blocks: list[Array] = []
    label_blocks: list[Array] = []
    for class_id in range(CLASS_COUNT):
        class_features, class_labels = _class_feature_rows(
            class_id,
            samples=samples_per_class,
            rng=rng,
            profiles=profiles,
            config=config,
            timestamps=timestamps,
        )
        feature_blocks.append(class_features)
        label_blocks.append(class_labels)

    real_samples: tuple[tuple[tuple[float, ...], int], ...] = ()
    if use_real_calibration:
        real_samples = collect_real_root_cause_calibration(project_root)
        if real_samples:
            feature_blocks.append(
                np.asarray(
                    [vector for vector, _label in real_samples], dtype=np.float32
                )
            )
            label_blocks.append(
                np.asarray([label for _vector, label in real_samples], dtype=np.int64)
            )
    features = np.concatenate(feature_blocks, axis=0).astype(np.float32)
    labels = np.concatenate(label_blocks, axis=0).astype(np.int64)
    order = rng.permutation(labels.size)
    return RootCauseDataset(
        features=features[order],
        labels=labels[order],
        real_calibration_samples=len(real_samples),
    )


def _classification_report(
    actual: Array, predicted: Array
) -> tuple[dict[str, float], dict[str, float], float]:
    per_class_recall: dict[str, float] = {}
    per_class_precision: dict[str, float] = {}
    per_class_f1: list[float] = []
    for class_index, class_name in enumerate(NTL_ROOT_CAUSE_CLASSES):
        true_positive = float(
            np.sum((actual == class_index) & (predicted == class_index))
        )
        support = float(np.sum(actual == class_index))
        predicted_count = float(np.sum(predicted == class_index))
        recall = true_positive / support if support > 0.0 else 0.0
        precision = true_positive / predicted_count if predicted_count > 0.0 else 0.0
        f1 = (
            2.0 * precision * recall / (precision + recall)
            if (precision + recall) > 0.0
            else 0.0
        )
        per_class_recall[class_name] = recall
        per_class_precision[class_name] = precision
        per_class_f1.append(f1)
    return per_class_recall, per_class_precision, float(np.mean(per_class_f1))


def train_and_export_ntl_root_cause_classifier(
    output_dir: Path,
    *,
    config: EnergyLossConfig,
    seed: int = DEFAULT_SEED,
    samples_per_class: int = DEFAULT_SAMPLES_PER_CLASS,
    use_real_calibration: bool = True,
    project_root: Path | None = None,
    tolerance_parity: float = DEFAULT_TOLERANCE_PARITY,
    min_macro_f1: float = DEFAULT_MIN_MACRO_F1,
    min_class_recall: float = DEFAULT_MIN_CLASS_RECALL,
) -> RootCauseTrainingMetrics:
    """Train, validate and export the SHA-256 verified 8th ONNX plugin."""
    dataset = generate_root_cause_dataset(
        config,
        seed=seed,
        samples_per_class=samples_per_class,
        use_real_calibration=use_real_calibration,
        project_root=project_root,
    )
    if dataset.features.shape[1] != FEATURE_COUNT:
        raise RuntimeError(
            f"root-cause dataset has {dataset.features.shape[1]} features, "
            f"expected {FEATURE_COUNT}"
        )
    features_train, features_test, labels_train, labels_test = train_test_split(
        dataset.features,
        dataset.labels,
        test_size=config.root_cause_classifier.test_fraction,
        random_state=seed,
        stratify=dataset.labels,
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
    per_class_recall, per_class_precision, macro_f1 = _classification_report(
        actual, predicted
    )
    macro_precision = float(np.mean(list(per_class_precision.values())))
    macro_recall = float(np.mean(list(per_class_recall.values())))
    min_recall = min(per_class_recall.values())
    if macro_f1 < min_macro_f1:
        raise RuntimeError(
            f"ntl_root_cause_classifier macro-F1 {macro_f1:.4f} below required "
            f"{min_macro_f1:.4f}"
        )
    if min_recall < min_class_recall:
        raise RuntimeError(
            f"ntl_root_cause_classifier minimum class recall {min_recall:.4f} "
            f"below required {min_class_recall:.4f}"
        )

    metadata: dict[str, str | int | float | bool] = {
        "training_seed": seed,
        "samples_per_class": samples_per_class,
        "total_samples": int(dataset.features.shape[0]),
        "n_train": int(labels_train.size),
        "n_test": int(labels_test.size),
        "real_calibration_samples": int(dataset.real_calibration_samples),
        "holdout_macro_f1": macro_f1,
        "holdout_macro_precision": macro_precision,
        "holdout_macro_recall": macro_recall,
        "holdout_min_class_recall": min_recall,
        "n_estimators": N_ESTIMATORS,
        "max_depth": MAX_DEPTH,
        "model": "StandardScaler+RandomForestClassifier(80, depth 10)",
        "classes": ",".join(NTL_ROOT_CAUSE_CLASSES),
        "window_steps": config.window_steps,
        "step_minutes": config.step_minutes,
        "max_onnx_parity_abs_diff": 0.0,
        "measured_p50_latency_ms": 0.0,
        "measured_p95_latency_ms": 0.0,
    }
    for class_name in NTL_ROOT_CAUSE_CLASSES:
        metadata[f"holdout_recall_{class_name}"] = per_class_recall[class_name]
        metadata[f"holdout_precision_{class_name}"] = per_class_precision[class_name]

    # Export with div="div" on the scaler so float32 arithmetic matches
    # scikit-learn exactly, and zipmap=False for a dense (N, 4) probability
    # tensor.
    options: dict[int, dict[str, Any]] = {
        id(scaler): {"div": "div"},
        id(classifier): {"zipmap": False},
    }
    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id=PLUGIN_ID,
        version=PLUGIN_VERSION,
        module_owner=SourceModule.ENERGY_LOSS,
        description=(
            "Energy-accounting 4-class root-cause classifier "
            "(NORMAL, METER_DRIFT, COMMERCIAL_BILLING_DISCREPANCY, "
            "SUSPECTED_NTL_THEFT)"
        ),
        n_features=FEATURE_COUNT,
        feature_names=list(NTL_ROOT_CAUSE_FEATURE_NAMES),
        output_dir=output_dir,
        dtype="float32",
        metadata=metadata,
        options=options,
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
            "exported ntl_root_cause_classifier ONNX has no 4-class probability output"
        )
    sklearn_probabilities = np.asarray(
        pipeline.predict_proba(features_test), dtype=np.float64
    )
    onnx_probabilities = np.asarray(
        session.run([probability_output], {"features": features_test})[0],
        dtype=np.float64,
    )
    if onnx_probabilities.shape != sklearn_probabilities.shape:
        raise RuntimeError(
            f"ntl_root_cause_classifier ONNX parity shape mismatch: "
            f"{onnx_probabilities.shape} vs {sklearn_probabilities.shape}"
        )
    parity = float(np.max(np.abs(onnx_probabilities - sklearn_probabilities)))
    if parity >= tolerance_parity:
        raise RuntimeError(
            f"ntl_root_cause_classifier ONNX parity {parity:.3e} exceeds "
            f"{tolerance_parity:.1e}"
        )

    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(manifest_path)
    single = np.asarray(features_test[:1], dtype=np.float32)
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
            f"ntl_root_cause_classifier latency p50/p95={p50:.4f}/{p95:.4f} ms "
            "exceeds 1.0/2.0 ms gate"
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["metadata"]["max_onnx_parity_abs_diff"] = parity
    manifest["metadata"]["measured_p50_latency_ms"] = p50
    manifest["metadata"]["measured_p95_latency_ms"] = p95
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    return RootCauseTrainingMetrics(
        macro_f1=macro_f1,
        macro_precision=macro_precision,
        macro_recall=macro_recall,
        min_class_recall=min_recall,
        per_class_recall=per_class_recall,
        per_class_precision=per_class_precision,
        onnx_parity_max_abs_diff=parity,
        p50_latency_ms=p50,
        p95_latency_ms=p95,
        total_samples=int(dataset.features.shape[0]),
        samples_per_class=samples_per_class,
        n_train=int(labels_train.size),
        n_test=int(labels_test.size),
        real_calibration_samples=int(dataset.real_calibration_samples),
        manifest_path=manifest_path,
    )


# --------------------------------------------------------------------------- #
# Runtime wrapper
# --------------------------------------------------------------------------- #
class NtlRootCauseClassifier:
    """SHA-256 verified runtime wrapper around the 8th ONNX plugin."""

    def __init__(
        self,
        config: EnergyLossConfig,
        plugin_host: OnnxPluginHost,
        *,
        project_root: Path | None = None,
    ) -> None:
        self._config = config
        self._host = plugin_host
        root = _project_root(project_root)
        plugin_name = config.root_cause_classifier.plugin_name
        existing = next(
            (
                manifest
                for manifest in plugin_host.list_plugins()
                if manifest.plugin_id == plugin_name
            ),
            None,
        )
        if existing is not None:
            manifest = existing
        else:
            manifest_path = Path(config.root_cause_classifier.manifest_path)
            if not manifest_path.is_absolute():
                manifest_path = root / manifest_path
            manifest = plugin_host.load_plugin(manifest_path)
        if manifest.plugin_id != plugin_name:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match '{plugin_name}'"
            )
        if manifest.inputs[0].shape != [None, FEATURE_COUNT]:
            raise ValueError(
                "ntl_root_cause_classifier manifest input shape must be "
                f"[None, {FEATURE_COUNT}]"
            )
        if manifest.inputs[0].feature_names not in (
            None,
            list(NTL_ROOT_CAUSE_FEATURE_NAMES),
        ):
            raise ValueError(
                "ntl_root_cause_classifier manifest feature_names do not match "
                "the canonical 12-feature schema"
            )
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
                "ntl_root_cause_classifier manifest exposes no (N, 4) probability output"
            )
        if manifest.sha256 is None or not manifest.sha256:
            raise ValueError("ntl_root_cause_classifier manifest is missing sha256")
        self._manifest = manifest
        self._probability_output = probability_output

    @property
    def manifest(self) -> ModelManifest:
        return self._manifest

    @property
    def plugin_id(self) -> str:
        return self._config.root_cause_classifier.plugin_name

    @property
    def config(self) -> EnergyLossConfig:
        return self._config

    def predict_probabilities(
        self, features: Array | Sequence[float]
    ) -> tuple[Array, float]:
        matrix = np.ascontiguousarray(
            np.asarray(features, dtype=np.float32)
        )
        if matrix.ndim == 1:
            matrix = matrix.reshape(1, FEATURE_COUNT)
        if matrix.ndim != 2 or matrix.shape[1] != FEATURE_COUNT:
            raise PluginSchemaError(
                "root-cause features must have shape "
                f"(N, {FEATURE_COUNT}), got {matrix.shape}"
            )
        if matrix.shape[0] == 0:
            return np.zeros((0, CLASS_COUNT), dtype=np.float64), 0.0
        result = self._host.infer(self.plugin_id, {"features": matrix})
        probabilities = np.asarray(
            result.outputs[self._probability_output], dtype=np.float64
        )
        if probabilities.ndim != 2 or probabilities.shape[1] != CLASS_COUNT:
            raise PluginSchemaError(
                f"{self.plugin_id} returned shape {probabilities.shape}, "
                f"expected (N, {CLASS_COUNT})"
            )
        return probabilities, float(result.latency_ms)

    def probability_dicts(self, features: Array) -> tuple[list[dict[str, float]], float]:
        """Return one class-name probability map per feature row."""
        probabilities, latency_ms = self.predict_probabilities(features)
        rows: list[dict[str, float]] = []
        for row in probabilities:
            rows.append(
                {
                    class_name: float(row[index])
                    for index, class_name in enumerate(NTL_ROOT_CAUSE_CLASSES)
                }
            )
        return rows, latency_ms


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    from gridmind.modules.energy_loss.config import load_energy_loss_config

    parser = argparse.ArgumentParser(
        description="Train and export the GRIDMIND 8th ONNX root-cause classifier"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/models"))
    parser.add_argument("--config", type=Path, default=Path("configs/energy_loss.yaml"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--samples-per-class", type=int, default=DEFAULT_SAMPLES_PER_CLASS
    )
    args = parser.parse_args(argv)
    config = load_energy_loss_config(args.config)
    metrics = train_and_export_ntl_root_cause_classifier(
        args.output_dir,
        config=config,
        seed=args.seed,
        samples_per_class=args.samples_per_class,
    )
    print(
        f"ntl_root_cause_classifier: manifest={metrics.manifest_path} "
        f"macro_f1={metrics.macro_f1:.4f} min_recall={metrics.min_class_recall:.4f} "
        f"parity={metrics.onnx_parity_max_abs_diff:.2e} "
        f"p50={metrics.p50_latency_ms:.4f}ms p95={metrics.p95_latency_ms:.4f}ms"
    )
    return 0


__all__ = [
    "CLASS_COUNT",
    "DEFAULT_SAMPLES_PER_CLASS",
    "DEFAULT_SEED",
    "FEATURE_COUNT",
    "MAX_DEPTH",
    "N_ESTIMATORS",
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "NtlRootCauseClassifier",
    "RootCauseDataset",
    "RootCauseTrainingMetrics",
    "collect_real_root_cause_calibration",
    "generate_root_cause_dataset",
    "train_and_export_ntl_root_cause_classifier",
]
