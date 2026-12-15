"""Minimal type stubs for the scikit-learn ensemble estimators used by GRIDMIND."""

from typing import Any

import numpy as np

Array = np.ndarray[Any, Any]

class RandomForestClassifier:
    def __init__(
        self,
        *,
        n_estimators: int = ...,
        max_depth: int | None = ...,
        random_state: int | None = ...,
        n_jobs: int | None = ...,
    ) -> None: ...
    def fit(self, X: Array, y: Array) -> RandomForestClassifier: ...
    def predict(self, X: Array) -> Array: ...
    def predict_proba(self, X: Array) -> Array: ...
