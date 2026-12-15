"""Module 1 - Transformer Intelligence.

Physics-residual thermal-stress monitoring, ONNX edge-AI risk classification
and dynamic thermal headroom estimation for distribution transformers.  Scoped
prognostics only - no multi-year RUL claims.
"""

from gridmind.modules.transformer_intel.features import (
    FEATURE_COUNT,
    FEATURE_NAMES,
    extract_feature_vector,
)
from gridmind.modules.transformer_intel.monitor import (
    HeadroomConfig,
    RiskThresholds,
    TransformerIntelConfig,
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
    "FEATURE_COUNT",
    "FEATURE_NAMES",
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "HeadroomConfig",
    "RiskThresholds",
    "TrainingMetrics",
    "TransformerIntelConfig",
    "TransformerIntelligenceMonitor",
    "extract_feature_vector",
    "generate_physics_dataset",
    "load_transformer_intel_config",
    "train_and_export_transformer_risk",
]
