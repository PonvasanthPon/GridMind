"""GRIDMIND simulation package.

Authoritative three-phase OpenDSS physics, the IEEE Std C57.91-2011 Clause 7
transformer thermal model, the deterministic virtual sensor emulator and the
coupled scenario runner.  OpenDSS is the sole power-flow solver in this package;
nothing here re-implements network physics.
"""

from gridmind.simulation.opendss_engine import (
    BESSUnitConfig,
    FeederConfig,
    OpenDSSConvergenceError,
    OpenDSSEngine,
    PowerFlowSnapshot,
    PVUnitConfig,
    SwitchConfig,
    TopologyEdge,
    TransformerElectricalState,
    VoltageLimits,
    load_feeder_config,
)
from gridmind.simulation.thermal_model import (
    NORMAL_INSULATION_LIFE_HOURS,
    C5791Config,
    ThermalForecastResult,
    ThermalRegime,
    TransformerThermalBank,
    TransformerThermalConfig,
    TransformerThermalModel,
    TransformerThermalState,
    aging_acceleration_factor,
    classify_thermal_regime,
    load_c5791_config,
)

__all__ = [
    "NORMAL_INSULATION_LIFE_HOURS",
    "BESSUnitConfig",
    "C5791Config",
    "FeederConfig",
    "OpenDSSConvergenceError",
    "OpenDSSEngine",
    "PVUnitConfig",
    "PowerFlowSnapshot",
    "SwitchConfig",
    "ThermalForecastResult",
    "ThermalRegime",
    "TopologyEdge",
    "TransformerElectricalState",
    "TransformerThermalBank",
    "TransformerThermalConfig",
    "TransformerThermalModel",
    "TransformerThermalState",
    "VoltageLimits",
    "aging_acceleration_factor",
    "classify_thermal_regime",
    "load_c5791_config",
    "load_feeder_config",
]
