"""GRIDMIND edge inference runtime.

A reusable, thread-safe ONNX Runtime plugin host modelled on Ecrio's ``iota-e``
AI Model Plug-in architecture: manifest-driven lifecycle, SHA-256 integrity,
strict tensor contracts and per-plugin latency telemetry.

Part C Stage 1 adds the cross-module decision fusion engine, safety guardrails,
SQLite WAL offline persistence/outbox store and the unified 5-module pipeline.
Pipeline symbols are loaded lazily so module packages may import the ONNX host
without a circular import cycle.
"""

from typing import TYPE_CHECKING, Any

from gridmind.edge_runtime.decision_engine import (
    GRIDMIND_NAMESPACE_UUID,
    DecisionEngineConfig,
    DecisionFusionEngine,
    DeduplicationConfig,
    FusedDecisionSnapshot,
    OfflineSyncConfig,
    RiskWeightsConfig,
    SafetyConfig,
    SafetyViolationRecord,
    ThresholdsConfig,
    deterministic_alert_id,
    load_decision_engine_config,
)
from gridmind.edge_runtime.offline_store import (
    CloudSyncSink,
    ConnectivityAuditEntry,
    ConnectivityMode,
    EdgeStoreStats,
    OfflineEdgeStore,
    OfflineResilienceManager,
    OutboxRecord,
    SimulatedCloudSink,
    StepPersistenceResult,
    SyncDrainReport,
)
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

if TYPE_CHECKING:
    from gridmind.edge_runtime.pipeline import EdgeStepOutput, GridMindEdgePipeline

__all__ = [
    "GRIDMIND_NAMESPACE_UUID",
    "CloudSyncSink",
    "ConnectivityAuditEntry",
    "ConnectivityMode",
    "DecisionEngineConfig",
    "DecisionFusionEngine",
    "DeduplicationConfig",
    "EdgeRuntimeConfig",
    "EdgeStepOutput",
    "EdgeStoreStats",
    "FusedDecisionSnapshot",
    "GridMindEdgePipeline",
    "ModelManifest",
    "OfflineEdgeStore",
    "OfflineResilienceManager",
    "OfflineSyncConfig",
    "OnnxPluginHost",
    "OutboxRecord",
    "PluginError",
    "PluginInferenceResult",
    "PluginLoadError",
    "PluginMetricsSnapshot",
    "PluginNotFoundError",
    "PluginSchemaError",
    "RiskWeightsConfig",
    "SafetyConfig",
    "SafetyViolationRecord",
    "SimulatedCloudSink",
    "StepPersistenceResult",
    "SyncDrainReport",
    "TensorSpec",
    "ThresholdsConfig",
    "deterministic_alert_id",
    "export_sklearn_to_onnx_plugin",
    "load_decision_engine_config",
    "load_edge_runtime_config",
]

_PIPELINE_EXPORTS = frozenset({"EdgeStepOutput", "GridMindEdgePipeline"})


def __getattr__(name: str) -> Any:
    if name in _PIPELINE_EXPORTS:
        from gridmind.edge_runtime import pipeline

        return getattr(pipeline, name)
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")
