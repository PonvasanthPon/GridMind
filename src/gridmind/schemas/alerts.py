"""Contract 7 - ``EcrioAlertEnvelope``: decision engine -> Ecrio adapter -> UI.

Field shapes are aligned with Ecrio's documented ``iota-e`` alerting, ``iota-dm``
Mobile AI SDK cards and ``iota-dg`` Smart Glasses HUD step overlays: short,
HUD-safe strings, concrete field checklists and an explicit offline-first sync
state so alerts survive a disconnected edge.
"""

from enum import StrEnum

from pydantic import Field

from gridmind.schemas.common import GridMindModel, SeverityLevel, SourceModule, UtcDatetime


class SyncStatus(StrEnum):
    """Offline-first delivery state of an alert."""

    LOCAL_QUEUED = "LOCAL_QUEUED"
    SYNCED = "SYNCED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


class MobileAlertCard(GridMindModel):
    """``iota-dm`` mobile alert card."""

    headline: str
    asset_id: str
    severity: SeverityLevel
    key_metrics: dict[str, str]
    root_cause_summary: str
    inspection_checklist: list[str] = Field(min_length=1)
    requires_acknowledgment: bool = True


class GlassOverlayStep(GridMindModel):
    """One HUD-safe instruction step for ``iota-dg`` smart glasses."""

    step_number: int = Field(ge=1)
    short_instruction: str = Field(max_length=80)
    safety_warning: str | None = Field(default=None, max_length=80)


class GlassOverlaySteps(GridMindModel):
    """``iota-dg`` smart-glasses overlay sequence."""

    asset_id: str
    hud_banner: str = Field(max_length=60)
    steps: list[GlassOverlayStep] = Field(min_length=1)


class EcrioAlertEnvelope(GridMindModel):
    """Versioned alert envelope fanned out to mobile and HUD channels."""

    schema_version: str = "1.0.0"
    alert_id: str
    timestamp_utc: UtcDatetime
    feeder_id: str
    source_module: SourceModule
    severity: SeverityLevel
    asset_id: str
    summary: str
    mobile_card: MobileAlertCard
    glass_steps: GlassOverlaySteps
    sync_status: SyncStatus = SyncStatus.LOCAL_QUEUED
    operator_notes: str | None = None
    acknowledged_at_utc: UtcDatetime | None = None
    resolved_at_utc: UtcDatetime | None = None
