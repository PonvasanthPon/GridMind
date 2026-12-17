"""Canonical GRIDMIND data contracts (Parts A-D).

Every inter-module payload is an immutable, versioned Pydantic v2 model defined
here.  All models inherit :class:`~gridmind.schemas.common.GridMindModel`
(``frozen=True``, ``extra="forbid"``) and every top-level envelope carries a
``schema_version``.
"""

from gridmind.schemas.alerts import (
    EcrioAlertEnvelope,
    GlassOverlayStep,
    GlassOverlaySteps,
    MobileAlertCard,
    SyncStatus,
)
from gridmind.schemas.common import (
    FaultType,
    GridMindModel,
    PhaseVoltages,
    RiskLevel,
    SeverityLevel,
    SourceModule,
    UtcDatetime,
    utc_now,
    validate_phase_keys,
    validate_utc_timestamp,
)
from gridmind.schemas.events import (
    CustomerImpactSummary,
    DispatchPlanEvent,
    FaultLocationCandidate,
    FlisrCandidateEvaluation,
    FlisrIncidentRecord,
    FlisrIncidentStatus,
    FlisrPlanEvent,
    LossClassification,
    MicrogridAdvisory,
    MicrogridAdvisorySyncStatus,
    NtlAuditEvent,
    ProtectionSafetyReport,
    StateEstimateResult,
    SuspiciousAccountRecord,
    SwitchingStep,
    TransformerFaultMode,
    TransformerFleetSummary,
    TransformerRiskEvent,
)
from gridmind.schemas.telemetry import (
    BusVoltageMeasurement,
    SensorQualityFlag,
    SmartMeterReading,
    TelemetryFrame,
    TransformerSensorReading,
)

__all__ = [
    "BusVoltageMeasurement",
    "CustomerImpactSummary",
    "DispatchPlanEvent",
    "EcrioAlertEnvelope",
    "FaultLocationCandidate",
    "FaultType",
    "FlisrCandidateEvaluation",
    "FlisrIncidentRecord",
    "FlisrIncidentStatus",
    "FlisrPlanEvent",
    "GlassOverlayStep",
    "GlassOverlaySteps",
    "GridMindModel",
    "LossClassification",
    "MicrogridAdvisory",
    "MicrogridAdvisorySyncStatus",
    "MobileAlertCard",
    "NtlAuditEvent",
    "PhaseVoltages",
    "ProtectionSafetyReport",
    "RiskLevel",
    "SensorQualityFlag",
    "SeverityLevel",
    "SmartMeterReading",
    "SourceModule",
    "StateEstimateResult",
    "SuspiciousAccountRecord",
    "SwitchingStep",
    "SyncStatus",
    "TelemetryFrame",
    "TransformerFaultMode",
    "TransformerFleetSummary",
    "TransformerRiskEvent",
    "TransformerSensorReading",
    "UtcDatetime",
    "utc_now",
    "validate_phase_keys",
    "validate_utc_timestamp",
]
