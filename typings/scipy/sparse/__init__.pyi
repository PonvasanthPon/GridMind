"""Minimal type stubs for the subset of ``scipy.sparse`` used by GRIDMIND.

Every entry was verified against scipy 1.18.1.  Arithmetic operators return the
common sparse base type; matrix products return ``Any`` because scipy returns
either a sparse matrix or a dense ``ndarray`` depending on the right-hand
operand.
"""

from typing import Any

from numpy.typing import ArrayLike

class _SparseMatrix:
    shape: tuple[int, int]
    nnz: int

    @property
    def T(self) -> _SparseMatrix: ...
    def tocsr(self) -> csr_matrix: ...
    def tocsc(self) -> csc_matrix: ...
    def sum(self, axis: int | None = ...) -> Any: ...
    def __add__(self, other: Any) -> _SparseMatrix: ...
    def __radd__(self, other: Any) -> _SparseMatrix: ...
    def __sub__(self, other: Any) -> _SparseMatrix: ...
    def __mul__(self, other: float) -> _SparseMatrix: ...
    def __rmul__(self, other: float) -> _SparseMatrix: ...
    def __matmul__(self, other: Any) -> Any: ...
    def __rmatmul__(self, other: Any) -> Any: ...
    def __getitem__(self, key: Any) -> Any: ...

class csr_matrix(_SparseMatrix):
    def __init__(
        self,
        arg1: Any,
        shape: tuple[int, int] | None = ...,
        dtype: Any = ...,
        copy: bool = ...,
    ) -> None: ...

class csc_matrix(_SparseMatrix):
    def __init__(
        self,
        arg1: Any,
        shape: tuple[int, int] | None = ...,
        dtype: Any = ...,
        copy: bool = ...,
    ) -> None: ...

class dia_matrix(_SparseMatrix):
    def __init__(self, arg1: Any, shape: tuple[int, int] | None = ...) -> None: ...

def diags(
    diagonals: ArrayLike,
    offsets: Any = ...,
    shape: tuple[int, int] | None = ...,
    format: str | None = ...,
    dtype: Any = ...,
) -> dia_matrix: ...

def eye(
    m: int,
    n: int | None = ...,
    k: int = ...,
    dtype: Any = ...,
    format: str | None = ...,
) -> _SparseMatrix: ...

def issparse(x: Any) -> bool: ...
