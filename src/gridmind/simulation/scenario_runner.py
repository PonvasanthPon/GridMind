"""Deterministic scenario runner coupling every Part A component.

One :meth:`ScenarioRunner.run` replays a configured scenario step by step::

    controls -> OpenDSSEngine.solve() -> TransformerThermalBank.step_from_snapshot()
            -> VirtualSensorEmulator.emulate() -> TelemetryPublisher.publish_frame()

Load, solar irradiance and ambient temperature follow seeded, analytically
defined curves (no stochastic sampling), so a replay is bit-for-bit repeatable.
"""

import math
import statistics
import time
from collections.abc import Callable, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, model_validator

from gridmind.schemas import GridMindModel, TelemetryFrame, UtcDatetime
from gridmind.simulation.opendss_engine import (
    OpenDSSEngine,
    PowerFlowSnapshot,
    load_feeder_config,
)
from gridmind.simulation.thermal_model import TransformerThermalBank, load_c5791_config
from gridmind.simulation.virtual_sensors import (
    SensorConfig,
    VirtualSensorEmulator,
    load_sensor_config,
)
from gridmind.telemetry.mqtt_publisher import TelemetryPublisher

DispatchCallback = Callable[[int, PowerFlowSnapshot | None], Mapping[str, float]]


# --------------------------------------------------------------------------- #
# Configuration schema
# --------------------------------------------------------------------------- #
class LoadProfileConfig(GridMindModel):
    """Deterministic diurnal load curve with an optional overload plateau."""

    base_multiplier: float = Field(gt=0.0)
    diurnal_amplitude: float = Field(ge=0.0)
    diurnal_peak_step: int = Field(ge=0)
    peak_multiplier: float | None = None
    peak_start_step: int | None = None
    peak_end_step: int | None = None
    ramp_steps: int = Field(default=4, ge=0)

    @model_validator(mode="after")
    def _check_plateau(self) -> "LoadProfileConfig":
        if self.peak_multiplier is None:
            return self
        if self.peak_start_step is None or self.peak_end_step is None:
            raise ValueError("peak_start_step and peak_end_step are required with peak_multiplier")
        if self.peak_end_step < self.peak_start_step:
            raise ValueError("peak_end_step must be >= peak_start_step")
        return self


class AmbientProfileConfig(GridMindModel):
    """Ambient temperature curve (cosine, bounded between min and max)."""

    min_c: float
    max_c: float
    peak_step: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_band(self) -> "AmbientProfileConfig":
        if self.max_c < self.min_c:
            raise ValueError("max_c must be >= min_c")
        return self


class PvProfileConfig(GridMindModel):
    """Solar irradiance curve: bell between sunrise and sunset, optional plateau."""

    sunrise_step: int = Field(ge=0)
    sunset_step: int = Field(ge=0)
    peak_ratio: float = Field(ge=0.0, le=1.0)
    peak_start_step: int | None = None
    peak_end_step: int | None = None

    @model_validator(mode="after")
    def _check_window(self) -> "PvProfileConfig":
        if self.sunset_step <= self.sunrise_step:
            raise ValueError("sunset_step must be after sunrise_step")
        if (self.peak_start_step is None) != (self.peak_end_step is None):
            raise ValueError("peak_start_step and peak_end_step must be set together")
        start, end = self.peak_start_step, self.peak_end_step
        if start is not None and end is not None:
            inside = self.sunrise_step <= start <= end <= self.sunset_step
            if not inside:
                raise ValueError("PV peak window must lie inside [sunrise_step, sunset_step]")
        return self


class CoolingEventConfig(GridMindModel):
    """Scheduled cooling-efficiency degradation for one transformer."""

    step: int = Field(ge=0)
    transformer_id: str
    cooling_efficiency_factor: float = Field(gt=0.0, le=1.0)


class FaultEventConfig(GridMindModel):
    """Scheduled fault window: injected at ``start_step``, cleared at ``end_step``."""

    start_step: int = Field(ge=0)
    end_step: int = Field(ge=0)
    bus: str
    fault_type: Literal["SLG", "LL", "3PH"]
    r_ohm: float = Field(default=0.01, gt=0.0)

    @model_validator(mode="after")
    def _check_window(self) -> "FaultEventConfig":
        if self.end_step <= self.start_step:
            raise ValueError("end_step must be strictly after start_step")
        return self


class ScenarioConfig(GridMindModel):
    """Top-level scenario definition (see ``configs/scenarios/*.yaml``)."""

    scenario_id: str
    description: str = ""
    feeder_config_path: str
    thermal_config_path: str
    sensor_config_path: str
    num_steps: int = Field(ge=1)
    dt_seconds: float = Field(gt=0.0)
    seed: int = 0
    start_timestamp_utc: UtcDatetime
    load_profile: LoadProfileConfig
    ambient_profile: AmbientProfileConfig
    pv_profile: PvProfileConfig
    bess_initial_soc_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    wind_enabled: bool = False
    wind_bus: str = "67"
    wind_kv: float = Field(default=4.16, gt=0.0)
    wind_rated_kw: float = Field(default=200.0, gt=0.0)
    cooling_events: list[CoolingEventConfig] = Field(default_factory=list)
    fault_events: list[FaultEventConfig] = Field(default_factory=list)
    sensor_overrides: dict[str, str | int | float | bool | dict[str, float]] = Field(
        default_factory=dict
    )


class ScenarioRunResult(GridMindModel):
    """Everything a completed replay produces."""

    scenario_id: str
    feeder_id: str
    frames: list[TelemetryFrame]
    total_steps: int
    total_wall_time_ms: float
    median_step_ms: float
    frames_published: int


def load_scenario_config(config_path: str | Path) -> ScenarioConfig:
    """Load and validate a scenario YAML configuration."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"scenario configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"scenario configuration must be a mapping: {path}")
    return ScenarioConfig.model_validate(raw)


def _plateau(step: int, start: int, end: int, ramp: int) -> float:
    """Raised-cosine plateau: 1.0 inside ``[start, end]`` with cosine ramps."""
    if start <= step <= end:
        return 1.0
    if ramp <= 0:
        return 0.0
    distance = (start - step) if step < start else (step - end)
    if distance >= ramp:
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * distance / ramp))


class ScenarioRunner:
    """Replay a scenario through the full Part A pipeline."""

    def __init__(
        self,
        config: ScenarioConfig,
        *,
        project_root: Path | None = None,
        publisher: TelemetryPublisher | None = None,
        dispatch_callback: DispatchCallback | None = None,
    ) -> None:
        self._config = config
        self._project_root = (project_root or Path(__file__).resolve().parents[3]).resolve()
        self._publisher = publisher
        self._dispatch_callback = dispatch_callback

        feeder_config = load_feeder_config(self._project_root / config.feeder_config_path)
        thermal_config = load_c5791_config(self._project_root / config.thermal_config_path)
        sensor_config = self._load_sensor_config()

        self._feeder_config = feeder_config
        self._engine = OpenDSSEngine(feeder_config, project_root=self._project_root)
        self._engine.load()
        # No base snapshot is taken here: the bank initialises itself at thermal
        # equilibrium on the first step, which keeps frame step indices aligned
        # with scenario steps (frame 0 == scenario step 0).
        self._thermal_bank = TransformerThermalBank(thermal_config, self._engine.transformer_names)
        self._emulator = VirtualSensorEmulator(
            sensor_config, substation_bus=self._engine.source_bus
        )
        self._soc = {bess.name: config.bess_initial_soc_pct for bess in feeder_config.bess_units}
        self._last_snapshot: PowerFlowSnapshot | None = None
        self._wind_enabled = False
        self._wind_name = "gridmind_wind_67"
        self._wind_rated_kw = float(config.wind_rated_kw)
        self._wind_speed_profile: list[float] = []
        self._wind_kw_profile: list[float] = []
        self._last_wind_speed_ms = 0.0
        self._last_wind_kw = 0.0
        self._load_multiplier_scale = 1.0
        self._load_scales: dict[str, float] = {}
        self._pv_scale = 1.0
        self._pv_floor_fraction: float | None = None
        self._wind_scale = 1.0
        if config.wind_enabled:
            self.enable_microgrid_wind(
                bus=config.wind_bus, kv=config.wind_kv, rated_kw=config.wind_rated_kw
            )

    # ------------------------------ construction --------------------------- #
    @classmethod
    def from_yaml(
        cls,
        config_path: str | Path,
        *,
        project_root: Path | None = None,
        publisher: TelemetryPublisher | None = None,
        dispatch_callback: DispatchCallback | None = None,
    ) -> "ScenarioRunner":
        path = Path(config_path).resolve()
        root = project_root if project_root is not None else path.parents[2]
        return cls(
            load_scenario_config(path),
            project_root=root,
            publisher=publisher,
            dispatch_callback=dispatch_callback,
        )

    def _load_sensor_config(self) -> SensorConfig:
        base = load_sensor_config(self._project_root / self._config.sensor_config_path)
        if not self._config.sensor_overrides:
            return base
        merged = base.model_dump()
        merged.update(self._config.sensor_overrides)
        return SensorConfig.model_validate(merged)

    # -------------------------------- properties --------------------------- #
    @property
    def config(self) -> ScenarioConfig:
        return self._config

    @property
    def engine(self) -> OpenDSSEngine:
        return self._engine

    @property
    def thermal_bank(self) -> TransformerThermalBank:
        return self._thermal_bank

    @property
    def emulator(self) -> VirtualSensorEmulator:
        return self._emulator

    @property
    def wind_enabled(self) -> bool:
        return self._wind_enabled

    def set_runtime_disturbance(
        self,
        *,
        load_multiplier_scale: float = 1.0,
        load_scales: Mapping[str, float] | None = None,
        pv_scale: float = 1.0,
        pv_floor_fraction: float | None = None,
        wind_scale: float = 1.0,
    ) -> None:
        """Apply an in-memory disturbance overlay without editing any feeder file."""
        values = {
            "load_multiplier_scale": float(load_multiplier_scale),
            "pv_scale": float(pv_scale),
            "wind_scale": float(wind_scale),
        }
        for name, value in values.items():
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and non-negative: {value}")
        if pv_floor_fraction is not None:
            floor_value = float(pv_floor_fraction)
            if not math.isfinite(floor_value) or not 0.0 <= floor_value <= 1.0:
                raise ValueError(
                    "pv_floor_fraction must lie in [0, 1]: " f"{pv_floor_fraction}"
                )
            self._pv_floor_fraction = floor_value
        else:
            self._pv_floor_fraction = None
        scales: dict[str, float] = {}
        known_loads = {name.lower() for name in self._engine.load_names}
        for raw_name, raw_factor in (load_scales or {}).items():
            factor = float(raw_factor)
            if not math.isfinite(factor) or factor < 0.0:
                raise ValueError(
                    f"load scale for '{raw_name}' must be finite and non-negative: {factor}"
                )
            if raw_name.lower() not in known_loads:
                raise KeyError(f"unknown load '{raw_name}'")
            scales[raw_name.lower()] = factor
        self._load_multiplier_scale = float(load_multiplier_scale)
        self._pv_scale = float(pv_scale)
        self._wind_scale = float(wind_scale)
        self._load_scales = scales

    def clear_runtime_disturbance(self) -> None:
        """Remove every in-memory disturbance overlay (base scenario restored)."""
        self._load_multiplier_scale = 1.0
        self._load_scales = {}
        self._pv_scale = 1.0
        self._pv_floor_fraction = None
        self._wind_scale = 1.0

    def enable_microgrid_wind(
        self,
        *,
        bus: str = "67",
        kv: float = 4.16,
        rated_kw: float = 200.0,
        name: str = "gridmind_wind_67",
    ) -> None:
        """Inject a runtime wind generator into OpenDSS for live microgrid mode."""
        from gridmind.modules.renewable_ems.microgrid_physics import (
            generate_wind_speed_profile,
            wind_turbine_power_kw,
        )

        self._wind_name = name
        self._wind_rated_kw = float(rated_kw)
        self._engine.add_runtime_wind_generator(
            name=name,
            bus=bus,
            phases=(1, 2, 3),
            kv=kv,
            rated_kw=rated_kw,
        )
        seed = self._config.seed if self._config.seed != 0 else 20260401
        speeds = generate_wind_speed_profile(
            self._config.num_steps,
            seed=seed,
            step_minutes=self._config.dt_seconds / 60.0,
            start_hour=float(self._config.start_timestamp_utc.hour),
        )
        self._wind_speed_profile = [float(value) for value in speeds]
        self._wind_kw_profile = [
            wind_turbine_power_kw(speed, rated_kw=rated_kw) for speed in speeds
        ]
        self._wind_enabled = True
        if self._config.num_steps > 0:
            self._engine.set_wind_output(name, 0.0, rated_kw=rated_kw)

    @property
    def last_snapshot(self) -> PowerFlowSnapshot | None:
        """Most recent power-flow snapshot.

        Evaluation harnesses use it as ground truth when scoring downstream
        modules; it never feeds back into the simulation itself.
        """
        return self._last_snapshot

    # -------------------------------- profiles ----------------------------- #
    def _period_steps(self) -> float:
        """Number of steps in one 24-hour cycle."""
        return 86400.0 / self._config.dt_seconds

    def load_multiplier(self, step: int) -> float:
        """Deterministic load multiplier for ``step``."""
        profile = self._config.load_profile
        phase = 2.0 * math.pi * (step - profile.diurnal_peak_step) / self._period_steps()
        shape = 0.5 + 0.5 * math.cos(phase)
        diurnal = profile.base_multiplier + profile.diurnal_amplitude * shape
        if (
            profile.peak_multiplier is None
            or profile.peak_start_step is None
            or profile.peak_end_step is None
        ):
            return diurnal
        level = _plateau(step, profile.peak_start_step, profile.peak_end_step, profile.ramp_steps)
        return diurnal + (profile.peak_multiplier - diurnal) * level

    def ambient_c(self, step: int) -> float:
        """Deterministic ambient temperature for ``step``."""
        profile = self._config.ambient_profile
        phase = 2.0 * math.pi * (step - profile.peak_step) / self._period_steps()
        return profile.min_c + (profile.max_c - profile.min_c) * (0.5 + 0.5 * math.cos(phase))

    def pv_irradiance(self, step: int) -> float:
        """Solar irradiance ratio in ``[0, peak_ratio]`` for ``step``."""
        profile = self._config.pv_profile
        if step < profile.sunrise_step or step > profile.sunset_step:
            return 0.0
        if profile.peak_start_step is None or profile.peak_end_step is None:
            span = profile.sunset_step - profile.sunrise_step
            position = (step - profile.sunrise_step) / span
            return profile.peak_ratio * math.sin(math.pi * position) ** 2
        if profile.peak_start_step <= step <= profile.peak_end_step:
            return profile.peak_ratio
        if step < profile.peak_start_step:
            span = profile.peak_start_step - profile.sunrise_step
            ratio = (step - profile.sunrise_step) / span if span > 0 else 1.0
        else:
            span = profile.sunset_step - profile.peak_end_step
            ratio = (profile.sunset_step - step) / span if span > 0 else 1.0
        return profile.peak_ratio * 0.5 * (1.0 - math.cos(math.pi * ratio))

    # ---------------------------------- run -------------------------------- #
    def _apply_controls(self, step: int) -> tuple[dict[str, float], dict[str, float]]:
        base_multiplier = self.load_multiplier(step) * self._load_multiplier_scale
        self._engine.set_load_multiplier(base_multiplier)
        for load_name, factor in sorted(self._load_scales.items()):
            self._engine.set_load_multiplier(
                base_multiplier * factor, [load_name]
            )

        irradiance = self.pv_irradiance(step)
        if self._pv_floor_fraction is not None:
            irradiance = max(irradiance, self._pv_floor_fraction)
        pv_outputs_kw: dict[str, float] = {}
        for pv in self._feeder_config.pv_units:
            output_kw = min(
                float(pv.rated_kw),
                max(0.0, irradiance * pv.rated_kw * self._pv_scale),
            )
            self._engine.set_pv_output(pv.name, output_kw)
            pv_outputs_kw[pv.name] = output_kw

        if self._wind_enabled:
            if step < len(self._wind_speed_profile):
                self._last_wind_speed_ms = self._wind_speed_profile[step]
                self._last_wind_kw = min(
                    self._wind_rated_kw,
                    self._wind_kw_profile[step] * self._wind_scale,
                )
            else:
                self._last_wind_speed_ms = 0.0
                self._last_wind_kw = 0.0
            self._engine.set_wind_output(
                self._wind_name, self._last_wind_kw, rated_kw=self._wind_rated_kw
            )
        else:
            self._last_wind_speed_ms = 0.0
            self._last_wind_kw = 0.0

        requested: dict[str, float] = {}
        if self._dispatch_callback is not None:
            requested = dict(self._dispatch_callback(step, self._last_snapshot))

        bess_power_kw: dict[str, float] = {}
        step_hours = self._config.dt_seconds / 3600.0
        for bess in self._feeder_config.bess_units:
            power_kw = float(requested.get(bess.name, 0.0))
            self._engine.set_bess_power(bess.name, power_kw)
            bess_power_kw[bess.name] = power_kw
            delta_pct = power_kw * step_hours / bess.energy_kwh * 100.0
            self._soc[bess.name] = min(100.0, max(0.0, self._soc[bess.name] - delta_pct))

        for cooling_event in self._config.cooling_events:
            if cooling_event.step == step:
                self._thermal_bank.set_cooling_efficiency(
                    cooling_event.transformer_id, cooling_event.cooling_efficiency_factor
                )

        # Fault windows are applied end-first so that a window starting on the
        # same step another one ends takes effect immediately.
        for fault_event in self._config.fault_events:
            if fault_event.end_step == step:
                self._engine.clear_fault()
        for fault_event in self._config.fault_events:
            if fault_event.start_step == step:
                self._engine.inject_fault(
                    fault_event.bus, fault_event.fault_type, r_ohm=fault_event.r_ohm
                )

        return pv_outputs_kw, bess_power_kw

    def _run_step(self, step: int) -> TelemetryFrame:
        ambient_c = self.ambient_c(step)
        pv_outputs_kw, bess_power_kw = self._apply_controls(step)

        snapshot = self._engine.solve()
        self._last_snapshot = snapshot
        thermal_states = self._thermal_bank.step_from_snapshot(
            snapshot, ambient_c, self._config.dt_seconds
        )
        timestamp = self._config.start_timestamp_utc + timedelta(
            seconds=step * self._config.dt_seconds
        )

        frame = self._emulator.emulate(
            snapshot=snapshot,
            thermal_states=thermal_states,
            timestamp_utc=timestamp,
            dt_seconds=self._config.dt_seconds,
            ambient_temp_c=ambient_c,
            bess_soc_pct=dict(self._soc),
            bess_power_kw=bess_power_kw,
            pv_outputs_kw=pv_outputs_kw,
            meter_loads_kw=self._engine.get_load_kw_by_name(),
        )
        if self._wind_enabled:
            frame = frame.model_copy(
                update={
                    "wind_speed_ms": float(self._last_wind_speed_ms),
                    "wind_outputs_kw": {self._wind_name: float(self._last_wind_kw)},
                }
            )
        return frame

    def run_single_step(self, step: int) -> TelemetryFrame:
        """Execute one deterministic scenario step (used by the interactive controller)."""
        if step < 0 or step >= self._config.num_steps:
            raise ValueError(
                f"step {step} outside configured scenario range 0..{self._config.num_steps - 1}"
            )
        return self._run_step(step)

    def run(self) -> ScenarioRunResult:
        """Replay every configured step and return the collected frames."""
        started = time.perf_counter()
        frames: list[TelemetryFrame] = []
        step_times_ms: list[float] = []
        frames_published = 0

        for step in range(self._config.num_steps):
            step_started = time.perf_counter()
            frame = self._run_step(step)
            frames.append(frame)
            if self._publisher is not None:
                self._publisher.publish_frame(frame)
                frames_published += 1
            step_times_ms.append((time.perf_counter() - step_started) * 1000.0)

        return ScenarioRunResult(
            scenario_id=self._config.scenario_id,
            feeder_id=self._feeder_config.feeder_id,
            frames=frames,
            total_steps=len(frames),
            total_wall_time_ms=(time.perf_counter() - started) * 1000.0,
            median_step_ms=statistics.median(step_times_ms) if step_times_ms else 0.0,
            frames_published=frames_published,
        )
