"""Unit tests for the ONNX Runtime plugin host (Part B, Stage 1, Phase 1)."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge

from gridmind.edge_runtime import (
    EdgeRuntimeConfig,
    ModelManifest,
    OnnxPluginHost,
    PluginLoadError,
    PluginNotFoundError,
    PluginSchemaError,
    TensorSpec,
    export_sklearn_to_onnx_plugin,
    load_edge_runtime_config,
)
from gridmind.schemas import SourceModule

ROOT = Path(__file__).resolve().parents[2]
EDGE_RUNTIME_CONFIG = ROOT / "configs" / "edge_runtime.yaml"
N_FEATURES = 4
FEATURE_NAMES = ["f0", "f1", "f2", "f3"]


@pytest.fixture(scope="module")
def training_data() -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(7)
    features = rng.normal(size=(128, N_FEATURES)).astype(np.float32)
    targets = (
        2.0 * features[:, 0] - 1.5 * features[:, 1] + 0.75 * features[:, 2] + 0.25
    ).astype(np.float32)
    return features, targets


@pytest.fixture(scope="module")
def ridge_model(training_data: tuple[np.ndarray, np.ndarray]) -> Ridge:
    features, targets = training_data
    return Ridge().fit(features, targets)


def _export(
    model: object,
    output_dir: Path,
    *,
    plugin_id: str = "transformer_risk",
    version: str = "1.0.0",
) -> Path:
    return export_sklearn_to_onnx_plugin(
        model,
        plugin_id=plugin_id,
        version=version,
        module_owner=SourceModule.TRANSFORMER_INTEL,
        description="Unit-test ridge regressor",
        n_features=N_FEATURES,
        feature_names=FEATURE_NAMES,
        output_dir=output_dir,
        metadata={"training_rows": 128},
    )


@pytest.fixture
def ridge_plugin(tmp_path: Path, ridge_model: Ridge) -> tuple[Path, OnnxPluginHost]:
    manifest_path = _export(ridge_model, tmp_path)
    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(manifest_path)
    return manifest_path, host


# --------------------------------------------------------------------------- #
# Export + load lifecycle
# --------------------------------------------------------------------------- #
def test_export_writes_manifest_with_matching_digest(
    tmp_path: Path, ridge_model: Ridge
) -> None:
    manifest_path = _export(ridge_model, tmp_path)
    manifest = ModelManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))

    assert manifest.plugin_id == "transformer_risk"
    assert manifest.version == "1.0.0"
    assert manifest.module_owner is SourceModule.TRANSFORMER_INTEL
    assert manifest.sha256 is not None and len(manifest.sha256) == 64
    assert manifest.inputs[0].name == "features"
    assert manifest.inputs[0].shape == [None, N_FEATURES]
    assert manifest.inputs[0].feature_names == FEATURE_NAMES
    assert manifest.outputs
    assert (tmp_path / manifest.model_filename).is_file()


def test_inference_matches_sklearn_reference(
    ridge_plugin: tuple[Path, OnnxPluginHost],
    ridge_model: Ridge,
    training_data: tuple[np.ndarray, np.ndarray],
) -> None:
    _manifest_path, host = ridge_plugin
    features, _targets = training_data

    result = host.infer("transformer_risk", {"features": features[:16]})
    expected = ridge_model.predict(features[:16]).astype(np.float32)

    assert list(result.outputs) == ["variable"]
    assert result.outputs["variable"].dtype == np.float32
    assert np.allclose(result.outputs["variable"].ravel(), expected, atol=1e-5)
    assert result.plugin_id == "transformer_risk"
    assert result.version == "1.0.0"
    assert result.latency_ms >= 0.0


def test_latency_metrics_populate(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    features = np.zeros((8, N_FEATURES), dtype=np.float32)

    metrics_before = host.get_metrics("transformer_risk")
    assert metrics_before.total_inferences == 0
    assert metrics_before.p50_latency_ms is None
    assert metrics_before.last_inference_utc is None

    for _ in range(10):
        host.infer("transformer_risk", {"features": features})

    metrics = host.get_metrics("transformer_risk")
    assert metrics.total_inferences == 10
    assert metrics.error_count == 0
    assert metrics.p50_latency_ms is not None
    assert metrics.p95_latency_ms is not None
    assert metrics.max_latency_ms is not None
    assert metrics.p95_latency_ms >= metrics.p50_latency_ms
    assert metrics.max_latency_ms >= metrics.p95_latency_ms
    assert metrics.last_inference_utc is not None
    assert metrics.providers == ["CPUExecutionProvider"]


def test_result_is_json_serialisable(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    result = host.infer("transformer_risk", {"features": np.ones((2, N_FEATURES), np.float32)})
    payload = result.to_dict()

    assert payload["plugin_id"] == "transformer_risk"
    assert isinstance(payload["outputs"]["variable"], list)
    assert json.dumps(payload)


# --------------------------------------------------------------------------- #
# Integrity
# --------------------------------------------------------------------------- #
def test_tampered_model_is_rejected(tmp_path: Path, ridge_model: Ridge) -> None:
    manifest_path = _export(ridge_model, tmp_path)
    model_path = tmp_path / "transformer_risk.onnx"

    data = bytearray(model_path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    model_path.write_bytes(bytes(data))

    host = OnnxPluginHost(require_checksum=True)
    with pytest.raises(PluginLoadError, match="SHA-256 mismatch"):
        host.load_plugin(manifest_path)


def test_missing_checksum_is_rejected_when_required(tmp_path: Path, ridge_model: Ridge) -> None:
    manifest_path = _export(ridge_model, tmp_path)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["sha256"] = None
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    host = OnnxPluginHost(require_checksum=True)
    with pytest.raises(PluginLoadError, match="no sha256"):
        host.load_plugin(manifest_path)


def test_missing_files_are_rejected(tmp_path: Path, ridge_model: Ridge) -> None:
    host = OnnxPluginHost()
    with pytest.raises(PluginLoadError, match="manifest not found"):
        host.load_plugin(tmp_path / "nope.manifest.json")

    manifest_path = _export(ridge_model, tmp_path)
    (tmp_path / "transformer_risk.onnx").unlink()
    with pytest.raises(PluginLoadError, match="ONNX model file not found"):
        host.load_plugin(manifest_path)


def test_manifest_signature_mismatch_is_rejected(tmp_path: Path, ridge_model: Ridge) -> None:
    manifest_path = _export(ridge_model, tmp_path)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["inputs"][0]["name"] = "wrong_name"
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    host = OnnxPluginHost()
    with pytest.raises(PluginLoadError, match="input names mismatch"):
        host.load_plugin(manifest_path)


def test_corrupt_onnx_graph_is_rejected(tmp_path: Path, ridge_model: Ridge) -> None:
    manifest_path = _export(ridge_model, tmp_path)
    model_path = tmp_path / "transformer_risk.onnx"
    model_path.write_bytes(b"not an onnx graph at all")

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["sha256"] = None
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    host = OnnxPluginHost()
    with pytest.raises(PluginLoadError, match="failed to create ONNX session"):
        host.load_plugin(manifest_path)


# --------------------------------------------------------------------------- #
# Schema enforcement
# --------------------------------------------------------------------------- #
def test_wrong_input_name_is_rejected(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    with pytest.raises(PluginSchemaError, match="expects inputs"):
        host.infer("transformer_risk", {"wrong": np.zeros((2, N_FEATURES), np.float32)})
    assert host.get_metrics("transformer_risk").error_count == 1


def test_wrong_feature_count_is_rejected(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    with pytest.raises(PluginSchemaError, match="axis 1"):
        host.infer("transformer_risk", {"features": np.zeros((2, N_FEATURES + 1), np.float32)})
    assert host.get_metrics("transformer_risk").error_count == 1


def test_wrong_rank_is_rejected(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    with pytest.raises(PluginSchemaError, match="rank"):
        host.infer("transformer_risk", {"features": np.zeros((N_FEATURES,), np.float32)})


def test_wrong_dtype_is_rejected(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    with pytest.raises(PluginSchemaError, match="dtype"):
        host.infer("transformer_risk", {"features": np.zeros((2, N_FEATURES), np.float64)})


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf])
def test_non_finite_inputs_are_rejected(
    ridge_plugin: tuple[Path, OnnxPluginHost], bad_value: float
) -> None:
    _manifest_path, host = ridge_plugin
    features = np.zeros((2, N_FEATURES), np.float32)
    features[0, 0] = bad_value
    with pytest.raises(PluginSchemaError, match="NaN or Inf"):
        host.infer("transformer_risk", {"features": features})


def test_empty_batch_is_rejected(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    with pytest.raises(PluginSchemaError, match="batch dimension"):
        host.infer("transformer_risk", {"features": np.zeros((0, N_FEATURES), np.float32)})


def test_unknown_plugin_is_rejected(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    with pytest.raises(PluginNotFoundError, match="not loaded"):
        host.infer("does_not_exist", {"features": np.zeros((1, N_FEATURES), np.float32)})
    with pytest.raises(PluginNotFoundError):
        host.get_metrics("does_not_exist")
    with pytest.raises(PluginNotFoundError):
        host.unload_plugin("does_not_exist")


# --------------------------------------------------------------------------- #
# Registry management
# --------------------------------------------------------------------------- #
def test_list_unload_and_health_check(tmp_path: Path, ridge_model: Ridge) -> None:
    host = OnnxPluginHost(require_checksum=True)
    first = host.load_plugin(_export(ridge_model, tmp_path, plugin_id="ntl_ranker"))
    second = host.load_plugin(_export(ridge_model, tmp_path, plugin_id="pv_load_forecast"))

    assert [manifest.plugin_id for manifest in host.list_plugins()] == [
        "ntl_ranker",
        "pv_load_forecast",
    ]
    assert first.plugin_id != second.plugin_id

    health = host.health_check()
    assert health["status"] == "HEALTHY"
    assert health["loaded_plugins"] == 2
    assert health["providers"] == ["CPUExecutionProvider"]
    assert health["require_checksum"] is True
    assert set(health["plugins"]) == {"ntl_ranker", "pv_load_forecast"}

    host.unload_plugin("ntl_ranker")
    assert [manifest.plugin_id for manifest in host.list_plugins()] == ["pv_load_forecast"]
    assert host.get_all_metrics().keys() == {"pv_load_forecast"}


def test_hot_reload_replaces_the_version(tmp_path: Path, ridge_model: Ridge) -> None:
    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(_export(ridge_model, tmp_path, version="1.0.0"))
    assert host.list_plugins()[0].version == "1.0.0"

    host.load_plugin(_export(ridge_model, tmp_path, version="2.1.0"))
    manifests = host.list_plugins()
    assert len(manifests) == 1
    assert manifests[0].version == "2.1.0"
    assert host.get_metrics("transformer_risk").version == "2.1.0"


def test_concurrent_inference_is_thread_safe(ridge_plugin: tuple[Path, OnnxPluginHost]) -> None:
    _manifest_path, host = ridge_plugin
    features = np.ones((4, N_FEATURES), np.float32)
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def worker() -> int:
        barrier.wait()
        for _ in range(20):
            try:
                host.infer("transformer_risk", {"features": features})
            except BaseException as exc:
                errors.append(exc)
        return 20

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: worker(), range(4)))

    assert sum(results) == 80
    assert errors == []
    metrics = host.get_metrics("transformer_risk")
    assert metrics.total_inferences == 80
    assert metrics.error_count == 0


# --------------------------------------------------------------------------- #
# Model / config validation
# --------------------------------------------------------------------------- #
def test_tensor_spec_rejects_dynamic_non_batch_dimension() -> None:
    with pytest.raises(ValidationError, match="leading batch dimension"):
        TensorSpec(name="x", dtype="float32", shape=[4, None])
    with pytest.raises(ValidationError, match="must be positive"):
        TensorSpec(name="x", dtype="float32", shape=[None, 0])


def test_manifest_rejects_malformed_digest() -> None:
    from datetime import UTC, datetime

    with pytest.raises(ValidationError, match="64-character"):
        ModelManifest(
            plugin_id="p",
            version="1.0.0",
            module_owner=SourceModule.ENERGY_LOSS,
            description="d",
            model_filename="p.onnx",
            sha256="abc",
            inputs=[TensorSpec(name="features", dtype="float32", shape=[None, 2])],
            outputs=[TensorSpec(name="variable", dtype="float32", shape=[None, 1])],
            created_utc=datetime.now(UTC),
        )


def test_edge_runtime_config_defaults() -> None:
    config = load_edge_runtime_config(EDGE_RUNTIME_CONFIG)
    assert isinstance(config, EdgeRuntimeConfig)
    assert config.providers == ["CPUExecutionProvider"]
    assert config.latency_window == 512
    assert config.require_checksum is True
    assert config.model_directory == "data/models"

    host = OnnxPluginHost.from_config(config)
    assert host.providers == ("CPUExecutionProvider",)
    assert host.require_checksum is True


def test_export_rejects_inconsistent_feature_names(tmp_path: Path, ridge_model: Ridge) -> None:
    with pytest.raises(ValueError, match="feature_names"):
        export_sklearn_to_onnx_plugin(
            ridge_model,
            plugin_id="bad",
            version="1.0.0",
            module_owner=SourceModule.ENERGY_LOSS,
            description="d",
            n_features=N_FEATURES,
            feature_names=["only_one"],
            output_dir=tmp_path,
        )


def test_random_forest_regressor_exports_and_runs(tmp_path: Path, training_data) -> None:
    features, targets = training_data
    model = RandomForestRegressor(n_estimators=5, random_state=0).fit(features, targets)
    manifest_path = _export(model, tmp_path, plugin_id="pv_load_forecast")

    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(manifest_path)
    assert manifest.outputs[0].dtype == "float32"

    result = host.infer("pv_load_forecast", {"features": features[:4]})
    assert np.allclose(
        result.outputs["variable"].ravel(),
        model.predict(features[:4]).astype(np.float32),
        atol=1e-5,
    )
