"""Physics-informed three-phase distribution WLS state estimator (Module 4).

The estimator reconstructs every ``(bus, phase)`` node voltage - including the
65-70 % of buses that carry no sensor at all - from a sparse, noisy, delayed
:class:`~gridmind.schemas.telemetry.TelemetryFrame`:

1. heterogeneous measurements are fused with explicit per-source weights:
   substation SCADA (0.003 p.u.), transformer monitors (0.005 p.u.),
   smart-meter AMI (0.010 p.u.) and low-weight pseudo measurements at
   unmetered nodes (0.045 p.u.);
2. a linear DistFlow voltage-drop prior is scaled by the observed substation
   loading ratio ``alpha = P_sub / P_sub,base``;
3. sparse WLS normal equations blend the measurements with that prior and a
   three-phase Laplacian smoothness term, keeping the gain matrix strictly
   positive definite even when most buses are blind;
4. an iterative Largest Normalized Residual (LNR) test isolates drifted or
   spoofed sensors and re-solves without them;
5. the sparse LU factorization yields the exact posterior covariance diagonal
   (``G^-1``), the chi-square residual statistic and the full-feeder
   observability / uncertainty map.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import yaml
from pydantic import Field

from gridmind.modules.state_estimation.bad_data import (
    BadDataResult,
    compute_normalized_residuals,
)
from gridmind.modules.state_estimation.metrics import (
    ansi_status,
    chi_square_threshold,
    compute_vuf_and_sequence,
    mean_or_zero,
    phase_letter,
    worst_ansi_status,
)
from gridmind.modules.state_estimation.network_model import ThreePhaseNetworkModel
from gridmind.schemas import (
    BadDataCandidate,
    BusObservabilityEntry,
    FeederObservabilityMap,
    GridMindModel,
    MeasurementSourceCounts,
    SensorQualityFlag,
    StateEstimateResult,
    TelemetryFrame,
)

Array = np.ndarray[Any, Any]

_SOURCE_SUBSTATION = "SUBSTATION_SCADA"
_SOURCE_TRANSFORMER = "TRANSFORMER_MONITOR"
_SOURCE_SMART_METER = "SMART_METER_AMI"
_SOURCE_PSEUDO = "PSEUDO_MEASUREMENT"


class StateEstimationConfig(GridMindModel):
    """Tuning parameters for the WLS estimator and its LNR detector."""

    # Legacy fields retained for backward-compatible YAML configurations.
    scada_sigma_pu: float = Field(default=0.001, gt=0.0)
    ami_sigma_pu: float = Field(default=0.01, gt=0.0)
    # Multi-source measurement weighting defaults (Pillar 4).
    substation_scada_sigma_pu: float = Field(default=0.003, gt=0.0)
    transformer_monitor_sigma_pu: float = Field(default=0.005, gt=0.0)
    pseudo_measurement_sigma_pu: float = Field(default=0.045, gt=0.0)
    delayed_sigma_multiplier: float = Field(default=2.0, ge=1.0)
    laplacian_weight: float = Field(default=1.0, ge=0.0)
    prior_weight: float = Field(default=1.0, ge=0.0)
    bad_data_threshold: float = Field(default=3.5, gt=0.0)
    max_bad_data_iters: int = Field(default=5, ge=0)
    alpha_min: float = Field(default=0.0, ge=0.0)
    alpha_max: float = Field(default=3.0, gt=0.0)
    voltage_clip_max_pu: float = Field(default=1.5, gt=0.0)
    # Monitoring / constraint thresholds.
    ansi_range_a_min_pu: float = Field(default=0.95, gt=0.0)
    ansi_range_a_max_pu: float = Field(default=1.05, gt=0.0)
    ansi_range_b_min_pu: float = Field(default=0.917, gt=0.0)
    ansi_range_b_max_pu: float = Field(default=1.058, gt=0.0)
    vuf_warning_pct: float = Field(default=2.0, ge=0.0)
    vuf_critical_pct: float = Field(default=3.0, ge=0.0)
    loading_emerging_pct: float = Field(default=85.0, ge=0.0)
    loading_overload_pct: float = Field(default=100.0, gt=0.0)
    reverse_flow_threshold_kw: float = Field(default=5.0, ge=0.0)
    topology_delta_v_threshold_pu: float = Field(default=0.03, ge=0.0)
    zone_residual_threshold_pu: float = Field(default=0.015, ge=0.0)
    topology_confidence_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    chi_square_confidence: float = Field(default=0.99, gt=0.0, lt=1.0)
    lnr_exceed_threshold: float = Field(default=3.0, gt=0.0)


def load_state_estimation_config(config_path: str | Path) -> StateEstimationConfig:
    """Load and validate ``configs/state_estimation.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"state estimation configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"state estimation configuration must be a mapping: {path}")
    return StateEstimationConfig.model_validate(raw)


@dataclass(frozen=True)
class _MeasurementBatch:
    node_indices: Array
    values: Array
    sigmas: Array
    bus_ids: tuple[str, ...]
    phases: tuple[int, ...]
    sources: tuple[str, ...]


@dataclass(frozen=True)
class _WlsSolution:
    delta: Array
    bad_data: BadDataResult
    posterior_var: Array


class ThreePhaseWLSEstimator:
    """Weighted least squares estimator over the three-phase node space."""

    def __init__(
        self,
        network: ThreePhaseNetworkModel,
        config: StateEstimationConfig | None = None,
    ) -> None:
        self._network = network
        self._config = config if config is not None else StateEstimationConfig()
        self._set_regularizer(network.laplacian())
        self._last_observability_map: FeederObservabilityMap | None = None

    # ------------------------------ properties ----------------------------- #
    @property
    def network(self) -> ThreePhaseNetworkModel:
        return self._network

    @property
    def config(self) -> StateEstimationConfig:
        return self._config

    @property
    def last_observability_map(self) -> FeederObservabilityMap | None:
        return self._last_observability_map

    # ------------------------------- topology ------------------------------ #
    def _set_regularizer(self, laplacian: sp.csr_matrix) -> None:
        node_count = self._network.node_count
        self._regularizer: sp.csc_matrix = (
            self._config.laplacian_weight * (laplacian.T @ laplacian)
            + self._config.prior_weight * sp.eye(node_count, format="csr")
        ).tocsc()

    def update_topology(self, switch_states: Mapping[str, bool]) -> None:
        """Rebuild the electrical prior after a switching operation (FLISR)."""
        self._set_regularizer(self._network.laplacian(dict(switch_states)))

    # ------------------------------ measurements --------------------------- #
    def _source_for_bus(self, bus_id: str) -> tuple[str, float]:
        config = self._config
        if bus_id == self._network.source_bus:
            return _SOURCE_SUBSTATION, config.substation_scada_sigma_pu
        if bus_id in self._network.transformer_buses:
            return _SOURCE_TRANSFORMER, config.transformer_monitor_sigma_pu
        return _SOURCE_SMART_METER, config.ami_sigma_pu

    def _collect_measurements(self, frame: TelemetryFrame) -> _MeasurementBatch:
        node_indices: list[int] = []
        values: list[float] = []
        sigmas: list[float] = []
        bus_ids: list[str] = []
        phases: list[int] = []
        sources: list[str] = []

        node_index = self._network.node_index
        for raw_bus_id, measurement in frame.bus_measurements.items():
            if not measurement.observed or measurement.quality is SensorQualityFlag.MISSING:
                continue
            bus_id = raw_bus_id.lower()
            source, sigma = self._source_for_bus(bus_id)
            if measurement.quality is SensorQualityFlag.DELAYED:
                sigma *= self._config.delayed_sigma_multiplier
            for phase, magnitude in sorted(measurement.phase_voltages_pu.items()):
                index = node_index.get((bus_id, int(phase)))
                if index is None:
                    continue
                node_indices.append(index)
                values.append(float(magnitude))
                sigmas.append(float(sigma))
                bus_ids.append(bus_id)
                phases.append(int(phase))
                sources.append(source)

        return _MeasurementBatch(
            node_indices=np.asarray(node_indices, dtype=np.int64),
            values=np.asarray(values, dtype=np.float64),
            sigmas=np.asarray(sigmas, dtype=np.float64),
            bus_ids=tuple(bus_ids),
            phases=tuple(phases),
            sources=tuple(sources),
        )

    def _pseudo_nodes(self, batch: _MeasurementBatch) -> Array:
        direct_nodes = set(int(index) for index in batch.node_indices.tolist())
        return np.asarray(
            [
                index
                for index in range(self._network.node_count)
                if index not in direct_nodes
            ],
            dtype=np.int64,
        )

    # -------------------------------- solving ------------------------------ #
    def _solve_wls(
        self,
        batch: _MeasurementBatch,
        active: Array,
        pseudo_indices: Array,
        delta_prior: Array,
    ) -> _WlsSolution:
        network = self._network
        node_count = network.node_count
        selected = batch.node_indices[active]
        observations = batch.values[active]
        sigma = batch.sigmas[active]
        capacity = max(1, int(selected.size) + int(pseudo_indices.size))

        rows: list[Array] = []
        columns: list[Array] = []
        data: list[Array] = []
        rhs = self._regularizer @ delta_prior

        if selected.size > 0:
            count = int(selected.size)
            selector = sp.csr_matrix(
                (np.ones(count), (np.arange(count), selected)),
                shape=(count, node_count),
            )
            weights = 1.0 / np.square(sigma)
            weighted_selector = sp.diags(weights) @ selector
            measurement_rhs = selector.T @ (
                weights * (observations - network.v_ref[selected])
            )
            gain_direct = (selector.T @ weighted_selector).tocsc()
            rhs = rhs + np.asarray(measurement_rhs).ravel()
        else:
            gain_direct = sp.csc_matrix((node_count, node_count), dtype=np.float64)

        if pseudo_indices.size > 0:
            pseudo_count = int(pseudo_indices.size)
            pseudo_selector = sp.csr_matrix(
                (np.ones(pseudo_count), (np.arange(pseudo_count), pseudo_indices)),
                shape=(pseudo_count, node_count),
            )
            pseudo_sigma = self._config.pseudo_measurement_sigma_pu
            pseudo_weights = np.full(
                pseudo_count, 1.0 / (pseudo_sigma * pseudo_sigma), dtype=np.float64
            )
            weighted_pseudo = sp.diags(pseudo_weights) @ pseudo_selector
            pseudo_rhs = pseudo_selector.T @ (
                pseudo_weights * delta_prior[pseudo_indices]
            )
            gain_pseudo = (pseudo_selector.T @ weighted_pseudo).tocsc()
            rhs = rhs + np.asarray(pseudo_rhs).ravel()
        else:
            gain_pseudo = sp.csc_matrix((node_count, node_count), dtype=np.float64)

        gain = (gain_direct + gain_pseudo + self._regularizer).tocsc()
        factorisation = spla.splu(gain)
        delta = np.asarray(factorisation.solve(np.asarray(rhs).ravel())).ravel()

        identity = np.eye(node_count, dtype=np.float64)
        inverse_dense = np.asarray(factorisation.solve(identity))
        posterior_var = np.maximum(0.0, np.diag(inverse_dense)).astype(np.float64)

        if selected.size > 0:
            residuals = (observations - network.v_ref[selected]) - delta[selected]
            gain_inverse_diag = posterior_var[selected]
            bad_data = compute_normalized_residuals(
                residuals, np.square(sigma), gain_inverse_diag
            )
        else:
            bad_data = compute_normalized_residuals(
                np.zeros(0, dtype=np.float64),
                np.zeros(0, dtype=np.float64),
                np.zeros(0, dtype=np.float64),
            )
        del rows, columns, data, capacity
        return _WlsSolution(
            delta=delta,
            bad_data=bad_data,
            posterior_var=posterior_var,
        )

    def _build_observability_map(
        self,
        *,
        frame: TelemetryFrame,
        batch: _MeasurementBatch,
        voltages: Array,
        angles: Array,
        posterior_sigma: Array,
        chi_square_j: float,
        chi_square_df: int,
        chi_square_threshold_value: float,
        chi_square_passed: bool,
        bad_candidates: tuple[BadDataCandidate, ...],
    ) -> FeederObservabilityMap:
        network = self._network
        config = self._config
        node_index_map = network.node_index
        bus_phases_map = network.bus_phases
        direct_nodes: set[tuple[str, int]] = set()
        source_by_node: dict[tuple[str, int], str] = {}
        for index, bus_id, phase, source in zip(
            batch.node_indices.tolist(),
            batch.bus_ids,
            batch.phases,
            batch.sources,
            strict=True,
        ):
            del index
            direct_nodes.add((bus_id, phase))
            source_by_node[(bus_id, phase)] = source

        substation_count = 0
        transformer_count = 0
        smart_meter_count = 0
        for item in batch.sources:
            if item == _SOURCE_SUBSTATION:
                substation_count += 1
            elif item == _SOURCE_TRANSFORMER:
                transformer_count += 1
            else:
                smart_meter_count += 1
        pseudo_count = 0
        for bus_id, phases in bus_phases_map.items():
            for phase in phases:
                if (bus_id, phase) not in direct_nodes:
                    pseudo_count += 1
        source_counts = MeasurementSourceCounts(
            substation_count=substation_count,
            transformer_count=transformer_count,
            smart_meter_count=smart_meter_count,
            pseudo_count=pseudo_count,
        )

        entries: list[BusObservabilityEntry] = []
        for bus_id in network.buses:
            phases = bus_phases_map[bus_id]
            direct_phases = [
                phase for phase in phases if (bus_id, phase) in direct_nodes
            ]
            tier = "DIRECT_SENSOR" if direct_phases else "PSEUDO_ESTIMATED"
            if tier == "DIRECT_SENSOR":
                direct_sources = [
                    source_by_node[(bus_id, phase)] for phase in direct_phases
                ]
                if _SOURCE_SUBSTATION in direct_sources:
                    sensor_source = _SOURCE_SUBSTATION
                elif _SOURCE_TRANSFORMER in direct_sources:
                    sensor_source = _SOURCE_TRANSFORMER
                else:
                    sensor_source = _SOURCE_SMART_METER
            else:
                sensor_source = _SOURCE_PSEUDO

            phase_voltages: dict[int, float] = {}
            phase_angles: dict[int, float] = {}
            estimated_v: dict[str, float] = {}
            statuses: list[str] = []
            sigma_values: list[float] = []
            for phase in phases:
                index = node_index_map[(bus_id, phase)]
                magnitude = float(voltages[index])
                angle = float(angles[index])
                phase_voltages[phase] = magnitude
                phase_angles[phase] = angle
                letter = phase_letter(phase)
                estimated_v[letter] = magnitude
                statuses.append(
                    ansi_status(
                        magnitude,
                        range_a_min_pu=config.ansi_range_a_min_pu,
                        range_a_max_pu=config.ansi_range_a_max_pu,
                        range_b_min_pu=config.ansi_range_b_min_pu,
                        range_b_max_pu=config.ansi_range_b_max_pu,
                    )
                )
                sigma_values.append(float(posterior_sigma[index]))
            if len(phases) == 3:
                vuf_pct, seq_ratio = compute_vuf_and_sequence(
                    phase_voltages, phase_angles
                )
            else:
                vuf_pct, seq_ratio = 0.0, 0.0
            status_value = worst_ansi_status(statuses)
            ansi_literal: Any = status_value
            tier_literal: Any = tier
            source_literal: Any = sensor_source
            entries.append(
                BusObservabilityEntry(
                    bus_id=bus_id,
                    phases_present=[phase_letter(phase) for phase in phases],
                    observability_tier=tier_literal,
                    sensor_source=source_literal,
                    estimated_v_pu=estimated_v,
                    posterior_sigma_pu=mean_or_zero(sigma_values),
                    ansi_status=ansi_literal,
                    vuf_pct=float(vuf_pct),
                    v2_v1_ratio=float(seq_ratio),
                )
            )

        direct_entries = [
            entry for entry in entries if entry.observability_tier == "DIRECT_SENSOR"
        ]
        pseudo_entries = [
            entry for entry in entries if entry.observability_tier == "PSEUDO_ESTIMATED"
        ]
        total_buses = len(entries)
        direct_pct = (
            100.0 * len(direct_entries) / total_buses if total_buses > 0 else 0.0
        )
        observability_map = FeederObservabilityMap(
            feeder_id=frame.feeder_id,
            sim_step=frame.sim_step,
            timestamp_utc=frame.timestamp_utc,
            total_buses=total_buses,
            direct_sensor_buses=len(direct_entries),
            pseudo_estimated_buses=len(pseudo_entries),
            direct_observability_pct=direct_pct,
            mean_posterior_sigma_direct_pu=mean_or_zero(
                [entry.posterior_sigma_pu for entry in direct_entries]
            ),
            mean_posterior_sigma_pseudo_pu=mean_or_zero(
                [entry.posterior_sigma_pu for entry in pseudo_entries]
            ),
            source_counts=source_counts,
            chi_square_j=chi_square_j,
            degrees_of_freedom=max(1, chi_square_df),
            chi_square_threshold=chi_square_threshold_value,
            chi_square_passed=chi_square_passed,
            buses=tuple(entries),
        )
        del bad_candidates
        return observability_map

    def _build_bad_data_candidates(
        self,
        *,
        batch: _MeasurementBatch,
        values_estimated: Array,
        posterior_sigma: Array,
        final_delta: Array,
        flags: list[str],
    ) -> tuple[tuple[BadDataCandidate, ...], int]:
        config = self._config
        network = self._network
        flagged = set(flags)
        candidates: list[BadDataCandidate] = []
        exceed_count = 0
        for row_index in range(int(batch.node_indices.size)):
            node_index = int(batch.node_indices[row_index])
            bus_id = batch.bus_ids[row_index]
            phase = batch.phases[row_index]
            sigma = float(batch.sigmas[row_index])
            measured = float(batch.values[row_index])
            estimated = float(network.v_ref[node_index] + final_delta[node_index])
            residual = measured - estimated
            leverage = float(posterior_sigma[node_index]) ** 2
            is_bad = bus_id in flagged
            omega = (
                sigma * sigma + leverage
                if is_bad
                else max(sigma * sigma - leverage, 1e-10)
            )
            normalized = abs(residual) / float(np.sqrt(omega))
            if normalized > config.lnr_exceed_threshold:
                exceed_count += 1
            source_literal: Any = batch.sources[row_index]
            candidates.append(
                BadDataCandidate(
                    bus_id=bus_id,
                    phase=phase,
                    sensor_source=source_literal,
                    measured_pu=measured,
                    estimated_pu=estimated,
                    normalized_residual=float(normalized),
                    is_bad_data=is_bad,
                )
            )
        del values_estimated
        candidates.sort(
            key=lambda item: (-item.normalized_residual, item.bus_id, item.phase)
        )
        return tuple(candidates), exceed_count

    # -------------------------------- public ------------------------------- #
    def estimate(
        self,
        frame: TelemetryFrame,
        ground_truth_voltages: dict[str, dict[int, float]] | None = None,
    ) -> StateEstimateResult:
        """Estimate the full three-phase voltage state for one telemetry frame.

        ``ground_truth_voltages`` is used only to report ``voltage_rmse_pu`` for
        benchmark/evaluation harnesses; it never influences the estimate.
        """
        started = time.perf_counter()
        network = self._network
        config = self._config

        alpha = float(
            np.clip(
                frame.substation_p_kw / network.p_sub_base_kw,
                config.alpha_min,
                config.alpha_max,
            )
        )
        delta_prior = (alpha - 1.0) * (network.v_ref - network.source_voltage_ref)

        batch = self._collect_measurements(frame)
        pseudo_indices = self._pseudo_nodes(batch)
        active = np.ones(batch.node_indices.size, dtype=bool)
        flags: list[str] = []
        initial_max_residual = 0.0
        solution = self._solve_wls(batch, active, pseudo_indices, delta_prior)

        for iteration in range(config.max_bad_data_iters + 1):
            if iteration > 0:
                solution = self._solve_wls(
                    batch, active, pseudo_indices, delta_prior
                )
            result = solution.bad_data
            if iteration == 0:
                initial_max_residual = result.max_normalized_residual
            if not active.any() or result.max_normalized_residual <= config.bad_data_threshold:
                break
            if iteration == config.max_bad_data_iters or result.worst_index < 0:
                break

            worst = int(np.flatnonzero(active)[result.worst_index])
            flagged_bus = batch.bus_ids[worst]
            if flagged_bus not in flags:
                flags.append(flagged_bus)

            # Never drop the sole substation slack reference: without a
            # redundant measurement the estimator loses its SCADA anchor.
            source_active = int(
                np.count_nonzero(
                    active
                    & np.asarray(
                        [bus == network.source_bus for bus in batch.bus_ids],
                        dtype=bool,
                    )
                )
            )
            if flagged_bus == network.source_bus and source_active <= 1:
                break
            active &= np.asarray(
                [bus != flagged_bus for bus in batch.bus_ids], dtype=bool
            )

        delta = solution.delta
        voltages = np.clip(network.v_ref + delta, 0.0, config.voltage_clip_max_pu)
        angles = network.theta_ref + (alpha - 1.0) * (
            network.theta_ref - network.source_angle_ref
        )
        angles = ((angles + 180.0) % 360.0) - 180.0

        estimated_voltages: dict[str, dict[int, float]] = {}
        estimated_angles: dict[str, dict[int, float]] = {}
        for (bus_id, phase), index in network.node_index.items():
            estimated_voltages.setdefault(bus_id, {})[phase] = float(voltages[index])
            estimated_angles.setdefault(bus_id, {})[phase] = float(angles[index])
        # Report the WLS solve + exact covariance time; observability/audit
        # record assembly happens afterwards and must not inflate solve latency.
        solve_time_ms = (time.perf_counter() - started) * 1000.0

        posterior_sigma = np.sqrt(np.maximum(solution.posterior_var, 0.0))

        # Chi-square / residual statistics over every observed direct channel.
        if batch.node_indices.size > 0:
            predicted = (
                network.v_ref[batch.node_indices] + delta[batch.node_indices]
            )
            raw_residual = batch.values - predicted
            chi_square_j = float(
                np.sum(np.square(raw_residual / batch.sigmas))
            )
            degrees_of_freedom = max(1, int(batch.node_indices.size))
        else:
            chi_square_j = 0.0
            degrees_of_freedom = 1
        threshold_value = chi_square_threshold(
            degrees_of_freedom, config.chi_square_confidence
        )
        chi_square_passed = bool(chi_square_j <= threshold_value)

        bad_candidates, _lnr_exceed_count = self._build_bad_data_candidates(
            batch=batch,
            values_estimated=voltages,
            posterior_sigma=posterior_sigma,
            final_delta=delta,
            flags=flags,
        )
        observability_map = self._build_observability_map(
            frame=frame,
            batch=batch,
            voltages=voltages,
            angles=angles,
            posterior_sigma=posterior_sigma,
            chi_square_j=chi_square_j,
            chi_square_df=degrees_of_freedom,
            chi_square_threshold_value=threshold_value,
            chi_square_passed=chi_square_passed,
            bad_candidates=bad_candidates,
        )
        self._last_observability_map = observability_map

        rmse: float | None = None
        if ground_truth_voltages is not None:
            errors = [
                float(voltages[index]) - float(ground_truth_voltages[bus_id][phase])
                for (bus_id, phase), index in network.node_index.items()
                if phase in ground_truth_voltages.get(bus_id, {})
            ]
            if errors:
                rmse = float(np.sqrt(np.mean(np.square(np.asarray(errors)))))

        observed_direct_nodes = int(
            np.unique(batch.node_indices).size if batch.node_indices.size else 0
        )
        observability_pct = (
            100.0 * observed_direct_nodes / network.node_count
            if network.node_count > 0
            else 0.0
        )
        return StateEstimateResult(
            timestamp_utc=frame.timestamp_utc,
            sim_step=frame.sim_step,
            feeder_id=frame.feeder_id,
            converged=True,
            estimated_voltages_pu=estimated_voltages,
            estimated_angles_deg=estimated_angles,
            voltage_rmse_pu=rmse,
            max_normalized_residual=initial_max_residual,
            bad_data_flags=flags,
            observability_pct=observability_pct,
            solve_time_ms=solve_time_ms,
            source_counts=observability_map.source_counts,
            observability_map=observability_map,
            bad_data_candidates=bad_candidates,
        )
