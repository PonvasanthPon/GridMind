"""Deterministic 8-feature vector for the Module 1 transformer risk plug-in."""

import math
from typing import Any

import numpy as np

from gridmind.schemas import TransformerFaultMode, TransformerSensorReading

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

FAULT_MODE_FEATURE_NAMES: tuple[str, ...] = (
    "load_factor_k",
    "top_oil_c",
    "hot_spot_c",
    "thermal_residual_c",
    "d_hotspot_dt_c_per_hr",
    "log1p_faa",
    "phase_unbalance_pct",
    "neg_seq_ratio",
    "sensor_delta_abs_c",
    "residual_to_load_ratio",
)

FAULT_MODE_FEATURE_COUNT = len(FAULT_MODE_FEATURE_NAMES)
FAULT_MODE_CLASSES: tuple[TransformerFaultMode, ...] = tuple(TransformerFaultMode)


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


def extract_fault_mode_feature_vector(
    *,
    load_factor_k: float,
    top_oil_c: float,
    hot_spot_c: float,
    thermal_residual_c: float,
    d_hotspot_dt_c_per_hr: float,
    log1p_faa: float,
    phase_unbalance_pct: float,
    neg_seq_ratio: float,
    sensor_delta_abs_c: float,
) -> Array:
    """Return the canonical 10-feature ``(1, 10)`` vector for fault-mode inference."""
    residual_to_load_ratio = thermal_residual_c / max(load_factor_k, 0.2)
    values = (
        load_factor_k,
        top_oil_c,
        hot_spot_c,
        thermal_residual_c,
        d_hotspot_dt_c_per_hr,
        log1p_faa,
        phase_unbalance_pct,
        neg_seq_ratio,
        sensor_delta_abs_c,
        residual_to_load_ratio,
    )
    return np.asarray([values], dtype=np.float32)


def extract_fault_mode_features_from_reading(
    reading: TransformerSensorReading,
    *,
    thermal_residual_c: float,
    d_hotspot_dt_c_per_hr: float,
    sensor_delta_abs_c: float,
) -> Array:
    """Convenience wrapper building the 10-feature vector from a sensor reading."""
    return extract_fault_mode_feature_vector(
        load_factor_k=reading.load_factor_k,
        top_oil_c=reading.top_oil_temp_c,
        hot_spot_c=reading.hot_spot_temp_c,
        thermal_residual_c=thermal_residual_c,
        d_hotspot_dt_c_per_hr=d_hotspot_dt_c_per_hr,
        log1p_faa=math.log1p(max(0.0, reading.aging_factor_faa)),
        phase_unbalance_pct=reading.phase_unbalance_pct,
        neg_seq_ratio=reading.neg_seq_ratio,
        sensor_delta_abs_c=sensor_delta_abs_c,
    )
