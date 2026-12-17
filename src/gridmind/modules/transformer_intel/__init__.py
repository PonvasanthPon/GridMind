"""Module 1 - Transformer Intelligence.

Physics-residual thermal-stress monitoring, 5-mode ONNX fault diagnosis,
dynamic thermal headroom estimation, short-horizon thermal trajectory forecasting
and fleet-level Composite Health Index ranking for distribution transformers.
Scoped prognostics only - no multi-year RUL claims.
"""

from gridmind.modules.transformer_intel.fault_trainer import (
    DEFAULT_SAMPLES_PER_CLASS,
    DEFAULT_TRAINING_SEED,
    FaultDatasetBundle,
    FaultModeTrainingMetrics,
    generate_fault_mode_dataset,
    train_and_export_transformer_fault_mode,
)
from gridmind.modules.transformer_intel.fault_trainer import PLUGIN_ID as FAULT_MODE_PLUGIN_ID
from gridmind.modules.transformer_intel.fault_trainer import (
    PLUGIN_VERSION as FAULT_MODE_PLUGIN_VERSION,
)
from gridmind.modules.transformer_intel.features import (
    FAULT_MODE_CLASSES,
    FAULT_MODE_FEATURE_COUNT,
    FAULT_MODE_FEATURE_NAMES,
    FEATURE_COUNT,
    FEATURE_NAMES,
    extract_fault_mode_feature_vector,
    extract_fault_mode_features_from_reading,
    extract_feature_vector,
)
from gridmind.modules.transformer_intel.monitor import (
    HeadroomConfig,
    HealthIndexBreakdown,
    RiskThresholds,
    TransformerIntelConfig,
    TransformerIntelCoordinator,
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
)
from gridmind.modules.transformer_intel.trainer import (
    PLUGIN_ID,
    PLUGIN_VERSION,
    TrainingMetrics,
    generate_physics_dataset,
    train_and_export_transformer_risk,
)

__all__ = [
    "DEFAULT_SAMPLES_PER_CLASS",
    "DEFAULT_TRAINING_SEED",
    "FAULT_MODE_CLASSES",
    "FAULT_MODE_FEATURE_COUNT",
    "FAULT_MODE_FEATURE_NAMES",
    "FAULT_MODE_PLUGIN_ID",
    "FAULT_MODE_PLUGIN_VERSION",
    "FEATURE_COUNT",
    "FEATURE_NAMES",
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "FaultDatasetBundle",
    "FaultModeTrainingMetrics",
    "HeadroomConfig",
    "HealthIndexBreakdown",
    "RiskThresholds",
    "TrainingMetrics",
    "TransformerIntelConfig",
    "TransformerIntelCoordinator",
    "TransformerIntelligenceMonitor",
    "extract_fault_mode_feature_vector",
    "extract_fault_mode_features_from_reading",
    "extract_feature_vector",
    "generate_fault_mode_dataset",
    "generate_physics_dataset",
    "load_transformer_intel_config",
    "train_and_export_transformer_fault_mode",
    "train_and_export_transformer_risk",
]
