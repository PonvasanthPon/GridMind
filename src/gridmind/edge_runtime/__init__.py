"""GRIDMIND edge inference runtime.

A reusable, thread-safe ONNX Runtime plugin host modelled on Ecrio's ``iota-e``
AI Model Plug-in architecture: manifest-driven lifecycle, SHA-256 integrity,
strict tensor contracts and per-plugin latency telemetry.

Part C Stage 1 adds the cross-module decision fusion engine, safety guardrails,
SQLite WAL offline persistence/outbox store and the unified 5-module pipeline.
Pipeline symbols are loaded lazily so module packages may import the ONNX host
without a circular import cycle.
"""

import importlib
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
    deterministic_flisr_incident_id,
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
    from gridmind.edge_runtime.api import (
        AlertActionRequest,
        ConnectivityToggleRequest,
        ErrorDetailResponse,
        create_app,
        get_app,
    )
    from gridmind.edge_runtime.ecrio_adapter import (
        AdapterStateError,
        AdapterValidationError,
        ConnectivityStatusResponse,
        DefaultPluginConfig,
        EcrioAdapterConfig,
        EcrioAdapterService,
        EcrioCompatibilityProfile,
        EcrioGlassPayload,
        EcrioMobilePayload,
        EdgeGatewayHeartbeat,
        McpttConfig,
        McpttEscalationTranscript,
        PluginInferenceRequest,
        PluginInferenceResponse,
        PluginRegistryEntry,
        PluginTensorSpecView,
        ScenarioExecutionSummary,
        ScenarioRunRequest,
        ScenariosConfig,
        ScenarioStepTrace,
        ScenarioTracePayload,
        TopologyEdgeView,
        load_ecrio_adapter_config,
    )
    from gridmind.edge_runtime.pipeline import EdgeStepOutput, GridMindEdgePipeline

__all__ = [
    "GRIDMIND_NAMESPACE_UUID",
    "AdapterStateError",
    "AdapterValidationError",
    "AlertActionRequest",
    "CloudSyncSink",
    "ConnectivityAuditEntry",
    "ConnectivityMode",
    "ConnectivityStatusResponse",
    "ConnectivityToggleRequest",
    "DecisionEngineConfig",
    "DecisionFusionEngine",
    "DeduplicationConfig",
    "DefaultPluginConfig",
    "EcrioAdapterConfig",
    "EcrioAdapterService",
    "EcrioCompatibilityProfile",
    "EcrioGlassPayload",
    "EcrioMobilePayload",
    "EdgeGatewayHeartbeat",
    "EdgeRuntimeConfig",
    "EdgeStepOutput",
    "EdgeStoreStats",
    "ErrorDetailResponse",
    "FusedDecisionSnapshot",
    "GridMindEdgePipeline",
    "McpttConfig",
    "McpttEscalationTranscript",
    "ModelManifest",
    "OfflineEdgeStore",
    "OfflineResilienceManager",
    "OfflineSyncConfig",
    "OnnxPluginHost",
    "OutboxRecord",
    "PluginError",
    "PluginInferenceRequest",
    "PluginInferenceResponse",
    "PluginInferenceResult",
    "PluginLoadError",
    "PluginMetricsSnapshot",
    "PluginNotFoundError",
    "PluginRegistryEntry",
    "PluginSchemaError",
    "PluginTensorSpecView",
    "RiskWeightsConfig",
    "SafetyConfig",
    "SafetyViolationRecord",
    "ScenarioExecutionSummary",
    "ScenarioRunRequest",
    "ScenarioStepTrace",
    "ScenarioTracePayload",
    "ScenariosConfig",
    "SimulatedCloudSink",
    "StepPersistenceResult",
    "SyncDrainReport",
    "TensorSpec",
    "ThresholdsConfig",
    "TopologyEdgeView",
    "create_app",
    "deterministic_alert_id",
    "deterministic_flisr_incident_id",
    "export_sklearn_to_onnx_plugin",
    "get_app",
    "load_decision_engine_config",
    "load_ecrio_adapter_config",
    "load_edge_runtime_config",
]

_LAZY_EXPORTS: dict[str, str] = {
    "AdapterStateError": "ecrio_adapter",
    "AdapterValidationError": "ecrio_adapter",
    "AlertActionRequest": "api",
    "ConnectivityStatusResponse": "ecrio_adapter",
    "ConnectivityToggleRequest": "api",
    "DefaultPluginConfig": "ecrio_adapter",
    "EcrioAdapterConfig": "ecrio_adapter",
    "EcrioAdapterService": "ecrio_adapter",
    "EcrioCompatibilityProfile": "ecrio_adapter",
    "EcrioGlassPayload": "ecrio_adapter",
    "EcrioMobilePayload": "ecrio_adapter",
    "EdgeGatewayHeartbeat": "ecrio_adapter",
    "EdgeStepOutput": "pipeline",
    "ErrorDetailResponse": "api",
    "GridMindEdgePipeline": "pipeline",
    "McpttConfig": "ecrio_adapter",
    "McpttEscalationTranscript": "ecrio_adapter",
    "PluginInferenceRequest": "ecrio_adapter",
    "PluginInferenceResponse": "ecrio_adapter",
    "PluginRegistryEntry": "ecrio_adapter",
    "PluginTensorSpecView": "ecrio_adapter",
    "ScenarioExecutionSummary": "ecrio_adapter",
    "ScenarioRunRequest": "ecrio_adapter",
    "ScenarioStepTrace": "ecrio_adapter",
    "ScenarioTracePayload": "ecrio_adapter",
    "ScenariosConfig": "ecrio_adapter",
    "TopologyEdgeView": "ecrio_adapter",
    "create_app": "api",
    "get_app": "api",
    "load_ecrio_adapter_config": "ecrio_adapter",
}


def __getattr__(name: str) -> Any:
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is not None:
        module = importlib.import_module(f"gridmind.edge_runtime.{module_name}")
        return getattr(module, name)
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")
