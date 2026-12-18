"""Pure-Python deterministic electrical engineering calculations.

This module powers the native Qt 6 Electrical Calculation & Unit Toolkit.
Every function is side-effect free, validated, and independently unit-tested
so engineering results can be reproduced without the GUI.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

SQRT3 = math.sqrt(3.0)
KM_PER_MILE = 1.609344
HP_PER_KW = 1.3410220895950279


@dataclass(frozen=True)
class ThreePhasePowerResult:
    """Balanced three-phase power, phase angle and equivalent load impedance."""

    s_kva: float
    p_kw: float
    q_kvar: float
    pf: float
    phase_angle_deg: float
    z_load_ohm: float


@dataclass(frozen=True)
class PerUnitImpedanceResult:
    """Per-unit impedance conversion on a three-phase (MVA, kV) base."""

    z_base_ohm: float
    i_base_a: float
    r_pu: float
    x_pu: float
    z_pu: float


@dataclass(frozen=True)
class VoltageUnbalanceResult:
    """NEMA voltage unbalance factor and ANSI C84.1 Range A assessment."""

    v_avg_pu: float
    max_deviation_pu: float
    nema_vuf_pct: float
    range_a_compliant: bool
    ansi_status: str


@dataclass(frozen=True)
class VoltageDropResult:
    """Radial feeder line-to-line voltage drop approximation."""

    delta_v_v: float
    delta_v_pct: float
    receiving_v_ll_v: float


def three_phase_power(
    v_ll_kv: float, i_l_a: float, pf: float
) -> ThreePhasePowerResult:
    """Compute balanced three-phase S/P/Q, phase angle and load impedance."""
    if v_ll_kv <= 0.0:
        raise ValueError("v_ll_kv must be positive")
    if i_l_a <= 0.0:
        raise ValueError("i_l_a must be positive")
    if not 0.0 < pf <= 1.0:
        raise ValueError("pf must be in (0, 1]")
    s_kva = SQRT3 * float(v_ll_kv) * float(i_l_a)
    p_kw = s_kva * float(pf)
    q_kvar = s_kva * math.sqrt(max(0.0, 1.0 - float(pf) ** 2))
    phase_angle_deg = math.degrees(math.acos(float(pf)))
    z_load_ohm = float(v_ll_kv) * 1000.0 / (SQRT3 * float(i_l_a))
    return ThreePhasePowerResult(
        s_kva=s_kva,
        p_kw=p_kw,
        q_kvar=q_kvar,
        pf=float(pf),
        phase_angle_deg=phase_angle_deg,
        z_load_ohm=z_load_ohm,
    )


def per_unit_impedance(
    s_base_mva: float,
    v_base_kv: float,
    r_ohm: float,
    x_ohm: float,
) -> PerUnitImpedanceResult:
    """Convert ohmic impedance to per-unit on an S_base / V_LL_base base."""
    if s_base_mva <= 0.0:
        raise ValueError("s_base_mva must be positive")
    if v_base_kv <= 0.0:
        raise ValueError("v_base_kv must be positive")
    if r_ohm < 0.0 or x_ohm < 0.0:
        raise ValueError("r_ohm and x_ohm must be non-negative")
    z_base_ohm = float(v_base_kv) ** 2 / float(s_base_mva)
    i_base_a = float(s_base_mva) * 1000.0 / (SQRT3 * float(v_base_kv))
    r_pu = float(r_ohm) / z_base_ohm
    x_pu = float(x_ohm) / z_base_ohm
    return PerUnitImpedanceResult(
        z_base_ohm=z_base_ohm,
        i_base_a=i_base_a,
        r_pu=r_pu,
        x_pu=x_pu,
        z_pu=math.hypot(r_pu, x_pu),
    )


def voltage_unbalance_nema(
    va_pu: float, vb_pu: float, vc_pu: float
) -> VoltageUnbalanceResult:
    """Compute NEMA VUF % = max |V_phase - V_avg| / V_avg * 100."""
    phases = (float(va_pu), float(vb_pu), float(vc_pu))
    if any(value <= 0.0 for value in phases):
        raise ValueError("phase voltage magnitudes must be positive")
    v_avg = sum(phases) / 3.0
    max_deviation = max(abs(value - v_avg) for value in phases)
    nema_vuf_pct = max_deviation / v_avg * 100.0
    compliant = all(0.95 <= value <= 1.05 for value in phases)
    status = "COMPLIANT — ANSI C84.1 Range A" if compliant else "OUTSIDE ANSI C84.1 Range A"
    return VoltageUnbalanceResult(
        v_avg_pu=v_avg,
        max_deviation_pu=max_deviation,
        nema_vuf_pct=nema_vuf_pct,
        range_a_compliant=compliant,
        ansi_status=status,
    )


def radial_voltage_drop(
    i_a: float,
    r_ohm: float,
    x_ohm: float,
    pf: float,
    v_ll_kv: float,
) -> VoltageDropResult:
    """Compute line-to-line drop sqrt(3) * I * (R cosφ + X sinφ)."""
    if i_a < 0.0:
        raise ValueError("i_a must be non-negative")
    if r_ohm < 0.0 or x_ohm < 0.0:
        raise ValueError("r_ohm and x_ohm must be non-negative")
    if not 0.0 < pf <= 1.0:
        raise ValueError("pf must be in (0, 1]")
    if v_ll_kv <= 0.0:
        raise ValueError("v_ll_kv must be positive")
    sin_phi = math.sqrt(max(0.0, 1.0 - float(pf) ** 2))
    delta_v_v = SQRT3 * float(i_a) * (float(r_ohm) * float(pf) + float(x_ohm) * sin_phi)
    source_v = float(v_ll_kv) * 1000.0
    delta_v_pct = delta_v_v / source_v * 100.0
    return VoltageDropResult(
        delta_v_v=delta_v_v,
        delta_v_pct=delta_v_pct,
        receiving_v_ll_v=source_v - delta_v_v,
    )


@dataclass(frozen=True)
class SinglePhasePowerResult:
    """Single-phase power, current/voltage equivalent impedance."""

    s_va: float
    p_w: float
    q_var: float
    z_ohm: float


def single_phase_power(
    v_volts: float, i_a: float, pf: float
) -> SinglePhasePowerResult:
    """Compute single-phase S/P/Q and load impedance."""
    if v_volts <= 0.0 or i_a <= 0.0 or not 0.0 < pf <= 1.0:
        raise ValueError("v_volts, i_a must be positive and pf in (0, 1]")
    s_va = float(v_volts) * float(i_a)
    return SinglePhasePowerResult(
        s_va=s_va,
        p_w=s_va * float(pf),
        q_var=s_va * math.sqrt(max(0.0, 1.0 - float(pf) ** 2)),
        z_ohm=float(v_volts) / float(i_a),
    )


def energy_consumption_kwh(power_kw: float, hours: float) -> float:
    """Return electrical energy in kWh for a constant power interval."""
    if power_kw < 0.0 or hours < 0.0:
        raise ValueError("power and hours must be non-negative")
    return float(power_kw) * float(hours)


def efficiency_pct(output_kw: float, input_kw: float) -> float:
    """Return conversion efficiency percentage input -> output."""
    if input_kw <= 0.0 or output_kw < 0.0:
        raise ValueError("input power must be positive and output non-negative")
    return float(output_kw) / float(input_kw) * 100.0


def percentage_voltage_deviation(voltage_pu: float) -> float:
    """Return signed percent voltage deviation from 1.0 p.u."""
    if voltage_pu <= 0.0:
        raise ValueError("voltage_pu must be positive")
    return (float(voltage_pu) - 1.0) * 100.0


def loading_percentage(actual: float, rated: float) -> float:
    """Return loading percentage (actual / rated * 100)."""
    if rated <= 0.0 or actual < 0.0:
        raise ValueError("rated must be positive and actual non-negative")
    return float(actual) / float(rated) * 100.0


def balanced_three_phase_fault_current_a(v_ll_kv: float, z_ohm: float) -> float:
    """Return bolted three-phase fault current (A) from Thevenin |Z|."""
    if v_ll_kv <= 0.0 or z_ohm <= 0.0:
        raise ValueError("voltage and impedance must be positive")
    return float(v_ll_kv) * 1000.0 / (SQRT3 * float(z_ohm))


def reactive_compensation_kvar(
    p_kw: float, pf_initial: float, pf_target: float
) -> float:
    """Return shunt capacitor kvar needed to improve lagging power factor."""
    if p_kw < 0.0 or not 0.0 < pf_initial <= 1.0 or not 0.0 < pf_target <= 1.0:
        raise ValueError("power must be non-negative and power factors in (0, 1]")
    if pf_target < pf_initial:
        raise ValueError("pf_target must be >= pf_initial")
    tan_initial = math.tan(math.acos(pf_initial))
    tan_target = math.tan(math.acos(pf_target))
    return float(p_kw) * (tan_initial - tan_target)


# ----------------------------- unit conversions ---------------------------- #
def kw_to_mw(value: float) -> float:
    return float(value) / 1000.0


def mw_to_kw(value: float) -> float:
    return float(value) * 1000.0


def kw_to_hp(value: float) -> float:
    return float(value) * HP_PER_KW


def hp_to_kw(value: float) -> float:
    return float(value) / HP_PER_KW


def kva_to_mva(value: float) -> float:
    return float(value) / 1000.0


def mva_to_kva(value: float) -> float:
    return float(value) * 1000.0


def v_to_kv(value: float) -> float:
    return float(value) / 1000.0


def kv_to_v(value: float) -> float:
    return float(value) * 1000.0


def c_to_f(value: float) -> float:
    return float(value) * 9.0 / 5.0 + 32.0


def f_to_c(value: float) -> float:
    return (float(value) - 32.0) * 5.0 / 9.0


def ohm_per_km_to_ohm_per_mile(value: float) -> float:
    return float(value) * KM_PER_MILE


def ohm_per_mile_to_ohm_per_km(value: float) -> float:
    return float(value) / KM_PER_MILE


UNIT_CONVERSIONS: dict[tuple[str, str], Callable[[float], float]] = {
    ("kW", "MW"): kw_to_mw,
    ("MW", "kW"): mw_to_kw,
    ("kW", "hp"): kw_to_hp,
    ("hp", "kW"): hp_to_kw,
    ("kVA", "MVA"): kva_to_mva,
    ("MVA", "kVA"): mva_to_kva,
    ("V", "kV"): v_to_kv,
    ("kV", "V"): kv_to_v,
    ("C", "F"): c_to_f,
    ("F", "C"): f_to_c,
    ("ohm/km", "ohm/mi"): ohm_per_km_to_ohm_per_mile,
    ("ohm/mi", "ohm/km"): ohm_per_mile_to_ohm_per_km,
}


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert ``value`` between supported engineering units."""
    if from_unit == to_unit:
        return float(value)
    converter = UNIT_CONVERSIONS.get((from_unit, to_unit))
    if converter is None:
        raise ValueError(f"unsupported unit conversion: {from_unit} -> {to_unit}")
    return converter(float(value))
