"""Reusable ONNX Runtime plugin host (Ecrio ``iota-e`` AI Model Plug-in style).

Every GRIDMIND ML model (Module 1 transformer risk, Module 3 PV/load forecast,
Module 5 NTL ranker) executes exclusively through :class:`OnnxPluginHost`:

* a JSON manifest describes the plugin, its tensors and (optionally) the
  SHA-256 digest of the ``.onnx`` artefact;
* loading validates the manifest, the digest and the ONNX graph signature
  against the declared tensor specs;
* inference enforces strict tensor names, dtypes, ranks and static shapes,
  rejects ``NaN``/``Inf`` inputs, and records per-plugin p50/p95/max latency.

The host is transport- and model-agnostic; :func:`export_sklearn_to_onnx_plugin`
provides the matching, verified packaging pipeline for scikit-learn models.
"""

import hashlib
import json
import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import onnxruntime as ort
import yaml
from pydantic import Field, ValidationError, field_validator
from skl2onnx import convert_sklearn
from skl2onnx.common.data_types import DoubleTensorType, FloatTensorType

from gridmind.schemas import GridMindModel, SourceModule, UtcDatetime

Array = np.ndarray[Any, Any]

TensorDType = Literal["float32", "float64", "int64"]

_NUMPY_DTYPE: dict[str, np.dtype[Any]] = {
    "float32": np.dtype(np.float32),
    "float64": np.dtype(np.float64),
    "int64": np.dtype(np.int64),
}
_ONNX_TYPE: dict[TensorDType, str] = {
    "float32": "tensor(float)",
    "float64": "tensor(double)",
    "int64": "tensor(int64)",
}
_DTYPE_FROM_ONNX_TYPE: dict[str, TensorDType] = {
    onnx_type: name for name, onnx_type in _ONNX_TYPE.items()
}
_SHA256_HEX_LENGTH = 64


# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #
class PluginError(RuntimeError):
    """Base class for every plugin host failure."""


class PluginLoadError(PluginError):
    """Missing file, corrupt ONNX graph, SHA-256 mismatch or unsupported provider."""


class PluginSchemaError(PluginError):
    """Tensor name, rank, shape, dtype or numeric validity violation."""


class PluginNotFoundError(PluginError):
    """The requested ``plugin_id`` is not registered with the host."""


# --------------------------------------------------------------------------- #
# Manifest and metrics models
# --------------------------------------------------------------------------- #
class TensorSpec(GridMindModel):
    """Declared signature of one ONNX graph input or output tensor."""

    name: str
    dtype: TensorDType
    shape: list[int | None]
    feature_names: list[str] | None = None

    @field_validator("shape")
    @classmethod
    def _check_shape(cls, value: list[int | None]) -> list[int | None]:
        if not value:
            raise ValueError("tensor shape must not be empty")
        for index, dimension in enumerate(value):
            if dimension is None or dimension == -1:
                if index != 0:
                    raise ValueError("only the leading batch dimension may be dynamic")
                continue
            if dimension <= 0:
                raise ValueError(f"static dimension {dimension} at axis {index} must be positive")
        return value


class ModelManifest(GridMindModel):
    """Versioned, immutable description of one ONNX plugin."""

    schema_version: str = "1.0.0"
    plugin_id: str
    version: str
    module_owner: SourceModule
    description: str
    model_filename: str
    sha256: str | None = None
    inputs: list[TensorSpec] = Field(min_length=1)
    outputs: list[TensorSpec] = Field(min_length=1)
    created_utc: UtcDatetime
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("sha256")
    @classmethod
    def _check_digest(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if len(value) != _SHA256_HEX_LENGTH or any(
            character not in "0123456789abcdef" for character in value
        ):
            raise ValueError("sha256 must be a 64-character lowercase hex digest")
        return value


class PluginMetricsSnapshot(GridMindModel):
    """Immutable health/latency telemetry for one loaded plugin."""

    plugin_id: str
    version: str
    module_owner: SourceModule
    providers: list[str]
    total_inferences: int = Field(ge=0)
    error_count: int = Field(ge=0)
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    max_latency_ms: float | None = None
    last_inference_utc: UtcDatetime | None = None


class EdgeRuntimeConfig(GridMindModel):
    """Default Edge AI runtime configuration (``configs/edge_runtime.yaml``)."""

    providers: list[str] = Field(default_factory=lambda: ["CPUExecutionProvider"], min_length=1)
    latency_window: int = Field(default=512, ge=1)
    require_checksum: bool = True
    model_directory: str = "data/models"


def load_edge_runtime_config(config_path: str | Path) -> EdgeRuntimeConfig:
    """Load and validate the Edge AI runtime configuration."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"edge runtime configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"edge runtime configuration must be a mapping: {path}")
    return EdgeRuntimeConfig.model_validate(raw)


@dataclass(frozen=True)
class PluginInferenceResult:
    """One inference result.

    NumPy arrays are kept native on the hot path; :meth:`to_dict` converts them
    to JSON-ready nested lists for API layers.
    """

    plugin_id: str
    version: str
    outputs: dict[str, Array]
    latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": self.plugin_id,
            "version": self.version,
            "latency_ms": self.latency_ms,
            "outputs": {name: array.tolist() for name, array in self.outputs.items()},
        }


@dataclass
class _LoadedPlugin:
    """Mutable per-plugin state guarded by the host lock."""

    manifest: ModelManifest
    session: ort.InferenceSession
    latencies_ms: deque[float]
    total_inferences: int = 0
    error_count: int = 0
    last_inference_utc: datetime | None = None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_dynamic(dimension: int | None) -> bool:
    return dimension is None or dimension == -1


class OnnxPluginHost:
    """Thread-safe host for ONNX Runtime model plug-ins."""

    def __init__(
        self,
        providers: Sequence[str] = ("CPUExecutionProvider",),
        latency_window: int = 512,
        require_checksum: bool = False,
    ) -> None:
        if latency_window <= 0:
            raise ValueError("latency_window must be positive")
        self._providers = list(providers)
        self._latency_window = latency_window
        self._require_checksum = require_checksum
        self._lock = threading.RLock()
        self._plugins: dict[str, _LoadedPlugin] = {}

    @classmethod
    def from_config(cls, config: EdgeRuntimeConfig) -> "OnnxPluginHost":
        """Build a host from an :class:`EdgeRuntimeConfig`."""
        return cls(
            providers=config.providers,
            latency_window=config.latency_window,
            require_checksum=config.require_checksum,
        )

    @property
    def providers(self) -> tuple[str, ...]:
        return tuple(self._providers)

    @property
    def require_checksum(self) -> bool:
        return self._require_checksum

    # -------------------------------- lifecycle ---------------------------- #
    def load_plugin(self, manifest_path: Path | str) -> ModelManifest:
        """Validate and register the plugin described by ``manifest_path``."""
        path = Path(manifest_path)
        if not path.is_file():
            raise PluginLoadError(f"manifest not found: {path}")
        try:
            manifest = ModelManifest.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as exc:
            raise PluginLoadError(f"invalid plugin manifest {path}: {exc}") from exc

        model_path = path.parent / manifest.model_filename
        if not model_path.is_file():
            raise PluginLoadError(f"ONNX model file not found: {model_path}")

        digest = _sha256_file(model_path)
        if self._require_checksum and manifest.sha256 is None:
            raise PluginLoadError(
                f"plugin '{manifest.plugin_id}' has no sha256 but checksums are required"
            )
        if manifest.sha256 is not None and manifest.sha256 != digest:
            raise PluginLoadError(
                f"SHA-256 mismatch for {model_path.name}: manifest declares "
                f"{manifest.sha256}, file digest is {digest}"
            )

        try:
            session = ort.InferenceSession(str(model_path), providers=self._providers)
        except Exception as exc:  # onnxruntime raises library-specific error types
            raise PluginLoadError(
                f"failed to create ONNX session for {model_path}: {exc}"
            ) from exc

        self._verify_signature(manifest, session)

        with self._lock:
            self._plugins[manifest.plugin_id] = _LoadedPlugin(
                manifest=manifest,
                session=session,
                latencies_ms=deque(maxlen=self._latency_window),
            )
        return manifest

    def _verify_signature(self, manifest: ModelManifest, session: ort.InferenceSession) -> None:
        for kind, declared, actual in (
            ("input", manifest.inputs, session.get_inputs()),
            ("output", manifest.outputs, session.get_outputs()),
        ):
            actual_by_name = {node.name: node for node in actual}
            declared_names = {spec.name for spec in declared}
            if declared_names != set(actual_by_name):
                raise PluginLoadError(
                    f"plugin '{manifest.plugin_id}' {kind} names mismatch: manifest declares "
                    f"{sorted(declared_names)}, graph exposes {sorted(actual_by_name)}"
                )
            for spec in declared:
                node = actual_by_name[spec.name]
                if len(node.shape) != len(spec.shape):
                    raise PluginLoadError(
                        f"plugin '{manifest.plugin_id}' {kind} '{spec.name}' rank mismatch: "
                        f"manifest {len(spec.shape)}, graph {len(node.shape)}"
                    )
                for axis, (graph_dim, declared_dim) in enumerate(
                    zip(node.shape, spec.shape, strict=True)
                ):
                    if _is_dynamic(declared_dim):
                        continue
                    if graph_dim != declared_dim:
                        raise PluginLoadError(
                            f"plugin '{manifest.plugin_id}' {kind} '{spec.name}' axis {axis} "
                            f"mismatch: manifest {declared_dim}, graph {graph_dim}"
                        )
                expected_type = _ONNX_TYPE[spec.dtype]
                if node.type != expected_type:
                    raise PluginLoadError(
                        f"plugin '{manifest.plugin_id}' {kind} '{spec.name}' dtype mismatch: "
                        f"manifest {expected_type}, graph {node.type}"
                    )

    def unload_plugin(self, plugin_id: str) -> None:
        """Remove a plugin and release its inference session."""
        with self._lock:
            if plugin_id not in self._plugins:
                raise PluginNotFoundError(f"plugin '{plugin_id}' is not loaded")
            del self._plugins[plugin_id]

    def list_plugins(self) -> list[ModelManifest]:
        with self._lock:
            return [self._plugins[key].manifest for key in sorted(self._plugins)]

    # --------------------------------- metrics ----------------------------- #
    def _require_plugin(self, plugin_id: str) -> _LoadedPlugin:
        with self._lock:
            plugin = self._plugins.get(plugin_id)
        if plugin is None:
            raise PluginNotFoundError(f"plugin '{plugin_id}' is not loaded")
        return plugin

    def get_metrics(self, plugin_id: str) -> PluginMetricsSnapshot:
        plugin = self._require_plugin(plugin_id)
        with self._lock:
            latencies = list(plugin.latencies_ms)
            total = plugin.total_inferences
            errors = plugin.error_count
            last_inference = plugin.last_inference_utc
        return PluginMetricsSnapshot(
            plugin_id=plugin.manifest.plugin_id,
            version=plugin.manifest.version,
            module_owner=plugin.manifest.module_owner,
            providers=list(self._providers),
            total_inferences=total,
            error_count=errors,
            p50_latency_ms=float(np.percentile(latencies, 50)) if latencies else None,
            p95_latency_ms=float(np.percentile(latencies, 95)) if latencies else None,
            max_latency_ms=max(latencies) if latencies else None,
            last_inference_utc=last_inference,
        )

    def get_all_metrics(self) -> dict[str, PluginMetricsSnapshot]:
        with self._lock:
            plugin_ids = sorted(self._plugins)
        return {plugin_id: self.get_metrics(plugin_id) for plugin_id in plugin_ids}

    def health_check(self) -> dict[str, Any]:
        """Host status snapshot for edge health telemetry."""
        metrics = self.get_all_metrics()
        return {
            "status": "HEALTHY",
            "loaded_plugins": len(metrics),
            "providers": list(self._providers),
            "require_checksum": self._require_checksum,
            "plugins": {
                plugin_id: {
                    "version": snapshot.version,
                    "module_owner": snapshot.module_owner.value,
                    "total_inferences": snapshot.total_inferences,
                    "error_count": snapshot.error_count,
                    "p50_latency_ms": snapshot.p50_latency_ms,
                    "p95_latency_ms": snapshot.p95_latency_ms,
                    "max_latency_ms": snapshot.max_latency_ms,
                }
                for plugin_id, snapshot in metrics.items()
            },
        }

    # -------------------------------- inference ---------------------------- #
    def _validate_tensor(self, plugin: _LoadedPlugin, spec: TensorSpec, array: Array) -> None:
        expected_dtype = _NUMPY_DTYPE[spec.dtype]
        if array.dtype != expected_dtype:
            self._record_error(plugin)
            raise PluginSchemaError(
                f"input '{spec.name}' has dtype {array.dtype}, expected {expected_dtype}"
            )
        if array.ndim != len(spec.shape):
            self._record_error(plugin)
            raise PluginSchemaError(
                f"input '{spec.name}' has rank {array.ndim}, expected {len(spec.shape)}"
            )
        for axis, (actual, declared) in enumerate(zip(array.shape, spec.shape, strict=True)):
            if _is_dynamic(declared):
                if axis == 0 and actual <= 0:
                    self._record_error(plugin)
                    raise PluginSchemaError(
                        f"input '{spec.name}' batch dimension must be positive, got {actual}"
                    )
                continue
            if actual != declared:
                self._record_error(plugin)
                raise PluginSchemaError(
                    f"input '{spec.name}' axis {axis} has size {actual}, expected {declared}"
                )
        if array.dtype.kind == "f" and not bool(np.all(np.isfinite(array))):
            self._record_error(plugin)
            raise PluginSchemaError(f"input '{spec.name}' contains NaN or Inf values")

    @staticmethod
    def _record_error(plugin: _LoadedPlugin) -> None:
        plugin.error_count += 1

    def infer(self, plugin_id: str, inputs: dict[str, Array]) -> PluginInferenceResult:
        """Run one validated inference pass and record its latency."""
        plugin = self._require_plugin(plugin_id)
        manifest = plugin.manifest

        declared = {spec.name for spec in manifest.inputs}
        if set(inputs) != declared:
            with self._lock:
                plugin.error_count += 1
            raise PluginSchemaError(
                f"plugin '{plugin_id}' expects inputs {sorted(declared)}, got {sorted(inputs)}"
            )

        with self._lock:
            for spec in manifest.inputs:
                self._validate_tensor(plugin, spec, inputs[spec.name])

        output_names = [spec.name for spec in manifest.outputs]
        started_ns = time.perf_counter_ns()
        raw_outputs = plugin.session.run(output_names, dict(inputs))
        latency_ms = (time.perf_counter_ns() - started_ns) / 1e6

        with self._lock:
            plugin.latencies_ms.append(latency_ms)
            plugin.total_inferences += 1
            plugin.last_inference_utc = datetime.now(UTC)

        return PluginInferenceResult(
            plugin_id=manifest.plugin_id,
            version=manifest.version,
            outputs=dict(zip(output_names, raw_outputs, strict=True)),
            latency_ms=latency_ms,
        )


# --------------------------------------------------------------------------- #
# Export helper
# --------------------------------------------------------------------------- #
def export_sklearn_to_onnx_plugin(
    model: Any,
    *,
    plugin_id: str,
    version: str,
    module_owner: SourceModule,
    description: str,
    n_features: int,
    feature_names: list[str],
    output_dir: Path,
    input_name: str = "features",
    dtype: Literal["float32", "float64"] = "float32",
    metadata: dict[str, str | int | float | bool] | None = None,
    options: dict[int, dict[str, Any]] | None = None,
    target_opset: dict[str, int] | int | None = None,
) -> Path:
    """Convert a fitted scikit-learn model into a verified ONNX plugin.

    Writes ``{plugin_id}.onnx`` and ``{plugin_id}.manifest.json`` into
    ``output_dir`` and returns the manifest path.  Output tensor signatures are
    read back from a real ``onnxruntime`` session, so the manifest can never
    drift from the graph it describes.

    ``options`` and ``target_opset`` are forwarded to ``skl2onnx.convert_sklearn``
    (for example ``options={id(model): {"zipmap": False}}`` for classifiers).
    """
    if n_features <= 0:
        raise ValueError("n_features must be positive")
    if len(feature_names) != n_features:
        raise ValueError(
            f"feature_names must list exactly {n_features} names, got {len(feature_names)}"
        )

    tensor_type = FloatTensorType if dtype == "float32" else DoubleTensorType
    try:
        onnx_model = convert_sklearn(
            model,
            initial_types=[(input_name, tensor_type([None, n_features]))],
            options=options,
            target_opset=target_opset,
        )
    except Exception as exc:  # skl2onnx raises library-specific error types
        raise PluginLoadError(f"skl2onnx conversion failed for '{plugin_id}': {exc}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / f"{plugin_id}.onnx"
    model_path.write_bytes(onnx_model.SerializeToString())

    try:
        session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise PluginLoadError(f"exported model for '{plugin_id}' is not loadable: {exc}") from exc

    outputs: list[TensorSpec] = []
    for node in session.get_outputs():
        onnx_dtype = _DTYPE_FROM_ONNX_TYPE.get(node.type)
        if onnx_dtype is None:
            raise PluginLoadError(
                f"output '{node.name}' has unsupported ONNX type '{node.type}'; "
                "export a plain tensor output (for classifiers pass "
                "options={id(model): {'zipmap': False}})"
            )
        shape: list[int | None] = [
            dimension if isinstance(dimension, int) else None for dimension in node.shape
        ]
        outputs.append(TensorSpec(name=node.name, dtype=onnx_dtype, shape=shape))

    try:
        manifest = ModelManifest(
            plugin_id=plugin_id,
            version=version,
            module_owner=module_owner,
            description=description,
            model_filename=model_path.name,
            sha256=_sha256_file(model_path),
            inputs=[
                TensorSpec(
                    name=input_name,
                    dtype=dtype,
                    shape=[None, n_features],
                    feature_names=list(feature_names),
                )
            ],
            outputs=outputs,
            created_utc=datetime.now(UTC),
            metadata=dict(metadata or {}),
        )
    except ValidationError as exc:
        raise PluginLoadError(f"exported manifest for '{plugin_id}' is invalid: {exc}") from exc

    manifest_path = output_dir / f"{plugin_id}.manifest.json"
    manifest_path.write_text(
        json.dumps(json.loads(manifest.model_dump_json()), indent=2) + "\n", encoding="utf-8"
    )
    return manifest_path
