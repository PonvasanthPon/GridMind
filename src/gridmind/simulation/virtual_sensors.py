"""Deterministic virtual sensor emulator (Part A, Stage 3, Phase 2A).

The emulator turns a clean :class:`~gridmind.simulation.opendss_engine.PowerFlowSnapshot`
plus the coupled thermal states into a realistic, *sparse* and *noisy*
:class:`~gridmind.schemas.telemetry.TelemetryFrame`:

* a fixed, seeded subset of buses carries live voltage sensors (the substation
  bus is always observed) - unobserved buses are reported as ``MISSING`` with an
  empty phase map so downstream state estimation genuinely has to reconstruct
  blind spots;
* Gaussian voltage, current, temperature and meter noise plus optional drift and
  non-technical-loss injection are applied;
* clipped-normal measurement latency and optional packet dropout are modelled.

Determinism: a private ``numpy.random.Generator(PCG64(seed))`` drives every draw.
Neither the global ``numpy.random`` state nor Python's ``random`` module is ever
touched, so two emulators built from the same :class:`SensorConfig` and fed the
same input sequence emit bit-identical frames.
"""

import math
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from gridmind.schemas import (
    BusVoltageMeasurement,
    SensorQualityFlag,
    SmartMeterReading,
    TelemetryFrame,
    TransformerSensorReading,
)
from gridmind.simulation.opendss_engine import PowerFlowSnapshot
from gridmind.simulation.thermal_model import TransformerThermalState

DELAYED_THRESHOLD_MS = 150.0


class SensorConfig(BaseModel):
    """Virtual sensor realism parameters (see ``configs/sensors.yaml``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seed: int = 42
    voltage_noise_std_pu: float = Field(default=0.004, ge=0.0)
    current_noise_std_pct: float = Field(default=1.0, ge=0.0)
    temp_noise_std_c: float = Field(default=0.35, ge=0.0)
    meter_noise_std_pct: float = Field(default=0.5, ge=0.0)
    ami_observability_ratio: float = Field(default=0.35, ge=0.0, le=1.0)
    delay_ms_mean: float = Field(default=45.0, ge=0.0)
    delay_ms_std: float = Field(default=15.0, ge=0.0)
    delay_ms_max: float = Field(default=250.0, gt=0.0)
    packet_dropout_prob: float = Field(default=0.0, ge=0.0, lt=1.0)
    drift_sensors: dict[str, float] = Field(default_factory=dict)
    ntl_bypass_meters: dict[str, float] = Field(default_factory=dict)
    mqtt_topic_prefix: str = "gridmind"

    @field_validator("ntl_bypass_meters")
    @classmethod
    def _check_bypass(cls, value: dict[str, float]) -> dict[str, float]:
        invalid = {
            meter: fraction for meter, fraction in value.items() if not 0.0 < fraction <= 0.9
        }
        if invalid:
            raise ValueError(f"ntl_bypass_meters fractions must lie in (0.0, 0.9]; got {invalid}")
        return value

    @field_validator("mqtt_topic_prefix")
    @classmethod
    def _check_prefix(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or any(character in cleaned for character in ("/", "+", "#")):
            raise ValueError("mqtt_topic_prefix must be a single non-empty MQTT topic level")
        return cleaned

    def model_post_init(self, __context: object) -> None:
        if self.delay_ms_max < self.delay_ms_mean:
            raise ValueError("delay_ms_max must be greater than or equal to delay_ms_mean")


def load_sensor_config(config_path: str | Path) -> SensorConfig:
    """Load and validate a virtual sensor YAML configuration."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"sensor configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"sensor configuration must be a mapping: {path}")
    return SensorConfig.model_validate(raw)


class VirtualSensorEmulator:
    """Turn physics state into a sparse, noisy, deterministic telemetry frame."""

    def __init__(self, config: SensorConfig, *, substation_bus: str) -> None:
        self._config = config
        self._rng = np.random.Generator(np.random.PCG64(config.seed))
        self._substation_bus = substation_bus.lower()
        self._observed_buses: frozenset[str] | None = None
        self._drift = {bus.lower(): bias for bus, bias in config.drift_sensors.items()}
        self._bypass = {
            meter.lower(): fraction for meter, fraction in config.ntl_bypass_meters.items()
        }

    @property
    def config(self) -> SensorConfig:
        return self._config

    @property
    def substation_bus(self) -> str:
        return self._substation_bus

    @property
    def observed_buses(self) -> frozenset[str]:
        """Buses carrying a live voltage sensor (fixed after the first frame)."""
        if self._observed_buses is None:
            raise RuntimeError("observed buses are fixed on the first emulate() call")
        return self._observed_buses

    # ------------------------------- internals ----------------------------- #
    def _fix_observed_buses(self, bus_names: list[str]) -> frozenset[str]:
        """Select the observed bus subset once, deterministically, from the seed."""
        if self._observed_buses is None:
            ordered = sorted(name.lower() for name in bus_names)
            candidates = [bus for bus in ordered if bus != self._substation_bus]
            count = round(self._config.ami_observability_ratio * len(candidates))
            chosen: set[str] = set()
            if count > 0:
                picked = self._rng.choice(candidates, size=count, replace=False)
                chosen = {str(bus) for bus in picked.tolist()}
            if self._substation_bus in ordered:
                chosen.add(self._substation_bus)
            self._observed_buses = frozenset(chosen)
        return self._observed_buses

    def _voltage_quality(self, bias: float) -> SensorQualityFlag:
        if abs(bias) > 0.0:
            return SensorQualityFlag.DRIFTED
        if self._config.voltage_noise_std_pu > 0.0:
            return SensorQualityFlag.NOISY
        return SensorQualityFlag.OK

    def _emulate_buses(
        self, snapshot: PowerFlowSnapshot, observed_buses: frozenset[str]
    ) -> dict[str, BusVoltageMeasurement]:
        measurements: dict[str, BusVoltageMeasurement] = {}
        for bus_id, phases in snapshot.bus_voltages_pu.items():
            key = bus_id.lower()
            observed = key in observed_buses
            dropped = False
            if observed and self._config.packet_dropout_prob > 0.0:
                dropped = float(self._rng.random()) < self._config.packet_dropout_prob

            if not observed or dropped:
                measurements[bus_id] = BusVoltageMeasurement(
                    bus_id=bus_id,
                    phase_voltages_pu={},
                    phase_angles_deg=None,
                    observed=False,
                    quality=SensorQualityFlag.MISSING,
                    measurement_delay_ms=0.0,
                )
                continue

            bias = self._drift.get(key, 0.0)
            measured = {
                phase: max(
                    0.0,
                    magnitude
                    + float(self._rng.normal(0.0, self._config.voltage_noise_std_pu))
                    + bias,
                )
                for phase, magnitude in phases.items()
            }
            # Phase angles pass through un-corrupted: the emulator models magnitude
            # noise only, which is documented rather than silently implied.
            angles = snapshot.bus_voltage_angles_deg.get(bus_id)

            delay = float(
                np.clip(
                    self._rng.normal(self._config.delay_ms_mean, self._config.delay_ms_std),
                    0.0,
                    self._config.delay_ms_max,
                )
            )
            quality = self._voltage_quality(bias)
            if delay > DELAYED_THRESHOLD_MS and quality in (
                SensorQualityFlag.OK,
                SensorQualityFlag.NOISY,
            ):
                quality = SensorQualityFlag.DELAYED

            measurements[bus_id] = BusVoltageMeasurement(
                bus_id=bus_id,
                phase_voltages_pu=measured,
                phase_angles_deg=dict(angles) if angles is not None else None,
                observed=True,
                quality=quality,
                measurement_delay_ms=delay,
            )
        return measurements

    def _emulate_branch_currents(self, snapshot: PowerFlowSnapshot) -> dict[str, list[float]]:
        relative_sigma = self._config.current_noise_std_pct / 100.0
        return {
            name: [
                max(0.0, current * (1.0 + float(self._rng.normal(0.0, relative_sigma))))
                for current in currents
            ]
            for name, currents in snapshot.branch_currents_a.items()
        }

    def _emulate_transformers(
        self,
        snapshot: PowerFlowSnapshot,
        thermal_states: Mapping[str, TransformerThermalState],
        ambient_temp_c: float,
    ) -> dict[str, TransformerSensorReading]:
        relative_sigma = self._config.current_noise_std_pct / 100.0
        temp_sigma = self._config.temp_noise_std_c
        readings: dict[str, TransformerSensorReading] = {}
        for asset_id, metrics in snapshot.transformer_metrics.items():
            thermal = thermal_states.get(asset_id)
            if thermal is None:
                raise KeyError(f"no thermal state supplied for transformer '{asset_id}'")
            readings[asset_id] = TransformerSensorReading(
                asset_id=asset_id,
                load_kva=metrics.kva_total,
                rated_kva=metrics.rated_kva,
                load_factor_k=metrics.load_factor_k,
                phase_currents_a=[
                    max(0.0, current * (1.0 + float(self._rng.normal(0.0, relative_sigma))))
                    for current in metrics.phase_currents_a
                ],
                phase_unbalance_pct=metrics.phase_unbalance_pct,
                neg_seq_ratio=metrics.neg_seq_ratio,
                neutral_current_a=metrics.neutral_current_a,
                ambient_temp_c=ambient_temp_c,
                top_oil_temp_c=thermal.top_oil_c + float(self._rng.normal(0.0, temp_sigma)),
                hot_spot_temp_c=thermal.hot_spot_c + float(self._rng.normal(0.0, temp_sigma)),
                aging_factor_faa=thermal.aging_acceleration_factor,
                quality=(
                    SensorQualityFlag.NOISY if temp_sigma > 0.0 else SensorQualityFlag.OK
                ),
            )
        return readings

    def _emulate_smart_meters(
        self, meter_loads_kw: Mapping[str, tuple[str, float]], dt_seconds: float
    ) -> dict[str, SmartMeterReading]:
        relative_sigma = self._config.meter_noise_std_pct / 100.0
        meters: dict[str, SmartMeterReading] = {}
        for meter_id, (bus_id, load_kw) in meter_loads_kw.items():
            true_kwh = load_kw * dt_seconds / 3600.0
            noise = true_kwh * float(self._rng.normal(0.0, relative_sigma))
            bypass = self._bypass.get(meter_id.lower(), 0.0)
            meters[meter_id] = SmartMeterReading(
                meter_id=meter_id,
                bus_id=bus_id,
                interval_kwh=max(0.0, true_kwh * (1.0 - bypass) + noise),
                true_interval_kwh=true_kwh,
                observed=True,
                quality=(
                    SensorQualityFlag.NOISY if relative_sigma > 0.0 else SensorQualityFlag.OK
                ),
            )
        return meters

    # -------------------------------- public ------------------------------- #
    def emulate(
        self,
        snapshot: PowerFlowSnapshot,
        thermal_states: Mapping[str, TransformerThermalState],
        timestamp_utc: datetime,
        dt_seconds: float,
        ambient_temp_c: float,
        bess_soc_pct: Mapping[str, float],
        bess_power_kw: Mapping[str, float],
        pv_outputs_kw: Mapping[str, float],
        meter_loads_kw: Mapping[str, tuple[str, float]],
    ) -> TelemetryFrame:
        """Emit one sensor-corrupted :class:`TelemetryFrame` for a simulation step."""
        if dt_seconds <= 0.0 or not math.isfinite(dt_seconds):
            raise ValueError(f"dt_seconds must be finite and positive: {dt_seconds}")

        observed_buses = self._fix_observed_buses(list(snapshot.bus_voltages_pu))
        bus_measurements = self._emulate_buses(snapshot, observed_buses)
        observed_count = sum(1 for item in bus_measurements.values() if item.observed)
        total_buses = len(bus_measurements)
        observability_pct = 100.0 * observed_count / total_buses if total_buses else 0.0

        return TelemetryFrame(
            frame_id=f"{snapshot.feeder_id}-step-{snapshot.step_index:05d}",
            timestamp_utc=timestamp_utc,
            sim_step=snapshot.step_index,
            dt_seconds=dt_seconds,
            feeder_id=snapshot.feeder_id,
            substation_p_kw=snapshot.substation_p_kw,
            substation_q_kvar=snapshot.substation_q_kvar,
            technical_losses_kw=snapshot.total_losses_kw,
            bus_measurements=bus_measurements,
            branch_currents_a=self._emulate_branch_currents(snapshot),
            transformers=self._emulate_transformers(snapshot, thermal_states, ambient_temp_c),
            smart_meters=self._emulate_smart_meters(meter_loads_kw, dt_seconds),
            pv_outputs_kw=dict(pv_outputs_kw),
            bess_soc_pct=dict(bess_soc_pct),
            bess_power_kw=dict(bess_power_kw),
            switch_states=dict(snapshot.switch_states),
            ambient_temp_c=ambient_temp_c,
            sensor_observability_pct=observability_pct,
            metadata={
                "substation_bus": self._substation_bus,
                "observed_buses": observed_count,
                "total_buses": total_buses,
            },
        )
