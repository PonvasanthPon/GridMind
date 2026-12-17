"""Shared deterministic electrical-metrics helpers for Module 4.

All math here is pure Python / NumPy so it can be reused by the WLS estimator,
the constraint auditor and the ONNX feature extractor without circular imports.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from scipy.stats import chi2

AnsiStatus = str
_ANSI_ORDER: dict[str, int] = {
    "NORMAL": 0,
    "RANGE_A_WARN": 1,
    "RANGE_B_VIOLATION": 2,
}


def phase_letter(phase: int) -> str:
    """Map a DSS phase index (1, 2, 3) to ``A``, ``B`` or ``C``."""
    if phase not in (1, 2, 3):
        raise ValueError(f"phase must be 1, 2 or 3; got {phase}")
    return "ABC"[phase - 1]


def ansi_status(
    voltage_pu: float,
    *,
    range_a_min_pu: float = 0.95,
    range_a_max_pu: float = 1.05,
    range_b_min_pu: float = 0.917,
    range_b_max_pu: float = 1.058,
) -> str:
    """Classify one voltage magnitude under ANSI C84.1 Range A / B bands."""
    value = float(voltage_pu)
    if value < range_b_min_pu or value > range_b_max_pu:
        return "RANGE_B_VIOLATION"
    if value < range_a_min_pu or value > range_a_max_pu:
        return "RANGE_A_WARN"
    return "NORMAL"


def worst_ansi_status(statuses: list[str] | tuple[str, ...]) -> str:
    """Return the most severe status in ``statuses`` (defaults to NORMAL)."""
    if not statuses:
        return "NORMAL"
    return max(statuses, key=lambda item: _ANSI_ORDER.get(item, 0))


def compute_vuf_and_sequence(
    phase_magnitudes: Mapping[int, float],
    phase_angles_deg: Mapping[int, float] | None = None,
) -> tuple[float, float]:
    """Return ``(NEMA VUF %, |V2|/|V1|)`` for a three-phase bus.

    NEMA voltage unbalance is computed over the three line-to-line voltage
    magnitudes (maximum deviation from their mean divided by the mean).  When
    phase angles are missing or degenerate the metric falls back to the phase
    magnitude deviation, which is identically zero for balanced 1.0 p.u.
    phases.  The negative-to-positive sequence ratio uses the Fortescue
    transform on complex phase-to-neutral phasors (angles default to a
    balanced -120/0/+120 degree set only when keys are absent; a degenerate
    positive-sequence denominator yields 0.0).
    """
    if not all(phase in phase_magnitudes for phase in (1, 2, 3)):
        return 0.0, 0.0
    magnitudes = [float(phase_magnitudes[phase]) for phase in (1, 2, 3)]
    mean_magnitude = sum(magnitudes) / 3.0
    if mean_magnitude <= 1e-12:
        return 0.0, 0.0
    if phase_angles_deg is not None and all(
        phase in phase_angles_deg for phase in (1, 2, 3)
    ):
        angles = [math.radians(float(phase_angles_deg[phase])) for phase in (1, 2, 3)]
    else:
        angles = [0.0, math.radians(-120.0), math.radians(120.0)]
    phasors = [
        complex(
            magnitudes[index] * math.cos(angles[index]),
            magnitudes[index] * math.sin(angles[index]),
        )
        for index in range(3)
    ]
    v_ab = phasors[0] - phasors[1]
    v_bc = phasors[1] - phasors[2]
    v_ca = phasors[2] - phasors[0]
    ll_magnitudes = [abs(v_ab), abs(v_bc), abs(v_ca)]
    mean_ll = sum(ll_magnitudes) / 3.0
    if mean_ll > 1e-9:
        vuf_pct = max(abs(value - mean_ll) for value in ll_magnitudes) / mean_ll * 100.0
    else:
        vuf_pct = (
            max(abs(value - mean_magnitude) for value in magnitudes)
            / mean_magnitude
            * 100.0
        )

    alpha = complex(-0.5, math.sqrt(3.0) / 2.0)
    v1 = (phasors[0] + alpha * phasors[1] + alpha * alpha * phasors[2]) / 3.0
    v2 = (phasors[0] + alpha * alpha * phasors[1] + alpha * phasors[2]) / 3.0
    mag_v1 = abs(v1)
    ratio = 0.0 if mag_v1 <= 1e-9 else min(1.0, abs(v2) / mag_v1)
    return float(max(0.0, vuf_pct)), float(max(0.0, ratio))


def chi_square_threshold(degrees_of_freedom: int, confidence: float = 0.99) -> float:
    """Return the upper-tail chi-square critical value for ``confidence``."""
    dof = max(1, int(degrees_of_freedom))
    value = float(chi2.ppf(float(confidence), dof))
    if not math.isfinite(value):
        return 0.0
    return max(0.0, value)


def mean_or_zero(values: list[float]) -> float:
    if not values:
        return 0.0
    total = 0.0
    for value in values:
        total += float(value)
    return total / len(values)
