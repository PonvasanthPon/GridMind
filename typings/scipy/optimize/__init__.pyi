"""Minimal type stubs for the subset of ``scipy.optimize`` used by GRIDMIND.

Covers ``Bounds``, ``LinearConstraint`` and ``milp`` (HiGHS mixed-integer
linear programming) with the result fields GRIDMIND inspects.
"""

from collections.abc import Mapping
from typing import Any

import numpy as np

class Bounds:
    lb: Any
    ub: Any
    def __init__(
        self, lb: Any = ..., ub: Any = ..., keep_feasible: bool = ...
    ) -> None: ...

class LinearConstraint:
    def __init__(
        self, A: Any, lb: Any = ..., ub: Any = ..., keep_feasible: bool = ...
    ) -> None: ...

class OptimizeResult:
    x: np.ndarray[Any, Any] | None
    fun: float
    success: bool
    status: int
    message: str
    mip_node_count: int | None
    mip_dual_bound: float | None
    mip_gap: float | None

def milp(
    c: Any,
    *,
    integrality: Any = ...,
    bounds: Bounds | Any = ...,
    constraints: Any = ...,
    options: Mapping[str, Any] | None = ...,
) -> OptimizeResult: ...
