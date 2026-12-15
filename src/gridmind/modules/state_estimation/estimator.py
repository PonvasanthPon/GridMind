"""Physics-informed three-phase distribution WLS state estimator (Module 4).

The estimator reconstructs every ``(bus, phase)`` node voltage - including the
65-70 % of buses that carry no sensor at all - from a sparse, noisy, delayed
:class:`~gridmind.schemas.telemetry.TelemetryFrame`:

1. a linear DistFlow voltage-drop prior is scaled by the observed substation
   loading ratio ``alpha = P_sub / P_sub,base``;
2. sparse WLS normal equations blend the available measurements with that prior
   and a three-phase Laplacian smoothness term, which keeps the gain matrix
   strictly positive definite even when most buses are blind;
3. an iterative Largest Normalized Residual (LNR) test isolates drifted or
   spoofed sensors and re-solves without them.

The linear system is solved with a sparse LU factorisation, which also yields
the exact residual covariance diagonal needed by the LNR test.
"""

import time
from collections.abc import Mapping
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
from gridmind.modules.state_estimation.network_model import ThreePhaseNetworkModel
from gridmind.schemas import (
    GridMindModel,
    SensorQualityFlag,
    StateEstimateResult,
    TelemetryFrame,
)

Array = np.ndarray[Any, Any]


class StateEstimationConfig(GridMindModel):
    """Tuning parameters for the WLS estimator and its LNR detector."""

    scada_sigma_pu: float = Field(default=0.001, gt=0.0)
    ami_sigma_pu: float = Field(default=0.01, gt=0.0)
    delayed_sigma_multiplier: float = Field(default=2.0, ge=1.0)
    laplacian_weight: float = Field(default=1.0, ge=0.0)
    prior_weight: float = Field(default=1.0, ge=0.0)
    bad_data_threshold: float = Field(default=3.5, gt=0.0)
    max_bad_data_iters: int = Field(default=5, ge=0)
    alpha_min: float = Field(default=0.0, ge=0.0)
    alpha_max: float = Field(default=3.0, gt=0.0)
    voltage_clip_max_pu: float = Field(default=1.5, gt=0.0)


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

    # ------------------------------ properties ----------------------------- #
    @property
    def network(self) -> ThreePhaseNetworkModel:
        return self._network

    @property
    def config(self) -> StateEstimationConfig:
        return self._config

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
    def _collect_measurements(
        self, frame: TelemetryFrame
    ) -> tuple[Array, Array, Array, Array]:
        node_indices: list[int] = []
        values: list[float] = []
        sigmas: list[float] = []
        bus_ids: list[str] = []

        node_index = self._network.node_index
        source_bus = self._network.source_bus

        for bus_id, measurement in frame.bus_measurements.items():
            if not measurement.observed or measurement.quality is SensorQualityFlag.MISSING:
                continue
            key = bus_id.lower()
            sigma = (
                self._config.scada_sigma_pu if key == source_bus else self._config.ami_sigma_pu
            )
            if measurement.quality is SensorQualityFlag.DELAYED:
                sigma *= self._config.delayed_sigma_multiplier
            for phase, magnitude in sorted(measurement.phase_voltages_pu.items()):
                index = node_index.get((key, int(phase)))
                if index is None:
                    continue
                node_indices.append(index)
                values.append(float(magnitude))
                sigmas.append(sigma)
                bus_ids.append(key)

        return (
            np.asarray(node_indices, dtype=np.int64),
            np.asarray(values, dtype=np.float64),
            np.asarray(sigmas, dtype=np.float64),
            np.asarray(bus_ids, dtype=object),
        )

    def _solve_wls(
        self,
        node_indices: Array,
        values: Array,
        sigmas: Array,
        active: Array,
        delta_prior: Array,
    ) -> tuple[Array, BadDataResult]:
        network = self._network
        selected = node_indices[active]
        observations = values[active]
        sigma = sigmas[active]
        count = int(selected.size)
        node_count = network.node_count

        if count == 0:
            delta = np.asarray(self._regularizer @ delta_prior).ravel()
            return delta, compute_normalized_residuals(
                np.zeros(0), np.zeros(0), np.zeros(0)
            )

        selector = sp.csr_matrix(
            (np.ones(count), (np.arange(count), selected)), shape=(count, node_count)
        )
        weights = sp.diags(1.0 / np.square(sigma))
        gain = (selector.T @ weights @ selector + self._regularizer).tocsc()
        right_hand_side = selector.T @ (weights @ (observations - network.v_ref[selected]))
        right_hand_side = right_hand_side + self._regularizer @ delta_prior

        factorisation = spla.splu(gain)
        delta = np.asarray(factorisation.solve(right_hand_side)).ravel()

        residuals = (observations - network.v_ref[selected]) - delta[selected]
        columns = np.zeros((node_count, count), dtype=np.float64)
        columns[selected, np.arange(count)] = 1.0
        inverse_columns = np.asarray(factorisation.solve(columns))
        gain_inverse_diag = inverse_columns[selected, np.arange(count)]

        return delta, compute_normalized_residuals(
            residuals, np.square(sigma), gain_inverse_diag
        )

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

        node_indices, values, sigmas, bus_ids = self._collect_measurements(frame)
        active = np.ones(node_indices.size, dtype=bool)
        flags: list[str] = []
        initial_max_residual = 0.0
        delta = np.zeros(network.node_count, dtype=np.float64)

        for iteration in range(config.max_bad_data_iters + 1):
            if not active.any():
                break
            delta, result = self._solve_wls(node_indices, values, sigmas, active, delta_prior)
            if iteration == 0:
                initial_max_residual = result.max_normalized_residual
            if result.max_normalized_residual <= config.bad_data_threshold:
                break
            if iteration == config.max_bad_data_iters or result.worst_index < 0:
                break

            worst = int(np.flatnonzero(active)[result.worst_index])
            flagged_bus = str(bus_ids[worst])
            if flagged_bus not in flags:
                flags.append(flagged_bus)

            # Never drop the sole substation slack reference: without a redundant
            # measurement the estimator would lose its SCADA anchor.
            source_active = int(np.count_nonzero(active & (bus_ids == network.source_bus)))
            if flagged_bus == network.source_bus and source_active <= 1:
                break
            active &= bus_ids != flagged_bus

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

        rmse: float | None = None
        if ground_truth_voltages is not None:
            errors = [
                float(voltages[index]) - float(ground_truth_voltages[bus_id][phase])
                for (bus_id, phase), index in network.node_index.items()
                if phase in ground_truth_voltages.get(bus_id, {})
            ]
            if errors:
                rmse = float(np.sqrt(np.mean(np.square(np.asarray(errors)))))

        active_count = int(np.count_nonzero(active))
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
            observability_pct=100.0 * active_count / network.node_count,
            solve_time_ms=(time.perf_counter() - started) * 1000.0,
        )
