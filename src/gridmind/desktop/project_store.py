"""Native ``.gmd`` project-file schema, persistence and recent-file store.

A ``.gmd`` file is indented, human-readable UTF-8 JSON validated by Pydantic.
It captures the workspace (feeder, scenario, study mode, playback step,
display overlays), engineering display preferences and alarm lifecycle state.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from gridmind.desktop import __version__

MAX_RECENT_PROJECTS = 8

VoltageUnit = Literal["pu", "kV"]
TemperatureUnit = Literal["C", "F"]
DecimalPrecision = Literal[2, 3, 4]
SpeedSetting = Literal["1x", "2x", "5x", "10x"]

SPEED_VALUES: dict[str, float] = {
    "1x": 1.0,
    "2x": 2.0,
    "5x": 5.0,
    "10x": 10.0,
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DisplayOptions(BaseModel):
    """Persisted CAD overlay toggles."""

    model_config = ConfigDict(extra="forbid")

    show_grid_dots: bool = True
    voltage_contour: bool = False
    show_telemetry_labels: bool = True


class ProjectPreferences(BaseModel):
    """Engineering display preferences persisted in QSettings and ``.gmd``."""

    model_config = ConfigDict(extra="forbid")

    voltage_unit: VoltageUnit = "pu"
    temp_unit: TemperatureUnit = "C"
    decimal_precision: DecimalPrecision = 3
    default_speed: SpeedSetting = "1x"

    @field_validator("default_speed", mode="before")
    @classmethod
    def _normalize_speed(cls, value: object) -> object:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            mapping = {1.0: "1x", 2.0: "2x", 5.0: "5x", 10.0: "10x"}
            return mapping.get(float(value), str(value))
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if cleaned in ("1", "1.0", "1x"):
                return "1x"
            if cleaned in ("2", "2.0", "2x"):
                return "2x"
            if cleaned in ("5", "5.0", "5x"):
                return "5x"
            if cleaned in ("10", "10.0", "10x"):
                return "10x"
        return value

    @property
    def speed_multiplier(self) -> float:
        return SPEED_VALUES[self.default_speed]


class GridMindProjectFile(BaseModel):
    """Canonical schema for a GRIDMIND native project file (`.gmd`)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    project_name: str = Field(default="GRIDMIND Project", min_length=1, max_length=160)
    author: str = Field(default="GRIDMIND Engineer", max_length=160)
    description: str = Field(default="", max_length=4000)
    created_utc: datetime = Field(default_factory=_utc_now)
    modified_utc: datetime = Field(default_factory=_utc_now)
    feeder_id: Literal["ieee13", "ieee123"] = "ieee13"
    scenario_id: Literal["scenario_a", "scenario_b", "scenario_c"] = "scenario_a"
    playback_speed: float = 1.0
    current_step: int = Field(default=0, ge=0)
    study_mode: str = "load_flow"
    display_options: DisplayOptions = Field(default_factory=DisplayOptions)
    preferences: ProjectPreferences = Field(default_factory=ProjectPreferences)
    acknowledged_alarm_ids: list[str] = Field(default_factory=list)
    resolved_alarm_ids: list[str] = Field(default_factory=list)

    @field_validator("created_utc", "modified_utc")
    @classmethod
    def _ensure_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @field_validator("playback_speed")
    @classmethod
    def _validate_speed(cls, value: float) -> float:
        if value not in (1.0, 2.0, 5.0, 10.0):
            raise ValueError("playback_speed must be one of 1, 2, 5, 10")
        return float(value)

    @field_validator("study_mode")
    @classmethod
    def _validate_study_mode(cls, value: str) -> str:
        allowed = (
            "load_flow",
            "thermal",
            "flisr",
            "microgrid",
            "state_est",
            "energy_loss",
            "scenario_lab",
            "reports",
        )
        if value not in allowed:
            raise ValueError(f"study_mode must be one of {allowed}")
        return value

    def to_json(self) -> str:
        """Return indented UTF-8 JSON with stable field ordering."""
        return json.dumps(
            self.model_dump(mode="json"),
            indent=2,
            ensure_ascii=False,
            sort_keys=False,
        )


class ProjectStoreError(RuntimeError):
    """Raised for project-file or settings persistence failures."""


class ProjectStore:
    """Read/write ``.gmd`` files and recent project entries in QSettings."""

    RECENT_KEY = "recent_projects"
    PREF_PREFIX = "preferences"

    def __init__(self, settings: object | None = None) -> None:
        # Imported lazily so pure engineering_calc/project tests do not require Qt.
        from PySide6.QtCore import QSettings

        if settings is None:
            self._settings: QSettings = QSettings("GRIDMIND", "Workstation")
        elif isinstance(settings, QSettings):
            self._settings = settings
        else:
            raise TypeError("settings must be a QSettings instance or None")

    @property
    def settings(self) -> object:
        return self._settings

    # ----------------------------- project files ---------------------------- #
    def load_project(self, path: str | Path) -> GridMindProjectFile:
        """Load and validate a ``.gmd`` file via Pydantic."""
        project_path = Path(path)
        if not project_path.is_file():
            raise ProjectStoreError(f"project file not found: {project_path}")
        try:
            raw = project_path.read_text(encoding="utf-8")
            return GridMindProjectFile.model_validate_json(raw)
        except Exception as exc:
            raise ProjectStoreError(f"invalid GRIDMIND project file: {exc}") from exc

    def save_project(
        self, project: GridMindProjectFile, path: str | Path
    ) -> GridMindProjectFile:
        """Write ``project`` as indented UTF-8 JSON and update modified_utc."""
        project_path = Path(path)
        if project_path.suffix.lower() != ".gmd":
            project_path = project_path.with_suffix(".gmd")
        project_path.parent.mkdir(parents=True, exist_ok=True)
        updated = project.model_copy(
            update={"modified_utc": _utc_now(), "schema_version": "1.0"}
        )
        try:
            project_path.write_text(updated.to_json() + "\n", encoding="utf-8")
        except OSError as exc:
            raise ProjectStoreError(f"failed to save project: {exc}") from exc
        return updated

    # ---------------------------- recent projects --------------------------- #
    def recent_projects(self) -> list[str]:
        """Return up to 8 most-recent project paths (newest first)."""
        raw = self._settings.value(self.RECENT_KEY, [])
        if isinstance(raw, str):
            values = [raw] if raw.strip() else []
        elif isinstance(raw, (list, tuple)):
            values = [str(item) for item in raw]
        else:
            values = []
        unique: list[str] = []
        for item in values:
            cleaned = item.strip()
            if cleaned and cleaned not in unique:
                unique.append(cleaned)
        return unique[:MAX_RECENT_PROJECTS]

    def add_recent_project(self, path: str | Path) -> list[str]:
        """Record one project path at the head of the recent list."""
        resolved = str(Path(path).resolve())
        entries = [resolved]
        entries.extend(
            item for item in self.recent_projects() if item != resolved
        )
        trimmed = entries[:MAX_RECENT_PROJECTS]
        self._settings.setValue(self.RECENT_KEY, trimmed)
        self._settings.sync()
        return trimmed

    def clear_recent_projects(self) -> None:
        self._settings.remove(self.RECENT_KEY)
        self._settings.sync()

    # ----------------------------- preferences ------------------------------ #
    def load_preferences(self) -> ProjectPreferences:
        """Load persisted workstation preferences (falling back to defaults)."""
        defaults = ProjectPreferences()
        try:
            voltage = self._settings.value(
                f"{self.PREF_PREFIX}/voltage_unit", defaults.voltage_unit
            )
            temp = self._settings.value(
                f"{self.PREF_PREFIX}/temp_unit", defaults.temp_unit
            )
            precision_raw = self._settings.value(
                f"{self.PREF_PREFIX}/decimal_precision", defaults.decimal_precision
            )
            speed = self._settings.value(
                f"{self.PREF_PREFIX}/default_speed", defaults.default_speed
            )
            precision = int(str(precision_raw))
            if precision not in (2, 3, 4):
                precision = defaults.decimal_precision
            speed_text = str(speed).strip().lower()
            if speed_text not in ("1x", "2x", "5x", "10x"):
                speed_text = defaults.default_speed
            return ProjectPreferences(
                voltage_unit="kV" if str(voltage).lower() == "kv" else "pu",
                temp_unit="F" if str(temp).upper() == "F" else "C",
                decimal_precision=cast(DecimalPrecision, precision),
                default_speed=cast(SpeedSetting, speed_text),
            )
        except (TypeError, ValueError):
            return defaults

    def save_preferences(self, preferences: ProjectPreferences) -> None:
        """Persist engineering display preferences into QSettings."""
        self._settings.setValue(
            f"{self.PREF_PREFIX}/voltage_unit", preferences.voltage_unit
        )
        self._settings.setValue(
            f"{self.PREF_PREFIX}/temp_unit", preferences.temp_unit
        )
        self._settings.setValue(
            f"{self.PREF_PREFIX}/decimal_precision",
            int(preferences.decimal_precision),
        )
        self._settings.setValue(
            f"{self.PREF_PREFIX}/default_speed", preferences.default_speed
        )
        self._settings.sync()

    def load_extended_settings(self) -> dict[str, object]:
        """Load optional general/simulation/visualization/AI/DB settings."""
        raw = self._settings.value(f"{self.PREF_PREFIX}/extended_json", "{}")
        if not isinstance(raw, str):
            return {}
        try:
            decoded: object = json.loads(raw)
        except ValueError:
            return {}
        if not isinstance(decoded, dict):
            return {}
        return {str(key): value for key, value in decoded.items()}

    def save_extended_settings(self, values: dict[str, object]) -> None:
        """Persist extended workstation settings as validated JSON in QSettings."""
        self._settings.setValue(
            f"{self.PREF_PREFIX}/extended_json",
            json.dumps(values, sort_keys=True),
        )
        self._settings.sync()


def default_project(preferences: ProjectPreferences | None = None) -> GridMindProjectFile:
    """Return a fresh default IEEE 13 Scenario A project."""
    return GridMindProjectFile(
        project_name="GRIDMIND Project",
        author="GRIDMIND Engineer",
        description=(
            "Native Qt 6 Classic ETAP Light CAD distribution-grid digital twin "
            f"project ({__version__})."
        ),
        feeder_id="ieee13",
        scenario_id="scenario_a",
        playback_speed=1.0,
        current_step=0,
        study_mode="load_flow",
        preferences=preferences if preferences is not None else ProjectPreferences(),
    )
