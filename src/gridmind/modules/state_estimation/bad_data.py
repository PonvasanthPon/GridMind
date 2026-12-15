"""Largest Normalized Residual (LNR) statistics for bad-data detection."""

from dataclasses import dataclass
from typing import Any

import numpy as np

Array = np.ndarray[Any, Any]

RESIDUAL_COVARIANCE_FLOOR = 1e-10


@dataclass(frozen=True)
class BadDataResult:
    """Normalized residuals of one WLS pass plus the worst offender."""

    normalized_residuals: Array
    max_normalized_residual: float
    worst_index: int


def compute_normalized_residuals(
    residuals: Array, sigma_squared: Array, gain_inverse_diag: Array
) -> BadDataResult:
    """Return ``r_i^N = |r_i| / sqrt(Omega_ii)`` with ``Omega_ii = sigma_i^2 - (G^-1)_ii``.

    ``gain_inverse_diag`` holds ``(H G^-1 H^T)_ii`` for each active measurement.
    The covariance is floored at :data:`RESIDUAL_COVARIANCE_FLOOR` so that a
    perfectly leveraged measurement cannot divide by zero.
    """
    if residuals.size == 0:
        return BadDataResult(
            normalized_residuals=np.zeros(0, dtype=np.float64),
            max_normalized_residual=0.0,
            worst_index=-1,
        )
    omega = np.maximum(sigma_squared - gain_inverse_diag, RESIDUAL_COVARIANCE_FLOOR)
    normalized = np.abs(residuals) / np.sqrt(omega)
    worst = int(np.argmax(normalized))
    return BadDataResult(
        normalized_residuals=normalized,
        max_normalized_residual=float(normalized[worst]),
        worst_index=worst,
    )
