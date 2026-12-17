"""Module 3B - cached sparse HiGHS MILP optimizer for BESS, flexible loads & wind.

Formulation (per rolling horizon of ``H = horizon_steps`` steps, ``dt`` hours):

Decision variables for each step ``t`` and BESS unit ``b``
  * ``Pch[b,t] in [0, P_charge_max]``  charging power (kW)
  * ``Pdis[b,t] in [0, P_discharge_max]`` discharging power (kW)
  * ``u[b,t] in {0, 1}``              mode flag (1 = discharging, 0 = charging)
  * ``E[b,t] in [soc_min, soc_max]``  end-of-step stored energy (kWh)
Feeder-level variables per step
  * ``flex_f[t] in [p_min, p_max]``   scheduled flexible load (kW) with a hard
    horizon energy-delivery obligation ``sum_t dt * flex_f[t] == E_required``
  * ``curt[t] in [0, renewable_t]``   combined PV + wind curtailment (kW)
  * ``shed[t] in [0, alpha * load_t]`` legacy emergency flexible-load shed (kW)
  * ``imp[t] in [0, inf)``, ``exp[t] in [0, cap_t]``, ``ovl[t] in [0, inf)``
  * one horizon-wide epigraph variable ``peak`` with ``imp[t] - peak <= 0``.

The equality/inequality sparsity pattern (static CSC matrix), variable layout
and row indices are cached per ``(horizon, BESS ratings, flexible-load count)``
so every rolling step only updates the objective, bound and RHS vectors before
calling HiGHS.  The fast path solves the exact continuous mode relaxation and
only re-solves with binary mutual-exclusion integrality if any simultaneous
charge/discharge artefact appears (with positive throughput degradation cost and
sub-unity efficiencies this does not occur at the optimum).
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

import numpy as np
import scipy.sparse as sp
from scipy.optimize import Bounds, LinearConstraint, milp

from gridmind.modules.renewable_ems.config import ConstraintsConfig, RenewableEmsConfig
from gridmind.modules.renewable_ems.microgrid_physics import (
    FlexibleLoadSchedule,
    FlexibleLoadSpec,
)
from gridmind.schemas import RiskLevel

VoltageRegime = Literal["NORMAL", "HIGH", "LOW"]

_NEG_INF = -np.inf
_POS_INF = np.inf
_LP_SIMULTANEOUS_TOL = 1e-6


class EmsOptimizationError(RuntimeError):
    """Raised when the HiGHS MILP does not return a successful solution."""


@dataclass(frozen=True)
class BessUnitSpec:
    """One controllable BESS unit at the current simulation step."""

    name: str
    max_kw: float
    energy_kwh: float
    soc_pct: float
    p_charge_max_kw: float | None = None
    p_discharge_max_kw: float | None = None
    s_max_kva: float | None = None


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
    predicted_wind_kw: Sequence[float] | None = None
    flexible_load_specs: Sequence[FlexibleLoadSpec] = ()
    flexible_load_baselines_kw: dict[str, tuple[float, ...]] = field(
        default_factory=dict
    )
    offline_autonomy: bool = False
    offline_soc_reserve_pct: float | None = None
    peak_event_active: bool = False
    thermal_relief_urgency: Literal["ADVISORY", "HIGH", "CRITICAL"] | None = None
    voltage_guard_active: bool = False
    reverse_flow_kw: float = 0.0
    fault_hold_active: bool = False
    soc_max_pct: float | None = None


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
    predicted_wind_kw: tuple[float, ...] = ()
    pv_dispatched_kw: tuple[float, ...] = ()
    wind_dispatched_kw: tuple[float, ...] = ()
    pv_curtailed_kw: tuple[float, ...] = ()
    wind_curtailed_kw: tuple[float, ...] = ()
    flexible_load_baseline_kw: dict[str, tuple[float, ...]] = field(
        default_factory=dict
    )
    flexible_load_scheduled_kw: dict[str, tuple[float, ...]] = field(
        default_factory=dict
    )
    flexible_load_shifted_kw: dict[str, tuple[float, ...]] = field(
        default_factory=dict
    )
    flexible_load_schedules: tuple[FlexibleLoadSchedule, ...] = ()
    energy_obligation_met: bool = True
    energy_cost_usd: float = 0.0
    baseline_energy_cost_usd: float = 0.0
    cost_savings_usd: float = 0.0
    energy_cost_step0_usd: float = 0.0
    baseline_energy_cost_step0_usd: float = 0.0
    renewable_self_consumption_pct: float = 0.0
    renewable_penetration_pct: float = 0.0
    total_curtailment_kwh: float = 0.0
    avoided_conventional_import_kwh: float = 0.0
    tou_prices_usd_per_kwh: tuple[float, ...] = ()
    soc_bounds_ok: bool = True
    inverter_limits_ok: bool = True
    flex_energy_obligation_ok: bool = True
    no_simultaneous_charge_discharge: bool = True
    effective_soc_min_pct: float = 15.0
    effective_soc_max_pct: float = 90.0
    solver_used_binary_fallback: bool = False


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
    """Convert Module 1's thermal headroom into a substation active-power ceiling."""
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


@dataclass(frozen=True)
class _SparseTemplate:
    """Cached static CSC constraint pattern and variable/row index layout."""

    h: int
    b_count: int
    n_flex: int
    n_vars: int
    base_flex: int
    base_curt: int
    base_shed: int
    base_imp: int
    base_exp: int
    base_ovl: int
    idx_peak: int
    matrix: sp.csc_matrix
    row_lb: np.ndarray
    row_ub: np.ndarray
    balance_rows: tuple[int, ...]
    thermal_rows: tuple[int, ...]
    energy_rows: tuple[tuple[int, ...], ...]
    flex_energy_rows: tuple[int, ...]
    mutual_row_ub: tuple[tuple[int, ...], ...]


class RollingHorizonOptimizer:
    """HiGHS rolling-horizon BESS / flexible-load / wind / curtailment optimizer."""

    def __init__(self, config: RenewableEmsConfig) -> None:
        self._config = config
        self._templates: dict[tuple[int, tuple[float, ...], int], _SparseTemplate] = {}

    @property
    def config(self) -> RenewableEmsConfig:
        return self._config

    # --------------------------- sparse template --------------------------- #
    def _unit_charge_cap(self, unit: BessUnitSpec) -> float:
        caps = [float(unit.max_kw)]
        if unit.p_charge_max_kw is not None:
            caps.append(float(unit.p_charge_max_kw))
        if unit.s_max_kva is not None:
            caps.append(float(unit.s_max_kva))
        if self._config.bess.p_charge_max_kw is not None:
            caps.append(float(self._config.bess.p_charge_max_kw))
        if self._config.bess.s_max_kva is not None:
            caps.append(float(self._config.bess.s_max_kva))
        return max(0.0, min(caps))

    def _unit_discharge_cap(self, unit: BessUnitSpec) -> float:
        caps = [float(unit.max_kw)]
        if unit.p_discharge_max_kw is not None:
            caps.append(float(unit.p_discharge_max_kw))
        if unit.s_max_kva is not None:
            caps.append(float(unit.s_max_kva))
        if self._config.bess.p_discharge_max_kw is not None:
            caps.append(float(self._config.bess.p_discharge_max_kw))
        if self._config.bess.s_max_kva is not None:
            caps.append(float(self._config.bess.s_max_kva))
        return max(0.0, min(caps))

    def _build_template(
        self, h: int, units: Sequence[BessUnitSpec], n_flex: int
    ) -> _SparseTemplate:
        cfg = self._config
        dt = cfg.step_hours
        eta_c = cfg.bess.charge_efficiency
        eta_d = cfg.bess.discharge_efficiency
        b_count = len(units)
        block = 4 * h
        n_bess = block * b_count
        base_flex = n_bess
        n_flex_vars = n_flex * h
        base_curt = base_flex + n_flex_vars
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

        def flex(f: int, t: int) -> int:
            return base_flex + f * h + t

        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        row_lb: list[float] = []
        row_ub: list[float] = []

        def add_row(entries: dict[int, float], lower: float, upper: float) -> int:
            row_index = len(row_lb)
            for column, coefficient in entries.items():
                if coefficient != 0.0:
                    rows.append(row_index)
                    cols.append(column)
                    vals.append(coefficient)
            row_lb.append(lower)
            row_ub.append(upper)
            return row_index

        energy_rows: list[tuple[int, ...]] = []
        mutual_row_ub: list[tuple[int, ...]] = []
        for b, unit in enumerate(units):
            unit_energy_rows: list[int] = []
            unit_mutual_rows: list[int] = []
            pmax = float(unit.max_kw)
            for t in range(h):
                row_ch = add_row({ch(b, t): 1.0, mode(b, t): pmax}, _NEG_INF, pmax)
                row_dis = add_row({dis(b, t): 1.0, mode(b, t): -pmax}, _NEG_INF, 0.0)
                unit_mutual_rows.extend((row_ch, row_dis))
                if t == 0:
                    row = add_row(
                        {
                            energy(b, 0): 1.0,
                            ch(b, 0): -dt * eta_c,
                            dis(b, 0): dt / eta_d,
                        },
                        0.0,
                        0.0,
                    )
                else:
                    row = add_row(
                        {
                            energy(b, t): 1.0,
                            energy(b, t - 1): -1.0,
                            ch(b, t): -dt * eta_c,
                            dis(b, t): dt / eta_d,
                        },
                        0.0,
                        0.0,
                    )
                unit_energy_rows.append(row)
            energy_rows.append(tuple(unit_energy_rows))
            mutual_row_ub.append(tuple(unit_mutual_rows))

        balance_rows: list[int] = []
        thermal_rows: list[int] = []
        for t in range(h):
            balance: dict[int, float] = {
                base_imp + t: 1.0,
                base_exp + t: -1.0,
                base_shed + t: 1.0,
                base_curt + t: -1.0,
            }
            for b in range(b_count):
                balance[ch(b, t)] = -1.0
                balance[dis(b, t)] = 1.0
            for f in range(n_flex):
                balance[flex(f, t)] = -1.0
            balance_rows.append(add_row(balance, 0.0, 0.0))
            thermal_rows.append(
                add_row({base_imp + t: 1.0, base_ovl + t: -1.0}, _NEG_INF, 0.0)
            )
            add_row({base_imp + t: 1.0, idx_peak: -1.0}, _NEG_INF, 0.0)

        flex_energy_rows: list[int] = []
        for f in range(n_flex):
            entries = {flex(f, t): dt for t in range(h)}
            flex_energy_rows.append(add_row(entries, 0.0, 0.0))

        matrix = sp.csc_matrix(
            (np.asarray(vals, dtype=np.float64), (np.asarray(rows), np.asarray(cols))),
            shape=(len(row_lb), n_vars),
        )
        return _SparseTemplate(
            h=h,
            b_count=b_count,
            n_flex=n_flex,
            n_vars=n_vars,
            base_flex=base_flex,
            base_curt=base_curt,
            base_shed=base_shed,
            base_imp=base_imp,
            base_exp=base_exp,
            base_ovl=base_ovl,
            idx_peak=idx_peak,
            matrix=matrix,
            row_lb=np.asarray(row_lb, dtype=np.float64),
            row_ub=np.asarray(row_ub, dtype=np.float64),
            balance_rows=tuple(balance_rows),
            thermal_rows=tuple(thermal_rows),
            energy_rows=tuple(energy_rows),
            flex_energy_rows=tuple(flex_energy_rows),
            mutual_row_ub=tuple(mutual_row_ub),
        )

    def _template_for(
        self, h: int, units: Sequence[BessUnitSpec], n_flex: int
    ) -> _SparseTemplate:
        key = (h, tuple(float(unit.max_kw) for unit in units), n_flex)
        template = self._templates.get(key)
        if template is None:
            template = self._build_template(h, units, n_flex)
            self._templates[key] = template
        return template

    # --------------------------------- solve ------------------------------- #
    def solve(self, optimization_input: EmsOptimizationInput) -> EmsOptimizationSolution:
        """Solve the cached sparse HiGHS optimization for one rolling horizon."""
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
        if optimization_input.predicted_wind_kw is None:
            wind = np.zeros(h, dtype=np.float64)
        else:
            wind = np.asarray(optimization_input.predicted_wind_kw, dtype=np.float64)
            if wind.size != h:
                raise ValueError(
                    f"predicted_wind_kw must equal horizon_steps={h}: got {wind.size}"
                )
        pv = np.maximum(pv, 0.0)
        wind = np.maximum(wind, 0.0)
        load = np.maximum(load, 0.0)
        units = list(optimization_input.bess_units)
        b_count = len(units)
        flex_specs = list(optimization_input.flexible_load_specs)
        n_flex = len(flex_specs)

        regime = voltage_regime_for(
            optimization_input.voltage_max_pu,
            optimization_input.voltage_min_pu,
            cons,
        )
        if (
            optimization_input.voltage_guard_active
            and regime == "NORMAL"
            and (
                optimization_input.reverse_flow_kw > 0.0
                or (
                    optimization_input.voltage_max_pu is not None
                    and optimization_input.voltage_max_pu > cons.voltage_high_margin_pu
                )
            )
        ):
            regime = "HIGH"
        thermal_limit_kw = thermal_import_limit_kw(
            optimization_input.thermal_limit, cons, load_step0_kw=float(load[0])
        )
        hours = self._horizon_hours_of_day(optimization_input.timestamp_utc)
        near_term = set(range(min(cons.near_term_steps, h)))
        tou_prices = np.asarray([tariff.tou_price_per_kwh(hour) for hour in hours])
        export_base_cost = tariff.export_penalty_per_kwh - tariff.export_credit_per_kwh

        template = self._template_for(h, units, n_flex)
        n_vars = template.n_vars

        def ch(b: int, t: int) -> int:
            return b * 4 * h + t

        def dis(b: int, t: int) -> int:
            return b * 4 * h + h + t

        def mode(b: int, t: int) -> int:
            return b * 4 * h + 2 * h + t

        def energy(b: int, t: int) -> int:
            return b * 4 * h + 3 * h + t

        def flex(f: int, t: int) -> int:
            return template.base_flex + f * h + t

        lb = np.zeros(n_vars, dtype=np.float64)
        ub = np.zeros(n_vars, dtype=np.float64)
        integrality = np.zeros(n_vars, dtype=np.int8)
        cost = np.zeros(n_vars, dtype=np.float64)
        row_lb = template.row_lb.copy()
        row_ub = template.row_ub.copy()

        soc_min_eff = cfg.bess.effective_soc_min_pct(
            cloud_connected=not optimization_input.offline_autonomy,
            offline_reserve_pct=optimization_input.offline_soc_reserve_pct,
        )
        requested_soc_max = (
            cfg.bess.soc_max_pct
            if optimization_input.soc_max_pct is None
            else min(cfg.bess.soc_max_pct, float(optimization_input.soc_max_pct))
        )
        soc_max_eff = max(soc_min_eff, requested_soc_max)
        degradation = dt * cfg.bess.degradation_cost_per_kwh
        for b, unit in enumerate(units):
            if unit.max_kw <= 0.0 or unit.energy_kwh <= 0.0:
                raise ValueError(f"BESS '{unit.name}' must have positive power and energy rating")
            e_min = soc_min_eff / 100.0 * unit.energy_kwh
            e_max = soc_max_eff / 100.0 * unit.energy_kwh
            raw_soc = max(0.0, min(soc_max_eff, unit.soc_pct))
            e_init = raw_soc / 100.0 * unit.energy_kwh
            charge_cap = self._unit_charge_cap(unit)
            discharge_cap = self._unit_discharge_cap(unit)
            for t in range(h):
                ub[ch(b, t)] = charge_cap
                ub[dis(b, t)] = discharge_cap
                ub[mode(b, t)] = 1.0
                lb[energy(b, t)] = e_min if t > 0 else min(e_min, e_init)
                ub[energy(b, t)] = e_max
                cost[ch(b, t)] = degradation
                cost[dis(b, t)] = degradation
            # Value stored energy at the horizon boundary so myopic rolling
            # dispatch does not dump the battery overnight; allows arbitrage,
            # peak shaving and emergency thermal discharge to decide normally.
            cost[energy(b, h - 1)] -= cfg.bess.terminal_energy_value_per_kwh
            row_lb[template.energy_rows[b][0]] = e_init
            row_ub[template.energy_rows[b][0]] = e_init

        baseline_total = np.zeros(h, dtype=np.float64)
        for f, spec in enumerate(flex_specs):
            baseline_raw = optimization_input.flexible_load_baselines_kw.get(spec.load_id)
            if baseline_raw is None or len(baseline_raw) != h:
                baseline = np.full(h, float(spec.baseline_kw), dtype=np.float64)
            else:
                baseline = np.asarray(baseline_raw, dtype=np.float64)
            baseline_total += baseline
            for t in range(h):
                # Flexible demand may only shift energy OUT of on-peak hours
                # (reducing on-peak load) and INTO off-peak / mid-peak /
                # high-renewable hours (increasing there).  The horizon energy
                # obligation below guarantees 100% of required energy is served.
                base_value = float(baseline[t])
                if hours[t] in tariff.on_peak_hours:
                    lb[flex(f, t)] = float(spec.p_min_kw)
                    ub[flex(f, t)] = min(float(spec.p_max_kw), base_value)
                else:
                    lb[flex(f, t)] = max(float(spec.p_min_kw), base_value)
                    ub[flex(f, t)] = float(spec.p_max_kw)
            target_kwh = spec.required_energy_for_horizon_kwh(h * dt)
            row_index = template.flex_energy_rows[f]
            row_lb[row_index] = target_kwh
            row_ub[row_index] = target_kwh

        for t in range(h):
            renewable = float(pv[t] + wind[t])
            ub[template.base_curt + t] = renewable
            cost[template.base_curt + t] = dt * penalties.pv_curtailment_per_kwh
            ub[template.base_shed + t] = cons.max_flexible_load_shed_fraction * load[t]
            cost[template.base_shed + t] = dt * penalties.flexible_load_shed_per_kwh
            ub[template.base_imp + t] = _POS_INF
            import_price = float(tou_prices[t])
            if optimization_input.peak_event_active and hours[t] in tariff.on_peak_hours:
                import_price += 0.15
            if regime == "LOW" and t in near_term:
                import_price += penalties.voltage_low_import_penalty_per_kwh
            cost[template.base_imp + t] = dt * import_price
            export_price = float(export_base_cost)
            if regime == "HIGH" and t in near_term:
                ub[template.base_exp + t] = cons.max_reverse_export_kw_high_voltage
                export_price += penalties.voltage_high_export_penalty_per_kwh
            else:
                ub[template.base_exp + t] = cons.max_reverse_export_kw_normal
            cost[template.base_exp + t] = dt * export_price
            ub[template.base_ovl + t] = _POS_INF
            cost[template.base_ovl + t] = dt * penalties.transformer_overload_per_kwh
            rhs = float(load[t] - pv[t] - wind[t] - baseline_total[t])
            row_lb[template.balance_rows[t]] = rhs
            row_ub[template.balance_rows[t]] = rhs
            row_ub[template.thermal_rows[t]] = thermal_limit_kw
        ub[template.idx_peak] = _POS_INF
        cost[template.idx_peak] = tariff.peak_demand_charge_per_kw

        options: dict[str, float | bool] = {
            "presolve": True,
            "mip_rel_gap": float(cons.mip_rel_gap),
            "time_limit": float(cons.solver_time_limit_s),
        }
        constraints = LinearConstraint(template.matrix, row_lb, row_ub)
        bounds = Bounds(lb, ub)
        started = time.perf_counter()
        result = milp(
            c=cost,
            integrality=integrality,
            bounds=bounds,
            constraints=constraints,
            options=options,
        )
        solver_used_binary_fallback = False
        if result.success and result.x is not None:
            probe = np.asarray(result.x, dtype=np.float64)
            simultaneous = False
            for b in range(b_count):
                ch_vals = probe[[ch(b, t) for t in range(h)]]
                dis_vals = probe[[dis(b, t) for t in range(h)]]
                simultaneous_mask = (ch_vals > _LP_SIMULTANEOUS_TOL) & (
                    dis_vals > _LP_SIMULTANEOUS_TOL
                )
                if bool(np.any(simultaneous_mask)):
                    simultaneous = True
                    break
            if simultaneous:
                integrality = integrality.copy()
                for b in range(b_count):
                    for t in range(h):
                        integrality[mode(b, t)] = 1
                result = milp(
                    c=cost,
                    integrality=integrality,
                    bounds=bounds,
                    constraints=constraints,
                    options=options,
                )
                solver_used_binary_fallback = True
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
        no_simultaneous = True
        inverter_ok = True
        soc_ok = True
        for b, unit in enumerate(units):
            charge_cap = self._unit_charge_cap(unit)
            discharge_cap = self._unit_discharge_cap(unit)
            ch_values = tuple(
                min(charge_cap, max(0.0, float(x[ch(b, t)]))) for t in range(h)
            )
            dis_values = tuple(
                min(discharge_cap, max(0.0, float(x[dis(b, t)]))) for t in range(h)
            )
            if any(
                ch_values[t] > _LP_SIMULTANEOUS_TOL and dis_values[t] > _LP_SIMULTANEOUS_TOL
                for t in range(h)
            ):
                no_simultaneous = False
            if any(
                abs(dis_values[t] - ch_values[t]) > unit.max_kw + 1e-5 for t in range(h)
            ):
                inverter_ok = False
            charge[unit.name] = ch_values
            discharge[unit.name] = dis_values
            setpoints[unit.name] = tuple(dis_values[t] - ch_values[t] for t in range(h))
            last_energy = float(x[energy(b, h - 1)])
            end_soc[unit.name] = float(
                max(0.0, min(100.0, last_energy / unit.energy_kwh * 100.0))
            )
            if not (
                soc_min_eff - 1e-4 <= end_soc[unit.name] <= soc_max_eff + 1e-4
            ):
                soc_ok = False

        curt = np.maximum(0.0, x[template.base_curt : template.base_curt + h])
        shed = np.maximum(0.0, x[template.base_shed : template.base_shed + h])
        imp = np.maximum(0.0, x[template.base_imp : template.base_imp + h])
        exp = np.maximum(0.0, x[template.base_exp : template.base_exp + h])
        ovl = np.maximum(0.0, x[template.base_ovl : template.base_ovl + h])

        renewable_array = pv + wind
        safe_renewable = np.where(renewable_array > 1e-12, renewable_array, 1.0)
        pv_curt = np.where(
            renewable_array > 1e-12, curt * pv / safe_renewable, 0.0
        )
        wind_curt = np.where(
            renewable_array > 1e-12, curt * wind / safe_renewable, 0.0
        )
        pv_disp = np.maximum(0.0, pv - pv_curt)
        wind_disp = np.maximum(0.0, wind - wind_curt)

        flex_baselines: dict[str, tuple[float, ...]] = {}
        flex_scheduled: dict[str, tuple[float, ...]] = {}
        flex_shifted: dict[str, tuple[float, ...]] = {}
        flex_schedules: list[FlexibleLoadSchedule] = []
        obligation_met = True
        for f, spec in enumerate(flex_specs):
            baseline_raw = optimization_input.flexible_load_baselines_kw.get(spec.load_id)
            if baseline_raw is None or len(baseline_raw) != h:
                baseline = np.full(h, float(spec.baseline_kw), dtype=np.float64)
            else:
                baseline = np.asarray(baseline_raw, dtype=np.float64)
            scheduled = np.asarray(
                [float(x[flex(f, t)]) for t in range(h)], dtype=np.float64
            )
            scheduled = np.clip(scheduled, spec.p_min_kw, spec.p_max_kw)
            shifted = scheduled - baseline
            target_kwh = spec.required_energy_for_horizon_kwh(h * dt)
            delivered_kwh = float(np.sum(scheduled) * dt)
            met = bool(abs(delivered_kwh - target_kwh) <= max(1e-3, 1e-4 * target_kwh))
            obligation_met = obligation_met and met
            flex_baselines[spec.load_id] = tuple(float(value) for value in baseline)
            flex_scheduled[spec.load_id] = tuple(float(value) for value in scheduled)
            flex_shifted[spec.load_id] = tuple(float(value) for value in shifted)
            flex_schedules.append(
                FlexibleLoadSchedule(
                    load_id=spec.load_id,
                    baseline_kw=flex_baselines[spec.load_id],
                    scheduled_kw=flex_scheduled[spec.load_id],
                    shifted_kw=flex_shifted[spec.load_id],
                    required_energy_kwh=target_kwh,
                    delivered_energy_kwh=delivered_kwh,
                    energy_obligation_met=met,
                )
            )

        # Energy / ToU accounting
        import_cost = 0.0
        export_cost = 0.0
        energy_cost_step0 = 0.0
        for t in range(h):
            import_price = float(tou_prices[t])
            if optimization_input.peak_event_active and hours[t] in tariff.on_peak_hours:
                import_price += 0.15
            if regime == "LOW" and t in near_term:
                import_price += penalties.voltage_low_import_penalty_per_kwh
            export_price = float(export_base_cost)
            if regime == "HIGH" and t in near_term:
                export_price += penalties.voltage_high_export_penalty_per_kwh
            import_cost += dt * float(imp[t]) * import_price
            export_cost += dt * float(exp[t]) * export_price
            if t == 0:
                energy_cost_step0 = dt * (
                    float(imp[0]) * import_price + float(exp[0]) * export_price
                )
        energy_cost_usd = float(import_cost + export_cost)

        baseline_net = load - pv - wind
        baseline_import_kw = np.maximum(0.0, baseline_net)
        baseline_export_kw = np.maximum(0.0, -baseline_net)
        baseline_energy_cost = 0.0
        baseline_energy_cost_step0 = 0.0
        for t in range(h):
            import_price = float(tou_prices[t])
            if optimization_input.peak_event_active and hours[t] in tariff.on_peak_hours:
                import_price += 0.15
            export_price = float(export_base_cost)
            baseline_energy_cost += dt * float(baseline_import_kw[t]) * import_price
            baseline_energy_cost += dt * float(baseline_export_kw[t]) * export_price
            if t == 0:
                baseline_energy_cost_step0 = dt * (
                    float(baseline_import_kw[0]) * import_price
                    + float(baseline_export_kw[0]) * export_price
                )
        cost_savings_usd = float(baseline_energy_cost - energy_cost_usd)

        total_curtailment_kwh = float(np.sum(curt) * dt)
        renewable_available_kwh = float(np.sum(renewable_array) * dt)
        renewable_delivered_kwh = max(0.0, renewable_available_kwh - total_curtailment_kwh)
        export_kwh = float(np.sum(exp) * dt)
        self_consumed_kwh = max(
            0.0, renewable_delivered_kwh - min(export_kwh, renewable_delivered_kwh)
        )
        self_consumption_pct = (
            100.0 * min(1.0, self_consumed_kwh / renewable_available_kwh)
            if renewable_available_kwh > 1e-9
            else 0.0
        )
        load_kwh = float(np.sum(load) * dt)
        penetration_pct = (
            min(100.0, 100.0 * renewable_delivered_kwh / load_kwh)
            if load_kwh > 1e-9
            else 0.0
        )
        avoided_import_kwh = max(
            0.0, float(np.sum(baseline_import_kw) * dt) - float(np.sum(imp) * dt)
        )

        net_baseline = np.maximum(0.0, load - pv - wind)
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
            expected_curtailment_kwh=total_curtailment_kwh,
            peak_import_kw=optimized_peak,
            uncontrolled_peak_kw=uncontrolled_peak,
            expected_peak_reduction_pct=peak_reduction,
            transformer_headroom_respected=bool(
                float(np.max(ovl)) <= cons.peak_tolerance_kw if ovl.size else True
            ),
            thermal_limit_kw=thermal_limit_kw,
            voltage_regime=regime,
            solve_time_ms=solve_time_ms,
            predicted_wind_kw=tuple(float(v) for v in wind),
            pv_dispatched_kw=tuple(float(v) for v in pv_disp),
            wind_dispatched_kw=tuple(float(v) for v in wind_disp),
            pv_curtailed_kw=tuple(float(v) for v in pv_curt),
            wind_curtailed_kw=tuple(float(v) for v in wind_curt),
            flexible_load_baseline_kw=flex_baselines,
            flexible_load_scheduled_kw=flex_scheduled,
            flexible_load_shifted_kw=flex_shifted,
            flexible_load_schedules=tuple(flex_schedules),
            energy_obligation_met=bool(obligation_met),
            energy_cost_usd=energy_cost_usd,
            baseline_energy_cost_usd=float(baseline_energy_cost),
            cost_savings_usd=cost_savings_usd,
            energy_cost_step0_usd=float(energy_cost_step0),
            baseline_energy_cost_step0_usd=float(baseline_energy_cost_step0),
            renewable_self_consumption_pct=float(self_consumption_pct),
            renewable_penetration_pct=float(penetration_pct),
            total_curtailment_kwh=total_curtailment_kwh,
            avoided_conventional_import_kwh=avoided_import_kwh,
            tou_prices_usd_per_kwh=tuple(float(v) for v in tou_prices),
            soc_bounds_ok=bool(soc_ok),
            inverter_limits_ok=bool(inverter_ok),
            flex_energy_obligation_ok=bool(obligation_met),
            no_simultaneous_charge_discharge=bool(no_simultaneous),
            effective_soc_min_pct=float(soc_min_eff),
            effective_soc_max_pct=float(soc_max_eff),
            solver_used_binary_fallback=solver_used_binary_fallback,
        )

    def _horizon_hours_of_day(self, timestamp_utc: datetime) -> list[int]:
        h = self._config.horizon_steps
        step = timedelta(minutes=self._config.step_minutes)
        return [int((timestamp_utc + step * (index + 1)).hour) for index in range(h)]
