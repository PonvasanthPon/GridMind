"""Module 3B - rolling-horizon HiGHS MILP optimizer for BESS & flexible load.

Formulation (per rolling horizon of ``H = horizon_steps`` steps, ``dt`` hours):

Decision variables for each step ``t`` and BESS unit ``b``
  * ``Pch[b,t] in [0, Pmax_b]``       charging power (kW)
  * ``Pdis[b,t] in [0, Pmax_b]``      discharging power (kW)
  * ``u[b,t] in {0, 1}``              mode flag (1 = discharging, 0 = charging)
  * ``E[b,t] in [soc_min, soc_max]``  end-of-step stored energy (kWh)
Feeder-level variables per step
  * ``curt[t] in [0, pv_t]``, ``shed[t] in [0, alpha * load_t]``
  * ``imp[t] in [0, inf)``, ``exp[t] in [0, exp_max_t]``, ``ovl[t] in [0, inf)``
and one horizon-wide epigraph variable ``peak`` with ``imp[t] - peak <= 0``.

Constraints
  * mutual exclusion: ``Pch + Pmax*u <= Pmax`` and ``Pdis - Pmax*u <= 0``
  * energy dynamics: ``E_t - E_{t-1} - dt*eta_c*Pch + (dt/eta_d)*Pdis = 0``
  * feeder power balance: ``imp - exp + shed - curt - sum_b Pch + sum_b Pdis
    = load_t - pv_t``
  * Module 1 thermal ceiling (soft): ``imp[t] - ovl[t] <= P_therm``
  * Module 4 voltage margins: high-voltage regime tightens the near-term export
    cap and adds an export penalty; low-voltage regime adds a near-term import
    penalty.

Sign convention (matches ``OpenDSSEngine.set_bess_power`` and
:class:`~gridmind.schemas.events.DispatchPlanEvent`): a positive setpoint
discharges into the feeder, a negative setpoint charges from the feeder.
"""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

import numpy as np
import scipy.sparse as sp
from scipy.optimize import Bounds, LinearConstraint, milp

from gridmind.modules.renewable_ems.config import ConstraintsConfig, RenewableEmsConfig
from gridmind.schemas import RiskLevel

VoltageRegime = Literal["NORMAL", "HIGH", "LOW"]

_NEG_INF = -np.inf
_POS_INF = np.inf


class EmsOptimizationError(RuntimeError):
    """Raised when the HiGHS MILP does not return a successful solution."""


@dataclass(frozen=True)
class BessUnitSpec:
    """One controllable BESS unit at the current simulation step."""

    name: str
    max_kw: float
    energy_kwh: float
    soc_pct: float


@dataclass(frozen=True)
class TransformerThermalLimit:
    """Binding (head-of-feeder) transformer thermal state from Module 1."""

    asset_id: str
    rated_kva: float
    current_load_kva: float
    risk_level: RiskLevel
    recommended_headroom_kva: float


@dataclass(frozen=True)
class EmsOptimizationInput:
    """Everything the rolling-horizon MILP needs for one planning step."""

    timestamp_utc: datetime
    feeder_id: str
    predicted_pv_kw: Sequence[float]
    predicted_load_kw: Sequence[float]
    bess_units: Sequence[BessUnitSpec]
    thermal_limit: TransformerThermalLimit
    voltage_max_pu: float | None = None
    voltage_min_pu: float | None = None


@dataclass(frozen=True)
class EmsOptimizationSolution:
    """Optimal dispatch plan plus the raw decision variables for verification."""

    bess_setpoints_kw: dict[str, tuple[float, ...]]
    charge_kw: dict[str, tuple[float, ...]]
    discharge_kw: dict[str, tuple[float, ...]]
    flexible_load_shed_kw: tuple[float, ...]
    curtailment_kw: tuple[float, ...]
    import_kw: tuple[float, ...]
    export_kw: tuple[float, ...]
    overload_kw: tuple[float, ...]
    predicted_pv_kw: tuple[float, ...]
    predicted_load_kw: tuple[float, ...]
    end_soc_pct: dict[str, float]
    expected_curtailment_kwh: float
    peak_import_kw: float
    uncontrolled_peak_kw: float
    expected_peak_reduction_pct: float
    transformer_headroom_respected: bool
    thermal_limit_kw: float
    voltage_regime: VoltageRegime
    solve_time_ms: float


def voltage_regime_for(
    voltage_max_pu: float | None,
    voltage_min_pu: float | None,
    constraints: ConstraintsConfig,
) -> VoltageRegime:
    """Classify the feeder voltage regime from the estimated voltage extremes."""
    if voltage_max_pu is not None and voltage_max_pu > constraints.voltage_high_margin_pu:
        return "HIGH"
    if voltage_min_pu is not None and voltage_min_pu < constraints.voltage_low_margin_pu:
        return "LOW"
    return "NORMAL"


def thermal_import_limit_kw(
    limit: TransformerThermalLimit,
    constraints: ConstraintsConfig,
    *,
    load_step0_kw: float,
) -> float:
    """Convert Module 1's thermal headroom into a substation active-power ceiling.

    * ``NORMAL`` with positive headroom: ``(S_now + headroom) * pf``.
    * ``ELEVATED`` / ``HIGH`` / ``CRITICAL``: ``rated_kva * pf * gamma_risk``
      with gamma 0.90 / 0.80 / 0.70.
    * Whenever ``recommended_headroom_kva == 0`` the ceiling is also capped at
      ``zero_headroom_load_cap_fraction * load_step0_kw`` so the optimizer
      actively discharges BESS and sheds flexible load on the next step.
    """
    pf = constraints.assumed_power_factor
    if limit.risk_level is RiskLevel.NORMAL and limit.recommended_headroom_kva > 0.0:
        ceiling = (limit.current_load_kva + limit.recommended_headroom_kva) * pf
    else:
        gamma = {
            RiskLevel.NORMAL: 1.0,
            RiskLevel.ELEVATED: constraints.risk_gamma_elevated,
            RiskLevel.HIGH: constraints.risk_gamma_high,
            RiskLevel.CRITICAL: constraints.risk_gamma_critical,
        }[limit.risk_level]
        ceiling = limit.rated_kva * pf * gamma
    ceiling = max(0.0, ceiling)
    if limit.recommended_headroom_kva <= 0.0:
        zero_cap = constraints.zero_headroom_load_cap_fraction * max(0.0, load_step0_kw)
        ceiling = min(ceiling, zero_cap)
    return float(ceiling)


class RollingHorizonOptimizer:
    """HiGHS MILP rolling-horizon BESS / flexible-load / curtailment optimizer."""

    def __init__(self, config: RenewableEmsConfig) -> None:
        self._config = config

    @property
    def config(self) -> RenewableEmsConfig:
        return self._config

    def _horizon_hours(self) -> list[float]:
        return [self._config.step_hours] * self._config.horizon_steps

    def _horizon_hours_of_day(self, timestamp_utc: datetime) -> list[int]:
        h = self._config.horizon_steps
        step = timedelta(minutes=self._config.step_minutes)
        return [int((timestamp_utc + step * (index + 1)).hour) for index in range(h)]

    def solve(self, optimization_input: EmsOptimizationInput) -> EmsOptimizationSolution:
        """Solve the MILP for one rolling horizon and return the optimal plan."""
        cfg = self._config
        h = cfg.horizon_steps
        dt = cfg.step_hours
        cons = cfg.constraints
        tariff = cfg.tariff
        penalties = cfg.penalties

        pv = np.asarray(optimization_input.predicted_pv_kw, dtype=np.float64)
        load = np.asarray(optimization_input.predicted_load_kw, dtype=np.float64)
        if pv.size != h or load.size != h:
            raise ValueError(
                f"forecast horizon length must equal horizon_steps={h}: "
                f"got pv={pv.size}, load={load.size}"
            )
        pv = np.maximum(pv, 0.0)
        load = np.maximum(load, 0.0)
        units = list(optimization_input.bess_units)
        b_count = len(units)

        regime = voltage_regime_for(
            optimization_input.voltage_max_pu,
            optimization_input.voltage_min_pu,
            cons,
        )
        thermal_limit_kw = thermal_import_limit_kw(
            optimization_input.thermal_limit, cons, load_step0_kw=float(load[0])
        )
        hours = self._horizon_hours_of_day(optimization_input.timestamp_utc)
        near_term = set(range(min(cons.near_term_steps, h)))
        tou_prices = np.asarray([tariff.tou_price_per_kwh(hour) for hour in hours])

        # ----------------------------- variable layout --------------------- #
        block = 4 * h  # per BESS unit: [ch | dis | u | e]
        n_bess = block * b_count
        base_curt = n_bess
        base_shed = base_curt + h
        base_imp = base_shed + h
        base_exp = base_imp + h
        base_ovl = base_exp + h
        idx_peak = base_ovl + h
        n_vars = idx_peak + 1

        def ch(b: int, t: int) -> int:
            return b * block + t

        def dis(b: int, t: int) -> int:
            return b * block + h + t

        def mode(b: int, t: int) -> int:
            return b * block + 2 * h + t

        def energy(b: int, t: int) -> int:
            return b * block + 3 * h + t

        lb = np.zeros(n_vars, dtype=np.float64)
        ub = np.zeros(n_vars, dtype=np.float64)
        integrality = np.zeros(n_vars, dtype=np.int8)
        cost = np.zeros(n_vars, dtype=np.float64)

        unit_bounds: list[tuple[float, float, float, float]] = []
        for b, unit in enumerate(units):
            if unit.max_kw <= 0.0 or unit.energy_kwh <= 0.0:
                raise ValueError(f"BESS '{unit.name}' must have positive power and energy rating")
            e_min = cfg.bess.soc_min_pct / 100.0 * unit.energy_kwh
            e_max = cfg.bess.soc_max_pct / 100.0 * unit.energy_kwh
            soc_eff = min(cfg.bess.soc_max_pct, max(cfg.bess.soc_min_pct, unit.soc_pct))
            e_init = soc_eff / 100.0 * unit.energy_kwh
            unit_bounds.append((e_min, e_max, e_init, unit.energy_kwh))
            for t in range(h):
                ub[ch(b, t)] = unit.max_kw
                ub[dis(b, t)] = unit.max_kw
                ub[mode(b, t)] = 1.0
                integrality[mode(b, t)] = 1
                lb[energy(b, t)] = e_min
                ub[energy(b, t)] = e_max
                degradation = dt * cfg.bess.degradation_cost_per_kwh
                cost[ch(b, t)] = degradation
                cost[dis(b, t)] = degradation

        for t in range(h):
            ub[base_curt + t] = pv[t]
            cost[base_curt + t] = dt * penalties.pv_curtailment_per_kwh
            ub[base_shed + t] = cons.max_flexible_load_shed_fraction * load[t]
            cost[base_shed + t] = dt * penalties.flexible_load_shed_per_kwh
            ub[base_imp + t] = _POS_INF
            import_price = float(tou_prices[t])
            if regime == "LOW" and t in near_term:
                import_price += penalties.voltage_low_import_penalty_per_kwh
            cost[base_imp + t] = dt * import_price
            if regime == "HIGH" and t in near_term:
                ub[base_exp + t] = cons.max_reverse_export_kw_high_voltage
                export_price = (
                    tariff.export_penalty_per_kwh
                    + penalties.voltage_high_export_penalty_per_kwh
                )
            else:
                ub[base_exp + t] = cons.max_reverse_export_kw_normal
                export_price = tariff.export_penalty_per_kwh
            cost[base_exp + t] = dt * export_price
            ub[base_ovl + t] = _POS_INF
            cost[base_ovl + t] = dt * penalties.transformer_overload_per_kwh
        ub[idx_peak] = _POS_INF
        cost[idx_peak] = tariff.peak_demand_charge_per_kw

        # ------------------------------ constraints ------------------------- #
        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        con_lb: list[float] = []
        con_ub: list[float] = []

        def add_row(entries: dict[int, float], lower: float, upper: float) -> None:
            row = len(con_lb)
            for column, coefficient in entries.items():
                if coefficient != 0.0:
                    rows.append(row)
                    cols.append(column)
                    vals.append(coefficient)
            con_lb.append(lower)
            con_ub.append(upper)

        eta_c = cfg.bess.charge_efficiency
        eta_d = cfg.bess.discharge_efficiency
        for b, unit in enumerate(units):
            e_min, e_max, e_init, _capacity = unit_bounds[b]
            del e_min, e_max
            pmax = unit.max_kw
            for t in range(h):
                # mutual exclusion
                add_row({ch(b, t): 1.0, mode(b, t): pmax}, _NEG_INF, pmax)
                add_row({dis(b, t): 1.0, mode(b, t): -pmax}, _NEG_INF, 0.0)
                # energy dynamics
                if t == 0:
                    add_row(
                        {
                            energy(b, 0): 1.0,
                            ch(b, 0): -dt * eta_c,
                            dis(b, 0): dt / eta_d,
                        },
                        e_init,
                        e_init,
                    )
                else:
                    add_row(
                        {
                            energy(b, t): 1.0,
                            energy(b, t - 1): -1.0,
                            ch(b, t): -dt * eta_c,
                            dis(b, t): dt / eta_d,
                        },
                        0.0,
                        0.0,
                    )

        for t in range(h):
            # feeder active-power balance
            balance: dict[int, float] = {
                base_imp + t: 1.0,
                base_exp + t: -1.0,
                base_shed + t: 1.0,
                base_curt + t: -1.0,
            }
            for b in range(b_count):
                balance[ch(b, t)] = -1.0
                balance[dis(b, t)] = 1.0
            rhs = float(load[t] - pv[t])
            add_row(balance, rhs, rhs)
            # Module 1 thermal ceiling with soft overload slack
            add_row(
                {base_imp + t: 1.0, base_ovl + t: -1.0},
                _NEG_INF,
                thermal_limit_kw,
            )
            # peak-import epigraph
            add_row({base_imp + t: 1.0, idx_peak: -1.0}, _NEG_INF, 0.0)

        matrix = sp.csc_matrix((vals, (rows, cols)), shape=(len(con_lb), n_vars))
        constraints = LinearConstraint(
            matrix,
            np.asarray(con_lb, dtype=np.float64),
            np.asarray(con_ub, dtype=np.float64),
        )

        started = time.perf_counter()
        result = milp(
            c=cost,
            integrality=integrality,
            bounds=Bounds(lb, ub),
            constraints=constraints,
            options={"time_limit": cons.solver_time_limit_s, "presolve": True},
        )
        solve_time_ms = (time.perf_counter() - started) * 1000.0

        if not result.success or result.x is None:
            raise EmsOptimizationError(
                f"HiGHS MILP failed for feeder '{optimization_input.feeder_id}': "
                f"status={result.status} message={result.message}"
            )
        x = np.asarray(result.x, dtype=np.float64)

        setpoints: dict[str, tuple[float, ...]] = {}
        charge: dict[str, tuple[float, ...]] = {}
        discharge: dict[str, tuple[float, ...]] = {}
        end_soc: dict[str, float] = {}
        for b, unit in enumerate(units):
            # Clamp solver floating-point tolerance noise to the physical inverter
            # rating so downstream power-flow controls never receive e.g. 250.0000000000008 kW.
            ch_values = tuple(
                min(unit.max_kw, max(0.0, float(x[ch(b, t)]))) for t in range(h)
            )
            dis_values = tuple(
                min(unit.max_kw, max(0.0, float(x[dis(b, t)]))) for t in range(h)
            )
            charge[unit.name] = ch_values
            discharge[unit.name] = dis_values
            setpoints[unit.name] = tuple(dis_values[t] - ch_values[t] for t in range(h))
            end_soc[unit.name] = float(
                max(0.0, min(100.0, x[energy(b, h - 1)] / unit.energy_kwh * 100.0))
            )

        curt = np.maximum(0.0, x[base_curt : base_curt + h])
        shed = np.maximum(0.0, x[base_shed : base_shed + h])
        imp = np.maximum(0.0, x[base_imp : base_imp + h])
        exp = np.maximum(0.0, x[base_exp : base_exp + h])
        ovl = np.maximum(0.0, x[base_ovl : base_ovl + h])

        net_baseline = np.maximum(0.0, load - pv)
        uncontrolled_peak = float(np.max(net_baseline)) if net_baseline.size else 0.0
        optimized_peak = float(np.max(imp)) if imp.size else 0.0
        if uncontrolled_peak > 1e-6:
            peak_reduction = max(
                0.0, (uncontrolled_peak - optimized_peak) / uncontrolled_peak * 100.0
            )
        else:
            peak_reduction = 0.0

        return EmsOptimizationSolution(
            bess_setpoints_kw=setpoints,
            charge_kw=charge,
            discharge_kw=discharge,
            flexible_load_shed_kw=tuple(float(v) for v in shed),
            curtailment_kw=tuple(float(v) for v in curt),
            import_kw=tuple(float(v) for v in imp),
            export_kw=tuple(float(v) for v in exp),
            overload_kw=tuple(float(v) for v in ovl),
            predicted_pv_kw=tuple(float(v) for v in pv),
            predicted_load_kw=tuple(float(v) for v in load),
            end_soc_pct=end_soc,
            expected_curtailment_kwh=float(np.sum(curt) * dt),
            peak_import_kw=optimized_peak,
            uncontrolled_peak_kw=uncontrolled_peak,
            expected_peak_reduction_pct=peak_reduction,
            transformer_headroom_respected=bool(
                float(np.max(ovl)) <= cons.peak_tolerance_kw if ovl.size else True
            ),
            thermal_limit_kw=thermal_limit_kw,
            voltage_regime=regime,
            solve_time_ms=solve_time_ms,
        )
