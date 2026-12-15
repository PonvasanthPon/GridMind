"""Shared primitives for every GRIDMIND inter-module data contract.

All cross-module communication (Parts A-D) flows through the immutable,
versioned Pydantic v2 models defined in this package.  Every model inherits
:class:`GridMindModel`, which enforces ``frozen=True`` and ``extra="forbid"``.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

_VALID_PHASES = frozenset({1, 2, 3})


def validate_utc_timestamp(value: datetime) -> datetime:
    """Reject naive datetimes and any non-UTC offset."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware UTC; naive datetimes are rejected")
    if value.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be expressed in UTC (offset must be +00:00)")
    return value


def validate_phase_keys(value: dict[int, float]) -> dict[int, float]:
    """Reject phase keys outside {1, 2, 3}."""
    invalid = sorted(set(value) - _VALID_PHASES)
    if invalid:
        raise ValueError(f"phase keys must be a subset of {{1, 2, 3}}; got {invalid}")
    return value


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


UtcDatetime = Annotated[datetime, AfterValidator(validate_utc_timestamp)]
PhaseVoltages = Annotated[dict[int, float], AfterValidator(validate_phase_keys)]


class GridMindModel(BaseModel):
    """Base class for all GRIDMIND contracts: immutable and closed."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)


class SeverityLevel(StrEnum):
    """Operator-facing alert severity."""

    INFO = "INFO"
    WARNING = "WARNING"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class RiskLevel(StrEnum):
    """Asset risk classification used by Module 1."""

    NORMAL = "NORMAL"
    ELEVATED = "ELEVATED"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class FaultType(StrEnum):
    """Fault classification shared by Module 2 and the simulation layer."""

    NONE = "NONE"
    SLG = "SLG"
    LL = "LL"
    THREE_PHASE = "THREE_PHASE"


class SourceModule(StrEnum):
    """GRIDMIND module that produced a contract payload."""

    SIMULATION = "simulation"
    TRANSFORMER_INTEL = "transformer_intel"
    FAULT_FLISR = "fault_flisr"
    RENEWABLE_EMS = "renewable_ems"
    STATE_ESTIMATION = "state_estimation"
    ENERGY_LOSS = "energy_loss"
    DECISION_ENGINE = "decision_engine"
