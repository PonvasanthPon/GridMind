"""GRIDMIND edge inference runtime.

A reusable, thread-safe ONNX Runtime plugin host modelled on Ecrio's ``iota-e``
AI Model Plug-in architecture: manifest-driven lifecycle, SHA-256 integrity,
strict tensor contracts and per-plugin latency telemetry.
"""

from gridmind.edge_runtime.onnx_plugin_host import (
    EdgeRuntimeConfig,
    ModelManifest,
    OnnxPluginHost,
    PluginError,
    PluginInferenceResult,
    PluginLoadError,
    PluginMetricsSnapshot,
    PluginNotFoundError,
    PluginSchemaError,
    TensorSpec,
    export_sklearn_to_onnx_plugin,
    load_edge_runtime_config,
)

__all__ = [
    "EdgeRuntimeConfig",
    "ModelManifest",
    "OnnxPluginHost",
    "PluginError",
    "PluginInferenceResult",
    "PluginLoadError",
    "PluginMetricsSnapshot",
    "PluginNotFoundError",
    "PluginSchemaError",
    "TensorSpec",
    "export_sklearn_to_onnx_plugin",
    "load_edge_runtime_config",
]
