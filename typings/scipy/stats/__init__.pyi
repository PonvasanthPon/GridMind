"""Minimal type stubs for ``scipy.stats`` used by Module 4 chi-square tests."""

from typing import Any

class _Chi2Distribution:
    def ppf(self, q: float, df: float, loc: float = ..., scale: float = ...) -> float: ...
    def sf(self, x: float, df: float, loc: float = ..., scale: float = ...) -> float: ...

chi2: _Chi2Distribution

def __getattr__(name: str) -> Any: ...
