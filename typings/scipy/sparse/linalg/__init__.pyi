"""Minimal type stubs for the subset of ``scipy.sparse.linalg`` used by GRIDMIND."""

from typing import Any

import numpy as np
from scipy.sparse import _SparseMatrix

class SuperLU:
    def solve(self, rhs: np.ndarray[Any, Any], trans: str = ...) -> np.ndarray[Any, Any]: ...
    @property
    def shape(self) -> tuple[int, int]: ...

def splu(
    a: _SparseMatrix,
    permc_spec: str | None = ...,
    diag_pivot_thresh: float | None = ...,
) -> SuperLU: ...

def spsolve(a: _SparseMatrix, b: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]: ...
