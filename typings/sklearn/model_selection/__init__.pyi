"""Minimal type stubs for the scikit-learn model selection helpers used by GRIDMIND."""

from typing import Any

def train_test_split(
    *arrays: Any,
    test_size: float | None = ...,
    random_state: int | None = ...,
    stratify: Any = ...,
    shuffle: bool = ...,
) -> tuple[Any, ...]: ...
