"""Reproducible physics-based training and ONNX export for Module 1.

Training data is generated from the IEEE C57.91 Clause 7 thermal model itself
(never from a pre-recorded dataset):

* **Normal (y = 0)** - diurnal load cycles ``K in [0.25, 1.05]``, ambient
  ``18-38 degC``, healthy cooling ``eta_cool = 1.0``, RTD noise of ``0.35 degC``
  and low phase unbalance.
* **Anomalous (y = 1)** - three families: (a) progressive overloads
  ``K in [1.15, 1.55]`` with a hot spot above 105 degC and a positive rate of
  rise, (b) cooling degradation ``eta_cool in [0.55, 0.80]`` at moderate load
  that produces a thermal residual above 6 degC against the healthy shadow, and
  (c) severe phase unbalance above 18 % under elevated load.

The trained ``StandardScaler + RandomForestClassifier`` pipeline is exported to
``<output_dir>/transformer_risk.onnx`` together with its SHA-256 manifest so
that it can only ever be served through :class:`OnnxPluginHost`.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from gridmind.edge_runtime import export_sklearn_to_onnx_plugin
from gridmind.modules.transformer_intel.features import (
    FEATURE_NAMES,
    extract_feature_vector,
)
from gridmind.schemas import SourceModule, TransformerSensorReading
from gridmind.simulation.thermal_model import (
    C5791Config,
    TransformerThermalModel,
    aging_acceleration_factor,
)

STEP_SECONDS = 900.0
TRAJECTORY_STEPS = 8
RTD_NOISE_C = 0.35
PLUGIN_ID = "transformer_risk"
PLUGIN_VERSION = "1.0.0"

Array = np.ndarray[Any, Any]


class TrainingMetrics(BaseModel):
    """Held-out evaluation of the exported transformer risk classifier."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    precision: float
    recall: float
    f1: float
    roc_auc: float
    n_train: int
    n_test: int
    manifest_path: Path


@dataclass(frozen=True)
class DatasetBundle:
    features: Array
    labels: Array


@dataclass(frozen=True)
class _SampleSpec:
    anomalous: bool
    load_start: float
    load_end: float
    ambient_c: float
    cooling_efficiency: float
    phase_unbalance_pct: float


def _sample_spec(rng: np.random.Generator, anomalous: bool) -> _SampleSpec:
    ambient_c = float(rng.uniform(18.0, 38.0))
    if not anomalous:
        load_end = float(rng.uniform(0.25, 1.05))
        load_start = float(np.clip(load_end + rng.normal(0.0, 0.07), 0.20, 1.05))
        return _SampleSpec(
            anomalous=False,
            load_start=load_start,
            load_end=load_end,
            ambient_c=ambient_c,
            cooling_efficiency=1.0,
            phase_unbalance_pct=float(rng.uniform(0.5, 10.0)),
        )

    family = int(rng.integers(0, 3))
    if family == 0:  # progressive overload
        load_end = float(rng.uniform(1.15, 1.55))
        load_start = load_end * float(rng.uniform(0.62, 0.78))
        return _SampleSpec(
            anomalous=True,
            load_start=load_start,
            load_end=load_end,
            ambient_c=ambient_c,
            cooling_efficiency=1.0,
            phase_unbalance_pct=float(rng.uniform(1.0, 12.0)),
        )
    if family == 1:  # cooling degradation (radiator fouling / fan loss)
        load_end = float(rng.uniform(0.75, 1.15))
        load_start = load_end * float(rng.uniform(0.88, 0.98))
        return _SampleSpec(
            anomalous=True,
            load_start=load_start,
            load_end=load_end,
            ambient_c=ambient_c,
            cooling_efficiency=float(rng.uniform(0.55, 0.80)),
            phase_unbalance_pct=float(rng.uniform(1.0, 12.0)),
        )
    # severe phase unbalance under elevated load
    load_end = float(rng.uniform(1.00, 1.30))
    load_start = load_end * float(rng.uniform(0.88, 1.00))
    return _SampleSpec(
        anomalous=True,
        load_start=load_start,
        load_end=load_end,
        ambient_c=ambient_c,
        cooling_efficiency=1.0,
        phase_unbalance_pct=float(rng.uniform(18.0, 35.0)),
    )


def _simulate_sample(
    rng: np.random.Generator, healthy_config: C5791Config, spec: _SampleSpec
) -> np.ndarray[Any, Any] | None:
    """Return the final-step feature vector for one trajectory, or None to reject."""
    real_config = C5791Config.model_validate(
        {**healthy_config.model_dump(), "cooling_efficiency_factor": spec.cooling_efficiency}
    )
    shadow = TransformerThermalModel("shadow", healthy_config)
    real = TransformerThermalModel("real", real_config)
    shadow.initialize_steady_state(spec.load_start, spec.ambient_c)
    real.initialize_steady_state(spec.load_start, spec.ambient_c)

    dt_minutes = STEP_SECONDS / 60.0
    previous_hot_spot: float | None = None
    observed: tuple[float, float, float] | None = None

    for step in range(TRAJECTORY_STEPS):
        fraction = step / max(1, TRAJECTORY_STEPS - 1)
        load_k = spec.load_start + (spec.load_end - spec.load_start) * fraction
        shadow.step(load_k, spec.ambient_c, STEP_SECONDS)
        real_state = real.step(load_k, spec.ambient_c, STEP_SECONDS)
        hot_spot_meas = real_state.hot_spot_c + float(rng.normal(0.0, RTD_NOISE_C))
        top_oil_meas = real_state.top_oil_c + float(rng.normal(0.0, RTD_NOISE_C))
        rate = (
            0.0
            if previous_hot_spot is None
            else (hot_spot_meas - previous_hot_spot) / dt_minutes
        )
        previous_hot_spot = hot_spot_meas
        observed = (hot_spot_meas, top_oil_meas, rate)

    assert observed is not None
    hot_spot_meas, top_oil_meas, rate = observed
    thermal_residual = hot_spot_meas - shadow.hot_spot_c
    oil_residual = top_oil_meas - shadow.top_oil_c

    # Label-consistency gates keep the classes physically separable.
    if spec.anomalous:
        if spec.cooling_efficiency < 1.0 and thermal_residual <= 6.0:
            return None
        if (
            spec.cooling_efficiency == 1.0
            and spec.phase_unbalance_pct < 18.0
            and real.hot_spot_c <= 105.0
        ):
            return None
        if spec.phase_unbalance_pct >= 18.0 and spec.load_end < 1.0:
            return None

    reading = TransformerSensorReading(
        asset_id="synthetic",
        load_kva=max(0.0, spec.load_end * 1000.0),
        rated_kva=1000.0,
        load_factor_k=spec.load_end,
        phase_currents_a=[100.0, 100.0, 100.0],
        phase_unbalance_pct=spec.phase_unbalance_pct,
        ambient_temp_c=spec.ambient_c,
        top_oil_temp_c=top_oil_meas,
        hot_spot_temp_c=hot_spot_meas,
        aging_factor_faa=aging_acceleration_factor(hot_spot_meas, real_config),
    )
    return extract_feature_vector(
        reading,
        thermal_residual_c=thermal_residual,
        oil_residual_c=oil_residual,
        rate_of_rise_c_per_min=rate,
    )


def generate_physics_dataset(
    *,
    seed: int = 42,
    samples_per_class: int = 500,
    thermal_config: C5791Config | None = None,
) -> DatasetBundle:
    """Generate a balanced, deterministic dataset from the C57.91 thermal model."""
    healthy = thermal_config if thermal_config is not None else C5791Config()
    healthy = C5791Config.model_validate(
        {**healthy.model_dump(), "cooling_efficiency_factor": 1.0}
    )
    rng = np.random.Generator(np.random.PCG64(seed))

    features: list[np.ndarray[Any, Any]] = []
    labels: list[int] = []

    for anomalous in (False, True):
        collected = 0
        attempts = 0
        while collected < samples_per_class:
            attempts += 1
            if attempts > samples_per_class * 40:
                raise RuntimeError(
                    "dataset generation could not satisfy the label-consistency gates"
                )
            spec = _sample_spec(rng, anomalous)
            vector = _simulate_sample(rng, healthy, spec)
            if vector is None:
                continue
            features.append(vector)
            labels.append(1 if anomalous else 0)
            collected += 1

    stacked = np.vstack(features).astype(np.float32)
    return DatasetBundle(
        features=stacked, labels=np.asarray(labels, dtype=np.int64)
    )


def train_and_export_transformer_risk(
    output_dir: Path,
    *,
    seed: int = 42,
    samples_per_class: int = 500,
    thermal_config: C5791Config | None = None,
) -> TrainingMetrics:
    """Train the risk classifier and write the verified ONNX plugin artefacts."""
    bundle = generate_physics_dataset(
        seed=seed, samples_per_class=samples_per_class, thermal_config=thermal_config
    )
    features_train, features_test, labels_train, labels_test = train_test_split(
        bundle.features,
        bundle.labels,
        test_size=0.2,
        random_state=seed,
        stratify=bundle.labels,
    )

    classifier = RandomForestClassifier(
        n_estimators=80, max_depth=8, random_state=seed, n_jobs=1
    )
    pipeline = Pipeline(
        [("scaler", StandardScaler()), ("clf", classifier)]
    )
    pipeline.fit(features_train, labels_train)

    predicted = pipeline.predict(features_test)
    probabilities = pipeline.predict_proba(features_test)[:, 1]
    precision = float(precision_score(labels_test, predicted, zero_division=0))
    recall = float(recall_score(labels_test, predicted, zero_division=0))
    f1 = float(f1_score(labels_test, predicted, zero_division=0))
    roc_auc = float(roc_auc_score(labels_test, probabilities))

    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id=PLUGIN_ID,
        version=PLUGIN_VERSION,
        module_owner=SourceModule.TRANSFORMER_INTEL,
        description=(
            "Physics-residual transformer thermal risk classifier "
            "(C57.91 shadow residual, overload, cooling degradation, unbalance)"
        ),
        n_features=len(FEATURE_NAMES),
        feature_names=list(FEATURE_NAMES),
        output_dir=output_dir,
        dtype="float32",
        metadata={
            "training_seed": seed,
            "samples_per_class": samples_per_class,
            "n_train": int(labels_train.size),
            "n_test": int(labels_test.size),
            "holdout_precision": precision,
            "holdout_recall": recall,
            "holdout_f1": f1,
            "holdout_roc_auc": roc_auc,
            "n_estimators": 80,
            "max_depth": 8,
        },
        options={id(classifier): {"zipmap": False}},
    )

    return TrainingMetrics(
        precision=precision,
        recall=recall,
        f1=f1,
        roc_auc=roc_auc,
        n_train=int(labels_train.size),
        n_test=int(labels_test.size),
        manifest_path=manifest_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Train and export the GRIDMIND transformer risk ONNX plugin"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/models"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--samples-per-class", type=int, default=500)
    args = parser.parse_args(argv)

    metrics = train_and_export_transformer_risk(
        args.output_dir, seed=args.seed, samples_per_class=args.samples_per_class
    )
    size_kb = (
        args.output_dir / f"{PLUGIN_ID}.onnx"
    ).stat().st_size / 1024.0
    print(f"manifest: {metrics.manifest_path} ({size_kb:.1f} KiB onnx)")
    print(
        f"holdout: precision={metrics.precision:.4f} recall={metrics.recall:.4f} "
        f"f1={metrics.f1:.4f} roc_auc={metrics.roc_auc:.4f} "
        f"n_train={metrics.n_train} n_test={metrics.n_test}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
