"""Module 5C - ONNX consumer anomaly ranker for non-technical-loss detection.

The ranker is a compact ``StandardScaler + RandomForestClassifier`` exported
through :func:`~gridmind.edge_runtime.onnx_plugin_host.export_sklearn_to_onnx_plugin`
(``options={id(clf): {"zipmap": False}}`` so the probability output is a plain
``(N, 2)`` ``float32`` tensor).  Training accounts are simulated with the same
:func:`~gridmind.modules.energy_loss.feature_extractor.compute_account_features`
used at inference time, covering four physical regimes:

* **normal** (60 %) - healthy metered energy with 0.5 % AMI noise;
* **meter calibration drift** (15 %) - steady 1-5 % shortfall, low variance;
* **billing / telemetry glitch** (10 %) - isolated zero-read dropouts or short
  outage blocks without sustained bypass;
* **suspected theft** (15 %) - sustained, sudden-onset or intermittent
  15-65 % bypass / tap tampering.

The binary label is ``1`` for suspected theft only, so drift and glitches are
never learned as theft.
"""

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from gridmind.edge_runtime import (
    ModelManifest,
    OnnxPluginHost,
    export_sklearn_to_onnx_plugin,
)
from gridmind.modules.energy_loss.config import EnergyLossConfig
from gridmind.modules.energy_loss.feature_extractor import (
    FEATURE_NAMES,
    compute_account_features,
)
from gridmind.modules.renewable_ems.forecaster import generate_training_profiles
from gridmind.schemas import SourceModule

Array = np.ndarray

PLUGIN_ID = "ntl_ranker"
PLUGIN_VERSION = "1.0.0"

_CLASS_NORMAL = 0
_CLASS_DRIFT = 1
_CLASS_GLITCH = 2
_CLASS_THEFT = 3
_CLASS_FRACTIONS = {
    _CLASS_NORMAL: 0.60,
    _CLASS_DRIFT: 0.15,
    _CLASS_GLITCH: 0.10,
    _CLASS_THEFT: 0.15,
}


class NtlTrainingMetrics(BaseModel):
    """Held-out evaluation of the exported NTL theft classifier."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    precision: float
    recall: float
    f1: float
    roc_auc: float
    onnx_max_abs_diff: float
    n_train: int
    n_test: int
    manifest_path: Path


@dataclass(frozen=True)
class RankDataset:
    """Feature matrix and binary theft labels for the synthetic account set."""

    features: Array
    labels: Array
    class_ids: Array


def _theft_series(rng: np.random.Generator, true_energy: Array) -> Array:
    steps = true_energy.size
    bypass = float(rng.uniform(0.15, 0.65))
    family = int(rng.integers(0, 3))
    if family == 0:  # sustained bypass across the whole window
        return true_energy * (1.0 - bypass)
    if family == 1:  # sudden onset mid-window
        onset = int(rng.integers(1, max(2, steps - 8)))
        energy = true_energy.copy()
        energy[onset:] *= 1.0 - bypass
        return energy
    # intermittent tap tampering: two-state Markov mask
    mask = np.zeros(steps, dtype=bool)
    state = False
    for t in range(steps):
        state = rng.random() > 0.08 if state else rng.random() < 0.12
        mask[t] = state
    if not mask.any():  # guarantee at least some bypass activity
        mask[int(rng.integers(0, steps))] = True
    return true_energy * (1.0 - bypass * mask.astype(np.float64))


def _glitch_series(rng: np.random.Generator, true_energy: Array) -> Array:
    steps = true_energy.size
    energy = true_energy.copy()
    if rng.random() < 0.6:  # isolated zero-read dropouts
        count = int(rng.integers(1, 6))
        energy[rng.choice(steps, size=count, replace=False)] = 0.0
    else:  # short flatline / outage block
        block = int(rng.integers(2, 5))
        start = int(rng.integers(0, max(1, steps - block)))
        energy[start : start + block] = 0.0
    return energy


def generate_rank_dataset(
    config: EnergyLossConfig,
    *,
    seed: int | None = None,
    accounts: int | None = None,
) -> RankDataset:
    """Simulate ``accounts`` consumer accounts and compute their 8 features."""
    rng = np.random.Generator(
        np.random.PCG64(config.seed if seed is None else seed)
    )
    account_count = config.ranker.training_accounts if accounts is None else accounts
    steps = config.window_steps
    dt_h = config.step_hours

    class_ids = np.concatenate(
        [
            np.full(round(account_count * fraction), class_id, dtype=np.int64)
            for class_id, fraction in _CLASS_FRACTIONS.items()
        ]
    )
    if class_ids.size < account_count:
        class_ids = np.concatenate(
            [class_ids, np.zeros(account_count - class_ids.size, dtype=np.int64)]
        )
    class_ids = class_ids[:account_count]
    class_ids = class_ids[rng.permutation(account_count)]

    days = 24
    profiles = generate_training_profiles(int(rng.integers(0, 2**31 - 1)), days)
    steps_per_day = profiles.steps_per_day

    features = np.zeros((account_count, len(FEATURE_NAMES)), dtype=np.float32)
    active_steps = np.ones(steps, dtype=bool)
    for row in range(account_count):
        day = int(rng.integers(0, days))
        series = profiles.load_norm[day * steps_per_day : (day + 1) * steps_per_day]
        if steps <= series.size:
            load_profile = series[:steps]
        else:
            reps = math.ceil(steps / series.size)
            load_profile = np.tile(series, reps)[:steps]
        base_kw = float(rng.uniform(10.0, 300.0))
        peer_profile = load_profile * dt_h
        true_energy = (
            base_kw
            * peer_profile
            * (1.0 + rng.normal(0.0, 0.005, steps))
            * (1.0 + float(rng.normal(0.0, 0.003)))
        )
        class_id = int(class_ids[row])
        if class_id == _CLASS_THEFT:
            energy = _theft_series(rng, true_energy)
        elif class_id == _CLASS_DRIFT:
            drift = float(rng.uniform(0.01, 0.05))
            energy = true_energy * (1.0 - drift)
        elif class_id == _CLASS_GLITCH:
            energy = _glitch_series(rng, true_energy)
        else:
            energy = true_energy
        energy = np.maximum(energy, 0.0)
        expected = base_kw * peer_profile
        features[row] = compute_account_features(
            energy[None, :],
            expected[None, :],
            np.asarray([base_kw]),
            peer_profile,
            active_steps,
            config.feature_extraction,
        )[0]

    labels = (class_ids == _CLASS_THEFT).astype(np.int64)
    return RankDataset(features=features, labels=labels, class_ids=class_ids)


def train_and_export_ntl_ranker(
    output_dir: Path,
    *,
    config: EnergyLossConfig,
    seed: int | None = None,
    accounts: int | None = None,
) -> NtlTrainingMetrics:
    """Train the theft classifier and write the SHA-256 verified ONNX plug-in."""
    dataset = generate_rank_dataset(config, seed=seed, accounts=accounts)
    split_seed = config.seed if seed is None else seed
    x_train, x_test, y_train, y_test = train_test_split(
        dataset.features,
        dataset.labels,
        test_size=config.ranker.test_fraction,
        random_state=split_seed,
        stratify=dataset.labels,
    )

    classifier = RandomForestClassifier(
        n_estimators=80, max_depth=8, random_state=split_seed, n_jobs=1
    )
    pipeline = Pipeline([("scaler", StandardScaler()), ("clf", classifier)])
    pipeline.fit(x_train, y_train)

    predicted = pipeline.predict(x_test)
    probabilities = np.asarray(pipeline.predict_proba(x_test))[:, 1]
    precision = float(precision_score(y_test, predicted, zero_division=0))
    recall = float(recall_score(y_test, predicted, zero_division=0))
    f1 = float(f1_score(y_test, predicted, zero_division=0))
    roc_auc = float(roc_auc_score(y_test, probabilities))

    manifest_path = export_sklearn_to_onnx_plugin(
        pipeline,
        plugin_id=PLUGIN_ID,
        version=PLUGIN_VERSION,
        module_owner=SourceModule.ENERGY_LOSS,
        description=(
            "Consumer non-technical-loss theft classifier "
            "(8 scale-invariant load-profile anomaly features)"
        ),
        n_features=len(FEATURE_NAMES),
        feature_names=list(FEATURE_NAMES),
        output_dir=output_dir,
        metadata={
            "training_seed": split_seed,
            "training_accounts": int(dataset.features.shape[0]),
            "window_steps": config.window_steps,
            "step_minutes": config.step_minutes,
            "holdout_precision": precision,
            "holdout_recall": recall,
            "holdout_f1": f1,
            "holdout_roc_auc": roc_auc,
            "n_train": int(np.asarray(y_train).size),
            "n_test": int(np.asarray(y_test).size),
            "model": "StandardScaler+RandomForestClassifier(80, depth 8)",
        },
        options={id(classifier): {"zipmap": False}},
    )

    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(manifest_path)
    probe = np.asarray(x_test[: min(512, len(x_test))], dtype=np.float32)
    onnx_out = host.infer(PLUGIN_ID, {"features": probe})
    probability_name = next(
        name for name, value in onnx_out.outputs.items() if value.ndim == 2
    )
    onnx_probs = np.asarray(onnx_out.outputs[probability_name], dtype=np.float64)[:, 1]
    sklearn_probs = np.asarray(pipeline.predict_proba(probe), dtype=np.float64)[:, 1]
    max_diff = float(np.max(np.abs(onnx_probs - sklearn_probs)))

    return NtlTrainingMetrics(
        precision=precision,
        recall=recall,
        f1=f1,
        roc_auc=roc_auc,
        onnx_max_abs_diff=max_diff,
        n_train=int(np.asarray(y_train).size),
        n_test=int(np.asarray(y_test).size),
        manifest_path=manifest_path,
    )


@dataclass(frozen=True)
class NtlScoreBatch:
    """Theft probabilities for a batch of accounts in input order."""

    theft_probability: tuple[float, ...]
    inference_latency_ms: float
    accounts: int


class NtlRanker:
    """ONNX plug-in wrapper scoring account feature batches."""

    def __init__(
        self,
        config: EnergyLossConfig,
        plugin_host: OnnxPluginHost,
        *,
        project_root: Path | None = None,
    ) -> None:
        self._config = config
        self._host = plugin_host
        root = (
            project_root if project_root is not None else Path(__file__).resolve().parents[4]
        )
        manifest_path = Path(config.ranker.manifest_path)
        if not manifest_path.is_absolute():
            manifest_path = root.resolve() / manifest_path
        manifest = plugin_host.load_plugin(manifest_path)
        if manifest.plugin_id != config.ranker.plugin_name:
            raise ValueError(
                f"manifest plugin_id '{manifest.plugin_id}' does not match "
                f"'{config.ranker.plugin_name}'"
            )
        if manifest.inputs[0].feature_names not in (None, list(FEATURE_NAMES)):
            raise ValueError("ranker manifest feature_names do not match the feature schema")
        self._manifest: ModelManifest = manifest
        probability_name: str | None = None
        for spec in manifest.outputs:
            if spec.dtype in ("float32", "float64") and spec.shape[-1] == 2:
                probability_name = spec.name
                break
        if probability_name is None:
            raise ValueError(
                f"ranker plug-in '{manifest.plugin_id}' exposes no (N, 2) probability output; "
                "export classifiers with options={id(clf): {'zipmap': False}}"
            )
        self._probability_name = probability_name

    @property
    def manifest(self) -> ModelManifest:
        return self._manifest

    @property
    def config(self) -> EnergyLossConfig:
        return self._config

    def score(self, features: Array) -> NtlScoreBatch:
        """Return the theft probability for each row of ``features``."""
        matrix = np.ascontiguousarray(features, dtype=np.float32)
        if matrix.ndim != 2 or matrix.shape[1] != len(FEATURE_NAMES):
            raise ValueError(
                f"features must have shape (N, {len(FEATURE_NAMES)}), got {matrix.shape}"
            )
        if matrix.shape[0] == 0:
            return NtlScoreBatch(theft_probability=(), inference_latency_ms=0.0, accounts=0)
        result = self._host.infer(
            self._config.ranker.plugin_name, {"features": matrix}
        )
        probabilities = np.asarray(result.outputs[self._probability_name], dtype=np.float64)
        theft = np.clip(probabilities[:, 1], 0.0, 1.0)
        return NtlScoreBatch(
            theft_probability=tuple(float(value) for value in theft),
            inference_latency_ms=float(result.latency_ms),
            accounts=int(matrix.shape[0]),
        )


def main(argv: list[str] | None = None) -> int:
    from gridmind.modules.energy_loss.config import load_energy_loss_config

    parser = argparse.ArgumentParser(
        description="Train and export the GRIDMIND NTL ranker ONNX plugin"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/models"))
    parser.add_argument(
        "--config", type=Path, default=Path("configs/energy_loss.yaml")
    )
    args = parser.parse_args(argv)

    config = load_energy_loss_config(args.config)
    metrics = train_and_export_ntl_ranker(args.output_dir, config=config)
    size_kb = (args.output_dir / f"{PLUGIN_ID}.onnx").stat().st_size / 1024.0
    print(f"manifest: {metrics.manifest_path} ({size_kb:.1f} KiB onnx)")
    print(
        f"holdout: precision={metrics.precision:.4f} recall={metrics.recall:.4f} "
        f"f1={metrics.f1:.4f} roc_auc={metrics.roc_auc:.4f} "
        f"onnx_diff={metrics.onnx_max_abs_diff:.2e} n_train={metrics.n_train} "
        f"n_test={metrics.n_test}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
