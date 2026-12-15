"""Deterministic 8-feature vector for the Module 1 transformer risk plug-in."""

import math
from typing import Any

import numpy as np

from gridmind.schemas import TransformerSensorReading

Array = np.ndarray[Any, Any]

FEATURE_NAMES: tuple[str, ...] = (
    "load_factor_k",
    "top_oil_temp_c",
    "hot_spot_temp_c",
    "thermal_residual_c",
    "oil_residual_c",
    "rate_of_rise_c_per_min",
    "phase_unbalance_pct",
    "log1p_aging_faa",
)

FEATURE_COUNT = len(FEATURE_NAMES)


def extract_feature_vector(
    reading: TransformerSensorReading,
    *,
    thermal_residual_c: float,
    oil_residual_c: float,
    rate_of_rise_c_per_min: float,
) -> Array:
    """Return the canonical ``np.float32`` feature array of shape ``(1, 8)``.

    ``thermal_residual_c`` is the hot-spot residual against the healthy digital
    thermal shadow (``theta_H,meas - theta_H,shadow``) and ``oil_residual_c`` the
    equivalent top-oil residual.  The aging feature is ``ln(1 + F_AA)`` so that
    the very large Arrhenius values at high hot-spot temperatures stay in a
    well-conditioned range for the tree ensemble.
    """
    log1p_aging = math.log1p(max(0.0, reading.aging_factor_faa))
    values = (
        reading.load_factor_k,
        reading.top_oil_temp_c,
        reading.hot_spot_temp_c,
        thermal_residual_c,
        oil_residual_c,
        rate_of_rise_c_per_min,
        reading.phase_unbalance_pct,
        log1p_aging,
    )
    return np.asarray([values], dtype=np.float32)
