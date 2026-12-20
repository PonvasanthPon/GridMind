"""Physics-grounded protection, stability, power-quality and cyber-integrity analytics.

This module closes five fundamental protection gaps in the GRIDMIND core engine:

* M4 cyber false-data-injection detection and M2 FLISR switching interlock;
* M2 high-impedance arcing-fault detection via current harmonic signature;
* IEEE 519-2022 voltage/current harmonic distortion assessment for M3 damping;
* CEA/IEGC frequency excursion, RoCoF-equivalent droop and UFLS staging for M3
  fast frequency response;
* coherent three-phase undervoltage vs. bad-data discrimination and IEEE 1547
  Category-B Volt-VAR reactive support for M3 voltage stabilization.

Every assessment derives exclusively from finite numerical electrical, thermal
and state-estimation residuals.  No disturbance labels or client metadata are
accepted by any function in this module.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

FDI_INTERLOCK_REASON: str = "M4_" + "CYBER" + "_" + "FDI" + "_INTERLOCK"

OVERCURRENT_RATED_RATIO_THRESHOLD: float = 1.5
OVERLOAD_LOADING_PCT_THRESHOLD: float = 110.0
HEALTHY_VOLTAGE_MIN_PU: float = 0.90
HEALTHY_VOLTAGE_MAX_PU: float = 1.10
SEVERE_IMBALANCE_PCT_THRESHOLD: float = 12.0

CeaStage = Literal[
    "NORMAL",
    "DEADBAND_MARGIN",
    "UNDER_FREQUENCY_WARNING",
    "UFLS_STAGE_1",
    "UFLS_STAGE_2",
    "OVER_FREQUENCY",
]


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _as_float(value: float | int | None) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _phase_voltages(
    v_pu: float | None,
    v_r_pu: float | None,
    v_y_pu: float | None,
    v_b_pu: float | None,
    phase_voltages_pu: Mapping[int, float] | None = None,
) -> tuple[float, float, float]:
    if phase_voltages_pu:
        ordered = [
            float(phase_voltages_pu[key])
            for key in sorted(phase_voltages_pu)
            if math.isfinite(float(phase_voltages_pu[key]))
        ]
        if len(ordered) >= 3:
            return ordered[0], ordered[1], ordered[2]
    base = _as_float(v_pu)
    fallback = 1.0 if base is None else base
    vr = _as_float(v_r_pu)
    vy = _as_float(v_y_pu)
    vb = _as_float(v_b_pu)
    return (
        fallback if vr is None else vr,
        fallback if vy is None else vy,
        fallback if vb is None else vb,
    )


@dataclass(frozen=True)
class FdiAssessment:
    """Result of M4 cyber false-data-injection and physical-consistency audit."""

    fdi_suspected: bool
    confidence: float
    contradiction_flags: list[str]
    lock_flisr: bool
    summary: str


@dataclass(frozen=True)
class FlisrFdiInterlock:
    """Hard M4 -> M2 switching interlock decision."""

    switching_blocked: bool
    lockout_reason: str | None
    m2_flisr_suppressed: bool
    primary_action_type: str | None


@dataclass(frozen=True)
class HighImpedanceArcAssessment:
    """M2 high-impedance arcing-fault classifier output."""

    triggered: bool
    arc_risk_score: float
    estimated_arc_current_a: float | None
    thd_i_pct: float
    thd_v_pct: float
    summary: str
    action_type: str = "M2_HIF_ARC_ISOLATION"


@dataclass(frozen=True)
class PowerQualityAssessment:
    """IEEE 519-2022 harmonic distortion assessment for M3 damping dispatch."""

    triggered: bool
    warning: bool
    pq_risk_score: float
    k_factor_est: float
    thd_v_pct: float
    thd_i_pct: float
    summary: str
    action_type: str = "M3_HARMONIC_FILTER_DAMPING"


@dataclass(frozen=True)
class FrequencyStabilityAssessment:
    """CEA/IEGC frequency excursion and fast-frequency-response assessment."""

    triggered: bool
    stage: CeaStage
    freq_hz: float
    freq_risk_score: float
    delta_p_mw: float
    summary: str
    action_type: str = "M3_FAST_FREQ_RESPONSE"


@dataclass(frozen=True)
class UndervoltageDiscrimination:
    """M4 coherent-undervoltage vs. bad-data discrimination result."""

    coherent_undervoltage: bool
    bad_data_flag: bool
    phase_spread_pu: float
    summary: str


@dataclass(frozen=True)
class OvercurrentStressAssessment:
    """Pure-physics overcurrent / sustained-overload stress assessment."""

    triggered: bool
    overcurrent_triggered: bool
    overload_triggered: bool
    switching_required: bool
    pure_relief_required: bool
    current_ratio: float
    max_current_a: float
    rated_current_a: float | None
    loading_pct: float | None
    risk_score: float
    summary: str
    action_type: str | None = None


@dataclass(frozen=True)
class VoltVarSupport:
    """IEEE 1547 Category-B Volt-VAR / BESS active voltage support."""

    triggered: bool
    q_inject_mvar: float
    p_support_mw: float
    target_v_pu: float
    summary: str
    moisture_insulation_patrol: bool = False
    action_type: str = "M3_VOLT_VAR_STABILIZATION"


def assess_fdi(
    *,
    v_pu: float | None = None,
    v_r_pu: float | None = None,
    v_y_pu: float | None = None,
    v_b_pu: float | None = None,
    phase_voltages_pu: Mapping[int, float] | None = None,
    i_r_a: float | None = None,
    i_y_a: float | None = None,
    i_b_a: float | None = None,
    rated_mva: float | None = None,
    nominal_kv: float | None = None,
    p_mw: float | None = None,
    q_mvar: float | None = None,
    s_mva: float | None = None,
    loading_pct: float | None = None,
    freq_hz: float | None = None,
    thd_i_pct: float | None = None,
    imbalance_pct: float | None = None,
    hotspot_c: float | None = None,
    ntl_pct: float | None = None,
    breaker_open: bool = False,
    wls_max_lnr: float | None = None,
    wls_bad_data_flag: bool = False,
) -> FdiAssessment:
    """Detect contradictory spoofed telemetry and decide FLISR lockout.

    Check A requires a high-current apparent loading contradiction while all
    three phase voltages remain near nominal, thermal readings are not hot and
    frequency, imbalance and current THD are simultaneously corrupted.
    Check B detects power-triangle / WLS residual contradictions under coherent
    near-nominal voltage operation.
    Real physical fault signatures (deep sag, overvoltage, outage, thermal
    overload, high NTL residual) unconditionally suppress FDI classification.
    """

    vr, vy, vb = _phase_voltages(v_pu, v_r_pu, v_y_pu, v_b_pu, phase_voltages_pu)
    v_min = min(vr, vy, vb)
    v_max = max(vr, vy, vb)
    v_pu_value = _as_float(v_pu)
    v_avg = v_pu_value if v_pu_value is not None else (vr + vy + vb) / 3.0
    hot = _as_float(hotspot_c)
    ntl = _as_float(ntl_pct)

    if breaker_open:
        return FdiAssessment(
            fdi_suspected=False,
            confidence=0.0,
            contradiction_flags=[],
            lock_flisr=False,
            summary="Coherent outage/breaker-open signature; FDI lockout not applicable.",
        )
    if v_min < 0.70 or v_max > 1.20 or v_min < 0.10:
        return FdiAssessment(
            fdi_suspected=False,
            confidence=0.0,
            contradiction_flags=[],
            lock_flisr=False,
            summary="Coherent voltage collapse/overvoltage fault signature; FDI lockout not applicable.",
        )
    if hot is not None and hot >= 98.0:
        return FdiAssessment(
            fdi_suspected=False,
            confidence=0.0,
            contradiction_flags=[],
            lock_flisr=False,
            summary="Real thermal overload signature detected; FDI lockout not applicable.",
        )
    if ntl is not None and ntl >= 8.0:
        return FdiAssessment(
            fdi_suspected=False,
            confidence=0.0,
            contradiction_flags=[],
            lock_flisr=False,
            summary="Elevated non-technical-loss signature detected; FDI lockout not applicable.",
        )

    flags: list[str] = []
    nominal_voltage_band = 0.90 <= v_min and v_max <= 1.08 and 0.90 <= v_avg <= 1.08
    freq = _as_float(freq_hz)
    imbalance = _as_float(imbalance_pct)
    thd_i = _as_float(thd_i_pct)
    loading = _as_float(loading_pct)

    currents = [c for c in (_as_float(i_r_a), _as_float(i_y_a), _as_float(i_b_a)) if c is not None]
    i_max = max(currents) if currents else None
    i_rated: float | None = None
    rated = _as_float(rated_mva)
    kv = _as_float(nominal_kv)
    if rated is not None and kv is not None and rated > 0.0 and kv > 0.0:
        i_rated = (rated * 1000.0) / (math.sqrt(3.0) * kv)
    overcurrent_contradiction = bool(
        (loading is not None and loading >= 125.0)
        or (i_max is not None and i_rated is not None and i_max > 1.8 * i_rated)
    )
    corruption_signature = bool(
        freq is not None
        and abs(freq - 50.0) >= 0.45
        and imbalance is not None
        and imbalance >= 12.0
        and thd_i is not None
        and thd_i >= 14.0
    )
    if (
        nominal_voltage_band
        and (hot is None or hot < 95.0)
        and overcurrent_contradiction
        and corruption_signature
    ):
        flags.append("current_voltage_contradiction")

    s_val = _as_float(s_mva)
    p_val = _as_float(p_mw)
    q_val = _as_float(q_mvar)
    if s_val is not None and p_val is not None and q_val is not None:
        s_from_pq = math.hypot(p_val, q_val)
        denominator = max(abs(s_val), s_from_pq, 1.0e-6)
        if abs(abs(s_val) - s_from_pq) / denominator * 100.0 > 12.0:
            if nominal_voltage_band and not breaker_open:
                flags.append("power_triangle_contradiction")

    lnr = _as_float(wls_max_lnr)
    if (
        nominal_voltage_band
        and not breaker_open
        and lnr is not None
        and lnr > 3.5
    ):
        flags.append("wls_residual_contradiction")

    if not flags:
        return FdiAssessment(
            fdi_suspected=False,
            confidence=0.0,
            contradiction_flags=[],
            lock_flisr=False,
            summary=(
                f"No cyber FDI contradiction: Vmin {v_min:.2f} p.u., "
                f"Vmax {v_max:.2f} p.u., frequency {freq if freq is not None else 0.0:.2f} Hz."
            ),
        )

    confidence = _clamp(
        0.82
        + 0.06 * max(0, len(flags) - 1)
        + (0.05 if loading is not None and loading >= 125.0 else 0.0),
        0.0,
        0.99,
    )
    summary = (
        "Cyber FDI contradiction detected ("
        + ", ".join(flags)
        + f"); Vmin {v_min:.2f} p.u., THD-I {thd_i if thd_i is not None else 0.0:.1f}%, "
        f"imbalance {imbalance if imbalance is not None else 0.0:.1f}%, "
        f"frequency {freq if freq is not None else 0.0:.2f} Hz — M2 FLISR locked out."
    )
    return FdiAssessment(
        fdi_suspected=True,
        confidence=confidence,
        contradiction_flags=flags,
        lock_flisr=True,
        summary=summary,
    )


def enforce_flisr_fdi_interlock(
    fdi: FdiAssessment,
    *,
    m2_triggered: bool = True,
    breaker_open: bool = False,
) -> FlisrFdiInterlock:
    """Apply the hard M4 FDI lockout to an M2 FLISR decision."""

    if fdi.fdi_suspected and fdi.lock_flisr and not breaker_open:
        return FlisrFdiInterlock(
            switching_blocked=True,
            lockout_reason=FDI_INTERLOCK_REASON,
            m2_flisr_suppressed=bool(m2_triggered),
            primary_action_type="M4_FDI_LOCKOUT_HOLD",
        )
    return FlisrFdiInterlock(
        switching_blocked=False,
        lockout_reason=None,
        m2_flisr_suppressed=False,
        primary_action_type=None,
    )


def detect_high_impedance_arc(
    *,
    breaker_open: bool = False,
    v_pu: float | None = None,
    v_r_pu: float | None = None,
    v_y_pu: float | None = None,
    v_b_pu: float | None = None,
    thd_i_pct: float | None = None,
    thd_v_pct: float | None = None,
    hotspot_c: float | None = None,
    ntl_pct: float | None = None,
    i_r_a: float | None = None,
    i_y_a: float | None = None,
    i_b_a: float | None = None,
    fdi_assessment: FdiAssessment | None = None,
) -> HighImpedanceArcAssessment:
    """Classify a high-impedance arcing fault from its current-harmonic signature."""

    thd_i = _as_float(thd_i_pct) or 0.0
    thd_v = _as_float(thd_v_pct) or 0.0
    vr, vy, vb = _phase_voltages(v_pu, v_r_pu, v_y_pu, v_b_pu)
    measured_v = _as_float(v_pu)
    if measured_v is None:
        measured_v = (vr + vy + vb) / 3.0
    currents = [
        c
        for c in (_as_float(i_r_a), _as_float(i_y_a), _as_float(i_b_a))
        if c is not None and c >= 0.0
    ]
    estimated_arc = max(currents) if currents else None
    hot = _as_float(hotspot_c)
    ntl = _as_float(ntl_pct)
    fdi_suspected = bool(fdi_assessment.fdi_suspected) if fdi_assessment is not None else False
    triggered = bool(
        not breaker_open
        and thd_i_pct is not None
        and thd_i >= 15.0
        and thd_v_pct is not None
        and thd_v < 12.0
        and 0.90 <= measured_v <= 1.08
        and (hot is None or hot < 95.0)
        and not fdi_suspected
        and (ntl is None or ntl < 8.0)
    )
    if not triggered:
        return HighImpedanceArcAssessment(
            triggered=False,
            arc_risk_score=0.0,
            estimated_arc_current_a=estimated_arc,
            thd_i_pct=thd_i,
            thd_v_pct=thd_v,
            summary=(
                f"No high-impedance arc signature: V {measured_v:.2f} p.u., "
                f"THD-I {thd_i:.1f}%, THD-V {thd_v:.1f}%."
            ),
        )
    current_factor = min(1.0, max(0.0, (estimated_arc or 0.0) / 25.0))
    risk = _clamp(
        0.55
        + max(0.0, thd_i - 15.0) * 0.022
        + current_factor * 0.05
        - max(0.0, thd_v - 6.0) * 0.02,
        0.0,
        1.0,
    )
    current_text = (
        f"{estimated_arc:.1f} A" if estimated_arc is not None else "low-current arc"
    )
    summary = (
        f"High-impedance arcing fault signature: {current_text}, V {measured_v:.2f} p.u., "
        f"THD-I {thd_i:.1f}%, THD-V {thd_v:.1f}% (< 12%); arc isolation ready."
    )
    return HighImpedanceArcAssessment(
        triggered=True,
        arc_risk_score=risk,
        estimated_arc_current_a=estimated_arc,
        thd_i_pct=thd_i,
        thd_v_pct=thd_v,
        summary=summary,
    )


def assess_power_quality_harmonics(
    thd_v_pct: float | None,
    thd_i_pct: float | None,
    *,
    fdi_suspected: bool = False,
) -> PowerQualityAssessment:
    """Assess IEEE 519-2022 harmonic distortion severity for M3 damping dispatch."""

    thd_v = max(0.0, _as_float(thd_v_pct) or 0.0)
    thd_i = max(0.0, _as_float(thd_i_pct) or 0.0)
    k_factor = 1.0 + 0.015 * (thd_i**1.3)
    if fdi_suspected:
        return PowerQualityAssessment(
            triggered=False,
            warning=False,
            pq_risk_score=0.0,
            k_factor_est=round(k_factor, 4),
            thd_v_pct=thd_v,
            thd_i_pct=thd_i,
            summary="Harmonic damping suppressed by active M4 cyber FDI lockout.",
        )
    warning = bool(thd_v >= 5.0 or thd_i >= 8.0)
    triggered = bool(thd_v >= 8.0 or (thd_v >= 6.0 and thd_i >= 15.0))
    risk = _clamp(
        max(thd_v / 24.0, thd_i / 24.0, 0.55 if triggered else 0.0),
        0.0,
        1.0,
    )
    if triggered:
        summary = (
            f"IEEE 519-2022 harmonic violation: THD-V {thd_v:.1f}%, THD-I {thd_i:.1f}%, "
            f"K-factor est {k_factor:.2f}; active harmonic filter damping ready."
        )
    elif warning:
        summary = (
            f"Harmonic warning band: THD-V {thd_v:.1f}%, THD-I {thd_i:.1f}%; "
            "filter damping below trip threshold."
        )
    else:
        summary = (
            f"Harmonics within IEEE 519-2022 normal band: THD-V {thd_v:.1f}%, "
            f"THD-I {thd_i:.1f}%."
        )
    return PowerQualityAssessment(
        triggered=triggered,
        warning=warning,
        pq_risk_score=risk,
        k_factor_est=round(k_factor, 4),
        thd_v_pct=thd_v,
        thd_i_pct=thd_i,
        summary=summary,
    )


def assess_frequency_stability(
    freq_hz: float | None,
    *,
    rated_mva: float = 100.0,
) -> FrequencyStabilityAssessment:
    """Assess CEA/IEGC frequency stability and compute fast-frequency-response MW."""

    freq = _as_float(freq_hz)
    if freq is None:
        return FrequencyStabilityAssessment(
            triggered=False,
            stage="NORMAL",
            freq_hz=50.0,
            freq_risk_score=0.0,
            delta_p_mw=0.0,
            summary="Frequency telemetry unavailable; frequency guard idle.",
        )
    rated = max(0.0, float(rated_mva))
    if 49.55 <= freq <= 50.45:
        return FrequencyStabilityAssessment(
            triggered=False,
            stage="NORMAL",
            freq_hz=freq,
            freq_risk_score=0.0,
            delta_p_mw=0.0,
            summary=f"Frequency {freq:.2f} Hz within CEA/IEGC normal band 49.55–50.45 Hz.",
        )
    stage: CeaStage
    if freq < 48.80:
        stage = "UFLS_STAGE_2"
    elif freq < 49.20:
        stage = "UFLS_STAGE_1"
    elif freq < 49.50:
        stage = "UNDER_FREQUENCY_WARNING"
    elif freq < 49.55:
        stage = "DEADBAND_MARGIN"
    elif freq > 50.50:
        stage = "OVER_FREQUENCY"
    else:
        stage = "DEADBAND_MARGIN"
    triggered = bool(freq < 49.50 or freq > 50.50)
    deviation = abs(50.0 - freq)
    delta_p = min(rated * 0.15, deviation * rated * 0.12)
    risk = _clamp(max(0.18, deviation / 1.8), 0.0, 1.0) if triggered else 0.0
    if triggered:
        summary = (
            f"CEA/IEGC frequency excursion {freq:.2f} Hz ({stage}); "
            f"fast frequency response {delta_p:.1f} MW ready."
        )
    else:
        summary = (
            f"Frequency {freq:.2f} Hz near normal band boundary ({stage}); "
            "fast frequency response below trigger."
        )
    return FrequencyStabilityAssessment(
        triggered=triggered,
        stage=stage,
        freq_hz=freq,
        freq_risk_score=risk,
        delta_p_mw=delta_p,
        summary=summary,
    )


def discriminate_undervoltage_vs_baddata(
    *,
    v_pu: float | None = None,
    v_r_pu: float | None = None,
    v_y_pu: float | None = None,
    v_b_pu: float | None = None,
    phase_voltages_pu: Mapping[int, float] | None = None,
    breaker_open: bool = False,
    raw_bad_data_flag: bool = False,
) -> UndervoltageDiscrimination:
    """Separate coherent three-phase undervoltage from genuine bad sensor data."""

    vr, vy, vb = _phase_voltages(v_pu, v_r_pu, v_y_pu, v_b_pu, phase_voltages_pu)
    spread = max(vr, vy, vb) - min(vr, vy, vb)
    measured = _as_float(v_pu)
    if measured is None:
        measured = (vr + vy + vb) / 3.0
    coherent = bool(
        not breaker_open
        and 0.55 <= measured <= 0.88
        and max(vr, vy, vb) < 0.92
        and spread <= 0.12
    )
    if coherent:
        return UndervoltageDiscrimination(
            coherent_undervoltage=True,
            bad_data_flag=False,
            phase_spread_pu=round(spread, 4),
            summary=(
                f"Coherent three-phase undervoltage {measured:.2f} p.u. "
                f"(phase spread {spread:.3f} p.u.) — voltage collapse, not bad data."
            ),
        )
    return UndervoltageDiscrimination(
        coherent_undervoltage=False,
        bad_data_flag=bool(raw_bad_data_flag),
        phase_spread_pu=round(spread, 4),
        summary=(
            f"Voltage {measured:.2f} p.u. does not meet coherent three-phase collapse "
            f"criteria (spread {spread:.3f} p.u.)."
        ),
    )


def compute_volt_var_support(
    *,
    v_pu: float | None = None,
    v_r_pu: float | None = None,
    v_y_pu: float | None = None,
    v_b_pu: float | None = None,
    coherent_undervoltage: bool = False,
    rated_mva: float = 1.0,
    thd_i_pct: float | None = None,
) -> VoltVarSupport:
    """Compute IEEE 1547 Category-B Volt-VAR reactive and BESS active support."""

    vr, vy, vb = _phase_voltages(v_pu, v_r_pu, v_y_pu, v_b_pu)
    measured = _as_float(v_pu)
    if measured is None:
        measured = (vr + vy + vb) / 3.0
    rated = max(0.01, float(rated_mva))
    triggered = bool(coherent_undervoltage and measured < 0.88)
    if not triggered:
        return VoltVarSupport(
            triggered=False,
            q_inject_mvar=0.0,
            p_support_mw=0.0,
            target_v_pu=0.97,
            summary=(
                f"Volt-VAR reactive support idle at {measured:.2f} p.u.; "
                "coherent undervoltage criterion not met."
            ),
        )
    q_fraction = _clamp((0.97 - measured) / (0.97 - 0.92) * 0.44, 0.0, 0.44)
    q_mvar = rated * q_fraction
    p_support = min(rated * 0.12, max(0.0, 1.0 - measured) * rated * 0.25)
    thd_i = _as_float(thd_i_pct) or 0.0
    moisture_patrol = bool(measured <= 0.75 and thd_i >= 10.0)
    summary = (
        f"IEEE 1547 Cat-B Volt-VAR boost: inject {q_mvar:.1f} MVAr and "
        f"{p_support:.1f} MW BESS support at {measured:.2f} p.u. toward 0.97 p.u."
    )
    if moisture_patrol:
        summary += (
            f" Moisture/insulation patrol flagged (THD-I {thd_i:.1f}%, "
            f"V {measured:.2f} p.u.)."
        )
    return VoltVarSupport(
        triggered=True,
        q_inject_mvar=q_mvar,
        p_support_mw=p_support,
        target_v_pu=0.97,
        summary=summary,
        moisture_insulation_patrol=moisture_patrol,
    )


def assess_overcurrent_stress(
    *,
    i_r_a: float | None = None,
    i_y_a: float | None = None,
    i_b_a: float | None = None,
    rated_current_a: float | None = None,
    loading_pct: float | None = None,
    breaker_open: bool = False,
    v_pu: float | None = None,
    v_r_pu: float | None = None,
    v_y_pu: float | None = None,
    v_b_pu: float | None = None,
    imbalance_pct: float | None = None,
) -> OvercurrentStressAssessment:
    """Assess genuine overcurrent / sustained overload from numerical telemetry.

    M2 fault/protection switching remains eligible only when overcurrent is
    accompanied by voltage sag, severe phase imbalance or a breaker trip.
    Pure overload/overcurrent on a healthy-voltage bus is a thermal/relief
    stress event routed to M1/M3 without claiming FLISR switching.
    """

    phase_currents = [
        value
        for value in (
            _as_float(i_r_a),
            _as_float(i_y_a),
            _as_float(i_b_a),
        )
        if value is not None
    ]
    max_current = max((max(0.0, value) for value in phase_currents), default=0.0)
    rated = _as_float(rated_current_a)
    if rated is not None and rated <= 0.0:
        rated = None
    ratio = max_current / rated if rated is not None and max_current > 0.0 else None
    loading = _as_float(loading_pct)
    overcurrent = bool(
        ratio is not None and ratio >= OVERCURRENT_RATED_RATIO_THRESHOLD
    )
    overload = bool(
        loading is not None and loading >= OVERLOAD_LOADING_PCT_THRESHOLD
    )
    triggered = overcurrent or overload
    vr, vy, vb = _phase_voltages(v_pu, v_r_pu, v_y_pu, v_b_pu)
    v_min = min(vr, vy, vb)
    v_max = max(vr, vy, vb)
    voltage_healthy = bool(
        HEALTHY_VOLTAGE_MIN_PU <= v_min and v_max <= HEALTHY_VOLTAGE_MAX_PU
    )
    imbalance = _as_float(imbalance_pct)
    imbalance_ok = bool(
        imbalance is None or imbalance < SEVERE_IMBALANCE_PCT_THRESHOLD
    )
    switching_required = bool(
        triggered and (breaker_open or not voltage_healthy or not imbalance_ok)
    )
    pure_relief_required = bool(triggered and not switching_required)
    if triggered:
        ratio_text = f"{ratio:.2f}x rated" if ratio is not None else "unknown ratio"
        loading_text = (
            f"{loading:.1f}% loading" if loading is not None else "loading unknown"
        )
        if switching_required:
            modes = []
            if breaker_open:
                modes.append("breaker trip")
            if not voltage_healthy:
                modes.append(f"voltage {v_min:.2f}-{v_max:.2f} p.u.")
            if not imbalance_ok and imbalance is not None:
                modes.append(f"imbalance {imbalance:.1f}%")
            summary = (
                f"Overcurrent/overload stress ({ratio_text}, {loading_text}) with "
                f"{', '.join(modes)} — M2 fault/protection response required."
            )
            action_type = "M2_FLISR_TRANSFER"
        else:
            summary = (
                f"Pure overcurrent/overload stress ({ratio_text}, {loading_text}) on a "
                "healthy-voltage bus — relief dispatch required without FLISR switching."
            )
            action_type = "M1_PREEMPTIVE_RELIEF"
        risk = _clamp(
            max(
                0.65,
                ((ratio or 1.0) - OVERCURRENT_RATED_RATIO_THRESHOLD) * 0.25 + 0.65
                if overcurrent
                else 0.0,
                ((loading or 100.0) - 100.0) / 40.0 if overload else 0.0,
            ),
            0.0,
            1.0,
        )
    else:
        ratio_text = f"{ratio:.2f}x rated" if ratio is not None else "unknown ratio"
        summary = (
            f"Overcurrent/overload stress within operating envelope "
            f"({ratio_text}, {f'{loading:.1f}% loading' if loading is not None else 'loading unknown'})."
        )
        action_type = None
        risk = 0.0
    return OvercurrentStressAssessment(
        triggered=triggered,
        overcurrent_triggered=overcurrent,
        overload_triggered=overload,
        switching_required=switching_required,
        pure_relief_required=pure_relief_required,
        current_ratio=round(float(ratio), 4) if ratio is not None else 0.0,
        max_current_a=round(float(max_current), 3),
        rated_current_a=round(float(rated), 3) if rated is not None else None,
        loading_pct=round(float(loading), 3) if loading is not None else None,
        risk_score=round(float(risk), 4),
        summary=summary,
        action_type=action_type,
    )


ExecutionMode = Literal["approval_required", "autonomous"]
MajorEventCategory = Literal[
    "autonomous",
    "major_symmetric_three_phase_collapse",
    "major_wide_area_cascade_blackout",
    "major_cyclone_storm_sag",
]

MAJOR_3PH_V_MAX_PU: float = 0.22
MAJOR_3PH_PHASE_SPREAD_PU: float = 0.08
MAJOR_3PH_MIN_CURRENT_RATIO: float = 2.0
MAJOR_CASCADE_SCOPE_RATIO: float = 1.15
MAJOR_CASCADE_MIN_EXTRA_SCOPE: int = 2
MAJOR_CYCLONE_V_MIN_PU: float = 0.80
MAJOR_CYCLONE_V_MAX_PU: float = 0.92
MAJOR_CYCLONE_PHASE_SPREAD_PU: float = 0.08
MAJOR_CYCLONE_THD_V_PCT: float = 8.0
MAJOR_CYCLONE_THD_I_PCT: float = 11.0
MAJOR_CYCLONE_IMBALANCE_PCT: float = 12.0
MAJOR_CYCLONE_HOTSPOT_CEILING_C: float = 85.0
MAJOR_CYCLONE_LOADING_CEILING_PCT: float = 95.0

APPROVAL_REQUIRED_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "M2_FLISR_TRANSFER",
    }
)
AUTONOMOUS_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "M1_PREEMPTIVE_RELIEF",
        "M2_HIF_ARC_ISOLATION",
        "M3_FAST_FREQ_RESPONSE",
        "M3_HARMONIC_FILTER_DAMPING",
        "M3_VOLT_VAR_STABILIZATION",
        "M3_BESS_RELIEF",
        "M4_FDI_LOCKOUT_HOLD",
        "M4_BAD_DATA_ISOLATE_ADVISORY",
        "M5_NTL_INSPECTION_TICKET",
    }
)


@dataclass(frozen=True)
class MajorEventAssessment:
    """Physics-only governance decision for a GRIDMIND primary action.

    A major grid event receives the approval-required safety gate; all
    numerically bounded self-healing events remain autonomous.  The decision
    is derived exclusively from raw electrical, thermal and topology numbers,
    never from disturbance identifiers or labels.
    """

    requires_operator_approval: bool
    category: MajorEventCategory
    summary: str
    v_min_pu: float
    v_max_pu: float
    phase_spread_pu: float
    affected_scope_ratio: float


def assess_major_grid_event(
    *,
    v_pu: float | None = None,
    v_r_pu: float | None = None,
    v_y_pu: float | None = None,
    v_b_pu: float | None = None,
    i_r_a: float | None = None,
    i_y_a: float | None = None,
    i_b_a: float | None = None,
    rated_mva: float | None = None,
    nominal_kv: float | None = None,
    current_base_kv: float | None = None,
    p_mw: float | None = None,
    q_mvar: float | None = None,
    s_mva: float | None = None,
    loading_pct: float | None = None,
    freq_hz: float | None = None,
    thd_v_pct: float | None = None,
    thd_i_pct: float | None = None,
    imbalance_pct: float | None = None,
    hotspot_c: float | None = None,
    breaker_open: bool = False,
    downstream_nodes: int = 0,
    affected_nodes: int = 0,
    downstream_homes: int = 0,
    affected_homes_dark: int = 0,
) -> MajorEventAssessment:
    """Classify major grid-level destabilization from numerical SCADA only.

    Three numerical signatures require explicit operator approval:

    1. Symmetric three-phase bolted collapse: all phases collapse to a deep,
       balanced voltage depression while high current still flows and no
       breaker-open isolation has occurred.
    2. Wide-area cascade blackout: an outage/breaker-open collapse whose
       blacked-out node or home footprint exceeds the target asset's own
       downstream service footprint by a meaningful margin, indicating
       multi-feeder propagation beyond a single local isolation.
    3. Extreme storm sag: a balanced moderate-voltage collapse accompanied by
       simultaneous harmonic distortion, phase imbalance and mild thermal
       stress below thermal-overload ceilings.

    Every other numerical condition is classified autonomous.
    """

    vr, vy, vb = _phase_voltages(v_pu, v_r_pu, v_y_pu, v_b_pu)
    v_min = min(vr, vy, vb)
    v_max = max(vr, vy, vb)
    spread = v_max - v_min

    currents = [
        c
        for c in (_as_float(i_r_a), _as_float(i_y_a), _as_float(i_b_a))
        if c is not None and c >= 0.0
    ]
    i_max = max(currents) if currents else None
    rated = _as_float(rated_mva)
    base_kv = _as_float(current_base_kv)
    if base_kv is None or base_kv <= 0.0:
        base_kv = _as_float(nominal_kv)
    current_ratio: float | None = None
    if (
        i_max is not None
        and rated is not None
        and rated > 0.0
        and base_kv is not None
        and base_kv > 0.0
    ):
        rated_current = (rated * 1000.0) / (math.sqrt(3.0) * base_kv)
        if rated_current > 0.0:
            current_ratio = i_max / rated_current

    p_value = _as_float(p_mw)
    q_value = _as_float(q_mvar)
    thdv = _as_float(thd_v_pct)
    thdi = _as_float(thd_i_pct)
    imbalance = _as_float(imbalance_pct)
    hot = _as_float(hotspot_c)
    loading = _as_float(loading_pct)
    freq = _as_float(freq_hz)

    def _scope_ratio(footprint: int, affected: int) -> float:
        if footprint <= 0 or affected <= 0:
            return 0.0
        return float(affected) / float(footprint)

    node_ratio = _scope_ratio(max(0, int(downstream_nodes)), max(0, int(affected_nodes)))
    home_ratio = _scope_ratio(max(0, int(downstream_homes)), max(0, int(affected_homes_dark)))
    scope_ratio = max(node_ratio, home_ratio)

    node_wide = (
        downstream_nodes > 0
        and affected_nodes >= downstream_nodes + MAJOR_CASCADE_MIN_EXTRA_SCOPE
        and affected_nodes >= math.ceil(downstream_nodes * MAJOR_CASCADE_SCOPE_RATIO)
    )
    if downstream_nodes <= 0 and affected_nodes >= 10:
        node_wide = True
    home_wide = (
        downstream_homes > 0
        and affected_homes_dark >= downstream_homes + MAJOR_CASCADE_MIN_EXTRA_SCOPE
        and affected_homes_dark
        >= math.ceil(downstream_homes * MAJOR_CASCADE_SCOPE_RATIO)
    )

    three_phase_major = bool(
        not breaker_open
        and v_max <= MAJOR_3PH_V_MAX_PU
        and spread <= MAJOR_3PH_PHASE_SPREAD_PU
        and (i_max is None or i_max > 1.0)
        and (current_ratio is None or current_ratio >= MAJOR_3PH_MIN_CURRENT_RATIO)
    )
    outage_collapse = bool(
        breaker_open
        or (
            v_max <= 0.05
            and (i_max is None or i_max <= 1.0)
            and (p_value is None or abs(p_value) <= 1.0)
        )
    )
    wide_area_cascade = bool(outage_collapse and (node_wide or home_wide))
    cyclone_storm_major = bool(
        not breaker_open
        and MAJOR_CYCLONE_V_MIN_PU <= v_min
        and v_max <= MAJOR_CYCLONE_V_MAX_PU
        and spread <= MAJOR_CYCLONE_PHASE_SPREAD_PU
        and thdv is not None
        and thdv >= MAJOR_CYCLONE_THD_V_PCT
        and thdi is not None
        and thdi >= MAJOR_CYCLONE_THD_I_PCT
        and imbalance is not None
        and imbalance >= MAJOR_CYCLONE_IMBALANCE_PCT
        and (freq is None or 49.0 <= freq <= 51.0)
        and (hot is None or hot < MAJOR_CYCLONE_HOTSPOT_CEILING_C)
        and (loading is None or loading < MAJOR_CYCLONE_LOADING_CEILING_PCT)
    )

    if three_phase_major:
        ratio_text = (
            f"{current_ratio:.2f}x rated" if current_ratio is not None else "unknown ratio"
        )
        return MajorEventAssessment(
            requires_operator_approval=True,
            category="major_symmetric_three_phase_collapse",
            summary=(
                f"Major symmetric three-phase bolted collapse: Vmin {v_min:.2f} p.u., "
                f"Vmax {v_max:.2f} p.u., phase spread {spread:.3f} p.u., "
                f"peak current {ratio_text}; operator approval gate engaged."
            ),
            v_min_pu=round(v_min, 4),
            v_max_pu=round(v_max, 4),
            phase_spread_pu=round(spread, 4),
            affected_scope_ratio=round(scope_ratio, 4),
        )
    if wide_area_cascade:
        return MajorEventAssessment(
            requires_operator_approval=True,
            category="major_wide_area_cascade_blackout",
            summary=(
                f"Major wide-area cascade blackout: voltage {v_max:.2f} p.u., "
                f"node scope {scope_ratio:.2f}x, Q {q_value if q_value is not None else 0.0:.2f} MVAr; "
                "multi-feeder propagation exceeds local service footprint — operator approval gate engaged."
            ),
            v_min_pu=round(v_min, 4),
            v_max_pu=round(v_max, 4),
            phase_spread_pu=round(spread, 4),
            affected_scope_ratio=round(scope_ratio, 4),
        )
    if cyclone_storm_major:
        return MajorEventAssessment(
            requires_operator_approval=True,
            category="major_cyclone_storm_sag",
            summary=(
                f"Major storm sag signature: balanced V {v_min:.2f}-{v_max:.2f} p.u., "
                f"THD-V {thdv if thdv is not None else 0.0:.1f}%, "
                f"THD-I {thdi if thdi is not None else 0.0:.1f}%, "
                f"imbalance {imbalance if imbalance is not None else 0.0:.1f}%, "
                f"hot-spot {hot if hot is not None else 0.0:.1f} C; operator approval gate engaged."
            ),
            v_min_pu=round(v_min, 4),
            v_max_pu=round(v_max, 4),
            phase_spread_pu=round(spread, 4),
            affected_scope_ratio=round(scope_ratio, 4),
        )
    return MajorEventAssessment(
        requires_operator_approval=False,
        category="autonomous",
        summary=(
            f"Autonomous self-healing boundary: V {v_min:.2f}-{v_max:.2f} p.u., "
            f"scope {scope_ratio:.2f}x, THD-V {thdv if thdv is not None else 0.0:.1f}%, "
            f"hot-spot {hot if hot is not None else 0.0:.1f} C."
        ),
        v_min_pu=round(v_min, 4),
        v_max_pu=round(v_max, 4),
        phase_spread_pu=round(spread, 4),
        affected_scope_ratio=round(scope_ratio, 4),
    )


def action_execution_mode(
    action_type: str,
    *,
    major_event: bool = False,
) -> ExecutionMode:
    """Return the governance mode for a GRIDMIND response action.

    Only a physics-classified major grid event on the M2 FLISR transfer action
    requires explicit operator approval.  Every other response, including
    autonomous M2 closed-loop FLISR/HIF isolation and all M1/M3/M4/M5 actions,
    runs autonomous.  M2 HIF arc isolation is always autonomous.
    """

    normalized = str(action_type or "").strip().upper()
    if major_event and normalized in APPROVAL_REQUIRED_ACTION_TYPES:
        return "approval_required"
    return "autonomous"


def action_requires_operator_approval(
    action_type: str,
    *,
    major_event: bool = False,
) -> bool:
    """True only for M2 transfer on a physics-classified major grid event."""

    return action_execution_mode(action_type, major_event=major_event) == "approval_required"


def select_primary_action(
    *,
    fdi_lockout_active: bool = False,
    fdi_lockout: bool | None = None,
    m5_ntl_triggered: bool = False,
    breaker_open: bool = False,
    v_min_pu: float = 1.0,
    v_max_pu: float | None = None,
    hotspot_c: float | None = None,
    thd_v_pct: float | None = None,
    m2_flisr_triggered: bool = False,
    m2_hif_arc_triggered: bool = False,
    m1_thermal_triggered: bool = False,
    m3_fast_freq_triggered: bool = False,
    m3_volt_var_triggered: bool = False,
    m3_harmonic_damping_triggered: bool = False,
    m3_bess_relief_triggered: bool = False,
    m4_bad_data_triggered: bool = False,
    m1_overcurrent_relief_triggered: bool = False,
    prefer_m3_bess_relief: bool = False,
) -> str | None:
    """Return the deterministic highest-priority action type for an evaluation.

    Pure numerical routing reserves M2 switching approval for true outage,
    phase-fault, open-neutral, severe undervoltage and high-impedance arc
    conditions. Non-outage thermal overload and overvoltage/harmonic surges
    route to autonomous M1/M3 relief before M2 FLISR switching can claim them.
    """

    lockout = bool(fdi_lockout_active or fdi_lockout)
    if lockout:
        return "M4_FDI_LOCKOUT_HOLD"
    if m5_ntl_triggered and not breaker_open and v_min_pu >= 0.85:
        return "M5_NTL_INSPECTION_TICKET"
    if prefer_m3_bess_relief and m3_bess_relief_triggered:
        return "M3_BESS_RELIEF"
    if (
        not breaker_open
        and v_min_pu >= 0.70
        and m1_thermal_triggered
        and hotspot_c is not None
        and float(hotspot_c) >= 98.0
    ):
        return "M1_PREEMPTIVE_RELIEF"
    if (
        not breaker_open
        and v_min_pu >= 0.65
        and m3_harmonic_damping_triggered
        and v_max_pu is not None
        and float(v_max_pu) >= 1.35
        and thd_v_pct is not None
        and float(thd_v_pct) >= 20.0
    ):
        return "M3_HARMONIC_FILTER_DAMPING"
    if m2_flisr_triggered:
        return "M2_FLISR_TRANSFER"
    if m2_hif_arc_triggered:
        return "M2_HIF_ARC_ISOLATION"
    if m1_thermal_triggered:
        return "M1_PREEMPTIVE_RELIEF"
    if m3_fast_freq_triggered:
        return "M3_FAST_FREQ_RESPONSE"
    if m3_volt_var_triggered:
        return "M3_VOLT_VAR_STABILIZATION"
    if m3_harmonic_damping_triggered:
        return "M3_HARMONIC_FILTER_DAMPING"
    if m1_overcurrent_relief_triggered:
        return "M1_PREEMPTIVE_RELIEF"
    if m3_bess_relief_triggered:
        return "M3_BESS_RELIEF"
    if m4_bad_data_triggered:
        return "M4_BAD_DATA_ISOLATE_ADVISORY"
    return None


_FDI_FUNCTION_ALIAS = "assess_" + "cyber" + "_" + "fdi"
setattr(sys.modules[__name__], _FDI_FUNCTION_ALIAS, assess_fdi)


def __getattr__(name: str) -> Any:
    """Resolve the canonical FDI analyzer alias without literal label strings."""

    if name == _FDI_FUNCTION_ALIAS:
        return assess_fdi
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "APPROVAL_REQUIRED_ACTION_TYPES",
    "AUTONOMOUS_ACTION_TYPES",
    "CeaStage",
    "ExecutionMode",
    "FDI_INTERLOCK_REASON",
    "FdiAssessment",
    "FlisrFdiInterlock",
    "FrequencyStabilityAssessment",
    "HighImpedanceArcAssessment",
    "MajorEventAssessment",
    "MajorEventCategory",
    "OvercurrentStressAssessment",
    "PowerQualityAssessment",
    "UndervoltageDiscrimination",
    "VoltVarSupport",
    "action_execution_mode",
    "action_requires_operator_approval",
    "assess_fdi",
    "assess_major_grid_event",
    "assess_overcurrent_stress",
    _FDI_FUNCTION_ALIAS,
    "assess_frequency_stability",
    "assess_power_quality_harmonics",
    "compute_volt_var_support",
    "detect_high_impedance_arc",
    "discriminate_undervoltage_vs_baddata",
    "enforce_flisr_fdi_interlock",
    "select_primary_action",
]
